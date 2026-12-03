import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.desktop_results import Results, export_issues, filter_results, issue_sources, preview_artifact, read_results
from ragflow_kb_builder.desktop_sources import SourceQueue


class ResultTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.batch = Path(tmp.name)
        self.reports = self.batch / "reports"
        self.reports.mkdir()

    def test_filter_partial_failure_and_export_only_issues(self):
        rows = [
            {"display_source": "文档/轮班.xlsx", "sheet_name": "周五", "parse_status": "DONE"},
            {"display_source": "文档/轮班.xlsx", "sheet_name": "夜间", "parse_status": "TIMEOUT",
             "error_message": "=example", "document_id": "ID-123"},
            {"display_source": "手册.docx", "status": "skipped"},
        ]
        report = {"summary": {"provider": "ragflow", "run_error": "网络断开"}, "details": rows}
        (self.reports / "build_report.json").write_text(json.dumps(report), encoding="utf8")
        result = read_results(self.batch)
        self.assertEqual([r["sheet"] for r in filter_results(result.rows, "issue", "id-123")], ["夜间"])
        self.assertEqual(len(filter_results(result.rows, "", "轮班")), 2)
        export_issues(self.batch / "issues.csv", result)
        with (self.batch / "issues.csv").open(encoding="utf-8-sig", newline="") as f:
            header, run, problem = list(csv.reader(f))
        self.assertEqual(run[2:4], ["批次异常", "网络断开"])
        self.assertEqual(problem[:4], ["文档/轮班.xlsx", "夜间", "等待超时", "'=example"])

    def test_missing_report_and_preview_boundaries(self):
        with self.assertRaisesRegex(ValueError, "没有生成"):
            read_results(self.batch)
        output = self.batch / "processed" / "documents" / "notes.md"
        output.parent.mkdir(parents=True)
        output.write_text("产物正文", encoding="utf8")
        item, sample = preview_artifact(self.batch, {"artifact": str(output)})
        self.assertEqual(item.name, "notes.md")
        self.assertEqual(sample.text, "产物正文")
        for candidate in (self.batch / "outside.md", Path("relative.md"), output.parent / ".." / "elsewhere.md"):
            with self.assertRaisesRegex(ValueError, "本批次"):
                preview_artifact(self.batch, {"artifact": str(candidate)})

    def test_failed_sheets_select_only_their_originals(self):
        sources = SourceQueue()
        for name in ("A", "B", "C"):
            folder = self.batch / name
            folder.mkdir()
            (folder / "表.csv").write_text("a,b", encoding="utf8")
            sources.add_folder(folder)
        sources.add_text("手写", "正文")
        a, b, c, note = sources.items
        rows = [{"group": group, "original": original} for group, original in (
            ("issue", str(a.path)), ("issue", str(a.path)), ("done", str(b.path)),
            ("skip", str(c.path)), ("issue", note.relative_path))]
        self.assertEqual(issue_sources(Results(rows, "", "ragflow", False), sources.items), (a, note))
