"""Preview the direct-store passages from a temporary snapshot of one source."""

from dataclasses import dataclass, replace
from pathlib import Path

from .config import AppConfig, ExcelConfig, WordConfig
from .desktop_options import BatchOptions
from .desktop_sources import SourceItem, stage_sources
from .file_scanner import ScannedFile
from .preparation import prepare_source
from .vector_text import prepared_text, split_text


@dataclass(frozen=True)
class ChunkPreviewPart:
    sheet: str
    name: str
    reason: str
    chunks: tuple[str, ...]
    total: int


def preview_chunks(item: SourceItem, *, settings: AppConfig | None = None,
                   options: BatchOptions | None = None) -> tuple[ChunkPreviewPart, ...]:
    word = settings.word if settings else WordConfig()
    excel = settings.excel if settings else ExcelConfig()
    if options:
        word = replace(word, mode=options.word_mode)
        excel = replace(excel, fill_merged_cells=options.fill_merged_cells,
                        remove_empty_rows=options.remove_empty_rows, remove_empty_cols=options.remove_empty_cols)
    method = settings.ragflow.default_chunk_method if settings else "naive"
    parts = []
    with stage_sources([item]) as staged:
        path = staged.input_dir / item.relative_path
        scanned = ScannedFile(path, path.suffix.lower(), item.size, item.relative_path, item.file_type)
        for result in prepare_source(scanned, staged.input_dir.parent / "processed", word, excel, method):
            sample = []
            count = 0
            name = ""
            reason = result.error_message or result.classification_reason or ""
            if result.status == "processed" and result.processed_path:
                artifact = Path(result.processed_path)
                name = artifact.name
                try:
                    for count, chunk in enumerate(split_text(prepared_text(artifact)), start=1):
                        if count <= 8:
                            sample.append(chunk)
                except Exception as exc:
                    # E.g. an unreadable PDF has a prepared artifact but cannot be embedded.
                    reason = f"无法提取片段 · {exc}"
                    sample.clear()
                    count = 0
            parts.append(ChunkPreviewPart(result.sheet_name or "", name, reason, tuple(sample), count))
    return tuple(parts)
