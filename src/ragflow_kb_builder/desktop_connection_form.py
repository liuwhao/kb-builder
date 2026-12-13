"""Connection-page controls shared by managed knowledge bases and direct vector stores."""

import tkinter as tk
from tkinter import ttk

from .config import VECTOR_PROVIDERS
from .desktop_profiles import PROVIDER_LABELS, can_remember_key
from .desktop_widgets import BERRY, EDGE, MIST, MUTED, WHITE, action, text


def service_panels(form, left, right):
    """Lay out two independently actionable service sections, stacking at narrow widths."""
    pair = tk.Frame(form, bg=WHITE)
    pair.pack(fill="x", pady=(10, 0))
    pair.columnconfigure(0, weight=1, uniform="service")
    pair.columnconfigure(1, weight=1, uniform="service")
    cards, bodies = [], []
    for title, caption, command in (left, right):
        card = tk.Frame(pair, bg=WHITE, highlightthickness=1, highlightbackground=EDGE)
        head = tk.Frame(card, bg=MIST, padx=12, pady=6)
        head.pack(fill="x")
        text(head, title, 12, bold=True, bg=MIST).pack(side="left")
        action(head, caption, command, "Inline.Normal").pack(side="right")
        tk.Frame(card, bg=EDGE, height=1).pack(fill="x")
        body = tk.Frame(card, bg=WHITE, padx=12, pady=4)
        body.pack(fill="both", expand=True, pady=(0, 4))
        bodies.append(body)
        cards.append(card)

    stacked = None
    def arrange(width):
        nonlocal stacked
        narrow = width < 620
        if narrow == stacked:
            return
        stacked = narrow
        cards[0].grid(row=0, column=0, columnspan=2 if narrow else 1, sticky="nsew", padx=0 if narrow else (0, 6))
        cards[1].grid(row=1 if narrow else 0, column=0 if narrow else 1, columnspan=2 if narrow else 1,
                      sticky="nsew", padx=0 if narrow else (6, 0), pady=(7, 0) if narrow else 0)
    arrange(form.winfo_toplevel().winfo_width() - 55)
    pair.bind("<Configure>", lambda event: arrange(event.width))
    return bodies


def field(panel, caption, variable, *, reveal=None, shortcut=None, align_with=None):
    text(panel, caption, 9, color=MUTED).pack(anchor="w", pady=(7, 2))
    row = tk.Frame(panel, bg=WHITE)
    row.pack(fill="x")
    row.columnconfigure(0, weight=1)
    entry = ttk.Entry(row, textvariable=variable, width=12, show="•" if reveal is not None and not reveal.get() else "")
    entry.grid(row=0, column=0, sticky="ew")
    if reveal is not None:
        ttk.Checkbutton(row, text="显示", variable=reveal,
                        command=lambda: entry.configure(show="" if reveal.get() else "•")).grid(row=0, column=1, padx=(6, 0))
    if shortcut:
        caption, command = shortcut
        action(row, caption, command, "Inline.Normal").grid(row=0, column=2, padx=(6, 0))
    if align_with is not None:
        # A shortcut can be taller than its entry at larger font sizes. Both
        # service columns should reserve the actual height of the tallest control.
        rows = (align_with.master, row)
        controls = [child for line in rows for child in line.winfo_children()]
        last_height = None
        def align(_event=None):
            nonlocal last_height
            height = max(child.winfo_reqheight() for child in controls)
            if height == last_height:
                return
            last_height = height
            for line in rows:
                line.rowconfigure(0, minsize=height)
        align()
        for child in controls:
            child.bind("<Configure>", align, add="+")
    return entry


def _platform_fields(form, app):
    access, target = service_panels(form, ("平台访问", "测试连接", app.probe), ("目标知识库", "试查知识库", app.try_search))
    address_label = {"dify": "服务地址（包含 /v1）", "fastgpt": "服务地址（不含 /api）"}
    field(access, address_label.get(app.provider, "服务地址"), app.fields["base_url"])
    app.secret_entry = field(access, "系统 API 密钥" if app.provider == "fastgpt" else "API 密钥", app.fields["api_key"], reveal=app.reveal)
    ragflow = app.provider == "ragflow"
    field(target, "知识库名称" if ragflow else "知识库 ID", app.fields["dataset"], shortcut=("选择已有…", app.choose_target))
    if app.provider == "fastgpt":
        text(target, "选择普通知识库，或从 FastGPT 复制知识库 ID。", 9, color=MUTED,
             wraplength=265, justify="left").pack(anchor="w", pady=(8, 3))
    if ragflow:
        line = tk.Frame(target, bg=WHITE)
        line.pack(fill="x")
        version = tk.Frame(line, bg=WHITE)
        version.pack(side="right", padx=(8, 0))
        model = tk.Frame(line, bg=WHITE)
        model.pack(side="left", fill="x", expand=True)
        field(model, "嵌入模型", app.fields["model"])
        text(version, "API 版本", 9, color=MUTED).pack(anchor="w", pady=(7, 2))
        ttk.Combobox(version, textvariable=app.fields["api_version"], values=("0.x", "1.0"),
                     width=6, state="readonly").pack()
        text(target, "例如 bge-m3@Ollama", 9, color=MUTED).pack(anchor="w", pady=(5, 1))


def _bind_viewport(canvas, form):
    def wheel(event):
        if getattr(event, "num", 0) in (4, 5):
            delta = 1 if event.num == 4 else -1
        else:
            delta = event.delta
        if delta and canvas.yview() != (0.0, 1.0):
            units = max(1, min(6, abs(delta) // 120))
            canvas.yview_scroll(-units if delta > 0 else units, "units")
        return "break"

    def focus(event):
        if event.widget is canvas or form.winfo_height() <= canvas.winfo_height():
            return
        y = event.widget.winfo_rooty() - form.winfo_rooty()
        top = canvas.canvasy(0)
        bottom = y + event.widget.winfo_height() + 5
        if y < top:
            canvas.yview_moveto(max(0, y - 5) / form.winfo_height())
        elif bottom > top + canvas.winfo_height():
            canvas.yview_moveto((bottom - canvas.winfo_height()) / form.winfo_height())

    # Share only input handlers; children keep their own geometry events.
    tag = f"Viewport:{canvas}"
    sequences = ("<MouseWheel>", "<Button-4>", "<Button-5>", "<FocusIn>")
    for sequence in sequences:
        canvas.bind(sequence, focus if sequence == "<FocusIn>" else wheel)
        canvas.tk.call("bind", tag, sequence, canvas.bind(sequence))
    def forget(_event):
        for sequence in sequences:
            canvas.tk.call("bind", tag, sequence, "")
    canvas.bind("<Destroy>", forget, add="+")
    pending = [form]
    while pending:
        widget = pending.pop()
        own, *inherited = widget.bindtags()
        widget.bindtags((own, tag, *inherited))
        pending.extend(widget.winfo_children())


def connection_page(app):
    canvas = tk.Canvas(app.body, bg=WHITE, highlightthickness=0, yscrollincrement=30)
    scroll = ttk.Scrollbar(app.body, orient="vertical", command=canvas.yview)
    canvas.pack(side="left", fill="both", expand=True)
    def update_scrollbar(first, last):
        scroll.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            scroll.pack_forget()
        elif not scroll.winfo_manager():
            scroll.pack(side="right", fill="y", before=canvas)
    canvas.configure(yscrollcommand=update_scrollbar)
    form = tk.Frame(canvas, bg=WHITE)
    inside = canvas.create_window(0, 0, window=form, anchor="nw")
    form.bind("<Configure>", lambda _: canvas.configure(scrollregion=canvas.bbox("all")))
    canvas.bind("<Configure>", lambda e: canvas.itemconfigure(inside, width=max(1, e.width - 6)))
    top = tk.Frame(form, bg=WHITE)
    top.pack(fill="x", pady=(1, 0))
    text(top, "目标平台", 10, bold=True).pack(side="left", padx=(0, 9))
    platform = ttk.Combobox(top, textvariable=app.platform, state="readonly",
                            values=tuple(PROVIDER_LABELS.values()), width=22, height=len(PROVIDER_LABELS))
    platform.pack(side="left")
    platform.bind("<<ComboboxSelected>>", app._switch_provider)
    action(top, "已保存的连接…", app.reload_profile).pack(side="right")
    direct = app.provider in VECTOR_PROVIDERS
    if direct:
        from .desktop_vector_fields import vector_fields
        vector_fields(form, app)
    else:
        _platform_fields(form, app)

    commands = tk.Frame(form, bg=WHITE)
    commands.pack(fill="x", pady=(9, 0))
    def toggle_advanced():
        app.advanced.set(not app.advanced.get())
        expand.configure(text=("收起" if app.advanced.get() else "展开") + "高级设置")
        if app.advanced.get():
            more.pack(fill="x", pady=(6, 0))
            canvas.update_idletasks()
            canvas.yview_moveto(1)
        else:
            more.pack_forget()
    expand = action(commands, ("收起" if app.advanced.get() else "展开") + "高级设置",
                    toggle_advanced, "Quiet")
    expand.pack(side="left")
    action(commands, "保存连接", app.save, "Soft").pack(side="right")
    if can_remember_key():
        ttk.Checkbutton(commands, text="记住密钥", variable=app.remember).pack(side="right", padx=(3, 10))
    else:
        text(commands, "密钥仅用于本次会话", 9, color=MUTED).pack(side="right", padx=8)
    if direct:
        action(commands, "试查知识库", app.try_search).pack(side="left", padx=(3, 0))
    if app.notification:
        text(form, app.notification, 9, color=BERRY, justify="left", wraplength=590).pack(anchor="w", pady=(5, 0))
    more = tk.Frame(form, bg=MIST, padx=10, pady=7)
    action(more, "导入已有 YAML 配置…", app.import_yaml).pack(side="left")
    if app.imported:
        text(more, app.imported, 9, color=MUTED, bg=MIST,
             wraplength=320, justify="left").pack(side="left", padx=8)
    if app.advanced.get():
        more.pack(fill="x", pady=(6, 0))
    action(app.commands, "返回资料", lambda: app.navigate(0), "Quiet").pack(side="left")
    action(app.commands, "下一步 · 运行批次", lambda: app.navigate(2), "Primary").pack(side="right")
    _bind_viewport(canvas, form)
