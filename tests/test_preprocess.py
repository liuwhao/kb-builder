"""Exercise the public preprocessors with synthetic files and no remote service."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from openpyxl import Workbook, load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.config import ExcelConfig, WordConfig
from ragflow_kb_builder.excel_processor import process_spreadsheet_file
from ragflow_kb_builder.file_scanner import scan_files
from ragflow_kb_builder.utils import ProcessedItem, ambiguous_remote_names
from ragflow_kb_builder.word_processor import process_document_file, process_word_file


class PreprocessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "input"
        self.root.mkdir()
        self.output = self.root.parent / "processed"

    def write(self, relative, data=b"text"):
        target = self.root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def spreadsheet(self, **options):
        files, _ = scan_files(self.root)
        return process_spreadsheet_file(files[0], self.output, ExcelConfig(**options))

    def test_scan_filters_and_native_formats(self):
        for path in ("handbook.PDF", "deck.pptx", "qa.md", "readme.txt", "archive.txt", ".config/.env",
                     "~$draft.docx", "old/deep/note.txt", "extra.zip"):
            self.write(path)
        self.write("large.xlsx", b"12345")
        self.write("empty.txt", b"")
        files, skipped = scan_files(self.root, max_file_bytes=4, exclude_patterns=["old", "archive.*"])
        self.assertEqual({f.relative_path for f in files}, {"handbook.PDF", "deck.pptx", "qa.md", "readme.txt"})
        self.assertEqual({f.file_type for f in files}, {"document"})
        reasons = {x.relative_path: x.reason for x in skipped}
        self.assertEqual(set(reasons), {"large.xlsx", "empty.txt", "archive.txt", "old", "~$draft.docx", ".config", "extra.zip"})
        self.assertIn("4 bytes", reasons["large.xlsx"])

    def test_native_documents_with_colliding_flattened_names(self):
        for path in ("one_two/guide.md", "one/two_guide.md"):
            self.write(path, path.encode("ascii"))
        files, _ = scan_files(self.root)
        items = [process_document_file(f, self.output, "naive") for f in files]
        self.assertEqual(len({Path(i.processed_path).name for i in items}), 2)
        for f, item in zip(files, items):
            self.assertEqual(Path(item.processed_path).read_bytes(), f.path.read_bytes())
            self.assertEqual(item.meta_fields["original_path"], f.relative_path)
            self.assertEqual(item.chunk_method, "naive")

    def test_docx_body_order_single_row_table_and_duplicate_column_names(self):
        doc = Document()
        doc.add_heading("Introduction", level=1)
        table = doc.add_table(rows=2, cols=2)
        for row, values in zip(table.rows, [("Field", "Field"), ("A|1", "B")]):
            for cell, text in zip(row.cells, values):
                cell.text = text
        doc.add_paragraph("Conclusion")
        doc.add_table(rows=1, cols=1).cell(0, 0).text = "Standalone"
        doc.save(self.root / "guide.docx")
        files, _ = scan_files(self.root)
        config = WordConfig(mode="convert_to_markdown")
        first = process_word_file(files[0], self.output, config)
        second = process_word_file(files[0], self.output, config)
        md = Path(first.processed_path).read_text(encoding="utf-8")
        self.assertLess(md.index("# Introduction"), md.index(r"A\|1"))
        self.assertLess(md.index(r"A\|1"), md.index("Conclusion"))
        self.assertIn("Standalone", md)
        self.assertEqual(md, Path(second.processed_path).read_text(encoding="utf-8"))
        self.assertEqual(first.processed_path, second.processed_path)
        self.assertTrue(first.output_created)
        self.assertFalse(second.output_created)

    def test_csv_literals_are_not_missing_codes_numbers_or_formulas(self):
        self.write("catalog.csv", "Part,Amount\n001,NA\n002,N/A\n003,NULL\n004,=1+2\n005,#REF!\n".encode("utf-16"))
        item, = self.spreadsheet()
        self.assertEqual(item.source_type, "excel_table")
        workbook = load_workbook(item.processed_path)
        self.addCleanup(workbook.close)
        sheet = workbook.active
        self.assertEqual(list(sheet.values)[1:], [
            ("001", "NA"), ("002", "N/A"), ("003", "NULL"), ("004", "=1+2"), ("005", "#REF!")
        ])
        self.assertEqual(sheet["B5"].data_type, "s")
        self.assertEqual(sheet["B6"].data_type, "s")

    def test_workbook_preserves_uncached_formulas_and_single_row_notes(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "Metrics"
        sheet.append(["metric", "value", "optional"])
        sheet.append(["day", "=1+2"])
        note = workbook.create_sheet("Notes")
        note["A1"] = "Only surviving note"
        workbook.create_sheet("Empty")
        workbook.save(self.root / "metrics.xlsx")
        items = self.spreadsheet(fill_merged_cells=False)
        self.assertEqual([i.status for i in items], ["processed", "processed", "skipped"])
        self.assertIn("=1+2", Path(items[0].processed_path).read_text(encoding="utf-8"))
        self.assertIn("optional", Path(items[0].processed_path).read_text(encoding="utf-8"))
        self.assertIn("Only surviving note", Path(items[1].processed_path).read_text(encoding="utf-8"))
        active_only = self.spreadsheet(split_sheets=False)
        self.assertEqual([i.status for i in active_only], ["processed", "skipped", "skipped"])
        self.assertIn("split_sheets", active_only[1].error_message)

    def test_partial_copy_does_not_leave_an_upload_candidate(self):
        self.write("draft.pdf")
        files, _ = scan_files(self.root)
        def failing_copy(source, target):
            target.write_bytes(b"partial")
            raise OSError("disk full")
        with self.assertLogs("ragflow_kb_builder", "ERROR"), patch(
            "ragflow_kb_builder.word_processor.shutil.copy2", side_effect=failing_copy
        ):
            item = process_document_file(files[0], self.output, "naive")
        self.assertEqual(item.status, "failed")
        self.assertIsNone(item.processed_path)
        self.assertEqual(list((self.output / "documents").iterdir()), [])

    def test_case_insensitive_remote_name_collision_ignores_repeated_paths(self):
        def item(path):
            return ProcessedItem("source", str(self.output / path), "document")
        items = [item("word/Guide.md"), item("documents/guide.md"), item("excel_text/faq.md"),
                 item("excel_text/faq.md"), ProcessedItem("empty", None, "word", status="skipped")]
        self.assertEqual(ambiguous_remote_names(items), {"guide.md"})

    def test_csv_with_excessive_xlsx_cell_length_is_exported_in_full(self):
        long_text = "x" * 33_000
        self.write("catalog.csv", f"id,value\n1,{long_text}\n2,y\n3,y\n4,y\n5,y\n".encode("utf-8"))
        item, = self.spreadsheet()
        self.assertEqual(item.source_type, "excel_text")
        self.assertIn("XLSX", item.classification_reason)
        self.assertIn(long_text, Path(item.processed_path).read_text(encoding="utf-8"))

    def test_reuse_xlsx_across_package_metadata_and_changed_inputs(self):
        from zipfile import ZipFile

        source = self.write("rates.csv", b"SKU,Price\n001,123\n002,200\n")
        first, = self.spreadsheet(min_rows_for_table=2)
        path = Path(first.processed_path)
        with ZipFile(path) as original:
            members = {name: original.read(name) for name in original.namelist()}
        with ZipFile(path, "w") as rewritten:
            for name, payload in members.items():
                rewritten.writestr(name, payload + b"\n" if name == "docProps/core.xml" else payload)
        replay, = self.spreadsheet(min_rows_for_table=2)
        self.assertEqual(replay.processed_path, first.processed_path)
        self.assertFalse(replay.output_created)
        source.write_bytes(source.read_bytes().replace(b"123", b"456"))
        changed, = self.spreadsheet(min_rows_for_table=2)
        self.assertNotEqual(first.processed_path, changed.processed_path)
        self.assertTrue(changed.output_created)
        replay_changed, = self.spreadsheet(min_rows_for_table=2)
        self.assertEqual(changed.processed_path, replay_changed.processed_path)
        self.assertFalse(replay_changed.output_created)

    def test_preexisting_link_never_reused_as_output(self):
        source = self.write("guide.txt")
        group = self.output / "documents"
        group.mkdir(parents=True)
        try:
            (group / "guide.txt").symlink_to(source)
        except OSError as exc:
            self.skipTest(f"Creating a symlink is unavailable: {exc}")
        files, _ = scan_files(self.root)
        item = process_document_file(files[0], self.output, "naive")
        self.assertNotEqual(Path(item.processed_path).resolve(), source)
        self.assertTrue(item.output_created)


if __name__ == "__main__":
    unittest.main()
