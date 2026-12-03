"""Check previews against the same prepared artifacts consumed by vector ingestion."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from ragflow_kb_builder.desktop_chunk_preview import preview_chunks
from ragflow_kb_builder.desktop_jobs import run_batch
from ragflow_kb_builder.desktop_profiles import Profile
from ragflow_kb_builder.desktop_sources import SourceQueue
from ragflow_kb_builder.vector_text import prepared_text, split_text


class ChunkPreviewTests(unittest.TestCase):
    def test_workbook_including_empty_sheet_matches_real_batch(self):
        queue = SourceQueue()
        queue.add_files([ROOT / "examples/handbook/外采任务.xlsx"])
        item, = queue.items
        parts = preview_chunks(item)
        with tempfile.TemporaryDirectory() as temp:
            batch = run_batch(queue.items, Profile(provider="pgvector"), True, lambda _: None, home=Path(temp))
            report = json.loads((batch.directory / "reports/preprocess_report.json").read_bytes())
            self.assertEqual(len(parts), 3)
            for part, row in zip(parts, report["details"], strict=True):
                self.assertEqual(part.sheet, row["sheet_name"])
                if row["status"] == "skipped":
                    self.assertTrue(part.reason)
                    self.assertEqual((part.chunks, part.total), ((), 0))
                else:
                    chunks = list(split_text(prepared_text(Path(row["processed_path"]))))
                    self.assertEqual(part.chunks, tuple(chunks[:8]))
                    self.assertEqual(part.total, len(chunks))
                    self.assertEqual(part.name, Path(row["processed_path"]).name)

    def test_sample_is_bounded_but_count_covers_whole_document(self):
        queue = SourceQueue()
        content = "\n".join(f"第 {i} 行，试查这份手册。" for i in range(1200))
        queue.add_text("长文", content)
        part, = preview_chunks(queue.items[0])
        chunks = tuple(split_text(content))
        self.assertGreater(len(chunks), 8)
        self.assertEqual((part.chunks, part.total), (chunks[:8], len(chunks)))
