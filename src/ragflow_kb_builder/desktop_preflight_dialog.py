"""Local preflight report and optional original-content comparison."""

import tkinter as tk
from threading import Event
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .desktop_preflight import find_content_copies, source_label
from .desktop_profiles import PROVIDER_LABELS as PLATFORMS
from .desktop_task import background
from .desktop_widgets import BERRY, EDGE, FONT, INK, MIST, MUTED, WHITE, action, modal, text


PAGE_SIZE = 30


def _organize_copies(parent, copies, apply):
    window = modal(parent, "整理内容副本", 670, 440)
    body = tk.Frame(window, bg=WHITE, padx=18, pady=14)
    body.pack(fill="both", expand=True)
    text(body, "选择要保留的来源", 15, bold=True).pack(anchor="w")
    text(body, "每次整理一组。列表中其余来源将移出本批次，磁盘上的文件会保留。", color=MUTED,
         wraplength=620, justify="left").pack(anchor="w", pady=(2, 8))
    labels = [f"第 {index} 组　·　{len(group):,} 份　·　{group[0].name}"
              for index, group in enumerate(copies.groups, 1)]
    choice = ttk.Combobox(body, values=labels, state="readonly")
    choice.pack(fill="x")
    choice.current(0)
    footer = tk.Frame(body, bg=WHITE)
    footer.pack(side="bottom", fill="x", pady=(8, 0))
    status = text(body, color=MUTED, wraplength=615, justify="left")
    status.pack(side="bottom", anchor="w", pady=(4, 0))
    listing = tk.Frame(body, bg=WHITE)
    listing.pack(fill="both", expand=True, pady=(7, 0))
    entries = tk.Listbox(listing, bg=MIST, fg=INK, selectbackground=BERRY, selectforeground=WHITE,
                         font=(FONT, 10), selectmode="browse", exportselection=False, relief="flat",
                         highlightthickness=1, highlightbackground=EDGE, activestyle="dotbox")
    vert = ttk.Scrollbar(listing, command=entries.yview)
    horiz = ttk.Scrollbar(listing, orient="horizontal", command=entries.xview)
    entries.configure(yscrollcommand=vert.set, xscrollcommand=horiz.set)
    vert.pack(side="right", fill="y")
    horiz.pack(side="bottom", fill="x")
    entries.pack(fill="both", expand=True)

    def refresh(_event=None):
        group = copies.groups[choice.current()]
        entries.delete(0, "end")
        entries.insert("end", *(source_label(item) for item in group))
        confirm.configure(text=f"从本批次移除其余 {len(group)-1:,} 份")
        confirm.state(["disabled"])
        status.configure(text="请选择一份要保留的来源。")

    def selected(_event=None):
        selection = entries.curselection()
        if not selection:
            confirm.state(["disabled"])
            return
        status.configure(text="将保留　" + source_label(copies.groups[choice.current()][selection[0]]))
        confirm.state(["!disabled"])

    def arrange():
        selection = entries.curselection()
        if not selection:
            return
        group_index = choice.current()
        keep_key = copies.groups[group_index][selection[0]].key
        confirm.state(["disabled"])
        choice.state(["disabled"])
        entries.configure(state="disabled")
        status.configure(text="正在重新比对此组资料的完整内容…")
        def finished(keys, error):
            if error:
                choice.configure(state="readonly")
                entries.configure(state="normal")
                entries.selection_clear(0, "end")
                status.configure(text=error)
                return
            window.destroy()
            parent.destroy()
            apply(keys)
        background(window, lambda: copies.removal_keys(group_index, keep_key), finished)

    confirm = action(footer, "", arrange, "Primary")
    confirm.pack(side="right")
    action(footer, "取消", window.destroy).pack(side="right", padx=(0, 6))
    choice.bind("<<ComboboxSelected>>", refresh)
    entries.bind("<<ListboxSelect>>", selected)
    refresh()
    entries.focus_set()
    return window


def show_preflight(parent, report, navigate, items, *, on_remove_copies=None):
    window = modal(parent, "运行前检查", 680, 500)
    box = tk.Frame(window, bg=WHITE, padx=18, pady=15)
    box.pack(expand=True, fill="both")
    platform = PLATFORMS.get(report.provider, "未选择平台")
    target = "本地离线包" if report.offline else f"{platform}　/　{report.target or '尚未填写知识库'}"
    text(box, "本地检查通过" if report.ready else f"运行前需处理 {len(report.issues):,} 个问题",
         17, bold=True, color=INK if report.ready else BERRY).pack(anchor="w")
    text(box, " ".join(target.split())[:160], color=MUTED, wraplength=620, justify="left").pack(anchor="w", pady=(2, 8))
    sizes = f"{report.total_bytes:,} 字节"
    if report.total_bytes >= 1024 * 1024:
        sizes = f"{report.total_bytes / (1024 * 1024):,.1f} MiB（{sizes}）"
    text(box, f"资料 {report.total:,} 份　·　可读取 {report.available:,} 份　·　总量 {sizes}",
         bold=True, wraplength=620, justify="left").pack(anchor="w")
    formats = "、".join(f"{suffix} × {count:,}" for suffix, count in report.formats)
    text(box, "格式　" + (formats or "尚无资料"), color=MUTED, wraplength=620, justify="left").pack(anchor="w")
    text(box, "离线打包无需平台凭据。" if report.offline else "已在本机核对连接字段。可在平台连接页检测服务与授权。",
         color=MUTED, wraplength=620, justify="left").pack(anchor="w", pady=(1, 7))

    def go(index):
        window.destroy()
        navigate(index)

    footer = tk.Frame(box, bg=WHITE)
    footer.pack(side="bottom", fill="x", pady=(9, 0))
    action(footer, "返回资料页", lambda: go(0)).pack(side="left")
    if not report.offline:
        action(footer, "前往平台连接", lambda: go(1)).pack(side="left", padx=6)
    action(footer, "完成", window.destroy, "Primary").pack(side="right")
    tools = tk.Frame(box, bg=WHITE)
    tools.pack(fill="x", pady=(3, 7))
    status = text(box, color=MUTED, wraplength=620, justify="left")
    status.pack(anchor="w", pady=(0, 3))
    detail = ScrolledText(box, bg=MIST, fg=INK, relief="flat", font=(FONT, 10), wrap="word",
                          padx=10, pady=8, highlightthickness=1, highlightbackground=EDGE, height=4)
    detail.pack(fill="both", expand=True)
    detail.configure(state="disabled")
    nav = tk.Frame(box, bg=WHITE)
    nav.pack(fill="x", pady=(3, 0))
    page_label = text(nav, color=MUTED)
    page_label.pack(side="left")
    check_rows = tuple((issue.label, issue.message) for issue in report.issues)
    if not check_rows:
        check_rows = (("资料来源", f"{report.available:,} 份资料的格式与选取时的版本已核对。"),
                      ("目标配置", "将生成本地离线包。" if report.offline else "运行所需连接字段已填妥。"))
    rows = check_rows
    page = 0

    def render():
        pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
        page_label.configure(text=f"第 {page + 1} / {pages} 页" if pages > 1 else "")
        previous.state(["disabled" if page == 0 else "!disabled"])
        following.state(["disabled" if page + 1 >= pages else "!disabled"])
        if pages > 1:
            nav.pack(fill="x", pady=(3, 0))
        else:
            nav.pack_forget()
        selection = rows[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
        detail.configure(state="normal")
        detail.delete("1.0", "end")
        for label, message in selection:
            detail.insert("end", label + "\n", "heading")
            detail.insert("end", message + "\n\n")
        detail.configure(state="disabled")
        detail.yview_moveto(0)

    def shift(delta):
        nonlocal page
        page += delta
        render()

    previous = action(nav, "上一页", lambda: shift(-1))
    following = action(nav, "下一页", lambda: shift(1))
    following.pack(side="right")
    previous.pack(side="right", padx=4)
    detail.tag_configure("heading", font=(FONT, 10, "bold"), foreground=INK)
    check_status = "检查明细" if report.ready else "需处理的问题"

    def show_checks():
        nonlocal page, rows
        rows, page = check_rows, 0
        organize_button.pack_forget()
        status.configure(text=check_status)
        render()

    stop = Event()
    window.bind("<Destroy>", lambda event: stop.set() if event.widget is window else None, add="+")
    copies = None

    def show_copies():
        nonlocal rows, page
        rows = tuple((f"第 {n} 组 · {len(group)} 份内容一致", source_label(item))
                     for n, group in enumerate(copies.groups, 1) for item in group)
        rows += tuple((issue.label, issue.message) for issue in copies.unreadable)
        if not rows:
            rows = (("未找到内容副本", "已比较同一大小的候选资料，未发现字节完全相同的内容。"),)
        page = 0
        status.configure(text=f"同大小候选 {copies.candidates:,} 份　·　副本 {len(copies.groups):,} 组　·　"
                              f"无法核对 {len(copies.unreadable):,} 份。")
        if copies.groups and on_remove_copies is not None:
            organize_button.pack(side="left")
        render()

    def compare():
        if copies is not None:
            show_copies()
            return
        copies_button.state(["disabled"])
        checks_button.state(["disabled"])
        status.configure(text="正在本机比较同大小资料的原始内容…")
        def received(result, error):
            nonlocal copies
            copies_button.state(["!disabled"])
            checks_button.state(["!disabled"])
            if error:
                status.configure(text=f"查找未完成 · {error}")
                return
            copies = result
            show_copies()
        background(window, lambda: find_content_copies(items, cancelled=stop.is_set), received)

    checks_button = action(tools, "检查明细", show_checks)
    checks_button.pack(side="left")
    copies_button = action(tools, "查找内容副本", compare)
    copies_button.pack(side="left", padx=6)
    organize_button = action(tools, "整理副本…", lambda: _organize_copies(window, copies, on_remove_copies), "Soft")
    if len(items) < 2:
        copies_button.state(["disabled"])
    show_checks()
    return window
