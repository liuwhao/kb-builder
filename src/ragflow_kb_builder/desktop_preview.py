"""Bounded local excerpts for the selected workbench source."""

from __future__ import annotations

import codecs
import csv
import io
import os
import posixpath
import re
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

from lxml import etree

from .desktop_sources import SourceItem, _safe_stat, _stamp


MAX_CHARS = 6000
TEXT_BYTES = 32 * 1024
XML_BYTES = 256 * 1024
ROWS = 12
COLS = 8


@dataclass(frozen=True)
class Preview:
    title: str
    text: str
    detail: str
    table_rows: tuple[tuple[str, ...], ...] = ()


class _PreviewLimit(Exception):
    pass


class _ZipStream:
    """Limit reads before ZipFile allocates its directory, including for large media archives."""

    def __init__(self, source, size):
        self.source = source
        self.size = size
        self.budget = 3 * 1024 * 1024
        self.seek = source.seek
        self.tell = source.tell
        self.seekable = source.seekable

    def read(self, n=-1):
        if n < 0:
            n = max(0, self.size - self.tell())
        if n > min(self.budget, 512 * 1024):
            raise _PreviewLimit("文件内部目录或所需数据超出本地预览的读取限额。")
        data = self.source.read(n)
        self.budget -= len(data)
        return data


def _elements(book, part, tag):
    """Read complete elements from the start of one OOXML part; leave images and other parts alone."""
    info = book.getinfo(part)
    if info.compress_type not in {ZIP_DEFLATED, ZIP_STORED} or info.flag_bits & 1:
        raise _PreviewLimit("此压缩方式或加密文档仅支持查看文件信息。")
    parser = etree.XMLPullParser(events=("end",), tag="{*}" + tag, load_dtd=False,
                                 resolve_entities=False, no_network=True, huge_tree=False)
    remaining = min(info.file_size, XML_BYTES)
    with book.open(info) as member:
        while remaining:
            block = member.read(min(8192, remaining))
            if not block:
                break
            remaining -= len(block)
            parser.feed(block)
            for _, element in parser.read_events():
                yield element
                element.clear()
    if info.file_size <= XML_BYTES:
        parser.close()


def _first_part(book, root, marker, target_dir):
    """Follow the document's own ordering and relationships, including renamed worksheets."""
    base, filename = root.split("/")
    refs = _elements(book, root, marker)
    with_ref = next((node for node in refs if node.get("state", "visible") == "visible"), None)
    if with_ref is None:
        raise _PreviewLimit("在本地读取范围内没有找到可预览的工作表或幻灯片。")
    name = with_ref.get("name", "")
    relation = next((v for k, v in with_ref.attrib.items() if k.endswith("}id")), None)
    refs.close()
    for link in _elements(book, f"{base}/_rels/{filename}.rels", "Relationship"):
        if relation and link.get("Id") == relation and link.get("TargetMode") != "External":
            target = link.get("Target", "")
            part = posixpath.normpath(posixpath.join(base, target)).lstrip("/")
            if part.startswith(f"{base}/{target_dir}/"):
                return part, name
    raise _PreviewLimit("此文档的结构不支持本地摘录。")


def _rich_text(element):
    return "".join(node.text or "" for node in element.iter("{*}t"))


def _paragraphs(book, part):
    lines = []
    length = 0
    for para in _elements(book, part, "p"):
        fragments = []
        for node in para.iter():
            if not isinstance(node.tag, str):
                continue
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "t":
                fragments.append(node.text or "")
            elif tag in {"br", "cr", "tab"}:
                fragments.append("\t" if tag == "tab" else "\n")
        text = "".join(fragments).strip()
        if text:
            lines.append(text)
            length += len(text) + 1
        if length >= MAX_CHARS or len(lines) >= 40:
            break
    return "\n".join(lines)


def _row_text(values):
    return "  │  ".join(" ".join(value.split())[:160] for value in values)


def _cells(values):
    return tuple(value[:160].replace("\x00", "�") for value in values)


def _sheet(book, part):
    rows = []
    needed = {}
    for row in islice(_elements(book, part, "row"), ROWS):
        values = [""] * COLS
        for ordinal, cell in enumerate(row.iterchildren("{*}c")):
            ref = cell.get("r")
            if ref:
                match = re.fullmatch(r"([A-H])[0-9]+", ref)
                if not match:
                    continue
                column = ord(match[1]) - ord("A")
            else:
                column = ordinal
            if column >= COLS:
                continue
            value = cell.findtext("{*}v")
            if cell.get("t") == "s" and value is not None:
                number = int(value)
                needed.setdefault(number, []).append((values, column))
                value = "〔共享文本超出摘录范围〕"
            elif cell.get("t") == "inlineStr":
                value = _rich_text(cell)
            elif not value:
                formula = cell.findtext("{*}f")
                value = "=" + formula if formula else ""
            values[column] = value
        rows.append((row.get("r") or str(len(rows) + 1), values))
    if needed:
        for index, entry in enumerate(_elements(book, "xl/sharedStrings.xml", "si")):
            for values, column in needed.pop(index, ()):
                values[column] = _rich_text(entry)
            if not needed:
                break
    output = []
    grid = []
    for number, values in rows:
        while values and not values[-1]:
            values.pop()
        if values:
            output.append(f"{number}    {_row_text(values)}")
            grid.append(_cells(values))
    return "\n".join(output), tuple(grid)


def _office(source, item, suffix):
    grid = ()
    with ZipFile(_ZipStream(source, item.size)) as book:
        if suffix == ".docx":
            text = _paragraphs(book, "word/document.xml")
            detail = "Word 正文 · 开头最多 40 个非空段落，含表格内文字"
        elif suffix == ".pptx":
            part, _ = _first_part(book, "ppt/presentation.xml", "sldId", "slides")
            text = _paragraphs(book, part)
            detail = "PowerPoint · 第一张幻灯片的文字"
        else:
            part, name = _first_part(book, "xl/workbook.xml", "sheet", "worksheets")
            text, grid = _sheet(book, part)
            detail = f"工作表「{name}」· 开头最多 {ROWS} 行 × {COLS} 列，显示原始单元格值"
    return _excerpt(item, text, detail, grid)


def _excerpt(item, text, detail, table_rows=()):
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "�")
    return Preview(item.name, text[:MAX_CHARS] or "读取范围内没有可显示的文字。", "本地原文摘录 · " + detail,
                   table_rows)


def _plain(item, raw, suffix):
    truncated = item.size > len(raw)
    encodings = ("utf-16",) if raw.startswith((codecs.BOM_UTF16_BE, codecs.BOM_UTF16_LE)) else ("utf-8-sig", "gb18030")
    for encoding in encodings:
        try:
            text = codecs.getincrementaldecoder(encoding)().decode(raw, final=not truncated)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError("无法识别文字编码，可将文件另存为 UTF-8 后重试。")
    grid = ()
    if suffix == ".csv":
        try:
            reader = csv.reader(io.StringIO(text, newline=""))
            rows = [row[:COLS] for row in islice(reader, ROWS)]
            text = "\n".join(_row_text(row) for row in rows)
            grid = tuple(_cells(row) for row in rows)
        except csv.Error as exc:
            raise ValueError("无法读取 CSV 开头的表格记录。") from exc
        detail = f"CSV · 开头最多 {ROWS} 行 × {COLS} 列"
    else:
        detail = f"开头最多 {MAX_CHARS} 字符"
    return _excerpt(item, text, detail, grid)


def _metadata(item, message):
    return Preview(item.name, f"{message}\n\n来源：{item.display_source}\n大小：{item.size:,} 字节", "本地文件信息")


def preview_source(item: SourceItem) -> Preview:
    """Read one immutable queue selection, without staging, remote calls or caching content."""
    suffix = Path(item.name).suffix.lower()
    if item.path is None:
        return _plain(item, (item.content or b"")[:TEXT_BYTES], ".txt")
    try:
        if _stamp(_safe_stat(item.path)) != item.stamp:
            raise ValueError("源文件已变化，请移除并重新添加。")
        if suffix not in {".txt", ".md", ".csv", ".docx", ".xlsx", ".pptx"}:
            return _metadata(item, f"此格式（{suffix}）提供文件信息，可在对应阅读器中查看正文。")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(item.path, flags), "rb") as source:
            opened = _stamp(os.fstat(source.fileno()))
            if opened[:4] != item.stamp[:4]:
                raise ValueError("源文件已被替换，请重新添加。")
            if suffix in {".txt", ".md", ".csv"}:
                result = _plain(item, source.read(TEXT_BYTES), suffix)
            else:
                try:
                    result = _office(source, item, suffix)
                except _PreviewLimit as exc:
                    result = _metadata(item, str(exc))
                except (BadZipFile, KeyError, etree.XMLSyntaxError, ValueError) as exc:
                    raise ValueError("无法读取 Office 文档结构，请确认文件完整并可正常打开。") from exc
            if _stamp(os.fstat(source.fileno())) != opened or _stamp(_safe_stat(item.path)) != item.stamp:
                raise ValueError("源文件在预览过程中发生变化，请重新添加。")
            return result
    except OSError as exc:
        raise ValueError(f"无法预览所选文件，请检查文件位置与读取权限。{exc.strerror or exc}") from exc
