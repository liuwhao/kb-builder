"""Desktop profile validation, encrypted key lifecycle and read-only HTTP probe contracts."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.desktop_profiles import (
    Profile, ProfileError, can_remember_key, load_profile, probe_connection, profile_environment,
    save_profile, validate_profile,
)


class ProfileTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        self.profile = Profile("ragflow", "http://127.0.0.1:9380/", "开发资料", "bge-m3@Ollama", api_key="demo-key-1")

    def test_memory_only_and_defaults(self):
        self.assertEqual(load_profile("dify", directory=self.directory).base_url, "https://api.dify.ai/v1")
        self.assertNotIn(self.profile.api_key, repr(self.profile))
        save_profile(self.profile, directory=self.directory)
        saved = (self.directory / "ragflow.json").read_text(encoding="utf-8")
        self.assertNotIn(self.profile.api_key, saved)
        self.assertNotIn("protected_key", saved)
        stored = load_profile("ragflow", directory=self.directory)
        self.assertEqual(stored.dataset, self.profile.dataset)
        self.assertEqual(stored.api_key, "")
        self.assertEqual(self.profile.api_key, "demo-key-1")
        self.assertFalse((self.directory / "dify.json").exists())

    @unittest.skipUnless(os.name == "nt", "Windows user-scope DPAPI")
    def test_real_dpapi_roundtrip_clearing_and_endpoint_tamper(self):
        self.assertTrue(can_remember_key())
        save_profile(self.profile, remember_key=True, directory=self.directory)
        path = self.directory / "ragflow.json"
        self.assertNotIn(self.profile.api_key.encode(), path.read_bytes())
        record = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(record["protected_key"])
        self.assertEqual(load_profile("ragflow", directory=self.directory).api_key, self.profile.api_key)
        record["base_url"] = "https://wrong-endpoint.invalid"
        path.write_text(json.dumps(record), encoding="utf-8")
        changed = load_profile("ragflow", directory=self.directory)
        self.assertEqual(changed.base_url, record["base_url"])
        self.assertEqual(changed.api_key, "")
        save_profile(self.profile, remember_key=True, directory=self.directory)
        save_profile(self.profile, remember_key=False, directory=self.directory)
        self.assertNotIn("protected_key", path.read_text(encoding="utf-8"))

    def test_no_plaintext_fallback_when_remember_unavailable(self):
        with patch("ragflow_kb_builder.desktop_profiles.can_remember_key", return_value=False):
            with self.assertRaises(ProfileError):
                save_profile(self.profile, remember_key=True, directory=self.directory)
            self.assertFalse((self.directory / "ragflow.json").exists())

    def test_validation_and_child_env(self):
        validate_profile(self.profile)
        self.assertEqual(profile_environment(self.profile), {
            "RAGFLOW_BASE_URL": "http://127.0.0.1:9380", "RAGFLOW_DATASET_NAME": "开发资料",
            "RAGFLOW_EMBEDDING_MODEL": "bge-m3@Ollama", "RAGFLOW_API_VERSION": "0.x", "RAGFLOW_API_KEY": "demo-key-1",
        })
        validate_profile(Profile(), offline=True)
        for field, value in [("api_key", ""), ("dataset", ""), ("model", ""), ("model", "bge@"), ("api_version", "9"),
                             ("provider", "../any"), ("base_url", "file:///tmp/x"), ("base_url", "https://a@x"),
                             ("base_url", "https://a:70000"), ("base_url", "https://a?key=leak"),
                             ("api_key", "first\r\nsecond"), ("base_url", "http://localhost:8080/api/v1")]:
            with self.subTest(field=field, value=value), self.assertRaises(ProfileError):
                validate_profile(replace(self.profile, **{field: value}))
        p = Profile("weknora", "http://localhost:8080", "kb-x", api_key="test-key")
        self.assertEqual(profile_environment(p)["WEKNORA_DATASET_ID"], "kb-x")
        with self.assertRaises(ProfileError):
            validate_profile(replace(p, dataset="/api/v1/knowledge-bases/x"))

    def test_bad_or_interrupted_save_preserves_previous_settings(self):
        save_profile(self.profile, directory=self.directory)
        with patch("ragflow_kb_builder.desktop_profiles.os.replace", side_effect=OSError("write failed")):
            with self.assertRaises(ProfileError):
                save_profile(replace(self.profile, dataset="changed"), directory=self.directory)
        self.assertEqual(load_profile("ragflow", directory=self.directory).dataset, "开发资料")
        self.assertEqual(len(list(self.directory.iterdir())), 1)


class ProbeHandler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.received.append((self.path, self.headers))
        code, data = self.server.answer
        self.send_response(code)
        self.send_header("Location", "/redirect-target")
        self.end_headers()
        self.wfile.write(json.dumps(data).encode())


class ProbeTests(unittest.TestCase):
    def setUp(self):
        server = HTTPServer(("127.0.0.1", 0), ProbeHandler)
        server.received = []
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)
        self.server = server
        self.base = f"http://127.0.0.1:{server.server_port}"

    def test_scoped_metadata_gets_and_all_datasets_list(self):
        for provider, dataset, route, response in [
            ("ragflow", "测试", "/api/v1/datasets", {"code": 0, "data": [{"name": "测试"}]}),
            ("dify", "kb-1", "/v1/datasets/kb-1", {"id": "kb-1", "name": "Example"}),
            ("dify", "", "/v1/datasets", {"data": []}),
            ("weknora", "kb-1", "/api/v1/knowledge-bases/kb-1", {"success": True, "data": {"id": "kb-1"}}),
        ]:
            self.server.answer = (200, response)
            p = Profile(provider, self.base + ("/v1" if provider == "dify" else ""), dataset, api_key="fixture-key")
            self.assertIn("可读取", probe_connection(p))
            request, headers = self.server.received[-1]
            self.assertEqual(urlsplit(request).path, route)
            if provider == "ragflow":
                self.assertEqual(parse_qs(urlsplit(request).query)["name"], ["测试"])
            if provider == "weknora":
                self.assertEqual(headers["X-API-Key"], "fixture-key")
            else:
                self.assertEqual(headers["Authorization"], "Bearer fixture-key")

    def test_redirect_wrong_id_and_denied_probe(self):
        p = Profile("dify", self.base + "/v1", "kb", api_key="sensitive-test-key")
        for code, data in [(302, {}), (401, {}), (403, {}), (404, {}), (500, {}), (200, {"id": "other"})]:
            with self.subTest(code=code):
                self.server.answer = (code, data)
                count = len(self.server.received)
                with self.assertRaises(ProfileError) as caught:
                    probe_connection(p)
                self.assertNotIn(p.api_key, str(caught.exception))
                self.assertEqual(len(self.server.received), count + 1)

    def test_new_ragflow_dataset_does_not_claim_write_authority(self):
        self.server.answer = (200, {"code": 0, "data": []})
        self.assertIn("未找到", probe_connection(Profile("ragflow", self.base, "new", api_key="test")))
