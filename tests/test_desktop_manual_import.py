"""Exercise manual profile and queue handoff through the real CLI over loopback."""

import json
import os
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, is_zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.desktop_jobs import recent_batches, run_batch
from ragflow_kb_builder.desktop_profiles import Profile
from ragflow_kb_builder.desktop_runner import run_cli
from ragflow_kb_builder.desktop_sources import SourceQueue


class LocalDify(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.uploads.append((self.path, body))
        auth = self.headers.get("Authorization", "")
        if auth != "Bearer " + self.server.valid_key:
            # A rejected proxy request can echo a supplied key in the detail.
            self.reply(401, {"message": f"invalid credential {auth}"})
        elif self.path in {"/v1/datasets/manual-target/document/create-by-file",
                          "/v1/datasets/second-target/document/create-by-file"}:
            self.reply(200, {"document": {"id": "doc-2"}, "batch": "batch-1"})
        else:
            self.reply(404, {"message": "wrong destination"})

    def do_GET(self):
        self.server.polls.append(self.path)
        if self.headers.get("Authorization") != "Bearer " + self.server.valid_key:
            self.reply(401, {})
        elif self.path in {"/v1/datasets/manual-target/documents/batch-1/indexing-status",
                          "/v1/datasets/second-target/documents/batch-1/indexing-status"}:
            self.reply(200, {"data": [{"id": "doc-2", "indexing_status": "completed"}]})
        else:
            self.reply(404, {})


class ManualImportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), LocalDify)
        self.server.uploads = []
        self.server.polls = []
        self.server.valid_key = "MANUAL_KEY_ONLY_IN_CHILD_ENV_9831"
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        self.queue = SourceQueue()
        self.queue.add_text("交接记录", "case = offline handover")
        self.lines = []
        self.profile = Profile("dify", f"http://127.0.0.1:{self.server.server_port}/v1",
                               "manual-target", api_key=self.server.valid_key)
        self.rejected_key = "REJECTED_HEADER_MUST_NEVER_PERSIST_437"
        self.inherited_key = "INHERITED_KEY_MUST_NEVER_PERSIST_998"
        self.secrets = (self.server.valid_key, self.rejected_key, self.inherited_key)
        contaminated = {"DIFY_BASE_URL": "http://127.0.0.1:1/unrelated",
                        "DIFY_DATASET_ID": "wrong-target", "DIFY_API_KEY": self.inherited_key,
                        "RAGFLOW_API_KEY": self.inherited_key, "NO_PROXY": "127.0.0.1"}
        state = patch.dict(os.environ, contaminated)
        state.start()
        self.addCleanup(state.stop)

    def run_from_queue(self, profile, *, offline=False):
        def inspect_and_run(config, inputs, provider, offline_flag, sink, env, manifest):
            # Inspect the generated YAML before the temporary job directory is cleaned.
            self.check_clean(config.read_bytes())
            self.check_clean(manifest.read_bytes())
            if offline:
                self.assertEqual(env, {})
            return run_cli(config, inputs, provider, offline_flag, sink, env, manifest)

        with patch("ragflow_kb_builder.desktop_jobs.run_cli", side_effect=inspect_and_run):
            return run_batch(self.queue.items, profile, offline, self.lines.append, home=self.home)

    def check_clean(self, data):
        for token in self.secrets:
            self.assertNotIn(token.encode("ascii"), data, "manual credentials appeared outside the child environment")

    def test_manual_target_retry_receipts_and_error_redaction(self):
        rejected = self.run_from_queue(replace(self.profile, api_key=self.rejected_key))
        self.assertEqual(rejected.exit_code, 1)
        self.assertTrue(any("401" in line for line in self.lines))
        self.assertEqual(rejected.summary["upload_failed_count"], 1)
        accepted = self.run_from_queue(self.profile)
        self.assertEqual(accepted.exit_code, 0, self.lines)
        self.assertTrue(accepted.report_path.is_file())
        self.assertEqual(accepted.summary["parse_done_count"], 1)
        cached = self.run_from_queue(self.profile)
        self.assertEqual(cached.exit_code, 0, self.lines)
        payload = json.loads((cached.directory / "reports" / "build_report.json").read_bytes())
        self.assertEqual(payload["details"][0]["upload_status"], "skipped_duplicate")
        self.assertEqual(len(self.server.uploads), 2)  # One rejection and one accepted upload.
        self.assertEqual(len(self.server.polls), 1)
        self.assertIn(b"case = offline handover", self.server.uploads[-1][1])

        another = self.run_from_queue(replace(self.profile, dataset="second-target"))
        self.assertEqual(another.exit_code, 0, self.lines)
        self.assertEqual(another.summary["upload_success_count"], 1)
        self.assertIn("/datasets/second-target/", self.server.uploads[-1][0])
        self.assertEqual(len(recent_batches(home=self.home)), 4)
        self.check_clean("\n".join(self.lines).encode())
        for path in self.home.rglob("*"):
            if path.is_file():
                self.check_clean(path.read_bytes())
                if is_zipfile(path):
                    with ZipFile(path) as archive:
                        for member in archive.namelist():
                            self.check_clean(archive.read(member))

    def test_offline_ignores_invalid_connection_and_inherited_credentials(self):
        result = self.run_from_queue(replace(self.profile, base_url="invalid API", dataset="", api_key=self.rejected_key),
                                     offline=True)
        self.assertEqual(result.exit_code, 0, self.lines)
        self.assertTrue(result.bundle_path.is_file())
        self.assertFalse(self.server.uploads or self.server.polls)
        self.assertFalse((self.home / "state" / "receipts.sqlite3").exists())
        self.check_clean("\n".join(self.lines).encode())
        with ZipFile(result.bundle_path) as bundle:
            rows = list(map(json.loads, bundle.read("manifest.jsonl").splitlines()))
            self.assertEqual(len(rows), 1)
            self.assertIn(b"case = offline handover", bundle.read(rows[0]["path"]))
