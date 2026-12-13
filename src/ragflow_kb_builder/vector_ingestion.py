"""Synchronous document ingestion and semantic retrieval for direct vector stores."""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from pathlib import Path

import requests

from .config import EmbeddingConfig, KnowledgeAPIConfig, validate_vector_url
from .http_auth import explicit_headers
from .providers import ProviderError
from .utils import ProcessedItem
from .vector_text import prepared_text, split_text


BATCH_SIZE = 16
MAX_VECTOR_VALUES = 4_000_000
MAX_RESPONSE = 16 * 1024 * 1024


@dataclass(frozen=True)
class VectorChunk:
    chunk_id: str
    ordinal: int
    content: str
    vector: list[float]


def valid_vector(values, dimensions=None):
    return (isinstance(values, list) and 1 <= len(values) <= 16_000 and
            (dimensions is None or len(values) == dimensions) and
            all(type(v) in (int, float) and -3.4e38 <= v <= 3.4e38 for v in values) and any(values))


class EmbeddingClient:
    def __init__(self, config: EmbeddingConfig):
        validate_vector_url(config.base_url)
        self.endpoint = config.base_url.rstrip("/")
        if not self.endpoint.endswith("/embeddings"):
            self.endpoint += "/embeddings"
        self.model = config.model.strip()
        if not self.model:
            raise ProviderError("请填写嵌入模型名称。")
        if config.api_key and any(not 33 <= ord(char) <= 126 for char in config.api_key):
            raise ProviderError("嵌入 API Key 含空格或非 ASCII 字符，请核对后重新输入。")
        self.model_key = hashlib.sha256(json.dumps([self.endpoint, self.model], ensure_ascii=False).encode()).hexdigest()
        self.session = requests.Session()
        self.session.auth = explicit_headers
        if config.api_key:
            self.session.headers["Authorization"] = "Bearer " + config.api_key

    def embed(self, texts: list[str]) -> list[list[float]]:
        try:
            with self.session.post(self.endpoint, json={"model": self.model, "input": texts, "encoding_format": "float"},
                                   allow_redirects=False, timeout=(10, 120), stream=True) as response:
                if not 200 <= response.status_code < 300:
                    raise ProviderError(f"嵌入服务 HTTP {response.status_code}，请检查模型、地址、额度及密钥。")
                payload = bytearray()
                for block in response.iter_content(64 * 1024):
                    payload.extend(block)
                    if len(payload) > MAX_RESPONSE:
                        raise ProviderError("嵌入响应超出 16 MiB，请检查服务及向量维度。")
        except requests.RequestException as exc:
            raise ProviderError(f"嵌入服务请求失败（{type(exc).__name__}），请检查网络和配置。") from None
        try:
            response = json.loads(payload)
        except (ValueError, RecursionError):
            raise ProviderError("嵌入服务未返回有效 JSON。") from None
        rows = response.get("data") if isinstance(response, dict) else None
        if not isinstance(rows, list) or len(rows) != len(texts):
            raise ProviderError("嵌入响应数量与提交的文本数量不一致。")
        vectors = {}
        dimension = None
        for row in rows:
            idx = row.get("index") if isinstance(row, dict) else None
            if type(idx) is not int or not 0 <= idx < len(rows) or idx in vectors:
                raise ProviderError("嵌入响应的 index 缺失、重复或越界。")
            vector = row.get("embedding")
            if not valid_vector(vector, dimension):
                raise ProviderError("嵌入响应应为相同维度且非零的有限数值向量。")
            vectors[idx] = [float(v) for v in vector]
            dimension = len(vector)
        return [vectors[i] for i in range(len(rows))]

    def close(self):
        self.session.close()


def create_store(provider: str, target: KnowledgeAPIConfig):
    if provider == "qdrant":
        from .qdrant_store import QdrantStore
        return QdrantStore(target)
    if provider == "pgvector":
        from .pgvector_store import PgVectorStore
        return PgVectorStore(target)
    if provider in {"elasticsearch", "opensearch"}:
        from .search_store import SearchStore
        return SearchStore(target, provider)
    if provider == "chroma":
        from .chroma_store import ChromaStore
        return ChromaStore(target)
    if provider == "milvus":
        from .milvus_store import MilvusStore
        return MilvusStore(target)
    raise ProviderError("请选择支持的向量存储服务。")


class VectorProvider:
    def __init__(self, provider: str, target: KnowledgeAPIConfig, embedding: EmbeddingConfig, logger: logging.Logger):
        self.embedding = EmbeddingClient(embedding)
        try:
            self.store = create_store(provider, target)
        except Exception:
            self.embedding.close()
            raise

    def close(self):
        try:
            self.store.close()
        finally:
            self.embedding.close()

    def upload_item(self, item: ProcessedItem, dataset_id: str, *, rebuild: bool = False) -> dict:
        path = Path(item.processed_path)
        source = item.meta_fields.get("original_path") or path.name
        identity = json.dumps([dataset_id, str(source).replace("\\", "/"), item.sheet_name], ensure_ascii=False)
        document = uuid.uuid5(uuid.NAMESPACE_URL, "kb-builder:document:" + identity)
        passages = list(split_text(prepared_text(path)))
        cached = {} if rebuild else self.store.reusable_chunks(
            dataset_id, str(document), passages, self.embedding.model_key, MAX_VECTOR_VALUES)
        missing = [i for i, passage in enumerate(passages) if passage not in cached]
        vectors_by_index = [cached.get(passage) for passage in passages]
        dimension = len(next(iter(cached.values()))) if cached else None
        for start in range(0, len(missing), BATCH_SIZE):
            positions = missing[start:start + BATCH_SIZE]
            vectors = self.embedding.embed([passages[i] for i in positions])
            size = len(vectors[0])
            if dimension is None:
                dimension = size
                if dimension * len(passages) > MAX_VECTOR_VALUES:
                    raise ProviderError("文档分段数与模型维度的乘积超过 400 万，请拆分文件后再试。")
            elif size != dimension:
                raise ProviderError("同一模型在不同批次返回了不同维度的向量。")
            for i, vector in zip(positions, vectors):
                vectors_by_index[i] = vector
        chunks = [VectorChunk(str(uuid.uuid5(document, f"{i}:{content}")), i, content, vectors_by_index[i])
                  for i, content in enumerate(passages)]
        # Only a fully extracted and embedded document reaches the replacement boundary.
        self.store.replace(dataset_id, str(document), path.name, chunks, self.embedding.model_key)
        return {"document_id": str(document), "chunk_count": len(chunks),
                "embedded_chunk_count": len(missing), "reused_chunk_count": len(passages) - len(missing)}

    def retrieve(self, dataset_id: str, question: str, top_k: int) -> list[dict]:
        if not question.strip() or type(top_k) is not int or top_k < 1:
            raise ProviderError("检索需要非空问题与正整数返回条数。")
        vector, = self.embedding.embed([question.strip()])
        return self.store.search(dataset_id, vector, top_k, self.embedding.model_key)
