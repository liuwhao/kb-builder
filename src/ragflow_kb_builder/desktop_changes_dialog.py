"""Compare local publications and save a project of new and changed source references."""

import tkinter as tk
from pathlib import Path
from threading import Event
from tkinter import filedialog, ttk

from .config import ConfigError, validate_vector_url
from .desktop_drafts import EXTENSION, save_draft
from .desktop_profiles import PROVIDER_LABELS
from .desktop_task import background, on_idle
from .desktop_widgets import BERRY, INK, MUTED, WHITE, action, modal, text


STATES = {"new": "新增", "changed": "已变更", "unchanged": "未变", "unreadable": "无法读取"}
PAGE_SIZE = 75


def show_changes(parent, items, profile, *, settings=None, options=None, configure=None):
    items = tuple(items)
    window = modal(parent, "对比入库变更", min(840, max(610, parent.winfo_width()-28)), 510)
    box = tk.Frame(window, bg=WHITE, padx=16, pady=12)
    box.pack(fill="both", expand=True)
    text(box, "对比入库变更", 16, bold=True).pack(anchor="w")
    platform = PROVIDER_LABELS.get(profile.provider, profile.provider)
    try:
        host = "未填写地址"
        if profile.base_url:
            validate_vector_url(profile.base_url, postgres=profile.provider == "pgvector")
            host = profile.base_url
    except (ConfigError, ValueError):
        host = "地址需要检查"
    text(box, f"{platform}  /  {host}  /  {profile.dataset or '未选择目标'}", color=MUTED,
         wraplength=570, justify="left").pack(fill="x", pady=(1, 8))
    footer = tk.Frame(box, bg=WHITE)
    footer.pack(side="bottom", fill="x", pady=(8, 0))
    action(footer, "完成", window.destroy, "Primary").pack(side="right")

    def go():
        window.destroy()
        configure()

    if not profile.base_url or not profile.dataset:
        text(box, "填写服务地址和知识库名称或 ID 后，即可与本机入库记录对比。", 10,
             wraplength=520, justify="left").pack(anchor="w", pady=8)
        if configure:
            action(box, "前往平台连接", go, "Soft").pack(anchor="w")
        return window

    summary = text(box, f"正在核对 {len(items):,} 份资料的内容与处理设置…", bold=True)
    summary.pack(fill="x")
    note = text(box, "仅核对当前清单，不会更改知识库。", 9, color=MUTED,
                wraplength=540, justify="left")
    note.pack(fill="x", pady=(2, 6))
    tools = tk.Frame(box, bg=WHITE)
    tools.pack(fill="x", pady=(2, 6))
    state = ttk.Combobox(tools, values=("全部变更状态", *STATES.values()), state="readonly", width=13)
    state.current(0)
    state.pack(side="left")
    text(tools, "查找来源", 9, color=MUTED).pack(side="left", padx=(10, 4))
    search = tk.StringVar(window)
    ttk.Entry(tools, textvariable=search).pack(side="left", fill="x", expand=True)

    nav = tk.Frame(box, bg=WHITE)
    nav.pack(side="bottom", fill="x")
    detail = text(box, "", 9, color=INK, justify="left", wraplength=560)
    detail.pack(side="bottom", fill="x", pady=6)
    pane = tk.Frame(box, bg=WHITE)
    pane.pack(fill="both", expand=True)
    listing = ttk.Treeview(pane, columns=("source", "status", "batch"), show="headings", height=3, selectmode="browse")
    for key, caption, width, stretch in (("source", "资料来源", 220, True), ("status", "变更状态", 90, False),
                                         ("batch", "上次确认批次", 175, True)):
        listing.heading(key, text=caption, anchor="w")
        listing.column(key, width=width, minwidth=65, stretch=stretch)
    scroll = ttk.Scrollbar(pane, command=listing.yview)
    listing.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    listing.pack(fill="both", expand=True)
    listing.tag_configure("unreadable", foreground=BERRY)
    rows, matches, visible = (), (), {}
    exportable = ()
    page = 0

    def export_project():
        destination = filedialog.asksaveasfilename(
            parent=window, title="新增和变更资料另存项目", initialfile="新增和变更资料" + EXTENSION,
            defaultextension=EXTENSION, filetypes=[("KB Builder 项目", "*" + EXTENSION)])
        if not destination:
            return
        export.state(["disabled"])
        export_status.configure(text=f"正在保存 {len(exportable):,} 份资料…", fg=MUTED)

        def saved(path, error):
            export.state(["!disabled"])
            if error:
                export_status.configure(text="保存失败", fg=BERRY)
                detail.configure(text=profile.redact(error), fg=BERRY)
            else:
                export_status.configure(text=f"已保存 {len(exportable):,} 份资料", fg=INK)
                detail.configure(text=f"项目已保存为 {path.name}。", fg=INK)

        background(window, lambda: save_draft(Path(destination), exportable), saved)

    export = action(footer, "新增和变更另存项目…", export_project, "Soft")
    export.pack(side="left")
    export.state(["disabled"])
    export_status = text(footer, "", 9, color=MUTED)
    export_status.pack(side="left", padx=8)

    def select(_event=None):
        keys = listing.selection()
        row = visible.get(keys[0]) if keys else None
        detail.configure(text=f"{row.source}　·　{row.reason}" if row else "", fg=INK)

    match_total = text(nav, "", 9, color=MUTED)
    match_total.pack(side="left")
    following = action(nav, "下一页", lambda: show_page(1), "Quiet")
    previous = action(nav, "上一页", lambda: show_page(-1), "Quiet")
    page_number = text(nav, "", 9, color=MUTED)

    def show_page(offset=0):
        nonlocal page, visible
        pages = max(1, (len(matches)+PAGE_SIZE-1)//PAGE_SIZE)
        page = min(max(0, page+offset), pages-1)
        visible = {row.key: row for row in matches[page*PAGE_SIZE:(page+1)*PAGE_SIZE]}
        listing.delete(*listing.get_children())
        for key, row in visible.items():
            listing.insert("", "end", iid=key, values=(row.source, STATES[row.state], row.previous_batch or "—"),
                           tags=(row.state,))
        if visible:
            first = next(iter(visible))
            listing.selection_set(first)
            listing.focus(first)
        select()
        match_total.configure(text=f"匹配 {len(matches):,} 项" if matches else "没有匹配的资料。")
        if pages > 1:
            following.pack(side="right")
            previous.pack(side="right")
            page_number.configure(text=f"{page+1} / {pages}")
            page_number.pack(side="right", padx=5)
            following.state(["!disabled"] if page + 1 < pages else ["disabled"])
            previous.state(["!disabled"] if page else ["disabled"])
        else:
            for control in (following, previous, page_number):
                control.pack_forget()

    def refresh(*_):
        nonlocal matches, page
        page = 0
        query = search.get().strip().casefold()
        label = state.get()
        matches = [row for row in rows if (label == "全部变更状态" or label == STATES[row.state])
                   and query in row.source.casefold()]
        show_page()

    def loaded(report, error):
        nonlocal rows, exportable
        if error:
            summary.configure(text="无法比较当前目标", fg=BERRY)
            note.configure(text=profile.redact(error))
            if configure:
                action(footer, "检查目标连接", go, "Soft").pack(side="left")
            return
        rows = report.rows
        counts = report.counts
        summary.configure(text="     ".join(f"{label} {counts[key]:,}" for key, label in STATES.items()))
        if report.has_unconfirmed:
            note.configure(text="部分提交未能确认，已标为「已变更」。选中一项可查看原因。")
        elif report.has_baseline:
            note.configure(text="已对比上次成功入库的版本。选中一项可查看原因。")
        else:
            note.configure(text="本机尚无此目标的成功入库记录。可读取的资料均标为「新增」。")
        if report.has_baseline:
            pending_keys = {row.key for row in rows if row.state in {"new", "changed"}}
            exportable = tuple(item for item in items if item.key in pending_keys)
            if exportable:
                export_status.configure(text=f"全部 {len(exportable):,} 份")
                export.state(["!disabled"])
        refresh()

    listing.bind("<<TreeviewSelect>>", select)
    state.bind("<<ComboboxSelected>>", refresh)
    search.trace_add("write", on_idle(window, refresh))
    closed = Event()
    window.bind("<Destroy>", lambda event: closed.set() if event.widget is window else None, add="+")

    def compare():
        from .desktop_changes import compare_sources
        return compare_sources(items, profile, settings=settings, options=options, cancelled=closed.is_set)

    background(window, compare, loaded)
    return window
