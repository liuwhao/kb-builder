"""Adapter contract checks without external accounts or service credentials."""

import json
import logging
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ragflow_kb_builder.desktop_discovery import list_targets
from ragflow_kb_builder.desktop_profiles import ProfileError, default_profile, validate_profile
from ragflow_kb_builder.providers import FastGPTProvider, IndexingFailed, ProviderError
from ragflow_kb_builder.vector_ingestion import VectorChunk, create_store


class AdapterTests(unittest.TestCase):
    def test_provider_specific_names_and_credentials(self):
        for name, bad in (("elasticsearch", "Team"), ("opensearch", "_all"),
                          ("milvus", "bad-name"), ("chroma", "ab")):
            with self.subTest(name=name):
                profile = default_profile(name)
                validate_profile(profile)
                with self.assertRaises(ProfileError):
                    validate_profile(replace(profile, dataset=bad))
                with self.assertRaises(ProfileError):
                    validate_profile(replace(profile, api_key="two words"))

    def test_search_probe_detects_wrong_engine_even_before_first_write(self):
        for provider, version in (("elasticsearch", {"distribution": "opensearch", "number": "2.19.3"}),
                                  ("opensearch", {"number": "8.17.6"})):
            store = create_store(provider, default_profile(provider).target_config())
            self.addCleanup(store.close)
            with patch.object(store, "request", side_effect=[None, {"version": version}]):
                with self.assertRaisesRegex(ProviderError, "服务类型"):
                    store.probe()

    def test_foreign_search_index_fails_before_any_write(self):
        store = create_store("elasticsearch", default_profile("elasticsearch").target_config())
        self.addCleanup(store.close)
        with patch.object(store, "request", return_value={"knowledge": {"mappings": {}}}) as request:
            with self.assertRaises(ProviderError):
                store.replace("knowledge", "id", "guide", [VectorChunk("c", 0, "hello", [1, 2])], "model")
        request.assert_called_once_with("GET", "/knowledge/_mapping", missing=True)

    def test_fastgpt_folders_filtered_and_failed_training_is_not_published(self):
        profile = replace(default_profile("fastgpt"), dataset="kb", api_key="fixture")
        data = {"code": 200, "data": {"total": 3, "list": [
            {"_id": "folder", "name": "folder", "type": "folder"},
            {"_id": "kb", "name": "Manual", "type": "dataset"},
        ]}}
        with patch("ragflow_kb_builder.desktop_discovery.read_profile_json", return_value=data):
            choices, more = list_targets(profile, page_size=2)
            self.assertEqual([row.id for row in choices], ["kb"])
            self.assertTrue(more)
        client = FastGPTProvider(profile.target_config(), logging.getLogger(__name__))
        self.addCleanup(client.close)
        status = {"_id": "doc", "datasetId": "kb", "indexAmount": 1, "trainingAmount": 0}
        with patch.object(client, "_request", return_value={"code": 200, "data": dict(status, hasError=True)}):
            with self.assertRaises(IndexingFailed):
                client.wait({"document_id": "doc"}, "kb")
        with patch.object(client, "_request", return_value={"code": 200, "data": status}):
            with self.assertRaises(ProviderError):
                client.wait({"document_id": "doc"}, "other")

    def test_milvus_publish_failure_preserves_previous_search_results(self):
        profile = default_profile("milvus")
        store = create_store("milvus", profile.target_config())
        self.addCleanup(store.close)
        documents = {}
        schema = {}
        fail_head = False

        def respond(method, path, body):
            self.assertEqual(method, "POST")
            self.assertEqual(body["collectionName"], profile.dataset)
            route = path.removeprefix("/v2/vectordb/")
            if route == "collections/has":
                return {"code": 0, "data": {"has": bool(schema)}}
            if route == "collections/create":
                self.assertEqual(body["metricType"], "COSINE")
                self.assertEqual(body["params"]["consistencyLevel"], "Strong")
                schema.update(body)
                return {"code": 0}
            if route == "collections/describe":
                return {"code": 0, "data": schema}
            if route == "entities/upsert":
                if fail_head and body["data"][0]["kind"] == "head":
                    return {"code": 1100}
                for record in body["data"]:
                    documents[record["id"]] = record
                return {"code": 0, "data": {"upsertCount": len(body["data"])}}
            if route == "entities/search":
                rows = [dict(row, distance=0.8) for row in reversed(list(documents.values())) if row["kind"] == "chunk"]
                return {"code": 0, "data": rows[:body["limit"]]}
            ids = json.loads(body["filter"].removeprefix("id in "))
            if route == "entities/delete":
                for key in ids:
                    documents.pop(key)
                return {"code": 0}
            self.assertEqual(route, "entities/query")
            return {"code": 0, "data": [{k: documents[key][k] for k in body["outputFields"]}
                                        for key in ids if key in documents]}

        with patch.object(store, "request", side_effect=respond):
            self.assertIn("Milvus", store.probe())
            old = VectorChunk("a", 0, "old", [1.0, 0.0])
            new = VectorChunk("b", 0, "new", [0.0, 1.0])
            store.replace(profile.dataset, "doc", "memo", [old], "model")
            self.assertEqual(store.reusable_chunks(profile.dataset, "doc", ["old"], "model", 10), {"old": old.vector})
            fail_head = True
            with self.assertRaises(ProviderError):
                store.replace(profile.dataset, "doc", "memo", [new], "model")
            self.assertEqual(store.search(profile.dataset, new.vector, 1, "model")[0]["content"], "old")
            fail_head = False
            store.replace(profile.dataset, "doc", "memo", [new], "model")
            self.assertEqual([h["content"] for h in store.search(profile.dataset, new.vector, 3, "model")], ["new"])
            with self.assertRaises(ProviderError):
                store.search(profile.dataset, new.vector, 3, "another-model")
