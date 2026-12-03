"""Browse local batch summaries without loading detailed reports or source files."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .desktop_profiles import PROVIDER_LABELS as _PROVIDERS
from .desktop_jobs import BatchResult, batch_directories, read_batch


MODES = ("离线打包", "正式入库")
STATES = ("已结束", "需检查", "已提交", "含跳过项")
PAGE_SIZE = 50


@dataclass(frozen=True)
class HistoryRow:
    directory: Path
    time: str
    mode: str
    state: str
    count: str
    target: str


@dataclass(frozen=True)
class HistoryPage:
    rows: tuple[HistoryRow, ...]
    more: bool
    unreadable: int


def _start_time(result: BatchResult) -> str:
    start = result.summary.get("started_at")
    try:
        value = datetime.fromisoformat(start) if isinstance(start, str) else None
    except ValueError:
        value = None
    if value is None:
        try:
            value = datetime.strptime(result.directory.name[:24], "%Y-%m-%d_%H%M%S_%f")
        except ValueError:
            return "未记录时间"
    return value.strftime("%Y-%m-%d %H:%M:%S")


def history_row(result: BatchResult) -> HistoryRow:
    info = result.summary
    offline = info.get("mode") == "dry_run"
    provider = _PROVIDERS.get(str(info.get("provider", "")), "未知平台")
    targets = [v for v in (info.get("target_name"), info.get("target_id")) if isinstance(v, str) and v]
    target = "本地文档包" if offline else provider + " · " + (" / ".join(dict.fromkeys(targets)) or "未记录目标")
    state = "已结束"
    if result.exit_code or info.get("run_error") or any(info.get(key) for key in (
            "issue_count", "failed_file_count", "parse_fail_count", "parse_timeout_count", "upload_failed_count")):
        state = "需检查"
    elif info.get("pending_count"):
        state = "已提交"
    elif info.get("skipped_file_count"):
        state = "含跳过项"
    count = info.get("source_count")
    return HistoryRow(result.directory, _start_time(result), MODES[0 if offline else 1], state,
                      f"{count:,}" if type(count) is int else "—", target)


class HistoryCatalog:
    """Single-worker cursor. Cache small display rows, and read only through the next page."""

    def __init__(self, home: Path | None = None):
        self.paths = sorted(batch_directories(home), reverse=True)
        self.loaded: list[HistoryRow | None] = []
        self.unreadable = 0
        self._filters = None
        self._matches: list[HistoryRow] = []
        self._position = 0

    def page(self, number=0, *, mode="", state="", query="", cancelled: Callable[[], bool] = lambda: False):
        query = query.strip().casefold()
        filters = mode, state, query
        if filters != self._filters:
            self._filters = filters
            self._matches = []
            self._position = 0
        start = max(number, 0) * PAGE_SIZE
        stop = start + PAGE_SIZE
        while len(self._matches) <= stop and self._position < len(self.paths):
            if cancelled():
                return None
            if self._position == len(self.loaded):
                try:
                    result = read_batch(self.paths[self._position])
                    row = history_row(result) if result else None
                except (OSError, ValueError, RecursionError):
                    self.unreadable += 1
                    row = None
                self.loaded.append(row)
            row = self.loaded[self._position]
            self._position += 1
            if row is None or (mode and row.mode != mode) or (state and row.state != state):
                continue
            if query and not all(part in (row.time + " " + row.target).casefold() for part in query.split()):
                continue
            self._matches.append(row)
        return HistoryPage(tuple(self._matches[start:stop]), len(self._matches) > stop, self.unreadable)
