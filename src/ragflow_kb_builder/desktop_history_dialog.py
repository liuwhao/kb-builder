"""One history view for completed local and connected batches."""

from __future__ import annotations

import tkinter as tk
from threading import Event
from tkinter import ttk

from .desktop_history import MODES, STATES, HistoryCatalog
from .desktop_task import background
from .desktop_widgets import MUTED, WHITE, action, modal, text


def show_history(root, open_result=None, *, home=None):
    window = modal(root, "批次历史", min(890, root.winfo_screenwidth() - 40), min(530, root.winfo_screenheight() - 80))
    box = tk.Frame(window, bg=WHITE, padx=18, pady=14)
    box.pack(fill="both", expand=True)
    text(box, "批次历史", 17, bold=True).pack(anchor="w", pady=(0, 12))
    filters = tk.Frame(box, bg=WHITE)
    filters.pack(fill="x", pady=(0, 12))
    mode = ttk.Combobox(filters, width=11, values=("全部方式", *MODES), state="readonly")
    mode.current(0)
    mode.pack(side="left")
    state = ttk.Combobox(filters, width=11, values=("全部状态", *STATES), state="readonly")
    state.current(0)
    state.pack(side="left", padx=6)
    text(filters, "目标 / 日期", color=MUTED).pack(side="left", padx=(6, 4))
    query = tk.StringVar(window)
    search = ttk.Entry(filters, textvariable=query, width=20)
    search.pack(side="left", fill="x", expand=True)

    listing = tk.Frame(box, bg=WHITE)
    listing.pack(fill="both", expand=True)
    fields = (("time", "开始时间", 160), ("mode", "运行方式", 90), ("state", "状态", 88),
              ("count", "资料数", 62), ("target", "平台与目标", 255))
    table = ttk.Treeview(listing, columns=[key for key, _, _ in fields], show="headings", selectmode="browse", height=4)
    for key, label, width in fields:
        table.heading(key, text=label, anchor="w")
        table.column(key, width=width, minwidth=50, stretch=key == "target")
    scrollbar = ttk.Scrollbar(listing, orient="vertical", command=table.yview)
    table.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)
    status = text(box, "正在读取本机批次…", 9, color=MUTED)
    status.pack(side="bottom", before=listing, fill="x", pady=(8, 0))
    footer = tk.Frame(box, bg=WHITE)
    footer.pack(side="bottom", before=status, fill="x", pady=(6, 0))
    catalog = None
    result = None
    page = 0
    running = None
    timer = None

    def open_selected():
        selection = table.selection()
        if result and selection:
            directory = result.rows[int(selection[0])].directory
            if open_result is None:
                from .desktop_results_dialog import show_results
                show_results(window, directory)
            else:
                open_result(directory)

    def load():
        nonlocal catalog, running, timer
        timer = None
        if running is not None:
            return
        cancel = Event()
        running = cancel
        page_number = page
        requested = dict(mode=mode.get() if mode.current() else "", state=state.get() if state.current() else "",
                         query=query.get(), cancelled=cancel.is_set)

        def work():
            nonlocal catalog
            if catalog is None:
                catalog = HistoryCatalog(home)
            return catalog.page(page_number, **requested)

        def receive(loaded, error):
            nonlocal running, result
            running = None
            if cancel.is_set():
                if timer is None:
                    load()
                return
            if error:
                status.configure(text=f"无法读取批次历史 · {error}")
                return
            result = loaded
            for i, row in enumerate(result.rows):
                table.insert("", "end", iid=str(i), values=(row.time, row.mode, row.state, row.count, row.target))
            if result.rows:
                table.selection_set("0")
                view.state(["!disabled"])
                hint = f"第 {page + 1} 页 · 本页 {len(result.rows)} 个批次"
            else:
                hint = "没有符合条件的批次。" if any((requested["mode"], requested["state"], requested["query"])) else "运行一次批次后，可在这里查看结果。"
            if result.unreadable:
                hint += f"  有 {result.unreadable} 份批次摘要无法读取。"
            status.configure(text=hint)
            if page:
                previous.state(["!disabled"])
            if result.more:
                following.state(["!disabled"])

        background(window, work, receive)

    def request(number=0, delay=0):
        nonlocal result, page, timer
        if timer is not None:
            window.after_cancel(timer)
        if running is not None:
            running.set()
        result = None
        page = number
        table.delete(*table.get_children())
        for button in (previous, following, view):
            button.state(["disabled"])
        status.configure(text="正在读取本机批次…")
        timer = window.after(delay, load)

    def teardown(event):
        if event.widget == window:
            if running is not None:
                running.set()
            if timer is not None:
                window.after_cancel(timer)

    previous = action(footer, "上一页", lambda: request(page - 1))
    previous.pack(side="left")
    following = action(footer, "下一页", lambda: request(page + 1))
    following.pack(side="left", padx=6)
    view = action(footer, "查看批次结果", open_selected, "Primary")
    view.pack(side="right")
    action(footer, "关闭", window.destroy, "Quiet").pack(side="right", padx=4)
    table.bind("<Double-1>", lambda _event: open_selected())
    table.bind("<Return>", lambda _event: open_selected())
    for combo in (mode, state):
        combo.bind("<<ComboboxSelected>>", lambda _event: request())
    query.trace_add("write", lambda *_: request(delay=180))
    window.bind("<Destroy>", teardown, add="+")
    request()
