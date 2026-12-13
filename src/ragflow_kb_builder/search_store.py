"""One atomic search-engine document per source, with independently ranked nested chunks."""

from base64 import b64encode
from urllib.parse import quote

from .providers import ProviderError
from .store_http import StoreHTTP
from .vector_ingestion import valid_vector


class SearchStore(StoreHTTP):
    def __init__(self, target, provider):
        self.elastic = provider == "elasticsearch"
        super().__init__(target, "Elasticsearch" if self.elastic else "OpenSearch", scheme="ApiKey")
        if ":" in target.api_key:
            credentials = b64encode(target.api_key.encode()).decode("ascii")
            self.session.headers["Authorization"] = "Basic " + credentials
        self.index = "/" + quote(target.dataset_id, safe="")

    def _mapping(self):
        data = self.request("GET", self.index + "/_mapping", missing=True)
        if data is None:
            return None
        mapping = data.get(self.target.dataset_id, {}).get("mappings", {})
        meta = mapping.get("_meta", {})
        if meta.get("kb_builder") != 1:
            raise ProviderError("该索引不属于 KB Builder，请使用新的索引名。")
        vector = mapping.get("properties", {}).get("chunks", {}).get("properties", {}).get("vector", {})
        expected = "dense_vector" if self.elastic else "knn_vector"
        if vector.get("type") != expected:
            raise ProviderError(f"索引中的向量字段与 {self.label} 不匹配，请核对平台和索引名。")
        return meta

    def probe(self):
        if self._mapping() is not None:
            return f"已读取 {self.label} 索引。"
        version = self.request("GET", "/").get("version", {})
        if not isinstance(version, dict) or not version.get("number"):
            raise ProviderError("未能确认搜索服务，请核对地址。")
        if (version.get("distribution") == "opensearch") == self.elastic:
            raise ProviderError(f"服务类型与 {self.label} 不符，请核对平台和端口。")
        return f"已连接 {self.label}，首次入库时将创建索引。"

    def _check(self, model, dimension=None, *, create=False):
        meta = self._mapping()
        if meta is None and create:
            vector = ({"type": "dense_vector", "dims": dimension, "index": False}
                      if self.elastic else {"type": "knn_vector", "dimension": dimension})
            mapping = {
                "_meta": {"kb_builder": 1, "model": model, "dimension": dimension},
                "dynamic": "strict",
                "properties": {
                    "name": {"type": "keyword"},
                    "chunks": {"type": "nested", "properties": {
                        "id": {"type": "keyword"}, "content": {"type": "text"}, "vector": vector,
                    }},
                },
            }
            try:
                self.request("PUT", self.index, {"mappings": mapping})
            except ProviderError:
                # Another writer may have created the index since the initial check.
                if self._mapping() is None:
                    raise
            meta = self._mapping()
        if meta is not None and (meta.get("model") != model or
                                 (dimension is not None and meta.get("dimension") != dimension)):
            raise ProviderError("索引与嵌入模型或维度不匹配，请更换索引名。")
        return meta

    def reusable_chunks(self, dataset_id, document_id, passages, model_key, max_values):
        meta = self._check(model_key)
        if meta is None:
            return {}
        record = self.request("GET", f"{self.index}/_doc/{document_id}", missing=True)
        if not record or len(passages) * meta["dimension"] > max_values:
            return {}
        wanted = set(passages)
        return {c["content"]: c["vector"] for c in record["_source"]["chunks"]
                if c["content"] in wanted and valid_vector(c.get("vector"), meta["dimension"])}

    def replace(self, dataset_id, document_id, name, chunks, model_key):
        if len(chunks) > 10000:
            raise ProviderError("单份文档超过 10,000 个片段，请拆分文件后重试。")
        self._check(model_key, len(chunks[0].vector), create=True)
        body = {"name": name, "chunks": [
            {"id": c.chunk_id, "content": c.content, "vector": c.vector} for c in chunks
        ]}
        result = self.request("PUT", f"{self.index}/_doc/{document_id}?refresh=wait_for", body)
        if result.get("_id") != document_id or result.get("result") not in {"created", "updated"}:
            raise ProviderError("未收到索引写入回执，请检查目标文档。")

    def search(self, dataset_id, vector, top_k, model_key):
        if self._check(model_key, len(vector)) is None:
            raise ProviderError("索引尚未创建，请先导入文档。")
        if self.elastic:
            script = {"source": "cosineSimilarity(params.q, 'chunks.vector') + 1.0", "params": {"q": vector}}
        else:
            script = {"lang": "knn", "source": "knn_score", "params": {
                "field": "chunks.vector", "query_value": vector, "space_type": "cosinesimil",
            }}
        # A global top-k can only contain chunks from the k highest-scoring parents.
        query = {"size": top_k, "_source": ["name"], "query": {"nested": {
            "path": "chunks", "score_mode": "max",
            "query": {"script_score": {"query": {"match_all": {}}, "script": script}},
            "inner_hits": {"size": top_k, "_source": {"excludes": ["chunks.vector"]}},
        }}}
        response = self.request("POST", self.index + "/_search", query)
        if response.get("timed_out") or response.get("_shards", {}).get("failed"):
            raise ProviderError("搜索超时或分片出错，无法确认完整结果。")
        hits = []
        for doc in response["hits"]["hits"]:
            for row in doc["inner_hits"]["chunks"]["hits"]["hits"]:
                chunk = row["_source"]
                hits.append({"content": chunk["content"], "score": row["_score"] - 1.0,
                             "document_id": doc["_id"], "document_name": doc["_source"]["name"],
                             "chunk_id": chunk["id"]})
        return sorted(hits, key=lambda hit: hit["score"], reverse=True)[:top_k]
