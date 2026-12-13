"""Self-hosted Chroma v2, default tenant and database."""

from urllib.parse import quote

from .providers import ProviderError
from .revision_store import RevisionStore


class ChromaStore(RevisionStore):
    collections = "/api/v2/tenants/default_tenant/databases/default_database/collections"

    def __init__(self, target):
        super().__init__(target, "ChromaDB")
        self.route = None

    def _details(self):
        return self.request("GET", self.collections + "/" + quote(self.target.dataset_id, safe=""), missing=True)

    def probe(self):
        if "nanosecond heartbeat" not in self.request("GET", "/api/v2/heartbeat"):
            raise ProviderError("未能确认 ChromaDB v2 服务。")
        if self._details() is None:
            return "已连接 ChromaDB，首次入库时将创建集合。"
        return "已读取 ChromaDB 集合。"

    def collection(self, model, dimension=None, *, create=False):
        info = self._details()
        if info is None and create:
            info = self.request("POST", self.collections, {
                "name": self.target.dataset_id, "get_or_create": True,
                "configuration": {"hnsw": {"space": "cosine"}},
                "metadata": {"kb_builder": 1, "model": model, "dimension": dimension},
            })
        if info is None:
            return None
        meta = info.get("metadata") or {}
        if (meta.get("kb_builder") != 1 or meta.get("model") != model or
                (dimension is not None and meta.get("dimension") != dimension)):
            raise ProviderError("请使用新集合，或选择本工具用相同模型创建的 ChromaDB 集合。")
        self.route = self.collections + "/" + quote(info["id"], safe="")
        return meta["dimension"]

    def read(self, ids, *, vectors=False):
        include = ["metadatas", "embeddings", "documents"] if vectors else ["metadatas"]
        result = self.request("POST", self.route + "/get", {"ids": ids, "include": include})
        records = {}
        for i, key in enumerate(result["ids"]):
            row = result["metadatas"][i]
            if vectors:
                row.update(vector=result["embeddings"][i], content=result["documents"][i])
            records[key] = row
        return records

    def write(self, records):
        payload = {"ids": [r["id"] for r in records], "embeddings": [r["vector"] for r in records],
                   "metadatas": [{k: v for k, v in r.items() if k not in {"id", "content", "vector"}}
                                 for r in records]}
        if "content" in records[0]:
            payload["documents"] = [r["content"] for r in records]
        self.request("POST", self.route + "/upsert", payload)

    def remove(self, ids):
        self.request("POST", self.route + "/delete", {"ids": ids})

    def nearest(self, vector, count):
        data = self.request("POST", self.route + "/query", {
            "query_embeddings": [vector], "where": {"kind": "chunk"}, "n_results": count,
            "include": ["documents", "metadatas", "distances"],
        })
        return [dict(meta, content=content, score=1.0 - distance) for meta, content, distance in
                zip(data["metadatas"][0], data["documents"][0], data["distances"][0], strict=True)]
