"""Point KB_TEST_QDRANT_URL at a disposable service to exercise actual publication and search."""

import hashlib
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4, uuid5

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.config import ConfigError, KnowledgeAPIConfig
from ragflow_kb_builder.providers import ProviderError
from ragflow_kb_builder.qdrant_store import QdrantStore
from ragflow_kb_builder.vector_ingestion import VectorChunk


MODEL = hashlib.sha256(b"fixture").hexdigest()


def chunk(content, ordinal=0):
    return VectorChunk(str(uuid4()), ordinal, content, [1., 0.])


class QdrantConfigTests(unittest.TestCase):
    def test_separate_key_and_no_credential_redirect(self):
        with self.assertRaises(ConfigError):
            QdrantStore(KnowledgeAPIConfig("https://user:secret@host", "", "sample"))
        store = QdrantStore(KnowledgeAPIConfig("https://example.invalid", "chosen", "sample"))
        self.addCleanup(store.close)
        with patch.object(store.session, "request", side_effect=requests.ConnectionError()) as sent:
            with self.assertRaises(ProviderError):
                store.probe()
            self.assertFalse(sent.call_args.kwargs["allow_redirects"])
            self.assertEqual(store.session.headers["api-key"], "chosen")


@unittest.skipUnless(os.environ.get("KB_TEST_QDRANT_URL"), "set KB_TEST_QDRANT_URL for disposable Qdrant")
class QdrantIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.dataset = "kb" + uuid4().hex[:12]
        self.doc = str(uuid4())
        self.store = QdrantStore(KnowledgeAPIConfig(os.environ["KB_TEST_QDRANT_URL"],
                                 os.environ.get("KB_TEST_QDRANT_KEY", ""), self.dataset))
        self.addCleanup(self.store.close)
        self.addCleanup(self.store._call, "DELETE", self.store._route(self.dataset), allow=(404,))

    def replace(self, chunks):
        self.store.replace(self.dataset, self.doc, "handbook.md", chunks, MODEL)

    def hits(self):
        return self.store.search(self.dataset, [1., 0.], 10, MODEL)

    def test_repeat_revert_ranking_model_and_dimension(self):
        self.assertIn("首次", self.store.probe())
        original = [chunk("first", 0), chunk("second", 1)]
        for items in [original, original, [chunk("replacement")], original]:
            self.replace(items)
            hits = self.hits()
            self.assertCountEqual([h["chunk_id"] for h in hits], [c.chunk_id for c in items])
            self.assertTrue(all(h["document_id"] == self.doc and h["document_name"] == "handbook.md" for h in hits))
            self.assertTrue(all(abs(h["score"] - 1.) < 1e-6 for h in hits))
        for vector, model in (([1., 0., 0.], MODEL), ([1., 0.], "01" * 32)):
            with self.assertRaisesRegex(ProviderError, "不匹配"):
                self.store.search(self.dataset, vector, 1, model)
        info = self.store._call("GET", self.store._route(self.dataset))
        self.assertEqual(info["points_count"], 3)  # two passages and one manifest

    def test_failure_before_publication_preserves_previous_revision(self):
        self.replace([chunk("old")])
        send = self.store._call
        def fail_publish(method, route, **kwargs):
            points = (kwargs.get("body") or {}).get("points", [])
            if method == "PUT" and points and points[0]["id"] == self.doc:
                raise ProviderError("simulated lost publication request")
            return send(method, route, **kwargs)
        with patch.object(self.store, "_call", side_effect=fail_publish), self.assertRaises(ProviderError):
            self.replace([chunk(f"unpublished-{i}", i) for i in range(35)])
        # More orphan points than a single query page; retrieve only the active revision.
        self.assertEqual([h["content"] for h in self.hits()], ["old"])
        self.replace([chunk("updated")])
        self.assertEqual([h["content"] for h in self.hits()], ["updated"])

    def test_reuse_reads_published_point_vectors_and_handles_old_and_damaged_points(self):
        def reuse(texts, model=MODEL, doc=None, budget=100):
            return self.store.reusable_chunks(self.dataset, doc or self.doc, texts, model, budget)
        self.assertEqual(reuse(["b"]), {})
        self.replace([chunk("a ", 0), chunk("b", 1)])
        self.assertEqual(reuse(["b", "a"]), {"b": [1., 0.]})
        self.assertEqual(reuse(["a ", "b"], doc=str(uuid4())), {})
        with self.assertRaisesRegex(ProviderError, "不匹配"):
            reuse(["b"], "01" * 32)
        with self.assertRaisesRegex(ProviderError, "上限"):
            reuse(["a "] * 10, budget=12)
        route = self.store._route(self.dataset)
        old = self.store._manifests(route, [self.doc])[self.doc]
        # A pre-upgrade manifest had no content hashes or full profile fingerprint.
        self.store._call("PUT", route+"/points?wait=true", body={"points": [
            {"id": self.doc, "vector": {}, "payload": {"revision": old["revision"], "count": old["count"]}}]})
        self.assertEqual(reuse(["a ", "b"]), {"a ": [1., 0.], "b": [1., 0.]})
        absent = str(uuid5(UUID(old["revision"]), "1"))
        self.store._call("POST", route+"/points/delete?wait=true", body={"points": [absent]})
        self.assertEqual(reuse(["b", "a "]), {"a ": [1., 0.]})
        self.replace([chunk("c")])
        self.assertEqual(reuse(["a ", "b"]), {})

    def test_reuse_requires_each_payload_to_match_its_published_digest(self):
        self.replace([chunk("original")])
        route = self.store._route(self.dataset)
        manifest = self.store._manifests(route, [self.doc])[self.doc]
        point_id = str(uuid5(UUID(manifest["revision"]), "0"))
        self.store._call("POST", route + "/points/payload?wait=true",
                         body={"points": [point_id], "payload": {"content": "edited outside the importer"}})
        result = self.store.reusable_chunks(self.dataset, self.doc, ["original", "edited outside the importer"], MODEL, 100)
        self.assertEqual(result, {})
