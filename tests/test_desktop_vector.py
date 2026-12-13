"""Direct-store desktop profiles, two secret domains and the native connection controls."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ragflow_kb_builder.desktop_connections import load_latest, store_target, target_id
from ragflow_kb_builder.desktop_profiles import (PROVIDER_LABELS, ProfileError, can_remember_key, default_profile,
                                                probe_connection, probe_embedding, profile_environment, read_profile_file)
from ragflow_kb_builder.desktop_search import check_search_profile, search_knowledge


class DirectProfileTests(unittest.TestCase):
    def test_defaults_and_env_distinguish_both_services(self):
        pg = replace(default_profile("pgvector"), api_key=" 带空格的密码 ", embedding_api_key="model-key")
        self.assertEqual(profile_environment(pg), {
            "PGVECTOR_BASE_URL": "postgresql://postgres@localhost:5432/postgres", "PGVECTOR_DATASET_ID": "knowledge",
            "PGVECTOR_API_KEY": " 带空格的密码 ", "EMBEDDING_BASE_URL": pg.embedding_url,
            "EMBEDDING_MODEL": pg.model, "EMBEDDING_API_KEY": pg.embedding_api_key})
        for provider in ("pgvector", "qdrant"):
            check_search_profile(default_profile(provider))
        with self.assertRaises(ProfileError):
            check_search_profile(replace(pg, base_url="postgresql://postgres:secret@host/db"))
        self.assertNotEqual(target_id(pg), target_id(replace(pg, base_url=pg.base_url.replace("postgres@", "app@"))))
        self.assertNotIn("model-key", repr(pg))
        self.assertNotIn("密码", repr(pg))

    @unittest.skipUnless(can_remember_key(), "Windows user-key protection")
    def test_saved_credentials_unlock_only_for_their_own_endpoints(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            p = replace(default_profile("pgvector"), api_key="unused-pg-key", embedding_api_key="unused-model-key")
            store_target(p, remember_key=True, directory=folder)
            self.assertEqual(load_latest("pgvector", folder), p)
            profile = next(folder.glob("targets/pgvector/*.json"))
            disk = profile.read_text(encoding="utf-8")
            self.assertNotIn(p.api_key, disk)
            self.assertNotIn(p.embedding_api_key, disk)
            data = json.loads(disk)
            data["embedding_url"] = "http://another.example/v1"
            profile.write_text(json.dumps(data), encoding="utf-8")
            moved = read_profile_file("pgvector", profile)
            self.assertEqual((moved.api_key, moved.embedding_api_key), (p.api_key, ""))
            store_target(p, remember_key=False, directory=folder)
            clean = load_latest(p.provider, folder)
            self.assertFalse(clean.api_key or clean.embedding_api_key)

    def test_embedding_probe_sends_only_short_sample_and_its_key(self):
        received = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_POST(self):
                received.append((self.path, self.headers.get("Authorization"),
                                 json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"data":[{"index":0,"embedding":[0.2,0.8]}]}')
        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.handle_request, daemon=True)
            worker.start()
            profile = replace(default_profile("pgvector"), base_url="draft", api_key="store-only",
                              embedding_api_key="model-only", embedding_url=f"http://127.0.0.1:{server.server_port}/v1")
            self.assertEqual(probe_embedding(profile), 2)
            worker.join(5)
        self.assertEqual(received, [("/v1/embeddings", "Bearer model-only", {
            "model": "bge-m3", "input": ["连接测试"], "encoding_format": "float"})])

    def test_storage_probe_does_not_require_a_configured_embedding_service(self):
        received = []
        class Storage(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                received.append((self.path, self.headers.get("api-key"), self.headers.get("Authorization")))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"status":"ok","result":{"config":{}}}')
        with HTTPServer(("127.0.0.1", 0), Storage) as server:
            worker = threading.Thread(target=server.handle_request, daemon=True)
            worker.start()
            profile = replace(default_profile("qdrant"), base_url=f"http://127.0.0.1:{server.server_port}",
                              api_key="store-only", embedding_url="unfinished", embedding_api_key="model-only")
            self.assertIn("Qdrant", probe_connection(profile))
            worker.join(5)
        self.assertEqual(received, [("/collections/knowledge", "store-only", None)])

    def test_desktop_job_only_transmits_credentials_in_child_environment(self):
        from ragflow_kb_builder.desktop_jobs import run_batch
        from ragflow_kb_builder.desktop_sources import SourceQueue

        p = replace(default_profile("pgvector"), api_key="fake-store-auth", embedding_api_key="fake-model-auth")
        q = SourceQueue()
        q.add_text("说明", "离线样本")
        lines = []
        def run(config_path, inputs, provider, offline, on_line, env, provenance):
            self.assertEqual(env, profile_environment(p))
            contents = config_path.read_text(encoding="utf-8")
            for secret in (p.api_key, p.embedding_api_key):
                self.assertNotIn(secret, contents)
            on_line(p.api_key + " " + p.embedding_api_key)
            return 1
        with tempfile.TemporaryDirectory() as temp, patch("ragflow_kb_builder.desktop_jobs.run_cli", side_effect=run):
            result = run_batch(q.items, p, False, lines.append, home=Path(temp))
            self.assertEqual(result.exit_code, 1)
            for path in result.directory.rglob("*"):
                if path.is_file():
                    self.assertNotIn(p.api_key.encode(), path.read_bytes())
                    self.assertNotIn(p.embedding_api_key.encode(), path.read_bytes())
        self.assertIn("•••••• ••••••", lines)

    def test_search_connects_using_profile_and_ranks_original_source(self):
        p = default_profile("qdrant")
        with patch("ragflow_kb_builder.vector_ingestion.VectorProvider", autospec=True) as make:
            make.return_value.retrieve.return_value = [
                {"document_name": "手册.md", "document_id": "sample", "content": "样本片段", "score": .9}]
            result = search_knowledge(p, "问题", 5, "手册.md")
        self.assertEqual(result["first_relevant_rank"], 1)
        self.assertEqual(make.call_args.args[:3], (p.provider, p.target_config(), p.embedding_config()))
        make.return_value.close.assert_called_once()


class DirectFormTests(unittest.TestCase):
    def test_form_switch_mask_endpoint_changes_and_compact_layout(self):
        try:
            import tkinter as tk
            from tkinter import ttk
            from ragflow_kb_builder.desktop import Workbench
        except ImportError:
            self.skipTest("Tk is unavailable")
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        env = patch.dict(os.environ, {"XDG_CONFIG_HOME": sandbox.name, "LOCALAPPDATA": sandbox.name})
        env.start()
        self.addCleanup(env.stop)
        root.attributes("-alpha", 0)
        app = Workbench(root, Path(sandbox.name))
        root.geometry("790x610+0+0")
        def wait():
            until = time.monotonic() + 6
            while app.busy and time.monotonic() < until:
                root.update()
                time.sleep(.01)
            self.assertFalse(app.busy)
            root.update()
        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)
        app.navigate(1)
        wait()
        combo = next(w for w in widgets(root) if isinstance(w, ttk.Combobox) and w.get() == "RAGFlow")
        combo.set("PostgreSQL / pgvector")
        combo.event_generate("<<ComboboxSelected>>")
        wait()
        self.assertEqual(app._selected_profile(), default_profile("pgvector"))
        for key in ("api_key", "embedding_api_key"):
            app.fields[key].set(key + "-example")
        self.assertEqual([w.cget("show") for w in (app.secret_entry, app.embedding_secret_entry)], ["•", "•"])
        self.assertNotEqual(app.secret_entry.winfo_rootx(), app.embedding_secret_entry.winfo_rootx())
        for button in ("测试存储连接", "测试嵌入", "试查知识库", "保存连接"):
            widget = next(w for w in widgets(root) if isinstance(w, ttk.Button) and w.cget("text") == button)
            self.assertLess(widget.winfo_rootx() + widget.winfo_width(), root.winfo_rootx() + root.winfo_width())
        app.fields["embedding_url"].set("http://model.example/v1")
        self.assertEqual(app.fields["embedding_api_key"].get(), "")
        self.assertEqual(app.fields["api_key"].get(), "api_key-example")
        app.fields["embedding_api_key"].set("new-model-secret")
        app.fields["base_url"].set("postgresql://operator@other.example/db")
        self.assertEqual(app.fields["api_key"].get(), "")
        self.assertEqual(app.fields["embedding_api_key"].get(), "new-model-secret")
        combo = next(w for w in widgets(root) if isinstance(w, ttk.Combobox) and w.get().startswith("PostgreSQL"))
        combo.set("Qdrant")
        combo.event_generate("<<ComboboxSelected>>")
        wait()
        self.assertEqual(app._selected_profile(), default_profile("qdrant"))
        previous = "qdrant"
        for name in ("elasticsearch", "opensearch", "milvus", "chroma", "fastgpt", "dify", "weknora"):
            with self.subTest(provider=name):
                app.fields["api_key"].set("previous-key")
                combo = next(w for w in widgets(root) if isinstance(w, ttk.Combobox)
                             and w.get() == PROVIDER_LABELS[previous])
                combo.set(PROVIDER_LABELS[name])
                combo.event_generate("<<ComboboxSelected>>")
                wait()
                self.assertEqual(app._selected_profile(), default_profile(name))
                previous = name

    def test_explicit_provider_demo_launch_uses_new_credentials_and_real_sample_files(self):
        try:
            import tkinter as tk
            from tkinter import ttk
            from ragflow_kb_builder.desktop import run_desktop
        except ImportError:
            self.skipTest("Tk is unavailable")
        captured = []
        def inspect(root):
            root.attributes("-alpha", 0)
            root.withdraw()
            try:
                until = time.monotonic() + 6
                while time.monotonic() < until:
                    root.update()
                    visible = []
                    pending = [root]
                    while pending:
                        item = pending.pop()
                        pending.extend(item.winfo_children())
                        if isinstance(item, (tk.Label, ttk.Combobox)):
                            visible.append(item)
                    if any(isinstance(w, tk.Label) and "新增 4 项" in w.cget("text") for w in visible):
                        captured.append([w.get() for w in visible if isinstance(w, ttk.Combobox)])
                        break
                    time.sleep(.01)
            finally:
                root.destroy()
        with patch("ragflow_kb_builder.desktop.load_latest", side_effect=AssertionError("read saved credentials")), \
             patch.object(tk.Tk, "mainloop", inspect):
            try:
                code = run_desktop(Path(__file__).resolve().parents[1], demo=True, provider="pgvector")
            except tk.TclError as exc:
                if "display" in str(exc).lower():
                    self.skipTest(str(exc))
                raise
        self.assertEqual(code, 0)
        self.assertEqual(captured, [["PostgreSQL / pgvector"]])
