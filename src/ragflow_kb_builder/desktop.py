"""Desktop entry point for building a batch from files, folders, and pasted notes."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
import webbrowser
from collections import deque
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit

from . import __version__
from .app_identity import header_logo, install_window_icons, set_windows_app_id
from .config import VECTOR_PROVIDERS, load_config
from .desktop_jobs import run_batch
from .desktop_inspector import SourceInspector
from .desktop_preflight import PreflightReport, inspect_batch
from .desktop_options import BatchOptions
from .desktop_connections import load_latest, store_target
from .desktop_profiles import PROVIDER_LABELS as PROVIDERS, Profile, can_remember_key, default_profile, probe_connection, probe_embedding
from .desktop_sources import AddSummary, SourceQueue
from .desktop_theme import file_icon, pixels, symbol
from .desktop_widgets import (
    BERRY, BLUSH, EDGE, FONT, INK, MIST, MONO, MUTED, PLUM, SOFT, WHITE,
    action, empty_art, install_style, modal, note_dialog, text,
)


PAGES = ("资料工作区", "平台连接", "运行批次")
PAGE_SIZE = 100



def _load_drop_support(root):
    if sys.platform != "win32":
        return None
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD

        # Reuse the existing Tcl interpreter, including when embedded in tests.
        # 0.4.4.1 calls the initializer _require; later releases expose require.
        initialize = getattr(TkinterDnD, "require", None) or TkinterDnD._require
        initialize(root)
        return DND_FILES
    except (ImportError, OSError, RuntimeError, tk.TclError):
        return None


def _add_dropped(queue_, paths):
    added = duplicates = 0
    skipped = []
    for path in paths:
        result = queue_.add_folder(path) if path.is_dir() else queue_.add_files([path])
        added += result.added
        duplicates += result.duplicates
        skipped.extend(result.skipped)
    return AddSummary(added, duplicates, tuple(skipped))


def size_text(value):
    if value < 1024:
        return f"{value:,} B"
    if value < 1024**2:
        return f"{value / 1024:.1f} KB"
    return f"{value / 1024**2:.1f} MB"


class Workbench:
    def __init__(self, root: tk.Tk, project_dir: Path):
        self.root = root
        self.drop_format = _load_drop_support(root)
        self.project_dir = Path(project_dir).resolve()
        self.sources = SourceQueue()
        self.settings = None
        self.batch_options = None
        self.imported = ""
        self.step = 0
        self.page = 0
        self.loaded = {}
        self.events = queue.SimpleQueue()
        self.busy = False
        self.closing = False
        self.result = None
        self.result_items = ()
        self.log_lines = deque(maxlen=750)
        self.log = None
        self.frozen = []
        self.status = tk.StringVar(root, "就绪")
        self.provider = "ragflow"
        self.platform = tk.StringVar(root, "RAGFlow")
        self.fields = {field: tk.StringVar(root) for field in ["base_url", "dataset", "model", "api_version", "api_key", "embedding_url", "embedding_api_key"]}
        self.fields["api_version"].set("0.x")
        self.reveal = tk.BooleanVar(root)
        self.embedding_reveal = tk.BooleanVar(root)
        self.embedding_secret_entry = None
        self.remember = tk.BooleanVar(root)
        self.offline = tk.BooleanVar(root, True)
        self.advanced = tk.BooleanVar(root)
        self.notification = ""
        self.scan_notes = []
        self.source_query = tk.StringVar(root)
        self.filter_timer = None
        self.drain_timer = None
        self._views = {}
        self._view_keys = {}
        self._view_notes = {}
        self._shown = None
        self._selected_state = None
        self._filter_key = None
        self._page_data = None
        self._restore_rows = None
        self.source_rows = {}
        self.chosen_source = None
        self.selected_target = None
        self.inspector = None
        self.wide = False
        self.source_icons = {kind: file_icon(root, kind) for kind in ("sheet", "word", "note", "file", "pdf", "slide")}
        self.swapping_profile = False
        self.fields["base_url"].trace_add("write", self._url_changed)
        self.fields["embedding_url"].trace_add("write", self._embedding_url_changed)
        self.secret_entry = None

        root.title(f"KB Builder {__version__} · 知识库工作台")
        root.configure(bg=WHITE)
        root.geometry(f"{min(1120, max(760, root.winfo_screenwidth()-64))}x"
                      f"{min(740, max(570, root.winfo_screenheight()-100))}")
        root.minsize(min(790, root.winfo_screenwidth()-20), min(610, root.winfo_screenheight()-85))
        root.protocol("WM_DELETE_WINDOW", self.close)
        install_style(root)
        self._shell()
        self._render()
        self.source_query.trace_add("write", self._schedule_filter)
        root.bind("<Control-f>", self._focus_search)
        root.bind("<Destroy>", self._stop_timers, add="+")

    def _stop_timers(self, event):
        if event.widget is self.root:
            for timer in (self.drain_timer, self.filter_timer):
                if timer is not None:
                    self.root.after_cancel(timer)

    def _shell(self):
        top = tk.Frame(self.root, bg=PLUM, padx=17, pady=6)
        top.pack(fill="x")
        top.columnconfigure(2, weight=1)
        brand = tk.Frame(top, bg=PLUM)
        brand.grid(row=0, column=0, sticky="w", padx=(0, 16))
        self.brand_icon = header_logo(self.root)
        tk.Label(brand, image=self.brand_icon, bg=PLUM, bd=0).pack(side="left", padx=(0, 8))
        wordmark = text(brand, "KB Builder", 13, bold=True, color=WHITE, bg=PLUM)
        wordmark.pack(side="left")
        tabs = tk.Frame(top, bg=PLUM)
        tabs.grid(row=0, column=1, sticky="w")
        self.nav = []
        for i, (name, glyph) in enumerate(zip(PAGES, ("library", "plug", "play"))):
            btn = ttk.Button(tabs, text=name, image=symbol(self.root, glyph, "#f3e1ec", 17),
                             compound="left", width=-1, cursor="hand2", style="Nav.TButton",
                             command=lambda n=i: self.navigate(n))
            btn.pack(side="left", padx=(0, 4))
            self.nav.append(btn)
        self.history_button = ttk.Button(top, text="批次历史", width=-1, compound="left",
                                         image=symbol(self.root, "history", SOFT, 16),
                                         style="Nav.TButton", cursor="hand2", command=self.history)
        self.history_button.grid(row=0, column=3, sticky="e")
        self.state_label = text(top, color=SOFT, bg=PLUM, size=9, textvariable=self.status, anchor="e")
        self.state_label.grid(row=0, column=2, sticky="ew", padx=8)
        def fit_navigation(e):
            if e.width < pixels(self.root, 820):
                wordmark.pack_forget()
            elif not wordmark.winfo_manager():
                wordmark.pack(side="left")
            compound = "text" if e.width < pixels(self.root, 610) else "left"
            for button in (*self.nav, self.history_button):
                if str(button.cget("compound")) != compound:
                    button.configure(compound=compound)
        top.bind("<Configure>", fit_navigation)
        self.main = tk.Frame(self.root, bg=WHITE)
        self.main.pack(expand=True, fill="both")

    def _new_view(self):
        panel = tk.Frame(self.main, bg=WHITE)
        header = tk.Frame(panel, bg=WHITE)
        header.pack(fill="x", padx=22, pady=(14, 11))
        footer = tk.Frame(panel, bg=WHITE)
        footer.pack(side="bottom", fill="x", padx=22, pady=(0, 11))
        body = tk.Frame(panel, bg=WHITE)
        body.pack(fill="both", expand=True, padx=22, pady=(0, 7))
        return panel, header, body, footer

    def _view_key(self):
        if self.step == 0:
            return (self.sources.items, self.settings, self.batch_options, self.notification)
        if self.step == 1:
            return (self.provider, self.imported, self.notification)
        return (len(self.sources.items), self.provider, self.fields["base_url"].get(), self.fields["dataset"].get(),
                self.offline.get(), self.result, self.notification)

    def navigate(self, index):
        if self.busy or index == self._shown:
            return
        if self._shown is not None:
            self._view_notes[self._shown] = self.notification
        self.step = index
        self.notification = self._view_notes.get(index, "")
        self._render(reuse=True)
        if index == 1 and self.provider not in self.loaded:
            self._load_platform(self.provider)

    def _render(self, *, reuse=False):
        if self.filter_timer is not None:
            self.root.after_cancel(self.filter_timer)
            self.filter_timer = None
            if self._shown == 0 and self.step != 0 and self.source_rows:
                self._filter_sources()
        key = self._view_key()
        switching = self._shown != self.step
        if switching:
            if self._shown is not None:
                old = self._views[self._shown][0]
                focused = self.root.tk.call("focus", "-displayof", self.root)
                if str(focused).startswith(str(old) + "."):
                    self.nav[self.step].focus_set()
                old.pack_forget()
            for i, button in enumerate(self.nav):
                button.configure(style="Current.TButton" if i == self.step else "Nav.TButton")
            self._shown = self.step
        if self.step not in self._views:
            self._views[self.step] = self._new_view()
        panel, self.header, self.body, self.footer = self._views[self.step]
        if switching:
            panel.pack(fill="both", expand=True)
        if reuse and self._view_keys.get(self.step) == key:
            self.commands = panel.commands
            if self.step == 0 and self.inspector:
                self._layout_sources(width=max(self.root.winfo_width() - 44, 1))
                self.inspector.resume()
            return
        if self.step == 0 and self.source_rows and self.table.winfo_exists():
            self._restore_rows = self.table.selection(), self.table.yview()[0]
        for section in (self.header, self.body, self.footer):
            for child in section.winfo_children():
                child.destroy()
        if self.step == 0:
            self.inspector = None
            self.source_rows = {}
            self.wide = False
            self._selected_state = None
            self._page_data = None
            if not self.sources.items:
                self._restore_rows = self._filter_key = None
                self._matches = ()
        elif self.step == 1:
            self.secret_entry = self.embedding_secret_entry = None
        else:
            self.log = None
        head = tk.Frame(self.header, bg=WHITE)
        head.pack(fill="x")
        text(head, ("本批次资料", "知识库连接", "运行批次")[self.step], 17, bold=True).pack(side="left")
        if self.step == 0 and self.sources.items:
            items = self.sources.items
            types = len({Path(item.name).suffix.casefold() for item in items})
            text(head, f"{len(items):,} 份资料   /   {types} 种格式   /   {size_text(sum(item.size for item in items))}",
                 9, color=MUTED).pack(side="left", padx=16, pady=(4, 0))
        if self.step == 0:
            projects = ttk.Menubutton(head, text="项目", style="Project.TMenubutton", width=6)
            menu = tk.Menu(projects, tearoff=False)
            menu.add_command(label="打开项目…", command=self.open_draft)
            menu.add_command(label="保存项目…", command=self.save_draft)
            if self.sources.items:
                menu.add_separator()
                menu.add_command(label="清空资料清单…", command=self.clear)
            projects.configure(menu=menu)
            projects.pack(side="right", padx=(6, 0))
            action(head, "载入示例", self.add_demo, "Soft").pack(side="right")
        tk.Frame(self.footer, height=1, bg=EDGE).pack(fill="x", pady=(0, 11))
        self.commands = tk.Frame(self.footer, bg=WHITE)
        self.commands.pack(fill="x")
        panel.commands = self.commands
        if self.step == 0:
            self._source_page()
        elif self.step == 1:
            self._connection_page()
        else:
            self._run_page()
        self._view_keys[self.step] = key

    def _lock(self, caption, work, success):
        """Run disk/network/build work serially; callbacks and widget changes stay on Tk."""
        if self.busy:
            return
        self.busy = True
        self.status.set(caption)
        self.frozen = []
        def freeze(parent):
            for widget in parent.winfo_children():
                if isinstance(widget, ttk.Widget) and not widget.instate(["disabled"]):
                    widget.state(["disabled"])
                    self.frozen.append(widget)
                freeze(widget)
        def execute():
            try:
                value = work()
            except Exception as exc:
                self.events.put(("error", str(exc) or type(exc).__name__))
            else:
                self.events.put(("done", (success, value)))
        worker = threading.Thread(target=execute, name="kb-workbench-job", daemon=True)
        worker.start()
        if worker.is_alive():
            freeze(self._views[self.step][0])
            for btn in [*self.nav, self.history_button]:
                btn.state(["disabled"])
                self.frozen.append(btn)
        self.drain_timer = self.root.after_idle(self._drain)

    def _drain(self):
        self.drain_timer = None
        lines = []
        for _ in range(250):
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "line":
                lines.append(value)
                continue
            self._append_log(lines)
            lines.clear()
            self.busy = False
            for widget in self.frozen:
                if widget.winfo_exists():
                    widget.state(["!disabled"])
            if self.frozen and self.step == 0 and self.source_rows:
                self._selected_state = None
                self._selection(None)
            self.frozen.clear()
            if self.closing:
                self.root.destroy()
                return
            if kind == "error":
                self.status.set("需要检查")
                self.notification = value
                if self.step == 2:
                    self._append_log(["操作未完成 · " + value])
                self._render()
                messagebox.showerror("操作未完成", value, parent=self.root)
            else:
                fn, result = value
                self.status.set("就绪")
                fn(result)
        self._append_log(lines)
        if self.busy and self.drain_timer is None:
            self.drain_timer = self.root.after(20 if not self.events.empty() else 40, self._drain)

    def _source_page(self):
        items = self.sources.items
        count = len(items)
        bar = tk.Frame(self.body, bg=WHITE)
        bar.pack(fill="x", pady=(1, 12))
        for title, fn, style, icon in [("添加文件", self.choose_files, "Primary", "add"),
                                      ("添加文件夹", self.choose_folder, "Normal", "folder"),
                                      ("粘贴文本", self.paste, "Normal", "paste")]:
            action(bar, title, fn, style, icon=icon).pack(side="left", padx=(0, 6))
        split = tk.Frame(self.body, bg=WHITE)
        split.pack(fill="both", expand=True)
        split.columnconfigure(0, weight=1)
        split.rowconfigure(0, weight=1)
        left = tk.Frame(split, bg=WHITE)
        left.grid(row=0, column=0, sticky="nsew")
        listing = tk.Frame(left, bg=WHITE, highlightbackground=EDGE, highlightthickness=1)
        listing.pack(fill="both", expand=True)
        number = tk.Frame(listing, bg=WHITE, padx=10, pady=7)
        if count:
            number.pack(fill="x")
            text(number, "资料清单", 10, bold=True).pack(side="left")
            self.source_search = ttk.Entry(number, textvariable=self.source_query, width=16)
            self.source_search.pack(side="right")
            text(number, "筛选资料", 9, color=MUTED).pack(side="right", padx=(3, 5))
            self.source_search.bind("<Escape>", self._reset_filter)
            box = tk.Frame(listing, bg=EDGE, pady=1)
            box.pack(fill="both", expand=True)
            self.table = ttk.Treeview(box, show=("tree", "headings"), selectmode="extended", height=3,
                                      columns=("name", "type", "size", "origin", "format", "location"),
                                      displaycolumns=("name", "format", "size", "location"))
            gutter = pixels(self.root, 53)
            self.table.column("#0", width=gutter, minwidth=gutter, stretch=False)
            for key, title, width, minimum, stretch in [
                ("name", "资料名称", 175, 85, True), ("type", "来源", 66, 54, False),
                ("size", "大小", 66, 50, False), ("origin", "位置", 140, 62, True),
                ("format", "格式", 68, 45, False), ("location", "来源", 115, 64, True)
            ]:
                self.table.heading(key, text=title, anchor="w")
                self.table.column(key, width=width, minwidth=minimum, stretch=stretch)
            scroller = ttk.Scrollbar(box, orient="vertical", command=self.table.yview)
            box.columnconfigure(0, weight=1)
            box.rowconfigure(0, weight=1)
            self.table.grid(row=0, column=0, sticky="nsew")
            scroller.grid(row=0, column=1, sticky="ns")
            def scroll_position(first, last):
                scroller.set(first, last)
                if float(first) <= 0 and float(last) >= 1:
                    scroller.grid_remove()
                else:
                    scroller.grid()
            self.table.configure(yscrollcommand=scroll_position)
            self.table.bind("<<TreeviewSelect>>", self._selection)
            self.table.bind("<Double-Button-1>", self._row_preview)
            self.table.bind("<Return>", lambda _e: self.preview())
            self.table.bind("<Delete>", lambda _e: self.remove())
            self.drop_target = box
            self._register_drop(box, "bg")
            selected = tk.Frame(listing, bg=MIST, padx=8, pady=4)
            selected.pack(fill="x")
            self.selection_label = text(selected, "选择一项查看内容", 9, bg=MIST, color=MUTED)
            self.selection_label.pack(side="left")
            self.remove_button = action(selected, "移除所选", self.remove, "Quiet")
            self.edit_button = action(selected, "编辑文本", self.edit_note, "Normal")
            self.preview_button = action(selected, "预览资料", self.preview, "Soft")
            self.chunk_button = action(selected, "直连分块预览", self.chunk_preview, "Normal")
            for btn in (self.preview_button, self.chunk_button, self.edit_button, self.remove_button):
                btn.pack(side="right", padx=(4, 0))
                btn.state(["disabled"])
            self.pager = tk.Frame(left, bg=WHITE)
            self.inspector = SourceInspector(split, self.batch_options or BatchOptions.from_settings(self.settings), size_text,
                                             split_sheets=self.settings.excel.split_sheets if self.settings else True)
            self._populate_table(items)
            split.bind("<Configure>", self._layout_sources)
            self._layout_sources(width=max(self.root.winfo_width() - 44, 1))
        else:
            pane = tk.Frame(listing, bg=MIST, highlightbackground=EDGE, highlightthickness=1)
            pane.pack(fill="both", expand=True)
            center = tk.Frame(pane, bg=MIST)
            center.place(relx=.5, rely=.5, anchor="center")
            empty_art(center).pack()
            self.drop_target = pane
            native = self._register_drop(pane, "highlightbackground")
            title = "拖入文件或文件夹" if native else "点击选择文件"
            text(center, title, 13, bold=True, bg=MIST).pack(pady=(8, 5))
            hint = "也可以点击这里选择文件" if native else "或从上方添加文件夹、粘贴文本"
            text(center, hint, 10, color=MUTED, bg=MIST).pack()
            for widget in [pane, center, *center.winfo_children()]:
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _e: self.choose_files() if not self.busy else None)
        info = tk.Frame(left, bg=WHITE)
        info.pack(fill="x", pady=(5, 3))
        note = self.notification or ("可按 Ctrl+F 筛选名称或位置。" if count else "Word、Excel、CSV、PDF、PowerPoint、Markdown、TXT")
        if count and self.drop_format:
            note = "拖放可追加资料   ·   " + note
        text(info, note, 9, color=MUTED).pack(side="left")
        if self.scan_notes:
            action(info, "查看跳过原因", self.show_skips, "Quiet").pack(side="right")
        forward = action(self.commands, "下一步 · 连接知识库", lambda: self.navigate(1), "Primary")
        forward.pack(side="right")
        shortcut = action(self.commands, "跳过连接，离线打包", self.skip_connection, "Quiet")
        shortcut.pack(side="right", padx=5)
        if not count:
            shortcut.state(["disabled"])

    def _layout_sources(self, event=None, *, width=None):
        if self.step != 0 or not self.inspector:
            return
        width = event.width if event is not None else width
        show = width >= 920
        if show != self.wide:
            self.wide = show
            if show:
                self.inspector.grid(row=0, column=1, sticky="nsew", padx=(15, 0))
            else:
                self.inspector.grid_remove()
        self.inspector.master.columnconfigure(1, minsize=max(330, min(470, int(width * .38))) if show else 0)
        self._selection(None)

    def change_page(self, delta):
        self.page += delta
        self._populate_table(self.sources.items)

    def _focus_search(self, _event):
        if self.step == 0 and not self.busy and self.sources.items and self.root.grab_current() is None:
            self.source_search.focus_set()
            self.source_search.selection_range(0, "end")
            return "break"

    def _reset_filter(self, _event):
        self.source_query.set("")
        self._filter_sources()
        return "break"

    def _schedule_filter(self, *_):
        if self.step != 0 or not self.sources.items:
            return
        if self.filter_timer is not None:
            self.root.after_cancel(self.filter_timer)
        self.filter_timer = self.root.after(55, self._filter_sources)

    def _filter_sources(self):
        if self.filter_timer is not None:
            self.root.after_cancel(self.filter_timer)
            self.filter_timer = None
        self.page = 0
        self._populate_table(self.sources.items)

    def _populate_table(self, items):
        query = self.source_query.get().strip().casefold()
        filter_key = (items, query)
        if self._filter_key != filter_key:
            self._filter_key = filter_key
            self._matches = (tuple(item for item in items if query in item.name.casefold()
                                   or query in item.display_source.casefold()) if query else items)
        items = self._matches
        pages = max(1, (len(items)+PAGE_SIZE-1)//PAGE_SIZE)
        self.page = max(0, min(self.page, pages - 1))
        page_data = self.page, self._filter_key
        if self._page_data == page_data:
            return
        self._page_data = page_data
        self.source_rows = {item.key: item for item in items[self.page*PAGE_SIZE:(self.page+1)*PAGE_SIZE]}
        self.table.delete(*self.table.get_children())
        for item in self.source_rows.values():
            suffix = Path(item.name).suffix.lower()
            icon = {".pdf": "pdf", ".pptx": "slide"}.get(suffix, "file")
            if item.kind == "text" or suffix in {".md", ".txt"}:
                icon = "note"
            elif suffix in {".xls", ".xlsx", ".csv"}:
                icon = "sheet"
            elif suffix in {".doc", ".docx"}:
                icon = "word"
            label = {"file": "单独添加", "folder": "文件夹", "text": "粘贴文本"}.get(item.kind, item.kind)
            if item.kind == "folder":
                label = str(Path(item.display_source).parent).replace("\\", "/")
            self.table.insert("", "end", iid=item.key, image=self.source_icons[icon], values=(
                item.name, {"file":"文件", "folder":"文件夹", "text":"文本"}.get(item.kind, item.kind),
                size_text(item.size), item.display_source, suffix.lstrip(".").upper(), label))
        previous, scroll = self._restore_rows or ((), 0)
        self._restore_rows = None
        selected = tuple(key for key in previous if key in self.source_rows)
        if not selected and self.source_rows:
            selected = (self.chosen_source if self.chosen_source in self.source_rows else next(iter(self.source_rows)),)
        if selected:
            self.table.selection_set(*selected)
            self.table.focus(selected[0])
        if scroll and any(key in self.source_rows for key in previous):
            self.table.yview_moveto(scroll)
        self._selection(None)
        for child in self.pager.winfo_children():
            child.destroy()
        if pages == 1 and not query:
            self.pager.pack_forget()
            return
        self.pager.pack(fill="x")
        label = f"匹配 {len(items):,} 项" if query else f"{len(items):,} 项"
        text(self.pager, label if items else "没有匹配的资料。", 9, color=MUTED).pack(side="left")
        if query:
            action(self.pager, "清除筛选", lambda: self._reset_filter(None), "Quiet").pack(side="left")
        if pages > 1:
            for name, offset in [("下一页", 1), ("上一页", -1)]:
                btn = action(self.pager, name, lambda n=offset: self.change_page(n), "Quiet")
                btn.pack(side="right")
                if not 0 <= self.page + offset < pages:
                    btn.state(["disabled"])
            text(self.pager, f"{self.page+1} / {pages}", 9, color=MUTED).pack(side="right", padx=6)

    def open_draft(self):
        from .desktop_drafts_dialog import open_draft_dialog
        queue = open_draft_dialog(self.root, self.sources)
        if queue is not None:
            self.sources = queue
            self.page = 0
            self.source_query.set("")
            self.scan_notes = []
            self.notification = f"已打开项目 · {len(queue.items):,} 项资料"
            self._render()

    def save_draft(self):
        from .desktop_drafts_dialog import save_draft_dialog
        path = save_draft_dialog(self.root, self.sources)
        if path:
            self.notification = f"已保存项目 · {Path(path).name}"
            self._render()

    def skip_connection(self):
        self.offline.set(True)
        self.navigate(2)

    def _added(self, result):
        self.scan_notes = list(result.skipped)
        self.notification = f"新增 {result.added:,} 项 · 重复 {result.duplicates:,} 项 · 跳过 {len(self.scan_notes):,} 项"
        self._render()

    def _register_drop(self, target, border):
        if not self.drop_format:
            return False
        def enter(_event):
            if self.busy:
                return "refuse_drop"
            target.configure(**{border: BERRY})
            return "copy"
        def leave(_event):
            target.configure(**{border: EDGE})
        def drop(event):
            leave(event)
            if self.busy:
                return "refuse_drop"
            try:
                paths = [Path(p) for p in self.root.tk.splitlist(event.data) if p]
            except (ValueError, tk.TclError):
                paths = []
            if not paths or not all(p.is_absolute() for p in paths):
                self.notification = "无法识别拖入的文件路径。请使用添加文件或添加文件夹。"
                self.root.after_idle(self._render)
                return "refuse_drop"
            self._lock("正在添加拖入的资料", lambda: _add_dropped(self.sources, paths), self._added)
            return "copy"
        try:
            target.drop_target_register(self.drop_format)
            target.dnd_bind("<<DropEnter>>", enter)
            target.dnd_bind("<<DropLeave>>", leave)
            target.dnd_bind("<<DropPosition>>", lambda _e: "refuse_drop" if self.busy else "copy")
            target.dnd_bind("<<Drop>>", drop)
            return True
        except (AttributeError, tk.TclError):
            self.drop_format = None
            return False

    def choose_files(self):
        paths = filedialog.askopenfilenames(parent=self.root, title="添加资料文件")
        if paths:
            self._lock("正在添加文件", lambda: self.sources.add_files([Path(p) for p in paths]), self._added)

    def choose_folder(self):
        name = filedialog.askdirectory(parent=self.root, title="选择要递归扫描的文件夹")
        if name:
            self._lock("正在扫描文件夹", lambda: self.sources.add_folder(Path(name)), self._added)

    def paste(self):
        note_dialog(self.root, self._submit_note)

    def _selection(self, _event):
        if self.step != 0 or (_event is not None and _event.widget is not self.table):
            return
        keys = self.table.selection()
        state = self.table, keys, self.busy, self.wide
        if self._selected_state == state:
            return
        self._selected_state = state
        self.remove_button.state(["!disabled"] if keys and not self.busy else ["disabled"])
        current = self.source_rows.get(keys[0]) if len(keys) == 1 else None
        if current:
            self.chosen_source = current.key
        if self.inspector:
            self.inspector.select(current, len(keys), visible=self.wide)
        is_note = current and current.kind == "text"
        self.edit_button.state(["!disabled"] if is_note and not self.busy else ["disabled"])
        self.preview_button.state(["!disabled"] if current and not self.busy else ["disabled"])
        self.preview_button.configure(text="展开预览" if self.wide else "预览资料")
        self.chunk_button.state(["!disabled"] if current and not self.busy else ["disabled"])
        if not is_note:
            self.edit_button.pack_forget()
        elif not self.edit_button.winfo_manager():
            self.edit_button.pack(side="right", padx=(4, 0), after=self.preview_button)
        label = f"已选 {len(keys):,} 项" if keys else "双击或按 Enter 预览"
        self.selection_label.configure(text=label)

    def _row_preview(self, event):
        row = self.table.identify_row(event.y)
        if row and not self.busy:
            self.table.selection_set(row)
            self.preview()
        return "break"

    def preview(self):
        from .desktop_preview_dialog import open_source_preview

        keys = self.table.selection()
        item = self.source_rows.get(keys[0]) if len(keys) == 1 else None
        if item and not self.busy:
            open_source_preview(self.root, item, size_text(item.size))

    def edit_note(self):
        if self.busy or len(self.table.selection()) != 1:
            return
        key = self.table.selection()[0]
        note = self.source_rows.get(key)
        if note and note.kind == "text":
            note_dialog(self.root, lambda name, content: self._submit_note(name, content, key),
                        editing=True, initial_title=note.name, initial_body=note.content.decode("utf-8"))

    def _submit_note(self, name, content, key=None):
        result = self.sources.edit_text(key, name, content) if key else self.sources.add_text(name, content)
        if result.skipped:
            return result.skipped[0].reason
        if result.duplicates and not key:
            return "队列里已有相同的标题和正文。可以修改内容或取消。"
        if key:
            self.notification = "文本修改已保存。"
            self.scan_notes = []
            self._render()
        else:
            self._added(result)
        return None

    def add_demo(self):
        folder = self.project_dir / "examples" / "handbook"
        files = [folder / name for name in ("外采任务.xlsx", "设备借用手册.md", "预约问答.csv", "馆藏设备.csv")]
        self._lock("正在载入示例", lambda: self.sources.add_files(files), self._added)

    def show_skips(self):
        rows = [f"{s.relative_path}  ·  {s.reason}" for s in self.scan_notes[:80]]
        if len(self.scan_notes) > 80:
            rows.append(f"另有 {len(self.scan_notes) - 80:,} 项")
        self._text_dialog("跳过的资料", "\n".join(rows))

    def remove(self):
        if not self.busy and self.table.selection():
            self.sources.remove(self.table.selection())
            self.notification = "已移除所选资料。"
            self.scan_notes = []
            self._render()

    def clear(self):
        if messagebox.askyesno("清空资料清单", "清空本批次的全部资料？磁盘文件会保留。", parent=self.root):
            self.sources.clear()
            self.source_query.set("")
            self.page = 0
            self.notification = "资料清单已清空。"
            self.scan_notes = []
            self._render()

    def _selected_profile(self):
        return Profile(provider=self.provider, **{name: var.get() for name, var in self.fields.items()}).normalized()

    def _apply_profile(self, profile, remember=False):
        self.swapping_profile = True
        self.provider = profile.provider
        self.platform.set(PROVIDERS[self.provider])
        for key, var in self.fields.items():
            var.set(getattr(profile, key))
        self.reveal.set(False)
        self.embedding_reveal.set(False)
        for entry in (self.secret_entry, self.embedding_secret_entry):
            if entry and entry.winfo_exists():
                entry.configure(show="•")
        self.remember.set(remember and can_remember_key())
        self.swapping_profile = False

    def _url_changed(self, *_args):
        if not self.swapping_profile:
            self.fields["api_key"].set("")
            self.reveal.set(False)
            self.remember.set(False)
            if self.secret_entry and self.secret_entry.winfo_exists():
                self.secret_entry.configure(show="•")

    def _embedding_url_changed(self, *_args):
        if not self.swapping_profile:
            self.fields["embedding_api_key"].set("")
            self.embedding_reveal.set(False)
            self.remember.set(False)
            if self.embedding_secret_entry and self.embedding_secret_entry.winfo_exists():
                self.embedding_secret_entry.configure(show="•")

    def _load_platform(self, name):
        def apply(pair):
            profile, remember = pair
            self.loaded[profile.provider] = pair
            self._apply_profile(profile, remember)
            self._render(reuse=True)
        if name in self.loaded:
            apply(self.loaded[name])
            return
        def read():
            profile = load_latest(name)
            return profile, bool(profile.api_key or profile.embedding_api_key)
        self._lock("正在读取连接", read, apply)

    def _switch_provider(self, _event):
        name = next(key for key, value in PROVIDERS.items() if value == self.platform.get())
        if name == self.provider:
            return
        self.loaded[self.provider] = self._selected_profile(), self.remember.get()
        self.notification = ""
        if name not in self.loaded:
            self._apply_profile(default_profile(name))
            self._render()
        self._load_platform(name)

    def _connection_page(self):
        from .desktop_connection_form import connection_page
        connection_page(self)

    def reload_profile(self):
        from .desktop_connections_dialog import choose_connection

        def apply(profile):
            remember = bool(profile.api_key or profile.embedding_api_key)
            self.loaded[profile.provider] = profile, remember
            self._apply_profile(profile, remember)
            self.notification = "已载入连接 · " + (profile.dataset or profile.base_url)
            self._render()
        choose_connection(self.root, self._selected_profile(), apply)

    def choose_target(self):
        from .desktop_targets_dialog import choose_target

        def apply(target):
            self.fields["dataset"].set(target.name if self.provider == "ragflow" else target.id)
            self.selected_target = (self.provider, self.fields["base_url"].get().strip().rstrip("/"),
                                    self.fields["dataset"].get(), target.name)
            if self.provider == "ragflow" and target.model:
                self.fields["model"].set(target.model)
            self.notification = f"已选择知识库 · {target.name}"
            self._render()

        choose_target(self.root, self._selected_profile(), apply)

    def save(self):
        profile, remember = self._selected_profile(), self.remember.get()
        def saved(_):
            self.loaded[profile.provider] = profile, remember
            self.notification = "已保存连接配置" + ("与受保护的密钥。" if remember else "。密钥仅用于本次会话。")
            self._render()
        self._lock("正在保存连接", lambda: store_target(profile, remember_key=remember), saved)

    def probe(self):
        profile = self._selected_profile()
        def checked(note):
            self.notification = f"连接测试通过 · {note}" if note else "连接测试通过。"
            self._render()
        self._lock("正在测试连接", lambda: probe_connection(profile), checked)

    def probe_model(self):
        profile = self._selected_profile()
        def checked(dimension):
            self.notification = f"模型已响应 · {profile.model} 返回 {dimension:,} 维向量。"
            self._render()
        self._lock("正在发送嵌入测试文本", lambda: probe_embedding(profile), checked)

    def try_search(self):
        from .desktop_search_dialog import show_search
        show_search(self.root, self._selected_profile())

    def import_yaml(self):
        chosen = filedialog.askopenfilename(title="导入已有配置", parent=self.root, initialdir=str(self.project_dir),
                                            filetypes=[("YAML 配置", "*.yaml *.yml"), ("所有文件", "*")])
        if not chosen:
            return
        def apply(config):
            name = config.provider
            target = getattr(config, name)
            profile = Profile(provider=name, base_url=target.base_url, api_key=target.api_key,
                              dataset=target.dataset_name if name == "ragflow" else target.dataset_id,
                              model=target.embedding_model if name == "ragflow" else "",
                              api_version=target.api_version if name == "ragflow" else "0.x")
            if name in VECTOR_PROVIDERS:
                profile.model = config.embedding.model
                profile.embedding_url = config.embedding.base_url
                profile.embedding_api_key = config.embedding.api_key
            self.settings = config
            self.batch_options = None
            self.imported = f"已导入 {Path(chosen).name}；扫描规则适用于后续添加的资料。"
            limit = config.scan.max_file_mb
            self.sources.set_filters(max_file_bytes=int(limit*1024**2) if limit else None,
                                     exclude_patterns=config.scan.exclude_patterns)
            self.loaded[name] = profile, False
            self._apply_profile(profile)
            self.notification = "配置已导入；可继续修改当前连接。"
            self._render()
        self._lock("正在导入配置", lambda: load_config(Path(chosen), require_ragflow=False), apply)

    def _run_page(self):
        row = tk.Frame(self.body, bg=WHITE)
        row.pack(fill="x", pady=(2, 9))
        tk.Label(row, text=f"{len(self.sources.items):,} 项资料", bg=BLUSH, fg="#79284c",
                 font=(FONT, 10, "bold"), padx=9, pady=4).pack(side="left")
        if self.offline.get():
            destination = "仅在本机处理"
        else:
            try:
                host = urlsplit(self.fields["base_url"].get()).netloc.split("@")[-1]
            except ValueError:
                host = ""
            destination = "  ·  ".join([PROVIDERS[self.provider], host or "尚未设置地址",
                                        self.fields["dataset"].get() or "尚未选择知识库"])
        text(row, destination, color=MUTED, wraplength=460, justify="left").pack(side="left", padx=10)
        modes = tk.Frame(self.body, bg=WHITE)
        modes.pack(fill="x")
        for i, (value, name, caption) in enumerate([
            (True, "离线打包", "本地生成文档包和报告"),
            (False, "正式入库", "生成向量并写入目标存储" if self.provider in VECTOR_PROVIDERS else "上传至平台并等待解析")
        ]):
            modes.columnconfigure(i, weight=1, uniform="mode")
            card_bg = "#fcf4f8" if value == self.offline.get() else WHITE
            card = tk.Frame(modes, bg=card_bg, highlightthickness=1, cursor="hand2",
                            highlightbackground=BERRY if value == self.offline.get() else EDGE)
            card.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 4, 4 if i == 0 else 0))
            radio = ttk.Radiobutton(card, text=name, variable=self.offline, value=value, command=self._render,
                                    style="Mode.TRadiobutton", cursor="hand2")
            radio.pack(anchor="w", padx=12, pady=(8, 0))
            detail = text(card, caption, 9, color=MUTED, bg=card_bg)
            detail.pack(anchor="w", padx=14, pady=(2, 10))
            def choose(_event, selected=value):
                if not self.busy:
                    self.offline.set(selected)
                    self._render()
            card.bind("<Button-1>", choose)
            detail.bind("<Button-1>", choose)
        checks = tk.Frame(self.body, bg=WHITE)
        checks.pack(fill="x", pady=(9, 0))
        action(checks, "处理选项…", self.edit_options).pack(side="right")
        action(checks, "运行前检查", self.preflight, "Soft").pack(side="left", padx=(0, 5))
        for title, handler in (("对比入库变更", self.compare_changes), ("直连分块预览", self.chunk_preview)):
            button = action(checks, title, handler)
            button.pack(side="left", padx=(0, 5))
            if not self.sources.items:
                button.state(["disabled"])
        bar = tk.Frame(self.body, bg=WHITE)
        bar.pack(fill="x", pady=(12, 5))
        text(bar, "上次运行结果" if self.result else "运行记录", 12, bold=True).pack(side="left")
        if self.result:
            action(bar, "查看批次结果", lambda: self.open_results(self.result.directory), "Soft").pack(side="right")
            if self.result.report_path:
                action(bar, "打开批次报告", lambda: self.open_path(self.result.report_path), "Quiet").pack(side="right")
            if self.result.directory:
                action(bar, "打开输出目录", lambda: self.open_path(self.result.directory), "Quiet").pack(side="right")
            summary = self.result.summary
            failures = sum(int(summary.get(k) or 0) for k in ("failed_file_count", "upload_failed_count",
                                                               "parse_fail_count", "parse_timeout_count"))
            prepared = max(0, summary.get("detail_record_count", 0) - summary.get("skipped_file_count", 0)
                           - summary.get("failed_file_count", 0))
            metrics = [("已准备", prepared),
                       ("跳过", summary.get("skipped_file_count", 0)), ("失败 / 超时", failures)]
            if summary.get("mode") != "dry_run":
                metrics.extend([("已上传", summary.get("upload_success_count", 0)),
                                ("解析完成", summary.get("parse_done_count", 0))])
            strip = tk.Frame(self.body, bg=MIST, padx=10, pady=6)
            strip.pack(fill="x", pady=(0, 7))
            for caption, count in metrics:
                text(strip, f"{caption}  {count}", 9, color=INK, bg=MIST).pack(side="left", padx=(0, 13))
        console = tk.Frame(self.body, bg=WHITE, highlightthickness=1, highlightbackground=EDGE)
        console.pack(fill="both", expand=True)
        if self.log_lines or self.result:
            self.log = tk.Text(console, bg=WHITE, fg=INK, bd=0, padx=12, pady=10, height=3,
                               wrap="word", font=(MONO, 10), spacing3=3, state="disabled")
            sc = ttk.Scrollbar(console, command=self.log.yview)
            self.log.configure(yscrollcommand=sc.set)
            sc.pack(side="right", fill="y")
            self.log.pack(side="left", fill="both", expand=True)
            self._display_lines(self.log_lines)
        else:
            empty = tk.Frame(console, bg=WHITE)
            empty.place(relx=.5, rely=.5, anchor="center")
            tk.Label(empty, image=symbol(self.root, "play", BERRY, 24), bg=WHITE).pack()
            text(empty, "批次尚未开始", 11, bold=True).pack(pady=(6, 2))
            text(empty, "开始后可在这里查看处理进度和错误详情。", 9, color=MUTED).pack()
        if self.notification:
            text(self.body, self.notification, 9, color=BERRY, wraplength=550, justify="left").pack(anchor="w", pady=4)
        action(self.commands, "返回连接", lambda: self.navigate(1), "Quiet").pack(side="left")
        self.run_button = action(self.commands, "开始离线打包" if self.offline.get() else "开始正式入库",
                                 self.start, "Primary")
        self.run_button.pack(side="right")
        if not self.sources.items:
            self.run_button.state(["disabled"])
            action(self.commands, "先添加资料", lambda: self.navigate(0), "Soft").pack(side="right", padx=7)

    def _display_lines(self, lines):
        if self.step != 2 or not self.log or not lines:
            return
        follow = self.log.yview()[1] >= .995
        self.log.configure(state="normal")
        self.log.insert("end", "\n".join(lines) + "\n")
        excess = int(self.log.index("end-1c").split(".")[0]) - 755
        if excess > 0:
            self.log.delete("1.0", f"{excess+1}.0")
        self.log.configure(state="disabled")
        if follow:
            self.log.see("end")

    def compare_changes(self):
        from .desktop_changes_dialog import show_changes
        if self.sources.items and not self.busy:
            show_changes(self.root, self.sources.items, self._selected_profile(),
                         settings=self.settings, options=self.batch_options, configure=lambda: self.navigate(1))

    def chunk_preview(self):
        from .desktop_chunks_dialog import show_chunks
        if self.sources.items and not self.busy:
            show_chunks(self.root, self.sources.items, selected_key=self.chosen_source,
                        settings=self.settings, options=self.batch_options)

    def edit_options(self):
        from .desktop_options_dialog import choose_options

        def apply(options):
            self.batch_options = options
            self.notification = "处理选项已更新，下次运行时生效。"
            self._render()

        current = self.batch_options or BatchOptions.from_settings(self.settings)
        choose_options(self.root, current, self.provider, apply)

    def _append_log(self, lines):
        if lines:
            self.log_lines.extend(lines)
            self._display_lines(lines)

    def _review_preflight(self, report, items):
        from .desktop_preflight_dialog import show_preflight
        def remove_copies(keys):
            self.sources.remove(keys)
            self.step = self.page = 0
            self.scan_notes = []
            self.notification = f"已从本批次移除 {len(keys):,} 份内容相同的资料。"
            self._render()

        show_preflight(self.root, report, self.navigate, items, on_remove_copies=remove_copies)

    def preflight(self):
        items, profile, offline = self.sources.items, self._selected_profile(), self.offline.get()
        self._lock("正在检查资料与目标", lambda: inspect_batch(items, profile, offline),
                   lambda report: self._review_preflight(report, items))

    def start(self):
        if self.busy:
            return
        items = self.sources.items
        if not items:
            self.navigate(0)
            return
        profile = self._selected_profile()
        offline = self.offline.get()
        self.result = None
        self.result_items = ()
        self.log_lines.clear()
        self.notification = ""
        self.log_lines.append(f"{time.strftime('%H:%M:%S')}  正在准备 {len(items):,} 项资料…")
        self._render()
        def finished(result):
            if isinstance(result, PreflightReport):
                self.status.set("运行前检查发现问题")
                self.notification = "请先处理检查中列出的问题，再重新运行。"
                self.log_lines.append(self.notification)
                self._render()
                self._review_preflight(result, items)
                return
            self.result = result
            self.result_items = items
            status = "批次已完成" if result.exit_code == 0 else f"批次需要检查 · 退出码 {result.exit_code}"
            self.status.set(status)
            self.notification = status + ("。可打开报告查看处理明细。" if result.report_path else "。请查看运行记录。")
            self.log_lines.append(status)
            self._render()
        settings, options = self.settings, self.batch_options
        key = (profile.provider, profile.base_url.rstrip("/"), profile.dataset)
        target = self.selected_target
        extra = {"target_name": target[3]} if target and key == target[:3] else {}

        def run():
            report = inspect_batch(items, profile, offline)
            if not report.ready:
                return report
            return run_batch(items, profile, offline, lambda line: self.events.put(("line", line)),
                             settings=settings, options=options, **extra)

        self._lock("正在离线打包" if offline else "正在正式入库", run, finished)

    def open_path(self, path):
        try:
            path = Path(path).resolve()
            if not path.exists():
                raise FileNotFoundError("文件或目录已移动。")
            if sys.platform == "win32":
                os.startfile(path)
            elif path.is_dir():
                subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)])
            elif not webbrowser.open(path.as_uri()):
                raise OSError("找不到可用的浏览器。")
        except OSError as exc:
            messagebox.showerror("打开结果", str(exc), parent=self.root)

    def open_results(self, directory):
        from .desktop_results_dialog import show_results
        if self.result and Path(directory) == self.result.directory:
            show_results(self.root, directory, source_items=self.result_items)
        else:
            show_results(self.root, directory)

    def history(self):
        from .desktop_history_dialog import show_history
        show_history(self.root, self.open_results)

    def _text_dialog(self, title, contents):
        window = modal(self.root, title, 540, 310)
        area = tk.Text(window, bg=WHITE, fg=INK, wrap="word", font=(FONT, 10), relief="flat", padx=12, pady=10)
        sc = ttk.Scrollbar(window, command=area.yview)
        area.configure(yscrollcommand=sc.set)
        sc.pack(fill="y", side="right")
        area.pack(fill="both", expand=True)
        area.insert("end", contents)
        area.configure(state="disabled")

    def close(self):
        if not self.busy:
            self.root.destroy()
            return
        self.closing = False
        if messagebox.askyesno("任务正在运行", "任务结束后自动关闭窗口吗？\n选择“否”可以继续查看进度。", parent=self.root):
            if self.busy:
                self.closing = True
                self.status.set("任务结束后自动关闭")
            else:
                self.root.destroy()


def run_desktop(project_dir: Path, *, demo: bool = False, provider: str | None = None) -> int:
    set_windows_app_id()
    root = tk.Tk()
    install_window_icons(root)
    workbench = Workbench(root, project_dir)
    if provider:
        # An explicit launch target starts with documented public defaults and no saved credentials.
        profile = default_profile(provider)
        workbench.loaded[provider] = profile, False
        workbench._apply_profile(profile)
        workbench.navigate(1)
    if demo:
        workbench.add_demo()
    root.mainloop()
    return 0

