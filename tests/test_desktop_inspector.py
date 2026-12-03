"""Exercise inline inspection, file snapshots and the narrow-window fallback in Tk."""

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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@unittest.skipIf(tk is None, "Tkinter is unavailable")
class DesktopInspectorTests(unittest.TestCase):
    def setUp(self):
        from ragflow_kb_builder.desktop import Workbench

        try:
            with patch.object(tk.Tk, "readprofile"):
                self.root = tk.Tk()
        except tk.TclError as exc:
            if "display" in str(exc).lower():
                self.skipTest(str(exc))
            raise
        self.addCleanup(self.root.destroy)
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.root.attributes("-alpha", 0)
        self.app = Workbench(self.root, Path(self.home.name))
        self.root.geometry("1120x670+0+0")
        self.root.update()
        self.errors = []
        self.root.report_callback_exception = lambda _, err, __: self.errors.append(str(err))

    def until(self, test):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.root.update()
            self.assertFalse(self.errors, self.errors)
            if test():
                return
            time.sleep(.01)
        self.fail("The Tk state did not settle before the deadline")

    def widgets(self, parent, kind):
        for child in parent.winfo_children():
            if isinstance(child, kind):
                yield child
            yield from self.widgets(child, kind)

    def test_source_preview_is_interactive_before_read_and_can_close_while_loading(self):
        from ragflow_kb_builder.desktop_preview import preview_source
        from ragflow_kb_builder.desktop_preview_dialog import open_source_preview
        self.app.sources.add_text("草稿", "下一版手册")
        item, = self.app.sources.items
        started, release, finished = threading.Event(), threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def read(source):
            started.set()
            release.wait(5)
            finished.set()
            return preview_source(source)

        with patch("ragflow_kb_builder.desktop_preview.preview_source", side_effect=read):
            dialog = open_source_preview(self.root, item, "15 B")
            dialog.attributes("-alpha", 0)
            self.until(started.is_set)
            buttons = {b.cget("text"): b for b in self.widgets(dialog, ttk.Button)}
            self.assertTrue(buttons["复制预览内容"].instate(["disabled"]))
            buttons["关闭"].invoke()
            self.assertFalse(dialog.winfo_exists())
            self.assertFalse(dialog._worker_timers)
            release.set()
            self.until(finished.is_set)
        ready = open_source_preview(self.root, item, "15 B")
        ready.attributes("-alpha", 0)
        copy = next(b for b in self.widgets(ready, ttk.Button) if b.cget("text") == "复制预览内容")
        self.until(lambda: copy.instate(["!disabled"]))
        self.assertIn("下一版手册", next(self.widgets(ready, tk.Text)).get("1.0", "end"))
        ready.destroy()

    def test_disk_preview_rechecks_selected_file_after_return_and_reports_stale_source(self):
        from ragflow_kb_builder.desktop_preview_dialog import open_source_preview
        path = Path(self.home.name) / "记录.md"
        path.write_text("旧版内容", encoding="utf-8")
        self.app.sources.add_files([path])
        item, = self.app.sources.items
        self.app._render()
        panel = self.app.inspector
        self.until(lambda: panel.rendered_key == item.key)
        self.assertIn("旧版内容", panel.excerpt.get("1.0", "end"))
        path.write_text("不同长度的新版本", encoding="utf-8")
        panel.resume()
        self.until(lambda: panel.kind.cget("text") == "无法读取预览")
        self.assertNotIn("旧版内容", panel.excerpt.get("1.0", "end"))
        dialog = open_source_preview(self.root, item, str(item.size))
        dialog.attributes("-alpha", 0)
        self.until(lambda: any("源文件已变化" in label.cget("text") for label in self.widgets(dialog, tk.Label)))
        self.assertEqual(next(self.widgets(dialog, tk.Text)).get("1.0", "end-1c"), "")
        copy = next(b for b in self.widgets(dialog, ttk.Button) if b.cget("text") == "复制预览内容")
        self.assertTrue(copy.instate(["disabled"]))

    def test_slow_selection_does_not_overwrite_newer_selection_or_lock_navigation(self):
        from ragflow_kb_builder.desktop_preview import preview_source

        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        calls = []
        def inspect(item):
            calls.append(item.name)
            if len(calls) == 1:
                started.set()
                release.wait(5)
            return preview_source(item)

        for title in ("初稿", "过渡稿", "定稿"):
            self.app.sources.add_text(title, title + "正文")
        first, middle, last = self.app.sources.items
        with patch("ragflow_kb_builder.desktop_preview.preview_source", side_effect=inspect):
            self.app._render()
            self.until(started.is_set)
            self.assertFalse(self.app.busy)
            for item in (middle, last):
                self.app.table.selection_set(item.key)
                self.root.update()
            release.set()
            panel = self.app.inspector
            self.until(lambda: panel.rendered_key == last.key)
            value = panel.excerpt.get("1.0", "end")
            self.assertIn("定稿正文", value)
            self.assertNotIn("初稿正文", value)
            self.assertEqual(calls, [first.name, last.name])
            self.app.table.selection_set(first.key, last.key)
            self.until(lambda: panel.selection_count == 2)
            self.assertNotIn("定稿正文", panel.excerpt.get("1.0", "end"))

    def test_sheet_data_and_responsive_modal_share_original_source(self):
        csv = Path(self.home.name) / "分组.csv"
        csv.write_text('区域,记录\n南区,"包含  │  分隔符"\n', encoding="utf-8")
        self.app.sources.add_files([csv])
        item = self.app.sources.items[0]
        self.app._render()
        panel = self.app.inspector
        self.until(lambda: panel.rendered_key == item.key)
        self.assertTrue(panel.winfo_ismapped())
        rows = [panel.sample.item(key, "values") for key in panel.sample.get_children()]
        self.assertEqual(rows, [("区域", "记录"), ("南区", "包含  │  分隔符")])
        self.assertEqual(self.app.preview_button.cget("text"), "展开预览")
        self.root.geometry("790x610+0+0")
        self.until(lambda: not self.app.wide and not panel.winfo_ismapped())
        self.assertEqual(self.app.preview_button.cget("text"), "预览资料")
        with patch("ragflow_kb_builder.desktop_preview_dialog.show_preview") as dialog:
            self.app.preview_button.invoke()
            self.until(lambda: dialog.called)
            self.assertEqual(dialog.call_args.args[1], item)
        self.root.geometry("1120x670+0+0")
        self.until(lambda: panel.rendered_key == item.key and self.app.wide)
        self.app.navigate(2)
        self.root.update()
        self.assertFalse(self.errors, self.errors)
