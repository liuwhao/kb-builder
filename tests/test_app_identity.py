"""Check the source art and the actual Tk/Windows window icons without opening visible windows."""

import ctypes
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import tkinter as tk
except ImportError:
    tk = None

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src" / "ragflow_kb_builder"
sys.path.insert(0, str(ROOT / "src"))


class IdentityTests(unittest.TestCase):
    def test_ico_frames_and_header_share_source_art(self):
        ico = (ASSETS / "workbench.ico").read_bytes()
        reserved, kind, count = struct.unpack_from("<HHH", ico)
        self.assertEqual((reserved, kind), (0, 1))
        frames = {}
        for index in range(count):
            w, h, _, _, planes, bits, size, offset = struct.unpack_from("<BBBBHHII", ico, 6 + index * 16)
            frame = ico[offset:offset + size]
            self.assertEqual(frame[:8], b"\x89PNG\r\n\x1a\n")
            self.assertEqual(struct.unpack_from(">II", frame, 16), (w or 256, h or 256))
            self.assertEqual((planes, bits, frame[25]), (1, 32, 6))  # PNG RGBA
            frames[w or 256] = frame
        self.assertTrue({16, 20, 24, 30, 32, 40, 48, 64, 96, 256} <= frames.keys())
        self.assertEqual(frames[32], (ASSETS / "workbench-mark.png").read_bytes())

    @unittest.skipUnless(sys.platform == "win32" and tk, "Windows shell and Tk required")
    def test_shell_identity_and_small_large_icons_on_root_and_dialog(self):
        from ctypes import wintypes as wt
        from ragflow_kb_builder.app_identity import APP_ID, header_logo, install_window_icons, set_windows_app_id
        from ragflow_kb_builder.desktop_widgets import modal

        set_windows_app_id()
        app_id = ctypes.c_wchar_p()
        self.assertEqual(ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(app_id)), 0)
        try:
            self.assertEqual(app_id.value, APP_ID)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(ctypes.cast(app_id, ctypes.c_void_p))
        with patch.object(tk.Tk, "readprofile"):
            root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        install_window_icons(root)
        logo = header_logo(root)
        self.assertEqual((logo.width(), logo.height()), (32, 32))
        self.assertTrue(logo.transparency_get(0, 0))
        dialog = modal(root, "临时验证", 200, 100)
        dialog.withdraw()
        root.update_idletasks()

        user = ctypes.WinDLL("user32")
        user.GetAncestor.argtypes = [wt.HWND, wt.UINT]
        user.GetAncestor.restype = wt.HWND
        user.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        user.SendMessageW.restype = ctypes.c_ssize_t
        for window in (root, dialog):
            hwnd = user.GetAncestor(window.winfo_id(), 2)
            # Require explicit native icons. A nonzero class default can be the standard Tk feather.
            small = user.SendMessageW(hwnd, 0x007f, 0, 0)
            large = user.SendMessageW(hwnd, 0x007f, 1, 0)
            self.assertTrue(small and large)
            self.assertNotEqual(small, large)
