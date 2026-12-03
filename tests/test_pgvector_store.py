"""Set KB_TEST_PGVECTOR_URL to a disposable pgvector-enabled PostgreSQL database for live checks."""

import json
import os
import random
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.config import ConfigError, KnowledgeAPIConfig
from ragflow_kb_builder.pgvector_store import PgVectorStore, _search_statement, _vector_literal


@dataclass
class Chunk:
    content: str
    vector: list
    ordinal: int = 0
    chunk_id: str = ""

    def __post_init__(self):
        self.chunk_id = str(uuid4())


class VectorValidationTests(unittest.TestCase):
    def test_single_precision_cosine_and_invalid_input(self):
        self.assertEqual(json.loads(_vector_literal([1e300, 1e300])), json.loads(_vector_literal([1e-300, 1e-300])))
        for vector in ([], [0, 0], [float("nan")], [float("inf")], [10**500], ["1"], [True], [0.1] * 16001):
            with self.subTest(length=len(vector)), self.assertRaises(ValueError):
                _vector_literal(vector)

    def test_invalid_address_and_batch_rejected_before_connect(self):
        with self.assertRaises(ConfigError):
            PgVectorStore(KnowledgeAPIConfig("postgresql://user:secret@localhost/db", "", "demo"))
        store = PgVectorStore(KnowledgeAPIConfig("postgresql://user@localhost/db", "", "demo"))
        with patch.object(store, "_transaction", side_effect=AssertionError("unexpected database access")):
            with self.assertRaisesRegex(ValueError, "维度"):
                store.replace("demo", str(uuid4()), "sample", [Chunk("a", [1]), Chunk("b", [1, 0])], "m")
            with self.assertRaisesRegex(ValueError, "片段数"):
                store.search("demo", [1], True, "m")

    def test_database_diagnostic_does_not_expose_credential(self):
        import psycopg
        store = PgVectorStore(KnowledgeAPIConfig("postgresql://user@localhost/db", "SYNTHETIC_SECRET", "demo"))
        with patch("psycopg.connect", side_effect=psycopg.OperationalError("server echoed SYNTHETIC_SECRET")), \
                self.assertRaises(RuntimeError) as error:
            store.probe()
        self.assertNotIn("SYNTHETIC_SECRET", str(error.exception))


@unittest.skipUnless(os.environ.get("KB_TEST_PGVECTOR_URL"), "set KB_TEST_PGVECTOR_URL for disposable PostgreSQL")
class PgVectorIntegrationTests(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.collection = "unit-" + uuid4().hex
        self.target = KnowledgeAPIConfig(os.environ["KB_TEST_PGVECTOR_URL"],
                                         os.environ.get("KB_TEST_PGVECTOR_PASSWORD", ""), self.collection)
        self.store = PgVectorStore(self.target)
        self.db = psycopg.connect(self.target.base_url, password=self.target.api_key or None, autocommit=True)
        self.addCleanup(self.db.close)
        self.addCleanup(self.cleanup_records)
        self.addCleanup(self.store.close)
        self.doc = str(uuid4())

    def cleanup_records(self):
        if self.db.execute("SELECT to_regclass('kb_builder.collections')").fetchone()[0]:
            with self.db.transaction():
                self.db.execute("DELETE FROM kb_builder.chunks WHERE collection=%s", (self.collection,))
                self.db.execute("DELETE FROM kb_builder.collections WHERE name=%s", (self.collection,))

    def test_probe_search_never_create_and_quoted_names_round_trip(self):
        before = self.db.execute("SELECT to_regclass('kb_builder.collections')").fetchone()
        with patch.dict(os.environ, {"PGHOSTADDR": "192.0.2.1", "PGPORT": "1", "PGSSLMODE": "verify-full"}):
            self.assertIn("首次", self.store.probe())
        with self.assertRaisesRegex(ValueError, "尚未创建"):
            self.store.search(self.collection, [1., 0.], 1, "model")
        self.assertEqual(before, self.db.execute("SELECT to_regclass('kb_builder.collections')").fetchone())
        text = "培训手册：O'Reilly；%s 与 $1 是标签。"
        name = "O'Reilly-手册.txt"
        chunks = [Chunk("次要", [0., 1.], 0), Chunk(text, [3., 0.], 1)]
        for _ in range(2):
            self.store.replace(self.collection, self.doc, name, chunks, "model")
        self.assertIn("2 维", self.store.probe())
        hits = self.store.search(self.collection, [1., 0.], 4, "model")
        self.assertEqual([h["content"] for h in hits], [text, "次要"])
        self.assertEqual(hits[0]["document_name"], name)
        self.assertEqual(hits[0]["document_id"], self.doc)
        self.assertEqual(hits[0]["chunk_id"], chunks[1].chunk_id)
        self.assertAlmostEqual(hits[0]["score"], 1.0)

    def test_replace_removes_stale_and_rolls_back_failed_document(self):
        self.store.replace(self.collection, self.doc, "name", [Chunk("A", [1, 0]), Chunk("B", [0, 1], 1)], "model")
        self.store.replace(self.collection, self.doc, "name", [Chunk("C", [1, 0])], "model")
        for model, vector in (("other", [1, 0]), ("model", [1, 0, 0])):
            with self.assertRaisesRegex(ValueError, "不一致"):
                self.store.replace(self.collection, self.doc, "name", [Chunk("x", vector)], model)
            with self.assertRaisesRegex(ValueError, "不一致"):
                self.store.search(self.collection, vector, 1, model)
        with self.assertRaises(RuntimeError):
            self.store.replace(self.collection, self.doc, "name", [Chunk("x", [1, 0]), Chunk("bad", [1, 0])], "model")
        with self.assertRaisesRegex(ValueError, "全零"):
            self.store.replace(self.collection, self.doc, "name", [Chunk("bad", [0, 0])], "model")
        hits = self.store.search(self.collection, [1, 0], 5, "model")
        self.assertEqual([hit["content"] for hit in hits], ["C"])

    def test_concurrent_writers_replace_a_whole_document(self):
        def upload(label):
            store = PgVectorStore(self.target)
            try:
                parts = [Chunk(label, [1, 0], i) for i in range(12)]
                store.replace(self.collection, self.doc, "name", parts, "model")
            finally:
                store.close()
        with ThreadPoolExecutor(max_workers=3) as workers:
            list(workers.map(upload, ["A", "B", "C", "D", "E", "F"]))
        hits = self.store.search(self.collection, [1, 0], 15, "model")
        self.assertEqual(len(hits), 12)
        self.assertEqual(len({h["content"] for h in hits}), 1)

    def test_dba_partial_hnsw_index_matches_application_query_plan(self):
        from psycopg import sql
        dims = 24
        index_name = "test_hnsw_" + uuid4().hex
        rng = random.Random(91)
        parts = [Chunk(f"手册第 {i+1} 条", [rng.uniform(-1, 1) for _ in range(dims)], i) for i in range(1024)]
        self.store.replace(self.collection, self.doc, "检索手册", parts, "model")
        query = parts[43].vector
        exact = self.store.search(self.collection, query, 5, "model")
        self.assertEqual(exact[0]["chunk_id"], parts[43].chunk_id)
        with self.store._transaction() as cursor:
            cursor.execute(sql.SQL("CREATE INDEX {} ON kb_builder.chunks USING hnsw "
                                   "((embedding::vector(24)) vector_cosine_ops) WHERE collection = {}")
                           .format(sql.Identifier(index_name), sql.Literal(self.collection)))
        self.addCleanup(self.db.execute, sql.SQL("DROP INDEX IF EXISTS kb_builder.{}").format(sql.Identifier(index_name)))
        self.db.execute("ANALYZE kb_builder.chunks")
        with self.store._transaction(readonly=True) as cursor:
            cursor.execute("SET LOCAL enable_seqscan = off")
            cursor.execute(sql.SQL("EXPLAIN (ANALYZE, FORMAT JSON) ") + _search_statement(dims),
                           (_vector_literal(query), self.collection, 5), prepare=False)
            plan = cursor.fetchone()[0][0]["Plan"]
        self.assertIn(index_name, json.dumps(plan))
        nearest = self.store.search(self.collection, query, 5, "model")
        self.assertEqual(nearest[0]["chunk_id"], exact[0]["chunk_id"])
        self.assertEqual(len(nearest), 5)

    def test_exact_search_above_vector_hnsw_dimension_limit(self):
        vec = [1.] + [0.] * 2000
        self.store.replace(self.collection, self.doc, "wide", [Chunk("高维模型", vec)], "model")
        hit, = self.store.search(self.collection, vec, 3, "model")
        self.assertEqual(hit["content"], "高维模型")

    def test_reuse_matches_current_document_exact_text_and_model(self):
        def reuse(texts, model="model", doc=None, budget=100):
            return self.store.reusable_chunks(self.collection, doc or self.doc, texts, model, budget)
        self.assertEqual(reuse(["a"]), {})
        self.store.replace(self.collection, self.doc, "旧名", [Chunk("a ", [0., 2.]), Chunk("b", [3., 0.], 1)], "model")
        self.assertEqual(reuse(["b", "a", "b"]), {"b": [1., 0.]})
        self.assertEqual(reuse(["a ", "b"], doc=str(uuid4())), {})
        self.assertEqual(self.store.reusable_chunks(self.collection + "-other", self.doc, ["b"], "model", 99), {})
        with self.assertRaisesRegex(ValueError, "不一致"):
            reuse(["b"], model="different")
        with self.assertRaisesRegex(ValueError, "上限"):
            reuse(["b"]*10, budget=12)
        self.store.replace(self.collection, self.doc, "新名", [Chunk("c", [1., 1.])], "model")
        self.assertEqual(reuse(["a ", "b"]), {})
