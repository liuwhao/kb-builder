"""Compare selected source fingerprints with confirmed desktop publications, per target."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from concurrent.futures import CancelledError
from contextlib import closing
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import DEFAULT_CONFIG, VECTOR_PROVIDERS, deep_merge, validate_vector_url
from .desktop_connections import target_id
from .desktop_profiles import PROVIDERS
from .desktop_sources import source_digest


@dataclass(frozen=True)
class ChangeRow:
    key: str
    source: str
    state: str
    reason: str
    previous_batch: str = ""


@dataclass(frozen=True)
class ChangeReport:
    rows: tuple[ChangeRow, ...]
    has_baseline: bool
    has_unconfirmed: bool = False

    @property
    def counts(self):
        counts = Counter(row.state for row in self.rows)
        return {state: counts[state] for state in ("new", "changed", "unchanged", "unreadable")}


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _location(home):
    if home is None:
        from .desktop_jobs import data_home
        home = data_home()
    return Path(home) / "state" / "source_publications.sqlite3"


def _scope(profile):
    p = profile.normalized()
    if p.provider not in PROVIDERS or not p.dataset:
        raise ValueError("请先选择平台并填写目标知识库或向量集合。")
    validate_vector_url(p.base_url, postgres=p.provider == "pgvector")
    return target_id(p)


def _recipes(profile, settings, options):
    """Only settings affecting an artifact or its indexing affect that source's comparison."""
    override = {"provider": profile.provider}
    if settings is not None:
        override.update(word=asdict(settings.word), excel=asdict(settings.excel))
        override["ragflow"] = {"default_chunk_method": settings.ragflow.default_chunk_method,
                               "language": settings.ragflow.language}
    if options is not None:
        options.apply(override)
    config = deep_merge(DEFAULT_CONFIG, override)
    p = profile.normalized()
    index = {"revision": 1, "provider": p.provider}
    if p.provider in VECTOR_PROVIDERS:
        from .vector_text import CHUNK_SIZE, OVERLAP
        index.update(embedding_url=p.embedding_url, model=p.model, chars=CHUNK_SIZE, overlap=OVERLAP)
    if p.provider == "ragflow":
        index.update(model=p.model, api_version=p.api_version, language=config["ragflow"]["language"])
    word, excel = config["word"], config["excel"]
    if p.provider != "ragflow":
        word = {"mode": word["mode"]}
        excel = {k: v for k, v in excel.items() if "parser_config" not in k and "chunk_method" not in k}
    ordinary = config["ragflow"]["default_chunk_method"] if p.provider == "ragflow" else ""
    return {kind: _hash([index, value]) for kind, value in (
        ("word", word), ("sheet", excel), ("slide", "presentation"), ("document", ordinary))}


def _kind(name):
    return {".docx": "word", ".xls": "sheet", ".xlsx": "sheet", ".csv": "sheet",
            ".pptx": "slide"}.get(Path(name).suffix.lower(), "document")


def _source_id(relative):
    # Matches the staged logical name used as document provenance, independent of the batch's temp root.
    return _hash(relative.replace("\\", "/"))


def _previous_publications(path, scope, source_ids):
    previous = {}
    if not path.exists():
        return previous, False, False
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
            db.execute("BEGIN")
            # A second desktop can open the file during its very first write, before schema commit.
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='publications'").fetchone():
                return previous, False, False
            has_baseline = bool(db.execute(
                "SELECT 1 FROM publications WHERE target=? AND digest IS NOT NULL LIMIT 1", (scope,)).fetchone())
            has_unconfirmed = bool(db.execute(
                "SELECT 1 FROM publications WHERE target=? AND uncertain=1 LIMIT 1", (scope,)).fetchone())
            for start in range(0, len(source_ids), 400):
                keys = source_ids[start:start+400]
                placeholders = ",".join("?" for _ in keys)
                for key, digest, recipe, batch, uncertain in db.execute(
                        f"SELECT source, digest, recipe, batch, uncertain FROM publications "
                        f"WHERE target=? AND source IN ({placeholders})", [scope, *keys]):
                    previous[key] = digest, recipe, batch, uncertain
    except sqlite3.Error as exc:
        raise ValueError("无法读取本机发布记录，请检查运行目录和文件访问权限。") from exc
    return previous, has_baseline, has_unconfirmed


def compare_sources(items, profile, *, home=None, settings=None, options=None, cancelled=None) -> ChangeReport:
    scope = _scope(profile)
    recipes = _recipes(profile, settings, options)
    source_ids = [_source_id(item.relative_path) for item in items]
    previous, has_baseline, has_unconfirmed = _previous_publications(_location(home), scope, source_ids)
    rows = []
    for item, key in zip(items, source_ids):
        if cancelled is not None and cancelled():
            raise CancelledError("已关闭变更对比。")
        old, recipe, batch, uncertain = previous.get(key, (None, None, "", False))
        try:
            digest = source_digest(item)
        except (OSError, ValueError) as exc:
            state, reason = "unreadable", str(exc)
        else:
            if uncertain:
                state = "changed"
                reason = ("上次完整发布后，有一次提交未能全部确认。" if old is not None else
                          "以往提交未能完整确认，目标可能已有部分资料，请复核。")
            elif old is None:
                state, reason = "new", "该目标尚无此来源的完整发布记录。"
            elif old != digest:
                state, reason = "changed", "原文内容与上次完整发布不同。"
            elif recipe != recipes[_kind(item.name)]:
                state, reason = "changed", "处理设置或索引模型与上次完整发布不同。"
            else:
                state, reason = "unchanged", "原文和本机处理设置与上次完整发布一致。"
        rows.append(ChangeRow(item.key, item.display_source, state, reason, batch or ""))
    return ChangeReport(tuple(rows), has_baseline, has_unconfirmed)


def _published(row, provider):
    upload = row.get("upload_status")
    # RAGFlow skips by filename; such a receipt cannot establish this source's content.
    verified = upload == "uploaded" or (provider in {"dify", "weknora", "fastgpt"} and upload in {"resumed", "skipped_duplicate"})
    return (verified and str(row.get("parse_status", "")).upper() == "DONE" and bool(row.get("document_id"))
            and row.get("status") == "processed" and not row.get("error_message"))


def _intended_skip(row):
    return row.get("status") == "skipped" and (
        row.get("classification") == "skipped_empty_sheet" or
        row.get("error_message") == "sheet not selected because excel.split_sheets is false")


_SCHEMA = """CREATE TABLE IF NOT EXISTS publications (
    target TEXT NOT NULL, source TEXT NOT NULL, digest TEXT, recipe TEXT, batch TEXT,
    uncertain INTEGER NOT NULL, updated_ns INTEGER NOT NULL, PRIMARY KEY (target, source)
)"""


def record_publication(home, profile, manifest, report_payload, *, batch_id, settings=None, options=None,
                       finished_ns=None) -> int:
    """Checkpoint whole sources that have verified remote outcomes. Return confirmed source count."""
    summary = report_payload.get("summary") or {}
    if summary.get("mode") != "build" or summary.get("provider") != profile.provider:
        return 0
    scope = _scope(profile)
    target = (report_payload.get("dataset") or {}).get("id")
    if profile.provider != "ragflow" and target and target != profile.dataset.strip():
        raise ValueError("批次报告与当前连接的知识库不一致。")
    if manifest.get("version") != 1 or not isinstance(manifest.get("sources"), dict):
        raise ValueError("此批次缺少有效的来源指纹清单。")
    sources = manifest["sources"]
    by_original = {entry["original_path"]: relative for relative, entry in sources.items()}
    outcomes = defaultdict(list)
    for row in report_payload.get("details", ()):
        if not isinstance(row, dict) or (row.get("meta_fields") is not None and not isinstance(row["meta_fields"], dict)):
            raise ValueError("批次报告中的来源字段无效，未更新发布记录。")
        logical = (row.get("meta_fields") or {}).get("original_path")
        if logical not in sources:
            logical = by_original.get(row.get("original_path"))
        if logical in sources:
            outcomes[logical].append(row)
    accepted, unconfirmed = [], []
    recipes = _recipes(profile, settings, options)
    revision = time.time_ns() if finished_ns is None else finished_ns
    for relative, rows in outcomes.items():
        required = [r for r in rows if not _intended_skip(r)]
        source = sources[relative]
        key = _source_id(relative)
        if required and all(_published(r, profile.provider) for r in required):
            digest = source.get("sha256")
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("批次来源缺少有效的 SHA-256 指纹。")
            accepted.append((scope, key, digest, recipes[_kind(source["name"])], batch_id, revision))
        elif any(r.get("upload_status") and r["upload_status"] != "skipped_duplicate" for r in required):
            # Old bytes may only be partly present after an incomplete multi-sheet write.
            unconfirmed.append((scope, key, revision))
    if not accepted and not unconfirmed:
        return 0
    path = _location(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(_SCHEMA)
        db.executemany("""INSERT INTO publications(target, source, digest, recipe, batch, uncertain, updated_ns)
            VALUES (?, ?, ?, ?, ?, 0, ?) ON CONFLICT(target, source) DO UPDATE SET digest=excluded.digest,
            recipe=excluded.recipe, batch=excluded.batch, uncertain=0, updated_ns=excluded.updated_ns
            WHERE excluded.updated_ns >= publications.updated_ns""", accepted)
        db.executemany("""INSERT INTO publications(target, source, uncertain, updated_ns) VALUES (?, ?, 1, ?)
            ON CONFLICT(target, source) DO UPDATE SET uncertain=1, updated_ns=excluded.updated_ns
            WHERE excluded.updated_ns >= publications.updated_ns""", unconfirmed)
    return len(accepted)
