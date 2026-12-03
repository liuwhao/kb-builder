"""Provenance and ownership of local, generated files across CLI invocations."""

import json
import logging
from pathlib import Path

from .artifacts import atomic_output, fingerprint
from .utils import ProcessedItem


class PreparedManifest:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.path = self.root / ".kb-manifest.json"
        self.entries = {}
        if self.path.is_file():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("version") == 1 and isinstance(data.get("files"), dict):
                    self.entries = data["files"]
            except (OSError, ValueError):
                logging.getLogger(__name__).warning("Could not read prepared-file manifest. Preserving existing files.")

    def _matches(self, path: Path, entry: dict) -> bool:
        return (isinstance(entry, dict) and path.resolve() == path and path.is_file()
                and path.stat().st_size == entry.get("size")
                and fingerprint(path, "bytes") == entry.get("sha256"))

    def clean(self) -> None:
        """Remove only unmodified files that this program previously created."""
        for relative, entry in list(self.entries.items()):
            parts = Path(relative).parts
            if len(parts) != 2 or parts[0] not in {"excel_table", "excel_text", "word", "documents"} or parts[1].startswith("."):
                continue
            path = self.root / relative
            if isinstance(entry, dict) and entry.get("owned") and self._matches(path, entry):
                path.unlink()
                del self.entries[relative]

    def restore(self, fallback: ProcessedItem) -> ProcessedItem:
        path = Path(fallback.processed_path)
        entry = self.entries.get(path.relative_to(self.root).as_posix())
        if entry and self._matches(path, entry):
            saved = entry.get("record")
            if isinstance(saved, dict):
                try:
                    return ProcessedItem(**{**saved, "processed_path": str(path)})
                except TypeError:
                    pass
        return fallback

    def save(self, candidates: list[tuple[int, ProcessedItem]]) -> None:
        for _, item in candidates:
            path = Path(item.processed_path)
            relative = path.relative_to(self.root).as_posix()
            digest = fingerprint(path, "bytes")
            old = self.entries.get(relative, {})
            previously_owned = isinstance(old, dict) and old.get("owned") and old.get("sha256") == digest
            self.entries[relative] = {
                "owned": bool(item.output_created or previously_owned),
                "size": path.stat().st_size,
                "sha256": digest,
                "record": item.to_record(),
            }
        with atomic_output(self.path) as pending:
            with pending.open("w", encoding="utf-8") as output:
                json.dump({"version": 1, "files": self.entries}, output, ensure_ascii=False)
