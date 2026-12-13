"""End-to-end chunk reuse with a loopback embedding API and disposable real databases.

Set KB_TEST_<PROVIDER>_URL for each disposable store. Set KB_TEST_VECTOR_EXE
to exercise a frozen executable instead of the source CLI.
"""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragflow_kb_builder.config import KnowledgeAPIConfig
from ragflow_kb_builder.qdrant_store import QdrantStore
from ragflow_kb_builder.vector_text import split_text


class Embeddings(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/v1/embeddings"
        texts = request["input"]
        self.server.inputs.extend(texts)
        rows = [{"index": i, "embedding": list(hashlib.sha256(t.encode()).digest()[:8])} for i, t in enumerate(texts)]
        data = json.dumps({"data": rows}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class IncrementalCliTests(unittest.TestCase):
    def run_backend(self, provider, url, key):
        target = "kb" + uuid4().hex[:12]
        if provider == "qdrant":
            store = QdrantStore(KnowledgeAPIConfig(url, key, target))
            self.addCleanup(store.close)
            self.addCleanup(store._call, "DELETE", store._route(target), allow=(404,))
        elif provider in {"elasticsearch", "opensearch", "chroma", "milvus"}:
            from ragflow_kb_builder.vector_ingestion import create_store
            store = create_store(provider, KnowledgeAPIConfig(url, key, target))
            self.addCleanup(store.close)
            if provider == "milvus":
                self.addCleanup(store.call, "collections/drop", {})
            elif provider == "chroma":
                self.addCleanup(store.request, "DELETE", store.collections + "/" + target, missing=True)
            else:
                self.addCleanup(store.request, "DELETE", "/" + target, missing=True)
            self.assertTrue(store.probe())
        else:
            import psycopg
            def clean_pg():
                with psycopg.connect(url, password=key or None) as database:
                    if database.execute("SELECT to_regclass('kb_builder.collections')").fetchone()[0]:
                        database.execute("DELETE FROM kb_builder.chunks WHERE collection=%s", (target,))
                        database.execute("DELETE FROM kb_builder.collections WHERE name=%s", (target,))
            self.addCleanup(clean_pg)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Embeddings)
        server.inputs = []
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "input").mkdir()
            question = "Find the current document"
            config = {"provider": provider, provider: {"base_url": url, "dataset_id": target},
                      "paths": {"input_dir": "input", "report_dir": "reports", "processed_dir": "processed",
                                "log_dir": "logs", "state_dir": "state"},
                      "retrieval_test": {"questions": [question], "expected_sources": {question: ["guide.md"]}, "top_k": 3},
                      "embedding": {"base_url": f"http://127.0.0.1:{server.server_port}/v1", "model": "demo"}}
            config_path = base / "settings.yaml"
            config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if not k.startswith(
                ("KB_BUILDER_", "PGVECTOR_", "QDRANT_", "EMBEDDING_", "RAGFLOW_", "DIFY_", "WEKNORA_",
                 "ELASTICSEARCH_", "OPENSEARCH_", "CHROMA_", "MILVUS_", "FASTGPT_"))}
            env.update({provider.upper() + "_API_KEY": key, "PYTHONIOENCODING": "utf-8", "NO_PROXY": "127.0.0.1,localhost"})
            exe = os.environ.get("KB_TEST_VECTOR_EXE") or os.environ.get("KB_TEST_CLI_EXE")
            entry = [str(Path(exe).resolve())] if exe else [sys.executable, str(ROOT / "build_kb.py")]
            a = "甲" * 1200 + "乙" * 1080 + "丙" * 1080
            b = a[:600] + "丁" + a[601:]
            cases = ((a, 3, 0), (b, 1, 2), (b, 0, 3), (b, 3, 0), (a, 1, 2), (a[:1200], 0, 1))
            for pos, (body, fresh, reused) in enumerate(cases):
                (base / "input" / "guide.md").write_text(body, encoding="utf-8")
                server.inputs.clear()
                command = [*entry, "--config", str(config_path), "--retrieval-test"]
                if pos == 3:
                    command.append("--rebuild")
                result = subprocess.run(command, cwd=base, env=env, capture_output=True, encoding="utf-8",
                                        errors="replace", timeout=120, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-2500:])
                payload = json.loads((base / "reports" / "build_report.json").read_bytes())
                row, = payload["details"]
                for section in (row, payload["summary"]):
                    self.assertEqual((section["embedded_chunk_count"], section["reused_chunk_count"]), (fresh, reused))
                current = list(split_text(body))
                self.assertEqual(row["chunk_count"], len(current))
                self.assertEqual(server.inputs, current[:fresh] + [question])
                evaluation = json.loads((base / "reports" / "retrieval_report.json").read_bytes())
                self.assertEqual(evaluation["summary"]["hit_rate_at_k"], 1.0)
                hits = evaluation["results"][0]["hits"]
                self.assertCountEqual([hit["content"] for hit in hits], current)
                self.assertEqual({hit["document_id"] for hit in hits}, {row["document_id"]})

    @unittest.skipUnless(os.environ.get("KB_TEST_PGVECTOR_URL"), "requires disposable PostgreSQL")
    def test_pgvector(self):
        self.run_backend("pgvector", os.environ["KB_TEST_PGVECTOR_URL"], os.environ.get("KB_TEST_PGVECTOR_PASSWORD", ""))

    @unittest.skipUnless(os.environ.get("KB_TEST_QDRANT_URL"), "requires disposable Qdrant")
    def test_qdrant(self):
        self.run_backend("qdrant", os.environ["KB_TEST_QDRANT_URL"], os.environ.get("KB_TEST_QDRANT_KEY", ""))

    @unittest.skipUnless(os.environ.get("KB_TEST_ELASTICSEARCH_URL"), "requires disposable elasticsearch")
    def test_elasticsearch(self):
        self.run_backend("elasticsearch", os.environ["KB_TEST_ELASTICSEARCH_URL"], os.environ.get("KB_TEST_ELASTICSEARCH_KEY", ""))

    @unittest.skipUnless(os.environ.get("KB_TEST_OPENSEARCH_URL"), "requires disposable opensearch")
    def test_opensearch(self):
        self.run_backend("opensearch", os.environ["KB_TEST_OPENSEARCH_URL"], os.environ.get("KB_TEST_OPENSEARCH_KEY", ""))

    @unittest.skipUnless(os.environ.get("KB_TEST_CHROMA_URL"), "requires disposable chroma")
    def test_chroma(self):
        self.run_backend("chroma", os.environ["KB_TEST_CHROMA_URL"], os.environ.get("KB_TEST_CHROMA_KEY", ""))

    @unittest.skipUnless(os.environ.get("KB_TEST_MILVUS_URL"), "requires disposable milvus")
    def test_milvus(self):
        self.run_backend("milvus", os.environ["KB_TEST_MILVUS_URL"], os.environ.get("KB_TEST_MILVUS_KEY", ""))
