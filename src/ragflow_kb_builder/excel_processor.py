"""Excel and CSV preprocessing: split sheets, clean tables, classify, and export."""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import load_workbook

from .classifier import SheetClassification, classify_excel_sheet
from .config import ExcelConfig
from .file_scanner import ScannedFile
from .utils import (
    ProcessedItem,
    dataframe_to_markdown,
    ensure_dir,
    normalize_cell,
    safe_filename,
    safe_stem_from_relative,
    publish_artifact,
)

logger = logging.getLogger(__name__)


def _normalize_dataframe(raw_df: pd.DataFrame) -> pd.DataFrame:
    if hasattr(raw_df, "map"):
        return raw_df.map(normalize_cell)
    return raw_df.applymap(normalize_cell)


def _is_numeric_like(value: Any) -> bool:
    if value is None or pd.isna(value):
        return False
    if isinstance(value, (int, float)):
        return True
    text = str(value).strip()
    if not text:
        return False
    return bool(re.fullmatch(r"[-+]?\d+(\.\d+)?%?", text))


def _is_reasonable_header(row: pd.Series) -> bool:
    values = [value for value in row.tolist() if not pd.isna(value)]
    if not values:
        return False
    non_empty_ratio = len(values) / max(1, len(row))
    texts = [str(value).strip() for value in values]
    unique_ratio = len(set(texts)) / max(1, len(texts))
    numeric_ratio = sum(1 for value in values if _is_numeric_like(value)) / max(1, len(values))
    long_ratio = sum(1 for text in texts if len(text) > 80) / max(1, len(texts))
    return non_empty_ratio >= 0.5 and unique_ratio >= 0.7 and numeric_ratio <= 0.4 and long_ratio <= 0.3


def _dedupe_columns(columns: list[Any]) -> list[str]:
    result: list[str] = []
    used: set[str] = set()
    for index, value in enumerate(columns, start=1):
        if value is None or pd.isna(value) or not str(value).strip():
            base = f"column_{index}"
        else:
            base = re.sub(r"\s+", " ", str(value).replace("\r", " ").replace("\n", " ")).strip()
        name = base
        counter = 1
        while name in used:
            counter += 1
            name = f"{base}_{counter}"
        used.add(name)
        result.append(name)
    return result


def _clean_sheet(raw_df: pd.DataFrame, excel_config: ExcelConfig) -> pd.DataFrame:
    """Clean a raw sheet DataFrame and infer a reasonable header."""

    df = _normalize_dataframe(raw_df)
    if excel_config.remove_empty_rows:
        df = df.dropna(axis=0, how="all")
    if excel_config.remove_empty_cols:
        df = df.dropna(axis=1, how="all")
    df = df.reset_index(drop=True)

    if df.empty or df.shape[1] == 0:
        return pd.DataFrame()

    first_row = df.iloc[0]
    if len(df) > 1 and _is_reasonable_header(first_row):
        df.attrs["original_headers"] = first_row.tolist()
        columns = _dedupe_columns(first_row.tolist())
        df = df.iloc[1:].reset_index(drop=True)
    else:
        columns = [f"column_{index}" for index in range(1, df.shape[1] + 1)]

    df.columns = columns
    if excel_config.remove_empty_rows:
        df = df.dropna(axis=0, how="all")
    return df.reset_index(drop=True)


def _fill_merged_cells(worksheet: Any) -> None:
    """Fill merged-cell ranges with the top-left value before reading values."""

    for merged_range in list(worksheet.merged_cells.ranges):
        min_col, min_row, max_col, max_row = merged_range.bounds
        value = worksheet.cell(row=min_row, column=min_col).value
        worksheet.unmerge_cells(str(merged_range))
        for row in range(min_row, max_row + 1):
            for col in range(min_col, max_col + 1):
                worksheet.cell(row=row, column=col).value = value


def _xlsx_rows(worksheet: Any, path: Path) -> Iterator[list[Any]]:
    # Excel stores formulas and their cached values separately. A workbook
    # saved without recalculation may have no cache at all.
    with ExitStack() as resources:
        cached_rows = None
        for row_number, row in enumerate(worksheet.iter_rows(), start=1):
            if cached_rows is None and any(cell.data_type == "f" for cell in row):
                cache = load_workbook(path, read_only=True, data_only=True)
                resources.callback(cache.close)
                cached_rows = cache[worksheet.title].iter_rows(min_row=row_number, values_only=True)
            cached = next(cached_rows, ()) if cached_rows is not None else ()
            values = []
            for column, cell in enumerate(row):
                value = cell.value
                if cell.data_type == "f":
                    value = getattr(value, "text", value)
                    if column < len(cached) and cached[column] is not None:
                        value = cached[column]
                values.append(value)
            yield values


def _read_xlsx_sheets(path: Path, excel_config: ExcelConfig) -> Iterator[tuple[str, pd.DataFrame | None]]:
    workbook = load_workbook(path, read_only=not excel_config.fill_merged_cells)
    try:
        for worksheet in workbook.worksheets:
            if not excel_config.split_sheets and worksheet != workbook.active:
                yield worksheet.title, None
                continue
            if excel_config.fill_merged_cells:
                _fill_merged_cells(worksheet)
            yield worksheet.title, pd.DataFrame(_xlsx_rows(worksheet, path), dtype=object)
    finally:
        workbook.close()


def _read_xls_sheets(path: Path, excel_config: ExcelConfig) -> Iterator[tuple[str, pd.DataFrame | None]]:
    with pd.ExcelFile(path, engine="xlrd") as workbook:
        for index, sheet_name in enumerate(workbook.sheet_names):
            if index and not excel_config.split_sheets:
                yield sheet_name, None
            else:
                yield sheet_name, workbook.parse(sheet_name=sheet_name, header=None, dtype=object, keep_default_na=False)


def _read_csv(path: Path) -> pd.DataFrame:
    with path.open("rb") as source:
        prefix = source.read(4)
    encodings = ["utf-16"] if prefix.startswith((b"\xff\xfe", b"\xfe\xff")) else ["utf-8-sig", "gb18030", "latin1"]
    for encoding in encodings:
        try:
            return pd.read_csv(path, header=None, dtype=object, encoding=encoding, keep_default_na=False)
        except UnicodeDecodeError:
            continue
    raise ValueError("Cannot decode CSV; save it as UTF-8 and try again")


def _read_input_sheets(scanned_file: ScannedFile, excel_config: ExcelConfig) -> Iterator[tuple[str, pd.DataFrame | None]]:
    path = scanned_file.path
    if scanned_file.file_type == "csv":
        yield "CSV", _read_csv(path)
    elif scanned_file.suffix == ".xlsx":
        yield from _read_xlsx_sheets(path, excel_config)
    elif scanned_file.suffix == ".xls":
        yield from _read_xls_sheets(path, excel_config)
    else:
        raise ValueError(f"Unsupported spreadsheet suffix: {scanned_file.suffix}")


def _write_table(df: pd.DataFrame, output_path: Path) -> None:
    with pd.ExcelWriter(output_path, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Sheet1")
        for row in writer.sheets["Sheet1"].iter_rows():
            for cell in row:
                if cell.data_type in {"f", "e"}:
                    cell.data_type = "s"


def _write_markdown_text(
    df: pd.DataFrame,
    output_path: Path,
    scanned_file: ScannedFile,
    sheet_name: str,
    classification: SheetClassification,
) -> None:
    content = [
        f"# 文件：{scanned_file.path.name}",
        f"# Sheet：{sheet_name}",
        f"# 原始路径：{scanned_file.relative_path}",
        "",
        "## 表格内容",
        "",
        dataframe_to_markdown(df),
        "",
        "## 自动摘要信息",
        "",
        f"- 行数：{classification.rows}",
        f"- 列数：{classification.cols}",
        f"- 非空单元格比例：{classification.density:.2f}",
        f"- 分类原因：{classification.reason}",
        "",
    ]
    output_path.write_text("\n".join(content), encoding="utf-8")


def _processed_stem(scanned_file: ScannedFile, sheet_name: str) -> str:
    source_stem = safe_stem_from_relative(scanned_file.relative_path)
    sheet_stem = safe_filename(sheet_name)
    readable = safe_filename(f"{source_stem}_{sheet_stem}")
    if scanned_file.suffix == ".xlsx" and "_" not in source_stem and sheet_stem == sheet_name and readable == f"{source_stem}_{sheet_name}":
        return readable
    identity = f"{scanned_file.relative_path}\0{sheet_name}".encode("utf-8")
    return f"{readable}-{hashlib.sha256(identity).hexdigest()[:12]}"


def _process_sheet(
    scanned_file: ScannedFile,
    processed_dir: Path,
    excel_config: ExcelConfig,
    sheet_name: str,
    raw_df: pd.DataFrame | None,
) -> ProcessedItem:
    meta = {
        "original_path": scanned_file.relative_path,
        "original_file": scanned_file.path.name,
        "sheet_name": sheet_name,
    }
    item = ProcessedItem(
        original_path=str(scanned_file.path),
        processed_path=None,
        source_type=scanned_file.file_type,
        sheet_name=sheet_name,
        meta_fields=meta,
    )
    if raw_df is None:
        item.status = "skipped"
        item.error_message = "sheet not selected because excel.split_sheets is false"
        return item

    df = _clean_sheet(raw_df, excel_config)
    if df.empty:
        item.status = "skipped"
        item.classification = "skipped_empty_sheet"
        item.error_message = "empty sheet"
        return item

    classification = classify_excel_sheet(df, sheet_name, scanned_file.path.name, excel_config)
    stem = _processed_stem(scanned_file, sheet_name)
    source_type = classification.classification
    output_dir = ensure_dir(processed_dir / source_type)
    if source_type == "excel_table":
        output_path, item.output_created = publish_artifact(
            output_dir / f"{stem}.xlsx", source_type, lambda path: _write_table(df, path)
        )
        item.chunk_method = excel_config.table_chunk_method
        item.parser_config = excel_config.parser_config_table
    else:
        output_path, item.output_created = publish_artifact(
            output_dir / f"{stem}.md", source_type,
            lambda path: _write_markdown_text(df, path, scanned_file, sheet_name, classification),
        )
        item.chunk_method = excel_config.text_chunk_method
        item.parser_config = excel_config.parser_config_text

    item.source_type = item.classification = source_type
    item.classification_reason = classification.reason
    item.processed_path = str(output_path)
    item.meta_fields.update(
        processed_path=str(output_path),
        source_type=source_type,
        classification=source_type,
        classification_reason=classification.reason,
        rows=classification.rows,
        cols=classification.cols,
        density=classification.density,
    )
    return item


def process_spreadsheet_file(
    scanned_file: ScannedFile,
    processed_dir: str | Path,
    excel_config: ExcelConfig,
) -> list[ProcessedItem]:
    """Export sheets as they are read and retain individual failure records."""

    source = scanned_file.path
    results: list[ProcessedItem] = []

    def failure(exc: Exception, sheet_name: str | None = None) -> ProcessedItem:
        return ProcessedItem(
            original_path=str(source),
            processed_path=None,
            source_type=scanned_file.file_type,
            sheet_name=sheet_name,
            status="failed",
            error_message=str(exc),
            meta_fields={"original_path": scanned_file.relative_path, "original_file": source.name},
        )

    try:
        for sheet_name, raw_df in _read_input_sheets(scanned_file, excel_config):
            try:
                results.append(_process_sheet(scanned_file, Path(processed_dir), excel_config, sheet_name, raw_df))
            except Exception as exc:
                logger.exception("Failed to process sheet %s in %s", sheet_name, source)
                results.append(failure(exc, sheet_name))
    except Exception as exc:
        logger.exception("Failed to read spreadsheet: %s", source)
        results.append(failure(exc))
    if not results:
        results.append(failure(ValueError("Workbook contains no worksheets")))
    return results
