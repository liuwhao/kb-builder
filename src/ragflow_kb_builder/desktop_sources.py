"""File selection for the desktop workbench and per-job input snapshots."""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import stat
import tempfile
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from .file_scanner import SUPPORTED_SUFFIXES, SkippedFile, scan_files
from .utils import safe_filename


@dataclass(frozen=True)
class SourceItem:
    key: str
    name: str
    kind: str
    origin: str
    size: int
    path: Path | None
    relative_path: str
    file_type: str
    display_source: str
    stamp: tuple[int, ...] = field(default=(), repr=False)
    content: bytes | None = field(default=None, repr=False)
    folder_root: Path | None = field(default=None, repr=False)


@dataclass(frozen=True)
class AddSummary:
    added: int
    duplicates: int
    skipped: tuple[SkippedFile, ...]


@dataclass(frozen=True)
class StagedSources:
    input_dir: Path
    manifest_path: Path


def _safe_stat(path: Path) -> os.stat_result:
    """Do not traverse a junction or symlink, even if it is a parent directory."""
    for part in (*reversed(path.parents), path):
        info = part.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"不读取符号链接或重解析点：{part}")
    return info


def _stamp(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _still_has_file_id(path: Path, identity: tuple[int, ...]) -> bool:
    # A queued path may have vanished or been replaced since this inode was recorded.
    try:
        current = _safe_stat(path)
    except (OSError, ValueError):
        return False
    return (current.st_dev, current.st_ino) == identity


def _skip(path: Path, relative: str, reason: str, size: int = 0) -> SkippedFile:
    return SkippedFile(str(path), relative, path.suffix.lower(), size, reason)


class SourceQueue:
    """A single-writer queue. Its immutable items snapshot can be used by a worker."""

    def __init__(self, *, max_file_bytes: int | None = None, exclude_patterns: Sequence[str] = ()):
        self._rows: dict[str, SourceItem] = {}
        self._inode_paths: dict[tuple[int, ...], Path] = {}
        self.set_filters(max_file_bytes=max_file_bytes, exclude_patterns=exclude_patterns)

    def set_filters(self, *, max_file_bytes: int | None = None, exclude_patterns: Sequence[str] = ()) -> None:
        if max_file_bytes is not None and (type(max_file_bytes) is not int or max_file_bytes < 0):
            raise ValueError("文件大小限制必须使用非负整数字节")
        if isinstance(exclude_patterns, str) or not all(isinstance(p, str) for p in exclude_patterns):
            raise ValueError("排除规则需要使用字符串列表")
        self.max_file_bytes = max_file_bytes
        self.exclude_patterns = tuple(p.replace("\\", "/").rstrip("/") for p in exclude_patterns)

    @property
    def items(self) -> tuple[SourceItem, ...]:
        return tuple(self._rows.values())

    def clear(self) -> None:
        self._rows.clear()
        self._inode_paths.clear()

    def remove(self, keys: Iterable[str]) -> None:
        for key in (keys,) if isinstance(keys, str) else keys:
            item = self._rows.pop(key, None)
            if item and item.path is not None:
                identity = item.stamp[:2]
                if self._inode_paths.get(identity) == item.path:
                    del self._inode_paths[identity]

    def _reason(self, path: Path, relative: str, size: int, *, directory: bool = False) -> str:
        if any(fnmatch.fnmatchcase(relative, p) or fnmatch.fnmatchcase(path.name, p) for p in self.exclude_patterns):
            return "已按配置中的扫描规则排除"
        if directory:
            return ""
        if path.name.startswith("~$"):
            return "Office 临时文件"
        if not size:
            return "空文件"
        if path.suffix.lower() not in SUPPORTED_SUFFIXES:
            return "不支持的文件类型"
        if path.suffix.lower() == ".doc":
            return "请先将旧版 .doc 转成 .docx"
        if self.max_file_bytes is not None and size > self.max_file_bytes:
            return f"超过文件大小限制（{self.max_file_bytes} 字节）"
        return ""

    def _add_paths(
        self, paths: Iterable[Path], folder: Path | None, skipped: list[SkippedFile]
    ) -> AddSummary:
        pending = []
        for value in paths:
            path = Path(os.path.abspath(value))
            relative = path.relative_to(folder).as_posix() if folder else path.name
            try:
                info = _safe_stat(path)
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError("请选择普通文件")
                if path.name.startswith(".") or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN:
                    raise ValueError("隐藏文件")
                reason = self._reason(path, relative, info.st_size)
                if reason:
                    skipped.append(_skip(path, relative, reason, info.st_size))
                    continue
            except (OSError, ValueError) as exc:
                skipped.append(_skip(path, relative, str(exc)))
                continue
            key = hashlib.sha256(os.fsencode(os.path.normcase(str(path)))).hexdigest()
            filename = safe_filename(path.stem) + path.suffix.lower()
            group = safe_filename(path.parent.name or "文件", max_length=26)
            logical = f"{group}-{key[:12]}/{filename}"
            pending.append(SourceItem(
                key, path.name, "folder" if folder else "file", str(path), info.st_size, path,
                logical, SUPPORTED_SUFFIXES[path.suffix.lower()],
                f"{folder.name}/{relative}" if folder else f"{path.parent.name}/{path.name}",
                stamp=_stamp(info), folder_root=folder,
            ))
        added = 0
        for item in pending:
            dev_ino = item.stamp[:2]
            previous_path = self._inode_paths.get(dev_ino)
            if item.key in self._rows or (previous_path is not None and _still_has_file_id(previous_path, dev_ino)):
                continue
            self._rows[item.key] = item
            if dev_ino[1]:
                self._inode_paths[dev_ino] = item.path
            added += 1
        return AddSummary(added, len(pending) - added, tuple(skipped))

    def add_files(self, paths: Iterable[str | Path]) -> AddSummary:
        if isinstance(paths, (str, Path)):
            paths = (paths,)
        return self._add_paths((Path(p) for p in paths), None, [])

    def restore_file(self, path: Path, folder: Path | None, size: int, digest: str) -> AddSummary:
        """Restore exactly one selected file if its bytes match the saved project."""
        if folder is not None and (path == folder or not path.is_relative_to(folder)):
            raise ValueError("项目中的文件与所选目录不匹配")
        if folder is not None:
            relative = path.relative_to(folder)
            for subdir in reversed(relative.parents):
                parent = folder / subdir
                info = _safe_stat(parent)
                directory_name = parent.name if parent == folder else subdir.as_posix()
                reason = self._reason(parent, directory_name, 0, directory=True)
                hidden = parent.name.startswith(".") or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN
                if hidden or reason:
                    return AddSummary(0, 0, (_skip(path, relative.as_posix(), reason or "隐藏文件夹"),))
        result = self._add_paths((path,), folder, [])
        if result.added:
            item = next(reversed(self._rows.values()))
            try:
                if item.size != size or source_digest(item) != digest:
                    raise ValueError("文件内容已变化，请核对后重新添加")
            except (OSError, ValueError) as exc:
                self.remove([item.key])
                return AddSummary(0, 0, (_skip(path, item.display_source, str(exc), item.size),))
        return result

    def add_folder(self, path: str | Path) -> AddSummary:
        root = Path(os.path.abspath(path))
        try:
            info = _safe_stat(root)
            if not stat.S_ISDIR(info.st_mode):
                raise ValueError("请选择文件夹")
            if root.name.startswith(".") or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN:
                raise ValueError("隐藏文件夹")
            reason = self._reason(root, root.name, 0, directory=True)
            if reason:
                raise ValueError(reason)
            found, skipped = scan_files(root, max_file_bytes=self.max_file_bytes, exclude_patterns=self.exclude_patterns)
        except (OSError, ValueError) as exc:
            return AddSummary(0, 0, (_skip(root, root.name, str(exc)),))
        # The scanner resolves its root, which can expand a Windows 8.3 path.
        return self._add_paths((root / item.relative_path for item in found), root, skipped)

    def _text_item(self, name: str, text: str) -> SourceItem | SkippedFile:
        title = name.strip()
        if not title or title in {".", ".."} or any(c in title for c in ('/', '\\', '\x00')):
            raise ValueError("请输入文本标题，标题中不能包含路径")
        if not text.strip():
            raise ValueError("请输入需要入库的正文")
        stem = title[:-4] if title.lower().endswith(".txt") else title
        if not stem.strip(" ."):
            raise ValueError("请输入文本标题")
        filename = safe_filename(stem) + ".txt"
        content = text.encode("utf-8")
        logical = f"粘贴文本/{filename}"
        reason = self._reason(Path(filename), logical, len(content))
        if reason:
            return _skip(Path(filename), logical, reason, len(content))
        key = f"text:{filename.casefold()}"
        return SourceItem(key, filename, "text", "粘贴文本", len(content), None, logical,
                          "document", logical, content=content)

    def add_text(self, name: str, text: str) -> AddSummary:
        item = self._text_item(name, text)
        if isinstance(item, SkippedFile):
            return AddSummary(0, 0, (item,))
        existing = self._rows.get(item.key)
        if existing:
            if existing.content == item.content:
                return AddSummary(0, 1, ())
            raise ValueError(f"队列中已有同名文本「{item.name}」，请修改标题或先移除旧条目")
        self._rows[item.key] = item
        return AddSummary(1, 0, ())

    def edit_text(self, key: str, name: str, content: str) -> AddSummary:
        original = self._rows.get(key)
        if original is None or original.kind != "text":
            raise ValueError("所选文本已移除或不支持编辑")
        item = self._text_item(name, content)
        if isinstance(item, SkippedFile):
            return AddSummary(0, 0, (item,))
        if item == original:
            return AddSummary(0, 1, ())
        if item.key != key and item.key in self._rows:
            raise ValueError(f"队列中已有同名文本「{item.name}」，请修改标题")
        rows = (item if row.key == key else row for row in self._rows.values())
        self._rows = {row.key: row for row in rows}
        return AddSummary(1, 0, ())


def source_digest(item: SourceItem) -> str:
    """Hash the selected version of a source using the staging identity checks."""
    return _copy_snapshot(item, None)


def _copy_snapshot(item: SourceItem, target: Path | None) -> str:
    digest = hashlib.sha256()
    if item.path is None:
        if item.content is None:
            raise ValueError("缺少粘贴文本内容")
        if target is not None:
            target.write_bytes(item.content)
        return hashlib.sha256(item.content).hexdigest()
    path = item.path
    try:
        if _stamp(_safe_stat(path)) != item.stamp:
            raise ValueError("文件已变化")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as source, (target.open("xb") if target else nullcontext()) as output:
            # On Windows, some CPython versions return different ctime values
            # for path- and handle-based stat calls on the same NTFS file.
            opened = _stamp(os.fstat(source.fileno()))
            if opened[:4] != item.stamp[:4]:
                raise ValueError("源文件已被替换")
            copied = 0
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
                if output is not None:
                    output.write(block)
                copied += len(block)
            if copied != item.size or _stamp(os.fstat(source.fileno())) != opened:
                raise ValueError("源文件在复制期间发生变化")
        if _stamp(_safe_stat(path)) != item.stamp:
            raise ValueError("源文件在复制期间发生变化")
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法准备「{path}」，请检查文件后移除并重新添加。{exc}") from exc
    return digest.hexdigest()


@contextmanager
def stage_sources(items: Sequence[SourceItem]) -> Iterator[StagedSources]:
    """Copy only selected files just before launch. Keep the context until the CLI exits."""
    if not items:
        raise ValueError("请先添加需要处理的资料")
    with tempfile.TemporaryDirectory(prefix="kb-input-") as temporary:
        root = Path(temporary)
        inputs = root / "input"
        inputs.mkdir()
        manifest = root / "sources.json"
        origins = {}
        names = set()
        for item in items:
            relative = Path(item.relative_path)
            if relative.drive or relative.is_absolute() or len(relative.parts) != 2 or ".." in relative.parts:
                raise ValueError(f"无效的队列文件名：{item.relative_path}")
            if item.relative_path.casefold() in names:
                raise ValueError(f"队列包含重复的输出路径：{item.relative_path}")
            names.add(item.relative_path.casefold())
            dest = inputs / relative
            dest.parent.mkdir(exist_ok=True)
            digest = _copy_snapshot(item, dest)
            origins[item.relative_path] = {
                "original_path": str(item.path) if item.path else item.relative_path,
                "source": item.relative_path, "display_source": item.display_source,
                "kind": item.kind, "name": item.name, "size": item.size, "sha256": digest,
            }
        manifest.write_text(json.dumps({"version": 1, "sources": origins}, ensure_ascii=False), encoding="utf-8")
        yield StagedSources(inputs, manifest)
