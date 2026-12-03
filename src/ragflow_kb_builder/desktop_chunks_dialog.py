"""Inspect the exact local passages that a direct vector destination would receive."""

import tkinter as tk
from collections import Counter
from tkinter import font, ttk

from .desktop_task import background, on_idle
from .desktop_widgets import BERRY, EDGE, FONT, INK, MIST, MUTED, WHITE, action, modal, text
from .vector_text import CHUNK_SIZE, OVERLAP


def show_chunks(parent, items, *, selected_key=None, settings=None, options=None):
    window = modal(parent, "直连分块预览", min(830, max(610, parent.winfo_width()-28)), 525)
    box = tk.Frame(window, bg=WHITE, padx=16, pady=12)
    box.pack(fill="both", expand=True)
    text(box, "直连分块预览", 16, bold=True).pack(anchor="w")
    text(box, "按本批次设置生成 pgvector 和 Qdrant 的文本片段，无需连接嵌入服务。",
         9, color=MUTED, wraplength=570, justify="left").pack(fill="x", pady=(2, 8))
    sources = tuple(items)
    labels = Counter(item.display_source for item in sources)
    names = {item.key: (item.display_source if labels[item.display_source] == 1 else f"{item.display_source}（第 {i} 份）")
             for i, item in enumerate(sources, 1)}
    selected = next((item for item in sources if item.key == selected_key), sources[0] if sources else None)
    form = tk.Frame(box, bg=WHITE)
    form.pack(fill="x")
    form.columnconfigure(1, weight=1)
    text(form, "资料来源", color=MUTED, size=9).grid(row=0, column=0, sticky="w", padx=(0, 8))
    source = ttk.Combobox(form, state="readonly", width=15)
    source.grid(row=0, column=1, sticky="ew")
    text(form, "处理产物", color=MUTED, size=9).grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(5, 0))
    artifact = ttk.Combobox(form, state="disabled", width=15)
    artifact.grid(row=1, column=1, sticky="ew", pady=(5, 0))
    query = tk.StringVar(window)
    if len(sources) > 30:
        text(form, "筛选资料", color=MUTED, size=9).grid(row=0, column=2, padx=6)
        ttk.Entry(form, textvariable=query, width=13).grid(row=0, column=3, sticky="ew")
        artifact.grid_configure(columnspan=3)

    status = text(box, "", size=9, color=MUTED, wraplength=570, justify="left")
    status.pack(fill="x", pady=(5, 5))
    status.bind("<Configure>", lambda event: status.configure(wraplength=max(100, event.width - 4)))
    footer = tk.Frame(box, bg=WHITE)
    footer.pack(side="bottom", fill="x", pady=(8, 0))
    action(footer, "完成", window.destroy).pack(side="right")
    heading = tk.Frame(box, bg=MIST, padx=8, pady=3)
    heading.pack(fill="x")
    marker = text(heading, "片段正文", 10, bold=True, bg=MIST)
    marker.pack(side="left")
    pager = tk.Frame(heading, bg=MIST)
    pager.pack(side="right")
    pane = tk.Frame(box, bg=WHITE, highlightthickness=1, highlightbackground=EDGE)
    pane.pack(fill="both", expand=True)
    body = tk.Text(pane, height=3, width=10, wrap="char", font=(FONT, 10), fg=INK, bg=WHITE,
                   bd=0, padx=10, pady=8, state="disabled")
    body_font = font.Font(root=window, font=body.cget("font"))
    sc = ttk.Scrollbar(pane, command=body.yview)
    body.configure(yscrollcommand=sc.set)
    sc.pack(fill="y", side="right")
    body.pack(fill="both", expand=True)
    hint = text(footer, f"每段上限 {CHUNK_SIZE:,} 字符　·　最多重叠 {OVERLAP:,} 字符", 9, color=MUTED)
    hint.pack(side="left")

    parts = ()
    part_index = chunk_index = 0
    generation = 0
    reading = False
    requested = object()
    matching = ()

    def draw():
        part = parts[part_index] if parts else None
        passages = part.chunks if part else ()
        value = passages[chunk_index] if passages else ""
        # Keep the source text copyable while aligning spreadsheet columns on screen.
        widths = {}
        for line in value.splitlines():
            if "\t" in line:
                for column, cell in enumerate(line.split("\t")[:12]):
                    widths[column] = max(widths.get(column, 0), min(body_font.measure(cell[:120]), 180))
        stops = []
        for width in widths.values():
            stops.append((stops[-1] if stops else 0) + width + body_font.measure("　"))
        body.configure(tabs=tuple(stops), tabstyle="tabular")
        body.configure(state="normal")
        body.delete("1.0", "end")
        body.insert("1.0", value)
        body.configure(state="disabled")
        body.yview_moveto(0)
        prev.state(["!disabled"] if chunk_index > 0 else ["disabled"])
        nxt.state(["!disabled"] if chunk_index + 1 < len(passages) else ["disabled"])
        if part:
            count = (f"共 {part.total:,} 段，预览前 {len(passages):,} 段" if part.total > len(passages)
                     else f"共 {part.total:,} 段")
            reason = {"empty sheet": "空工作表，已跳过。",
                      "sheet not selected because excel.split_sheets is false": "当前设置仅处理选定工作表，已跳过。"}
            metadata = [part.name, reason.get(part.reason, part.reason), count]
            status.configure(text="  ·  ".join(v for v in metadata if v), fg=MUTED)
        marker.configure(text=(f"第 {chunk_index+1} 段　·　{len(value):,} 字符" if passages else "片段正文"))

    def turn(delta):
        nonlocal chunk_index
        if parts and 0 <= chunk_index+delta < len(parts[part_index].chunks):
            chunk_index += delta
            draw()

    prev = action(pager, "上一段", lambda: turn(-1), "Quiet")
    nxt = action(pager, "下一段", lambda: turn(1), "Quiet")
    prev.pack(side="left")
    nxt.pack(side="left", padx=(3, 0))

    def choose_part(_event):
        nonlocal part_index, chunk_index
        part_index, chunk_index = artifact.current(), 0
        if 0 <= part_index < len(parts):
            draw()

    def read():
        nonlocal reading
        if reading or selected is None:
            return
        reading = True
        item, version = selected, generation

        def receive(result, error):
            nonlocal reading, parts
            reading = False
            if generation != version:
                read()
                return
            if error or not result:
                status.configure(text="无法预览 · " + (error or "没有可用的处理产物。"), fg=BERRY)
                return
            parts = result
            # A workbook can yield both usable artifacts and individually skipped sheets.
            choices = [f"{i}. {part.sheet or part.name or '原资料'}" for i, part in enumerate(parts, 1)]
            artifact.configure(values=choices, state="readonly")
            artifact.current(0)
            choose_part(None)

        def prepare():
            from .desktop_chunk_preview import preview_chunks
            return preview_chunks(item, settings=settings, options=options)

        background(window, prepare, receive)

    def choose_source(_event=None):
        nonlocal selected, requested, generation, parts, part_index, chunk_index
        i = source.current()
        selected = matching[i] if 0 <= i < len(matching) else None
        if selected is requested:
            return
        requested = selected
        generation += 1
        parts, part_index, chunk_index = (), 0, 0
        artifact.set("")
        artifact.configure(values=(), state="disabled")
        draw()
        status.configure(text=("正在生成片段…" if selected else "没有匹配的资料。"), fg=MUTED)
        read()

    def filter_sources(*_):
        nonlocal matching
        needle = query.get().strip().casefold()
        matching = tuple(item for item in sources if needle in names[item.key].casefold())
        source.configure(values=tuple(names[item.key] for item in matching))
        if matching:
            index = next((i for i, item in enumerate(matching) if item is selected), 0)
            source.current(index)
        else:
            source.set("")
        choose_source()

    artifact.bind("<<ComboboxSelected>>", choose_part)
    source.bind("<<ComboboxSelected>>", choose_source)
    query.trace_add("write", on_idle(window, filter_sources))
    filter_sources()
    return window
