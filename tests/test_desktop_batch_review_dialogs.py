"""Operate the change comparison and local vector preview through their real Tk buttons."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def widgets(parent, kind):
    for child in parent.winfo_children():
        if isinstance(child, kind):
            yield child
        yield from widgets(child, kind)


@unittest.skipIf(tk is None, "Tkinter unavailable")
class BatchReviewDialogs(unittest.TestCase):
    def setUp(self):
        from ragflow_kb_builder.desktop import Workbench
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)
        env = patch.dict(os.environ, {key: self.temp.name for key in
                                     ("LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME")})
        env.start()
        self.addCleanup(env.stop)
        try:
            with patch.object(tk.Tk, "readprofile"):
                self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.root.attributes("-alpha", 0)
        self.app = Workbench(self.root, ROOT)
        self.root.geometry("790x610+0+0")
        self.root.update()
        self.errors = []
        self.root.report_callback_exception = lambda _, value, __: self.errors.append(str(value))

    def wait(self, predicate):
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            self.root.update()
            self.assertFalse(self.errors, self.errors)
            if predicate():
                return
            time.sleep(.01)
        self.fail("The Tk operation did not finish")

    def press(self, parent, caption):
        if parent is self.root:
            parent = self.app.body.master
        button = next(w for w in widgets(parent, ttk.Button) if w.cget("text") == caption)
        self.assertFalse(button.instate(["disabled"]), caption)
        button.invoke()
        self.root.update()
        return button

    def dialog(self, caption):
        return next(w for w in widgets(self.root, tk.Toplevel) if w.title() == caption)

    def labels(self, parent):
        return "\n".join(w.cget("text") for w in widgets(parent, tk.Label))

    def test_first_run_chunks_are_generated_from_each_real_prepared_sheet(self):
        self.app.sources.add_files([ROOT / "examples" / "handbook" / "外采任务.xlsx"])
        self.app._render()
        with patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected network")) as network:
            self.press(self.root, "直连分块预览")
            dialog = self.dialog("直连分块预览")
            source, part = widgets(dialog, ttk.Combobox)
            self.wait(lambda: len(part.cget("values")) == 3)
            body = next(widgets(dialog, tk.Text))
            self.assertIn("旧车站", body.get("1.0", "end"))
            self.assertIn(".xlsx", self.labels(dialog))
            part.current(1)
            part.event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertIn(".md", self.labels(dialog))
            self.assertIn("## 表格内容", body.get("1.0", "end"))
            part.current(2)
            part.event_generate("<<ComboboxSelected>>")
            self.root.update()
            self.assertIn("空工作表，已跳过", self.labels(dialog))
            self.assertEqual(body.get("1.0", "end-1c"), "")
            self.press(dialog, "完成")
            self.assertFalse(dialog.winfo_exists())
            network.assert_not_called()

    def test_sampling_cap_and_changing_source_while_worker_is_busy(self):
        from ragflow_kb_builder.desktop_chunk_preview import preview_chunks

        self.app.sources.add_text("初稿", "初稿正文")
        content = "\n".join(f"{i:04d} 历史记录 数据核对。" for i in range(1400))
        self.app.sources.add_text("长手册", content)
        self.app._render()
        self.app.navigate(2)
        began, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        raw = preview_chunks(self.app.sources.items[1])[0]
        self.assertGreater(raw.total, len(raw.chunks))
        calls = []
        def slow(item, **kwargs):
            calls.append(item.name)
            if len(calls) == 1:
                began.set()
                release.wait(8)
            return preview_chunks(item, **kwargs)

        with patch("ragflow_kb_builder.desktop_chunk_preview.preview_chunks", side_effect=slow):
            self.press(self.root, "直连分块预览")
            dialog = self.dialog("直连分块预览")
            self.wait(began.is_set)
            source, part = widgets(dialog, ttk.Combobox)
            source.current(1)
            source.event_generate("<<ComboboxSelected>>")
            self.root.update()
            release.set()
            self.wait(lambda: "预览前 8 段" in self.labels(dialog))
            body = next(widgets(dialog, tk.Text))
            self.assertEqual(body.get("1.0", "end-1c"), raw.chunks[0])
            self.press(dialog, "下一段")
            self.assertEqual(body.get("1.0", "end-1c"), raw.chunks[1])
            self.press(dialog, "上一段")
            self.assertEqual(body.get("1.0", "end-1c"), raw.chunks[0])
            self.assertEqual(calls, ["初稿.txt", "长手册.txt"])

    def test_confirmed_target_comparison_filter_and_no_history_first_run(self):
        from ragflow_kb_builder.desktop_changes import record_publication
        from ragflow_kb_builder.desktop_drafts import EXTENSION, load_draft
        from ragflow_kb_builder.desktop_jobs import data_home
        from ragflow_kb_builder.desktop_profiles import default_profile
        from ragflow_kb_builder.desktop_sources import stage_sources

        profile = default_profile("qdrant")
        self.app._apply_profile(profile)
        self.app.sources.add_text("维持不变", "文档第一版")
        self.app.sources.add_text("发生变化", "文档第一版")
        with stage_sources(self.app.sources.items) as staged:
            manifest = json.loads(staged.manifest_path.read_bytes())
        receipt = {"summary": {"mode": "build", "provider": "qdrant"}, "dataset": {"id": profile.dataset},
                   "details": [{"meta_fields": {"original_path": relative}, "status": "processed",
                                "upload_status": "uploaded", "parse_status": "DONE", "document_id": str(i)}
                               for i, relative in enumerate(manifest["sources"])]}
        record_publication(data_home(), profile, manifest, receipt, batch_id="sample-verified-batch")
        changed = self.app.sources.items[-1]
        self.app.sources.edit_text(changed.key, changed.name, "修订后的正文")
        self.app.sources.add_text("新增文本", "另一份正文")
        file = self.folder / "缺失.txt"
        file.write_text("original", encoding="utf-8")
        self.app.sources.add_files([file])
        file.unlink()
        self.app.navigate(2)
        self.press(self.root, "对比入库变更")
        dialog = self.dialog("对比入库变更")
        listing = next(widgets(dialog, ttk.Treeview))
        self.wait(lambda: len(listing.get_children()) == 4)
        tags = {listing.item(key, "values")[1] for key in listing.get_children()}
        self.assertEqual(tags, {"新增", "已变更", "未变", "无法读取"})
        search = next(entry for entry in widgets(dialog, ttk.Entry) if type(entry) is ttk.Entry)
        search.insert(0, "发生")
        search.insert("end", "变化")
        self.wait(lambda: len(listing.get_children()) == 1)
        self.assertIn("发生变化", listing.item(listing.get_children()[0], "values")[0])
        search.delete(0, "end")
        self.wait(lambda: len(listing.get_children()) == 4)
        state = next(widgets(dialog, ttk.Combobox))
        state.set("已变更")
        state.event_generate("<<ComboboxSelected>>")
        self.root.update()
        row, = listing.get_children()
        self.assertEqual(listing.item(row, "values")[2], "sample-verified-batch")
        self.assertIn("原文内容", self.labels(dialog))
        original_items = self.app.sources.items
        destination = self.folder / ("增量批次" + EXTENSION)
        with patch("ragflow_kb_builder.desktop_changes_dialog.filedialog.asksaveasfilename",
                   return_value=str(destination)):
            self.press(dialog, "新增和变更另存项目…")
            self.wait(lambda: "已保存 2 份资料" in self.labels(dialog))
        saved = load_draft(destination)
        self.assertEqual(saved.skipped, ())
        self.assertEqual([i.name for i in saved.queue.items], ["发生变化.txt", "新增文本.txt"])
        self.press(dialog, "完成")
        self.assertEqual(original_items, self.app.sources.items)
        self.app.fields["dataset"].set("another")
        self.press(self.root, "对比入库变更")
        dialog = self.dialog("对比入库变更")
        self.wait(lambda: "本机尚无" in self.labels(dialog))
        self.assertIn("新增 3", self.labels(dialog))
        self.assertTrue(next(b for b in widgets(dialog, ttk.Button)
                             if b.cget("text") == "新增和变更另存项目…").instate(["disabled"]))

    def test_partial_first_publication_has_specific_reason_without_confirmed_version(self):
        from ragflow_kb_builder.desktop_changes import ChangeReport, ChangeRow
        from ragflow_kb_builder.desktop_profiles import default_profile

        self.app._apply_profile(default_profile("qdrant"))
        self.app.sources.add_text("需复核", "初次部分提交")
        item, = self.app.sources.items
        report = ChangeReport((ChangeRow(item.key, item.name, "changed", "上次仅部分成功"),),
                              has_baseline=False, has_unconfirmed=True)
        self.app.navigate(2)
        with patch("ragflow_kb_builder.desktop_changes.compare_sources", return_value=report):
            self.press(self.root, "对比入库变更")
            dialog = self.dialog("对比入库变更")
            self.wait(lambda: "部分提交未能确认" in self.labels(dialog))
            self.assertNotIn("本机尚无", self.labels(dialog))
            self.assertIn("上次仅部分成功", self.labels(dialog))

    def test_closing_a_comparison_stops_before_opening_the_next_source(self):
        from ragflow_kb_builder.desktop_changes import compare_sources
        from ragflow_kb_builder.desktop_changes_dialog import show_changes
        from ragflow_kb_builder.desktop_profiles import default_profile

        for name in ("第一段", "第二段"):
            self.app.sources.add_text(name, name)
        started, release, stopped = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def read(_source):
            started.set()
            release.wait(5)
            return "0" * 64

        def compare(*args, **kwargs):
            try:
                return compare_sources(*args, **kwargs)
            finally:
                stopped.set()

        with patch("ragflow_kb_builder.desktop_changes.compare_sources", side_effect=compare), \
                patch("ragflow_kb_builder.desktop_changes.source_digest", side_effect=read) as digest:
            dialog = show_changes(self.root, self.app.sources.items, default_profile("qdrant"))
            dialog.attributes("-alpha", 0)
            self.wait(started.is_set)
            dialog.destroy()
            release.set()
            self.wait(stopped.is_set)
        digest.assert_called_once_with(self.app.sources.items[0])
