"""HTTP client for RAGFlow dataset/document/chunk/retrieval APIs."""

from __future__ import annotations

import copy
import logging
import mimetypes
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import requests
from requests import Response
from requests.exceptions import RequestException

from .http_auth import explicit_headers

logger = logging.getLogger(__name__)
_RUN_STATES = {"0": "UNSTART", "1": "RUNNING", "2": "CANCEL", "3": "DONE", "4": "FAIL", "5": "SCHEDULE"}


class RAGFlowError(RuntimeError):
    """Non-critical RAGFlow API error."""


class RAGFlowCriticalError(RAGFlowError):
    """Critical error that should stop the build."""


class RAGFlowClient:
    """Small compatibility-focused RAGFlow HTTP API client."""

    def __init__(self, base_url: str, api_key: str, timeout_seconds: int = 60, *, api_version: str = "0.x") -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.api_version = api_version
        self._by_name: dict[str, dict[str, dict[str, Any]]] = {}
        self.timeout_seconds = timeout_seconds
        self.session = requests.Session()
        self.session.auth = explicit_headers
        self.session.headers.update({"Authorization": f"Bearer {api_key}"})

    def _url(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        timeout = kwargs.pop("timeout", self.timeout_seconds)
        try:
            response = self.session.request(method, self._url(path), timeout=timeout, allow_redirects=False, **kwargs)
        except RequestException as exc:
            raise RAGFlowCriticalError(f"Cannot connect to RAGFlow at {self.base_url} ({type(exc).__name__})") from None
        return self._parse_response(response)

    def _redact(self, value):
        if isinstance(value, str):
            return value.replace(self._api_key, "[redacted]") if self._api_key else value
        if isinstance(value, dict):
            return {key: self._redact(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self._redact(item) for item in value]
        return value

    def _parse_response(self, response: Response) -> Any:
        if response.is_redirect:
            raise RAGFlowCriticalError("RAGFlow redirected the request. Configure the final service URL.")
        if response.status_code in {401, 403}:
            raise RAGFlowCriticalError(
                f"RAGFlow authentication failed with HTTP {response.status_code}. Check RAGFLOW_API_KEY."
            )
        if response.status_code >= 400:
            raise RAGFlowError(f"RAGFlow API HTTP {response.status_code}: {self._redact(response.text)[:1000]}")

        if not response.text.strip():
            return {}
        try:
            payload = response.json()
        except ValueError as exc:
            raise RAGFlowError("Expected a JSON API response. Check the service URL.") from exc
        if self._api_key and self._api_key in response.text:
            payload = self._redact(payload)

        if isinstance(payload, dict) and "code" in payload:
            code = payload.get("code")
            if str(code) not in {"0", "200"}:
                message = payload.get("message") or payload.get("msg") or payload.get("error") or payload
                if str(code) in {"108", "109", "401", "403"}:
                    raise RAGFlowCriticalError(f"RAGFlow API permission/authentication error (code={code}): {message}")
                raise RAGFlowError(f"RAGFlow API error code={code}: {message}")
        if isinstance(payload, dict) and payload.get("success") is False:
            message = payload.get("message") or payload.get("msg") or payload
            raise RAGFlowError(f"RAGFlow API returned success=false: {message}")
        return payload

    @staticmethod
    def _data(payload: Any) -> Any:
        if isinstance(payload, dict):
            return payload.get("data", payload)
        return payload

    @classmethod
    def _extract_items(cls, payload: Any, candidate_keys: tuple[str, ...]) -> list[dict[str, Any]]:
        data = cls._data(payload)
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
        if isinstance(data, dict):
            for key in candidate_keys:
                value = data.get(key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]
                if isinstance(value, dict):
                    nested = cls._extract_items(value, candidate_keys)
                    if nested:
                        return nested
            for fallback_key in ("items", "rows", "list", "results", "docs", "documents", "datasets"):
                value = data.get(fallback_key)
                if isinstance(value, list):
                    return [item for item in value if isinstance(item, dict)]
            if data.get("id"):
                return [data]
        return []

    @staticmethod
    def _first_id(item: dict[str, Any]) -> str | None:
        value = item.get("id") or item.get("document_id") or item.get("dataset_id") or item.get("kb_id")
        return str(value) if value is not None else None

    @staticmethod
    def _chunk_count(dataset: dict[str, Any]) -> int:
        for key in ("chunk_count", "chunk_num", "chunks_count", "chunk_cnt"):
            value = dataset.get(key)
            if value is not None:
                try:
                    return int(value)
                except (TypeError, ValueError):
                    return 0
        return 0

    @staticmethod
    def _embedding_model(dataset: dict[str, Any]) -> str | None:
        for key in ("embedding_model", "embedding_model_name", "embd_id", "embd_model"):
            value = dataset.get(key)
            if value:
                return str(value)
        return None

    @staticmethod
    def _embedding_models_match(existing_model: str | None, configured_model: str) -> bool:
        """Return True when UI-style and API-style embedding names refer to the same model."""

        if not existing_model:
            return True
        existing = str(existing_model).strip()
        configured = str(configured_model).strip()
        if existing == configured:
            return True
        return ("@" not in existing or "@" not in configured) and existing.split("@", 1)[0] == configured.split("@", 1)[0]

    @staticmethod
    def _normalize_parser_config(parser_config: dict[str, Any] | None) -> dict[str, Any]:
        """Normalize parser_config values for stricter RAGFlow API versions."""

        normalized = copy.deepcopy(parser_config or {})
        layout_value = normalized.get("layout_recognize")
        if isinstance(layout_value, bool):
            if layout_value:
                normalized["layout_recognize"] = "DeepDOC"
            else:
                normalized.pop("layout_recognize", None)
        return normalized

    def health_check(self) -> None:
        """Verify RAGFlow connectivity and API-key validity by listing datasets."""

        try:
            self.list_datasets()
        except RAGFlowCriticalError:
            raise
        except Exception as exc:
            raise RAGFlowCriticalError(f"RAGFlow health check failed: {exc}") from exc

    def list_datasets(self, name: str | None = None) -> list[dict[str, Any]]:
        """Call GET /api/v1/datasets and optionally filter by dataset name."""

        params: dict[str, Any] = {"page": 1, "page_size": 100}
        if name:
            params["name"] = name
        payload = self._request("GET", "/api/v1/datasets", params=params)
        datasets = self._extract_items(payload, ("datasets", "items", "rows", "list"))
        if name:
            datasets = [dataset for dataset in datasets if dataset.get("name") == name]
        return datasets

    def create_dataset(
        self,
        name: str,
        embedding_model: str,
        language: str,
        permission: str,
        chunk_method: str,
        parser_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Create a RAGFlow dataset, returning an existing one when names match."""

        existing = self.list_datasets(name=name)
        if existing:
            return existing[0]

        if "@" not in embedding_model:
            raise RAGFlowCriticalError(
                "Cannot create a new dataset because ragflow.embedding_model is not in "
                "<model_name>@<provider> format. For RAGFlow v0.19.0 with Ollama, create "
                f"dataset '{name}' in the UI first and select embedding model '{embedding_model}', "
                "or upgrade RAGFlow and use a value such as bge-m3:latest@Ollama."
            )

        body = self._dataset_settings(embedding_model, language, permission, chunk_method, parser_config)
        body["name"] = name
        payload = self._request("POST", "/api/v1/datasets", json=body)
        data = self._data(payload)
        if isinstance(data, dict):
            return data
        items = self._extract_items(payload, ("datasets",))
        if not items:
            raise RAGFlowError(f"Cannot parse create_dataset response: {payload}")
        return items[0]

    def _dataset_settings(self, model, language, permission, method, parser_config) -> dict[str, Any]:
        settings = {"embedding_model": model, "permission": permission}
        if self.api_version == "1.0":
            settings.update(language=language, parse_type=1, parser_id="general" if method == "naive" else method)
        else:
            settings.update(chunk_method=method, parser_config=self._normalize_parser_config(parser_config))
        return settings

    def _update_dataset_defaults(
        self,
        dataset_id: str,
        embedding_model: str,
        language: str,
        permission: str,
        chunk_method: str,
        parser_config: dict[str, Any] | None,
    ) -> dict[str, Any]:
        body = self._dataset_settings(embedding_model, language, permission, chunk_method, parser_config)
        payload = self._request("PUT", f"/api/v1/datasets/{dataset_id}", json=body)
        data = self._data(payload)
        return data if isinstance(data, dict) else {"id": dataset_id}

    def get_or_create_dataset(
        self,
        name: str,
        embedding_model: str,
        language: str,
        permission: str,
        chunk_method: str,
        parser_config: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Find or create a dataset and guard against embedding-model conflicts."""

        existing = self.list_datasets(name=name)
        if not existing:
            return self.create_dataset(name, embedding_model, language, permission, chunk_method, parser_config)

        dataset = existing[0]
        if str(dataset.get("parse_type")) == "2":
            raise RAGFlowCriticalError("Select a RAGFlow dataset with a built-in parser. Custom ingestion pipelines require a different API.")
        dataset_id = self._first_id(dataset)
        if not dataset_id:
            raise RAGFlowCriticalError(f"Cannot determine dataset id for existing dataset: {dataset}")

        current_model = self._embedding_model(dataset)
        chunk_count = self._chunk_count(dataset)
        if current_model and not self._embedding_models_match(current_model, embedding_model):
            if chunk_count > 0:
                raise RAGFlowCriticalError(
                    "Dataset embedding_model conflict: "
                    f"existing dataset '{name}' uses '{current_model}', config uses '{embedding_model}', "
                    f"and chunk_count={chunk_count}. Create a new dataset or rebuild the old one explicitly."
                )
            logger.warning(
                "Existing empty dataset %s uses embedding model %s, attempting to update it to %s.",
                name,
                current_model,
                embedding_model,
            )
            try:
                updated = self._update_dataset_defaults(
                    dataset_id, embedding_model, language, permission, chunk_method, parser_config
                )
                dataset.update(updated)
            except RAGFlowError as exc:
                raise RAGFlowCriticalError(
                    "Existing dataset has a different embedding_model and automatic update failed. "
                    "Please update/delete it in RAGFlow, or choose a different dataset_name. "
                    f"API error: {exc}"
                ) from exc

        return dataset

    def list_documents(
        self,
        dataset_id: str,
        page: int = 1,
        page_size: int = 100,
        run: str | None = None,
    ) -> list[dict[str, Any]]:
        """Call GET /api/v1/datasets/{dataset_id}/documents and normalize documents."""

        params: dict[str, Any] = {"page": page, "page_size": page_size}
        if run:
            params["run"] = run
        payload = self._request("GET", f"/api/v1/datasets/{dataset_id}/documents", params=params)
        docs = self._extract_items(payload, ("documents", "docs", "items", "rows", "list"))
        return [self._normalize_document(doc) for doc in docs]

    def _iter_documents(self, dataset_id: str, page_size: int = 100) -> Iterator[dict[str, Any]]:
        seen: set[str] = set()
        page = 1
        while True:
            batch = self.list_documents(dataset_id, page=page, page_size=page_size)
            ids = {doc["id"] for doc in batch}
            if None in ids:
                raise RAGFlowCriticalError("RAGFlow document listing omitted a document ID.")
            if len(batch) == page_size and not ids.difference(seen):
                raise RAGFlowCriticalError("RAGFlow returned a repeated document page. Check the service's pagination.")
            for doc in batch:
                if doc["id"] not in seen:
                    seen.add(doc["id"])
                    yield doc
            if len(batch) < page_size:
                return
            page += 1

    @staticmethod
    def _normalize_document(doc: dict[str, Any]) -> dict[str, Any]:
        doc_id = doc.get("id") or doc.get("document_id")
        name = doc.get("name") or doc.get("document_name") or doc.get("filename") or doc.get("file_name")
        run = doc.get("run")
        if run is None:
            run = doc.get("run_status")
        if run is None:
            # A numeric status describes document availability, independent of parsing.
            fallback = str(doc.get("status") or "").upper()
            run = fallback if fallback in _RUN_STATES.values() else None
        if run is not None:
            raw = str(run).strip().upper()
            run = _RUN_STATES.get(raw, raw)
        return {
            **doc,
            "id": str(doc_id) if doc_id is not None else None,
            "name": str(name) if name is not None else None,
            "run": run,
            "progress": doc.get("progress"),
            "progress_msg": doc.get("progress_msg") or doc.get("message") or doc.get("msg"),
            "chunk_count": doc.get("chunk_count", doc.get("chunk_num", doc.get("chunks_count"))),
            "token_count": doc.get("token_count", doc.get("token_num", doc.get("tokens"))),
        }

    def _name_index(self, dataset_id: str) -> dict[str, dict[str, Any]]:
        if dataset_id not in self._by_name:
            self._by_name[dataset_id] = {doc["name"]: doc for doc in self._iter_documents(dataset_id) if doc.get("name")}
        return self._by_name[dataset_id]

    def _remote_name_for_strategy(self, dataset_id: str, desired_name: str) -> str:
        existing_names = self._name_index(dataset_id)
        if desired_name not in existing_names:
            return desired_name
        stem = Path(desired_name).stem
        suffix = Path(desired_name).suffix
        for index in range(1, 10_000):
            candidate = f"{stem}_{index:03d}{suffix}"
            if candidate not in existing_names:
                return candidate
        raise RAGFlowError(f"Cannot allocate a unique remote document name for {desired_name}")

    def delete_documents(self, dataset_id: str, document_ids: list[str]) -> Any:
        """Delete documents before overwrite uploads."""

        if not document_ids:
            return {}
        return self._request(
            "DELETE",
            f"/api/v1/datasets/{dataset_id}/documents",
            json={"ids": document_ids},
            timeout=120,
        )

    def upload_document(
        self,
        dataset_id: str,
        file_path: str | Path,
        duplicate_strategy: str = "skip",
    ) -> dict[str, Any]:
        """Upload one file with duplicate handling.

        Returns a dict containing at least upload_status, document_id, and document_name
        when available.
        """

        path = Path(file_path)
        desired_name = path.name
        names = self._name_index(dataset_id)
        existing = names.get(desired_name)

        remote_name = desired_name
        if existing and duplicate_strategy == "skip":
            return {
                "upload_status": "skipped_duplicate",
                "document_id": existing.get("id"),
                "document_name": existing.get("name"),
                "raw": existing,
            }
        if existing and duplicate_strategy == "overwrite":
            self.delete_documents(dataset_id, [str(existing["id"])])
            names.pop(desired_name)
        if existing and duplicate_strategy == "rename":
            remote_name = self._remote_name_for_strategy(dataset_id, desired_name)

        mime_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        with path.open("rb") as file_obj:
            files = {"file": (remote_name, file_obj, mime_type)}
            payload = self._request(
                "POST",
                f"/api/v1/datasets/{dataset_id}/documents",
                files=files,
                timeout=300,
            )

        doc = self._extract_uploaded_document(payload)
        document_id = doc.get("id") or doc.get("document_id")
        document_name = doc.get("name") or doc.get("document_name") or doc.get("filename") or remote_name
        if document_id is None:
            raise RAGFlowError(f"Cannot parse upload response for {path}: {payload}")
        names[str(document_name)] = {"id": str(document_id), "name": str(document_name)}
        return {
            "upload_status": "uploaded",
            "document_id": str(document_id),
            "document_name": str(document_name),
            "raw": payload,
        }

    def _extract_uploaded_document(self, payload: Any) -> dict[str, Any]:
        data = self._data(payload)
        if isinstance(data, dict):
            for key in ("document", "doc"):
                if isinstance(data.get(key), dict):
                    return data[key]
            for key in ("documents", "docs", "items"):
                value = data.get(key)
                if isinstance(value, list) and value and isinstance(value[0], dict):
                    return value[0]
            if data.get("id") or data.get("document_id"):
                return data
        items = self._extract_items(payload, ("documents", "docs", "items"))
        if items:
            return items[0]
        return {}

    def update_document(
        self,
        dataset_id: str,
        document_id: str,
        chunk_method: str,
        parser_config: dict[str, Any] | None,
        meta_fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Set document parser configuration and metadata."""

        body: dict[str, Any] = {
            "chunk_method": chunk_method,
            "parser_config": self._normalize_parser_config(parser_config),
        }
        if meta_fields:
            body["meta_fields"] = meta_fields
        method = "PATCH" if self.api_version == "1.0" else "PUT"
        payload = self._request(method, f"/api/v1/datasets/{dataset_id}/documents/{document_id}", json=body)
        data = self._data(payload)
        return data if isinstance(data, dict) else {"id": document_id}

    def parse_documents(self, dataset_id: str, document_ids: list[str]) -> Any:
        """Trigger RAGFlow parsing/indexing for a batch of documents."""

        if not document_ids:
            return {}
        return self._request(
            "POST",
            f"/api/v1/datasets/{dataset_id}/chunks",
            json={"document_ids": document_ids},
            timeout=120,
        )

    def _document_map_by_ids(self, dataset_id: str, document_ids: set[str]) -> dict[str, dict[str, Any]]:
        found = {}
        for doc in self._iter_documents(dataset_id):
            if doc["id"] in document_ids:
                found[doc["id"]] = doc
                if len(found) == len(document_ids):
                    break
        return found

    def wait_until_finished(
        self,
        dataset_id: str,
        document_ids: list[str],
        poll_interval_seconds: int,
        max_wait_minutes: int,
    ) -> dict[str, dict[str, Any]]:
        """Poll document run status until all are terminal or timeout is reached."""

        wanted = {str(doc_id) for doc_id in document_ids}
        deadline = time.monotonic() + max_wait_minutes * 60
        terminal = {"DONE", "FAIL", "CANCEL"}
        latest: dict[str, dict[str, Any]] = {}

        while time.monotonic() <= deadline:
            latest = self._document_map_by_ids(dataset_id, wanted)
            status_counts: dict[str, int] = {}
            for doc_id in wanted:
                run = str(latest.get(doc_id, {}).get("run") or "UNKNOWN").upper()
                status_counts[run] = status_counts.get(run, 0) + 1
            logger.info("RAGFlow parse progress: %s", status_counts)

            if wanted and all(str(latest.get(doc_id, {}).get("run") or "").upper() in terminal for doc_id in wanted):
                return latest
            time.sleep(min(max(1, poll_interval_seconds), max(0, deadline - time.monotonic())))

        for doc_id in wanted:
            latest.setdefault(
                doc_id,
                {
                    "id": doc_id,
                    "run": "TIMEOUT",
                    "progress_msg": f"Not finished after {max_wait_minutes} minutes",
                },
            )
            if str(latest[doc_id].get("run") or "").upper() not in terminal:
                latest[doc_id]["run"] = "TIMEOUT"
                latest[doc_id]["progress_msg"] = f"Not finished after {max_wait_minutes} minutes"
        return latest

    def retrieve(self, dataset_id: str, question: str, params: dict[str, Any]) -> dict:
        body = {
            "question": question,
            "dataset_ids": [dataset_id],
            "similarity_threshold": params.get("similarity_threshold", 0.2),
            "vector_similarity_weight": params.get("vector_similarity_weight", 0.3),
            "top_k": params.get("top_k", 10),
            "page_size": params.get("page_size", 10),
            "keyword": params.get("keyword", False),
            "highlight": params.get("highlight", True),
        }
        payload = self._request("POST", "/api/v1/retrieval", json=body, timeout=120)
        data = self._data(payload)
        chunks = data.get("chunks") if isinstance(data, dict) else None
        if not isinstance(chunks, list) or any(not isinstance(chunk, dict) for chunk in chunks):
            raise RAGFlowError("Invalid retrieval response: expected data.chunks")
        return payload

    def retrieval_test(
        self,
        dataset_id: str,
        questions: list[str],
        params: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Run simple retrieval tests against the built dataset."""

        results: list[dict[str, Any]] = []
        for question in questions:
            try:
                payload = self.retrieve(dataset_id, question, params)
                results.append({"question": question, "status": "success", "response": payload})
            except Exception as exc:
                logger.exception("Retrieval test failed for question: %s", question)
                results.append({"question": question, "status": "failed", "error_message": str(exc)})
        return results
