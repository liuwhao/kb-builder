"""Measure an offline CLI build with synthetic inputs, including ZIP and reports."""

import argparse
import csv
import io
import json
import platform
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook


PROJECT = Path(__file__).resolve().parents[1]


def generate(inputs: Path, markdown: int, sheets: int, rows: int) -> set[str]:
    inputs.mkdir()
    sources = set()
    for index in range(markdown):
        relative = f"team-{index // 100:02}/guide-{index}.md"
        path = inputs / relative
        path.parent.mkdir(exist_ok=True)
        path.write_text(f"# Guide {index}\n\nKnowledge base procedure {index}.\n", encoding="utf-8")
        sources.add(relative)
    for index in range(sheets):
        name = f"catalog-{index}.csv"
        with (inputs / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["Product", "Quantity"])
            writer.writerows((f"sku-{n}", str(n)) for n in range(rows))
        sources.add(name)
    return sources


def verify_table(bundle: ZipFile, member: str, source_type: str, source: Path) -> None:
    with source.open(encoding="utf-8", newline="") as stream:
        expected = list(csv.reader(stream))
    if source_type == "excel_table":
        with closing(load_workbook(io.BytesIO(bundle.read(member)), read_only=True, data_only=True)) as book:
            actual = [list(row) for row in book.active.values]
        if actual != expected:
            raise ValueError(f"Unexpected table values in {source.name}")
    elif source_type == "excel_text":
        text = "\n".join(bundle.read(member).decode("utf-8").splitlines())
        header, *rows = expected
        lines = [header, ["---", "---"], *rows]
        table = "\n".join("| " + " | ".join(row) + " |" for row in lines)
        if table not in text:
            raise ValueError(f"Unexpected Markdown rows in {source.name}")
    else:
        raise ValueError(f"Unexpected source type for {source.name}: {source_type}")


def verify(root: Path, sources: set[str]) -> None:
    with ZipFile(root / "reports" / "documents.zip") as bundle:
        manifest = [json.loads(line) for line in bundle.read("manifest.jsonl").splitlines()]
        if len(manifest) != len(sources) or {entry["source"] for entry in manifest} != sources:
            raise ValueError("The manifest does not match the generated source files")
        if len(set(entry["path"] for entry in manifest)) != len(sources):
            raise ValueError("Duplicate archive member paths")
        for entry in manifest:
            source = root / "input_files" / entry["source"]
            if source.suffix == ".csv":
                verify_table(bundle, entry["path"], entry["source_type"], source)
            elif bundle.read(entry["path"]) != source.read_bytes():
                raise ValueError(f"Document bytes changed: {source.name}")
    reports = root / "reports"
    for extension in ("html", "json", "xlsx"):
        if not (reports / f"preprocess_report.{extension}").is_file():
            raise ValueError(f"Missing {extension} report")
    summary = json.loads((reports / "preprocess_report.json").read_text(encoding="utf-8"))["summary"]
    if summary["failed_file_count"] or summary["detail_record_count"] != len(sources):
        raise ValueError("Incomplete preprocessing report")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--markdown", type=int, default=1000, help="Number of native Markdown files")
    parser.add_argument("--csv", type=int, default=100, help="Number of CSV files")
    parser.add_argument("--rows", type=int, default=20, help="Data rows per CSV, excluding the header")
    args = parser.parse_args()
    if min(args.markdown, args.csv) < 0 or args.rows < 1 or args.markdown + args.csv < 1:
        parser.error("Use non-negative file counts, at least one file, and a positive row count")
    with tempfile.TemporaryDirectory(prefix="kb-benchmark-") as temporary:
        root = Path(temporary)
        sources = generate(root / "input_files", args.markdown, args.csv, args.rows)
        config = root / "benchmark.yaml"
        config.write_text("{}\n", encoding="utf-8")
        started = time.perf_counter()
        result = subprocess.run(
            [sys.executable, str(PROJECT / "build_kb.py"), "--config", str(config), "--bundle"],
            cwd=root, capture_output=True,
        )
        elapsed = time.perf_counter() - started
        if result.returncode:
            sys.stderr.buffer.write(result.stderr[-16_384:])
            return result.returncode
        verify(root, sources)
        print(json.dumps({
            "python": platform.python_version(),
            "os": platform.system(),
            "markdown_files": args.markdown,
            "csv_files": args.csv,
            "rows_per_csv": args.rows,
            "verified_artifacts": len(sources),
            "cli_wall_seconds": round(elapsed, 3),
        }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
