"""Run an offline batch through the actual Tk controls, queue, and CLI."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def descendants(parent):
    for child in parent.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipIf(tk is None, "Tkinter is unavailable")
class DesktopWorkbenchTests(unittest.TestCase):
    def setUp(self):
        from ragflow_kb_builder import desktop

        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.directory = Path(sandbox.name)
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        contexts.enter_context(patch.dict(os.environ, {
            "LOCALAPPDATA": sandbox.name,
            "XDG_CONFIG_HOME": sandbox.name,
            "XDG_DATA_HOME": sandbox.name,
        }))
        try:
            # Local .Tk.py/.Tk.tcl startup scripts must not customize this test.
            with patch.object(tk.Tk, "readprofile"):
                self.root = tk.Tk()
        except tk.TclError as exc:
            if "display" in str(exc).lower():
                self.skipTest(f"Tk display unavailable: {exc}")
            raise
        self.root.withdraw()
        self.addCleanup(self._close)
        self.callback_errors = []
        self.root.report_callback_exception = lambda _type, value, _tb: self.callback_errors.append(str(value))
        self.picker = contexts.enter_context(patch.object(desktop, "filedialog"))
        self.alert = contexts.enter_context(patch.object(desktop, "messagebox"))
        self.gui = desktop.Workbench(self.root, self.directory)

    def _close(self):
        # The workbench and the preview inspector each cancel their own callbacks
        # on destruction. Cancelling a child's timer from the root deletes its
        # Tcl command while leaving the child responsible for deleting it again.
        self.root.update_idletasks()
        self.root.destroy()

    def click(self, caption, parent=None):
        button = next(w for w in descendants(parent or self.gui.body.master)
                      if isinstance(w, (tk.Button, ttk.Button)) and w.cget("text") == caption)
        button.invoke()
        self.assertFalse(self.callback_errors, self.callback_errors)

    def wait_for_worker(self):
        # Let Tk service its own timers and render callbacks. The status changes
        # after the worker's result is delivered on the main event loop.
        finished = tk.BooleanVar(self.root)
        def mark_finished(*_):
            if not self.gui.busy:
                finished.set(True)
        trace = self.gui.status.trace_add("write", mark_finished)
        watchdog = self.root.after(60_000, lambda: finished.set(False))
        try:
            while self.gui.busy:
                self.root.wait_variable(finished)
                self.assertTrue(finished.get(), "Timed out waiting for the workbench")
        finally:
            self.root.after_cancel(watchdog)
            self.gui.status.trace_remove("write", trace)
        self.assertFalse(self.callback_errors, self.callback_errors)
        self.alert.showerror.assert_not_called()

    def editor(self, button):
        self.click(button)
        window = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
        window.withdraw()
        title = next(w for w in descendants(window) if isinstance(w, ttk.Entry))
        body = next(w for w in descendants(window) if isinstance(w, tk.Text))
        return window, title, body

    def select(self, name):
        table = self.gui.table
        row = next(key for key in table.get_children() if table.item(key, "values")[0] == name)
        table.selection_set(row)
        self.root.update()

    def test_queue_edit_and_run_offline_via_buttons(self):
        from ragflow_kb_builder.desktop_jobs import run_batch

        files = []
        for team in ("财务", "运营"):
            folder = self.directory / team
            folder.mkdir()
            path = folder / "规则.md"
            path.write_text(team, encoding="utf-8")
            files.append(path)
        self.picker.askopenfilenames.return_value = (str(files[0]), str(files[0]))
        self.click("添加文件")
        self.wait_for_worker()
        self.picker.askdirectory.return_value = str(files[1].parent)
        self.click("添加文件夹")
        self.wait_for_worker()
        self.assertEqual(len(self.gui.table.get_children()), 2)

        window, title, body = self.editor("粘贴文本")
        title.insert(0, "交接")
        body.insert("1.0", "初稿")
        self.click("添加到本批次", window)
        self.assertFalse(window.winfo_exists())

        window, title, body = self.editor("粘贴文本")
        title.insert(0, "交接")
        body.insert("1.0", "需要保留的草稿")
        self.click("添加到本批次", window)
        self.assertTrue(window.winfo_exists())
        self.assertEqual(title.get(), "交接")
        self.assertEqual(body.get("1.0", "end-1c"), "需要保留的草稿")
        self.assertTrue(any(isinstance(w, tk.Label) and "同名" in w.cget("text") for w in descendants(window)))
        self.assertEqual(len(self.gui.table.get_children()), 3)
        title.delete(0, "end")
        title.insert(0, "会议")
        self.click("添加到本批次", window)

        self.select("会议.txt")
        window, title, body = self.editor("编辑文本")
        self.assertEqual(title.get(), "会议.txt")
        self.assertEqual(body.get("1.0", "end-1c"), "需要保留的草稿")
        body.insert("end", "，已复核。")
        self.click("保存修改", window)
        self.select("交接.txt")
        self.click("移除所选")

        self.click("跳过连接，离线打包")
        ready = threading.Event()

        def run_after_ui_event(*args, **kwargs):
            if not ready.wait(15):
                raise RuntimeError("Tk stopped servicing events during the batch")
            return run_batch(*args, **kwargs)

        # This handshake catches accidental synchronous execution without
        # asserting anything about the speed of the machine or subprocess.
        with patch("ragflow_kb_builder.desktop.run_batch", side_effect=run_after_ui_event):
            self.root.after_idle(ready.set)
            self.click("开始离线打包")
            self.assertTrue(self.gui.busy)
            self.assertTrue(self.gui.run_button.instate(["disabled"]))
            self.wait_for_worker()

        result = self.gui.result
        self.assertEqual(result.exit_code, 0, list(self.gui.log_lines))
        self.assertTrue(result.directory.resolve().is_relative_to(self.directory.resolve()))
        self.assertTrue(result.report_path.is_file())
        self.assertEqual(result.summary["source_count"], 3)
        with ZipFile(result.bundle_path) as archive:
            manifest = [json.loads(row) for row in archive.read("manifest.jsonl").splitlines()]
            self.assertEqual(len({row["path"] for row in manifest}), 3)
            self.assertEqual({archive.read(row["path"]).decode("utf-8") for row in manifest},
                             {"财务", "运营", "需要保留的草稿，已复核。"})
        with patch.object(self.gui, "open_path") as open_path:
            self.click("打开批次报告")
            open_path.assert_called_once_with(result.report_path)


    def test_processing_options_reach_the_cli_without_changing_imported_settings(self):
        from docx import Document
        from ragflow_kb_builder.config import load_config

        source = self.directory / "指南.docx"
        document = Document()
        document.add_paragraph("窗口内选择的 Markdown 转换")
        document.save(source)
        self.picker.askopenfilenames.return_value = [str(source)]
        self.click("添加文件")
        self.wait_for_worker()
        config = self.directory / "prefs.yaml"
        config.write_text("upload:\n  parse_batch_size: 7\nexcel:\n  remove_empty_cols: false\n", encoding="utf-8")
        self.gui.settings = load_config(config, require_ragflow=False)
        self.click("跳过连接，离线打包")
        self.click("处理选项…")
        dialog = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
        dialog.withdraw()
        batch = next(w for w in descendants(dialog) if isinstance(w, ttk.Entry))
        self.assertEqual(batch.get(), "7")
        cols = next(w for w in descendants(dialog) if isinstance(w, ttk.Checkbutton) and w.cget("text") == "移除全空列")
        self.assertFalse(cols.instate(["selected"]))
        cols.invoke()
        next(w for w in descendants(dialog) if isinstance(w, ttk.Radiobutton)
             and w.cget("text") == "转换为 Markdown").invoke()
        batch.delete(0, "end")
        batch.insert(0, "0")
        self.click("应用", dialog)
        self.assertTrue(dialog.winfo_exists())
        self.assertIsNone(self.gui.batch_options)
        batch.delete(0, "end")
        batch.insert(0, "3")
        self.click("应用", dialog)
        self.assertEqual(self.gui.batch_options.parse_batch_size, 3)
        self.assertTrue(self.gui.batch_options.remove_empty_cols)
        self.assertFalse(self.gui.settings.excel.remove_empty_cols)
        self.click("开始离线打包")
        self.wait_for_worker()
        with ZipFile(self.gui.result.bundle_path) as archive:
            row = json.loads(archive.read("manifest.jsonl"))
            self.assertTrue(row["path"].endswith(".md"))
            self.assertIn("窗口内选择的 Markdown 转换", archive.read(row["path"]).decode("utf-8"))

    def test_filter_across_pages_and_preview_an_original_without_running_a_batch(self):
        for i in range(104):
            self.gui.sources.add_text(f"签收记录-{i:03d}", f"交接人 {i}")
        self.gui._render()
        self.assertEqual(len(self.gui.table.get_children()), 100)
        self.click("下一页")
        self.assertEqual(len(self.gui.table.get_children()), 4)
        self.gui.source_query.set("记录-023")
        self.gui._filter_sources()
        self.assertEqual(len(self.gui.table.get_children()), 1)
        self.select("签收记录-023.txt")
        self.click("预览资料")
        self.wait_for_worker()
        window = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
        self.assertEqual(window.title(), "预览资料")
        window.withdraw()
        body = next(w for w in descendants(window) if isinstance(w, tk.Text))
        deadline = time.monotonic() + 5
        while not body.get("1.0", "end-1c") and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.005)
        self.assertEqual(body.get("1.0", "end-1c"), "交接人 23")
        self.assertEqual(str(body.cget("state")), "disabled")
        with patch.object(window, "clipboard_clear") as clear, patch.object(window, "clipboard_append") as append:
            self.click("复制预览内容", window)
            clear.assert_called_once()
            append.assert_called_once_with("交接人 23")
        self.click("关闭", window)
        self.assertFalse(window.winfo_exists())
        self.assertIsNone(self.gui.result)
        self.assertEqual(len(self.gui.sources.items), 104)

    def test_navigation_preserves_page_rows_multiselection_and_connection_fields(self):
        from ragflow_kb_builder.desktop_profiles import default_profile

        app = self.gui
        self.root.attributes("-alpha", 0)
        self.root.deiconify()
        for i in range(1005):
            app.sources.add_text(f"签收记录-{i:04d}", str(i))
        app._render()
        app.source_query.set("签收记录")
        app._filter_sources()
        self.click("下一页")
        table = app.table
        keys = table.get_children()[7:10]
        table.selection_set(*keys)
        self.root.update()
        table.yview_moveto(.6)
        self.root.update()
        top = table.yview()[0]
        app.loaded["ragflow"] = default_profile("ragflow"), False
        app.navigate(1)
        form = app.secret_entry
        app.fields["dataset"].set("目标甲")
        app.navigate(2)
        self.assertIn("1,005 项资料", [w.cget("text") for w in descendants(app.body) if isinstance(w, tk.Label)])
        app.navigate(0)
        self.root.update()
        self.assertIs(app.table, table)
        self.assertEqual(app.page, 1)
        self.assertEqual(app.table.selection(), keys)
        self.assertAlmostEqual(app.table.yview()[0], top, places=2)
        self.assertEqual(app.source_query.get(), "签收记录")
        app.navigate(0)
        self.assertIs(app.table, table)
        app.navigate(1)
        self.assertIs(form, app.secret_entry)
        self.assertEqual(app.fields["dataset"].get(), "目标甲")

    def test_cached_page_updates_changed_source_and_target_without_losing_selection(self):
        from ragflow_kb_builder.desktop_options import BatchOptions
        from ragflow_kb_builder.desktop_profiles import default_profile

        app = self.gui
        app.sources.add_text("笔记", "原始")
        app._render()
        item, = app.sources.items
        original_table = app.table
        app.navigate(2)
        app.sources.edit_text(item.key, item.name, "修改后的内容")
        app.batch_options = BatchOptions.from_settings(None)
        app.navigate(0)
        self.assertIsNot(app.table, original_table)
        self.assertEqual(app.source_rows[item.key].content.decode(), "修改后的内容")
        self.assertEqual(app.table.selection(), (item.key,))
        app.loaded["ragflow"] = default_profile("ragflow"), False
        app.navigate(1)
        app.fields["base_url"].set("http://localhost:9999")
        app.fields["dataset"].set("新库")
        app.offline.set(False)
        app.navigate(2)
        captions = [w.cget("text") for w in descendants(app.body) if isinstance(w, tk.Label)]
        self.assertTrue(any("localhost:9999" in s and "新库" in s for s in captions))


if __name__ == "__main__":
    unittest.main()
