"""Shared helpers for file names, paths, serialization, and tabular output."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from zipfile import BadZipFile

if TYPE_CHECKING:
    import pandas as pd


WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


@dataclass
class ProcessedItem:
    """A normalized processing/upload unit used by preprocessors and reports."""

    original_path: str
    processed_path: str | None
    source_type: str
    sheet_name: str | None = None
    classification: str | None = None
    classification_reason: str | None = None
    chunk_method: str | None = None
    parser_config: dict[str, Any] = field(default_factory=dict)
    status: str = "processed"
    error_message: str | None = None
    meta_fields: dict[str, Any] = field(default_factory=dict)
    document_id: str | None = None
    document_name: str | None = None
    upload_status: str | None = None
    parse_status: str | None = None
    progress: float | int | str | None = None
    progress_msg: str | None = None
    chunk_count: int | None = None
    token_count: int | None = None
    output_created: bool = False

    def to_record(self) -> dict[str, Any]:
        """Return a JSON/report friendly dictionary."""

        data = asdict(self)
        del data["output_created"]
        return json_sanitize(data)


def ambiguous_remote_names(items: Iterable[ProcessedItem]) -> set[str]:
    """Find upload basenames shared by different artifacts across output folders."""

    seen: dict[str, Path] = {}
    ambiguous: set[str] = set()
    for item in items:
        if item.processed_path:
            path = Path(item.processed_path).resolve()
            name = Path(item.processed_path).name.casefold()
            if name in seen and seen[name] != path:
                ambiguous.add(name)
            seen[name] = path
    return ambiguous


def now_iso() -> str:
    """Return the local timestamp in ISO-like format without microseconds."""

    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


def ensure_dir(path: str | Path) -> Path:
    """Create a directory when it does not exist and return it as a Path."""

    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target


def safe_filename(name: str, max_length: int = 150) -> str:
    """Make a filename safe on Windows and Linux while keeping it readable."""

    normalized = unicodedata.normalize("NFKC", str(name))
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", normalized)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    cleaned = re.sub(r"_+", "_", cleaned)
    if not cleaned:
        cleaned = "untitled"

    first_part, dot, remainder = cleaned.partition(".")
    if first_part.upper() in WINDOWS_RESERVED_NAMES:
        cleaned = f"{first_part}_file{dot}{remainder}"
    name = cleaned[:max_length]
    return name.encode("utf-8")[:220].decode("utf-8", errors="ignore").rstrip(" .") or "untitled"


def safe_stem_from_relative(relative_path: str | Path) -> str:
    """Build a collision-resistant readable stem from a relative path."""

    parts = Path(relative_path).parts
    joined = "__".join(Path(part).stem if index == len(parts) - 1 else part for index, part in enumerate(parts))
    readable = safe_filename(joined)
    if len(parts) == 1 and readable == joined:
        return readable
    digest = hashlib.sha256(Path(relative_path).as_posix().encode("utf-8")).hexdigest()[:12]
    return f"{readable}-{digest}"


def publish_artifact(
    target: Path, source_type: str, write: Callable[[Path], object]
) -> tuple[Path, bool]:
    """Reuse equivalent artifacts and leave unrelated files and links untouched."""

    from .artifacts import fingerprint

    fd, name = tempfile.mkstemp(prefix=".pending-", suffix=target.suffix, dir=target.parent)
    os.close(fd)
    temporary = Path(name)
    try:
        write(temporary)
        size = temporary.stat().st_size
        digest = None
        for index in range(10_000):
            candidate = target if index == 0 else target.with_name(f"{target.stem}_{index:03d}{target.suffix}")
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                temporary.replace(candidate)
                return candidate, True
            if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            if source_type != "excel_table" and info.st_size != size:
                continue
            if digest is None:
                digest = fingerprint(temporary, source_type)
            try:
                existing = fingerprint(candidate, source_type)
            except (OSError, BadZipFile):
                continue
            if digest == existing:
                return candidate, False
        raise RuntimeError(f"Cannot allocate a unique path for {target}")
    finally:
        temporary.unlink(missing_ok=True)


def path_to_posix(path: str | Path) -> str:
    """Return a stable POSIX-style string for paths saved in reports/metadata."""

    return Path(path).as_posix()


def is_blank(value: Any) -> bool:
    """Return True for empty, NaN, and whitespace-only cells."""

    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    import pandas as pd

    try:
        if pd.isna(value):
            return True
    except (TypeError, ValueError):
        pass
    return False


def normalize_cell(value: Any) -> Any:
    """Trim strings and convert blank strings to pandas NA."""

    if is_blank(value):
        import pandas as pd
        return pd.NA
    if isinstance(value, str):
        return value.strip()
    return value


def escape_markdown_cell(value: Any) -> str:
    """Escape a cell for a simple Markdown table."""

    if is_blank(value):
        return ""
    text = str(value).replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")
    text = text.replace("|", r"\|")
    return text.strip()


def dataframe_to_markdown(df: pd.DataFrame) -> str:
    """Render a DataFrame as a compact GitHub-style Markdown table."""

    if not len(df.columns):
        return "_空表_"

    columns = [escape_markdown_cell(col) or f"column_{idx + 1}" for idx, col in enumerate(df.columns)]
    lines = [
        "| " + " | ".join(columns) + " |",
        "| " + " | ".join("---" for _ in columns) + " |",
    ]
    for row in df.itertuples(index=False, name=None):
        cells = [escape_markdown_cell(value) for value in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def dataframe_density(df: pd.DataFrame) -> float:
    """Return non-empty cell density for a DataFrame."""

    if df.empty or df.shape[0] == 0 or df.shape[1] == 0:
        return 0.0
    non_empty = int(df.notna().sum().sum())
    return non_empty / float(df.shape[0] * df.shape[1])


def json_sanitize(value: Any) -> Any:
    """Convert common Python objects to JSON-friendly values."""

    if is_dataclass(value):
        return json_sanitize(asdict(value))
    if isinstance(value, Path):
        return path_to_posix(value)
    if isinstance(value, dict):
        return {str(k): json_sanitize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [json_sanitize(item) for item in value]
    if value is None or isinstance(value, (str, int)):
        return value
    import pandas as pd
    if pd.isna(value):
        return None
    return value


def dump_json(data: Any, path: str | Path) -> None:
    """Write JSON with UTF-8 and Chinese-friendly formatting."""

    Path(path).write_text(
        json.dumps(json_sanitize(data), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
