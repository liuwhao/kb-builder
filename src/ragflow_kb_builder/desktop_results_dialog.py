"""Inspect per-source outcomes from this run or from batch history."""

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk
from tkinter.scrolledtext import ScrolledText

from .desktop_drafts import EXTENSION, save_draft
from .desktop_results import export_issues, filter_results, issue_sources, preview_artifact, read_results
from .desktop_task import background
from .desktop_widgets import BERRY, EDGE, FONT, INK, MIST, MUTED, WHITE, action, modal, text


GROUPS = {"全部状态": "", "需要检查": "issue", "已跳过": "skip", "已预处理": "ready",
          "解析完成": "done", "已提交或处理中": "submit", "待确认": "other"}
PAGE_SIZE = 100


def show_results(root, directory, *, source_items=()):
    directory = Path(directory)
    window = modal(root, "批次结果", min(840, root.winfo_screenwidth()-40), min(600, root.winfo_screenheight()-80))
    box = tk.Frame(window, bg=WHITE, padx=18, pady=14)
    box.pack(fill="both", expand=True)
    top = tk.Frame(box, bg=WHITE)
    top.pack(fill="x")
    text(top, "批次结果", 17, bold=True).pack(side="left")
    summary = text(box, "正在读取本机报告…", color=MUTED, justify="left", wraplength=720)
    summary.pack(anchor="w", pady=(2, 8))
    result = None
    rows = []
    page = 0
    reading = False
    affected = ()

    def save_affected():
        dest = filedialog.asksaveasfilename(
            parent=window, title=f"保存 {len(affected)} 份待复核原资料（工作簿整份保留）",
            defaultextension=EXTENSION, initialfile="待复核资料" + EXTENSION, filetypes=[("KB Builder 项目", "*" + EXTENSION)])
        if dest:
            draft_btn.state(["disabled"])
            def finished(_, error):
                draft_btn.state(["!disabled"])
                status.configure(text=f"保存失败 · {error}" if error else f"已保存 {len(affected)} 份原资料，可从「项目」重新打开。")
            background(window, lambda: save_draft(Path(dest), affected), finished)

    def export():
        dest = filedialog.asksaveasfilename(parent=window, title="导出问题清单", defaultextension=".csv",
                                            initialfile="入库问题清单.csv", filetypes=[("CSV 表格", "*.csv")])
        if dest:
            export_btn.state(["disabled"])
            def finished(_, error):
                export_btn.state(["!disabled"])
                status.configure(text=f"导出失败 · {error}" if error else f"已保存 {Path(dest).name}")
            background(window, lambda: export_issues(Path(dest), result), finished)

    export_btn = action(top, "导出问题清单", export)
    export_btn.pack(side="right")
    export_btn.state(["disabled"])
    draft_btn = action(top, "异常资料另存项目", save_affected, "Soft")
    tools = tk.Frame(box, bg=WHITE)
    tools.pack(fill="x", pady=(0, 6))
    group = ttk.Combobox(tools, values=tuple(GROUPS), width=14, state="readonly")
    group.current(0)
    group.pack(side="left")
    text(tools, "搜索", color=MUTED).pack(side="left", padx=(10, 4))
    needle = tk.StringVar(window)
    ttk.Entry(tools, textvariable=needle).pack(side="left", fill="x", expand=True)
    listing = tk.Frame(box, bg=WHITE)
    listing.pack(fill="both", expand=True)
    table = ttk.Treeview(listing, columns=("source", "sheet", "state"), show="headings", height=5, selectmode="browse")
    for key, label, width in (("source", "资料来源", 350), ("sheet", "工作表", 120), ("state", "处理结果", 100)):
        table.heading(key, text=label, anchor="w")
        table.column(key, width=width, minwidth=65)
    sb = ttk.Scrollbar(listing, command=table.yview)
    table.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    table.pack(fill="both", expand=True)
    table.tag_configure("issue", foreground=BERRY)
    nav = tk.Frame(box, bg=WHITE)
    nav.pack(fill="x", pady=(5, 3))
    status = text(nav, color=MUTED)
    status.pack(side="left")
    details = ScrolledText(box, font=(FONT, 10), bg=MIST, fg=INK, wrap="word", relief="flat", padx=8,
                           pady=5, height=5, state="disabled", highlightthickness=1, highlightbackground=EDGE)
    details.pack(fill="x")

    def describe(_event=None):
        selected = table.selection()
        parts = []
        preview_btn.state(["disabled"])
        if selected:
            row = rows[int(selected[0])]
            if row.get("artifact") and not reading:
                preview_btn.state(["!disabled"])
            parts = [f"{row['label']}　{row['source']}"]
            for key, label in (("error", "问题"), ("message", "平台消息"), ("reason", "处理依据"),
                               ("output", "产物"), ("chunks", "切片数"), ("embedded", "新算片段"),
                               ("reused", "复用片段"), ("id", "文档 ID")):
                if row.get(key) is not None and row[key] != "":
                    parts.append(f"{label}　{row[key]}")
        details.configure(state="normal")
        details.delete("1.0", "end")
        details.insert("1.0", "\n".join(parts))
        details.configure(state="disabled")

    def preview():
        nonlocal reading
        selected = table.selection()
        if not selected or reading:
            return
        row = rows[int(selected[0])]
        reading = True
        preview_btn.state(["disabled"])

        def ready(pair, error):
            nonlocal reading
            reading = False
            describe()
            if error:
                status.configure(text=error)
                return
            from .desktop import size_text
            from .desktop_preview_dialog import show_preview
            item, view = pair
            show_preview(window, item, view, size_text(item.size))

        background(window, lambda: preview_artifact(directory, row), ready)

    def fill(delta=0):
        nonlocal page
        page += delta
        table.delete(*table.get_children())
        start = page * PAGE_SIZE
        for idx, row in enumerate(rows[start:start+PAGE_SIZE], start):
            table.insert("", "end", iid=str(idx), values=(row["source"], row["sheet"] or "—", row["label"]),
                         tags=(row["group"],))
        back.state(["!disabled"] if page > 0 else ["disabled"])
        forward.state(["!disabled"] if start+PAGE_SIZE < len(rows) else ["disabled"])
        status.configure(text=f"{start+1}–{min(len(rows), start+PAGE_SIZE)} / {len(rows)} 条" if rows else "没有符合条件的记录")
        if table.get_children():
            table.selection_set(str(start))
        describe()

    def refresh(*_):
        nonlocal rows, page
        page = 0
        rows = filter_results(result.rows, GROUPS[group.get()], needle.get()) if result else []
        fill()

    def loaded(value, error):
        nonlocal result, affected
        if error:
            summary.configure(text=error, fg=BERRY)
            return
        result = value
        n = sum(r["group"] == "issue" for r in result.rows)
        mode = "离线打包" if result.offline else result.provider
        summary.configure(text=f"{mode}　·　{len(result.rows)} 条处理记录，{n} 条需要检查。"
                          + (f"\n{result.embedding_summary}" if result.embedding_summary else "")
                          + (f"\n批次异常　{result.error}" if result.error else ""))
        if n:
            group.set("需要检查")
        if n or result.error:
            export_btn.state(["!disabled"])
        affected = issue_sources(result, source_items)
        if affected:
            draft_btn.pack(side="right", padx=5)
        refresh()

    forward = action(nav, "下一页", lambda: fill(1), "Quiet")
    back = action(nav, "上一页", lambda: fill(-1), "Quiet")
    forward.pack(side="right")
    back.pack(side="right")
    preview_btn = action(nav, "预览产物", preview, "Soft")
    preview_btn.pack(side="right", padx=5)
    table.bind("<<TreeviewSelect>>", describe)
    group.bind("<<ComboboxSelected>>", refresh)
    needle.trace_add("write", refresh)
    refresh()
    background(window, lambda: read_results(directory), loaded)
