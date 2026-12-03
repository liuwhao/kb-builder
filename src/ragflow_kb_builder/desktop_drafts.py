"""Explicit, versioned local projects containing source references and authored notes."""

from __future__ import annotations

import json
import os
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .artifacts import atomic_output
from .desktop_sources import SourceItem, SourceQueue, source_digest


EXTENSION = ".kbproject.json"
FORMAT = "kb-builder.project"
VERSION = 1
MAX_BYTES = 32 * 1024 * 1024
MAX_SOURCES = 50_000


@dataclass(frozen=True)
class LoadedDraft:
    queue: SourceQueue
    skipped: tuple[str, ...]


def _local_path(value: object) -> Path:
    if not isinstance(value, str) or not value or value.startswith(("\\\\", "//")) or any(ord(ch) < 32 for ch in value):
        raise ValueError("文件引用需要本机绝对路径")
    path = Path(value)
    if not path.is_absolute() or path.drive.startswith("\\\\") or ".." in path.parts:
        raise ValueError("文件引用需要本机绝对路径")
    if os.name == "nt" and any(":" in part or Path(part).is_reserved() for part in path.parts[1:]):
        raise ValueError("不支持设备路径或备用数据流")
    return path


def save_draft(destination: Path, items: Sequence[SourceItem]) -> Path:
    """Save only whitelisted source fields. A failed write leaves the old project intact."""
    destination = Path(destination)
    if not destination.name.lower().endswith(EXTENSION):
        raise ValueError(f"请选择以 {EXTENSION} 结尾的项目文件")
    if not 0 < len(items) <= MAX_SOURCES:
        raise ValueError(f"一个项目可保存 1 至 {MAX_SOURCES:,} 项资料")
    with atomic_output(destination) as pending, pending.open("wb") as output:
        output.write(f'{{"format":"{FORMAT}","version":{VERSION},"sources":[\n'.encode())
        for index, item in enumerate(items):
            if item.kind == "text" and item.content is not None:
                if len(item.content) > MAX_BYTES:
                    raise ValueError("单份文本超过项目的 32 MiB 限制")
                record = {"kind": "text", "name": item.name, "text": item.content.decode("utf-8")}
            elif item.kind in {"folder", "file"} and item.path is not None:
                path = _local_path(str(item.path))
                record = {"kind": item.kind, "path": str(path), "size": item.size, "sha256": source_digest(item)}
                if item.kind == "folder":
                    if item.folder_root is None:
                        raise ValueError("缺少原始目录，请重新添加文件夹")
                    record["folder"] = str(_local_path(str(item.folder_root)))
            else:
                raise ValueError("无法保存未知类型的资料")
            if index:
                output.write(b",\n")
            encoded = json.dumps(record, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if output.tell() + len(encoded) + 4 > MAX_BYTES:
                raise ValueError("项目超过 32 MiB，请将较长文本保存为本地文件后引用")
            output.write(encoded)
        output.write(b"\n]}\n")
    return destination


def _read_project(path: Path) -> list[dict]:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("请选择普通项目文件")
    if info.st_size > MAX_BYTES:
        raise ValueError("项目文件超过 32 MiB")
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as source:
        opened = os.fstat(source.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(info, opened):
            raise ValueError("项目文件已变化，请重新选择")
        content = source.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise ValueError("项目文件超过 32 MiB")
    try:
        data = json.loads(content.decode("utf-8-sig"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise ValueError("项目不是有效的 UTF-8 JSON 文件") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("文件不是 KB Builder 项目")
    if type(data.get("version")) is not int or data["version"] != VERSION:
        raise ValueError("项目格式版本不受支持，请检查创建该项目时的 KB Builder 版本")
    records = data.get("sources")
    if not isinstance(records, list) or not 0 < len(records) <= MAX_SOURCES:
        raise ValueError("项目资料清单为空或超出数量上限")
    return records


def load_draft(source: Path, *, max_file_bytes: int | None = None, exclude_patterns: Sequence[str] = ()) -> LoadedDraft:
    """Build a separate queue; the caller decides whether to adopt this result."""
    queue = SourceQueue(max_file_bytes=max_file_bytes, exclude_patterns=exclude_patterns)
    skipped = []
    for index, record in enumerate(_read_project(Path(source)), start=1):
        if not isinstance(record, dict):
            raise ValueError(f"第 {index} 项资料格式有误")
        kind = record.get("kind")
        try:
            if kind == "text":
                name, text = record.get("name"), record.get("text")
                if not isinstance(name, str) or not isinstance(text, str):
                    raise ValueError("文本资料缺少标题或正文")
                result = queue.add_text(name, text)
                display = name
            elif kind in ("file", "folder"):
                path = _local_path(record.get("path"))
                folder = _local_path(record.get("folder")) if kind == "folder" else None
                size, digest = record.get("size"), record.get("sha256")
                if type(size) is not int or size < 1 or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                    raise ValueError("文件大小或 SHA-256 校验值无效")
                result = queue.restore_file(path, folder, size, digest)
                display = str(path)
            else:
                raise ValueError("未知的资料类型")
        except (ValueError, OSError) as exc:
            skipped.append(f"第 {index} 项：{exc}")
            continue
        for issue in result.skipped:
            skipped.append(f"{display}：{issue.reason}")
        if result.duplicates:
            skipped.append(f"{display}：重复资料")
    return LoadedDraft(queue, tuple(skipped))
