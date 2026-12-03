"""The workbench mark in the Windows shell, native Tk windows and in-app header."""

import struct
import sys
import tkinter as tk
from pathlib import Path


APP_ID = "KBBuilder.KnowledgeWorkbench.Desktop"
ASSETS = Path(__file__).resolve().parent


def set_windows_app_id() -> None:
    """Set the same taskbar grouping ID across launches and app upgrades, before creating Tk."""
    if sys.platform == "win32":
        import ctypes
        shell = ctypes.WinDLL("shell32")
        set_id = shell.SetCurrentProcessExplicitAppUserModelID
        set_id.argtypes = [ctypes.c_wchar_p]
        set_id.restype = ctypes.c_long
        set_id(APP_ID)


def header_logo(master) -> tk.PhotoImage:
    """Return the 32 px mark with alpha transparency. Its widget owner keeps the reference."""
    return tk.PhotoImage(master=master, file=str(ASSETS / "workbench-mark.png"))


def install_window_icons(root: tk.Tk) -> None:
    icon = ASSETS / "workbench.ico"
    data = icon.read_bytes()
    count, = struct.unpack_from("<H", data, 4)
    photos = []
    for index in range(count):
        # Our ICO contains lossless PNG frames. Supply every size to Tk, including the 16 px drawing.
        length, offset = struct.unpack_from("<II", data, 6 + 16 * index + 8)
        photos.append(tk.PhotoImage(master=root, data=data[offset:offset + length], format="png"))
    root._kb_window_photos = photos
    if sys.platform == "win32":
        root.wm_iconbitmap(default=str(icon))
    root.wm_iconphoto(True, *photos)
    if sys.platform == "win32":
        # Set both the inherited Tk window-class icons and the main HWND's explicit icon handles.
        root.wm_iconphoto(False, *photos)


def inherit_dialog_icons(dialog: tk.Toplevel) -> None:
    if sys.platform == "win32":
        # Some Tk builds supply the generic class HICON when Windows asks a dialog directly.
        photos = getattr(dialog.nametowidget("."), "_kb_window_photos", ())
        if photos:
            dialog.wm_iconphoto(False, *photos)
