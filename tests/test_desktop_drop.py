"""Windows TkDnD integration using its CF_HDROP event dispatch and real temp files."""

import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@unittest.skipUnless(sys.platform == "win32", "Windows CF_HDROP integration")
class DesktopDropTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from ragflow_kb_builder.desktop import Workbench

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        self.root = root
        self.app = Workbench(root, Path.cwd())
        self.root.update_idletasks()
        self.tcl = root.tk.call
        self.test_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.test_dir.cleanup)
        if not self.app.drop_format:
            self.skipTest("This interpreter has no native TkDnD extension")

    def drop(self, paths):
        target = self.app.drop_target
        self.assertIn("CF_HDROP", str(self.tcl("bind", target._w, "<<DropTargetTypes>>")))
        self.assertTrue(self.tcl("package", "present", "tkdnd"))
        enter = self.tcl("tkdnd::olednd::HandleDragEnter", target._w, ("CF_HDROP",), ("copy",),
                         (), 20, 20, (15,))
        self.assertEqual(enter, "copy")
        # Tcl quotes each path as a list member exactly as native handling expects.
        result = self.tcl("tkdnd::olednd::HandleDrop", target._w, (), 20, 20,
                          "CF_HDROP", tuple(p.as_posix() for p in paths))
        self.assertEqual(result, "copy")
        deadline = time.monotonic() + 8
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(self.app.busy)

    def test_native_drop_on_empty_then_table_with_spaced_unicode_paths(self):
        base = Path(self.test_dir.name)
        folder = base / "资料 手册"
        folder.mkdir()
        first = folder / "运行 指引.md"
        first.write_text("运行方法", encoding="utf-8")
        standalone = base / "文字 {稿件}.txt"
        standalone.write_text("说明", encoding="utf-8")
        bad = base / "skip.bin"
        bad.write_bytes(b"ignored")
        self.drop([folder, first, standalone, bad])
        self.assertEqual({item.name for item in self.app.sources.items}, {first.name, standalone.name})
        self.assertIn("新增 2 项 · 重复 1 项 · 跳过 1 项", self.app.notification)
        self.assertEqual(self.app.table.item(self.app.sources.items[0].key, "values")[3], "资料 手册/运行 指引.md")
        self.drop([standalone])
        self.assertIn("新增 0 项 · 重复 1 项", self.app.notification)
