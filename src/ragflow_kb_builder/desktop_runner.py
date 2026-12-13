"""Launch the build CLI from the workbench and stream its output off the UI thread."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from .config import PROVIDER_NAMES


def desktop_project(project_root: Path) -> Path:
    if not getattr(sys, "frozen", False):
        return project_root
    exe_dir = Path(sys.executable).resolve().parent
    for directory in (exe_dir, exe_dir.parent, exe_dir.parent.parent, Path.cwd()):
        if (directory / "examples" / "demo.yaml").is_file():
            return directory

    # One-file executables unpack to a temporary directory. Keep the demo
    # and its reports in a writable location that survives the next launch.
    home = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "KB Builder"
    source = project_root / "examples"
    for sample in (source / "demo.yaml", *(source / "handbook").glob("*")):
        if sample.is_file():
            dest = home / sample.relative_to(project_root)
            if not dest.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(sample, dest)
    return home


def _spawn_cli(
    config_path: Path,
    input_dir: Path,
    provider: str,
    offline: bool,
    connection_env: dict[str, str] | None = None,
    source_manifest: Path | None = None,
) -> subprocess.Popen:
    if getattr(sys, "frozen", False):
        command = [sys.executable]
    else:
        python = Path(sys.executable)
        if python.name.lower() == "pythonw.exe":
            python = python.with_name("python.exe")
        command = [str(python), str(Path(__file__).resolve().parents[2] / "build_kb.py")]
    command.extend(["--config", str(config_path.resolve()), "--input-dir", str(input_dir.resolve()),
                    "--provider", provider, "--bundle" if offline else "--wait"])
    if source_manifest:
        command.extend(["--source-manifest", str(source_manifest.resolve())])
    env = dict(os.environ)
    if connection_env is not None:
        # A manually selected server must not inherit credentials from a different deployment.
        prefixes = tuple(name.upper() + "_" for name in (*PROVIDER_NAMES, "embedding"))
        env = {k: v for k, v in env.items() if not k.upper().startswith(prefixes)}
        env.update(connection_env)
    env.update(KB_BUILDER_DESKTOP_JOB="1", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    return subprocess.Popen(
        command, cwd=config_path.resolve().parent, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        env=env,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _read_output(process: subprocess.Popen, on_line: Callable[[str], None]) -> int:
    with process.stdout as output:
        for line in output:
            if line.strip():
                on_line(line.rstrip())
    return process.wait()


def run_cli(config_path: Path, input_dir: Path, provider: str, offline: bool, on_line: Callable[[str], None],
            connection_env: dict[str, str], source_manifest: Path) -> int:
    with _spawn_cli(config_path, input_dir, provider, offline, connection_env, source_manifest) as process:
        return _read_output(process, on_line)


def start_job(config_path: Path, input_dir: Path, provider: str, offline: bool,
              on_line: Callable[[str], None], on_done: Callable[[int], None]) -> subprocess.Popen:
    process = _spawn_cli(config_path, input_dir, provider, offline)

    def read_output() -> None:
        try:
            _read_output(process, on_line)
        finally:
            on_done(process.wait())

    threading.Thread(target=read_output, name="kb-build-log", daemon=True).start()
    return process
