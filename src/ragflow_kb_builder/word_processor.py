"""Word document preprocessing."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Any

from .config import WordConfig
from .file_scanner import ScannedFile
from .utils import ProcessedItem, dataframe_to_markdown, ensure_dir, publish_artifact, safe_stem_from_relative

logger = logging.getLogger(__name__)


def _docx_table_to_markdown(table: Any) -> str:
    rows: list[list[str]] = []
    for row in table.rows:
        rows.append([cell.text.strip().replace("\n", "<br>") for cell in row.cells])
    if not rows or not any(any(row) for row in rows):
        return ""

    width = max(len(row) for row in rows)
    normalized_rows = [row + [""] * (width - len(row)) for row in rows]
    import pandas as pd

    header = normalized_rows[0]
    body = normalized_rows[1:] if len(normalized_rows) > 1 else []
    df = pd.DataFrame(body, columns=header if any(header) else [f"column_{i + 1}" for i in range(width)])
    return dataframe_to_markdown(df)


def _paragraph_to_markdown(paragraph: Any) -> str:
    text = paragraph.text.strip()
    if not text:
        return ""
    style_name = (paragraph.style.name or "").lower() if paragraph.style else ""
    if style_name.startswith("heading"):
        digits = "".join(ch for ch in style_name if ch.isdigit())
        level = min(max(int(digits or "1"), 1), 6)
        return f"{'#' * level} {text}"
    return text


def _convert_docx_to_markdown(source: Path, output: Path, scanned_file: ScannedFile) -> None:
    from docx import Document
    from docx.table import Table

    document = Document(source)
    lines = [
        "---",
        f"文件名: {source.name}",
        f"原始路径: {scanned_file.relative_path}",
        "---",
        "",
    ]

    table_count = 0
    has_content = False
    for block in document.iter_inner_content():
        if isinstance(block, Table):
            table_count += 1
            rendered = _docx_table_to_markdown(block)
            if rendered:
                lines.extend([f"## 表格 {table_count}", ""])
        else:
            rendered = _paragraph_to_markdown(block)
        if rendered:
            has_content = True
            lines.extend([rendered, ""])

    if not has_content:
        raise ValueError("Word 正文未提取到段落或表格文字；如需处理嵌入图片，请使用 word.mode: copy_docx")
    output.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")


def process_word_file(
    scanned_file: ScannedFile,
    processed_dir: str | Path,
    word_config: WordConfig,
) -> ProcessedItem:
    """Process a Word file into an uploadable document or a skipped record."""

    source = scanned_file.path
    original_meta = {
        "original_path": scanned_file.relative_path,
        "original_file": source.name,
        "source_type": "word",
    }

    if scanned_file.suffix == ".doc":
        return ProcessedItem(
            original_path=str(source),
            processed_path=None,
            source_type="word",
            status="skipped",
            error_message=".doc binary Word format is not processed directly. Convert it to .docx with LibreOffice first.",
            meta_fields=original_meta,
        )

    output_dir = ensure_dir(Path(processed_dir) / "word")
    output_stem = safe_stem_from_relative(scanned_file.relative_path)

    try:
        if word_config.mode == "convert_to_markdown":
            output_path, created = publish_artifact(
                output_dir / f"{output_stem}.md", "word",
                lambda path: _convert_docx_to_markdown(source, path, scanned_file),
            )
        else:
            output_path, created = publish_artifact(
                output_dir / f"{output_stem}.docx", "word", lambda path: shutil.copy2(source, path)
            )

        meta_fields = {
            **original_meta,
            "processed_path": str(output_path),
            "preprocess_mode": word_config.mode,
        }
        return ProcessedItem(
            original_path=str(source),
            processed_path=str(output_path),
            output_created=created,
            source_type="word",
            classification="word",
            classification_reason=f"Word 文档按 {word_config.mode} 处理",
            chunk_method=word_config.chunk_method,
            parser_config=word_config.parser_config,
            status="processed",
            meta_fields=meta_fields,
        )
    except Exception as exc:
        logger.exception("Failed to process Word file: %s", source)
        return ProcessedItem(
            original_path=str(source),
            processed_path=None,
            source_type="word",
            status="failed",
            error_message=str(exc),
            meta_fields=original_meta,
        )


def process_document_file(
    scanned_file: ScannedFile, processed_dir: str | Path, chunk_method: str
) -> ProcessedItem:
    """Keep native public document formats intact for the target's parser."""

    output_dir = ensure_dir(Path(processed_dir) / "documents")
    stem = safe_stem_from_relative(scanned_file.relative_path)
    item = ProcessedItem(
        original_path=str(scanned_file.path),
        processed_path=None,
        source_type="document",
        chunk_method="presentation" if scanned_file.suffix == ".pptx" else chunk_method,
        classification="document",
        classification_reason=f"{scanned_file.suffix} 保留原格式，由知识库平台解析",
        meta_fields={
            "original_path": scanned_file.relative_path,
            "original_file": scanned_file.path.name,
            "source_type": "document",
        },
    )
    try:
        output_path, item.output_created = publish_artifact(
            output_dir / f"{stem}{scanned_file.suffix}", "document",
            lambda path: shutil.copy2(scanned_file.path, path),
        )
        item.processed_path = str(output_path)
    except OSError as exc:
        logger.exception("Failed to copy %s", scanned_file.path)
        item.status = "failed"
        item.error_message = str(exc)
    return item
