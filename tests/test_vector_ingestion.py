"""Cover real embedding HTTP, document replacement and prepared-file extraction."""

import json
import logging
import sys
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from docx import Document
from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
from pptx import Presentation
from pptx.util import Inches

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ragflow_kb_builder.config import EmbeddingConfig, KnowledgeAPIConfig
from ragflow_kb_builder.providers import ProviderError, create_provider
from ragflow_kb_builder.remote_build import build_remote
from ragflow_kb_builder.report import BuildReport
from ragflow_kb_builder.utils import ProcessedItem
from ragflow_kb_builder.vector_ingestion import BATCH_SIZE, EmbeddingClient
from ragflow_kb_builder.vector_text import CHUNK_SIZE, OVERLAP, prepared_text, split_text


class EmbeddingFixture(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        server = self.server
        server.calls.append((self.path, self.headers.get("Authorization"), data))
        rows = [{"index": i, "embedding": [float(i + 1), float(len(text))]}
                for i, text in reversed(list(enumerate(data["input"])))]
        status, payload = server.reply(len(server.calls), rows)
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class VectorIngestionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), EmbeddingFixture)
        self.server.calls = []
        self.server.reply = lambda _n, rows: (200, {"data": rows})
        worker = threading.Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(self.server.shutdown)
        self.embedding = EmbeddingConfig(f"http://127.0.0.1:{self.server.server_port}/v1", "fixture", "embed-only")
        self.target = KnowledgeAPIConfig("http://db.invalid", "db-only", "kb")
        self.store = Mock()
        self.store.reusable_chunks.return_value = {}
        store_factory = patch("ragflow_kb_builder.qdrant_store.QdrantStore", return_value=self.store)
        store_factory.start()
        self.addCleanup(store_factory.stop)
        self.config = SimpleNamespace(provider="qdrant", qdrant=self.target, embedding=self.embedding,
                                      paths=SimpleNamespace(report_dir=self.root), retrieval_test=SimpleNamespace(enabled=False))

    def make_item(self, logical="policies/handbook.md", sheet=None):
        return ProcessedItem(original_path="unused-original", processed_path=str(self.root / "prepared.md"),
                             source_type="document", sheet_name=sheet, meta_fields={"original_path": logical})

    def test_wire_order_and_malformed_responses(self):
        with closing(EmbeddingClient(self.embedding)) as client:
            self.assertEqual(client.embed(["first", "second"]), [[1, 5], [2, 6]])
            route, key, body = self.server.calls[-1]
            self.assertEqual((route, key, body["encoding_format"], body["model"]), ("/v1/embeddings", "Bearer embed-only", "float", "fixture"))
            self.assertEqual(body["input"], ["first", "second"])
            for bad in ([], [{"index": 2, "embedding": [1]}], [{"index": 0, "embedding": [float("nan")]}],
                        [{"index": 0, "embedding": [False]}], [{"index": 0, "embedding": [0]}]):
                self.server.reply = lambda _n, _rows: (200, {"data": bad})
                with self.subTest(bad=bad), self.assertRaises(ProviderError):
                    client.embed(["one"])
            for second in ({"index": 0, "embedding": [2]}, {"index": 1, "embedding": [2, 3]}):
                self.server.reply = lambda *_: (200, {"data": [{"index": 0, "embedding": [1]}, second]})
                with self.assertRaises(ProviderError):
                    client.embed(["one", "two"])
            self.server.reply = lambda *_: (403, {"message": "private document + embed-only"})
            with self.assertRaisesRegex(ProviderError, "HTTP 403") as error:
                client.embed(["private document"])
            self.assertNotIn("embed-only", str(error.exception))
            self.assertNotIn("private document", str(error.exception))

    def test_direct_build_replaces_a_b_a_even_without_wait_or_receipt_and_retrieves(self):
        item = self.make_item()
        path = Path(item.processed_path)
        for version in ("A", "B", "A"):
            path.write_text(version, encoding="utf-8")
            report = BuildReport(self.root)
            i = report.add_record(item.to_record())
            build_remote(self.config, report, [(i, item)], False)
            self.assertEqual((report.records[0]["parse_status"], report.records[0]["chunk_count"]), ("DONE", 1))
        calls = [c.args for c in self.store.replace.call_args_list]
        self.assertEqual(len({c[1] for c in calls}), 1)
        self.assertEqual([c[3][0].content for c in calls], ["A", "B", "A"])
        self.assertEqual(calls[0][3][0].chunk_id, calls[2][3][0].chunk_id)
        self.assertNotEqual(calls[0][3][0].chunk_id, calls[1][3][0].chunk_id)
        self.assertFalse((self.root / "receipts.sqlite3").exists())
        with closing(create_provider(self.config, logging.getLogger(__name__))) as client:
            self.store.search.return_value = [{"content": "A", "document_name": path.name, "score": .8}]
            self.assertEqual(client.retrieve("kb", "问题", 3), self.store.search.return_value)
            self.store.search.assert_called_once_with("kb", [1, 2], 3, calls[0][4])
            for other in (self.make_item("other/handbook.md"), self.make_item(sheet="other")):
                self.assertNotEqual(client.upload_item(other, "kb")["document_id"], calls[0][1])

    def test_failed_second_embedding_batch_leaves_store_untouched(self):
        item = self.make_item()
        Path(item.processed_path).write_text("x" * (BATCH_SIZE + 2) * CHUNK_SIZE, encoding="utf-8")
        self.server.reply = lambda n, rows: (200, {"data": rows}) if n == 1 else (503, {})
        with closing(create_provider(self.config, logging.getLogger(__name__))) as client:
            with self.assertRaisesRegex(ProviderError, "503"):
                client.upload_item(item, "kb")
        self.assertEqual(len(self.server.calls), 2)
        self.assertEqual(len(self.server.calls[0][2]["input"]), BATCH_SIZE)
        self.store.replace.assert_not_called()

    def test_only_missing_text_is_embedded_after_reordering_and_rebuild_bypasses_reuse(self):
        item = self.make_item()
        Path(item.processed_path).write_text("文档数据", encoding="utf-8")
        active = {}
        def lookup(dataset, doc, texts, model, budget):
            prior = active.get((dataset, doc, model), {})
            return {text: prior[text] for text in set(texts) if text in prior}
        def replace(dataset, doc, _name, chunks, model):
            active[dataset, doc, model] = {c.content: c.vector for c in chunks}
        self.store.reusable_chunks.side_effect = lookup
        self.store.replace.side_effect = replace
        variants = [["旧", "保留", "移动"], ["移动", "新", "保留", "保留"], ["移动", "新", "保留", "保留"],
                    ["旧", "保留", "移动"], ["旧", "保留", "移动"]]
        counts = []
        with patch("ragflow_kb_builder.vector_ingestion.split_text", side_effect=variants):
            for i in range(len(variants)):
                report = BuildReport(self.root)
                row = report.add_record(item.to_record())
                build_remote(self.config, report, [(row, item)], rebuild=i == 4)
                record = report.records[row]
                counts.append((record["embedded_chunk_count"], record["reused_chunk_count"]))
                self.assertEqual(sum(counts[-1]), record["chunk_count"])
        self.assertEqual(counts, [(3, 0), (1, 3), (0, 4), (1, 2), (3, 0)])
        self.assertEqual([body["input"] for _, _, body in self.server.calls],
                         [["旧", "保留", "移动"], ["新"], ["旧"], ["旧", "保留", "移动"]])
        self.assertEqual(self.store.reusable_chunks.call_count, 4)
        self.assertEqual(self.store.replace.call_count, 5)

    def test_new_and_reused_dimensions_must_agree_before_publication(self):
        item = self.make_item()
        Path(item.processed_path).write_text("sample", encoding="utf-8")
        self.store.reusable_chunks.return_value = {"existing": [0.1, 0.2, 0.3]}
        with closing(create_provider(self.config, logging.getLogger(__name__))) as client, \
                patch("ragflow_kb_builder.vector_ingestion.split_text", return_value=["existing", "changed"]):
            with self.assertRaisesRegex(ProviderError, "不同维度"):
                client.upload_item(item, "kb")
        self.assertEqual(self.server.calls[0][2]["input"], ["changed"])
        self.store.replace.assert_not_called()

    def test_embeddings_space_key_excludes_password_includes_model_and_endpoint(self):
        with closing(EmbeddingClient(self.embedding)) as first:
            for field, new in (("api_key", "different"), ("model", "different"), ("base_url", "https://different.invalid/v1")):
                parts = {**vars(self.embedding), field: new}
                with closing(EmbeddingClient(EmbeddingConfig(**parts))) as other:
                    self.assertEqual(first.model_key == other.model_key, field == "api_key")


class VectorTextTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_real_office_inputs_preserve_tables_sheets_and_slide_text(self):
        word = Document()
        word.add_paragraph("开始")
        word.add_table(1, 1).cell(0, 0).text = "中间"
        word.add_paragraph("结束")
        path = self.folder / "document.docx"
        word.save(path)
        self.assertEqual(prepared_text(path), "开始\n中间\n结束")
        workbook = Workbook()
        workbook.active.title = "一"
        workbook.active.append(["票号", "001"])
        workbook.create_sheet("二").append(["NA", "=1+2"])
        path = self.folder / "book.xlsx"
        workbook.save(path)
        self.assertEqual(prepared_text(path), "工作表　一\n票号\t001\n工作表　二\nNA\t=1+2")
        slides = Presentation()
        slide = slides.slides.add_slide(slides.slide_layouts[6])
        slide.shapes.add_textbox(0, 0, Inches(2), Inches(1)).text = "幻灯片"
        slide.shapes.add_table(1, 1, 0, Inches(1), Inches(2), Inches(1)).table.cell(0, 0).text = "表格"
        path = self.folder / "deck.pptx"
        slides.save(path)
        self.assertEqual(prepared_text(path), "幻灯片\n表格")

    def test_pdf_text_and_blank_scanned_document(self):
        writer = PdfWriter()
        page = writer.add_blank_page(width=200, height=200)
        path = self.folder / "guide.pdf"
        writer.write(path)
        with self.assertRaisesRegex(ValueError, "OCR"):
            prepared_text(path)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 10 10 Td (Actual PDF text) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
        writer.write(path)
        self.assertIn("Actual PDF text", prepared_text(path))
        stream.set_data(b"% drawing command\n" * 260_000)
        writer.write(path)
        with self.assertRaisesRegex(ValueError, "4 MiB"):
            prepared_text(path)

    def test_bounds_and_deterministic_overlap(self):
        text = "中" * (CHUNK_SIZE + 600)
        chunks = list(split_text(text))
        self.assertEqual(chunks[0], text[:CHUNK_SIZE])
        self.assertEqual(chunks[1], text[CHUNK_SIZE - OVERLAP:])
        path = self.folder / "handbook.md"
        path.write_bytes("制度\r\n正文".encode("gb18030"))
        self.assertEqual(prepared_text(path), "制度\n正文")
        with patch("ragflow_kb_builder.vector_text.MAX_CHARS", 3), self.assertRaisesRegex(ValueError, "拆分"):
            prepared_text(path)
        with patch("ragflow_kb_builder.vector_text.MAX_BYTES", 3), self.assertRaisesRegex(ValueError, "拆分"):
            prepared_text(path)
