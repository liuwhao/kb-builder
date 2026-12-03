"""Edit a password-free PostgreSQL URI using ordinary connection fields."""

import ipaddress
import re
import tkinter as tk
from dataclasses import dataclass
from tkinter import ttk
from urllib.parse import parse_qs, quote, unquote, urlsplit

from .config import ConfigError, validate_vector_url
from .desktop_widgets import BERRY, EDGE, MUTED, WHITE, action, modal, text


SSL_MODES = {
    "prefer": "优先使用加密连接，服务器不支持时允许回退。",
    "require": "要求使用加密连接。",
    "verify-ca": "要求加密并验证服务器证书的签发机构。",
    "verify-full": "要求加密，同时验证证书和服务器主机名。",
    "disable": "使用未加密连接。",
    "allow": "先尝试未加密连接，按服务器要求启用加密。",
}


@dataclass(frozen=True)
class PGAddress:
    host: str = "localhost"
    port: str = "5432"
    database: str = "postgres"
    username: str = "postgres"
    sslmode: str = "prefer"

    @classmethod
    def parse(cls, address):
        validate_vector_url(address, postgres=True)
        url = urlsplit(address)
        return cls(unquote(url.hostname, errors="strict"), str(url.port or 5432),
                   unquote(url.path[1:], errors="strict"), unquote(url.username, errors="strict"),
                   parse_qs(url.query).get("sslmode", ["prefer"])[0])

    def uri(self):
        host = self.host.strip()
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        if ":" in host:
            addr, marker, zone = host.partition("%")
            try:
                ipaddress.IPv6Address(addr)
            except ValueError:
                raise ValueError("请输入完整的 IPv6 地址；端口请填写在右侧。") from None
            if marker and not re.fullmatch(r"[A-Za-z0-9_.~-]+", zone):
                raise ValueError("请检查 IPv6 地址的网络接口标识。")
            host = "[" + addr + ("%25" + zone if marker else "") + "]"
        else:
            try:
                host = host.encode("idna").decode("ascii")
            except UnicodeError:
                raise ValueError("请输入有效的主机名或 IP 地址。") from None
            if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*\.?", host):
                raise ValueError("主机只需填写主机名或 IP 地址，例如 localhost。")
        port = self.port.strip()
        if not re.fullmatch(r"[0-9]{1,5}", port) or not 1 <= int(port) <= 65535:
            raise ValueError("端口须为 1 至 65535 的整数。")
        if not self.database.strip() or not self.username.strip():
            raise ValueError("请填写数据库名称和用户名。")
        if self.sslmode not in SSL_MODES:
            raise ValueError("请从列表中选择 SSL 模式。")
        uri = f"postgresql://{quote(self.username, safe='')}@{host}:{int(port)}/{quote(self.database, safe='')}"
        if self.sslmode != "prefer":
            uri += "?sslmode=" + self.sslmode
        validate_vector_url(uri, postgres=True)
        return uri


def edit_pg_address(parent, current, apply):
    warning = ""
    try:
        initial = PGAddress.parse(current)
    except (ConfigError, ValueError):
        initial = PGAddress()
        if current:
            warning = "当前地址无法拆分。请核对下方字段后应用。"
    window = modal(parent, "分项填写 PostgreSQL 地址", 550, 410)
    footer = tk.Frame(window, bg=WHITE, padx=18, pady=10)
    footer.pack(side="bottom", fill="x")
    tk.Frame(window, height=1, bg=EDGE).pack(side="bottom", fill="x")
    panel = tk.Frame(window, bg=WHITE, padx=18, pady=12)
    panel.pack(fill="both", expand=True)
    text(panel, "PostgreSQL 连接地址", 16, bold=True).pack(anchor="w")
    text(panel, "更换地址后，需回到向量存储面板填写密码。", 9, color=MUTED,
         wraplength=460, justify="left").pack(anchor="w", pady=(2, 9))
    grid = tk.Frame(panel, bg=WHITE)
    grid.pack(fill="x")
    grid.columnconfigure(0, weight=2)
    grid.columnconfigure(1, weight=1)
    fields = {}
    for i, (key, label) in enumerate((("host", "主机名或 IP"), ("port", "端口"),
                                      ("database", "数据库名称"), ("username", "用户名"),
                                      ("sslmode", "SSL 模式"))):
        row, col = 2 * (i // 2), i % 2
        pad = (0, 10) if col == 0 else 0
        text(grid, label, 9, color=MUTED).grid(row=row, column=col, sticky="w", padx=pad, pady=(7, 2))
        var = fields[key] = tk.StringVar(window, getattr(initial, key))
        if key == "sslmode":
            widget = ttk.Combobox(grid, textvariable=var, values=tuple(SSL_MODES), state="readonly", width=12)
        else:
            widget = ttk.Entry(grid, textvariable=var, width=14)
        widget.grid(row=row+1, column=col, sticky="ew", padx=pad)
        if i == 0:
            widget.focus_set()
    hint = text(panel, SSL_MODES[initial.sslmode], 9, color=MUTED, wraplength=460, justify="left")
    hint.pack(fill="x", pady=(4, 2))
    fields["sslmode"].trace_add("write", lambda *_: hint.configure(text=SSL_MODES[fields["sslmode"].get()]))
    error = text(panel, warning, 9, color=BERRY, wraplength=450, justify="left")
    error.pack(anchor="w")

    def confirm():
        updated = PGAddress(**{key: var.get() for key, var in fields.items()})
        try:
            url = updated.uri()
        except (ConfigError, ValueError) as exc:
            error.configure(text=str(exc))
            return
        # An unchanged PostgreSQL URI may have implicit port, explicit sslmode=prefer,
        # or the postgres:// alias. Preserve it and its endpoint-bound password.
        if (updated != initial or warning or not current) and url != current:
            apply(url)
        window.destroy()

    action(footer, "应用地址", confirm, "Primary").pack(side="right")
    action(footer, "取消", window.destroy, "Quiet").pack(side="right", padx=5)
    window.bind("<Return>", lambda _e: confirm())
    window.update_idletasks()
    window.minsize(min(window.winfo_screenwidth()-30, 420),
                   min(window.winfo_screenheight()-85, window.winfo_reqheight()+18))
    return window
