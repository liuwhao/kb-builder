"""Per-target publication evidence from temporary sources, local reports and a loopback service."""

import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from contextlib import closing
from concurrent.futures import CancelledError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ragflow_kb_builder.desktop_changes import _SCHEMA, compare_sources, record_publication
from ragflow_kb_builder.desktop_jobs import run_batch
from ragflow_kb_builder.desktop_options import BatchOptions
from ragflow_kb_builder.desktop_profiles import Profile, default_profile
from ragflow_kb_builder.desktop_sources import SourceQueue, stage_sources


def snapshot(items):
    with stage_sources(items) as staged:
        return json.loads(staged.manifest_path.read_bytes())


def done(item, **updates):
    return {"meta_fields": {"original_path": item.relative_path}, "status": "processed", "document_id": "doc-1",
            "upload_status": "uploaded", "parse_status": "DONE", **updates}


class ChangesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.q = SourceQueue()
        self.profile = Profile("dify", "https://unit.invalid/v1", "sample-kb", api_key="secret-not-saved")

    def compare(self, items=None, profile=None, **kwargs):
        return compare_sources(self.q.items if items is None else items, profile or self.profile, home=self.home, **kwargs)

    def record(self, manifest, rows, *, profile=None, batch="first", mode="build", **kwargs):
        p = profile or self.profile
        payload = {"summary": {"provider": p.provider, "mode": mode}, "dataset": {"id": p.dataset}, "details": rows}
        return record_publication(self.home, p, manifest, payload, batch_id=batch, **kwargs)

    def test_cancel_after_one_source_leaves_remaining_sources_unopened(self):
        self.q.add_text("one", "first")
        self.q.add_text("two", "second")
        stopped = threading.Event()

        def hash_one(_item):
            stopped.set()
            return "a" * 64

        with patch("ragflow_kb_builder.desktop_changes.source_digest", side_effect=hash_one) as read:
            with self.assertRaises(CancelledError):
                self.compare(cancelled=stopped.is_set)
        read.assert_called_once_with(self.q.items[0])

    def test_stable_scope_selection_metadata_and_equal_size_edits(self):
        for name in ("teamA", "teamB"):
            d = self.home / name
            d.mkdir()
            path = d / "guide.md"
            path.write_bytes(b"same")
            self.q.add_folder(d)
        self.q.add_text("guide", "same")
        a, b, note = self.q.items
        with patch("socket.socket", side_effect=AssertionError("unexpected remote request")):
            self.assertFalse(self.compare().has_baseline)
            self.assertFalse((self.home / "state").exists())
            m = snapshot(self.q.items)
            self.assertEqual(self.record(m, [done(a), done(note)]), 2)
            self.assertEqual([r.state for r in self.compare().rows], ["unchanged", "new", "unchanged"])
            self.assertEqual(self.compare([a]).rows[0].previous_batch, "first")
            self.assertTrue(self.compare([b]).has_baseline)
            self.assertTrue(self.compare([]).has_baseline)
            equivalent = replace(self.profile, api_key="", base_url="https://UNIT.invalid:443/v1/")
            self.assertEqual(self.compare([note], equivalent).counts["unchanged"], 1)
            for other in (replace(self.profile, dataset="another"), replace(self.profile, provider="weknora"),
                          replace(self.profile, base_url="https://other.invalid/v1")):
                self.assertFalse(self.compare(profile=other).has_baseline)
            self.record(m, [done(b)], batch="second")
            self.assertEqual(self.compare([a]).rows[0].previous_batch, "first")
            stamp = a.path.stat()
            a.path.write_bytes(b"edit")
            os.utime(a.path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            fresh = SourceQueue()
            fresh.add_files([a.path])
            self.assertEqual(self.compare(fresh.items).rows[0].state, "changed")
            b.path.unlink()
            self.assertEqual(self.compare([b]).rows[0].state, "unreadable")
        blob = (self.home / "state" / "source_publications.sqlite3").read_bytes()
        for hidden in (self.profile.api_key, str(a.path), str(note.content), "https://unit.invalid"):
            self.assertNotIn(hidden.encode(), blob)

    def test_split_sheet_partial_results_pending_and_stale_finishes(self):
        path = self.home / "book.xlsx"
        path.write_bytes(b"fixture-original")
        self.q.add_files([path])
        item, = self.q.items
        m = snapshot([item])
        empty = done(item, sheet_name="empty", status="skipped", classification="skipped_empty_sheet",
                     error_message="empty sheet", parse_status=None, upload_status=None, document_id=None)
        okay = done(item, sheet_name="first")
        fail = done(item, sheet_name="second", parse_status="FAIL")
        self.assertEqual(self.record(m, [empty, okay, fail], finished_ns=100), 0)
        self.assertFalse(self.compare().has_baseline)
        partial = self.compare()
        self.assertTrue(partial.has_unconfirmed)
        self.assertEqual(partial.rows[0].state, "changed")
        self.assertIn("已有部分", partial.rows[0].reason)
        self.record(m, [empty, okay, done(item, sheet_name="second")], finished_ns=200)
        self.assertEqual(self.compare().counts["unchanged"], 1)
        self.assertFalse(self.compare().has_unconfirmed)
        self.record(m, [okay, done(item, parse_status="TRIGGERED")], batch="partial", finished_ns=400)
        self.record(m, [okay], batch="slow-report", finished_ns=300)
        row = self.compare().rows[0]
        self.assertEqual((row.state, row.previous_batch), ("changed", "first"))
        self.assertIn("未能全部确认", row.reason)
        self.record(m, [okay, empty], batch="recovered", finished_ns=500)
        self.assertEqual(self.compare().rows[0].previous_batch, "recovered")
        self.assertEqual(self.compare().counts["unchanged"], 1)

    def test_different_confirmations_and_intentionally_skipped_only(self):
        self.q.add_text("memo", "one")
        item, = self.q.items
        m = snapshot([item])
        duplicate = done(item, upload_status="skipped_duplicate")
        rag = replace(self.profile, provider="ragflow")
        self.assertEqual(self.record(m, [duplicate], profile=rag), 0)
        self.assertFalse(self.compare(profile=rag).has_baseline)
        self.assertEqual(self.record(m, [done(item)], mode="dry_run"), 0)
        self.assertEqual(self.record(m, [done(item, document_id=None)]), 0)
        self.assertEqual(self.record(m, [done(item, status="skipped", classification="skipped_empty_sheet")]), 0)
        self.assertFalse(self.compare().has_baseline)
        self.assertEqual(self.record(m, [duplicate]), 1)
        self.assertEqual(self.compare().counts["unchanged"], 1)
        fresh = SourceQueue()
        fresh.add_text("memo", "two")
        current = snapshot(fresh.items)
        self.record(m, [done(item)], profile=rag, batch="confirmed")
        self.record(current, [done(fresh.items[0], upload_status="skipped_duplicate")], profile=rag)
        self.assertEqual(self.compare(fresh.items, rag).counts["changed"], 1)
        self.assertEqual(self.compare([item], rag).counts["unchanged"], 1)

    def test_reader_during_first_schema_creation_and_overlapping_writes(self):
        self.q.add_text("guide", "first")
        item, = self.q.items
        m = snapshot([item])
        db_path = self.home / "state" / "source_publications.sqlite3"
        db_path.parent.mkdir()
        with closing(sqlite3.connect(db_path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute(_SCHEMA)
            comparison = self.compare()
            self.assertFalse(comparison.has_baseline)
            self.assertFalse(comparison.has_unconfirmed)
            self.assertEqual(comparison.rows[0].state, "new")
            writer.commit()
        gate = threading.Barrier(3)
        errors = []
        def publish(n):
            try:
                gate.wait(timeout=5)
                self.record(m, [done(item)], batch=f"batch-{n}", finished_ns=n)
            except Exception as exc:
                errors.append(exc)
        workers = [threading.Thread(target=publish, args=(n,)) for n in (100, 200)]
        for worker in workers:
            worker.start()
        gate.wait(timeout=5)
        for worker in workers:
            worker.join(timeout=15)
            self.assertFalse(worker.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(self.compare().rows[0].previous_batch, "batch-200")

    def test_only_relevant_processing_settings_invalidate_the_baseline(self):
        for name in ("raw.docx", "table.xlsx"):
            path = self.home / name
            path.write_bytes(b"fixture")
            self.q.add_files([path])
        self.q.add_text("memo", "text")
        m = snapshot(self.q.items)
        rows = [done(i) for i in self.q.items]
        pg = default_profile("pgvector")
        self.record(m, rows, profile=pg)
        defaults = BatchOptions.from_settings(None)
        cases = ((replace(defaults, word_mode="convert_to_markdown"), ["changed", "unchanged", "unchanged"]),
                 (replace(defaults, fill_merged_cells=False), ["unchanged", "changed", "unchanged"]),
                 (replace(defaults, parse_batch_size=12), ["unchanged"]*3))
        for options, expected in cases:
            self.assertEqual([r.state for r in self.compare(profile=pg, options=options).rows], expected)
        self.assertEqual(self.compare(profile=replace(pg, model="different")).counts["changed"], 3)
        self.assertEqual(self.compare(profile=replace(pg, embedding_api_key="other")).counts["unchanged"], 3)

    def test_real_cli_records_only_confirmed_source_from_mixed_batch(self):
        class Dify(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def reply(self, status, data):
                data = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            def do_POST(self):
                multipart = self.rfile.read(int(self.headers["Content-Length"]))
                if b"FAIL-TEXT" in multipart:
                    self.reply(400, {"message": "fixture rejected"})
                else:
                    self.reply(200, {"document": {"id": "local-document"}, "batch": "local-batch"})
            def do_GET(self):
                self.reply(200, {"data": [{"id": "local-document", "indexing_status": "completed"}]})
        with ThreadingHTTPServer(("127.0.0.1", 0), Dify) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                p = replace(self.profile, base_url=f"http://127.0.0.1:{server.server_port}/v1")
                self.q.add_text("one", "PASS-TEXT")
                self.q.add_text("two", "FAIL-TEXT")
                result = run_batch(self.q.items, p, False, lambda _line: None, home=self.home)
                self.assertNotEqual(result.exit_code, 0)
                self.assertEqual(result.summary["confirmed_source_count"], 1)
                compared = self.compare(profile=p)
                self.assertEqual([r.state for r in compared.rows], ["unchanged", "changed"])
                self.assertEqual(compared.rows[0].previous_batch, result.directory.name)
            finally:
                server.shutdown()
                thread.join()

    def test_published_digest_is_from_staged_bytes_when_original_changes_mid_run(self):
        source = self.home / "handbook.md"
        source.write_bytes(b"before")
        self.q.add_files([source])
        source_item, = self.q.items
        def publish(_config, inputs, _provider, _offline, _log, _env, provenance):
            self.assertEqual((inputs / source_item.relative_path).read_bytes(), b"before")
            source.write_bytes(b"after!")
            reports = provenance.parent / "reports"
            reports.mkdir()
            (reports / "build_report.json").write_text(json.dumps({
                "summary": {"provider": "dify", "mode": "build"}, "dataset": {"id": self.profile.dataset},
                "details": [done(source_item)]}), encoding="utf-8")
            return 0
        with patch("ragflow_kb_builder.desktop_jobs.run_cli", side_effect=publish):
            completed = run_batch(self.q.items, self.profile, False, lambda _line: None, home=self.home)
        self.assertEqual(completed.summary["confirmed_source_count"], 1)
        fresh = SourceQueue()
        fresh.add_files([source])
        self.assertEqual(self.compare(fresh.items).counts["changed"], 1)
