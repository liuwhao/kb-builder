"""Heuristics for choosing table vs naive parsing for Excel sheets."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pandas as pd

from .config import ExcelConfig
from .utils import dataframe_density, is_blank


TEXT_HINT_KEYWORDS = {
    "说明",
    "含义",
    "备注",
    "规则",
    "问题",
    "答案",
    "定义",
    "解释",
    "描述",
    "条款",
    "制度",
    "要求",
    "流程",
    "口径",
    "字段",
}

ENGLISH_TEXT_HINT = re.compile(r"\b(?:faqs?|q|a|questions?|answers?|descriptions?|definitions?)\b", re.IGNORECASE)
LONG_TEXT_PUNCTUATION = re.compile(r"[。；;!?！？]")


@dataclass
class SheetClassification:
    """Classification result for a single sheet."""

    classification: str
    reason: str
    rows: int
    cols: int
    density: float
    long_text_ratio: float
    header_duplicate_rate: float
    keyword_hits: int


def _text(value: Any) -> str:
    if is_blank(value):
        return ""
    return str(value).strip()


def _header_duplicate_rate(columns: list[Any]) -> float:
    non_empty = [_text(col) for col in columns if _text(col)]
    if not non_empty:
        return 1.0
    unique_count = len(set(non_empty))
    return 1.0 - (unique_count / len(non_empty))


def _count_keyword_hits(values: list[str]) -> int:
    hits = 0
    for value in values:
        if ENGLISH_TEXT_HINT.search(value) or any(keyword in value for keyword in TEXT_HINT_KEYWORDS):
            hits += 1
    return hits


def _text_profile(df: pd.DataFrame) -> tuple[float, int]:
    non_empty = long_cells = 0
    max_length = max((len(str(column)) for column in df.columns), default=0)
    for row in df.itertuples(index=False, name=None):
        for cell in row:
            value = _text(cell)
            if value:
                non_empty += 1
                max_length = max(max_length, len(value))
                long_cells += len(value) >= 50 or bool(LONG_TEXT_PUNCTUATION.search(value))
    return (long_cells / non_empty if non_empty else 0.0), max_length


def classify_excel_sheet(
    df: pd.DataFrame,
    sheet_name: str,
    file_name: str,
    excel_config: ExcelConfig,
) -> SheetClassification:
    """Classify a cleaned sheet as `excel_table` or `excel_text`.

    The heuristic favors RAGFlow `table` mode for dense, rectangular data and
    favors Markdown + `naive` mode for explanatory, FAQ-like, or long-text sheets.
    """

    rows, cols = df.shape
    density = dataframe_density(df)
    long_ratio, max_length = _text_profile(df)
    header_dup = _header_duplicate_rate(df.attrs.get("original_headers", list(df.columns)))

    headers = [_text(col) for col in df.columns]
    first_column_values = [_text(value) for value in df.iloc[:, 0].head(30).tolist()] if cols else []
    sampled_values = headers + first_column_values + [_text(sheet_name), _text(file_name)]
    keyword_hits = _count_keyword_hits(sampled_values)

    explanation_like = (
        keyword_hits >= 2
        or long_ratio >= 0.25
        or (cols <= 4 and keyword_hits >= 1)
        or any(("问题" in header and "答案" in "".join(headers)) for header in headers)
        or any(("字段" in header and ("含义" in "".join(headers) or "说明" in "".join(headers))) for header in headers)
    )
    fits_xlsx = rows < 1_048_576 and cols <= 16_384 and max_length <= 32_767
    table_like = (
        rows >= excel_config.min_rows_for_table
        and cols >= excel_config.min_cols_for_table
        and density >= excel_config.table_density_threshold
        and header_dup <= 0.35
        and long_ratio < 0.35
    )

    if table_like and not explanation_like and fits_xlsx:
        reason = (
            f"表格型：行数={rows}、列数={cols}、非空密度={density:.2f}，"
            f"表头重复率={header_dup:.2f}，长文本比例={long_ratio:.2f}"
        )
        classification = "excel_table"
    else:
        reason_parts = [
            f"说明型/文本型：行数={rows}",
            f"列数={cols}",
            f"非空密度={density:.2f}",
            f"关键词命中={keyword_hits}",
            f"长文本比例={long_ratio:.2f}",
            f"表头重复率={header_dup:.2f}",
        ]
        if not table_like:
            reason_parts.append("未满足 table 模式的最小行列/密度要求")
        if explanation_like:
            reason_parts.append("存在说明/字段解释/FAQ/长文本特征")
        if not fits_xlsx:
            reason_parts.append("数据超出 XLSX 行列或单元格长度限制，使用 Markdown 保留全文")
        classification = "excel_text"
        reason = "，".join(reason_parts)

    return SheetClassification(
        classification=classification,
        reason=reason,
        rows=rows,
        cols=cols,
        density=density,
        long_text_ratio=long_ratio,
        header_duplicate_rate=header_dup,
        keyword_hits=keyword_hits,
    )
