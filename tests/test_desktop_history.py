"""History paging, compatibility and real Tk navigation on synthetic archives."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder import desktop_history as history
from ragflow_kb_builder.desktop_jobs import read_batch, recent_batches, run_batch
from ragflow_kb_builder.desktop_profiles import Profile
from ragflow_kb_builder.desktop_sources import SourceQueue


class HistoryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.base = datetime(2026, 3, 1, 12, 30)

    def write(self, n, summary, exit_code=0):
        date = self.base + timedelta(minutes=n)
        path = self.home / "batches" / (date.strftime("%Y-%m-%d_%H%M%S_%f") + "-123abc")
        path.mkdir(parents=True)
        (path / "batch.json").write_text(json.dumps({"exit_code": exit_code, "summary": summary}), encoding="utf-8")
        return path

    def test_lazy_paging_caches_display_rows_and_filters_off_ui_thread(self):
        for i in range(120):
            self.write(i, {"mode": "build", "provider": "dify", "target_id": "id-" + str(i),
                           "target_name": "运营中心", "source_count": i + 1, "pending_count": i % 2})
        with patch.object(history, "read_batch", wraps=read_batch) as reader:
            catalog = history.HistoryCatalog(self.home)
            first = catalog.page()
            self.assertEqual(len(first.rows), 50)
            self.assertEqual(reader.call_count, 51)
            self.assertEqual(first.rows[0].time, "2026-03-01 14:29:00")
            self.assertTrue(first.more)
            second = catalog.page(1)
            third = catalog.page(2)
            self.assertEqual((len(second.rows), len(third.rows), third.more), (50, 20, False))
            self.assertFalse(set(first.rows) & set(second.rows))
            exact = catalog.page(mode="正式入库", state="已提交", query="ID-119 2026-03")
            self.assertEqual(exact.rows, first.rows[:1])
            self.assertEqual(exact.rows[0].target, "Dify · 运营中心 / id-119")
            self.assertEqual(reader.call_count, 120)

    def test_partial_scan_cancellation_and_legacy_read(self):
        for i in range(8):
            self.write(i, {"mode": "dry_run", "provider": "ragflow", "source_count": 2,
                           "skipped_file_count": 1})
        old = self.write(8, {"mode": "build", "provider": "weknora"}, 1)
        (self.write(9, {}) / "batch.json").write_text("invalid", encoding="ascii")
        active = self.home / "batches" / "unfinished"
        active.mkdir()
        old_receipt = (old / "batch.json").read_bytes()
        catalog = history.HistoryCatalog(self.home)
        self.assertIsNone(catalog.page(cancelled=lambda: True))
        page = catalog.page()
        self.assertEqual((len(page.rows), page.unreadable), (9, 1))
        row = catalog.page(state="需检查").rows[0]
        self.assertEqual((row.count, row.target, row.time), ("—", "WeKnora · 未记录目标", "2026-03-01 12:38:00"))
        self.assertEqual(len(catalog.page(mode="离线打包", state="含跳过项").rows), 8)
        self.assertEqual(recent_batches(home=self.home)[0].directory, old)
        self.assertEqual((old / "batch.json").read_bytes(), old_receipt)

    def test_job_saves_target_and_date_without_profile_or_key(self):
        queue = SourceQueue()
        queue.add_text("示例", "内容")
        key = "synthetic-key"
        profile = Profile("dify", "https://service.invalid/v1", "target-id", api_key=key)
        with patch("ragflow_kb_builder.desktop_jobs.run_cli", return_value=1):
            run = run_batch(queue.items, profile, False, lambda _: None, home=self.home, target_name="知识组")
            dry = run_batch(queue.items, profile, True, lambda _: None, home=self.home, target_name="知识组")
        data = (run.directory / "batch.json").read_text(encoding="utf-8")
        self.assertNotIn(key, data)
        self.assertNotIn("service.invalid", data)
        self.assertEqual(run.summary["target_name"], "知识组")
        self.assertEqual(run.summary["target_id"], "target-id")
        self.assertIsNotNone(datetime.fromisoformat(run.summary["started_at"]).tzinfo)
        self.assertNotIn("target_name", dry.summary)
        self.assertNotIn("target_id", dry.summary)

    def test_dialog_filters_pages_and_opens_same_batch(self):
        try:
            import tkinter as tk
            from tkinter import ttk
            from ragflow_kb_builder.desktop_history_dialog import show_history
            with patch.object(tk.Tk, "readprofile"):
                root = tk.Tk()
        except (ImportError, RuntimeError):
            self.skipTest("Tk unavailable")
        except tk.TclError as exc:
            if "display" in str(exc).lower():
                self.skipTest(str(exc))
            raise
        root.withdraw()
        self.addCleanup(root.destroy)
        for i in range(53):
            chosen = self.write(i, {"provider": "dify", "mode": "build", "target_id": f"kb-{i}"})
        opened = []
        show_history(root, opened.append, home=self.home)
        def walk(node):
            for child in node.winfo_children():
                yield child
                yield from walk(child)
        def get(cls, title=None):
            return next(w for w in walk(root) if isinstance(w, cls) and (title is None or w.cget("text") == title))
        def until(predicate):
            expired = []
            alarm = root.after(6000, lambda: expired.append(True))
            try:
                while not expired and not predicate():
                    root.tk.dooneevent(0)
                self.assertFalse(expired, "history view timed out")
            finally:
                root.after_cancel(alarm)
        table = get(ttk.Treeview)
        until(lambda: len(table.get_children()) == 50)
        get(ttk.Button, "下一页").invoke()
        until(lambda: len(table.get_children()) == 3)
        search = next(w for w in walk(root) if type(w) is ttk.Entry)
        search.insert(0, "kb-52")
        until(lambda: len(table.get_children()) == 1)
        get(ttk.Button, "查看批次结果").invoke()
        self.assertEqual(opened, [chosen])
        self.assertEqual(search.get(), "kb-52")
        self.assertEqual(len(table.get_children()), 1)
