"""Build report generation in JSON and Excel formats."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .utils import dump_json, ensure_dir, json_sanitize, now_iso
from .evaluation import evaluate_retrieval
from .artifacts import atomic_output
from .html_report import embedding_totals, write_html_report


REPORT_FIELDS = [
    "original_path",
    "processed_path",
    "source_type",
    "sheet_name",
    "classification",
    "classification_reason",
    "chunk_method",
    "document_id",
    "document_name",
    "upload_status",
    "parse_status",
    "progress",
    "progress_msg",
    "chunk_count",
    "token_count",
    "status",
    "error_message",
]


class BuildReport:
    """Accumulates detail records and writes final build reports."""

    def __init__(self, report_dir: str | Path, provider: str = "ragflow", mode: str = "build") -> None:
        self.report_dir = ensure_dir(report_dir)
        self.provider = provider
        self.mode = mode
        self.run_error = ""
        self._document_rows: dict[str, list[int]] = {}
        self.records: list[dict[str, Any]] = []
        self.scan_summary: dict[str, Any] = {}
        self.dataset: dict[str, Any] = {}

    def set_scan_summary(self, summary: dict[str, Any]) -> None:
        self.scan_summary = json_sanitize(summary)

    def set_dataset(self, dataset: dict[str, Any]) -> None:
        self.dataset = json_sanitize(dataset)

    def add_record(self, record: dict[str, Any]) -> int:
        normalized = {field: record.get(field) for field in REPORT_FIELDS}
        for key, value in record.items():
            if key not in normalized:
                normalized[key] = value
        self.records.append(json_sanitize(normalized))
        index = len(self.records) - 1
        if normalized.get("document_id"):
            self._document_rows.setdefault(str(normalized["document_id"]), []).append(index)
        return index

    def add_skipped_scanned_file(self, skipped: Any) -> int:
        return self.add_record(
            {
                "original_path": getattr(skipped, "path", None),
                "processed_path": None,
                "source_type": "unsupported",
                "sheet_name": None,
                "classification": "skipped",
                "classification_reason": getattr(skipped, "reason", None),
                "chunk_method": None,
                "status": "skipped",
                "error_message": getattr(skipped, "reason", None),
                "relative_path": getattr(skipped, "relative_path", None),
                "suffix": getattr(skipped, "suffix", None),
                "size": getattr(skipped, "size", None),
            }
        )

    def update_record(self, index: int, **updates: Any) -> None:
        if 0 <= index < len(self.records):
            if "document_id" in updates:
                old = self.records[index].get("document_id")
                if old:
                    self._document_rows[str(old)].remove(index)
                if updates["document_id"]:
                    self._document_rows.setdefault(str(updates["document_id"]), []).append(index)
            self.records[index].update(json_sanitize(updates))

    def update_by_document_id(self, document_id: str, **updates: Any) -> None:
        for index in self._document_rows.get(str(document_id), []):
            self.records[index].update(json_sanitize(updates))

    def summary(self) -> dict[str, Any]:
        parse_done = sum(1 for record in self.records if str(record.get("parse_status") or "").upper() == "DONE")
        parse_fail = sum(1 for record in self.records if str(record.get("parse_status") or "").upper()
                         in {"FAIL", "CANCEL", "PARSE_TRIGGER_FAILED", "POLL_FAILED", "NOT_INDEXED"})
        upload_success = sum(1 for record in self.records if record.get("upload_status") == "uploaded")
        upload_failed = sum(1 for record in self.records if record.get("upload_status") == "upload_failed")

        computed = {
            "provider": self.provider,
            "mode": self.mode,
            "run_error": self.run_error,
            "generated_at": now_iso(),
            "detail_record_count": len(self.records),
            "skipped_file_count": sum(1 for record in self.records if record.get("status") == "skipped"),
            "failed_file_count": sum(1 for record in self.records if record.get("status") == "failed"),
            "upload_success_count": upload_success,
            "upload_failed_count": upload_failed,
            "parse_done_count": parse_done,
            "parse_fail_count": parse_fail,
            "parse_timeout_count": sum(
                1 for record in self.records if str(record.get("parse_status") or "").upper() == "TIMEOUT"
            ),
            "split_sheet_count": sum(1 for record in self.records if record.get("sheet_name")),
        }
        return {**self.scan_summary, **computed, **embedding_totals(self.records)}

    def to_payload(self) -> dict[str, Any]:
        return {
            "summary": self.summary(),
            "dataset": self.dataset,
            "details": self.records,
        }

    def save(self, base_name: str = "build_report") -> tuple[Path, Path]:
        """Save JSON and Excel reports and return their paths."""
        import pandas as pd
        from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
        from openpyxl.styles import Font, PatternFill

        json_path = self.report_dir / f"{base_name}.json"
        xlsx_path = self.report_dir / f"{base_name}.xlsx"
        payload = self.to_payload()
        with atomic_output(json_path) as pending:
            dump_json(payload, pending)
        with atomic_output(self.report_dir / f"{base_name}.html") as pending:
            write_html_report(pending, self.records, provider=self.provider, mode=self.mode,
                              generated_at=payload["summary"]["generated_at"],
                              dataset=self.dataset.get("name") or self.dataset.get("id", ""), run_error=self.run_error)

        summary_items = [{"metric": key, "value": value} for key, value in payload["summary"].items()]
        detail_df = pd.DataFrame(payload["details"])
        if detail_df.empty:
            detail_df = pd.DataFrame(columns=REPORT_FIELDS)
        else:
            for field in REPORT_FIELDS:
                if field not in detail_df.columns:
                    detail_df[field] = None
            ordered_columns = REPORT_FIELDS + [col for col in detail_df.columns if col not in REPORT_FIELDS]
            detail_df = detail_df[ordered_columns]

        def printable(value):
            return ILLEGAL_CHARACTERS_RE.sub("", value) if isinstance(value, str) else value

        with atomic_output(xlsx_path) as pending, pd.ExcelWriter(pending, engine="openpyxl") as writer:
            detail_df = detail_df.map(printable)
            pd.DataFrame(summary_items).map(printable).to_excel(writer, sheet_name="summary", index=False)
            detail_df.to_excel(writer, sheet_name="details", index=False)
            for sheet in writer.sheets.values():
                sheet.freeze_panes = "B2"
                sheet.auto_filter.ref = sheet.dimensions
                for row in sheet.iter_rows():
                    for cell in row:
                        if cell.data_type == "f":
                            cell.data_type = "s"
                        if cell.row == 1:
                            cell.fill = PatternFill("solid", fgColor="263C43")
                            cell.font = Font(color="FFFFFF", bold=True)
                            sheet.column_dimensions[cell.column_letter].width = 36

        return json_path, xlsx_path


def save_retrieval_report(report_dir: str | Path, results: list[dict[str, Any]],
                          expected_sources: dict[str, list[str]] | None = None, top_k: int = 10) -> Path:
    """Save retrieval test results as JSON."""

    output = ensure_dir(report_dir) / "retrieval_report.json"
    payload = evaluate_retrieval(results, expected_sources or {}, top_k)
    with atomic_output(output) as pending:
        dump_json({"generated_at": now_iso(), **payload}, pending)
    return output
