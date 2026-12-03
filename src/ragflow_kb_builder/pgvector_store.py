"""PostgreSQL + pgvector cosine search with atomic, document-scoped replacement."""

from __future__ import annotations

import math
import socket
from contextlib import contextmanager
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import UUID

from .config import KnowledgeAPIConfig, validate_vector_url

if TYPE_CHECKING:
    from .vector_ingestion import VectorChunk


def _vector_literal(vector: list[float]) -> str:
    if not 1 <= len(vector) <= 16_000:
        raise ValueError("pgvector 向量维度须在 1 至 16,000 之间。")
    try:
        valid = all(type(v) in (int, float) and math.isfinite(v) for v in vector)
    except OverflowError:
        valid = False
    if not valid:
        raise ValueError("嵌入结果含无效数值。")
    scale = max(abs(v) for v in vector)
    if not scale:
        raise ValueError("余弦检索无法使用全零向量。")
    # Unit vectors preserve cosine distance and avoid overflow/underflow in float32 norms.
    scaled = [v / scale for v in vector]
    norm = math.sqrt(sum(v * v for v in scaled))
    return "[" + ",".join(str(v / norm) for v in scaled) + "]"


def _connection_target(target):
    # libpq gives PGHOSTADDR precedence over a hostname. Pin all routes to the selected
    # host while retaining the hostname itself for TLS verification and .pgpass matching.
    url = urlsplit(target.base_url)
    host = unquote(url.hostname)
    port = url.port or 5432
    try:
        resolved = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise ValueError("无法解析 PostgreSQL 主机名，请核对连接地址。") from None
    addresses = dict.fromkeys(info[4][0] for info in resolved)
    return {
        "host": ",".join([host] * len(addresses)), "hostaddr": ",".join(addresses), "port": port,
        "dbname": unquote(url.path[1:]), "user": unquote(url.username),
        "sslmode": parse_qs(url.query).get("sslmode", ["prefer"])[0],
        "password": target.api_key or None,
    }


def _search_statement(dimensions: int):
    from psycopg import sql

    if type(dimensions) is not int or not 1 <= dimensions <= 16_000:
        raise ValueError("pgvector 向量维度须在 1 至 16,000 之间。")
    # pgvector HNSW can use a per-collection expression index with this exact ORDER BY.
    return sql.SQL("""
        SELECT chunk_id, document_id, document_name, content,
               embedding::vector({n}) <=> %s::vector AS distance
        FROM kb_builder.chunks WHERE collection = %s ORDER BY distance LIMIT %s
    """).format(n=sql.Literal(dimensions))


class PgVectorStore:
    def __init__(self, target: KnowledgeAPIConfig):
        validate_vector_url(target.base_url, postgres=True)
        self.target = target
        self._connection = None

    def close(self):
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    @contextmanager
    def _transaction(self, *, readonly=False):
        import psycopg
        from psycopg import sql

        try:
            if self._connection is None or self._connection.closed:
                self._connection = psycopg.connect(
                    **_connection_target(self.target), autocommit=True,
                    connect_timeout=10, application_name="KB Builder",
                )
            with self._connection.transaction(), self._connection.cursor() as cursor:
                if readonly:
                    cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute("SET LOCAL search_path = pg_catalog")
                cursor.execute("SET LOCAL lock_timeout = '30s'")
                cursor.execute(
                    "SELECT n.nspname FROM pg_catalog.pg_extension e "
                    "JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'"
                )
                extension = cursor.fetchone()
                if not extension:
                    raise ValueError("目标数据库未启用 pgvector，请数据库管理员执行 CREATE EXTENSION vector。")
                cursor.execute(sql.SQL("SET LOCAL search_path = pg_catalog, {}").format(sql.Identifier(extension[0])))
                yield cursor
        except psycopg.Error as exc:
            # Remote diagnostics can contain connection strings, bound source text, or vector data.
            code = exc.sqlstate
            if not code or code.startswith(("08", "28")):
                reason = "连接失败，请核对服务地址、SSL 设置和数据库账户密码"
            elif code == "42501":
                reason = "权限不足，请检查数据库、kb_builder 模式和数据表的访问权限"
            elif code in {"40001", "40P01", "55P03", "57014"}:
                reason = "数据库暂时繁忙或查询超时，可重试此批次"
            elif code == "23505":
                reason = "片段标识或序号重复，整份文档未写入"
            else:
                reason = "操作失败，请检查 pgvector 和 kb_builder 表结构"
            raise RuntimeError(f"PostgreSQL {reason}" + (f"（SQLSTATE {code}）" if code else "")) from None

    @staticmethod
    def _tables_exist(cursor):
        cursor.execute("SELECT to_regclass('kb_builder.collections') IS NOT NULL "
                       "AND to_regclass('kb_builder.chunks') IS NOT NULL")
        return cursor.fetchone()[0]

    def _prepare(self, cursor):
        if self._tables_exist(cursor):
            return
        # Concurrent first imports must not race inside CREATE TABLE IF NOT EXISTS.
        cursor.execute("SELECT pg_advisory_xact_lock(827364312001)")
        if self._tables_exist(cursor):
            return
        cursor.execute("CREATE SCHEMA IF NOT EXISTS kb_builder")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS kb_builder.collections (
                name text PRIMARY KEY,
                dimensions integer NOT NULL CHECK (dimensions BETWEEN 1 AND 16000),
                model_key text NOT NULL,
                UNIQUE (name, dimensions)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS kb_builder.chunks (
                collection text NOT NULL,
                document_id uuid NOT NULL,
                document_name text NOT NULL,
                chunk_id uuid NOT NULL,
                ordinal integer NOT NULL CHECK (ordinal >= 0),
                content text NOT NULL,
                embedding vector NOT NULL,
                dimensions integer NOT NULL CHECK (dimensions = vector_dims(embedding)),
                PRIMARY KEY (collection, document_id, ordinal),
                UNIQUE (collection, chunk_id),
                FOREIGN KEY (collection, dimensions) REFERENCES kb_builder.collections(name, dimensions)
            )
        """)

    @staticmethod
    def _collection(cursor, dataset_id):
        cursor.execute("SELECT dimensions, model_key FROM kb_builder.collections WHERE name = %s", (dataset_id,))
        return cursor.fetchone()

    @staticmethod
    def _check(collection, dimensions, model_key):
        if collection is None:
            raise ValueError("尚未创建此集合，请先导入一份资料。")
        if tuple(collection) != (dimensions, model_key):
            raise ValueError("此集合的向量维度或嵌入模型与当前配置不一致，请选择原模型或新的集合。")

    def probe(self) -> str:
        with self._transaction(readonly=True) as cursor:
            exists = self._tables_exist(cursor) and self._collection(cursor, self.target.dataset_id)
            if exists:
                cursor.execute("SELECT 1 FROM kb_builder.chunks WHERE collection = %s LIMIT 1", (self.target.dataset_id,))
        if exists:
            return f"已连接 PostgreSQL，集合可读取（{exists[0]} 维）。写入权限在正式入库时验证。"
        return "已连接 PostgreSQL，pgvector 可用。集合将在首次入库时创建，届时验证建表和写入权限。"

    def reusable_chunks(self, dataset_id, document_id, passages, model_key, max_values):
        """Read only requested texts from this logical document and embedding space."""
        from .vector_ingestion import valid_vector

        with self._transaction(readonly=True) as cursor:
            if not self._tables_exist(cursor):
                return {}
            info = self._collection(cursor, dataset_id)
            if info is None:
                return {}
            dimensions, _ = info
            self._check(info, dimensions, model_key)
            if len(passages) * dimensions > max_values:
                raise ValueError("文档分段数与模型维度的乘积超过入库上限，请拆分文件后再试。")
            unique = set(passages)
            # Stream a bounded group at a time, even when the model has thousands of dimensions.
            with self._connection.cursor(name="kb_read_embeddings") as reader:
                reader.itersize = max(1, min(64, 65_536 // dimensions))
                reader.execute("""
                    SELECT DISTINCT ON (c.content) c.content, c.embedding::real[]
                    FROM kb_builder.chunks c
                    JOIN kb_builder.collections s ON s.name = c.collection AND s.dimensions = c.dimensions
                    WHERE c.collection = %s AND c.document_id = %s AND s.model_key = %s
                      AND c.dimensions = %s AND c.content = ANY(%s)
                    ORDER BY c.content, c.ordinal
                """, (dataset_id, UUID(document_id), model_key, dimensions, list(unique)))
                return {content: vector for content, vector in reader if content in unique and valid_vector(vector, dimensions)}

    def replace(self, dataset_id: str, document_id: str, document_name: str,
                chunks: list[VectorChunk], model_key: str) -> None:
        if not chunks:
            raise ValueError("没有可写入的文档片段。")
        doc = UUID(document_id)
        dimensions = len(chunks[0].vector)
        if not 1 <= dimensions <= 16_000:
            raise ValueError("pgvector 向量维度须在 1 至 16,000 之间。")
        if any(len(chunk.vector) != dimensions for chunk in chunks):
            raise ValueError("同一文档的嵌入向量维度不一致。")
        with self._transaction() as cursor:
            self._prepare(cursor)
            cursor.execute(
                "INSERT INTO kb_builder.collections (name, dimensions, model_key) VALUES (%s, %s, %s) "
                "ON CONFLICT (name) DO NOTHING", (dataset_id, dimensions, model_key),
            )
            self._check(self._collection(cursor, dataset_id), dimensions, model_key)
            # Two document replacements must not interleave DELETE/INSERT; unrelated documents can proceed.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{dataset_id}:{doc}",))
            cursor.execute("DELETE FROM kb_builder.chunks WHERE collection = %s AND document_id = %s", (dataset_id, doc))
            cursor.executemany(
                "INSERT INTO kb_builder.chunks (collection, document_id, document_name, chunk_id, ordinal, "
                "content, embedding, dimensions) VALUES (%s, %s, %s, %s, %s, %s, %s::vector, %s)",
                ((dataset_id, doc, document_name, UUID(chunk.chunk_id), chunk.ordinal, chunk.content,
                  _vector_literal(chunk.vector), dimensions) for chunk in chunks),
            )

    def search(self, dataset_id: str, vector: list[float], top_k: int, model_key: str) -> list[dict]:
        if type(top_k) is not int or not 1 <= top_k <= 100:
            raise ValueError("返回片段数须在 1 至 100 之间。")
        query = _vector_literal(vector)
        with self._transaction(readonly=True) as cursor:
            info = self._collection(cursor, dataset_id) if self._tables_exist(cursor) else None
            self._check(info, len(vector), model_key)
            # Plan with the bound collection value, so a partial index remains usable on repeated queries.
            cursor.execute(_search_statement(len(vector)), (query, dataset_id, top_k), prepare=False)
            return [{"chunk_id": str(chunk), "document_id": str(doc), "document_name": name,
                     "content": content, "score": 1.0 - distance}
                    for chunk, doc, name, content, distance in cursor.fetchall()]
