"""Exercise the actual ttk combobox popup, selection events and focus behavior."""

import sys
import unittest
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


@unittest.skipIf(tk is None, "Tkinter unavailable")
class DropdownTests(unittest.TestCase):
    def setUp(self):
        from ragflow_kb_builder.desktop_widgets import install_style

        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(self.root.destroy)
        self.root.attributes("-alpha", 0)
        self.root.geometry("420x260+40+40")
        install_style(self.root)
        self.combo = ttk.Combobox(self.root, state="readonly", values=[f"选项 {i}" for i in range(24)])
        self.combo.pack(padx=15, pady=15)
        self.combo.current(2)
        self.other = ttk.Entry(self.root)
        self.other.pack()
        self.root.update()
        self.call = self.root.tk.call
        self.events = []
        self.combo.bind("<<ComboboxSelected>>", lambda _: self.events.append(self.combo.get()))
        self.combo.focus_force()
        self.root.update()

    def keyboard(self, widget, sequence):
        self.call("event", "generate", str(widget), sequence)
        self.root.update()

    def test_native_popup_uses_branded_list_and_keyboard_commits_once(self):
        from ragflow_kb_builder.desktop_widgets import BERRY, INK, WHITE
        style = ttk.Style(self.root)
        self.assertEqual(style.lookup("TCombobox", "foreground", ("readonly", "focus")), INK)
        self.assertEqual(style.lookup("TCombobox", "bordercolor", ("readonly", "focus")), BERRY)
        self.assertNotEqual(style.lookup("TCombobox", "fieldbackground", ("disabled",)),
                            style.lookup("TCombobox", "fieldbackground", ("readonly",)))
        self.keyboard(self.combo, "<Alt-KeyPress-Down>")
        self.assertTrue(self.combo.instate(["pressed"]))
        popup = self.call("ttk::combobox::PopdownWindow", self.combo)
        listing = str(popup) + ".f.l"
        self.assertEqual(str(self.call(listing, "cget", "-selectbackground")), BERRY)
        self.assertEqual(str(self.call(listing, "cget", "-selectforeground")), WHITE)
        self.assertEqual(int(self.call(listing, "cget", "-height")), 8)
        self.assertTrue(int(self.call("winfo", "ismapped", str(popup) + ".f.sb")))
        self.keyboard(listing, "<KeyPress-End>")
        self.assertGreater(float(self.call(listing, "yview")[0]), 0)
        self.keyboard(listing, "<KeyPress-Return>")
        self.assertFalse(self.combo.instate(["pressed"]))
        self.assertEqual(self.events, ["选项 23"])
        self.keyboard(self.combo, "<KeyPress-F4>")
        self.keyboard(listing, "<KeyPress-Home>")
        self.keyboard(listing, "<KeyPress-Escape>")
        self.assertEqual(self.combo.get(), "选项 23")
        self.assertEqual(self.events, ["选项 23"])
        self.combo.state(["disabled"])
        self.keyboard(self.combo, "<KeyPress-space>")
        self.assertFalse(self.combo.instate(["pressed"]))

    def test_popup_row_spacing_and_mouse_selection_preserve_raw_provider_names(self):
        options = ("provider name", "  literal spaces", "中文 {资料} $x")
        self.combo.configure(values=options)
        self.combo.current(0)
        self.keyboard(self.combo, "<KeyPress-F4>")
        popup = self.call("ttk::combobox::PopdownWindow", self.combo)
        listing = str(popup) + ".f.l"
        scale = self.root.winfo_fpixels("1i") / 96
        first = self.call(listing, "bbox", 0)
        second = self.call(listing, "bbox", 1)
        height = (second[1] - first[1]) / scale
        self.assertTrue(25 <= height <= 30, height)
        font = self.call(listing, "cget", "-font")
        inset = int(self.call("font", "measure", font, "\u2002")) / scale
        self.assertTrue(7 <= inset <= 11, inset)
        self.assertEqual(int(self.call(listing, "cget", "-selectborderwidth")), 0)
        self.assertEqual(self.call(listing, "get", 2), "\u2002" + options[2])
        for event in ("<Motion>", "<ButtonPress-1>", "<ButtonRelease-1>"):
            self.call("event", "generate", listing, event, "-x", 16, "-y", second[1] + 6)
        self.root.update()
        self.assertEqual(self.events, [options[1]])
        self.assertEqual(self.combo.get(), options[1])
        self.keyboard(self.combo, "<KeyPress-F4>")
        self.assertEqual(self.call(listing, "get", 1), "\u2002" + options[1])
        self.keyboard(listing, "<KeyPress-Escape>")

    def test_hover_wheel_does_not_commit_or_swallow_parent_scroll(self):
        parent_events = []
        self.root.bind("<MouseWheel>", lambda _: parent_events.append("wheel"))
        self.other.focus_force()
        self.root.update()
        windowing = self.call("tk", "windowingsystem")
        if windowing == "x11":
            wheel = "<Button-5>"
            extra = {}
            self.root.bind(wheel, lambda _: parent_events.append("wheel"))
        else:
            wheel = "<MouseWheel>"
            extra = {"delta": -1 if windowing == "aqua" else -120}
        self.combo.event_generate(wheel, **extra)
        self.root.update()
        self.assertEqual((self.combo.current(), parent_events), (2, ["wheel"]))
        self.combo.focus_force()
        self.root.update()
        self.combo.event_generate(wheel, **extra)
        self.root.update()
        self.assertEqual((self.combo.current(), parent_events), (3, ["wheel"]))
        self.assertEqual(self.events, ["选项 3"])

    def test_scaled_chevron_and_editable_space(self):
        from ragflow_kb_builder.desktop_combobox import _chevron
        icon = _chevron(self.root, 2, "#442233")
        self.assertEqual((icon.width(), icon.height()), (58, 28))
        editable = ttk.Combobox(self.root)
        editable.pack()
        self.root.update()
        editable.focus_force()
        self.keyboard(editable, "<KeyPress-space>")
        self.assertEqual(editable.get(), " ")
        self.assertFalse(editable.instate(["pressed"]))
