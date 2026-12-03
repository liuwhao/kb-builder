"""Portable document bundles and fingerprints for generated Office workbooks."""

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .utils import ProcessedItem


def _digest(stream) -> bytes:
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.digest()


def fingerprint(path: Path, source_type: str) -> str:
    # Repacking the same generated sheet changes ZIP timestamps and Office
    # modification dates. Only compare the parts that describe its contents.
    if source_type == "excel_table" and path.suffix.lower() == ".xlsx":
        digest = hashlib.sha256()
        with ZipFile(path) as book:
            for name in sorted(book.namelist()):
                if name == "docProps/core.xml":
                    continue
                digest.update(name.encode("utf-8") + b"\0")
                with book.open(name) as member:
                    digest.update(_digest(member))
        return digest.hexdigest()
    with path.open("rb") as stream:
        return _digest(stream).hex()


@contextmanager
def atomic_output(path: Path):
    """Publish only a completed file, retaining the existing output on error."""
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=path.suffix, delete=False) as temp:
        pending = Path(temp.name)
    try:
        yield pending
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def export_bundle(path: Path, items: list[ProcessedItem]) -> None:
    """Write portable files plus a relative-path manifest as one atomic archive."""
    with atomic_output(path) as pending:
        with ZipFile(pending, "w", compression=ZIP_DEFLATED, allowZip64=True) as bundle:
            manifest = []
            for index, item in enumerate(items, start=1):
                source = Path(item.processed_path)
                member = f"documents/{index:06d}/{source.name}"
                bundle.write(source, member)
                metadata = {
                    "path": member,
                    "source": item.meta_fields.get("original_path") or Path(item.original_path).name,
                    "source_type": item.source_type,
                    "sheet": item.sheet_name,
                    "chunk_method": item.chunk_method,
                }
                manifest.append(json.dumps(metadata, ensure_ascii=False))
            bundle.writestr("manifest.jsonl", "".join(line + "\n" for line in manifest))
