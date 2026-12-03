"""Exercise the preflight dialog and the shared gate on the actual desktop run page."""

import os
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


def descendants(parent):
    for child in parent.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipIf(tk is None, "Tkinter is unavailable")
class PreflightDialogTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        env = patch.dict(os.environ, {key: folder.name for key in ("LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME")})
        env.start()
        self.addCleanup(env.stop)
        try:
            with patch.object(tk.Tk, "readprofile"):
                self.root = tk.Tk()
        except tk.TclError as exc:
            if "display" in str(exc).lower():
                self.skipTest(str(exc))
            raise
        self.root.withdraw()
        self.addCleanup(self.close)
        self.errors = []
        self.root.report_callback_exception = lambda _kind, exc, _tb: self.errors.append(str(exc))

    def close(self):
        # Let ttk deliver any pending theme changes to this interpreter before the next test starts.
        self.root.update_idletasks()
        self.root.destroy()

    def until(self, predicate):
        expired = []
        timer = self.root.after(15_000, lambda: expired.append(True))
        try:
            while not predicate() and not self.errors and not expired:
                self.root.tk.dooneevent(0)
            self.assertFalse(self.errors, self.errors)
            self.assertFalse(expired, "Timed out waiting for Tk")
        finally:
            self.root.after_cancel(timer)

    def popup(self):
        self.until(lambda: any(isinstance(w, tk.Toplevel) for w in self.root.winfo_children()))
        dialog = next(w for w in self.root.winfo_children() if isinstance(w, tk.Toplevel))
        dialog.withdraw()
        return dialog

    def button(self, parent, caption):
        return next(w for w in descendants(parent) if isinstance(w, ttk.Button) and w.cget("text") == caption)

    def test_on_demand_contents_are_paged_and_source_queue_is_preserved(self):
        from ragflow_kb_builder.desktop_preflight import inspect_batch
        from ragflow_kb_builder.desktop_preflight_dialog import PAGE_SIZE, show_preflight
        from ragflow_kb_builder.desktop_profiles import Profile
        from ragflow_kb_builder.desktop_sources import SourceQueue

        q = SourceQueue()
        for i in range(PAGE_SIZE + 1):
            q.add_text(f"笔记-{i:02}", "同一个内容")
        items = q.items
        steps = []
        with patch("ragflow_kb_builder.desktop_preflight.source_digest", side_effect=AssertionError("eager read")):
            report = inspect_batch(items, Profile(), True)
            dialog = show_preflight(self.root, report, steps.append, items)
            dialog.withdraw()
        detail = next(w for w in descendants(dialog) if isinstance(w, tk.Text))
        self.assertIn("资料来源", detail.get("1.0", "end"))
        self.assertEqual(str(detail.cget("state")), "disabled")
        self.button(dialog, "查找内容副本").invoke()
        self.until(lambda: "第 1 组" in detail.get("1.0", "end"))
        last = items[-1].display_source
        self.assertNotIn(last, detail.get("1.0", "end"))
        self.button(dialog, "下一页").invoke()
        self.assertIn(last, detail.get("1.0", "end"))
        self.button(dialog, "检查明细").invoke()
        self.assertIn("目标配置", detail.get("1.0", "end"))
        self.button(dialog, "返回资料页").invoke()
        self.assertEqual(steps, [0])
        self.assertEqual(q.items, items)

    def test_run_page_optional_inspection_and_shared_stale_source_gate(self):
        from ragflow_kb_builder import desktop

        gui = desktop.Workbench(self.root, self.folder)
        path = self.folder / "说明.md"
        path.write_text("第一版", encoding="utf-8")
        gui.sources.add_files([path])
        gui.navigate(2)
        with patch.object(desktop, "run_batch") as launch:
            self.button(self.root, "运行前检查").invoke()
            view = self.popup()
            self.assertIn("本地检查通过", [w.cget("text") for w in descendants(view) if isinstance(w, tk.Label)])
            self.button(view, "完成").invoke()
            path.unlink()
            gui.start()
            view = self.popup()
            detail = next(w for w in descendants(view) if isinstance(w, tk.Text))
            self.assertIn(str(path), detail.get("1.0", "end"))
            self.assertIn("移动", detail.get("1.0", "end"))
            self.button(view, "返回资料页").invoke()
            self.assertEqual(gui.step, 0)
            gui.sources.clear()
            gui.sources.add_text("待处理", "新文本")
            gui.offline.set(False)
            gui.navigate(2)
            gui.start()
            view = self.popup()
            detail = next(w for w in descendants(view) if isinstance(w, tk.Text))
            self.assertIn("API Key", detail.get("1.0", "end"))
            self.assertIn("知识库名称", detail.get("1.0", "end"))
            with patch.object(gui, "_load_platform"):
                self.button(view, "前往平台连接").invoke()
            self.assertEqual(gui.step, 1)
            launch.assert_not_called()

    def test_organize_requires_a_chosen_survivor_and_preserves_other_groups_and_files(self):
        from ragflow_kb_builder import desktop

        gui = desktop.Workbench(self.root, self.folder)
        paths = []
        for folder in ("甲", "乙"):
            path = self.folder / folder / "同名.txt"
            path.parent.mkdir()
            path.write_text("一组", encoding="utf-8")
            paths.append(path)
        gui.sources.add_files(paths)
        gui.sources.add_text("同组笔记", "一组")
        gui.sources.add_text("另一组甲", "二组")
        gui.sources.add_text("另一组乙", "二组")
        items = gui.sources.items
        gui.navigate(2)
        self.button(self.root, "运行前检查").invoke()
        view = self.popup()
        self.button(view, "查找内容副本").invoke()
        organize = self.button(view, "整理副本…")
        self.until(lambda: organize.winfo_manager() == "pack")
        organize.invoke()
        arrange = next(w for w in view.winfo_children() if isinstance(w, tk.Toplevel))
        arrange.withdraw()
        confirm = self.button(arrange, "从本批次移除其余 2 份")
        self.assertTrue(confirm.instate(["disabled"]))
        self.button(arrange, "取消").invoke()
        self.assertEqual(gui.sources.items, items)
        organize.invoke()
        arrange = next(w for w in view.winfo_children() if isinstance(w, tk.Toplevel))
        arrange.withdraw()
        listing = next(w for w in descendants(arrange) if isinstance(w, tk.Listbox))
        self.assertEqual(listing.get(0, "end"), (str(paths[0]), str(paths[1]), "粘贴文本/同组笔记.txt"))
        self.root.update_idletasks()
        listing.winfo_id()
        listing.selection_set(1)
        listing.event_generate("<<ListboxSelect>>", when="tail")
        self.until(lambda: not self.button(arrange, "从本批次移除其余 2 份").instate(["disabled"]))
        self.button(arrange, "从本批次移除其余 2 份").invoke()
        self.until(lambda: not view.winfo_exists())
        self.assertEqual(gui.step, 0)
        self.assertEqual(gui.sources.items, (items[1], items[3], items[4]))
        self.assertEqual([path.read_text(encoding="utf-8") for path in paths], ["一组", "一组"])
