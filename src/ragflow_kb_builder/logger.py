"""Logging setup for console and file output."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from .utils import ensure_dir


def setup_logger(log_dir: str | Path, level: str = "INFO") -> logging.Logger:
    """Configure root logging for the build process."""

    ensure_dir(log_dir)
    log_path = Path(log_dir) / "build.log"

    root = logging.getLogger()
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    for handler in root.handlers[:]:
        root.removeHandler(handler)
        if getattr(handler, "_kb_owned", False):
            handler.close()

    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(getattr(logging, level.upper(), logging.INFO))

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)

    for handler in (console_handler, file_handler):
        handler._kb_owned = True
        root.addHandler(handler)
    return logging.getLogger("ragflow_kb_builder")
