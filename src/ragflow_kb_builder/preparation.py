"""Dispatch one selected file through the same processors for preview and ingestion."""

from pathlib import Path

from .config import ExcelConfig, WordConfig
from .file_scanner import ScannedFile
from .utils import ProcessedItem


def prepare_source(scanned: ScannedFile, output: Path, word: WordConfig, excel: ExcelConfig,
                   default_chunk_method: str) -> list[ProcessedItem]:
    if scanned.file_type == "word":
        from .word_processor import process_word_file
        return [process_word_file(scanned, output, word)]
    if scanned.file_type in {"excel", "csv"}:
        from .excel_processor import process_spreadsheet_file
        return process_spreadsheet_file(scanned, output, excel)
    if scanned.file_type == "document":
        from .word_processor import process_document_file
        return [process_document_file(scanned, output, default_chunk_method)]
    return []
