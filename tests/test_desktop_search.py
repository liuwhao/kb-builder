"""Exercise the desktop search against read-only loopback knowledge APIs."""

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.desktop_profiles import Profile
from ragflow_kb_builder.desktop_search import search_knowledge


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, payload, code=200):
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.requests.append(("GET", urlsplit(self.path).path))
        self.answer({"code": 0, "data": self.server.datasets})

    def do_POST(self):
        self.server.requests.append(("POST", self.path))
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/v1/retrieval":
            assert body["dataset_ids"] == ["test"] and body["question"] == "交接" and body["page_size"] == 3
            self.answer({"code": 0, "data": {"chunks": [{"id": "s", "document_id": "doc", "document_keyword": "交接.md",
                                                         "content": "登记", "similarity": 0.82}]}})
        elif self.path == "/datasets/test/retrieve":
            assert self.headers.get("Authorization") == "Bearer example-token" and body["query"] == "交接"
            self.answer({"records": [{"score": 0.82, "segment": {"id": "s", "content": "登记",
                         "document": {"id": "doc", "name": "交接.md"}}}]})
        elif self.path == "/api/v1/knowledge-bases/test/hybrid-search":
            assert self.headers.get("X-API-Key") == "example-token" and body["match_count"] == 3
            self.answer({"data": [{"id": "s", "knowledge_id": "doc", "knowledge_filename": "交接.md",
                                   "content": "登记", "score": 0.82}]})
        else:
            self.answer({}, 404)


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.requests = []
        self.server.datasets = [{"id": "test", "name": "已有知识库"}]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def test_live_retrieval_profiles_and_evidence(self):
        for platform in ("ragflow", "dify", "weknora"):
            with self.subTest(platform=platform):
                profile = Profile(provider=platform, base_url=self.url, api_key="example-token",
                                  dataset="已有知识库" if platform == "ragflow" else "test")
                result = search_knowledge(profile, "交接", 3, "交接.md")
                self.assertEqual(result["first_relevant_rank"], 1)
                self.assertEqual(result["hits"][0]["content"], "登记")
                self.assertEqual(result["hits"][0]["score"], 0.82)
        self.assertEqual(len(self.server.requests), 4)

    def test_missing_ragflow_target_never_creates_it(self):
        self.server.datasets = []
        profile = Profile(base_url=self.url, api_key="example-token", dataset="未知库")
        with self.assertRaisesRegex(ValueError, "已有知识库"):
            search_knowledge(profile, "交接", 5)
        self.assertEqual(self.server.requests, [("GET", "/api/v1/datasets")])
