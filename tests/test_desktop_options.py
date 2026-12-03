"""Desktop processing preferences, including the real offline Word export."""

import json
import sys
import tempfile
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from zipfile import ZipFile

import yaml
from docx import Document

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.config import load_config
from ragflow_kb_builder.desktop_jobs import run_batch
from ragflow_kb_builder.desktop_options import BatchOptions
from ragflow_kb_builder.desktop_profiles import Profile
from ragflow_kb_builder.desktop_sources import SourceQueue


class DesktopOptionsTests(unittest.TestCase):
    def test_editing_imported_options_preserves_other_processing_settings(self):
        config = {
            "provider": "ragflow",
            "word": {"mode": "convert_to_markdown", "parser_config": {"chunk_token_num": 321}},
            "excel": {"split_sheets": False, "fill_merged_cells": False, "remove_empty_rows": True,
                      "remove_empty_cols": False, "min_rows_for_table": 10},
            "upload": {"parse_batch_size": 7, "poll_interval_seconds": 3},
            "logging": {"level": "WARNING"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.yaml"
            path.write_text(yaml.safe_dump(config), encoding="utf-8")
            loaded = load_config(path, require_ragflow=False)
        options = BatchOptions.from_settings(loaded)
        self.assertEqual(options, BatchOptions("convert_to_markdown", False, True, False, 7))
        changed = replace(options, word_mode="copy_docx", fill_merged_cells=True, parse_batch_size=4)
        result = deepcopy(config)
        changed.apply(result)
        self.assertEqual(result, {
            **config,
            "word": {**config["word"], "mode": "copy_docx"},
            "excel": {**config["excel"], "fill_merged_cells": True},
            "upload": {**config["upload"], "parse_batch_size": 4},
        })
        self.assertEqual(BatchOptions.from_settings(loaded), options)

    def test_other_providers_keep_their_existing_upload_settings(self):
        options = BatchOptions.from_settings(None)
        for provider in ("dify", "weknora"):
            with self.subTest(provider=provider):
                config = {"provider": provider, "upload": {"parse_batch_size": 77, "max_wait_minutes": 5}}
                options.apply(config)
                self.assertEqual(config["upload"], {"parse_batch_size": 77, "max_wait_minutes": 5})
                self.assertEqual(config["word"]["mode"], "copy_docx")

    def test_offline_workbench_uses_options_to_export_word_as_markdown(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "说明.docx"
            doc = Document()
            doc.add_heading("设备归还", level=1)
            doc.add_paragraph("归还前请核对设备编号。")
            doc.save(source)
            original = source.read_bytes()
            queue = SourceQueue()
            queue.add_files([source])
            profile = Profile(provider="dify")
            markdown = replace(BatchOptions.from_settings(None), word_mode="convert_to_markdown")
            for options, suffix in ((None, ".docx"), (markdown, ".md")):
                with self.subTest(suffix=suffix):
                    lines = []
                    result = run_batch(queue.items, profile, True, lines.append, home=root / "runs", options=options)
                    self.assertEqual(result.exit_code, 0, lines)
                    with ZipFile(result.bundle_path) as archive:
                        entry, = [json.loads(line) for line in archive.read("manifest.jsonl").splitlines()]
                        self.assertEqual(Path(entry["path"]).suffix, suffix)
                        payload = archive.read(entry["path"])
                        if options is None:
                            self.assertEqual(payload, original)
                        else:
                            content = payload.decode("utf-8")
                            self.assertIn("# 设备归还", content)
                            self.assertIn("归还前请核对设备编号。", content)
            self.assertEqual(source.read_bytes(), original)
