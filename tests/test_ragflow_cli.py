"""Run the public CLI against a stateful RAGFlow server on loopback."""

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
from urllib.parse import parse_qs, urlsplit


ROOT = Path(__file__).resolve().parents[1]
DATASETS = "/api/v1/datasets"
DOCS = DATASETS + "/kb/documents"


class RagflowStub(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def reply(self, data=None, status=200):
        body = json.dumps({"code": 0 if status == 200 else 1, "data": data}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", "0")))

    def dispatch(self):
        state = self.server
        path = urlsplit(self.path).path
        if self.headers.get("Authorization") != "Bearer fixture-token":
            return self.reply(status=403)
        if self.command == "GET" and path == DATASETS:
            return self.reply([state.dataset] if state.dataset else [])
        if self.command == "GET" and path == DOCS:
            # A RUNNING document transitions to DONE after a separate poll.
            query = parse_qs(urlsplit(self.path).query)
            page = int(query["page"][0])
            size = int(query["page_size"][0])
            state.document_pages.append(page)
            start = 0 if state.ignore_page else (page - 1) * size
            docs = [dict(doc) for doc in list(state.docs.values())[start:start + size]]
            for doc in state.docs.values():
                if doc["run"] == "RUNNING":
                    doc.update(run="DONE", chunk_count=4)
                elif doc["run"] in {"SCHEDULE", 5}:
                    doc.update(run=3, chunk_count=4)
            return self.reply({"docs": docs, "total": len(docs)})
        body = self.read_body()
        if self.command == "POST" and path == DOCS:
            form = BytesParser(policy=policy.default).parsebytes(
                f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode() + body
            )
            parts = list(form.iter_parts())
            if len(parts) != 1 or parts[0].get_param("name", header="content-disposition") != "file":
                return self.reply(status=400)
            name = parts[0].get_filename()
            if parts[0].get_payload(decode=True) != ("# " + name).encode():
                return self.reply(status=400)
            doc_id = "doc-" + name
            doc = {"id": doc_id, "name": name, "run": "UNSTART", "chunk_count": 0}
            state.docs[doc_id] = doc
            state.uploads.append(name)
            return self.reply([doc])

        data = json.loads(body) if body else {}
        if self.command == "POST" and path == DATASETS:
            state.dataset = dict(data, id="kb")
            return self.reply(state.dataset)
        if path.startswith(DOCS + "/") and self.command in {"PATCH", "PUT"}:
            state.updates.append((self.command, path.rsplit("/", 1)[1], data))
            if path == DOCS + "/doc-a.md" and state.update_error:
                body = json.dumps({"code": state.update_error, "message": "fixture-token rejected"}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            return self.reply()
        if self.command == "POST" and path == DATASETS + "/kb/chunks":
            ids = data["document_ids"]
            state.batches.append(ids)
            for doc_id in ids:
                state.docs[doc_id]["run"] = "FAIL" if doc_id == state.failing_doc else "RUNNING"
            return self.reply()
        if self.command == "POST" and path == "/api/v1/retrieval":
            state.queries.append(data)
            if state.malformed_retrieval:
                return self.reply({})
            return self.reply({"chunks": [{"id": "chunk1", "document_id": "doc-a.md",
                                          "document_keyword": "a.md", "content": "a"}]})
        return self.reply(status=404)

    do_GET = do_POST = do_PUT = do_PATCH = dispatch


class RagflowCliTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.input = self.work / "input_files"
        self.input.mkdir()
        for name in ["a.md", "b.md", "c.md"]:
            (self.input / name).write_bytes(("# " + name).encode())

        server = self.server = ThreadingHTTPServer(("127.0.0.1", 0), RagflowStub)
        server.dataset = None
        server.docs = {}
        server.document_pages = []
        server.ignore_page = False
        server.uploads = []
        server.batches = []
        server.updates = []
        server.queries = []
        server.failing_doc = None
        server.update_error = None
        server.malformed_retrieval = False
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def run_build(self, version, expected=0):
        url = "http://127.0.0.1:" + str(self.server.server_port)
        config = {
            "ragflow": {"api_version": version, "dataset_name": "fixture", "embedding_model": "test@local"},
            "upload": {"poll_interval_seconds": 1, "max_wait_minutes": 1},
            "retrieval_test": {"questions": ["Find a"], "expected_sources": {"Find a": ["a.md"]}, "top_k": 3},
        }
        path = self.work / "test.yaml"
        path.write_text(json.dumps(config), encoding="utf-8")
        # Override inherited service and proxy settings before starting the real CLI.
        env = {k: v for k, v in os.environ.items() if not k.startswith(("RAGFLOW_", "KB_BUILDER_"))}
        env.update(RAGFLOW_BASE_URL=url, RAGFLOW_API_KEY="fixture-token",
                   NO_PROXY="*", no_proxy="*", PYTHONIOENCODING="utf-8")
        exe = os.environ.get("KB_TEST_CLI_EXE")
        entry = [str(Path(exe).resolve())] if exe else [sys.executable, str(ROOT / "build_kb.py")]
        result = subprocess.run(
            [*entry, "--config", str(path), "--provider", "ragflow",
             "--wait", "--parse-batch-size", "2", "--retrieval-test"],
            cwd=self.work, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=90,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        report_dir = self.work / "reports"
        self.assertTrue((report_dir / "build_report.html").is_file())
        self.assertTrue((report_dir / "build_report.xlsx").is_file())
        report = json.loads((report_dir / "build_report.json").read_text(encoding="utf-8"))
        retrieval_path = report_dir / "retrieval_report.json"
        evaluation = json.loads(retrieval_path.read_bytes()) if retrieval_path.exists() else None
        return report, evaluation

    def assert_pipeline(self, version):
        report, evaluation = self.run_build(version)
        server = self.server
        self.assertEqual(server.dataset["embedding_model"], "test@local")
        if version == "1.0":
            self.assertEqual(server.dataset["parse_type"], 1)
            self.assertEqual(server.dataset["parser_id"], "general")
            self.assertNotIn("chunk_method", server.dataset)
        else:
            self.assertEqual(server.dataset["chunk_method"], "naive")
            self.assertNotIn("language", server.dataset)  # v0.19 rejects unknown dataset fields.
            self.assertNotIn("parser_id", server.dataset)
        self.assertCountEqual(server.uploads, ["a.md", "b.md", "c.md"])
        self.assertEqual([len(batch) for batch in server.batches], [2, 1])
        self.assertEqual({doc for batch in server.batches for doc in batch}, set(server.docs))
        self.assertEqual(len(server.updates), 3)
        for method, doc, data in server.updates:
            self.assertEqual(method, "PATCH" if version == "1.0" else "PUT")
            self.assertEqual(data["chunk_method"], "naive")
            self.assertEqual(data["meta_fields"]["original_file"], server.docs[doc]["name"])
        self.assertEqual(report["summary"]["parse_done_count"], 3)
        self.assertEqual([r["chunk_count"] for r in report["details"]], [4, 4, 4])
        self.assertEqual(server.queries[0]["dataset_ids"], ["kb"])
        self.assertEqual(server.queries[0]["question"], "Find a")
        self.assertEqual(evaluation["summary"]["hit_rate_at_k"], 1.0)

        repeat, _ = self.run_build(version)
        self.assertEqual(len(server.uploads), 3)
        self.assertEqual(len(server.batches), 2)
        self.assertEqual(len(server.updates), 3)
        self.assertEqual({r["upload_status"] for r in repeat["details"]}, {"skipped_duplicate"})

    def test_v0_lifecycle_and_repeat(self):
        self.assert_pipeline("0.x")

    def test_v1_lifecycle_and_repeat(self):
        self.assert_pipeline("1.0")

    def test_partial_index_failure_returns_nonzero_and_reports_good_documents(self):
        self.server.failing_doc = "doc-b.md"
        report, _ = self.run_build("0.x", expected=1)
        self.assertEqual(report["summary"]["parse_done_count"], 2)
        self.assertEqual(report["summary"]["parse_fail_count"], 1)
        failed = [row for row in report["details"] if row["parse_status"] == "FAIL"]
        self.assertEqual([r["document_name"] for r in failed], ["b.md"])

    def test_invalid_retrieval_result_returns_nonzero_even_after_parsing(self):
        self.server.malformed_retrieval = True
        report, evaluation = self.run_build("1.0", expected=1)
        self.assertEqual(report["summary"]["parse_done_count"], 3)
        self.assertEqual(evaluation["summary"]["failed_query_count"], 1)

    def test_wait_observes_existing_jobs_without_mutating_same_name_documents(self):
        server = self.server
        server.dataset = {"id": "kb", "name": "fixture", "embedding_model": "test@local"}
        for name, status in [("a.md", "UNSTART"), ("b.md", "RUNNING"), ("c.md", "FAIL")]:
            server.docs["doc-" + name] = {"id": "doc-" + name, "name": name, "run": status}
        report, _ = self.run_build("0.x", expected=1)
        statuses = {r["document_name"]: r["parse_status"] for r in report["details"]}
        self.assertEqual(statuses, {"a.md": "not_indexed", "b.md": "DONE", "c.md": "FAIL"})
        self.assertFalse(server.uploads or server.updates or server.batches)

    def test_wait_observes_scheduled_documents_and_numeric_run_states(self):
        server = self.server
        server.dataset = {"id": "kb", "name": "fixture", "embedding_model": "test@local"}
        for name, state in [("a.md", "SCHEDULE"), ("b.md", 5), ("c.md", 0)]:
            server.docs["doc-" + name] = {"id": "doc-" + name, "name": name, "run": state, "status": "1"}
        report, _ = self.run_build("1.0", expected=1)
        statuses = {r["document_name"]: r["parse_status"] for r in report["details"]}
        self.assertEqual(statuses, {"a.md": "DONE", "b.md": "DONE", "c.md": "not_indexed"})
        self.assertFalse(server.uploads or server.updates or server.batches)

    def test_invalid_parser_only_fails_its_own_document(self):
        self.server.update_error = 101
        report, _ = self.run_build("1.0", expected=1)
        self.assertEqual(report["summary"]["parse_done_count"], 2)
        self.assertEqual(report["summary"]["upload_failed_count"], 1)
        self.assertNotIn("fixture-token", json.dumps(report))

    def test_authentication_error_in_http_200_stops_subsequent_uploads(self):
        self.server.update_error = 109
        report, _ = self.run_build("1.0", expected=3)
        self.assertEqual(self.server.uploads, ["a.md"])
        self.assertNotIn("fixture-token", json.dumps(report))

    def test_wait_reads_only_as_many_pages_as_needed_to_locate_running_documents(self):
        names = ["a.md", "b.md", "c.md", *(f"archived-{i}.md" for i in range(180))]
        for name in names:
            self.server.docs[name] = {"id": name, "name": name, "run": "RUNNING"}
        report, _ = self.run_build("1.0")
        self.assertEqual(report["summary"]["parse_done_count"], 3)
        self.assertEqual(self.server.document_pages, [1, 2, 1])
        self.assertEqual(self.server.uploads, [])

    def test_non_advancing_document_listing_stops_before_any_upload(self):
        for i in range(100):
            name = f"archived-{i}.md"
            self.server.docs[name] = {"id": name, "name": name, "run": "DONE"}
        self.server.ignore_page = True
        report, _ = self.run_build("0.x", expected=3)
        self.assertIn("repeated document page", report["summary"]["run_error"])
        self.assertEqual(self.server.document_pages, [1, 2])
        self.assertEqual(self.server.uploads, [])
