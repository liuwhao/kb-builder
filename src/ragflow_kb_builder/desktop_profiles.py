"""User-local connection profiles, optional Windows key protection, and read-only probes."""

from __future__ import annotations

import base64
import ctypes
import json
import os
import tempfile
from contextlib import closing
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests

from .config import (DEFAULT_CONFIG, PROVIDER_NAMES, VECTOR_PROVIDERS, ConfigError, EmbeddingConfig,
                     KnowledgeAPIConfig, validate_vector_target)
from .http_auth import explicit_headers


class ProfileError(ValueError):
    """A connection-profile error suitable for display in the desktop window."""


PROVIDER_LABELS = {"ragflow": "RAGFlow", "dify": "Dify", "weknora": "WeKnora",
                   "fastgpt": "FastGPT", "pgvector": "PostgreSQL / pgvector", "qdrant": "Qdrant",
                   "elasticsearch": "Elasticsearch", "opensearch": "OpenSearch",
                   "milvus": "Milvus", "chroma": "ChromaDB"}
PROVIDERS = PROVIDER_NAMES


@dataclass
class Profile:
    provider: str = "ragflow"
    base_url: str = ""
    dataset: str = ""
    model: str = ""
    api_version: str = "0.x"
    api_key: str = field(default="", repr=False)

    embedding_url: str = ""
    embedding_api_key: str = field(default="", repr=False)

    def target_config(self) -> KnowledgeAPIConfig:
        return KnowledgeAPIConfig(self.base_url, self.api_key, self.dataset)

    def embedding_config(self) -> EmbeddingConfig:
        return EmbeddingConfig(self.embedding_url, self.model, self.embedding_api_key)

    def redact(self, value: str) -> str:
        for secret in sorted({self.api_key, self.embedding_api_key} - {""}, key=len, reverse=True):
            value = value.replace(secret, "••••••")
        return value

    def normalized(self) -> Profile:
        return replace(self, base_url=self.base_url.strip(" ").rstrip("/"), dataset=self.dataset.strip(" "),
                       model=self.model.strip(" "), embedding_url=self.embedding_url.strip(" ").rstrip("/"),
                       api_key=self.api_key if self.provider == "pgvector" else self.api_key.strip(" "),
                       embedding_api_key=self.embedding_api_key.strip(" "))


def _check_provider(provider: str) -> None:
    if provider not in PROVIDERS:
        raise ProfileError("请选择列表中的知识库平台或向量数据库。")


def validate_profile(profile: Profile, *, offline: bool = False) -> None:
    _check_provider(profile.provider)
    for value in vars(profile).values():
        if not isinstance(value, str) or any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ProfileError("连接参数必须是单行文本，请清除换行符或制表符。")
    p = profile.normalized()
    if p.provider in VECTOR_PROVIDERS:
        target, embedding = p.target_config(), p.embedding_config()
        if offline:
            # Allow partially completed local drafts while checking all supplied values.
            target.base_url = target.base_url or DEFAULT_CONFIG[p.provider]["base_url"]
            target.dataset_id = target.dataset_id or DEFAULT_CONFIG[p.provider]["dataset_id"]
            embedding.base_url = embedding.base_url or DEFAULT_CONFIG["embedding"]["base_url"]
            embedding.model = embedding.model or DEFAULT_CONFIG["embedding"]["model"]
        try:
            validate_vector_target(p.provider, target, embedding)
        except ConfigError as exc:
            raise ProfileError(str(exc)) from exc
        return
    if p.base_url:
        try:
            url = urlsplit(p.base_url)
            valid = (url.scheme in {"http", "https"} and url.hostname and url.port != 0
                     and url.username is None and url.password is None and not url.query and not url.fragment
                     and not any(char.isspace() for char in p.base_url) and "\\" not in p.base_url)
        except ValueError:
            valid = False
        if not valid:
            raise ProfileError("请输入有效的 HTTP(S) API 地址，去除用户名、密码、查询参数和片段，并检查端口。")
        if p.provider == "fastgpt" and url.path.rstrip("/").endswith("/api"):
            raise ProfileError("请填写 FastGPT 服务根地址，去掉结尾的 /api。")
        if p.provider != "dify" and url.path.rstrip("/").endswith("/api/v1"):
            raise ProfileError("请从服务地址末尾移除 /api/v1，工具会自动追加接口路径。")
    elif not offline:
        raise ProfileError("请填写 API 服务地址。")
    if p.api_key and any(not 33 <= ord(char) <= 126 for char in p.api_key):
        raise ProfileError("API Key 含空格或非 ASCII 字符，请重新复制密钥。")
    if not offline and (not p.api_key or p.api_key == "replace_with_your_api_key"):
        raise ProfileError("正式入库需要有效的知识库 API Key。")
    if p.provider == "ragflow":
        if p.api_version not in {"0.x", "1.0"}:
            raise ProfileError("RAGFlow 接口版本请选择 0.x 或 1.0。")
        if not offline and not p.dataset:
            raise ProfileError("请填写 RAGFlow 目标知识库名称。")
        if not offline and not p.model:
            raise ProfileError("请填写 RAGFlow 嵌入模型，例如 bge-m3@Ollama。")
        if "@" in p.model and not all(part.strip() for part in p.model.rsplit("@", 1)):
            raise ProfileError("嵌入模型格式应为 模型名@供应商，例如 bge-m3@Ollama。")
    else:
        if not p.dataset and not offline:
            raise ProfileError("请从目标平台复制已有知识库的 ID。")
        if p.dataset in {".", ".."} or any(char.isspace() or char in "/\\?#" for char in p.dataset):
            raise ProfileError("请填写知识库 ID，去掉 URL、路径和空格。")


def profile_environment(profile: Profile) -> dict[str, str]:
    """Child-process overrides. This dictionary includes a secret and belongs only in env."""
    validate_profile(profile, offline=True)
    p = profile.normalized()
    prefix = p.provider.upper()
    env = {f"{prefix}_BASE_URL": p.base_url, f"{prefix}_API_KEY": p.api_key}
    if p.provider == "ragflow":
        env.update(RAGFLOW_DATASET_NAME=p.dataset, RAGFLOW_EMBEDDING_MODEL=p.model, RAGFLOW_API_VERSION=p.api_version)
    else:
        env[f"{prefix}_DATASET_ID"] = p.dataset
    if p.provider in VECTOR_PROVIDERS:
        env.update(EMBEDDING_BASE_URL=p.embedding_url, EMBEDDING_MODEL=p.model, EMBEDDING_API_KEY=p.embedding_api_key)
    return env


def can_remember_key() -> bool:
    return os.name == "nt"


def _crypt_key(data: bytes, binding: bytes, *, encrypt: bool) -> bytes:
    """DPAPI user scope, non-interactive, bound to the provider and endpoint."""
    if not can_remember_key():
        raise ProfileError("本机仅支持会话密钥，请关闭「记住密钥」。")
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    def blob(raw: bytes) -> Blob:
        return Blob(len(raw), (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw))

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    transform = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    pointer = ctypes.POINTER(Blob)
    transform.argtypes = [pointer, ctypes.c_void_p, pointer, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, pointer]
    transform.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    source, entropy, result = blob(data), blob(binding), Blob()
    if not transform(ctypes.byref(source), None, ctypes.byref(entropy), None, None, 1, ctypes.byref(result)):
        raise ProfileError("Windows 无法保护或解锁此密钥，请在当前 Windows 用户下重新输入。")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel.LocalFree(result.data)


def profile_path(provider: str, directory: Path | None = None) -> Path:
    _check_provider(provider)
    if directory is None:
        if os.name == "nt":
            base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        else:
            base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        directory = base / "KB Builder" / "profiles"
    return Path(directory) / f"{provider}.json"


def _binding(profile: Profile) -> bytes:
    return f"KB Builder\0{profile.provider}\0{profile.normalized().base_url}".encode("utf-8")


def default_profile(provider: str) -> Profile:
    _check_provider(provider)
    p = Profile(provider=provider, base_url=DEFAULT_CONFIG[provider]["base_url"])
    if provider in VECTOR_PROVIDERS:
        p.dataset = DEFAULT_CONFIG[provider]["dataset_id"]
        p.model = DEFAULT_CONFIG["embedding"]["model"]
        p.embedding_url = DEFAULT_CONFIG["embedding"]["base_url"]
    return p


def load_profile(provider: str, *, directory: Path | None = None) -> Profile:
    path = profile_path(provider, directory)
    try:
        return read_profile_file(provider, path)
    except FileNotFoundError:
        return default_profile(provider)


def read_profile_file(provider: str, path: Path, *, unlock: bool = True) -> Profile:
    try:
        record = json.loads(path.read_bytes())
    except FileNotFoundError:
        raise
    except (ValueError, OSError) as exc:
        raise ProfileError("无法读取本机连接配置，请检查配置目录和文件格式。") from exc
    if not isinstance(record, dict):
        raise ProfileError("本机连接配置格式有误，请重新保存。")
    p = Profile(provider=provider, base_url=record.get("base_url", ""), dataset=record.get("dataset", ""),
                model=record.get("model", ""), api_version=record.get("api_version", "0.x"),
                embedding_url=record.get("embedding_url", "") if provider in VECTOR_PROVIDERS else "")
    validate_profile(p, offline=True)
    if unlock and can_remember_key():
        p.api_key = _unlock(record.get("protected_key"), _binding(p))
        if p.provider in VECTOR_PROVIDERS:
            p.embedding_api_key = _unlock(record.get("protected_embedding_key"), _embedding_binding(p))
    return p


def _embedding_binding(p):
    return f"KB Builder\0embedding\0{p.provider}\0{p.normalized().embedding_url}".encode("utf-8")


def _unlock(value, binding):
    if value:
        try:
            ciphertext = base64.b64decode(value, validate=True)
            return _crypt_key(ciphertext, binding, encrypt=False).decode("utf-8")
        except (TypeError, ValueError):
            pass  # Public settings still work if an endpoint changed or a different user opened the file.
    return ""


def save_profile(profile: Profile, *, remember_key: bool = False, directory: Path | None = None) -> None:
    write_profile_file(profile, profile_path(profile.provider, directory), remember_key=remember_key)


def write_profile_file(profile: Profile, path: Path, *, remember_key: bool = False) -> None:
    validate_profile(profile, offline=True)
    p = profile.normalized()
    record = {"base_url": p.base_url, "dataset": p.dataset, "model": p.model, "api_version": p.api_version}
    if p.provider in VECTOR_PROVIDERS:
        record["embedding_url"] = p.embedding_url
        if remember_key and p.embedding_api_key:
            if not p.embedding_url:
                raise ProfileError("请先填写嵌入服务地址，再保存其密钥。")
            protected = _crypt_key(p.embedding_api_key.encode(), _embedding_binding(p), encrypt=True)
            record["protected_embedding_key"] = base64.b64encode(protected).decode()
    if remember_key and p.api_key:
        if not p.base_url:
            raise ProfileError("请先填写服务地址，再为该服务保存密钥。")
        record["protected_key"] = base64.b64encode(_crypt_key(p.api_key.encode(), _binding(p), encrypt=True)).decode()
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as stream:
            temporary = Path(stream.name)
            json.dump(record, stream, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    except OSError as exc:
        raise ProfileError("连接配置保存失败，请检查本机用户目录的写入权限。") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def probe_connection(profile: Profile) -> str:
    """Perform one credentialed GET. Run from a worker, with no credential-bearing redirects."""
    if profile.provider in VECTOR_PROVIDERS:
        profile = replace(profile, embedding_url="", embedding_api_key="", model="")
    validate_profile(profile, offline=True)
    p = profile.normalized()
    if p.provider in VECTOR_PROVIDERS:
        if not p.base_url or not p.dataset:
            field = "索引名称" if p.provider in {"elasticsearch", "opensearch"} else "集合名称"
            raise ProfileError(f"测试存储连接需要服务地址和{field}。")
        from .vector_ingestion import create_store
        with closing(create_store(p.provider, p.target_config())) as store:
            return store.probe()
    if not p.base_url or not p.api_key or p.api_key == "replace_with_your_api_key":
        raise ProfileError("测试连接需要服务地址和有效的知识库 API Key。")
    if p.provider == "fastgpt":
        if not p.dataset:
            from .desktop_discovery import list_targets
            list_targets(p, page_size=1)
            return "已读取 FastGPT 知识库列表。"
        data = read_profile_json(p, "/api/core/dataset/detail", {"id": p.dataset})
        if (isinstance(data, dict) and data.get("code") == 200 and isinstance(data.get("data"), dict)
                and data["data"].get("_id") == p.dataset):
            return "已连接 FastGPT，目标知识库可读取。"
        raise ProfileError("请核对 FastGPT 知识库 ID 与访问权限。")
    params = {}
    if p.provider == "ragflow":
        route = "/api/v1/datasets"
        params = {"page": 1, "page_size": 1}
        if p.dataset:
            params["name"] = p.dataset
    elif p.provider == "dify":
        route = "/datasets"
        if p.dataset:
            route += "/" + quote(p.dataset, safe="")
        else:
            params = {"page": 1, "limit": 1}
    else:
        if not p.dataset:
            raise ProfileError("测试 WeKnora 连接时请填写目标知识库 ID。")
        route = "/api/v1/knowledge-bases/" + quote(p.dataset, safe="")
    payload = read_profile_json(p, route, params)

    if isinstance(payload, dict):
        if p.provider == "ragflow" and str(payload.get("code")) == "0" and isinstance(payload.get("data"), list):
            if p.dataset and not any(isinstance(row, dict) and row.get("name") == p.dataset for row in payload["data"]):
                return "已读取 RAGFlow 知识库列表，未找到指定名称。正式入库可能需要创建权限。"
            return "RAGFlow 知识库可读取；上传和创建权限需要在实际入库时验证。"
        if p.provider == "dify":
            if (p.dataset and payload.get("id") == p.dataset) or (not p.dataset and isinstance(payload.get("data"), list)):
                return "Dify 知识库可读取；上传权限需要在实际入库时验证。"
        if p.provider == "weknora" and payload.get("success") is True:
            kb = payload.get("data")
            if isinstance(kb, dict) and kb.get("id") == p.dataset:
                return "WeKnora 知识库可读取；上传文件还需要 ingest 权限。"
    raise ProfileError("未能确认知识库读取权限，请检查服务版本、密钥和知识库 ID。")


def probe_embedding(profile: Profile) -> int:
    from .vector_ingestion import EmbeddingClient

    p = profile.normalized()
    if p.provider not in VECTOR_PROVIDERS:
        raise ProfileError("请先选择直连的存储服务。")
    # Credentials for the store are never passed to the model service.
    if not p.embedding_url or not p.model:
        raise ProfileError("请填写嵌入服务地址和模型名称，再发送测试文本。")
    validate_profile(replace(p, base_url="", dataset="", api_key=""), offline=True)
    with closing(EmbeddingClient(p.embedding_config())) as client:
        return len(client.embed(["连接测试"])[0])


def read_profile_json(p: Profile, route: str, params: dict, *, post=False) -> dict:
    """Read using only the credentials supplied for the selected platform."""
    headers = {"X-API-Key": p.api_key} if p.provider == "weknora" else {"Authorization": f"Bearer {p.api_key}"}
    try:
        request = requests.post if post else requests.get
        arguments = {"json": params} if post else {"params": params}
        with request(p.base_url + route, **arguments, headers=headers, auth=explicit_headers, timeout=(4, 8),
                          allow_redirects=False) as response:
            code = response.status_code
            if code == 401:
                raise ProfileError("HTTP 401，密钥无效或已失效，请核对平台和知识库 API Key。")
            if code == 403:
                extra = " 限定范围的 Dify 密钥需填写目标知识库 ID。" if p.provider == "dify" and not p.dataset else ""
                raise ProfileError(f"HTTP 403，服务拒绝读取，请检查密钥范围、知识库授权和配额。{extra}")
            if code == 404:
                raise ProfileError("HTTP 404，请检查 API 地址和目标知识库 ID。")
            if 300 <= code < 400:
                raise ProfileError("服务返回重定向，请填写最终 API 地址后再次测试。")
            if not 200 <= code < 300:
                raise ProfileError(f"服务返回 HTTP {code}，请检查服务状态。")
            try:
                return response.json()
            except ValueError:
                raise ProfileError("服务没有返回 JSON，请检查地址是否指向 API 入口。") from None
    except requests.RequestException as exc:
        raise ProfileError("连接失败，请检查网络、服务地址、端口和 HTTPS 证书。") from exc
