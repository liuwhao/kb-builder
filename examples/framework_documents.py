"""Read a local --bundle archive as passages or native framework documents."""

from __future__ import annotations

import csv
import json
from collections.abc import Iterator
from io import BytesIO, StringIO
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any
from zipfile import ZipFile

if TYPE_CHECKING:
    from langchain_core.documents import Document as LangChainDocument
    from llama_index.core import Document as LlamaIndexDocument


Passage = tuple[str, dict[str, Any]]


def _text_parts(suffix: str, data: bytes) -> Iterator[Passage]:
    stream = BytesIO(data)
    if suffix in {".txt", ".md"}:
        yield data.decode("utf-8-sig"), {}
    elif suffix == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(stream, read_only=True, data_only=True)
        try:
            for sheet in book:
                table = StringIO(newline="")
                writer = csv.writer(table, lineterminator="\n")
                for row in sheet.values:
                    if any(value is not None for value in row):
                        writer.writerow(row)
                yield table.getvalue(), {"worksheet": sheet.title}
        finally:
            book.close()
    elif suffix == ".docx":
        from docx import Document
        from docx.table import Table

        lines = []
        for block in Document(stream).iter_inner_content():
            if isinstance(block, Table):
                lines.extend("\t".join(cell.text for cell in row.cells) for row in block.rows)
            else:
                lines.append(block.text)
        yield "\n".join(lines), {}
    elif suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ModuleNotFoundError as exc:
            raise ImportError("读取 PDF 请安装 pypdf") from exc
        for number, page in enumerate(PdfReader(stream).pages, 1):
            yield page.extract_text() or "", {"page": number}
    elif suffix == ".pptx":
        try:
            from pptx import Presentation
        except ModuleNotFoundError as exc:
            raise ImportError("读取 PPTX 请安装 python-pptx") from exc
        for number, slide in enumerate(Presentation(stream).slides, 1):
            lines = []
            for shape in slide.shapes:
                if shape.has_text_frame:
                    lines.append(shape.text)
                elif shape.has_table:
                    lines.extend("\t".join(cell.text for cell in row.cells) for row in shape.table.rows)
            yield "\n".join(lines), {"slide": number}
    else:
        raise ValueError(f"未配置 {suffix} 的文本读取器")


def iter_bundle_text(bundle_path: str | Path) -> Iterator[Passage]:
    """Yield text and source metadata in manifest order without extracting to disk."""
    with ZipFile(bundle_path) as archive, archive.open("manifest.jsonl") as manifest:
        for number, line in enumerate(manifest, 1):
            try:
                record = json.loads(line)
                member = record["path"]
                if not isinstance(member, str) or not isinstance(record["source"], str):
                    raise ValueError("path 与 source 必须是字符串")
                metadata = {key: value for key, value in record.items() if value is not None}
                data = archive.read(member)
            except (TypeError, KeyError, ValueError) as exc:
                raise ValueError(f"manifest.jsonl 第 {number} 行无效：{exc}") from exc
            found = False
            try:
                for text, location in _text_parts(PurePosixPath(member).suffix.lower(), data):
                    if text.strip():
                        found = True
                        yield text, {**metadata, **location}
            except Exception as exc:
                raise ValueError(f"读取 {member} 失败：{exc}") from exc
            if not found:
                raise ValueError(f"{member} 未提取到文字，请检查原文，扫描件需先进行 OCR")


def langchain_documents(bundle_path: str | Path) -> Iterator[LangChainDocument]:
    """Feed a LangChain text splitter or vector store."""
    from langchain_core.documents import Document

    for text, metadata in iter_bundle_text(bundle_path):
        yield Document(page_content=text, metadata=metadata)


def llamaindex_documents(bundle_path: str | Path) -> Iterator[LlamaIndexDocument]:
    """Feed a LlamaIndex node parser or ingestion pipeline."""
    from llama_index.core import Document

    for text, metadata in iter_bundle_text(bundle_path):
        yield Document(text=text, metadata=metadata)
