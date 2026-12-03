"""Read and filter completed desktop batch reports, including older batches."""

import csv
import json
from dataclasses import dataclass
from pathlib import Path

from .artifacts import atomic_output
from .html_report import display_record


@dataclass(frozen=True)
class Results:
    rows: list
    error: str
    provider: str
    offline: bool
    embedding_summary: str = ""


def read_results(directory: Path) -> Results:
    folder = Path(directory) / "reports"
    path = folder / "build_report.json"
    if not path.exists():
        path = folder / "preprocess_report.json"
    if not path.is_file():
        raise ValueError("此批次没有生成明细报告。可从批次的 logs 文件夹查看运行记录。")
    try:
        data = json.loads(path.read_bytes())
        summary = data["summary"]
        rows = [dict(display_record(record), artifact=record.get("processed_path"),
                     original=record.get("original_path")) for record in data["details"]]
        embedding = ""
        if "embedded_chunk_count" in summary and "reused_chunk_count" in summary:
            embedding = (f"已入库片段　新算 {summary['embedded_chunk_count']:,}　"
                         f"复用 {summary['reused_chunk_count']:,}")
        return Results(rows, str(summary.get("run_error") or ""), str(summary.get("provider") or ""),
                       summary.get("mode") == "dry_run", embedding)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError("明细报告内容不完整，请检查批次输出目录。") from exc


def filter_results(rows, group, query):
    query = query.strip().casefold()
    return [row for row in rows if (not group or row["group"] == group) and
            (not query or any(query in str(row.get(k) or "").casefold()
                              for k in ("source", "sheet", "output", "error", "reason", "id", "message", "label")))]


def issue_sources(results, items):
    """Map failed sheets and documents to the exact inputs of this run, once per source."""
    wanted = {row["original"] for row in results.rows if row["group"] == "issue" and row.get("original")}
    return tuple(item for item in items if (str(item.path) if item.path else item.relative_path) in wanted)


def preview_artifact(directory, row):
    from .desktop_preview import preview_source
    from .desktop_sources import SourceQueue

    path = Path(row.get("artifact") or "")
    root = Path(directory).absolute() / "processed"
    if ".." in path.parts or not path.is_absolute() or not path.is_relative_to(root):
        raise ValueError("此记录没有指向本批次的处理产物。")
    sources = SourceQueue()
    summary = sources.add_files([path])
    if not summary.added:
        reason = summary.skipped[0].reason if summary.skipped else "文件不可读取"
        raise ValueError(f"无法读取处理产物 · {reason}")
    item, = sources.items
    return item, preview_source(item)


def export_issues(path: Path, results: Results) -> None:
    def cell(value):
        value = str(value or "")
        # Keep filenames and messages literal when the CSV is opened in Excel.
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")) else value

    with atomic_output(path) as temporary:
        with temporary.open("w", encoding="utf-8-sig", newline="") as handle:
            out = csv.writer(handle)
            out.writerow(("来源", "工作表", "状态", "说明", "处理产物", "文档 ID"))
            if results.error:
                out.writerow(("", "", "批次异常", cell(results.error), "", ""))
            for row in results.rows:
                if row["group"] == "issue":
                    out.writerow(tuple(map(cell, (row["source"], row["sheet"], row["label"],
                                                   row["error"] or row["message"], row["output"], row["id"]))))
