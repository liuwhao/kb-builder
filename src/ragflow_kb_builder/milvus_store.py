"""Milvus 2.6 REST v2 collections with string keys and strong reads."""

import json

from .providers import ProviderError
from .revision_store import RevisionStore


class MilvusStore(RevisionStore):
    def __init__(self, target):
        super().__init__(target, "Milvus")

    def call(self, route, body):
        result = self.request("POST", "/v2/vectordb/" + route, {
            "collectionName": self.target.dataset_id, **body,
        })
        if result.get("code") != 0:
            raise ProviderError(f"Milvus {route} 操作失败，错误码 {result.get('code')}，请核对集合权限与服务版本。")
        return result.get("data")

    def _exists(self):
        info = self.call("collections/has", {})
        if not isinstance(info, dict) or type(info.get("has")) is not bool:
            raise ProviderError("Milvus 未返回有效的集合信息。")
        return info["has"]

    def probe(self):
        if self._exists():
            return "已连接 Milvus，目标集合存在。"
        return "已连接 Milvus，首次入库时将创建集合。"

    def collection(self, model, dimension=None, *, create=False):
        prefix = f"kb_builder:v1:{model}:"
        if not self._exists():
            if not create:
                return None
            self.call("collections/create", {
                "dimension": dimension, "metricType": "COSINE", "autoID": False, "idType": "VarChar",
                "description": prefix + str(dimension), "primaryFieldName": "id", "vectorFieldName": "vector",
                "params": {"max_length": 128, "enableDynamicField": True, "consistencyLevel": "Strong"},
            })
        description = self.call("collections/describe", {}).get("description", "")
        size = description.removeprefix(prefix)
        if not description.startswith(prefix) or not size.isdecimal() or (dimension and int(size) != dimension):
            raise ProviderError("请使用新集合，或选择本工具用相同模型创建的 Milvus 集合。")
        return int(size)

    def read(self, ids, *, vectors=False):
        fields = ["id", "revision", "document_id", "content", "vector"] if vectors else ["id", "revision", "count"]
        rows = self.call("entities/query", {"filter": "id in " + json.dumps(ids),
                                            "outputFields": fields, "consistencyLevel": "Strong"})
        return {row["id"]: row for row in rows}

    def write(self, records):
        data = self.call("entities/upsert", {"data": records})
        if not isinstance(data, dict) or data.get("upsertCount") != len(records):
            raise ProviderError("Milvus 写入数量与提交数量不一致，请检查集合。")

    def remove(self, ids):
        self.call("entities/delete", {"filter": "id in " + json.dumps(ids)})

    def nearest(self, vector, count):
        rows = self.call("entities/search", {
            "data": [vector], "annsField": "vector", "limit": count,
            "filter": 'kind == "chunk"', "consistencyLevel": "Strong",
            "outputFields": ["document_id", "document_name", "chunk_id", "content", "revision"],
        })
        return [dict(row, score=row["distance"]) for row in rows]
