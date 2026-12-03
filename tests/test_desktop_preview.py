"""Preview synthetic queue selections without reading or writing any user workspace."""

import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder import desktop_preview as preview
from ragflow_kb_builder.desktop_sources import SourceQueue


class PreviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.queue = SourceQueue()

    def add(self, name, data=None):
        path = self.root / name
        if data is not None:
            path.write_bytes(data)
        self.assertEqual(self.queue.add_files([path]).added, 1)
        return self.queue.items[-1]

    def test_paste_unicode_text_and_read_boundaries(self):
        self.queue.add_text("草稿", "原样保留\r\n第二行")
        with patch("os.open", side_effect=AssertionError("pasted content should stay in memory")):
            note = preview.preview_source(self.queue.items[0])
        self.assertEqual((note.title, note.text), ("草稿.txt", "原样保留\n第二行"))
        self.assertEqual(note.table_rows, ())
        # The byte budget cuts a multibyte character before its last byte.
        item = self.add("说明.md", ("中" * 15000).encode())
        self.assertEqual(preview.preview_source(item).text, "中" * preview.MAX_CHARS)
        utf16 = self.add("说明.txt", "带 BOM 的文字".encode("utf-16"))
        self.assertEqual(preview.preview_source(utf16).text, "带 BOM 的文字")

    def test_csv_quotes_newlines_encodings_and_bounds(self):
        rows = ['名称,"说明,含逗号","换\n行",4,5,6,7,8,不可见列']
        rows.extend(f"编号{i},有效" for i in range(1, 15))
        item = self.add("目录.csv", "\n".join(rows).encode("gb18030"))
        sample = preview.preview_source(item)
        self.assertIn("说明,含逗号", sample.text)
        self.assertIn("换 行", sample.text)
        self.assertNotIn("不可见列", sample.text)
        self.assertNotIn("编号12", sample.text)
        self.assertEqual(len(sample.text.splitlines()), preview.ROWS)
        self.assertEqual(sample.table_rows[0], ("名称", "说明,含逗号", "换\n行", "4", "5", "6", "7", "8"))
        self.assertEqual(len(sample.table_rows), preview.ROWS)

    def test_xlsx_first_visible_sheet_and_sparse_cells(self):
        path = self.root / "排班.xlsx"
        workbook = Workbook()
        workbook.active["A1"] = "隐藏"
        sheet = workbook.create_sheet("本周")
        workbook.active = 1
        workbook.worksheets[0].sheet_state = "hidden"
        sheet["A1"], sheet["C1"], sheet["I1"] = "班组", "轮次", "超列"
        sheet["A2"], sheet["C2"] = "夜班", "=1+1"
        workbook.save(path)
        original = path.read_bytes()
        sample = preview.preview_source(self.add(path.name))
        self.assertIn("本周", sample.detail)
        self.assertIn("班组  │    │  轮次", sample.text)
        self.assertIn("=1+1", sample.text)
        self.assertNotIn("隐藏", sample.text)
        self.assertNotIn("超列", sample.text)
        self.assertEqual(sample.table_rows, (("班组", "", "轮次"), ("夜班", "", "=1+1")))
        self.assertEqual(path.read_bytes(), original)

    def test_shared_strings_and_relationship_target(self):
        path = self.root / "共享字符串.xlsx"
        with ZipFile(path, "w") as package:
            package.writestr("xl/workbook.xml", '<book xmlns:r="urn:rel"><sheet name="财务" r:id="r7"/></book>')
            package.writestr("xl/_rels/workbook.xml.rels", '<links><Relationship Id="r7" Target="worksheets/custom.xml"/></links>')
            package.writestr("xl/worksheets/custom.xml", '<sheet><row r="7"><c r="B7" t="s"><v>1</v></c></row></sheet>')
            package.writestr("xl/sharedStrings.xml", "<sst><si><t>跳过</t></si><si><r><t>固定</t></r><r><t>资产</t></r></si></sst>")
        sample = preview.preview_source(self.add(path.name))
        self.assertIn("固定资产", sample.text)
        self.assertNotIn("跳过", sample.text)

    def test_word_body_order_and_unrelated_media_is_never_opened(self):
        path = self.root / "章程.docx"
        doc = Document()
        doc.add_paragraph("开始\t细则")
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "审批节点"
        doc.add_paragraph("结束")
        doc.save(path)
        with ZipFile(path, "a") as archive:
            archive.writestr("word/media/large.bin", b"m" * 2_000_000)
        names = []
        original_open = ZipFile.open
        def capture(book, info, *args, **kwargs):
            names.append(info.filename)
            return original_open(book, info, *args, **kwargs)
        with patch.object(ZipFile, "open", capture):
            sample = preview.preview_source(self.add(path.name))
        self.assertEqual(names, ["word/document.xml"])
        self.assertEqual(sample.text, "开始\t细则\n审批节点\n结束")

    def test_powerpoint_obeys_slide_order(self):
        path = self.root / "演示.pptx"
        with ZipFile(path, "w") as package:
            package.writestr("ppt/presentation.xml", '<presentation xmlns:r="urn:rel"><sldId id="25" r:id="r2"/><sldId id="24" r:id="r1"/></presentation>')
            package.writestr("ppt/_rels/presentation.xml.rels", '<links><Relationship Id="r1" Target="slides/slide1.xml"/><Relationship Id="r2" Target="slides/slide2.xml"/></links>')
            for i in (1, 2):
                package.writestr(f"ppt/slides/slide{i}.xml", f"<slide><p><t>页 {i}</t></p></slide>")
        self.assertEqual(preview.preview_source(self.add(path.name)).text, "页 2")

    def test_byte_limit_metadata_only_and_stale_selection(self):
        pdf = self.add("手册.pdf", b"pretend")
        with patch("os.open", side_effect=AssertionError("no PDF body access is needed")):
            self.assertIn("文件信息", preview.preview_source(pdf).detail)
        path = self.root / "范围.docx"
        with ZipFile(path, "w") as archive:
            archive.writestr("word/document.xml", "<doc><p><t>可见</t></p><p><t>" + "x" * preview.XML_BYTES +
                             "</t></p><p><t>太远</t></p></doc>")
        item = self.add(path.name)
        self.assertEqual(preview.preview_source(item).text, "可见")
        path.write_bytes(b"updated")
        with self.assertRaisesRegex(ValueError, "重新添加"):
            preview.preview_source(item)
        broken = self.add("损坏.xlsx", b"bad archive")
        with self.assertRaisesRegex(ValueError, "文档结构"):
            preview.preview_source(broken)
