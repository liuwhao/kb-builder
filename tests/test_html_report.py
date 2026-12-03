"""Offline report regressions for HTML embedding, privacy, and run-state semantics."""

import json
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.html_report import write_html_report


class DataExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_data = False
        self.payload = ""

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("id") == "data":
            self.in_data = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.in_data = False

    def handle_data(self, data):
        if self.in_data:
            self.payload += data


class HtmlReportTests(unittest.TestCase):
    def test_only_measured_chunks_contribute_to_embedding_summary(self):
        rows = [{"embedded_chunk_count": 3, "reused_chunk_count": 0},
                {"embedded_chunk_count": 0, "reused_chunk_count": 2}, {"upload_status": "upload_failed"}]
        _, data = self.generate(rows)
        self.assertEqual(data["embedding"], {"embedded_chunk_count": 3, "reused_chunk_count": 2})
        self.assertEqual(data["records"][1]["embedded"], 0)
        self.assertIsNone(data["records"][2]["reused"])
        self.assertEqual(self.generate([{}])[1]["embedding"], {})

    def generate(self, rows, **options):
        with tempfile.TemporaryDirectory() as temp:
            path = write_html_report(Path(temp) / "sub" / "report.html", rows, **options)
            html = path.read_text(encoding="utf-8")
        parser = DataExtractor()
        parser.feed(html)
        return html, json.loads(parser.payload)

    def test_untrusted_fields_round_trip_without_ending_script(self):
        tricky = "</script><img src=x onerror=alert(1)>"
        html, data = self.generate(
            [{
                "original_path": r"C:\private-folder\handbook.pdf",
                "classification_reason": tricky,
                "meta_fields": {"unrelated": "private-metadata"},
            }],
            dataset=tricky, run_error=tricky,
        )
        self.assertNotIn(tricky, html)
        self.assertNotIn("private-folder", html)
        self.assertNotIn("private-metadata", html)
        self.assertEqual(data["dataset"], tricky)
        self.assertEqual(data["runError"], tricky)
        self.assertEqual(data["records"][0]["source"], "handbook.pdf")
        self.assertEqual(data["records"][0]["reason"], tricky)

    def test_report_distinguishes_remote_completion_and_local_preparation(self):
        cases = [
            ({"status": "processed"}, "ready"),
            ({"status": "failed"}, "issue"),
            ({"status": "skipped", "error_message": "unknown file"}, "skip"),
            ({"upload_status": "uploaded", "parse_status": "TRIGGERED"}, "submit"),
            ({"upload_status": "uploaded", "parse_status": "FAIL"}, "issue"),
            ({"upload_status": "resumed", "parse_status": "TIMEOUT"}, "issue"),
            ({"upload_status": "uploaded", "parse_status": "poll_failed"}, "issue"),
            ({"parse_status": "parse_trigger_failed"}, "issue"),
            ({"parse_status": "CANCEL"}, "issue"),
            ({"status": "processed", "parse_status": "DONE"}, "done"),
            ({"upload_status": "skipped_duplicate", "parse_status": "DONE"}, "skip"),
        ]
        _, data = self.generate([record for record, _ in cases])
        self.assertEqual([row["group"] for row in data["records"]], [group for _, group in cases])

    def test_empty_fatal_run_preserves_report_context(self):
        _, data = self.generate([], provider="dify", mode="build", run_error="connection failed")
        self.assertEqual(data["records"], [])
        self.assertEqual(data["provider"], "dify")
        self.assertEqual(data["runError"], "connection failed")
