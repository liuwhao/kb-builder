"""Edit the current session's preprocessing preferences."""

import tkinter as tk
from tkinter import ttk

from .desktop_options import BatchOptions
from .desktop_widgets import BERRY, MUTED, WHITE, action, modal, text


def choose_options(parent, current: BatchOptions, provider: str, apply):
    ragflow = provider == "ragflow"
    height = 396 if ragflow else 324
    window = modal(parent, "处理选项", 480, height)
    window.minsize(420, height)
    panel = tk.Frame(window, bg=WHITE, padx=18, pady=14)
    panel.pack(fill="both", expand=True)
    text(panel, "Word 文档", 12, bold=True).pack(anchor="w")
    word = tk.StringVar(window, current.word_mode)
    row = tk.Frame(panel, bg=WHITE)
    row.pack(fill="x", pady=(3, 13))
    for caption, code in [("保留 DOCX", "copy_docx"), ("转换为 Markdown", "convert_to_markdown")]:
        ttk.Radiobutton(row, text=caption, value=code, variable=word).pack(side="left", padx=(0, 12))

    text(panel, "Excel 工作表", 12, bold=True).pack(anchor="w", pady=(0, 4))
    switches = {}
    for key, caption in [("fill_merged_cells", "用左上角的值填充合并单元格"),
                         ("remove_empty_rows", "移除全空行"), ("remove_empty_cols", "移除全空列")]:
        flag = tk.BooleanVar(window, getattr(current, key))
        switches[key] = flag
        ttk.Checkbutton(panel, text=caption, variable=flag).pack(anchor="w", pady=1)

    batch = tk.StringVar(window, str(current.parse_batch_size))
    if ragflow:
        text(panel, "RAGFlow 解析", 12, bold=True).pack(anchor="w", pady=(11, 4))
        row = tk.Frame(panel, bg=WHITE)
        row.pack(fill="x")
        text(row, "每次提交", color=MUTED).pack(side="left")
        ttk.Entry(row, textvariable=batch, width=7).pack(side="left", padx=7)
        text(row, "份文档", color=MUTED).pack(side="left")

    footer = tk.Frame(panel, bg=WHITE)
    footer.pack(fill="x", side="bottom")
    error = text(panel, color=BERRY, size=9)
    error.pack(anchor="w", pady=4)

    def confirm():
        try:
            count = int(batch.get())
            if count < 1:
                raise ValueError
        except ValueError:
            error.configure(text="每批文档数须填写大于零的整数。")
            return
        updated = BatchOptions(word_mode=word.get(), parse_batch_size=count,
                               **{key: flag.get() for key, flag in switches.items()})
        window.destroy()
        apply(updated)

    action(footer, "应用", confirm, "Primary").pack(side="right")
    action(footer, "取消", window.destroy, "Quiet").pack(side="right", padx=(0, 6))
