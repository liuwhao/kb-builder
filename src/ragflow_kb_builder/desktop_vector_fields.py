"""The two independently authenticated services used by a direct vector destination."""

from .desktop_connection_form import field, service_panels
from .desktop_widgets import MUTED, text


def vector_fields(form, app):
    storage, model = service_panels(form, ("向量存储", "测试存储连接", app.probe), ("嵌入服务", "测试嵌入", app.probe_model))
    pg = app.provider == "pgvector"
    shortcut = None
    address = app.fields["base_url"]
    if pg:
        from .desktop_pg_address import edit_pg_address
        shortcut = ("分项填写…", lambda: edit_pg_address(app.root, address.get(), address.set))
    storage_address = field(storage, "PostgreSQL 连接 URI" if pg else "Qdrant 服务地址", address, shortcut=shortcut)
    field(storage, "向量集合名称", app.fields["dataset"])
    app.secret_entry = field(storage, "数据库密码（按需）" if pg else "存储 API 密钥（按需）",
                             app.fields["api_key"], reveal=app.reveal)
    if pg:
        text(storage, "数据库需启用 vector 扩展。", 9, color=MUTED).pack(anchor="w", pady=(5, 1))
    field(model, "嵌入接口地址（OpenAI 兼容，通常以 /v1 结尾）", app.fields["embedding_url"], align_with=storage_address)
    field(model, "模型名称", app.fields["model"])
    app.embedding_secret_entry = field(model, "模型服务 API 密钥（按需）", app.fields["embedding_api_key"],
                                       reveal=app.embedding_reveal)
    text(model, "例如 bge-m3", 9, color=MUTED).pack(anchor="w", pady=(5, 1))
    disclosure = text(form, "入库会把正文发给嵌入服务，并将正文和向量写入集合。测试时只发送“连接测试”。",
                      9, color=MUTED, justify="left", wraplength=600)
    disclosure.pack(fill="x", pady=(6, 0))
    disclosure.bind("<Configure>", lambda event: disclosure.configure(wraplength=max(160, event.width - 5)))
