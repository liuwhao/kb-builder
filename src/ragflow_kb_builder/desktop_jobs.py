"""Execute a desktop batch using the standard CLI, retaining its own reports and output."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import yaml

from .artifacts import atomic_output
from .config import AppConfig
from .desktop_changes import record_publication
from .desktop_options import BatchOptions
from .desktop_profiles import Profile, profile_environment, validate_profile
from .desktop_runner import run_cli
from .desktop_sources import SourceItem, stage_sources
from .html_report import record_outcome


_STAGES = {"Preprocess": "预处理资料", "Upload": "上传文档", "Parse": "提交解析批次", "Index": "等待索引完成"}
_PROGRESS = re.compile(r"^(Preprocess|Upload|Parse|Index):\s*\d+%\|.*?\|\s*(\d+)/(\d+)")


def _readable_event(line: str) -> str:
    """Keep the detailed CLI log on disk and show task-level events in the workbench."""
    # tqdm can leave a progress line open when the logger emits an error on the same stream.
    fields = line.split(" | ", 3)
    message = fields[-1]
    if len(fields) < 4:
        match = _PROGRESS.match(line)
        if match:
            stage, completed, total = match.groups()
            return f"{_STAGES[stage]}　{completed} / {total}"
        if line.startswith("Index: 0doc"):
            return "没有需要等待的索引任务。"
    if message.startswith("Upload failed for "):
        return "上传失败 · " + message.removeprefix("Upload failed for ")
    scanned = re.fullmatch(r"Scanned (\d+) supported files and (\d+) skipped files\.", message)
    if scanned:
        return f"扫描完成，可处理 {scanned[1]} 个文件，跳过 {scanned[2]} 项。"
    prepared = re.fullmatch(r"Prepared (\d+) documents\. Target: .+", message)
    if prepared:
        return f"预处理结束，共得到 {prepared[1]} 份待导入文档。"
    if message.startswith("Portable bundle:"):
        return "文档包已生成，可在输出目录中打开 documents.zip。"
    if message.startswith("Report:"):
        return "批次报告已生成。"
    if message.startswith("Config error:"):
        return "配置需要检查 · " + message.removeprefix("Config error:").strip()
    if message.startswith("Another build is using"):
        return "另一个批次正在使用同一目录，请等待该任务结束后再试。"
    return message


def data_home() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "KB Builder"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "kb-builder"


@dataclass(frozen=True)
class BatchResult:
    directory: Path
    exit_code: int
    summary: dict

    @property
    def report_path(self) -> Path | None:
        base = "preprocess_report" if self.summary.get("mode") == "dry_run" else "build_report"
        path = self.directory / "reports" / f"{base}.html"
        return path if path.is_file() else None

    @property
    def bundle_path(self) -> Path | None:
        path = self.directory / "reports" / "documents.zip"
        return path if path.is_file() else None


def batch_directories(home: Path | None = None) -> Iterator[Path]:
    folder = (home or data_home()) / "batches"
    if not folder.exists():
        return
    with os.scandir(folder) as entries:
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False) and not (
                    getattr(entry.stat(follow_symlinks=False), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    yield Path(entry.path)
            except FileNotFoundError:
                continue


def read_batch(directory: Path) -> BatchResult | None:
    path = directory / "batch.json"
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None  # The batch may still be running.
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("批次摘要需要是普通文件")
    with path.open("rb") as handle:
        data = handle.read(512 * 1024 + 1)
    if len(data) > 512 * 1024:
        raise ValueError("批次摘要超出大小上限")
    record = json.loads(data)
    if not isinstance(record, dict) or not isinstance(record.get("summary"), dict) or type(record.get("exit_code")) is not int:
        raise ValueError("无法读取批次摘要")
    return BatchResult(directory, record["exit_code"], record["summary"])


def recent_batches(limit: int = 8, home: Path | None = None) -> list[BatchResult]:
    batches = []
    if limit <= 0:
        return batches
    for directory in sorted(batch_directories(home), reverse=True):
        try:
            result = read_batch(directory)
            if result:
                batches.append(result)
        except (ValueError, OSError, RecursionError):
            continue
        if len(batches) >= limit:
            break
    return batches


def run_batch(sources: Sequence[SourceItem], profile: Profile, offline: bool,
              on_line: Callable[[str], None], *, home: Path | None = None,
              settings: AppConfig | None = None, options: BatchOptions | None = None,
              target_name: str = "") -> BatchResult:
    """Blocking worker entry. Credentials are passed only in the child environment."""
    if not sources:
        raise ValueError("请先添加文件、文件夹或一段文本。")
    selected = Profile(provider=profile.provider) if offline else profile.normalized()
    validate_profile(selected, offline=offline)
    env = {} if offline else profile_environment(selected)
    home = (home or data_home()).resolve()
    started = datetime.now().astimezone()
    on_line(f"正在准备 {len(sources)} 份资料…")
    with stage_sources(sources) as staged:
        batch_name = started.strftime("%Y-%m-%d_%H%M%S_%f") + "-" + uuid.uuid4().hex[:6]
        directory = home / "batches" / batch_name
        directory.mkdir(parents=True)
        provenance = directory / "sources.json"
        shutil.copyfile(staged.manifest_path, provenance)
        config = {
            "provider": profile.provider,
            "paths": {
                "input_dir": str(staged.input_dir),
                "processed_dir": str(directory / "processed"),
                "report_dir": str(directory / "reports"),
                "log_dir": str(directory / "logs"),
                "state_dir": str(home / "state"),
            },
        }
        if settings:
            # SourceQueue already applied scan rules to the original names at selection time.
            for section in ("word", "excel", "upload", "retrieval_test", "logging"):
                config[section] = asdict(getattr(settings, section))
            # Only non-secret processing preferences are imported. The form always owns the destination.
            config["ragflow"] = {key: getattr(settings.ragflow, key)
                                 for key in ("default_chunk_method", "language", "permission")}
        if options is not None:
            options.apply(config)
        # This temporary YAML lives outside the input folder and is removed when staging finishes.
        config_path = staged.input_dir.parent / "job.yaml"
        config_path.write_text(yaml.safe_dump(config, allow_unicode=True, sort_keys=False), encoding="utf-8")
        on_line("开始离线预处理和打包。" if offline else f"开始处理资料并提交到 {selected.provider}。")

        def display(line: str) -> None:
            event = _readable_event(line)
            on_line(selected.redact(event))

        exit_code = run_cli(config_path, staged.input_dir, profile.provider, offline, display, env, provenance)

    stem = "preprocess_report" if offline else "build_report"
    summary = {"provider": profile.provider, "mode": "dry_run" if offline else "build"}
    dataset = {}
    report = directory / "reports" / f"{stem}.json"
    if report.is_file():
        payload = json.loads(report.read_text(encoding="utf-8"))
        summary.update(payload["summary"])
        dataset = payload.get("dataset") or {}
        groups = Counter(record_outcome(row)[0] for row in payload.get("details", []))
        summary["pending_count"] = groups["submit"]
        summary["issue_count"] = groups["issue"]
        if not offline:
            try:
                summary["confirmed_source_count"] = record_publication(
                    home, selected, json.loads(provenance.read_bytes()), payload, batch_id=directory.name,
                    settings=settings, options=options, finished_ns=report.stat().st_mtime_ns)
            except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as exc:
                warning = f"未能更新本机变更对比记录。{selected.redact(str(exc))}"
                summary["change_baseline_warning"] = warning
                on_line(warning)
    summary["source_count"] = len(sources)
    summary["started_at"] = started.isoformat(timespec="seconds")
    if not offline:
        summary["target_name"] = target_name or (selected.dataset if selected.provider == "ragflow" else "")
        summary["target_id"] = str(dataset.get("id") or dataset.get("dataset_id") or dataset.get("kb_id")
                                   or (selected.dataset if selected.provider != "ragflow" else ""))
        for key in ("target_name", "target_id"):
            summary[key] = selected.redact(summary[key])
    with atomic_output(directory / "batch.json") as pending:
        pending.write_text(json.dumps({"exit_code": exit_code, "summary": summary}, ensure_ascii=False), encoding="utf-8")
    return BatchResult(directory, exit_code, summary)
