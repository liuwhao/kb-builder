"""Retrieval metrics stay comparable when calls fail or produce no evidence."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.evaluation import evaluate_retrieval


class EvaluationTests(unittest.TestCase):
    def test_rank_document_id_and_missing_evidence(self):
        rows = [
            {"question": "q1", "status": "success", "hits": [
                {"document_name": "other.md"}, {"document_id": "abc"}, {"document_name": "换班.md"}]},
            {"question": "q2", "status": "success", "hits": []},
            {"question": "q3", "status": "failed", "error_message": "timeout"},
            {"question": "unlabeled", "status": "success", "hits": [{"document_id": "abc"}]},
        ]
        labels = {"q1": ["换班.md", "abc"], "q2": ["xyz"], "q3": ["换班.md"]}
        evaluated = evaluate_retrieval(rows, labels, 2)
        summary = evaluated["summary"]
        self.assertEqual(summary["query_count"], 4)
        self.assertEqual(summary["labeled_query_count"], 3)
        self.assertEqual(summary["matched_query_count"], 1)
        self.assertEqual(summary["failed_query_count"], 1)
        self.assertEqual(summary["empty_query_count"], 1)
        self.assertAlmostEqual(summary["hit_rate_at_k"], 1 / 3)
        self.assertAlmostEqual(summary["mrr_at_k"], 1 / 6)
        self.assertEqual([r["first_relevant_rank"] for r in evaluated["results"]], [2, None, None, None])
        self.assertEqual([hit["rank"] for hit in evaluated["results"][0]["hits"]], [1, 2])
        self.assertNotIn("rank", rows[0]["hits"][0])

    def test_ragflow_chunk_order_and_raw_response_preserved(self):
        payload = {"code": 0, "data": {"chunks": [
            {"document_id": "id1", "document_keyword": "guide.md", "content": "退款需收据。",
             "id": "chunk", "similarity": 0.82},
            {"document_id": "id2", "document_keyword": "手册.xlsx"},
        ]}}
        raw = {"question": "q", "status": "success", "response": payload}
        result = evaluate_retrieval([raw], {"q": ["手册.xlsx"]}, 2)["results"][0]
        self.assertEqual(result["response"], payload)
        self.assertEqual(result["hits"][0], {"rank": 1, "chunk_id": "chunk", "document_id": "id1",
                                             "content": "退款需收据。", "score": 0.82, "document_name": "guide.md"})
        self.assertEqual(result["first_relevant_rank"], 2)
        limited = evaluate_retrieval([raw], {"q": ["手册.xlsx", "GUIDE.MD"]}, 1)
        self.assertEqual(limited["summary"]["hit_rate_at_k"], 0.0)

    def test_invalid_response_is_distinct_from_empty_and_no_labels(self):
        row = {"question": "q", "status": "success", "response": {"data": {"total": 0}}}
        result = evaluate_retrieval([row], {}, 5)
        self.assertEqual(result["results"][0]["status"], "failed")
        self.assertEqual(result["summary"]["empty_query_count"], 0)
        self.assertEqual(result["summary"]["failed_query_count"], 1)
        self.assertIsNone(result["summary"]["hit_rate_at_k"])
        self.assertIsNone(result["summary"]["mrr_at_k"])
        with self.assertRaises(ValueError):
            evaluate_retrieval([], {}, 0)
