"""Exercise prepared HTTP requests, receipts, and both polling state machines offline."""

import json
import logging
import sys
import tempfile
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder import providers


class ProviderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "报价.md"
        self.path.write_text("示例资料", encoding="utf-8")
        self.sent = []

    def provider(self, name, *responses):
        config = SimpleNamespace(
            provider=name,
            upload=SimpleNamespace(poll_interval_seconds=1, max_wait_minutes=1),
            dify=SimpleNamespace(base_url="https://dify.invalid/v1/", api_key="test-secret"),
            weknora=SimpleNamespace(base_url="https://weknora.invalid", api_key="test-secret"),
        )
        provider = providers.create_provider(config, logging.getLogger(__name__))
        self.addCleanup(provider.close)
        replies = iter(responses)

        def send(request, **kwargs):
            self.sent.append(request)
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            code, data = reply
            response = requests.Response()
            response.status_code = code
            response._content = data if isinstance(data, bytes) else json.dumps(data).encode()
            return response

        mock_transport = patch.object(provider.session, "send", side_effect=send)
        mock_transport.start()
        self.addCleanup(mock_transport.stop)
        return provider

    def read_form(self):
        request = self.sent[0]
        content_type = request.headers["Content-Type"]
        message = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {content_type}\r\n\r\n".encode() + request.body
        )
        return {p.get_param("name", header="content-disposition"): p for p in message.iter_parts()}

    @patch("ragflow_kb_builder.providers.time.sleep")
    def test_dify_multipart_receipt_and_document_specific_poll(self, sleep):
        doc_id = "doc-1"
        provider = self.provider(
            "dify",
            (200, {"document": {"id": doc_id}, "batch": "batch-2"}),
            (200, {"data": [{"id": "other-doc", "indexing_status": "completed"},
                            {"id": doc_id, "indexing_status": "indexing"}]}),
            (200, {"data": [{"id": doc_id, "indexing_status": "completed"}]}),
        )
        ticket = provider.upload(self.path, "kb1")
        self.assertEqual(ticket, {"document_id": doc_id, "batch": "batch-2"})
        provider.wait(json.loads(json.dumps(ticket)), "kb1")
        form = self.read_form()
        self.assertEqual(form["file"].get_filename(), self.path.name)
        self.assertEqual(form["file"].get_payload(decode=True), self.path.read_bytes())
        self.assertEqual(json.loads(form["data"].get_content()), {
            "indexing_technique": "high_quality", "process_rule": {"mode": "automatic"}
        })
        first, *polls = self.sent
        self.assertEqual(first.method, "POST")
        self.assertEqual(first.url, "https://dify.invalid/v1/datasets/kb1/document/create-by-file")
        self.assertEqual(first.headers["Authorization"], "Bearer test-secret")
        self.assertEqual(len(polls), 2)
        for request in polls:
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.url, "https://dify.invalid/v1/datasets/kb1/documents/batch-2/indexing-status")
        sleep.assert_called_once()

    @patch("ragflow_kb_builder.providers.time.sleep")
    def test_weknora_scope_and_finalizing(self, sleep):
        def row(state):
            return {"success": True, "data": {"id": "doc", "knowledge_base_id": "kb", "parse_status": state}}

        provider = self.provider("weknora", (200, row("pending")), (200, row("finalizing")), (200, row("completed")))
        ticket = provider.upload(self.path, "kb")
        self.assertEqual(ticket, {"document_id": "doc"})
        provider.wait(ticket, "kb")
        self.assertEqual(set(self.read_form()), {"file"})
        self.assertEqual(self.sent[0].url, "https://weknora.invalid/api/v1/knowledge-bases/kb/knowledge/file")
        self.assertEqual(self.sent[0].headers["X-API-Key"], "test-secret")
        self.assertEqual(self.sent[1].url, "https://weknora.invalid/api/v1/knowledge/doc")
        sleep.assert_called_once()

    def test_failed_processing_reports_error_without_secret(self):
        provider = self.provider("weknora", (200, {
            "data": {"id": "doc", "parse_status": "failed", "error_message": "invalid test-secret"}
        }))
        with self.assertRaisesRegex(providers.IndexingFailed, r"invalid \[redacted\]"):
            provider.wait({"document_id": "doc"}, "kb")

    def test_wrong_document_is_never_counted_as_completed(self):
        provider = self.provider("dify", (200, {"data": [{"id": "other", "indexing_status": "completed"}]}))
        with self.assertRaisesRegex(providers.ProviderError, "缺少文档"):
            provider.wait({"batch": "batch", "document_id": "doc"}, "kb")

    def test_unconfirmed_write_is_never_replayed(self):
        for response in (requests.Timeout(), (500, {}), (200, b"html"), (200, {"document": {"id": "doc"}})):
            with self.subTest(response=response):
                self.sent.clear()
                provider = self.provider("dify", response)
                with self.assertRaises(providers.UploadOutcomeUnknown):
                    provider.upload(self.path, "kb")
                self.assertEqual(len(self.sent), 1)

    def test_api_errors_remain_distinct_from_ambiguous_writes(self):
        for code in (403, 409, 413):
            with self.subTest(code=code):
                provider = self.provider("weknora", (code, {"message": "denied"}))
                with self.assertRaisesRegex(providers.ProviderError, str(code)) as failure:
                    provider.upload(self.path, "kb")
                self.assertNotIsInstance(failure.exception, providers.UploadOutcomeUnknown)

    @patch("ragflow_kb_builder.providers.time.sleep")
    def test_transient_read_failure_only_repeats_get(self, sleep):
        provider = self.provider("weknora", (503, {}), (200, {"data": {"id": "doc", "parse_status": "completed"}}))
        provider.wait({"document_id": "doc"}, "kb")
        self.assertEqual([request.method for request in self.sent], ["GET", "GET"])

    @patch("ragflow_kb_builder.providers.time.monotonic", side_effect=[1, 2, 62, 63])
    @patch("ragflow_kb_builder.providers.time.sleep")
    def test_wait_deadline_retains_remote_job(self, _sleep, _clock):
        provider = self.provider("weknora", (200, {"data": {"id": "doc", "parse_status": "processing"}}))
        with self.assertRaises(TimeoutError):
            provider.wait({"document_id": "doc"}, "kb")
        self.assertEqual([request.method for request in self.sent], ["GET"])

    @patch("ragflow_kb_builder.providers.time.sleep")
    def test_slow_document_does_not_block_completed_peer(self, sleep):
        def state(doc, stage):
            return 200, {"data": {"id": doc, "parse_status": stage}}
        client = self.provider("weknora", state("slow", "processing"), state("fast", "completed"), state("slow", "completed"))
        results = list(client.wait_many([{"document_id": "slow"}, {"document_id": "fast"}], "kb"))
        self.assertEqual(results, [(1, None), (0, None)])
        sleep.assert_called_once()

    def test_dify_retrieval_preserves_kb_settings_and_source(self):
        hit = {"score": 0.91, "segment": {"id": "chunk", "document_id": "doc", "content": "保修期为两年。",
                                         "document": {"id": "doc", "name": "质保.md"}}}
        provider = self.provider("dify", (200, {"records": [hit, hit]}))
        records = provider.retrieve("kb", "保修期多久？", 1)
        self.assertEqual(records, [{"content": "保修期为两年。", "score": 0.91, "document_id": "doc",
                                    "chunk_id": "chunk", "document_name": "质保.md"}])
        self.assertEqual(self.sent[0].url, "https://dify.invalid/v1/datasets/kb/retrieve")
        self.assertEqual(json.loads(self.sent[0].body), {"query": "保修期多久？"})

    def test_weknora_hybrid_search_scoped_to_one_kb(self):
        hit = {"id": "chunk", "knowledge_id": "doc", "knowledge_filename": "值班表.xlsx",
               "content": "值班安排", "score": 0.5, "knowledge_base_id": "kb"}
        provider = self.provider("weknora", (200, {"success": True, "data": [hit]}),
                                 (200, {"success": True, "data": [dict(hit, knowledge_base_id="other")]}))
        records = provider.retrieve("kb", "值班", 3)
        self.assertEqual(records, [{"document_id": "doc", "document_name": "值班表.xlsx", "chunk_id": "chunk",
                                    "content": "值班安排", "score": 0.5}])
        self.assertEqual(self.sent[0].url, "https://weknora.invalid/api/v1/knowledge-bases/kb/hybrid-search")
        self.assertEqual(json.loads(self.sent[0].body), {"query_text": "值班", "match_count": 3})
        with self.assertRaisesRegex(providers.ProviderError, "其他知识库"):
            provider.retrieve("kb", "值班", 3)

    def test_retrieval_distinguishes_empty_results_from_errors(self):
        provider = self.provider("dify", (200, {"records": []}), (200, {}), requests.Timeout())
        self.assertEqual(provider.retrieve("kb", "没有收录的内容", 10), [])
        with self.assertRaisesRegex(providers.ProviderError, "records"):
            provider.retrieve("kb", "query", 10)
        with self.assertRaises(providers.ProviderError) as failure:
            provider.retrieve("kb", "query", 10)
        self.assertNotIsInstance(failure.exception, providers.UploadOutcomeUnknown)


if __name__ == "__main__":
    unittest.main()
