"""Document-processing choices shared by the desktop form and batch worker."""

from __future__ import annotations

from dataclasses import dataclass

from .config import AppConfig, ExcelConfig, UploadConfig, WordConfig


@dataclass(frozen=True)
class BatchOptions:
    word_mode: str
    fill_merged_cells: bool
    remove_empty_rows: bool
    remove_empty_cols: bool
    parse_batch_size: int

    def __post_init__(self):
        if self.word_mode not in {"copy_docx", "convert_to_markdown"}:
            raise ValueError("请选择 Word 文档的处理方式。")
        if type(self.parse_batch_size) is not int or self.parse_batch_size < 1:
            raise ValueError("每批解析文档数必须是大于零的整数。")

    @classmethod
    def from_settings(cls, settings: AppConfig | None) -> BatchOptions:
        word = settings.word if settings else WordConfig()
        excel = settings.excel if settings else ExcelConfig()
        upload = settings.upload if settings else UploadConfig()
        return cls(word.mode, excel.fill_merged_cells, excel.remove_empty_rows,
                   excel.remove_empty_cols, upload.parse_batch_size)

    def apply(self, config: dict) -> None:
        # Add only the edited keys. The CLI merges its parser defaults and imported options.
        config.setdefault("word", {})["mode"] = self.word_mode
        config.setdefault("excel", {}).update(fill_merged_cells=self.fill_merged_cells,
                                             remove_empty_rows=self.remove_empty_rows,
                                             remove_empty_cols=self.remove_empty_cols)
        if config["provider"] == "ragflow":
            config.setdefault("upload", {})["parse_batch_size"] = self.parse_batch_size
