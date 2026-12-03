"""Generate a portable, searchable snapshot of one ingestion run."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path, PureWindowsPath
from typing import Any


def embedding_totals(records: list[dict]) -> dict[str, int]:
    """Only completed vector publications carry measured counts. Older reports omit them."""
    keys = ("embedded_chunk_count", "reused_chunk_count")
    measured = [row for row in records if all(type(row.get(key)) is int and row[key] >= 0 for key in keys)]
    return {key: sum(row[key] for row in measured) for key in keys} if measured else {}


def record_outcome(record: dict[str, Any]) -> tuple[str, str]:
    status = str(record.get("status") or "").lower()
    upload = str(record.get("upload_status") or "").lower()
    parse = str(record.get("parse_status") or "").upper()

    if parse == "TIMEOUT":
        return "issue", "等待超时"
    if parse == "POLL_FAILED":
        return "issue", "状态查询失败"
    if parse == "NOT_INDEXED":
        return "issue", "同名文档未解析"
    if parse in {"CANCEL", "CANCELED", "CANCELLED"}:
        return "issue", "解析取消"
    if parse in {"FAIL", "FAILED", "PARSE_TRIGGER_FAILED", "ERROR"}:
        return "issue", "解析失败"
    if upload == "upload_failed":
        return "issue", "上传失败"
    if status == "failed":
        return "issue", "处理失败"
    if upload == "skipped_duplicate":
        return "skip", "重复跳过"
    if status == "skipped":
        return "skip", "已跳过"
    if record.get("error_message"):
        return "issue", "需要检查"
    if parse == "DONE":
        return "done", "解析完成"
    if parse in {"RUNNING", "INDEXING"}:
        return "submit", "解析中"
    if parse == "TRIGGERED":
        return "submit", "已提交"
    if upload == "resumed":
        return "submit", "已恢复任务"
    if upload == "uploaded":
        return "submit", "已上传"
    if parse or upload:
        return "other", "待确认"
    if status == "processed":
        return "ready", "已预处理"
    return "other", "待确认"


def display_record(record: dict[str, Any]) -> dict[str, Any]:
    meta = record.get("meta_fields") or {}
    source = record.get("display_source") or record.get("relative_path") or meta.get("original_path") or record.get("original_path")
    source = str(source or record.get("document_name") or "未命名文件")
    # The same JSON can originate on Windows and be rendered on Linux.
    path = PureWindowsPath(source)
    short_source = path.name if path.anchor else path.as_posix()
    group, label = record_outcome(record)

    return {
        "name": path.name or short_source,
        "source": short_source,
        "sheet": record.get("sheet_name"),
        "ext": path.suffix.lstrip(".").upper(),
        "output": PureWindowsPath(str(record.get("processed_path") or "")).name,
        "kind": record.get("classification") or record.get("source_type"),
        "method": record.get("chunk_method"),
        "chunks": record.get("chunk_count"),
        "embedded": record.get("embedded_chunk_count"),
        "reused": record.get("reused_chunk_count"),
        "tokens": record.get("token_count"),
        "id": record.get("document_id"),
        "group": group,
        "label": label,
        "reason": record.get("classification_reason"),
        "error": record.get("error_message"),
        "message": record.get("progress_msg"),
        "upload": record.get("upload_status"),
        "parse": record.get("parse_status"),
    }


def write_html_report(
    path: Path,
    records: list[dict[str, Any]],
    *,
    provider: str = "",
    mode: str = "",
    dataset: str = "",
    generated_at: str = "",
    run_error: str = "",
) -> Path:
    """Write one offline HTML report with a bounded, paginated browser view."""

    payload = {
        "provider": provider,
        "mode": mode,
        "dataset": dataset,
        "generated": generated_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        "runError": run_error,
        "embedding": embedding_totals(records),
        "records": [display_record(record) for record in records],
    }
    # The HTML parser recognizes script end tags even inside JSON strings.
    data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).replace("<", r"\u003c")
    template = Path(__file__).with_name("report_template.html").read_text(encoding="utf-8")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(template.replace("<!-- REPORT_DATA -->", data), encoding="utf-8")
    return path
