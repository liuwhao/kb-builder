"""Extract text from the prepared artifact that will actually be indexed."""

from __future__ import annotations

import codecs
import os
import stat
import struct
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from .desktop_sources import _safe_stat, _stamp


MAX_BYTES = 32 * 1024 * 1024
MAX_CHARS = 2_000_000
CHUNK_SIZE = 1200
OVERLAP = 120


def _snapshot(path: Path) -> bytes:
    path = path.absolute()
    before = _safe_stat(path)
    if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
        raise ValueError("直接向量入库需要不超过 32 MiB 的普通文件，请先拆分较大文件。")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = _stamp(os.fstat(stream.fileno()))
        if opened[:4] != _stamp(before)[:4]:
            raise ValueError("预处理文件在读取前已被替换，请重新运行。")
        data = stream.read(before.st_size + 1)
        if (len(data) != before.st_size or _stamp(os.fstat(stream.fileno())) != opened or
                _stamp(_safe_stat(path)) != _stamp(before)):
            raise ValueError("预处理文件在读取期间已变化，请重新运行。")
    return data


def _office_stream(data: bytes) -> BytesIO:
    # ZipFile constructs an object for every central-directory entry at open time.
    # Our small Office input ceiling does not require ZIP64 or multi-volume packaging.
    end = data.rfind(b"PK\x05\x06", max(0, len(data) - 65557))
    if end < 0 or end + 22 > len(data):
        raise ValueError("Office 文档缺少完整的 ZIP 目录。")
    count, directory_size = struct.unpack_from("<HI", data, end + 10)
    if count > 5000 or directory_size > 2 * 1024**2 or data[max(0, end - 20):end - 16] == b"PK\x06\x07":
        raise ValueError("Office 文档内部目录过大或采用 ZIP64，请拆分或另存后再试。")
    stream = BytesIO(data)
    with ZipFile(stream) as archive:
        parts = archive.infolist()
        if (len(parts) > 5000 or sum(p.file_size for p in parts) > 96 * 1024 * 1024 or
                any(p.flag_bits & 1 or p.compress_type not in (ZIP_DEFLATED, ZIP_STORED) for p in parts)):
            raise ValueError("Office 文档内部数据过大、已加密或压缩方式不受支持，请另存或拆分后再试。")
    stream.seek(0)
    return stream


def _shape_text(shapes):
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _shape_text(shape.shapes)
        elif shape.has_text_frame:
            yield shape.text
        elif shape.has_table:
            for row in shape.table.rows:
                yield "\t".join(cell.text for cell in row.cells)


def _parts(data: bytes, suffix: str):
    if suffix in {".md", ".txt"}:
        if data.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)):
            yield data.decode("utf-16")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("gb18030")
            yield text
    elif suffix == ".pdf":
        from pypdf import PdfReader
        from pypdf.generic import ArrayObject, NullObject

        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted or len(reader.pages) > 2000:
            raise ValueError("请解密 PDF 或将其拆为不超过 2,000 页的文件。")
        total_stream_bytes = 0
        for page in reader.pages:
            contents = page.get("/Contents")
            if contents is not None and not isinstance(contents.get_object(), NullObject):
                contents = contents.get_object()
                streams = contents if isinstance(contents, ArrayObject) else (contents,)
                if len(streams) > 256:
                    raise ValueError("PDF 单页包含过多绘制指令流，请拆分或另存后再试。")
                page_bytes = 0
                for reference in streams:
                    page_bytes += len(reference.get_object().get_data())
                    if page_bytes > 4 * 1024**2:
                        raise ValueError("PDF 单页绘制指令超出 4 MiB，请简化页面或先提取正文。")
                total_stream_bytes += page_bytes
                if total_stream_bytes > 48 * 1024**2:
                    raise ValueError("PDF 绘制指令超出 48 MiB，请拆分后再试。")
            yield page.extract_text() or ""
    elif suffix == ".docx":
        from docx import Document
        from docx.table import Table

        for block in Document(_office_stream(data)).iter_inner_content():
            if isinstance(block, Table):
                for row in block.rows:
                    yield "\t".join(cell.text for cell in row.cells)
            else:
                yield block.text
    elif suffix == ".pptx":
        from pptx import Presentation

        for slide in Presentation(_office_stream(data)).slides:
            yield from _shape_text(slide.shapes)
    elif suffix == ".xlsx":
        from openpyxl import load_workbook

        book = load_workbook(_office_stream(data), read_only=True, data_only=False, keep_links=False)
        try:
            for sheet in book:
                sheet.reset_dimensions()
                first = True
                for number, row in enumerate(sheet.values, 1):
                    if number > 100_000:
                        raise ValueError("单个工作表超过 100,000 行，请拆分后再试。")
                    if any(value is not None for value in row):
                        if first:
                            yield f"工作表　{sheet.title}"
                            first = False
                        yield "\t".join("" if value is None else str(value) for value in row)
        finally:
            book.close()
    else:
        raise ValueError(f"直接向量入库尚不支持 {suffix}，请将资料转为 Markdown 或纯文本。")


def prepared_text(path: Path) -> str:
    lines = []
    length = 0
    for part in _parts(_snapshot(path), path.suffix.lower()):
        part = part.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not part:
            continue
        if "\x00" in part:
            raise ValueError("文字包含空字符，请检查编码并将文件另存为 UTF-8。")
        length += len(part) + (1 if lines else 0)
        if length > MAX_CHARS:
            raise ValueError("单份资料超过 200 万字符，请拆分后再试。")
        lines.append(part)
    if not lines:
        raise ValueError("没有可供向量化的文字。扫描件和图片请先进行 OCR。")
    return "\n".join(lines)


def split_text(text: str):
    start = 0
    while start < len(text):
        end = min(len(text), start + CHUNK_SIZE)
        if end < len(text):
            middle = start + CHUNK_SIZE // 2
            cut = text.rfind("\n", middle, end)
            if cut == -1:
                cut = text.rfind(" ", middle, end)
            if cut != -1:
                end = cut + 1
        passage = text[start:end].strip()
        if passage:
            yield passage
        if end == len(text):
            break
        start = end - OVERLAP
