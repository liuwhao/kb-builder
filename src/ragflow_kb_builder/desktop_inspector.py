"""A responsive, read-only inspector for the current source selection."""

from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import ttk

from .desktop_task import background
from .desktop_theme import symbol
from .desktop_widgets import BERRY, BLUSH, EDGE, FONT, INK, MIST, MUTED, WHITE, text


def processing_note(item, options, split_sheets):
    extension = Path(item.name).suffix.lower()
    if extension == ".docx":
        return "转换为 Markdown" if options.word_mode == "convert_to_markdown" else "保留 DOCX 原件"
    if extension in {".xls", ".xlsx"}:
        flags = [(options.fill_merged_cells, "填充合并单元格"),
                 (options.remove_empty_rows, "移除空行"), (options.remove_empty_cols, "移除空列")]
        return ("按工作表分别处理" if split_sheets else "处理选定工作表") + "".join(" · " + label for enabled, label in flags if enabled)
    if extension == ".doc":
        return "旧版 DOC 需先另存为 DOCX"
    if extension == ".csv":
        return "读取并规范化 CSV 表格"
    if item.kind == "text":
        return "保存为 UTF-8 文本"
    return "保留原文件格式"


class SourceInspector(tk.Frame):
    """Coalesce selection changes so a slow document never replaces a newer one."""

    def __init__(self, parent, options, format_size, *, split_sheets=True):
        super().__init__(parent, bg=MIST, highlightbackground=EDGE, highlightthickness=1)
        self.pack_propagate(False)
        self.options = options
        self.format_size = format_size
        self.split_sheets = split_sheets
        self.wanted = None
        self.active = False
        self.generation = 0
        self.reading = False
        self.selection_count = -1
        self.rendered_key = None
        self.width_hint = 335
        color = self.cget("bg")
        cap = tk.Frame(self, bg=WHITE, padx=12, pady=11)
        cap.pack(fill="x")
        tk.Label(cap, image=symbol(self._root(), "preview", BERRY, 17), bd=0, bg=WHITE).pack(side="left", padx=(0, 6))
        text(cap, "资料检查器", 11, bold=True).pack(side="left")
        self.ext = text(cap, color=BERRY, size=9, bold=True)
        self.ext.pack(side="right")
        tk.Frame(self, bg=EDGE, height=1).pack(fill="x")
        block = tk.Frame(self, bg=color, padx=15)
        block.pack(fill="x")
        self.title = text(block, size=14, bold=True, bg=color, justify="left", wraplength=300)
        self.title.pack(fill="x", pady=(11, 3))
        self.meta = text(block, size=9, color=MUTED, bg=color, justify="left", wraplength=300)
        self.meta.pack(fill="x", pady=(0, 9))
        foot = tk.Frame(self, bg=color, padx=15, pady=6)
        foot.pack(side="bottom", fill="x")
        text(foot, "本批次处理方式", size=9, color=MUTED, bg=color).pack(anchor="w")
        self.processing = text(foot, bg=color, color=INK, size=9, justify="left", wraplength=300)
        self.processing.pack(fill="x", pady=(1, 3))
        paper = tk.Frame(self, bg=WHITE, highlightthickness=1, highlightbackground=EDGE)
        paper.pack(fill="both", expand=True, padx=14, pady=(0, 2))
        heading = tk.Frame(paper, bg=WHITE, padx=10, pady=6)
        heading.pack(fill="x")
        self.kind = text(heading, "内容摘录", 10, bold=True)
        self.kind.pack(side="left")
        self.scope = text(heading, size=8, color=MUTED)
        self.scope.pack(side="right")
        tk.Frame(paper, bg=EDGE, height=1).pack(fill="x", padx=10)
        self.sample_area = tk.Frame(paper, bg=WHITE)
        self.text_area = tk.Frame(paper, bg=WHITE)
        self.text_area.pack(fill="both", expand=True)
        self.excerpt = tk.Text(self.text_area, width=1, height=2, bg=WHITE, fg=INK, relief="flat", bd=0,
                               padx=10, pady=6, wrap="char", font=(FONT, 10), spacing3=3,
                               selectbackground=BLUSH, state="disabled")
        scrollbar = ttk.Scrollbar(self.text_area, command=self.excerpt.yview)
        self.excerpt.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y", pady=3)
        self.excerpt.pack(fill="both", expand=True)
        self.excerpt.tag_configure("heading", foreground=BERRY, font=(FONT, 10, "bold"), spacing1=5)
        self.excerpt.tag_configure("rowhead", foreground=BERRY, font=(FONT, 9, "bold"))
        self.excerpt.tag_configure("muted", foreground=MUTED)
        self.bind("<Configure>", self._resize)

    def _resize(self, event):
        width = max(120, event.width - 34)
        if width != self.width_hint:
            self.width_hint = width
            for widget in (self.title, self.meta, self.processing):
                widget.configure(wraplength=width)

    def select(self, item, count=1, *, visible=True):
        if self.wanted is item and self.active == visible and self.selection_count == count:
            return
        self.active, self.wanted, self.selection_count = visible, item, count
        self.generation += 1
        self.rendered_key = None
        if not visible:
            return
        ext = Path(item.name).suffix.lstrip(".").upper() if item else ""
        self.ext.configure(text=ext)
        self.kind.configure(text="内容摘录")
        self.scope.configure(text="")
        if not item:
            self.title.configure(text=f"已选择 {count:,} 项" if count else "没有选中的资料")
            self.meta.configure(text="选中一份资料可查看内容。")
            self.processing.configure(text="—")
            self._contents("")
            return
        self.title.configure(text=item.name)
        origin = item.display_source
        if item.kind == "file" and origin == item.name:
            origin = "本地文件"
        self.meta.configure(text=f"{self.format_size(item.size)}   ·   {origin}")
        self.processing.configure(text=processing_note(item, self.options, self.split_sheets))
        self._contents("正在读取…")
        self._read()

    def resume(self):
        """Recheck a disk source on returning to an already constructed inspector."""
        if self.active and self.wanted is not None and self.wanted.path is not None and not self.reading:
            self.rendered_key = None
            self.kind.configure(text="内容摘录")
            self.scope.configure(text="")
            self._contents("正在读取…")
            self._read()

    def _read(self):
        if self.reading or not self.active or self.wanted is None:
            return
        generation, item = self.generation, self.wanted
        self.reading = True

        def receive(preview, error):
            self.reading = False
            if not self.active or generation != self.generation:
                self._read()
                return
            self.rendered_key = item.key
            if error:
                self.kind.configure(text="无法读取预览")
                self._contents(error)
                return
            self.kind.configure(text="文件信息" if "文件信息" in preview.detail else "内容摘录")
            detail = preview.detail.removeprefix("本地原文摘录 · ")
            self.scope.configure(text="本地读取")
            if any(preview.table_rows):
                self._show_table(preview.table_rows, detail)
            else:
                self._contents(preview.text, detail)

        def read():
            from .desktop_preview import preview_source
            return preview_source(item)

        background(self, read, receive)

    def _show_table(self, rows, detail):
        # Columns are labelled by position. A source's first row is data, too.
        self.text_area.pack_forget()
        self.sample_area.pack(fill="both", expand=True)
        for child in self.sample_area.winfo_children():
            child.destroy()
        note = text(self.sample_area, detail, 8, color=MUTED, wraplength=max(150, self.width_hint-18),
                    justify="left")
        note.pack(side="bottom", fill="x", padx=9, pady=5)
        note.bind("<Configure>", lambda event: note.configure(wraplength=max(150, event.width)))
        pane = tk.Frame(self.sample_area, bg=WHITE)
        pane.pack(expand=True, fill="both")
        columns = tuple(chr(65+i) for i in range(max(len(row) for row in rows)))
        self.sample = ttk.Treeview(pane, columns=columns, show="headings", height=2, selectmode="browse",
                                   style="Sample.Treeview")
        for i, col in enumerate(columns):
            cells = (row[i] for row in rows if len(row) > i)
            # An English letter is narrower than an ideograph at this UI size.
            units = max((sum(1 if ord(ch) < 128 else 2 for ch in cell) for cell in cells), default=1)
            width = max(44, min(156, units * 7 + 16))
            self.sample.column(col, width=width, minwidth=width, anchor="w")
            self.sample.heading(col, text=col, anchor="w")
        self.sample.tag_configure("even", background="#f3f6f4")
        for i, row in enumerate(rows):
            self.sample.insert("", "end", values=row, tags=("even",) if i % 2 == 0 else ())
        xscroll = ttk.Scrollbar(pane, orient="horizontal", command=self.sample.xview)
        yscroll = ttk.Scrollbar(pane, command=self.sample.yview)
        def visibility(scrollbar, first, last):
            scrollbar.set(first, last)
            if float(first) <= 0 and float(last) >= 1:
                scrollbar.grid_remove()
            else:
                scrollbar.grid()
        self.sample.configure(xscrollcommand=lambda first, last: visibility(xscroll, first, last),
                              yscrollcommand=lambda first, last: visibility(yscroll, first, last))
        pane.columnconfigure(0, weight=1)
        pane.rowconfigure(0, weight=1)
        self.sample.grid(row=0, column=0, sticky="nsew")
        xscroll.grid(row=1, column=0, sticky="ew")
        yscroll.grid(row=0, column=1, sticky="ns")

    def _contents(self, value, detail=""):
        self.sample_area.pack_forget()
        self.text_area.pack(fill="both", expand=True)
        out = self.excerpt
        out.configure(state="normal")
        out.delete("1.0", "end")
        lines = value[:1400].splitlines()
        for i, line in enumerate(lines[:18]):
            stripped = line.strip()
            if not stripped and i and (i + 1 == len(lines) or lines[i + 1].lstrip().startswith("#")):
                continue
            if stripped.startswith(("# ", "## ", "### ")):
                out.insert("end", stripped.lstrip("#").strip() + "\n", "heading")
            else:
                out.insert("end", line + "\n", "rowhead" if i == 0 and "│" in line else ())
        if detail:
            if len(value) > 1400 or len(lines) > 18:
                detail += " · 展开预览可查看更多"
            out.insert("end", "\n" + detail, "muted")
        out.configure(state="disabled")
        out.yview_moveto(0)
