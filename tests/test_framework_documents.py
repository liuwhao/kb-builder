"""Provenance survives bundle-to-document conversion, including Office tables."""

import json
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document
from openpyxl import Workbook

from examples.framework_documents import iter_bundle_text, langchain_documents, llamaindex_documents


class FrameworkTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.bundle = Path(directory.name) / "documents.zip"

    def write_bundle(self, files):
        manifest = []
        with ZipFile(self.bundle, "w") as bundle:
            for name, data, fields in files:
                path = f"documents/{len(manifest) + 1:06d}/{name}"
                manifest.append({"path": path, "source": name, **fields})
                bundle.writestr(path, data)
            bundle.writestr("manifest.jsonl", "\n".join(json.dumps(row) for row in manifest))

    def test_portable_formats_and_lineage(self):
        doc = Document()
        doc.add_paragraph("开始")
        doc.add_table(1, 1).cell(0, 0).text = "中间的表格"
        doc.add_paragraph("结束")
        word = BytesIO()
        doc.save(word)
        workbook = Workbook()
        workbook.active.append(["代码", "人数"])
        workbook.active.append(["X,1", 0])
        excel = BytesIO()
        workbook.save(excel)
        workbook.close()
        self.write_bundle([
            ("note.md", b"\xef\xbb\xbf# Intro", {"sheet": None}),
            ("sheet.xlsx", excel.getvalue(), {"source": "resources/人员.xlsx", "sheet": "轮班", "chunk_method": "table"}),
            ("doc.docx", word.getvalue(), {}),
        ])
        note, sheet, narrative = list(iter_bundle_text(self.bundle))
        self.assertEqual(note[0], "# Intro")
        self.assertNotIn("sheet", note[1])
        self.assertIn('"X,1",0', sheet[0])
        self.assertEqual(sheet[1], {"path": "documents/000002/sheet.xlsx", "sheet": "轮班", "worksheet": "Sheet",
                                    "source": "resources/人员.xlsx", "chunk_method": "table"})
        self.assertEqual(narrative[0].splitlines(), ["开始", "中间的表格", "结束"])

    def test_empty_input_gives_member_name(self):
        self.write_bundle([("empty.txt", b"\n", {})])
        with self.assertRaisesRegex(ValueError, "empty.txt"):
            list(iter_bundle_text(self.bundle))

    def test_native_langchain_document(self):
        try:
            from langchain_core.documents import Document as NativeDocument
        except ModuleNotFoundError:
            self.skipTest("langchain-core is optional")
        self.write_bundle([("example.txt", b"abc", {})])
        doc, = langchain_documents(self.bundle)
        self.assertIsInstance(doc, NativeDocument)
        self.assertEqual(doc.page_content, "abc")
        self.assertEqual(doc.metadata["source"], "example.txt")

    def test_native_llamaindex_document(self):
        try:
            from llama_index.core import Document as NativeDocument
        except ModuleNotFoundError:
            self.skipTest("llama-index-core is optional")
        self.write_bundle([("example.txt", b"xyz", {})])
        doc, = llamaindex_documents(self.bundle)
        self.assertIsInstance(doc, NativeDocument)
        self.assertEqual(doc.text, "xyz")
        self.assertEqual(doc.metadata["source"], "example.txt")

    def test_slide_number_and_text(self):
        try:
            from pptx import Presentation
        except ModuleNotFoundError:
            self.skipTest("python-pptx is optional")
        deck = Presentation()
        deck.slides.add_slide(deck.slide_layouts[6])
        slide = deck.slides.add_slide(deck.slide_layouts[0])
        slide.shapes.title.text = "第二页"
        data = BytesIO()
        deck.save(data)
        self.write_bundle([("overview.pptx", data.getvalue(), {})])
        passage, = iter_bundle_text(self.bundle)
        self.assertEqual(passage[1]["slide"], 2)
        self.assertIn("第二页", passage[0])

    def test_image_only_pdf_flags_ocr(self):
        try:
            from pypdf import PdfWriter
        except ModuleNotFoundError:
            self.skipTest("pypdf is optional")
        data = BytesIO()
        with PdfWriter() as pdf:
            pdf.add_blank_page(200, 200)
            pdf.write(data)
        self.write_bundle([("scan.pdf", data.getvalue(), {})])
        with self.assertRaisesRegex(ValueError, "OCR"):
            list(iter_bundle_text(self.bundle))
