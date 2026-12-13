"""Configuration loading from YAML, .env, environment variables, and CLI overrides."""

from __future__ import annotations

import copy
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

import yaml
from dotenv import dotenv_values


class ConfigError(RuntimeError):
    """Raised for invalid or missing configuration."""


VECTOR_PROVIDERS = ("pgvector", "qdrant", "elasticsearch", "opensearch", "milvus", "chroma")
PROVIDER_NAMES = ("ragflow", "dify", "weknora", "fastgpt", *VECTOR_PROVIDERS)

DEFAULT_CONFIG: dict[str, Any] = {
    "provider": "ragflow",
    "scan": {"max_file_mb": None, "exclude_patterns": []},
    "dify": {"base_url": "https://api.dify.ai/v1", "api_key": "", "dataset_id": ""},
    "weknora": {"base_url": "http://localhost:8080", "api_key": "", "dataset_id": ""},
    "pgvector": {"base_url": "postgresql://postgres@localhost:5432/postgres", "api_key": "", "dataset_id": "knowledge"},
    "fastgpt": {"base_url": "http://localhost:3000", "api_key": "", "dataset_id": ""},
    "elasticsearch": {"base_url": "http://localhost:9200", "api_key": "", "dataset_id": "knowledge"},
    "opensearch": {"base_url": "http://localhost:9200", "api_key": "", "dataset_id": "knowledge"},
    "milvus": {"base_url": "http://localhost:19530", "api_key": "", "dataset_id": "knowledge"},
    "chroma": {"base_url": "http://localhost:8000", "api_key": "", "dataset_id": "knowledge"},
    "qdrant": {"base_url": "http://localhost:6333", "api_key": "", "dataset_id": "knowledge"},
    "embedding": {"base_url": "http://localhost:11434/v1", "model": "bge-m3", "api_key": ""},
    "ragflow": {
        "base_url": "http://127.0.0.1:9380",
        "api_key": "replace_with_your_api_key",
        "dataset_name": "企业知识库",
        "embedding_model": "bge-m3@Ollama",
        "language": "Chinese",
        "permission": "me",
        "default_chunk_method": "naive",
    },
    "paths": {
        "input_dir": "./input_files",
        "processed_dir": "./processed",
        "report_dir": "./reports",
        "log_dir": "./logs",
        "state_dir": None,
    },
    "upload": {
        "duplicate_strategy": "skip",
        "clean_processed_before_run": True,
        "parse_batch_size": 20,
        "wait_until_finished": True,
        "poll_interval_seconds": 10,
        "max_wait_minutes": 180,
    },
    "word": {
        "mode": "copy_docx",
        "chunk_method": "naive",
        "parser_config": {
            "chunk_token_num": 512,
            "delimiter": "\n",
            "layout_recognize": "DeepDOC",
            "html4excel": False,
            "raptor": {"use_raptor": False},
            "graphrag": {"use_graphrag": False},
        },
    },
    "excel": {
        "split_sheets": True,
        "remove_empty_rows": True,
        "remove_empty_cols": True,
        "fill_merged_cells": True,
        "output_table_format": "xlsx",
        "table_chunk_method": "table",
        "text_chunk_method": "naive",
        "min_rows_for_table": 5,
        "min_cols_for_table": 2,
        "table_density_threshold": 0.25,
        "parser_config_table": {},
        "parser_config_text": {
            "chunk_token_num": 512,
            "delimiter": "\n",
            "layout_recognize": "DeepDOC",
            "html4excel": False,
            "raptor": {"use_raptor": False},
            "graphrag": {"use_graphrag": False},
        },
    },
    "retrieval_test": {
        "enabled": False,
        "expected_sources": {},
        "questions": ["请概括该知识库的主要内容", "有哪些重要制度或表格字段？"],
        "similarity_threshold": 0.2,
        "vector_similarity_weight": 0.3,
        "top_k": 10,
        "page_size": 10,
    },
    "logging": {"level": "INFO"},
}


@dataclass
class RagflowConfig:
    base_url: str
    api_key: str
    dataset_name: str
    embedding_model: str
    language: str = "Chinese"
    permission: str = "me"
    default_chunk_method: str = "naive"
    api_version: str = "0.x"


@dataclass
class KnowledgeAPIConfig:
    base_url: str
    api_key: str = field(repr=False)
    dataset_id: str


@dataclass
class EmbeddingConfig:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)


def validate_vector_url(value: str, *, postgres: bool = False) -> None:
    """Validate before using or saving an address. Passwords belong in separate fields."""
    try:
        url = urlsplit(value)
        valid = bool(url.hostname and url.port != 0 and url.password is None and not url.fragment)
        valid = valid and not any(ord(c) < 33 or c.isspace() or c == "\\" for c in value)
        if postgres:
            # Python 3.10's strict parser treats an empty query as a malformed field.
            settings = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True) if url.query else []
            valid = (valid and url.scheme in {"postgres", "postgresql"} and url.username and
                     re.fullmatch(r"/[^/]+", url.path) and len(settings) <= 1 and
                     not any(ord(c) < 32 for c in unquote(url.path + (url.username or ""))) and
                     all(k == "sslmode" and v in {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
                         for k, v in settings))
        else:
            valid = valid and url.scheme in {"http", "https"} and url.username is None and not url.query
    except (ValueError, TypeError, AttributeError):
        valid = False
    if not valid:
        if postgres:
            raise ConfigError("请填写 postgresql://用户名@主机:端口/数据库，可附加 sslmode。密码请单独填写。")
        raise ConfigError("请填写有效的 HTTP(S) 服务地址，密钥请单独填写。")


def validate_vector_target(provider: str, target: KnowledgeAPIConfig, embedding: EmbeddingConfig) -> None:
    validate_vector_url(target.base_url, postgres=provider == "pgvector")
    validate_vector_url(embedding.base_url)
    if not isinstance(target.dataset_id, str) or not re.fullmatch(r"[\w-]{1,128}", target.dataset_id):
        raise ConfigError("集合名称可使用 1 至 128 个字母、汉字、数字、下划线或短横线。")
    if provider in {"elasticsearch", "opensearch"} and not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", target.dataset_id):
        raise ConfigError("索引名请以小写英文字母或数字开头，仅使用小写字母、数字、短横线和下划线。")
    if provider == "milvus" and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", target.dataset_id):
        raise ConfigError("Milvus 集合名请以英文字母或下划线开头，仅使用英文字母、数字和下划线。")
    if provider == "chroma" and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,126}[a-zA-Z0-9]", target.dataset_id):
        raise ConfigError("ChromaDB 集合名至少 3 个字符，以英文字母或数字开头和结尾，中间可以用短横线和下划线。")
    if (not isinstance(embedding.model, str) or not embedding.model.strip() or
            any(ord(c) < 32 or ord(c) == 127 for c in embedding.model)):
        raise ConfigError("请填写嵌入服务中可用的模型名称。")
    for key in (target.api_key, embedding.api_key):
        if not isinstance(key, str) or any(ord(c) < 32 for c in key):
            raise ConfigError("数据库凭据和嵌入密钥须为单行文本。")
    http_keys = [embedding.api_key]
    if provider != "pgvector":
        http_keys.append(target.api_key)
    if any(not 33 <= ord(c) <= 126 for key in http_keys for c in key):
        raise ConfigError("HTTP API 密钥含空格或不支持的字符，请重新复制密钥。")


@dataclass
class ScanConfig:
    max_file_mb: float | None
    exclude_patterns: list[str]


@dataclass
class PathsConfig:
    input_dir: Path
    processed_dir: Path
    report_dir: Path
    log_dir: Path
    state_dir: Path | None = None


@dataclass
class UploadConfig:
    duplicate_strategy: str = "skip"
    clean_processed_before_run: bool = True
    parse_batch_size: int = 20
    wait_until_finished: bool = True
    poll_interval_seconds: int = 10
    max_wait_minutes: int = 180


@dataclass
class WordConfig:
    mode: str = "copy_docx"
    chunk_method: str = "naive"
    parser_config: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExcelConfig:
    split_sheets: bool = True
    remove_empty_rows: bool = True
    remove_empty_cols: bool = True
    fill_merged_cells: bool = True
    output_table_format: str = "xlsx"
    table_chunk_method: str = "table"
    text_chunk_method: str = "naive"
    min_rows_for_table: int = 5
    min_cols_for_table: int = 2
    table_density_threshold: float = 0.25
    parser_config_table: dict[str, Any] = field(default_factory=dict)
    parser_config_text: dict[str, Any] = field(default_factory=dict)


@dataclass
class RetrievalTestConfig:
    enabled: bool = False
    questions: list[str] = field(default_factory=list)
    similarity_threshold: float = 0.2
    vector_similarity_weight: float = 0.3
    top_k: int = 10
    page_size: int = 10
    expected_sources: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class LoggingConfig:
    level: str = "INFO"


@dataclass
class AppConfig:
    ragflow: RagflowConfig
    paths: PathsConfig
    upload: UploadConfig
    word: WordConfig
    excel: ExcelConfig
    retrieval_test: RetrievalTestConfig
    logging: LoggingConfig
    config_path: Path
    provider: str
    dify: KnowledgeAPIConfig
    weknora: KnowledgeAPIConfig
    scan: ScanConfig
    pgvector: KnowledgeAPIConfig
    qdrant: KnowledgeAPIConfig
    fastgpt: KnowledgeAPIConfig
    elasticsearch: KnowledgeAPIConfig
    opensearch: KnowledgeAPIConfig
    milvus: KnowledgeAPIConfig
    chroma: KnowledgeAPIConfig
    embedding: EmbeddingConfig


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge user YAML values into defaults."""

    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _resolve_path(value: str | Path, base_dir: Path) -> Path:
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ConfigError("Every paths entry must be a non-empty directory path")
    path = Path(value)
    if path.is_absolute():
        return path.resolve()
    return (base_dir / path).resolve()


def load_config(
    config_path: str | Path,
    input_dir_override: str | Path | None = None,
    require_ragflow: bool = True,
    provider_override: str | None = None,
) -> AppConfig:
    """Load the application configuration.

    Process environment overrides the configuration directory's .env, then YAML.
    require_ragflow retains the legacy parameter name and checks the active provider.
    """

    path = Path(config_path).resolve()
    base_dir = path.parent
    env_path = base_dir / ".env"
    environment = {**dotenv_values(env_path), **os.environ}

    if path.exists():
        try:
            raw = yaml.safe_load(path.read_text(encoding="utf-8-sig")) or {}
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            location = f" at line {mark.line + 1}" if mark else ""
            raise ConfigError(f"Invalid YAML in {path.name}{location}") from None
    else:
        raise ConfigError(f"Config file does not exist: {path}")

    if not isinstance(raw, dict):
        raise ConfigError("Expected a YAML mapping at the top level")
    data = deep_merge(DEFAULT_CONFIG, raw)
    for name, defaults in DEFAULT_CONFIG.items():
        if isinstance(defaults, dict) and not isinstance(data[name], dict):
            raise ConfigError(f"{name} must be a YAML mapping")
        if isinstance(defaults, dict):
            extra = data[name].keys() - defaults.keys()
            if name == "ragflow":
                extra.discard("api_version")
            if extra:
                raise ConfigError(f"Unknown {name} setting: {next(iter(extra))}")
    provider = provider_override or data["provider"]
    limit = data["scan"]["max_file_mb"]
    if limit is not None and (type(limit) not in (int, float) or not 0 < limit < float("inf")):
        raise ConfigError("scan.max_file_mb must be a positive number or null")
    patterns = data["scan"]["exclude_patterns"]
    if not isinstance(patterns, list) or not all(isinstance(p, str) for p in patterns):
        raise ConfigError("scan.exclude_patterns must be a list of patterns")
    retrieval = data["retrieval_test"]
    questions = retrieval["questions"]
    if not isinstance(questions, list) or not all(isinstance(q, str) and q.strip() for q in questions):
        raise ConfigError("retrieval_test.questions must be a list of questions")
    labels = retrieval["expected_sources"]
    if not isinstance(labels, dict) or any(
        q not in questions or not isinstance(names, list) or not names or
        not all(isinstance(name, str) and name.strip() for name in names)
        for q, names in labels.items()
    ):
        raise ConfigError("retrieval_test.expected_sources must map configured questions to non-empty lists of sources")
    for key in ("top_k", "page_size"):
        if type(retrieval[key]) is not int or retrieval[key] < 1:
            raise ConfigError(f"retrieval_test.{key} must be a positive integer")
    if provider not in PROVIDER_NAMES:
        raise ConfigError("provider must be one of " + ", ".join(PROVIDER_NAMES))
    optional_keys = {*VECTOR_PROVIDERS, "embedding"}
    env_fields = {"api_key", "base_url", "dataset_id", "dataset_name", "embedding_model", "model"}
    for name in (*PROVIDER_NAMES, "embedding"):
        fields = env_fields.intersection(data[name])
        if name == "ragflow":
            fields.add("api_version")
        for key in fields:
            value = environment.get(f"{name}_{key}".upper())
            if value or (value == "" and key == "api_key" and name in optional_keys):
                data[name][key] = value
    if input_dir_override:
        data["paths"]["input_dir"] = str(input_dir_override)

    duplicate_strategy = str(data["upload"].get("duplicate_strategy", "skip")).lower()
    if duplicate_strategy not in {"skip", "overwrite", "rename"}:
        raise ConfigError("upload.duplicate_strategy must be one of: skip, overwrite, rename")

    word_mode = str(data["word"].get("mode", "copy_docx")).lower()
    if word_mode not in {"copy_docx", "convert_to_markdown"}:
        raise ConfigError("word.mode must be one of: copy_docx, convert_to_markdown")
    data["word"]["mode"] = word_mode
    data["upload"]["duplicate_strategy"] = duplicate_strategy
    for key in ("parse_batch_size", "poll_interval_seconds", "max_wait_minutes"):
        if type(data["upload"][key]) is not int or data["upload"][key] < 1:
            raise ConfigError(f"upload.{key} must be a positive integer")
    for section, keys in (("upload", ("wait_until_finished", "clean_processed_before_run")),
                          ("retrieval_test", ("enabled",)), ("excel", ("split_sheets", "remove_empty_rows", "remove_empty_cols", "fill_merged_cells"))):
        for key in keys:
            if type(data[section][key]) is not bool:
                raise ConfigError(f"{section}.{key} must be true or false")
    if str(data["ragflow"].get("api_version", "0.x")) not in ("0.x", "1.0"):
        raise ConfigError("ragflow.api_version must be '0.x' or '1.0'")
    data["ragflow"]["api_version"] = str(data["ragflow"].get("api_version", "0.x"))
    if require_ragflow and provider == "fastgpt" and str(data[provider]["base_url"]).rstrip("/").endswith("/api"):
        raise ConfigError("请填写 FastGPT 服务根地址，去掉结尾的 /api。")
    if require_ragflow and provider in VECTOR_PROVIDERS:
        validate_vector_target(provider, KnowledgeAPIConfig(**data[provider]), EmbeddingConfig(**data["embedding"]))
        if retrieval["top_k"] > 100:
            raise ConfigError("向量库检索支持返回 1 至 100 条片段。")
    elif require_ragflow:
        target = data[provider]
        keys = ["api_key", "base_url"] + (["dataset_name", "embedding_model"] if provider == "ragflow" else ["dataset_id"])
        for key in keys:
            if not isinstance(target[key], str) or not target[key].strip() or target[key] == "replace_with_your_api_key":
                raise ConfigError(f"Configure {provider}.{key} for this build")
        url = urlsplit(target["base_url"])
        if url.scheme not in ("http", "https") or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ConfigError(f"{provider}.base_url must be an HTTP(S) service URL")
    paths = PathsConfig(
        input_dir=_resolve_path(data["paths"]["input_dir"], base_dir),
        processed_dir=_resolve_path(data["paths"]["processed_dir"], base_dir),
        report_dir=_resolve_path(data["paths"]["report_dir"], base_dir),
        log_dir=_resolve_path(data["paths"]["log_dir"], base_dir),
        state_dir=_resolve_path(data["paths"]["state_dir"], base_dir) if data["paths"]["state_dir"] else None,
    )
    roots = [p.resolve() for p in vars(paths).values() if p is not None]
    for i, left in enumerate(roots):
        for right in roots[i + 1:]:
            if left.is_relative_to(right) or right.is_relative_to(left):
                raise ConfigError("Input, processed, report and log directories must be separate, non-nested paths")

    return AppConfig(
        ragflow=RagflowConfig(**data["ragflow"]),
        paths=paths,
        upload=UploadConfig(**data["upload"]),
        word=WordConfig(**data["word"]),
        excel=ExcelConfig(**data["excel"]),
        retrieval_test=RetrievalTestConfig(**data["retrieval_test"]),
        logging=LoggingConfig(**data["logging"]),
        config_path=path,
        provider=provider,
        dify=KnowledgeAPIConfig(**data["dify"]),
        weknora=KnowledgeAPIConfig(**data["weknora"]),
        pgvector=KnowledgeAPIConfig(**data["pgvector"]),
        qdrant=KnowledgeAPIConfig(**data["qdrant"]),
        fastgpt=KnowledgeAPIConfig(**data["fastgpt"]),
        elasticsearch=KnowledgeAPIConfig(**data["elasticsearch"]),
        opensearch=KnowledgeAPIConfig(**data["opensearch"]),
        milvus=KnowledgeAPIConfig(**data["milvus"]),
        chroma=KnowledgeAPIConfig(**data["chroma"]),
        embedding=EmbeddingConfig(**data["embedding"]),
        scan=ScanConfig(**data["scan"]),
    )
