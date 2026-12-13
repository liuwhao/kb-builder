"""Run the public CLI in fresh processes against local knowledge-API fixtures."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml


PROJECT = Path(__file__).resolve().parents[1]


class KnowledgeFixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, code, data):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        server = self.server
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/v1/datasets/kb/retrieve":
            self.reply(200, {"records": [{"score": 0.9, "segment": {
                "id": "chunk-1", "document_id": "doc-1", "content": "handover at noon"
            }}]})
        elif self.path == "/api/v1/knowledge-bases/kb/hybrid-search":
            self.reply(200, {"success": True, "data": [{
                "id": "chunk-1", "knowledge_id": "doc-1", "content": "handover at noon", "score": 0.8,
            }]})
        elif self.path == "/api/core/dataset/searchTest":
            assert json.loads(body)["datasetId"] == "kb"
            self.reply(200, {"code": 200, "data": {"list": [
                {"collectionId": "doc-1", "datasetId": "kb", "_id": "chunk-1", "q": "handover at noon",
                 "sourceName": "schedule.md", "score": [{"value": 0.9}]}]}})
        elif self.path in {"/v1/datasets/kb/document/create-by-file", "/api/v1/knowledge-bases/kb/knowledge/file",
                           "/api/core/dataset/collection/create/localFile"}:
            # Parse the actual wire content as multipart, including file bytes.
            form = BytesParser(policy=policy.default).parsebytes(
                f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode() + body
            )
            file = next(p for p in form.iter_parts() if p.get_param("name", header="content-disposition") == "file")
            name = file.get_filename()
            server.uploads.append((name, file.get_payload(decode=True)))
            if name == "bad.txt":
                self.reply(400, {"message": "file rejected"})
                return
            if server.lose_receipt:
                self.reply(503, {"message": "worker unavailable after accept"})
                return
            number = len(server.uploads)
            document = {"id": f"doc-{number}"}
            if self.path.startswith("/api/core/"):
                assert self.headers.get("Authorization") == "Bearer local-test-key"
                part = next(p for p in form.iter_parts() if p.get_param("name", header="content-disposition") == "data")
                assert json.loads(part.get_payload(decode=True))["datasetId"] == "kb"
                self.reply(200, {"code": 200, "data": {"collectionId": document["id"]}})
            elif self.path.startswith("/v1/"):
                self.reply(200, {"document": document, "batch": f"batch-{number}"})
            else:
                self.reply(200, {"success": True, "data": document})
        else:
            self.reply(404, {})

    def do_GET(self):
        self.server.polls.append(self.path)
        parts = self.path.split("/")
        if self.path.startswith("/v1/datasets/kb/documents/batch-") and parts[-1] == "indexing-status":
            doc_id = parts[-2].replace("batch-", "doc-")
            self.reply(200, {"data": [{"id": doc_id, "indexing_status": "completed"}]})
        elif self.path == "/api/core/dataset/collection/detail?id=doc-1":
            self.reply(200, {"code": 200, "data": {"_id": "doc-1", "datasetId": "kb",
                                                  "trainingAmount": 0, "indexAmount": 1}})
        elif self.path.startswith("/api/v1/knowledge/doc-"):
            self.reply(200, {"success": True, "data": {
                "id": parts[-1], "knowledge_base_id": "kb", "parse_status": "completed"
            }})
        else:
            self.reply(404, {})


class RemoteBuildTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), KnowledgeFixture)
        self.server.uploads = []
        self.server.polls = []
        self.server.lose_receipt = False
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sources = self.root / "input_files"
        self.sources.mkdir()
        self.config = self.root / "config.yaml"
        self.config.write_text(yaml.safe_dump({"retrieval_test": {
            "questions": ["When is handover?"], "expected_sources": {"When is handover?": ["doc-1"]},
        }}), encoding="utf-8")

    def cli(self, provider, *args, code=0):
        base = f"http://127.0.0.1:{self.server.server_port}"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("KB_BUILDER_", "DIFY_", "WEKNORA_"))}
        env.update(NO_PROXY="127.0.0.1", PYTHONUTF8="1")
        env.update({f"{provider.upper()}_BASE_URL": f"{base}/v1" if provider == "dify" else base,
                    f"{provider.upper()}_API_KEY": "local-test-key", f"{provider.upper()}_DATASET_ID": "kb"})
        exe = os.environ.get("KB_TEST_CLI_EXE")
        entry = [str(Path(exe).resolve())] if exe else [sys.executable, str(PROJECT / "build_kb.py")]
        result = subprocess.run(
            [*entry, "--config", str(self.config),
             "--provider", provider, *args], cwd=self.root, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(result.returncode, code, result.stdout)
        return self.read_report("build_report")

    def read_report(self, name):
        return json.loads((self.root / "reports" / f"{name}.json").read_text(encoding="utf-8"))

    def run_resume_flow(self, provider):
        (self.sources / "schedule.csv").write_text("Team,Shift\nSupport,noon\n", encoding="utf-8")
        submitted = self.cli(provider, "--no-wait")
        self.assertEqual(submitted["summary"]["upload_success_count"], 1)
        self.assertEqual(submitted["details"][0]["parse_status"], "TRIGGERED")
        self.assertEqual(len(self.server.polls), 0)
        # File was actually preprocessed before crossing the HTTP boundary.
        self.assertTrue(self.server.uploads[0][0].endswith(".md"))
        self.assertIn(b"noon", self.server.uploads[0][1])

        resumed = self.cli(provider, "--wait", "--retrieval-test")
        self.assertEqual(resumed["details"][0]["upload_status"], "resumed")
        self.assertEqual(resumed["details"][0]["parse_status"], "DONE")
        self.assertEqual(len(self.server.polls), 1)
        retrieval = self.read_report("retrieval_report")
        self.assertEqual(retrieval["summary"]["mrr_at_k"], 1.0)
        self.assertEqual(retrieval["results"][0]["hits"][0]["content"], "handover at noon")
        skipped = self.cli(provider, "--wait")
        self.assertEqual(skipped["details"][0]["upload_status"], "skipped_duplicate")
        self.assertEqual(len(self.server.uploads), 1)
        self.assertEqual(len(self.server.polls), 1)

    def test_fastgpt_resume_and_retrieval(self):
        self.run_resume_flow("fastgpt")

    def test_dify_resume_and_retrieval(self):
        self.run_resume_flow("dify")

    def test_weknora_resume_and_retrieval(self):
        self.run_resume_flow("weknora")

    def test_changed_bytes_and_partial_failure(self):
        source = self.sources / "good.txt"
        source.write_text("version one", encoding="utf-8")
        self.cli("weknora")
        source.write_text("version two", encoding="utf-8")
        (self.sources / "bad.txt").write_text("unsupported content", encoding="utf-8")
        report = self.cli("weknora", "--wait", code=1)
        self.assertEqual(report["summary"]["upload_failed_count"], 1)
        self.assertEqual(report["summary"]["parse_done_count"], 1)
        self.assertIn(("good.txt", b"version two"), self.server.uploads)
        self.assertEqual(len(self.server.uploads), 3)

    def test_unconfirmed_submission_needs_explicit_rebuild(self):
        (self.sources / "guide.txt").write_text("temporary example", encoding="utf-8")
        self.server.lose_receipt = True
        self.cli("dify", "--wait", code=1)
        self.server.lose_receipt = False
        refused = self.cli("dify", "--wait", code=1)
        self.assertIn("--rebuild", refused["details"][0]["error_message"])
        self.assertEqual(len(self.server.uploads), 1)
        rebuilt = self.cli("dify", "--wait", "--rebuild")
        self.assertEqual(rebuilt["summary"]["parse_done_count"], 1)
        self.assertEqual(len(self.server.uploads), 2)
