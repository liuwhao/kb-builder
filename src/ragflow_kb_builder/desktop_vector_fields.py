"""The two independently authenticated services used by a direct vector destination."""

from .desktop_connection_form import field, service_panels
from .desktop_profiles import PROVIDER_LABELS
from .desktop_widgets import MUTED, text


def vector_fields(form, app):
    engine = app.provider in {"elasticsearch", "opensearch"}
    title = "搜索引擎" if engine else "向量存储"
    storage, model = service_panels(form, (title, "测试存储连接", app.probe), ("嵌入服务", "测试嵌入", app.probe_model))
    pg = app.provider == "pgvector"
    shortcut = None
    address = app.fields["base_url"]
    if pg:
        from .desktop_pg_address import edit_pg_address
        shortcut = ("分项填写…", lambda: edit_pg_address(app.root, address.get(), address.set))
    label = "PostgreSQL 连接 URI" if pg else PROVIDER_LABELS[app.provider] + " 服务地址"
    storage_address = field(storage, label, address, shortcut=shortcut)
    field(storage, "索引名称" if engine else "集合名称", app.fields["dataset"])
    credentials = {
        "pgvector": "数据库密码（按需）", "milvus": "Token 或 用户名:密码",
        "elasticsearch": "API Key 或 用户名:密码", "opensearch": "用户名:密码 或 API Key",
        "chroma": "Bearer Token（按需）",
    }
    app.secret_entry = field(storage, credentials.get(app.provider, "存储 API 密钥（按需）"),
                             app.fields["api_key"], reveal=app.reveal)
    hints = {
        "pgvector": "数据库需启用 vector 扩展。",
        "chroma": "使用默认租户和默认数据库。",
        "milvus": "使用 REST v2 地址，默认端口 19530。",
    }
    hint = "请使用小写索引名，例如 team_docs。" if engine else hints.get(app.provider, "首次写入时自动创建集合。")
    text(storage, hint, 9, color=MUTED).pack(anchor="w", pady=(5, 1))
    field(model, "嵌入接口地址（OpenAI 兼容）", app.fields["embedding_url"], align_with=storage_address)
    field(model, "模型名称", app.fields["model"])
    app.embedding_secret_entry = field(model, "模型服务 API 密钥（按需）", app.fields["embedding_api_key"],
                                       reveal=app.embedding_reveal)
    text(model, "填写服务中已部署的模型名，如 bge-m3。", 9, color=MUTED).pack(anchor="w", pady=(5, 1))
    disclosure = text(form, "入库时，嵌入服务会收到文档正文。测试嵌入只发送“连接测试”。",
                      9, color=MUTED, justify="left", wraplength=600)
    disclosure.pack(fill="x", pady=(6, 0))
    disclosure.bind("<Configure>", lambda event: disclosure.configure(wraplength=max(160, event.width - 5)))
