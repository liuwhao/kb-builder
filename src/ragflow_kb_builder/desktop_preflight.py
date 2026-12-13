"""Read-only local checks for a snapshot of the desktop source queue."""

from __future__ import annotations

import os
import stat
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .config import VECTOR_PROVIDERS
from .desktop_profiles import PROVIDERS, Profile, ProfileError, validate_profile
from .desktop_sources import SourceItem, _safe_stat, _stamp, source_digest
from .file_scanner import SUPPORTED_SUFFIXES


@dataclass(frozen=True)
class CheckIssue:
    area: str
    label: str
    message: str


@dataclass(frozen=True)
class PreflightReport:
    offline: bool
    provider: str
    target: str
    total: int
    available: int
    total_bytes: int
    formats: tuple[tuple[str, int], ...]
    issues: tuple[CheckIssue, ...]

    @property
    def ready(self) -> bool:
        return not self.issues


@dataclass(frozen=True)
class CopyReport:
    candidates: int
    groups: tuple[tuple[SourceItem, ...], ...]
    unreadable: tuple[CheckIssue, ...]

    def removal_keys(self, group_index: int, keep_key: str) -> tuple[str, ...]:
        """Recheck the chosen group before offering the other source keys to the live queue."""
        if not 0 <= group_index < len(self.groups):
            raise ValueError("请选择要整理的副本组。")
        group = self.groups[group_index]
        if len(group) < 2 or sum(item.key == keep_key for item in group) != 1:
            raise ValueError("请在选中组内选择一份要保留的来源。")
        expected = None
        for item in group:
            digest = source_digest(item)
            if expected is None:
                expected = digest
            elif digest != expected:
                raise ValueError(f"此组资料的内容已不同，请关闭检查后重新查找副本。{source_label(item)}")
        return tuple(item.key for item in group if item.key != keep_key)


def source_label(item: SourceItem) -> str:
    return str(item.path) if item.path is not None else item.display_source


def _source_problem(item: SourceItem) -> str:
    suffix = Path(item.name).suffix.lower()
    if suffix not in SUPPORTED_SUFFIXES or suffix == ".doc":
        return "此格式无法直接处理，请转换后重新添加。"
    if item.path is None:
        if not item.content or len(item.content) != item.size:
            return "粘贴文本为空或不完整，请重新添加正文。"
        return ""
    try:
        info = _safe_stat(item.path)
        if not stat.S_ISREG(info.st_mode) or _stamp(info) != item.stamp:
            return "文件自添加后已变更或替换，请核对后移除并重新添加。"
        # Opening the handle also detects sharing locks and access denied; no contents are read.
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(item.path, flags)
        try:
            if _stamp(os.fstat(fd))[:4] != item.stamp[:4]:
                return "文件在检查期间发生变化，请核对后重新添加。"
        finally:
            os.close(fd)
    except FileNotFoundError:
        return "文件或上级目录已移动或删除，请从当前位置重新添加。"
    except PermissionError:
        return "无法打开文件，请检查读取权限及占用文件的程序。"
    except ValueError:
        return "源路径已包含链接或重解析点，请选择原文件。"
    except OSError as exc:
        return f"无法访问文件，请检查位置及读取权限。{exc.strerror or ''}"
    return ""


def _connection_issues(profile: Profile, offline: bool) -> list[CheckIssue]:
    # Offline jobs use only the provider selection, even if there is an incomplete live draft.
    selected = Profile(provider=profile.provider) if offline else profile
    issues = []
    if not offline and profile.provider in PROVIDERS:
        required = [("API 服务地址", profile.base_url), ("知识库 API Key", profile.api_key),
                    ("知识库名称" if profile.provider == "ragflow" else "知识库 ID", profile.dataset)]
        if profile.provider in VECTOR_PROVIDERS:
            field = "索引名称" if profile.provider in {"elasticsearch", "opensearch"} else "集合名称"
            required = [("数据库地址", profile.base_url), (field, profile.dataset),
                        ("嵌入服务地址", profile.embedding_url), ("嵌入模型", profile.model)]
        if profile.provider == "ragflow":
            required.append(("嵌入模型", profile.model))
        for label, value in required:
            if isinstance(value, str) and (not value.strip(" ") or
                    (label == "知识库 API Key" and value.strip(" ") == "replace_with_your_api_key")):
                issues.append(CheckIssue("connection", label, f"请在平台连接页填写{label}。"))
    try:
        # Missing fields are already listed individually. Still validate supplied values.
        validate_profile(selected, offline=offline or bool(issues))
    except ProfileError as exc:
        issues.append(CheckIssue("connection", "平台连接", str(exc)))
    return issues


def inspect_batch(items: Sequence[SourceItem], profile: Profile, offline: bool) -> PreflightReport:
    """Check current sources and local configuration without parsing, staging or contacting a provider."""
    issues = []
    if not items:
        issues.append(CheckIssue("sources", "资料队列", "请先添加文件、文件夹或一段文本。"))
    formats: Counter[str] = Counter()
    logical_names = set()
    available = 0
    for item in items:
        formats[Path(item.name).suffix.lower().lstrip(".").upper() or "无后缀"] += 1
        relative = Path(item.relative_path)
        logical = item.relative_path.casefold()
        if relative.drive or relative.is_absolute() or len(relative.parts) != 2 or ".." in relative.parts:
            problem = "资料的输出路径无效，请移除并重新添加。"
        elif logical in logical_names:
            problem = "资料的输出路径与队列中的另一项相同，请改名后重新添加。"
        else:
            problem = _source_problem(item)
        logical_names.add(logical)
        if problem:
            issues.append(CheckIssue("sources", source_label(item), problem))
        else:
            available += 1
    issues.extend(_connection_issues(profile, offline))
    target = profile.dataset.strip() if not offline and isinstance(profile.dataset, str) else ""
    key = profile.api_key.strip() if not offline and isinstance(profile.api_key, str) else ""
    if key:
        target = target.replace(key, "••••••")
    return PreflightReport(offline, profile.provider, target, len(items), available, sum(i.size for i in items),
                           tuple(sorted(formats.items())), tuple(issues))


def find_content_copies(items: Sequence[SourceItem], *, cancelled: Callable[[], bool] | None = None) -> CopyReport:
    """Compare original bytes in size-matched groups, without changing the selection."""
    by_size: dict[int, list[SourceItem]] = defaultdict(list)
    for item in items:
        by_size[item.size].append(item)
    candidates = 0
    groups = []
    unreadable = []
    for members in by_size.values():
        if len(members) < 2:
            continue
        matching: dict[str, list[SourceItem]] = defaultdict(list)
        for item in members:
            if cancelled and cancelled():
                raise InterruptedError("已结束查找。")
            candidates += 1
            try:
                digest = source_digest(item)
            except (OSError, ValueError):
                unreadable.append(CheckIssue("sources", source_label(item), "文件已变化或无法读取，请核对后重新添加。"))
            else:
                matching[digest].append(item)
        groups.extend(tuple(matches) for matches in matching.values() if len(matches) > 1)
    return CopyReport(candidates, tuple(groups), tuple(unreadable))
