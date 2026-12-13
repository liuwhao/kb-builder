"""Publish passage batches by switching one document pointer after all writes succeed."""

import logging
from abc import ABC, abstractmethod
from itertools import islice
from uuid import uuid4

from .providers import ProviderError
from .store_http import StoreHTTP
from .vector_ingestion import valid_vector


def batches(items):
    iterator = iter(items)
    while batch := list(islice(iterator, 96)):
        yield batch


class RevisionStore(StoreHTTP, ABC):
    @abstractmethod
    def collection(self, model, dimension=None, *, create=False):
        """Check ownership and embedding space. Return the dimension, or None if missing."""

    @abstractmethod
    def read(self, ids, *, vectors=False):
        """Return a mapping of record IDs to metadata and optionally vectors."""

    @abstractmethod
    def write(self, records):
        """Upsert one batch of records."""

    @abstractmethod
    def remove(self, ids):
        """Delete only an explicitly superseded revision."""

    @abstractmethod
    def nearest(self, vector, count):
        """Return ranked candidate chunks, excluding document pointers."""

    @staticmethod
    def _ids(head):
        if type(head.get("count")) is not int or head["count"] < 1 or not head.get("revision"):
            raise ProviderError("无法读取文档版本，请检查集合中的版本记录。")
        return (f"{head['revision']}-{i}" for i in range(head["count"]))

    def reusable_chunks(self, dataset_id, document_id, passages, model_key, max_values):
        dimension = self.collection(model_key)
        if dimension is None or len(passages) * dimension > max_values:
            return {}
        head = self.read([document_id]).get(document_id)
        if not head:
            return {}
        wanted = set(passages)
        cached = {}
        for ids in batches(self._ids(head)):
            for row in self.read(ids, vectors=True).values():
                if (row["document_id"] == document_id and row["revision"] == head["revision"]
                        and row["content"] in wanted and valid_vector(row.get("vector"), dimension)):
                    cached[row["content"]] = row["vector"]
        return cached

    def replace(self, dataset_id, document_id, name, chunks, model_key):
        self.collection(model_key, len(chunks[0].vector), create=True)
        previous = self.read([document_id]).get(document_id)
        revision = uuid4().hex
        for batch in batches(chunks):
            self.write([{"id": f"{revision}-{c.ordinal}", "kind": "chunk", "revision": revision,
                         "document_id": document_id, "document_name": name, "chunk_id": c.chunk_id,
                         "content": c.content, "vector": c.vector} for c in batch])
        self.write([{"id": document_id, "kind": "head", "revision": revision,
                     "count": len(chunks), "vector": chunks[0].vector}])
        if previous:
            try:
                for ids in batches(self._ids(previous)):
                    self.remove(ids)
            except ProviderError:
                logging.getLogger(__name__).warning("已发布文档，旧版本清理未完成。")

    def search(self, dataset_id, vector, top_k, model_key):
        if self.collection(model_key, len(vector)) is None:
            raise ProviderError("集合尚未创建，请先导入文档。")
        count = top_k
        while True:
            candidates = self.nearest(vector, count)
            heads = {}
            for ids in batches(list({r["document_id"] for r in candidates})):
                heads.update(self.read(ids))
            hits = [{k: row[k] for k in ("document_id", "document_name", "chunk_id", "content", "score")}
                    for row in candidates if heads.get(row["document_id"], {}).get("revision") == row["revision"]]
            if len(hits) >= top_k or len(candidates) < count:
                return hits[:top_k]
            if count >= 4096:
                raise ProviderError("未发布的片段过多，请检查是否有中断的批次。")
            count = min(count * 2, 4096)
