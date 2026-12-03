"""Qdrant storage for KB Builder's versioned document passages."""

from __future__ import annotations

import hashlib
import json
import logging
from base64 import urlsafe_b64encode
from typing import TYPE_CHECKING
from urllib.parse import quote
from uuid import UUID, uuid4, uuid5

import requests

from .config import KnowledgeAPIConfig, validate_vector_url
from .http_auth import explicit_headers
from .providers import ProviderError

if TYPE_CHECKING:
    from .vector_ingestion import VectorChunk


def _vector_name(model_key: str) -> str:
    """Keep 128 fingerprint bits in a compact, filesystem-safe Qdrant vector name."""
    return "kb_" + urlsafe_b64encode(bytes.fromhex(model_key[:32])).decode("ascii").rstrip("=")


class QdrantStore:
    """Publish a document only when every passage of its new revision is present."""

    def __init__(self, target: KnowledgeAPIConfig):
        validate_vector_url(target.base_url)
        self.target = target
        self.session = requests.Session()
        self.session.auth = explicit_headers
        if target.api_key:
            self.session.headers["api-key"] = target.api_key

    def close(self) -> None:
        self.session.close()

    def _call(self, method, route, *, body=None, allow=(), max_bytes=None):
        try:
            response = self.session.request(method, self.target.base_url.rstrip("/") + route,
                                            json=body, allow_redirects=False, timeout=(5, 60), stream=max_bytes is not None)
            with response:
                if response.status_code in allow:
                    return None
                if not 200 <= response.status_code < 300:
                    hint = "，请核对密钥和集合权限" if response.status_code in (401, 403) else ""
                    raise ProviderError(f"Qdrant 返回 HTTP {response.status_code}{hint}。")
                if max_bytes is None:
                    data = response.json()
                else:
                    content = bytearray()
                    for block in response.iter_content(64 * 1024):
                        content.extend(block)
                        if len(content) > max_bytes:
                            raise ProviderError("Qdrant 返回的片段数据超过读取上限。")
                    data = json.loads(content)
                if not isinstance(data, dict) or data.get("status") != "ok" or "result" not in data:
                    raise ProviderError("Qdrant 响应格式异常，请核对服务地址。")
                return data["result"]
        except requests.RequestException:
            raise ProviderError("Qdrant 请求失败，请检查连接、端口与证书。") from None
        except (ValueError, RecursionError):
            raise ProviderError("Qdrant 响应无法读取，请核对服务地址。") from None

    @staticmethod
    def _route(dataset: str) -> str:
        return "/collections/" + quote(dataset, safe="")

    def probe(self) -> str:
        result = self._call("GET", self._route(self.target.dataset_id), allow=(404,))
        if result is None:
            if not isinstance(self._call("GET", "/collections").get("collections"), list):
                raise ProviderError("未能确认 Qdrant 服务。")
            return "已连接 Qdrant，首次入库时会创建目标集合。"
        if "config" not in result:
            raise ProviderError("未能读取 Qdrant 集合配置。")
        return "已读取 Qdrant 集合，入库和试查时将核对嵌入模型及维度。"

    def _collection(self, route, name, dimension, *, create):
        info = self._call("GET", route, allow=(404,))
        if info is None:
            if not create:
                raise ProviderError("Qdrant 集合尚未创建，请先运行一次入库。")
            self._call("PUT", route, body={"vectors": {name: {"size": dimension, "distance": "Cosine"}}},
                       allow=(409,))
            info = self._call("GET", route)
        if self._dimension(info, name) != dimension:
            raise ProviderError("集合与当前嵌入配置不匹配，请使用原模型与地址，或填写新的集合名。")

    @staticmethod
    def _dimension(info, name):
        vectors = info.get("config", {}).get("params", {}).get("vectors", {})
        spec = vectors.get(name, {}) if isinstance(vectors, dict) else {}
        size = spec.get("size")
        if type(size) is not int or not 1 <= size <= 16_000 or spec.get("distance") != "Cosine":
            raise ProviderError("集合与当前嵌入配置不匹配，请使用原模型与地址，或填写新的集合名。")
        return size

    def _manifests(self, route, document_ids):
        rows = self._call("POST", route + "/points", body={"ids": list(document_ids),
                          "with_payload": ["revision", "count"], "with_vector": False})
        return {row["id"]: row.get("payload") or {} for row in rows}

    def reusable_chunks(self, dataset_id, document_id, passages, model_key, max_values):
        """Fetch candidate vectors only from the revision currently named in the document manifest."""
        from .vector_ingestion import valid_vector

        route, name = self._route(dataset_id), _vector_name(model_key)
        info = self._call("GET", route, allow=(404,))
        if info is None:
            return {}
        dimension = self._dimension(info, name)
        if dimension * len(passages) > max_values:
            raise ProviderError("文档分段数与模型维度的乘积超过入库上限，请拆分文件后再试。")
        rows = self._call("POST", route + "/points", body={"ids": [document_id], "with_vector": False,
                          "with_payload": ["revision", "count", "model_key", "passage_digests"]}, max_bytes=2 * 1024**2)
        if not rows:
            return {}
        manifest = rows[0].get("payload")
        if not isinstance(manifest, dict) or rows[0].get("id") != document_id:
            raise ProviderError("Qdrant 文档版本记录无效。")
        if manifest.get("model_key", model_key) != model_key:
            raise ProviderError("目标文档的嵌入配置不匹配，请核对集合与模型。")
        try:
            revision = UUID(str(manifest.get("revision")))
        except ValueError:
            raise ProviderError("Qdrant 文档版本标识无效。") from None
        count = manifest.get("count")
        if type(count) is not int or count < 1 or count * dimension > max_values:
            raise ProviderError("Qdrant 文档版本记录无效或超出读取上限。")
        wanted = set(passages)
        digests = manifest.get("passage_digests")
        expected_text = {}
        if digests is None:
            # Older versions only stored the count. Their point IDs are still derivable by ordinal.
            positions = range(count)
        else:
            if not isinstance(digests, list) or len(digests) != count or not all(isinstance(d, str) for d in digests):
                return {}
            by_digest = {hashlib.sha256(text.encode()).hexdigest(): text for text in wanted}
            expected_text = {i: by_digest[digest] for i, digest in enumerate(digests) if digest in by_digest}
            positions = list(expected_text)
        cached = {}
        batch = max(1, min(64, 65_536 // dimension))
        for start in range(0, len(positions), batch):
            ids = {str(uuid5(revision, str(i))): expected_text.get(i) for i in positions[start:start + batch]}
            rows = self._call("POST", route + "/points", body={"ids": list(ids), "with_vector": [name],
                              "with_payload": ["document_id", "revision", "content"]}, max_bytes=8 * 1024**2)
            for row in rows:
                payload = row.get("payload") or {}
                content = payload.get("content")
                named_vectors = row.get("vector") or {}
                vector = named_vectors.get(name) if isinstance(named_vectors, dict) else None
                point_id = row.get("id")
                if (point_id in ids and payload.get("document_id") == document_id and isinstance(content, str)
                        and payload.get("revision") == str(revision) and content in wanted
                        and (digests is None or content == ids[point_id])
                        and valid_vector(vector, dimension)):
                    cached[content] = vector
            if len(cached) == len(wanted):
                break
        return cached

    def _retire(self, route, revision, count):
        # Revision UUIDs are never reused, including when A is re-imported after B.
        revision_id = UUID(revision)
        for start in range(0, count, 128):
            ids = [str(uuid5(revision_id, str(i))) for i in range(start, min(start + 128, count))]
            self._call("POST", route + "/points/delete?wait=true", body={"points": ids})

    def replace(self, dataset_id: str, document_id: str, document_name: str,
                chunks: list[VectorChunk], model_key: str) -> None:
        if not chunks:
            raise ProviderError("没有可写入的文档片段。")
        route, name = self._route(dataset_id), _vector_name(model_key)
        self._collection(route, name, len(chunks[0].vector), create=True)
        old = self._manifests(route, [document_id]).get(document_id)
        revision = uuid4()
        # Stage vectors without disturbing the published document. The manifest
        # below is a single atomic point update and carries no searchable vector.
        upsert = route + "/points?wait=true&ordering=strong"
        written = 0
        try:
            for start in range(0, len(chunks), 32):
                points = []
                for i, chunk in enumerate(chunks[start:start + 32], start):
                    points.append({"id": str(uuid5(revision, str(i))), "vector": {name: chunk.vector},
                                   "payload": {"document_id": document_id, "document_name": document_name,
                                               "revision": str(revision), "chunk_id": chunk.chunk_id,
                                               "content": chunk.content}})
                written = start + len(points)
                self._call("PUT", upsert, body={"points": points})
        except ProviderError:
            self._cleanup(route, str(revision), written)
            raise
        self._call("PUT", upsert, body={"points": [{"id": document_id, "vector": {},
                   "payload": {"revision": str(revision), "count": len(chunks), "model_key": model_key,
                               "passage_digests": [hashlib.sha256(c.content.encode()).hexdigest() for c in chunks]}}]})
        if old:
            self._cleanup(route, old["revision"], old["count"])

    def _cleanup(self, route, revision, count):
        try:
            self._retire(route, revision, count)
        except ProviderError:
            # These points are already invisible to retrieval. Reporting a failed
            # ingestion after publication would misrepresent the remote state.
            logging.getLogger(__name__).warning("Qdrant 暂未清理失去引用的旧片段，当前检索不再显示它们。")

    def search(self, dataset_id: str, vector: list[float], top_k: int, model_key: str) -> list[dict]:
        if type(top_k) is not int or not 1 <= top_k <= 100:
            raise ProviderError("返回片段数须在 1 至 100 之间。")
        route, name = self._route(dataset_id), _vector_name(model_key)
        self._collection(route, name, len(vector), create=False)
        hits, seen = [], []
        page_size = max(16, top_k)
        while len(hits) < top_k:
            query = {"query": vector, "using": name, "limit": page_size, "with_payload": True}
            if seen:
                # Ties have no stable offset order in Qdrant. Exclude actual point
                # IDs when an unpublished revision made a second page necessary.
                query["filter"] = {"must_not": [{"has_id": seen}]}
            result = self._call("POST", route + "/points/query", body=query)
            page = result["points"]
            if not page:
                break
            manifests = self._manifests(route, {p["payload"]["document_id"] for p in page})
            for point in page:
                payload = point["payload"]
                active = manifests.get(payload["document_id"], {})
                if active.get("revision") == payload["revision"]:
                    hits.append({k: payload[k] for k in ("document_id", "document_name", "chunk_id", "content")})
                    hits[-1]["score"] = point["score"]
            if len(page) < page_size:
                break
            seen.extend(point["id"] for point in page)
        return hits[:top_k]
