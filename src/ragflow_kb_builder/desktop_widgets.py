"""Native workbench colors, form controls, and small dialogs."""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk

from .app_identity import inherit_dialog_icons

from .desktop_theme import empty_folder, install_controls, symbol

WHITE = "#ffffff"
INK = "#241b24"
MUTED = "#645b65"
EDGE = "#ded8de"
MIST = "#f6f4f6"
PLUM = "#30202e"
BERRY = "#902d59"
BLUSH = "#f6e6ed"
SOFT = "#dbc9d6"
FONT = "Microsoft YaHei UI" if sys.platform == "win32" else "TkDefaultFont"
MONO = "Consolas" if sys.platform == "win32" else "TkFixedFont"


def text(parent, message="", size=10, *, bold=False, color=INK, bg=WHITE, **kw):
    kw.setdefault("anchor", "w")
    return tk.Label(parent, text=message, bg=bg, fg=color, borderwidth=0,
                    font=(FONT, size, "bold" if bold else "normal"), **kw)


def action(parent, caption, fn, role="Normal", *, icon=None):
    button = ttk.Button(parent, text=caption, command=fn, width=-1, style=role + ".TButton")
    if icon:
        ink = WHITE if role == "Primary" else MUTED
        button.configure(image=symbol(parent._root(), icon, ink, 16), compound="left")
    return button


def install_style(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", font=(FONT, 10))
    install_controls(root, style)
    style.configure("Inline.Normal.TButton", font=(FONT, 9), padding=(8, 0))
    from .desktop_combobox import install_dropdowns
    install_dropdowns(root, style)
    style.configure("TCheckbutton", background=WHITE, foreground=INK)
    style.configure("Service.TCheckbutton", background=MIST, foreground=INK)
    style.configure("TRadiobutton", background=WHITE, foreground=INK, padding=(1, 4))
    for control in ["TCheckbutton", "TRadiobutton"]:
        style.map(control, background=[("active", WHITE)])
    style.configure("Mode.TRadiobutton", background=WHITE, foreground=INK, font=(FONT, 11, "bold"))
    style.map("Mode.TRadiobutton", background=[("selected", "#fcf4f8"), ("active", WHITE)])
    style.configure("Sample.Treeview", rowheight=26, font=(FONT, 9), borderwidth=0, background=WHITE)
    style.configure("Sample.Treeview.Heading", background="#e6eee8", foreground="#315441",
                    padding=(2, 2), font=(FONT, 9, "bold"))
    for direction in ("Vertical", "Horizontal"):
        scrollbar = direction + ".TScrollbar"
        style.configure(scrollbar, background="#d6ced5", troughcolor=MIST, bordercolor=MIST,
                        darkcolor="#d6ced5", lightcolor="#d6ced5", arrowcolor=MUTED,
                        gripcount=0, arrowsize=10, relief="flat")
        style.map(scrollbar, background=[("active", "#c1b3be")])
    style.configure("TProgressbar", troughcolor=MIST, background=BERRY, borderwidth=0)


def empty_art(parent):
    return tk.Label(parent, image=empty_folder(parent._root()), bg=MIST, bd=0)


def modal(parent, title, width, height):
    previous = parent.grab_current()
    dialog = tk.Toplevel(parent)
    inherit_dialog_icons(dialog)
    dialog.title(title)
    dialog.transient(parent)
    dialog.configure(bg=WHITE)
    screen_width, screen_height = parent.winfo_screenwidth(), parent.winfo_screenheight()
    width, height = min(width, screen_width-20), min(height, screen_height-78)
    x = max(0, min(screen_width-width-10, parent.winfo_rootx() + (parent.winfo_width() - width) // 2))
    y = max(0, min(screen_height-height-60, parent.winfo_rooty() + (parent.winfo_height() - height) // 2))
    dialog.geometry(f"{width}x{height}+{x}+{y}")
    dialog.bind("<Escape>", lambda _e: dialog.destroy())
    dialog.grab_set()
    if previous is not None:
        # Returning from an artifact preview must keep its parent result dialog modal.
        def restore(event):
            if event.widget is dialog:
                try:
                    if previous.winfo_exists() and previous.grab_current() in (None, dialog):
                        previous.grab_set()
                except tk.TclError:
                    pass
        dialog.bind("<Destroy>", restore)
    return dialog


def note_dialog(parent, submit, *, initial_title="", initial_body="", editing=False):
    window = modal(parent, "编辑文本" if editing else "粘贴文本", 510, 400)
    window.minsize(400, 315)
    box = tk.Frame(window, bg=WHITE, padx=18, pady=15)
    box.pack(fill="both", expand=True)
    text(box, "文本名称", bold=True).pack(anchor="w", pady=(0, 4))
    title = ttk.Entry(box)
    title.insert(0, initial_title)
    title.pack(fill="x")
    text(box, "正文", bold=True).pack(anchor="w", pady=(10, 4))
    body = tk.Text(box, font=(FONT, 10), wrap="word", height=4, padx=8, pady=6, relief="solid", bd=1,
                   undo=True)
    body.pack(fill="both", expand=True)
    body.insert("1.0", initial_body)
    error = text(box, color=BERRY, size=9, justify="left", wraplength=440)
    error.pack(fill="x", pady=(4, 0))
    footer = tk.Frame(box, bg=WHITE)
    footer.pack(fill="x", pady=(10, 0))
    def finish():
        name, value = title.get().strip(), body.get("1.0", "end-1c")
        if not name or not value.strip():
            error.configure(text="请填写名称和正文。")
            return
        try:
            problem = submit(name, value)
        except ValueError as exc:
            problem = str(exc)
        if problem:
            error.configure(text=problem)
        else:
            window.destroy()
    action(footer, "保存修改" if editing else "添加到本批次", finish, "Primary").pack(side="right")
    action(footer, "取消", window.destroy, "Quiet").pack(side="right", padx=4)
    title.focus_set()
    window.bind("<Control-Return>", lambda _e: finish())
