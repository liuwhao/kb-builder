"""Read-only source inspection before a desktop batch is submitted."""

import tkinter as tk
from tkinter import ttk

from .desktop_task import background
from .desktop_widgets import BERRY, EDGE, FONT, INK, MIST, MUTED, WHITE, action, modal, text


def open_source_preview(parent, item, size):
    return show_preview(parent, item, None, size)


def show_preview(parent, item, preview, size):
    """Display an available excerpt, or open immediately and read the selected source."""
    width = min(760, max(420, parent.winfo_screenwidth() - 55))
    height = min(550, max(365, parent.winfo_screenheight() - 100))
    window = modal(parent, "预览资料", width, height)
    window.minsize(min(width, 430), min(height, 350))
    box = tk.Frame(window, bg=WHITE, padx=19, pady=15)
    box.pack(fill="both", expand=True)
    title = text(box, preview.title if preview else item.name, 15, bold=True, justify="left", wraplength=width-50)
    title.pack(fill="x")
    kind = {"file": "本地文件", "folder": "文件夹内的文件", "text": "粘贴文本"}.get(item.kind, "资料")
    text(box, f"{kind}   ·   {size}", 10, color=MUTED).pack(anchor="w", pady=(3, 9))
    source = tk.Frame(box, bg=MIST, padx=9, pady=6)
    source.pack(fill="x")
    text(source, "来源", 9, color=MUTED, bg=MIST).pack(side="left", padx=(0, 8))
    location = tk.Entry(source, font=(FONT, 9), relief="flat", bd=0,
                        readonlybackground=MIST, fg=INK, width=10)
    location.insert(0, str(item.origin))
    location.configure(state="readonly")
    location.pack(side="left", fill="x", expand=True)
    footer = tk.Frame(box, bg=WHITE)
    footer.pack(side="bottom", fill="x", pady=(9, 0))
    feedback = text(footer, "", 9, color=BERRY)
    feedback.pack(side="left")
    def copy():
        window.clipboard_clear()
        window.clipboard_append(body.get("1.0", "end-1c"))
        feedback.configure(text="内容已复制")
    action(footer, "关闭", window.destroy).pack(side="right")
    copy_button = action(footer, "复制预览内容", copy, "Soft")
    copy_button.pack(side="right", padx=(0, 6))
    copy_button.state(["disabled"])
    detail = text(box, "正在读取资料…", 9, color=MUTED, justify="left", wraplength=width-50)
    detail.pack(fill="x", pady=(10, 6))
    area = tk.Frame(box, bg=EDGE, padx=1, pady=1)
    area.pack(fill="both", expand=True)
    body = tk.Text(area, bg=WHITE, fg=INK, bd=0, wrap="word", font=(FONT, 11),
                   padx=12, pady=10, spacing1=2, spacing3=3, height=3)
    scrollbar = ttk.Scrollbar(area, command=body.yview)
    body.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    body.pack(fill="both", expand=True)
    body.configure(state="disabled")
    def select_all(_event):
        body.tag_add("sel", "1.0", "end-1c")
        return "break"
    body.bind("<Control-a>", select_all)
    body.focus_set()
    def wrap(event):
        title.configure(wraplength=max(100, event.width-40))
        detail.configure(wraplength=max(100, event.width-40))
    box.bind("<Configure>", wrap)

    def loaded(value, error):
        if error:
            detail.configure(text=error, fg=BERRY)
            return
        title.configure(text=value.title)
        detail.configure(text=value.detail)
        body.configure(state="normal")
        body.insert("1.0", value.text)
        body.configure(state="disabled")
        copy_button.state(["!disabled"])

    if preview is None:
        def read():
            from .desktop_preview import preview_source
            return preview_source(item)
        background(window, read, loaded)
    else:
        loaded(preview, None)
    return window
