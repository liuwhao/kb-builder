"""User-local saved targets. Each target uses its own atomically replaced profile."""

from __future__ import annotations

import hashlib
import json
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from filelock import FileLock, Timeout

from .desktop_profiles import Profile, ProfileError, default_profile, profile_path, read_profile_file, validate_profile, write_profile_file


def target_id(profile: Profile) -> str:
    p = profile.normalized()
    url = urlsplit(p.base_url)
    port = url.port or (443 if url.scheme == "https" else 80)
    identity = [p.provider, url.scheme, url.hostname, port, url.path, p.dataset]
    if p.provider == "pgvector":
        identity = [p.provider, url.hostname, url.port or 5432, url.username, url.path, url.query, p.dataset]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SavedTarget:
    profile: Profile  # Only public settings are read when listing.
    path: Path
    modified: int
    legacy_path: Path

    def open(self) -> Profile:
        p = read_profile_file(self.profile.provider, self.path)
        if target_id(p) != target_id(self.profile):
            raise ProfileError("这项连接已被其他窗口修改，请重新打开列表。")
        return p


def list_targets(provider: str, directory: Path | None = None) -> tuple[list[SavedTarget], int]:
    old = profile_path(provider, directory)
    files = [old, *(old.parent / "targets" / provider).glob("*.json")]
    by_identity = {}
    unreadable = 0
    for path in files:
        try:
            public = read_profile_file(provider, path, unlock=False)
            changed = path.stat().st_mtime_ns
            key = target_id(public)
            if path != old and path.stem != key:
                raise ProfileError("连接文件名与内容不符。")
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            unreadable += 1
            continue
        entry = SavedTarget(public, path, changed, old)
        if key not in by_identity or by_identity[key].modified < changed:
            by_identity[key] = entry
    return sorted(by_identity.values(), key=lambda item: (-item.modified, item.path.name)), unreadable


def load_latest(provider: str, directory: Path | None = None) -> Profile:
    entries, unreadable = list_targets(provider, directory)
    if entries:
        return entries[0].open()
    if unreadable:
        raise ProfileError("本机保存的连接无法读取。可重新填写地址与知识库并保存。")
    return default_profile(provider)


@contextmanager
def _edit_connections(directory: Path):
    try:
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with FileLock(directory / ".connections.lock", timeout=5):
            yield
    except Timeout as exc:
        raise ProfileError("另一个窗口正在更改已保存的连接，请稍后再试。") from exc
    except OSError as exc:
        raise ProfileError("无法更改本机连接，请检查用户目录的读写权限。") from exc


def store_target(profile: Profile, *, remember_key: bool = False, directory: Path | None = None) -> None:
    validate_profile(profile, offline=True)
    p = profile.normalized()
    if not p.base_url:
        raise ProfileError("请先填写服务地址，再保存连接。")
    old = profile_path(p.provider, directory)
    key = target_id(p)
    named = old.parent / "targets" / p.provider / (key + ".json")
    # Updating a 0.5 target in place also clears its old key when remembering is turned off.
    with _edit_connections(old.parent):
        destination = old if _matches(old, p.provider, key) else named
        write_profile_file(p, destination, remember_key=remember_key)
        if destination == old:
            named.unlink(missing_ok=True)


def _matches(path, provider, key):
    try:
        return target_id(read_profile_file(provider, path, unlock=False)) == key
    except (FileNotFoundError, ProfileError):
        return False


def forget_target(entry: SavedTarget) -> None:
    old, p = entry.legacy_path, entry.profile
    key = target_id(p)
    with _edit_connections(old.parent):
        if not _matches(entry.path, p.provider, key) or entry.path.stat().st_mtime_ns != entry.modified:
            raise ProfileError("连接已发生变化，请重新打开列表。")
        named = old.parent / "targets" / p.provider / (key + ".json")
        other = named if entry.path == old else old
        if _matches(other, p.provider, key):
            other.unlink()
        entry.path.unlink()
