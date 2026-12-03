"""Explicit open/save actions for a reusable desktop source queue."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .desktop_drafts import EXTENSION, LoadedDraft, load_draft, save_draft
from .desktop_sources import SourceQueue
from .desktop_task import background
from .desktop_widgets import FONT, INK, MIST, MUTED, WHITE, action, modal, text


FILE_TYPES = [("KB Builder 项目", "*" + EXTENSION)]


def _run(parent, title, work):
    """Keep Tk events on the main thread while the worker verifies file contents."""
    dialog = modal(parent, title, 440, 115)
    dialog.resizable(False, False)
    dialog.unbind("<Escape>")
    dialog.protocol("WM_DELETE_WINDOW", lambda: None)
    text(dialog, "正在核对项目中的资料…", color=MUTED).pack(
        anchor="w", padx=18, pady=(16, 9))
    progress = ttk.Progressbar(dialog, mode="indeterminate")
    progress.pack(fill="x", padx=18)
    progress.start(25)
    completed = None

    def receive(value, error):
        nonlocal completed
        completed = value, error
        progress.stop()
        dialog.destroy()

    background(dialog, work, receive)
    parent.wait_window(dialog)
    if completed is None:
        return None
    value, error = completed
    if error is not None:
        messagebox.showerror(title, str(error), parent=parent)
        return None
    return value


def save_draft_dialog(parent, queue: SourceQueue) -> Path | None:
    items = queue.items
    if not items:
        messagebox.showinfo("保存项目", "请先添加文件、文件夹或文本。", parent=parent)
        return None
    filename = filedialog.asksaveasfilename(
        parent=parent, title="保存项目（含文件路径和粘贴正文）",
        initialfile="知识库资料" + EXTENSION, defaultextension=EXTENSION, filetypes=FILE_TYPES,
        confirmoverwrite=True,
    )
    if not filename:
        return None
    return _run(parent, "保存项目", lambda: save_draft(Path(filename), items))


def _review_skipped(parent, loaded: LoadedDraft, current_count: int) -> bool:
    count = len(loaded.queue.items)
    dialog = modal(parent, "核对项目资料", 575, 360)
    dialog.minsize(410, 260)
    body = tk.Frame(dialog, bg=WHITE, padx=18, pady=16)
    body.pack(fill="both", expand=True)
    text(body, f"可载入 {count} 项，已跳过 {len(loaded.skipped)} 项", size=13, bold=True).pack(anchor="w")
    hint = "下列资料未通过检查，请核对原文件后重新添加。"
    if current_count and count:
        hint += f" 继续将替换当前的 {current_count} 项资料。"
    text(body, hint, size=9, color=MUTED, wraplength=510, justify="left").pack(fill="x", pady=(4, 10))
    issues = tk.Frame(body, bg=MIST)
    issues.pack(fill="both", expand=True)
    details = tk.Text(issues, bg=MIST, fg=INK, font=(FONT, 9), relief="flat", wrap="word",
                      padx=8, pady=6, height=4)
    scroll = ttk.Scrollbar(issues, orient="vertical", command=details.yview)
    details.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    details.pack(side="left", fill="both", expand=True)
    page = 0
    rows_per_page = 100
    def show_page(offset=0):
        nonlocal page
        page += offset
        start = page * rows_per_page
        stop = min(start + rows_per_page, len(loaded.skipped))
        details.configure(state="normal")
        details.delete("1.0", "end")
        details.insert("1.0", "\n".join(loaded.skipped[start:stop]))
        details.configure(state="disabled")
        if len(loaded.skipped) > rows_per_page:
            page_label.configure(text=f"第 {start + 1}–{stop} 条")
            previous.state(["!disabled"] if page else ["disabled"])
            following.state(["!disabled"] if stop < len(loaded.skipped) else ["disabled"])

    if len(loaded.skipped) > rows_per_page:
        pager = tk.Frame(body, bg=WHITE)
        pager.pack(fill="x", pady=(4, 0))
        page_label = text(pager, color=MUTED, size=9)
        page_label.pack(side="left")
        following = action(pager, "下一页", lambda: show_page(1), "Quiet")
        following.pack(side="right")
        previous = action(pager, "上一页", lambda: show_page(-1), "Quiet")
        previous.pack(side="right")
    show_page()
    footer = tk.Frame(body, bg=WHITE)
    footer.pack(fill="x", pady=(12, 0))
    accepted = False

    def accept():
        nonlocal accepted
        accepted = True
        dialog.destroy()

    if count:
        label = "替换并载入可用资料" if current_count else "载入可用资料"
        action(footer, label, accept, "Primary").pack(side="right")
    close = action(footer, "取消" if count else "关闭", dialog.destroy)
    close.pack(side="right", padx=6)
    close.focus_set()
    parent.wait_window(dialog)
    return accepted


def open_draft_dialog(parent, queue: SourceQueue) -> SourceQueue | None:
    filename = filedialog.askopenfilename(parent=parent, title="打开资料项目", filetypes=FILE_TYPES)
    if not filename:
        return None
    loaded = _run(parent, "打开资料项目", lambda: load_draft(
        Path(filename), max_file_bytes=queue.max_file_bytes, exclude_patterns=queue.exclude_patterns))
    if loaded is None:
        return None
    current_count = len(queue.items)
    if loaded.skipped:
        if not _review_skipped(parent, loaded, current_count):
            return None
    elif current_count and not messagebox.askyesno(
        "替换当前资料？", f"用项目中的 {len(loaded.queue.items)} 项资料替换当前 {current_count} 项？",
        detail="尚未保存的队列和粘贴文本将被替换。", default=messagebox.NO, parent=parent,
    ):
        return None
    return loaded.queue if loaded.queue.items else None
