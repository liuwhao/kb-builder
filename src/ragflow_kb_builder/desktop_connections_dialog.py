"""Use or remove a previously saved destination without contacting its server."""

import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from .desktop_connections import forget_target, list_targets, target_id
from .desktop_task import background
from .desktop_widgets import MUTED, WHITE, action, modal, text


def choose_connection(root, current, apply):
    provider = current.provider
    window = modal(root, "已保存的连接", min(710, root.winfo_screenwidth()-45), 390)
    panel = tk.Frame(window, bg=WHITE, padx=18, pady=15)
    panel.pack(fill="both", expand=True)
    text(panel, "已保存的连接", 16, bold=True).pack(anchor="w")
    status = text(panel, "读取本机设置…", color=MUTED, wraplength=600, justify="left")
    status.pack(fill="x", pady=(3, 10))
    box = tk.Frame(panel, bg=WHITE)
    box.pack(fill="both", expand=True)
    table = ttk.Treeview(box, columns=("kb", "url", "time"), show="headings", selectmode="browse", height=4)
    for key, label, width in (("kb", "知识库", 180), ("url", "服务地址", 255), ("time", "最近保存", 140)):
        table.heading(key, text=label, anchor="w")
        table.column(key, width=width, minwidth=65)
    scroll = ttk.Scrollbar(box, command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)
    footer = tk.Frame(panel, bg=WHITE)
    footer.pack(fill="x", pady=(12, 0))
    entries = []
    busy = False
    try:
        active = target_id(current)
    except ValueError:
        active = None  # The picker is still usable with an incomplete or invalid form.

    def lock(working):
        nonlocal busy
        busy = working
        state = ["disabled"] if busy or not table.selection() else ["!disabled"]
        use.state(state)
        forget.state(state)

    def refreshed(result, error):
        table.delete(*table.get_children())
        entries.clear()
        if error:
            status.configure(text=f"读取失败 · {error}")
        else:
            saved, unreadable = result
            entries.extend(saved)
            selected = "0"
            for i, saved in enumerate(entries):
                p = saved.profile
                when = datetime.fromtimestamp(saved.modified / 1e9).strftime("%Y-%m-%d %H:%M")
                table.insert("", "end", iid=str(i), values=(p.dataset or "尚未指定知识库", p.base_url, when))
                if target_id(p) == active:
                    selected = str(i)
            if entries:
                table.selection_set(selected)
                table.see(selected)
            info = f"当前平台共有 {len(entries)} 个已保存目标。" if entries else "请在连接页填写服务地址和知识库，然后点击「保存连接」。"
            if unreadable:
                info += f" 有 {unreadable} 项设置无法读取。"
            status.configure(text=info)
        lock(False)

    def refresh():
        lock(True)
        background(window, lambda: list_targets(provider), refreshed)

    def choose(_event=None):
        if busy or not table.selection():
            return
        entry = entries[int(table.selection()[0])]
        lock(True)
        def loaded(p, error):
            if error:
                status.configure(text=f"连接无法载入 · {error}")
                lock(False)
                return
            window.destroy()
            apply(p)
        background(window, entry.open, loaded)

    def remove():
        if busy or not table.selection():
            return
        entry = entries[int(table.selection()[0])]
        label = entry.profile.dataset or entry.profile.base_url
        if not messagebox.askyesno("移除本机连接", f"移除本机保存的「{label}」和它的已存密钥？", parent=window):
            return
        lock(True)
        def removed(_, error):
            if error:
                status.configure(text=error)
                lock(False)
                return
            refresh()
        background(window, lambda: forget_target(entry), removed)

    forget = action(footer, "移除本机连接", remove, "Quiet")
    forget.pack(side="left")
    use = action(footer, "使用此连接", choose, "Primary")
    use.pack(side="right")
    action(footer, "关闭", window.destroy, "Quiet").pack(side="right", padx=5)
    table.bind("<Double-1>", choose)
    table.bind("<Return>", choose)
    refresh()
