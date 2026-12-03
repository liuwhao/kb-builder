"""Exercise real connection-form geometry, keyboard access and independent secret controls."""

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


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


@unittest.skipIf(tk is None, "Tkinter unavailable")
class ConnectionFormTests(unittest.TestCase):
    def setUp(self):
        from ragflow_kb_builder.desktop import Workbench
        from ragflow_kb_builder.desktop_profiles import default_profile

        try:
            with patch.object(tk.Tk, "readprofile"):
                self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.root.attributes("-alpha", 0)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Workbench(self.root, Path(tmp.name))
        self.root.geometry("790x610+0+0")
        p = default_profile("pgvector")
        p.api_key, p.embedding_api_key = "fixture-store", "fixture-embed"
        self.app.loaded[p.provider] = p, False
        self.app._apply_profile(p)
        self.app.navigate(1)
        self.root.update()

    def control(self, caption, kind=ttk.Button):
        return next(w for w in descendants(self.app.body) if isinstance(w, kind) and w.cget("text") == caption)

    def test_same_row_geometry_and_independent_reveal(self):
        app = self.app
        self.assertEqual(app.secret_entry.winfo_rooty(), app.embedding_secret_entry.winfo_rooty())
        self.assertLess(app.secret_entry.winfo_rootx(), app.embedding_secret_entry.winfo_rootx())
        checks = [w for w in descendants(app.body) if isinstance(w, ttk.Checkbutton) and w.cget("text") == "显示"]
        checks[0].invoke()
        self.assertEqual(app.secret_entry.cget("show"), "")
        self.assertEqual(app.embedding_secret_entry.cget("show"), "•")
        checks[1].invoke()
        app.fields["embedding_url"].set("https://new.example/model/v1")
        self.assertEqual(app.embedding_secret_entry.cget("show"), "•")
        self.assertEqual(app.fields["embedding_api_key"].get(), "")
        self.assertEqual(app.fields["api_key"].get(), "fixture-store")
        self.assertFalse(app.embedding_reveal.get())

    def test_tall_address_shortcut_keeps_service_credentials_aligned(self):
        # Reproduce font/DPI combinations where the URI shortcut is taller
        # than the neighbouring embedding address entry.
        ttk.Style(self.root).configure("Inline.Normal.TButton", padding=(8, 15))
        self.root.update()
        self.assertGreater(self.control("分项填写…").winfo_reqheight(), self.app.secret_entry.winfo_reqheight())
        self.assertEqual(self.app.secret_entry.winfo_rooty(), self.app.embedding_secret_entry.winfo_rooty())

    def test_narrow_form_stacks_scrolls_advanced_and_keeps_platform_choice(self):
        self.root.minsize(450, 420)
        self.root.geometry("555x440+0+0")
        self.root.update()
        self.assertEqual(self.app.secret_entry.winfo_rootx(), self.app.embedding_secret_entry.winfo_rootx())
        self.assertLess(self.app.secret_entry.winfo_rooty(), self.app.embedding_secret_entry.winfo_rooty())
        canvas = next(w for w in self.app.body.winfo_children() if isinstance(w, tk.Canvas))
        combo = next(w for w in descendants(self.app.body) if isinstance(w, ttk.Combobox))
        before = combo.get()
        combo.event_generate("<MouseWheel>", delta=-120)
        self.root.update()
        self.assertEqual(combo.get(), before)
        self.assertGreater(canvas.yview()[0], 0)
        expand = self.control("展开高级设置")
        expand.invoke()
        self.root.update()
        import_button = self.control("导入已有 YAML 配置…")
        self.assertTrue(import_button.winfo_ismapped())
        self.assertGreaterEqual(import_button.winfo_rooty(), canvas.winfo_rooty())
        self.assertLessEqual(import_button.winfo_rooty() + import_button.winfo_height(),
                             canvas.winfo_rooty() + canvas.winfo_height() + 1)
        self.control("收起高级设置").invoke()
        self.root.update()
        self.assertFalse(import_button.winfo_ismapped())
        combo.focus_force()
        self.root.update()
        self.assertAlmostEqual(canvas.yview()[0], 0)
        self.assertEqual(self.app.fields["api_key"].get(), "fixture-store")
