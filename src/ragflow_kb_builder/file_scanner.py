"""Recursive input file discovery with skip reasons."""

from __future__ import annotations

import fnmatch
import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path


DOCUMENT_SUFFIXES = {".md", ".pdf", ".txt", ".pptx"}
SUPPORTED_SUFFIXES = {
    **dict.fromkeys(DOCUMENT_SUFFIXES, "document"),
    ".docx": "word",
    ".doc": "word",
    ".xlsx": "excel",
    ".xls": "excel",
    ".csv": "csv",
}


@dataclass
class ScannedFile:
    """Normalized information for a discovered input file."""

    path: Path
    suffix: str
    size: int
    relative_path: str
    file_type: str


@dataclass
class SkippedFile:
    """A skipped file record to be written into reports."""

    path: str
    relative_path: str
    suffix: str
    size: int
    reason: str


def scan_files(
    input_dir: str | Path,
    *,
    max_file_bytes: int | None = None,
    exclude_patterns: Sequence[str] = (),
) -> tuple[list[ScannedFile], list[SkippedFile]]:
    """Recursively scan input_dir and return supported files plus skipped records."""

    root = Path(input_dir).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Input directory does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"Input path is not a directory: {root}")

    scanned: list[ScannedFile] = []
    skipped: list[SkippedFile] = []
    patterns = [pattern.replace("\\", "/").rstrip("/") for pattern in exclude_patterns]

    def skip(path: Path, reason: str, size: int = 0) -> None:
        skipped.append(SkippedFile(str(path), path.relative_to(root).as_posix(), path.suffix.lower(), size, reason))

    def visit(directory: Path) -> None:
        try:
            with os.scandir(directory) as entries:
                children = sorted(entries, key=lambda entry: entry.name)
        except OSError as exc:
            skip(directory, f"cannot read directory: {exc.strerror}")
            return
        for entry in children:
            path = Path(entry.path)
            relative = path.relative_to(root).as_posix()
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError as exc:
                skip(path, f"cannot read file information: {exc.strerror}")
                continue
            attributes = getattr(info, "st_file_attributes", 0)
            size = info.st_size
            suffix = path.suffix.lower()
            if stat.S_ISLNK(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                skip(path, "symbolic link or reparse point", size)
            elif entry.name.startswith(".") or attributes & stat.FILE_ATTRIBUTE_HIDDEN:
                skip(path, "hidden file or directory", size)
            elif any(fnmatch.fnmatchcase(relative, p) or fnmatch.fnmatchcase(entry.name, p) for p in patterns):
                skip(path, "excluded by scan pattern", size)
            elif stat.S_ISDIR(info.st_mode):
                visit(path)
            elif not stat.S_ISREG(info.st_mode):
                skip(path, "not a regular file", size)
            elif path.name.startswith("~$"):
                skip(path, "temporary Office file", size)
            elif not size:
                skip(path, "empty file")
            elif suffix not in SUPPORTED_SUFFIXES:
                skip(path, "unsupported file type", size)
            elif max_file_bytes is not None and size > max_file_bytes:
                skip(path, f"exceeds scan size limit ({max_file_bytes} bytes)", size)
            else:
                scanned.append(ScannedFile(path, suffix, size, relative, SUPPORTED_SUFFIXES[suffix]))

    visit(root)
    return scanned, skipped
