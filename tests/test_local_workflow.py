"""Public CLI regressions for owned artifacts, preserved provenance and portable bundles."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook


CLI = Path(__file__).resolve().parents[1] / "build_kb.py"


class LocalWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.input = self.base / "input_files"
        self.input.mkdir()
        self.prepared = self.base / "processed"
        self.reports = self.base / "reports"
        self.config = self.base / "config.yaml"
        self.config.write_text("{}", encoding="utf-8")

    def cli(self, *args, expected=0):
        result = subprocess.run(
            [sys.executable, str(CLI), "--config", str(self.config), *args],
            cwd=self.base, env=dict(os.environ, PYTHONIOENCODING="utf-8"),
            capture_output=True, encoding="utf-8", errors="replace", timeout=25,
        )
        self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
        return result

    def records(self):
        return json.loads((self.reports / "preprocess_report.json").read_text(encoding="utf-8"))["details"]

    def test_repeat_cleanup_respects_user_files_and_removes_unmodified_obsolete_outputs(self):
        documents = self.prepared / "documents"
        documents.mkdir(parents=True)
        # A byte-identical preexisting file may be reused, but ownership must stay with its creator.
        (documents / "reused.md").write_text("pre-existing content", encoding="utf-8")
        (documents / "untracked.md").write_text("my copy", encoding="utf-8")
        for name, content in [("active.md", "keep"), ("editable.md", "generated"),
                              ("obsolete.md", "old"), ("reused.md", "pre-existing content")]:
            (self.input / name).write_text(content, encoding="utf-8")
        self.cli("--dry-run")
        (documents / "editable.md").write_text("user edit", encoding="utf-8")
        for name in ["editable.md", "obsolete.md", "reused.md"]:
            (self.input / name).unlink()
        self.cli("--dry-run")
        self.assertEqual({p.name for p in documents.iterdir()}, {
            "active.md", "editable.md", "reused.md", "untracked.md"
        })
        self.assertEqual((documents / "editable.md").read_text(encoding="utf-8"), "user edit")
        self.assertEqual((documents / "untracked.md").read_text(encoding="utf-8"), "my copy")
        self.assertEqual((documents / "reused.md").read_text(encoding="utf-8"), "pre-existing content")
        self.assertEqual([Path(r["processed_path"]).name for r in self.records()], ["active.md"])

    def test_bundle_repeat_and_restore_preserve_sheet_provenance_with_portable_paths(self):
        source_dir = self.input / "产品资料"
        source_dir.mkdir()
        source = source_dir / "服务手册.xlsx"
        book = Workbook()
        book.active.title = "规格"
        for row in [["编号", "库存", "单价"], *[[f"N{i}", i, 2*i] for i in range(6)]]:
            book.active.append(row)
        second = book.create_sheet("问答")
        second.append(["问题", "答案"])
        second.append(["如何安装", "通过设置菜单安装"])
        book.save(source)
        book.close()

        self.cli("--bundle")
        first = self.records()
        prepared = self.prepared.resolve()
        original_names = {Path(r["processed_path"]).resolve().relative_to(prepared).as_posix() for r in first}
        self.assertEqual({r["sheet_name"] for r in first}, {"规格", "问答"})
        self.assertEqual({r["classification"] for r in first}, {"excel_table", "excel_text"})

        self.cli("--bundle")
        self.assertEqual({Path(r["processed_path"]).resolve().relative_to(prepared).as_posix()
                          for r in self.records()}, original_names)
        self.assertEqual({p.relative_to(prepared).as_posix() for p in prepared.rglob("*")
                          if p.is_file() and not p.name.startswith(".")}, original_names)

        source.unlink()  # Only the prepared artifacts and their manifest are available.
        self.cli("--skip-preprocess", "--bundle")
        restored = {r["sheet_name"]: r for r in self.records()}
        self.assertEqual(set(restored), {"规格", "问答"})
        for original in first:
            actual = restored[original["sheet_name"]]
            for field in ["classification", "classification_reason", "original_path", "meta_fields", "chunk_method"]:
                self.assertEqual(actual[field], original[field], field)

        with ZipFile(self.reports / "documents.zip") as archive:
            raw = archive.read("manifest.jsonl").decode("utf-8")
            rows = [json.loads(line) for line in raw.splitlines()]
            self.assertEqual({r["sheet"] for r in rows}, {"规格", "问答"})
            self.assertNotIn(self.base.name, raw)
            self.assertEqual(set(archive.namelist()), {"manifest.jsonl", *(r["path"] for r in rows)})
            for record in rows:
                self.assertEqual(record["source"], "产品资料/服务手册.xlsx")
                member = PurePosixPath(record["path"])
                self.assertFalse(member.is_absolute() or PureWindowsPath(record["path"]).drive)
                self.assertNotIn("..", member.parts)
                self.assertNotIn("\\", record["path"])
                expected = Path(restored[record["sheet"]]["processed_path"]).read_bytes()
                self.assertEqual(archive.read(record["path"]), expected)

    def test_formula_like_name_in_excel_report_is_literal_text(self):
        name = "=2+2.unknown"
        (self.input / name).write_bytes(b"skipped file")
        self.cli("--dry-run")
        book = load_workbook(self.reports / "preprocess_report.xlsx", read_only=True, data_only=False)
        try:
            rows = list(book["details"].iter_rows())
            header = [c.value for c in rows[0]]
            filename = rows[1][header.index("relative_path")]
            self.assertEqual(filename.value, name)
            self.assertEqual(filename.data_type, "s")
        finally:
            book.close()

    def test_overlapping_directories_are_rejected_before_any_outputs_are_written(self):
        source = self.input / "intact.md"
        source.write_text("original", encoding="utf-8")
        self.config.write_text(json.dumps({"paths": {"processed_dir": "input_files/nested"}}), encoding="utf-8")
        self.cli("--dry-run", expected=2)
        self.assertEqual({p.name for p in self.base.iterdir()}, {"input_files", "config.yaml"})
        self.assertEqual(list(self.input.iterdir()), [source])
        self.assertEqual(source.read_text(encoding="utf-8"), "original")
