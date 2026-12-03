"""Interactive retrieval testing, with the source and score of each returned passage."""

import tkinter as tk
from tkinter import messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .desktop_search import check_search_profile, search_knowledge
from .desktop_task import background
from .desktop_widgets import BERRY, EDGE, FONT, INK, MUTED, WHITE, action, modal, text


def show_search(root, profile):
    try:
        check_search_profile(profile)
    except ValueError as exc:
        messagebox.showinfo("试查知识库", str(exc), parent=root)
        return
    window = modal(root, "试查知识库", min(740, root.winfo_screenwidth()-40), min(560, root.winfo_screenheight()-80))
    box = tk.Frame(window, bg=WHITE, padx=18, pady=14)
    box.pack(fill="both", expand=True)
    text(box, "试查知识库", 17, bold=True).pack(anchor="w")
    text(box, f"{profile.provider}  ·  {profile.dataset}", color=MUTED).pack(anchor="w", pady=(1, 12))
    text(box, "向这个知识库提一个问题", bold=True).pack(anchor="w")
    line = tk.Frame(box, bg=WHITE)
    line.pack(fill="x", pady=(4, 8))
    question = ttk.Entry(line)
    question.pack(side="left", fill="x", expand=True)
    options = tk.Frame(box, bg=WHITE)
    options.pack(fill="x")
    text(options, "最多显示", color=MUTED).pack(side="left")
    limit = ttk.Combobox(options, values=(1, 3, 5, 10, 20), width=3, state="readonly")
    limit.set("5")
    limit.pack(side="left", padx=(4, 2))
    text(options, "条", color=MUTED).pack(side="left")
    text(options, "预期来源（可选）", color=MUTED).pack(side="left", padx=(10, 3))
    expected = ttk.Entry(options)
    expected.pack(side="left", fill="x", expand=True)
    status = text(box, "可填写预期文档名或 ID，检查它排在第几位。", color=MUTED, wraplength=600)
    status.pack(anchor="w", pady=(10, 5))
    evidence = ScrolledText(box, wrap="word", height=6, relief="flat", font=(FONT, 10), fg=INK, bg=WHITE,
                            highlightthickness=1, highlightbackground=EDGE, padx=10, pady=8, state="disabled")
    evidence.pack(fill="both", expand=True)
    evidence.tag_configure("title", foreground=BERRY, font=(FONT, 11, "bold"), spacing1=5)
    evidence.tag_configure("meta", foreground=MUTED, spacing3=5)

    def show(result, error):
        submit.state(["!disabled"])
        question.state(["!disabled"])
        expected.state(["!disabled"])
        limit.state(["!disabled"])
        if error:
            status.configure(text=f"查询失败 · {profile.redact(error)}")
            return
        hits, rank = result["hits"], result["first_relevant_rank"]
        note = f"返回 {len(hits)} 条片段。" if hits else "没有返回片段。可试用文档中的术语，或检查平台索引状态。"
        if result["expected_sources"]:
            note += f" 预期来源首次出现在第 {rank} 位。" if rank else " 返回结果中没有匹配的预期来源。"
        status.configure(text=note)
        evidence.configure(state="normal")
        for hit in hits:
            source = hit.get("document_name") or hit.get("document_id") or "来源未提供"
            evidence.insert("end", f"{hit['rank']}.  {source}\n", "title")
            score = hit.get("score")
            score = f"{score:.4g}" if type(score) in (int, float) else "未提供"
            evidence.insert("end", f"平台分数 {score}   ·   文档 ID {hit.get('document_id') or '未提供'}\n", "meta")
            body = str(hit.get("content") or "平台未返回正文。")
            evidence.insert("end", body[:6000] + ("…（界面已截取）" if len(body) > 6000 else "") + "\n\n")
        evidence.configure(state="disabled")

    def query(_event=None):
        if submit.instate(["disabled"]):
            return
        q, k, label = question.get().strip(), int(limit.get()), expected.get().strip()
        if not q:
            status.configure(text="请先输入一个问题。")
            question.focus_set()
            return
        for w in (submit, question, expected, limit):
            w.state(["disabled"])
        evidence.configure(state="normal")
        evidence.delete("1.0", "end")
        evidence.configure(state="disabled")
        status.configure(text="正在查询目标知识库…")
        background(window, lambda: search_knowledge(profile, q, k, label), show)

    submit = action(line, "开始试查", query, "Primary")
    submit.pack(side="left", padx=(6, 0))
    question.bind("<Return>", query)
    question.focus_set()
