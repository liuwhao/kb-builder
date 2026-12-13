"""File ingestion adapters for document-oriented knowledge base APIs."""

from __future__ import annotations

import json
import logging
import mimetypes
import time
from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import requests

from .config import AppConfig, KnowledgeAPIConfig, UploadConfig, VECTOR_PROVIDERS
from .http_auth import explicit_headers

if TYPE_CHECKING:
    from .vector_ingestion import VectorProvider


class ProviderError(RuntimeError):
    """A request failed or the API response could not be interpreted."""


class UploadOutcomeUnknown(ProviderError):
    """A write may have reached the server without yielding a usable receipt."""


class IndexingFailed(ProviderError):
    """The remote document reached an unsuccessful terminal state."""


class IndexingTimeout(ProviderError, TimeoutError):
    """Polling elapsed before the remote document reached a terminal state."""


class _TemporaryReadError(ProviderError):
    """A status read can be retried without repeating a write."""


Ticket = dict[str, str]


def _hits(payload: dict[str, Any], key: str, limit: int) -> list[dict[str, Any]]:
    rows = payload.get(key)
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ProviderError(f"检索响应缺少有效的 {key} 列表，请检查接口版本")
    return rows[:limit]


def _evidence(
    content: Any, score: Any, document_id: Any, document_name: Any, chunk_id: Any,
) -> dict[str, Any]:
    if not isinstance(content, str) or not isinstance(document_id, str) or not document_id:
        raise ProviderError("检索响应缺少分块内容或来源文档 ID")
    return {"content": content, "score": score, "document_id": document_id,
            "document_name": document_name, "chunk_id": chunk_id}


class DocumentProvider(ABC):
    label: str
    in_progress: frozenset[str]
    failed: frozenset[str]

    def __init__(self, config: AppConfig | KnowledgeAPIConfig, logger: logging.Logger) -> None:
        if isinstance(config, KnowledgeAPIConfig):
            target, upload = config, UploadConfig()
        else:
            target, upload = getattr(config, config.provider), config.upload
        self.base_url = target.base_url.rstrip("/")
        self.api_key = target.api_key
        self.interval = upload.poll_interval_seconds
        self.wait_seconds = upload.max_wait_minutes * 60
        self.logger = logger
        self.session = requests.Session()
        self.session.auth = explicit_headers

    def close(self) -> None:
        self.session.close()

    @abstractmethod
    def upload(self, path: Path, dataset_id: str) -> Ticket:
        """Submit once and return the identifiers required to resume polling."""

    @abstractmethod
    def _status(self, ticket: Ticket, dataset_id: str, timeout: float) -> tuple[str, str]:
        """Return the server's current state and any accompanying error text."""

    @abstractmethod
    def retrieve(self, dataset_id: str, question: str, top_k: int) -> list[dict[str, Any]]:
        """Query one target knowledge base and return ranked, attributable passages."""

    def _clean(self, value: Any) -> str:
        if not isinstance(value, str):
            return ""
        return " ".join(value.replace(self.api_key, "[redacted]").split())[:400]

    def _request(
        self, method: str, route: str, *, timeout: float = 120, **kwargs: Any
    ) -> dict[str, Any]:
        writing = "files" in kwargs
        ambiguous = UploadOutcomeUnknown if writing else ProviderError
        try:
            response = self.session.request(
                method, f"{self.base_url}/{route}", timeout=timeout,
                allow_redirects=False, **kwargs,
            )
        except requests.RequestException as exc:
            error = UploadOutcomeUnknown if writing else _TemporaryReadError
            raise error(f"{self.label} {method} 网络请求失败 ({type(exc).__name__})") from None

        code = response.status_code
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if not 200 <= code < 300:
            message = ""
            if isinstance(payload, dict):
                detail = payload.get("error")
                if isinstance(detail, dict):
                    detail = detail.get("message")
                message = self._clean(payload.get("message") or detail)
            if code in (401, 403):
                message = f"请检查知识库 API Key、目标库权限与配额。 {message}"
            elif 300 <= code < 400:
                message = "请配置最终 API 地址，检查 HTTPS 和反向代理路径。"
            elif code == 409:
                message = f"目标库可能已有同名或重复文件，请核对远端记录。 {message}"
            error: type[ProviderError] = ProviderError
            if code >= 500 or code == 408:
                error = UploadOutcomeUnknown if writing else _TemporaryReadError
            elif not writing and code == 429:
                error = _TemporaryReadError
            raise error(f"{self.label} {method} HTTP {code} {message}".strip())
        if not isinstance(payload, dict):
            raise ambiguous(f"{self.label} 返回了非 JSON 对象，请检查 API 地址及版本")
        if payload.get("success") is False:
            raise ProviderError(f"{self.label} 拒绝请求。{self._clean(payload.get('message'))}")
        return payload

    def _post_file(self, route: str, path: Path, **kwargs: Any) -> dict[str, Any]:
        mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with path.open("rb") as stream:
            return self._request("POST", route, files={"file": (path.name, stream, mime)}, **kwargs)

    def wait(self, ticket: Ticket, dataset_id: str) -> None:
        for _, error in self.wait_many([ticket], dataset_id):
            if error is not None:
                raise error

    def wait_many(self, tickets: list[Ticket], dataset_id: str) -> Iterator[tuple[int, ProviderError | None]]:
        """Round-robin all receipts against one deadline, yielding terminal outcomes."""
        deadline = time.monotonic() + self.wait_seconds
        pending = list(range(len(tickets)))
        failures = [0] * len(tickets)
        while pending:
            retry = []
            for index in pending:
                document_id = tickets[index]["document_id"]
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    yield index, IndexingTimeout(f"{self.label} 等待文档 {document_id} 超时，远端任务可能仍在运行")
                    continue
                try:
                    state, detail = self._status(tickets[index], dataset_id, min(remaining, 30))
                    failures[index] = 0
                    if state == "completed":
                        yield index, None
                        continue
                    if state in self.failed:
                        raise IndexingFailed(f"{self.label} {document_id} {state} {self._clean(detail)}".strip())
                    if state not in self.in_progress:
                        raise ProviderError(f"{self.label} {document_id} 返回未知状态 {self._clean(state)!r}")
                except _TemporaryReadError as exc:
                    failures[index] += 1
                    if failures[index] >= 3:
                        yield index, exc
                        continue
                    self.logger.warning("%s；将重新查询文档 %s", exc, document_id)
                except ProviderError as exc:
                    yield index, exc
                    continue
                retry.append(index)
            pending = retry
            if pending:
                time.sleep(min(self.interval, max(0, deadline - time.monotonic())))


class DifyProvider(DocumentProvider):
    label = "Dify"
    in_progress = frozenset({"waiting", "parsing", "cleaning", "splitting", "indexing"})
    failed = frozenset({"error", "failed"})

    def __init__(self, config: AppConfig | KnowledgeAPIConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        self.session.headers["Authorization"] = f"Bearer {self.api_key}"

    def upload(self, path: Path, dataset_id: str) -> Ticket:
        route = f"datasets/{quote(dataset_id, safe='')}/document/create-by-file"
        settings = {"indexing_technique": "high_quality", "process_rule": {"mode": "automatic"}}
        payload = self._post_file(route, path, data={"data": json.dumps(settings)})
        document = payload.get("document")
        doc_id = document.get("id") if isinstance(document, dict) else None
        batch = payload.get("batch")
        if not isinstance(doc_id, str) or not doc_id or not isinstance(batch, str) or not batch:
            raise UploadOutcomeUnknown("Dify 上传回执缺少 document.id 或 batch，请核对服务端记录")
        return {"document_id": doc_id, "batch": batch}

    def _status(self, ticket: Ticket, dataset_id: str, timeout: float) -> tuple[str, str]:
        route = f"datasets/{quote(dataset_id, safe='')}/documents/{quote(ticket['batch'], safe='')}/indexing-status"
        rows = self._request("GET", route, timeout=timeout).get("data")
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and row.get("id") == ticket["document_id"]:
                    status = row.get("indexing_status")
                    if status == "paused" or (row.get("paused_at") and status not in {"completed", "error"}):
                        raise ProviderError(f"Dify 文档 {ticket['document_id']} 已暂停，请在知识库中恢复索引")
                    return str(status), row.get("error") or ""
        raise ProviderError(f"Dify 批次 {ticket['batch']} 的响应中缺少文档 {ticket['document_id']}")

    def retrieve(self, dataset_id: str, question: str, top_k: int) -> list[dict[str, Any]]:
        # Omit retrieval_model to use the KB's deployed retrieval and reranking settings.
        payload = self._request("POST", f"datasets/{quote(dataset_id, safe='')}/retrieve", json={"query": question})
        results = []
        for row in _hits(payload, "records", top_k):
            segment = row.get("segment")
            if not isinstance(segment, dict):
                raise ProviderError("Dify 检索响应缺少 segment")
            document = segment.get("document") or {}
            if not isinstance(document, dict):
                raise ProviderError("Dify 检索响应的 document 格式异常")
            results.append(_evidence(segment.get("content"), row.get("score"),
                                     segment.get("document_id") or document.get("id"),
                                     document.get("name"), segment.get("id")))
        return results


class WeKnoraProvider(DocumentProvider):
    label = "WeKnora"
    in_progress = frozenset({"pending", "processing", "finalizing"})
    failed = frozenset({"failed", "cancelled", "deleting"})

    def __init__(self, config: AppConfig | KnowledgeAPIConfig, logger: logging.Logger) -> None:
        super().__init__(config, logger)
        self.session.headers["X-API-Key"] = self.api_key

    def upload(self, path: Path, dataset_id: str) -> Ticket:
        route = f"api/v1/knowledge-bases/{quote(dataset_id, safe='')}/knowledge/file"
        document = self._post_file(route, path).get("data")
        doc_id = document.get("id") if isinstance(document, dict) else None
        if not isinstance(doc_id, str) or not doc_id:
            raise UploadOutcomeUnknown("WeKnora 上传回执缺少 data.id，请核对服务端记录")
        return {"document_id": doc_id}

    def _status(self, ticket: Ticket, dataset_id: str, timeout: float) -> tuple[str, str]:
        route = f"api/v1/knowledge/{quote(ticket['document_id'], safe='')}"
        row = self._request("GET", route, timeout=timeout).get("data")
        if not isinstance(row, dict) or row.get("id") != ticket["document_id"]:
            raise ProviderError(f"WeKnora 返回的文档与请求 ID {ticket['document_id']} 不匹配")
        if row.get("knowledge_base_id", dataset_id) != dataset_id:
            raise ProviderError("WeKnora 返回的文档不属于目标知识库")
        return str(row.get("parse_status")), row.get("error_message") or ""

    def retrieve(self, dataset_id: str, question: str, top_k: int) -> list[dict[str, Any]]:
        route = f"api/v1/knowledge-bases/{quote(dataset_id, safe='')}/hybrid-search"
        payload = self._request("POST", route, json={"query_text": question, "match_count": top_k})
        results = []
        for row in _hits(payload, "data", top_k):
            if row.get("knowledge_base_id", dataset_id) != dataset_id:
                raise ProviderError("WeKnora 检索响应包含来自其他知识库的分块")
            results.append(_evidence(row.get("content"), row.get("score"), row.get("knowledge_id"),
                                     row.get("knowledge_filename") or row.get("knowledge_title"), row.get("id")))
        return results


class FastGPTProvider(DocumentProvider):
    label = "FastGPT"
    in_progress = frozenset({"training"})
    failed = frozenset({"failed", "paused"})

    def __init__(self, config, logger):
        super().__init__(config, logger)
        self.session.headers["Authorization"] = f"Bearer {self.api_key}"

    @staticmethod
    def _data(payload, *, upload=False):
        if payload.get("code") != 200 or not isinstance(payload.get("data"), dict):
            error = UploadOutcomeUnknown if upload else ProviderError
            raise error("FastGPT 未确认操作，请核对系统 API 密钥、知识库权限与处理额度。")
        return payload["data"]

    def upload(self, path, dataset_id):
        settings = {"datasetId": dataset_id, "trainingType": "chunk"}
        payload = self._post_file("api/core/dataset/collection/create/localFile", path,
                                  data={"data": json.dumps(settings)})
        document = self._data(payload, upload=True).get("collectionId")
        if not isinstance(document, str) or not document:
            raise UploadOutcomeUnknown("FastGPT 未返回集合 ID，请先检查远端是否已收到文件。")
        return {"document_id": document}

    def _status(self, ticket, dataset_id, timeout):
        info = self._data(self._request("GET", "api/core/dataset/collection/detail",
                                       params={"id": ticket["document_id"]}, timeout=timeout))
        if info.get("_id") != ticket["document_id"] or info.get("datasetId") != dataset_id:
            raise ProviderError("FastGPT 返回的集合与目标知识库不匹配。")
        if info.get("pausedStatus"):
            return "paused", "知识库处理已暂停，请检查配额。"
        if info.get("hasError") or info.get("finalErrorAmount") or info.get("errorCount"):
            return "failed", "部分分块处理失败，请在 FastGPT 查看错误。"
        if type(info.get("trainingAmount")) is not int or type(info.get("indexAmount")) is not int:
            raise ProviderError("FastGPT 未提供有效的处理进度。")
        if info["trainingAmount"] or info.get("activeTrainingAmount"):
            return "training", ""
        if info["indexAmount"] <= 0:
            return "failed", "文档未生成可检索的索引。"
        return "completed", ""

    def retrieve(self, dataset_id, question, top_k):
        # FastGPT limits tokens, while the workbench requests a number of passages.
        data = self._data(self._request("POST", "api/core/dataset/searchTest", json={
            "datasetId": dataset_id, "text": question, "limit": min(20000, max(1500, 800 * top_k)),
        }))
        hits = []
        for row in _hits(data, "list", top_k):
            if row.get("datasetId", dataset_id) != dataset_id:
                raise ProviderError("FastGPT 返回的片段不属于目标知识库。")
            score = row.get("score")
            if isinstance(score, list):
                score = score[0].get("value") if score and isinstance(score[0], dict) else None
            content = "\n".join(part for part in (row.get("q"), row.get("a")) if isinstance(part, str) and part)
            if not content:
                raise ProviderError("FastGPT 返回的片段缺少正文。")
            hits.append(_evidence(content, score, row.get("collectionId"), row.get("sourceName"), row.get("_id")))
        return hits


DOCUMENT_PROVIDERS = {"dify": DifyProvider, "weknora": WeKnoraProvider, "fastgpt": FastGPTProvider}


def create_provider(config: AppConfig, logger: logging.Logger) -> DocumentProvider | VectorProvider:
    if config.provider in VECTOR_PROVIDERS:
        from .vector_ingestion import VectorProvider

        return VectorProvider(config.provider, getattr(config, config.provider), config.embedding, logger)
    try:
        factory = DOCUMENT_PROVIDERS[config.provider]
    except KeyError:
        raise ProviderError(f"不支持的文档 API 类型 {config.provider!r}") from None
    return factory(config, logger)
