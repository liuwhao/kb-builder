"""Real Tk result inspection and retrieval dialogs, with local fixtures and no service account."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def widgets(parent, cls):
    for child in parent.winfo_children():
        if isinstance(child, cls):
            yield child
        yield from widgets(child, cls)


@unittest.skipIf(tk is None, "Tkinter is unavailable")
class ReviewDialogTests(unittest.TestCase):
    def setUp(self):
        try:
            with patch.object(tk.Tk, "readprofile"):
                self.root = tk.Tk()
        except tk.TclError as exc:
            if "display" in str(exc).lower():
                self.skipTest(f"Tk display unavailable: {exc}")
            raise
        self.root.withdraw()
        self.addCleanup(self.close_tk)
        self.errors = []
        self.root.report_callback_exception = lambda _kind, exc, _tb: self.errors.append(str(exc))

    def close_tk(self):
        # Deliver pending ttk styling events to this interpreter. Dialogs
        # cancel their own worker timers when their widgets are destroyed.
        self.root.update_idletasks()
        self.root.destroy()

    def until(self, predicate):
        expired = False
        def timeout():
            nonlocal expired
            expired = True
        watchdog = self.root.after(15_000, timeout)
        try:
            while not expired and not self.errors and not predicate():
                self.root.tk.dooneevent(0)
            self.assertFalse(self.errors, self.errors)
            self.assertFalse(expired, "Timed out waiting for the dialog")
        finally:
            self.root.after_cancel(watchdog)

    def button(self, parent, label):
        return next(w for w in widgets(parent, ttk.Button) if w.cget("text") == label)

    def test_saved_target_picker_replaces_form_only_on_use(self):
        from ragflow_kb_builder.desktop_connections import list_targets, store_target
        from ragflow_kb_builder.desktop_connections_dialog import choose_connection
        from ragflow_kb_builder.desktop_profiles import Profile

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for dataset in ("部署手册", "值班记录"):
                store_target(Profile("dify", "https://fixture.invalid/v1", dataset, api_key="fixture"),
                             directory=folder)
            applied = []
            with patch("ragflow_kb_builder.desktop_connections_dialog.list_targets",
                       side_effect=lambda name: list_targets(name, folder)):
                choose_connection(self.root, Profile("dify", "http://test:bad"), applied.append)
                dialog = next(widgets(self.root, tk.Toplevel))
                dialog.withdraw()
                table = next(widgets(dialog, ttk.Treeview))
                self.until(lambda: len(table.get_children()) == 2)
                row = next(i for i in table.get_children() if table.item(i, "values")[0] == "部署手册")
                table.selection_set(row)
                self.assertEqual(applied, [])
                self.button(dialog, "使用此连接").invoke()
                self.until(lambda: bool(applied))
            self.assertEqual(applied[0].dataset, "部署手册")
            self.assertEqual(applied[0].api_key, "")
            self.assertFalse(dialog.winfo_exists())

    def test_results_focus_filters_output_preview_copy_and_return(self):
        from ragflow_kb_builder.desktop_results_dialog import show_results

        with tempfile.TemporaryDirectory() as tmp:
            batch = Path(tmp)
            artifact = batch / "processed" / "excel_text" / "价目.md"
            artifact.parent.mkdir(parents=True)
            body = "# 工价说明\n\n每小时 40 元。"
            artifact.write_text(body, encoding="utf-8")
            reports = batch / "reports"
            reports.mkdir()
            (reports / "build_report.json").write_text(json.dumps({
                "summary": {"provider": "dify", "mode": "build"},
                "details": [
                    {"original_path": "投入.xlsx", "sheet_name": "工价", "parse_status": "DONE",
                     "processed_path": str(artifact), "document_id": "doc-123"},
                    {"original_path": "投入.xlsx", "sheet_name": "工时", "status": "failed",
                     "error_message": "工作表缺少字段"},
                ],
            }, ensure_ascii=False), encoding="utf-8")
            show_results(self.root, batch)
            review = next(widgets(self.root, tk.Toplevel))
            review.withdraw()
            table = next(widgets(review, ttk.Treeview))
            group = next(widgets(review, ttk.Combobox))
            self.until(lambda: group.get() == "需要检查" and bool(table.selection()))
            self.assertEqual(len(table.get_children()), 1)
            self.assertEqual(table.item(table.selection()[0], "values")[1], "工时")
            self.assertIn("工作表缺少字段", next(widgets(review, tk.Text)).get("1.0", "end"))
            self.assertTrue(self.button(review, "预览产物").instate(["disabled"]))

            group.set("全部状态")
            group.event_generate("<<ComboboxSelected>>")
            self.until(lambda: len(table.get_children()) == 2)
            needle = next(w for w in widgets(review, ttk.Entry) if type(w) is ttk.Entry)
            needle.insert(0, "工价")
            self.assertEqual(len(table.get_children()), 1)
            self.assertEqual(table.item(table.selection()[0], "values")[1], "工价")
            self.button(review, "预览产物").invoke()
            self.until(lambda: bool(list(widgets(review, tk.Toplevel))))
            preview = next(widgets(review, tk.Toplevel))
            preview.withdraw()
            reader = next(widgets(preview, tk.Text))
            self.assertEqual(str(reader.cget("state")), "disabled")
            self.assertEqual(reader.get("1.0", "end-1c"), body)
            # Verify precisely what would be copied, leaving the user's clipboard alone.
            with patch.object(preview, "clipboard_clear") as clear, patch.object(preview, "clipboard_append") as append:
                self.button(preview, "复制预览内容").invoke()
                clear.assert_called_once_with()
                append.assert_called_once_with(body)
            self.button(preview, "关闭").invoke()
            self.assertFalse(preview.winfo_exists())
            self.assertTrue(review.winfo_exists())
            self.assertEqual(review.grab_current(), review)
            self.assertEqual(table.item(table.selection()[0], "values")[1], "工价")
            self.assertEqual(artifact.read_text(encoding="utf-8"), body)

    def test_save_issue_project_restores_only_exact_failed_inputs(self):
        from ragflow_kb_builder.desktop_drafts import EXTENSION, load_draft
        from ragflow_kb_builder.desktop_results_dialog import show_results
        from ragflow_kb_builder.desktop_sources import SourceQueue

        with tempfile.TemporaryDirectory() as tmp:
            batch = Path(tmp)
            queue = SourceQueue()
            for index in ("正确", "异常"):
                path = batch / index / "交接.txt"
                path.parent.mkdir()
                path.write_text(index, encoding="utf-8")
                queue.add_files([path])
            text = "第一行：补充来源。\r\n第二行保留\t缩进。"
            queue.add_text("交接", text)
            good, bad, note = queue.items
            details = [
                {"original_path": str(good.path), "parse_status": "DONE"},
                {"original_path": str(bad.path), "parse_status": "FAIL"},
                {"original_path": str(bad.path), "upload_status": "upload_failed"},
                {"original_path": note.relative_path, "parse_status": "TIMEOUT"},
            ]
            reports = batch / "reports"
            reports.mkdir()
            (reports / "build_report.json").write_text(json.dumps({"summary": {}, "details": details}), encoding="utf-8")
            show_results(self.root, batch, source_items=queue.items)
            review = next(widgets(self.root, tk.Toplevel))
            review.withdraw()
            button = self.button(review, "异常资料另存项目")
            self.until(lambda: button.winfo_manager() == "pack")
            destination = batch / ("复核" + EXTENSION)
            with patch("ragflow_kb_builder.desktop_results_dialog.filedialog.asksaveasfilename",
                       return_value=str(destination)) as choose:
                button.invoke()
                self.until(lambda: button.instate(["!disabled"]) and destination.exists())
                choose.assert_called_once()
            draft = load_draft(destination)
            self.assertFalse(draft.skipped)
            restored_file, restored_note = draft.queue.items
            self.assertEqual(restored_file.path, bad.path)
            self.assertEqual(restored_file.path.read_text(encoding="utf-8"), "异常")
            self.assertEqual((restored_note.kind, restored_note.name, restored_note.content),
                             ("text", "交接.txt", text.encode("utf-8")))

    def test_search_submits_scoped_question_and_clears_stale_evidence(self):
        from ragflow_kb_builder.desktop_profiles import Profile
        from ragflow_kb_builder.desktop_search_dialog import show_search

        key = "example-test-key"
        profile = Profile("dify", "https://kb.invalid/v1", "demo", api_key=key)
        hit = {"rank": 1, "content": "午间 12 点交接。", "document_name": "工作手册",
               "document_id": "d-22", "score": 0.75}
        answers = [
            {"hits": [hit], "first_relevant_rank": 1, "expected_sources": ["d-22"]},
            {"hits": [], "first_relevant_rank": None, "expected_sources": ["d-22"]},
            RuntimeError(f"HTTP 403 · {key}"),
        ]
        with patch("ragflow_kb_builder.desktop_search_dialog.search_knowledge", side_effect=answers) as search:
            show_search(self.root, profile)
            dialog = next(widgets(self.root, tk.Toplevel))
            dialog.withdraw()
            question, expected = (w for w in widgets(dialog, ttk.Entry) if type(w) is ttk.Entry)
            limit = next(widgets(dialog, ttk.Combobox))
            evidence = next(widgets(dialog, tk.Text))
            submit = self.button(dialog, "开始试查")
            def status_contains(value):
                return any(value in w.cget("text") for w in widgets(dialog, tk.Label))
            submit.invoke()
            search.assert_not_called()
            self.assertTrue(status_contains("请先输入"))
            question.insert(0, "  什么时候交接？ ")
            expected.insert(0, "d-22")
            limit.set("3")
            submit.invoke()
            self.assertTrue(submit.instate(["disabled"]))
            self.until(lambda: submit.instate(["!disabled"]))
            search.assert_called_once_with(profile, "什么时候交接？", 3, "d-22")
            text = evidence.get("1.0", "end-1c")
            for value in ("工作手册", "d-22", "0.75", hit["content"]):
                self.assertIn(value, text)
            self.assertTrue(status_contains("第 1 位"))

            submit.invoke()
            self.until(lambda: submit.instate(["!disabled"]))
            self.assertTrue(status_contains("没有返回片段"))
            self.assertEqual(evidence.get("1.0", "end-1c"), "")
            submit.invoke()
            self.until(lambda: submit.instate(["!disabled"]))
            self.assertTrue(status_contains("HTTP 403"))
            self.assertFalse(status_contains(key))
            self.assertEqual(evidence.get("1.0", "end-1c"), "")
            self.assertTrue(question.instate(["!disabled"]))
            self.assertEqual(search.call_count, 3)
