"""Choose an accessible KB without leaving the connection form."""

import tkinter as tk
from tkinter import ttk

from .desktop_discovery import list_targets
from .desktop_task import background
from .desktop_widgets import MUTED, WHITE, action, modal, text


def choose_target(root, profile, on_chosen):
    window = modal(root, "选择已有知识库", 620, 410)
    window.minsize(450, 300)
    body = tk.Frame(window, bg=WHITE, padx=18, pady=14)
    body.pack(fill="both", expand=True)
    status = text(body, color=MUTED, wraplength=550, justify="left")
    status.pack(fill="x", pady=(0, 9))
    panel = tk.Frame(body, bg=WHITE)
    panel.pack(fill="both", expand=True)
    table = ttk.Treeview(panel, columns=("name", "id"), show="headings", selectmode="browse", height=6)
    for col, title, width in (("name", "知识库名称", 250), ("id", "知识库 ID", 210)):
        table.heading(col, text=title, anchor="w")
        table.column(col, width=width, minwidth=100, anchor="w")
    scroll = ttk.Scrollbar(panel, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)
    footer = tk.Frame(body, bg=WHITE)
    footer.pack(fill="x", pady=(12, 0))
    page = 1
    rows = []

    def select(_event=None):
        selection = table.selection()
        if selection:
            target = rows[int(selection[0])]
            window.destroy()
            on_chosen(target)

    def refresh(number):
        nonlocal page
        page = number
        for button in (back, forward, confirm):
            button.state(["disabled"])
        table.delete(*table.get_children())
        status.configure(text=f"正在读取第 {page} 页…")

        def fetch():
            try:
                return list_targets(profile, number)
            except (ValueError, OSError):
                raise
            except Exception as exc:
                raise ValueError("暂时无法读取知识库列表，请稍后重试。") from exc

        background(window, fetch, receive)

    def receive(result, error):
        nonlocal rows
        if page > 1:
            back.state(["!disabled"])
        if error:
            status.configure(text=f"{profile.redact(error)} 也可以关闭此窗口后手动填写。")
            return
        rows, more = result
        for index, target in enumerate(rows):
            table.insert("", "end", iid=str(index), values=(target.name, target.id))
        if rows:
            table.selection_set("0")
            confirm.state(["!disabled"])
        if more:
            forward.state(["!disabled"])
        status.configure(text=f"第 {page} 页 · {len(rows)} 个可选知识库" if rows else "本页没有可用的文档知识库。")

    back = action(footer, "上一页", lambda: refresh(page - 1))
    forward = action(footer, "下一页", lambda: refresh(page + 1))
    confirm = action(footer, "使用此知识库", select, "Primary")
    back.pack(side="left")
    forward.pack(side="left", padx=5)
    confirm.pack(side="right")
    table.bind("<Double-1>", select)
    table.bind("<Return>", select)
    refresh(1)
