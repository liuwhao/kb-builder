import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder import desktop_drafts as drafts
from ragflow_kb_builder.desktop_sources import SourceQueue, stage_sources
try:
    from ragflow_kb_builder import desktop_drafts_dialog as dialogs
except ModuleNotFoundError as exc:
    if exc.name not in {"tkinter", "_tkinter"}:
        raise
    dialogs = None


class DraftTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.path = self.directory / ("资料" + drafts.EXTENSION)
        self.folder = self.directory / "原始资料"
        (self.folder / "说明").mkdir(parents=True)
        self.file = self.folder / "说明" / "参考.txt"
        self.file.write_bytes(b"abc")
        self.queue = SourceQueue()
        self.queue.add_folder(self.folder)
        self.queue.add_text("标题", "两行正文\r\n第二行。")

    def write_records(self, records, **other):
        data = dict(format=drafts.FORMAT, version=drafts.VERSION, sources=records)
        data.update(other)
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_round_trip_preserves_selection_and_lineage_without_scanning_folder(self):
        separate = self.directory / "独立.md"
        separate.write_text("separate", encoding="utf-8")
        self.queue.add_files([separate])
        with patch.dict(os.environ, {"DIFY_API_KEY": "synthetic-secret"}):
            drafts.save_draft(self.path, self.queue.items)
        payload = self.path.read_text(encoding="utf-8")
        self.assertNotIn("synthetic-secret", payload)
        data = json.loads(payload)
        self.assertEqual(set(data), {"format", "version", "sources"})
        self.assertEqual(set(data["sources"][0]), {"kind", "folder", "path", "size", "sha256"})
        self.assertEqual(set(data["sources"][1]), {"kind", "name", "text"})
        self.assertEqual(set(data["sources"][2]), {"kind", "path", "size", "sha256"})
        (self.folder / "新文件.txt").write_bytes(b"not-in-project")
        loaded = drafts.load_draft(self.path)
        self.assertFalse(loaded.skipped)
        self.assertEqual(self.queue.items, loaded.queue.items)
        with stage_sources(loaded.queue.items) as staged:
            self.assertEqual((staged.input_dir / loaded.queue.items[1].relative_path).read_bytes(),
                             "两行正文\r\n第二行。".encode("utf-8"))

    @unittest.skipUnless(os.name == "nt", "Windows short paths")
    def test_folder_selected_by_short_path_round_trips(self):
        import ctypes

        folder = self.directory / "published handbooks"
        folder.mkdir()
        (folder / "guide.md").write_bytes(b"guide")
        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(str(folder), buffer, len(buffer))
        self.assertTrue(0 < length < len(buffer))
        selected = Path(buffer.value)
        if selected == folder.resolve():
            self.skipTest("8.3 names are disabled on this volume")

        queue = SourceQueue()
        self.assertEqual(queue.add_folder(selected).added, 1)
        item, = queue.items
        self.assertEqual(item.path, selected / "guide.md")
        drafts.save_draft(self.path, queue.items)
        restored = drafts.load_draft(self.path)
        self.assertFalse(restored.skipped)
        self.assertEqual(restored.queue.items, queue.items)

    def test_same_size_and_mtime_still_detects_changed_bytes(self):
        drafts.save_draft(self.path, self.queue.items)
        info = self.file.stat()
        self.file.write_bytes(b"abd")
        os.utime(self.file, ns=(info.st_atime_ns, info.st_mtime_ns))
        loaded = drafts.load_draft(self.path)
        self.assertEqual([item.kind for item in loaded.queue.items], ["text"])
        self.assertIn("内容已变化", loaded.skipped[0])
        self.assertIn(str(self.file), loaded.skipped[0])

    def test_absent_files_and_current_filters_are_reported(self):
        drafts.save_draft(self.path, self.queue.items)
        filtered = drafts.load_draft(self.path, exclude_patterns=("说明",), max_file_bytes=10)
        self.assertFalse(filtered.queue.items)
        self.assertTrue(any("排除" in issue for issue in filtered.skipped))
        self.assertTrue(any("大小限制" in issue for issue in filtered.skipped))
        self.file.unlink()
        loaded = drafts.load_draft(self.path)
        self.assertIn(str(self.file), loaded.skipped[0])
        self.assertEqual(loaded.queue.items, self.queue.items[1:])

    def test_failed_save_preserves_old_project_and_cleans_temporary_files(self):
        drafts.save_draft(self.path, self.queue.items)
        before = self.path.read_bytes()
        siblings = set(self.directory.iterdir())
        self.file.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "重新添加"):
            drafts.save_draft(self.path, self.queue.items)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(set(self.directory.iterdir()), siblings)
        with self.assertRaisesRegex(ValueError, "kbproject.json"):
            drafts.save_draft(self.directory / "unrelated.json", self.queue.items)

    def test_corrupt_oversized_and_unknown_versions_are_not_adopted(self):
        self.path.write_bytes(b"{}!")
        with self.assertRaisesRegex(ValueError, "JSON"):
            drafts.load_draft(self.path)
        self.write_records([], version=True)
        with self.assertRaisesRegex(ValueError, "版本"):
            drafts.load_draft(self.path)
        self.write_records([], version=2)
        with self.assertRaisesRegex(ValueError, "版本"):
            drafts.load_draft(self.path)
        with patch.object(drafts, "MAX_BYTES", 10):
            with self.assertRaisesRegex(ValueError, "32 MiB"):
                drafts.load_draft(self.path)
        self.write_records([{}, {}])
        with patch.object(drafts, "MAX_SOURCES", 1):
            with self.assertRaisesRegex(ValueError, "上限"):
                drafts.load_draft(self.path)

    def test_external_network_relative_and_malformed_references_do_not_read_files(self):
        paths = ["../relative.txt", "https://example.org/document.txt", "//server/share/private.txt",
                 r"\\server\share\private.txt", str(self.directory / ".." / "secret.txt")]
        if os.name == "nt":
            paths.extend([r"C:\temp\NUL.txt", r"C:\temp\x.txt:hidden", r"/\server\share\x.txt"])
        self.write_records([{"kind": "file", "path": path, "sha256": "0" * 64, "size": 3} for path in paths])
        with patch.object(SourceQueue, "restore_file", side_effect=AssertionError("unsafe path")):
            loaded = drafts.load_draft(self.path)
        self.assertFalse(loaded.queue.items)
        self.assertEqual(len(loaded.skipped), len(paths))
        self.write_records([{"kind": "folder", "folder": str(self.directory / "other"), "path": str(self.file),
                             "sha256": "0" * 64, "size": 3}])
        self.assertIn("不匹配", drafts.load_draft(self.path).skipped[0])

    def test_duplicate_references_do_not_duplicate_rows(self):
        drafts.save_draft(self.path, self.queue.items)
        records = json.loads(self.path.read_text(encoding="utf-8"))["sources"]
        self.write_records(records + records)
        loaded = drafts.load_draft(self.path)
        self.assertEqual(loaded.queue.items, self.queue.items)
        self.assertEqual(len(loaded.skipped), 2)

    @unittest.skipIf(dialogs is None, "Tkinter is unavailable")
    def test_open_confirms_before_replacing_and_cancellation_preserves_queue(self):
        drafts.save_draft(self.path, self.queue.items)
        active = SourceQueue()
        active.add_text("尚未保存", "原有内容")
        original = active.items
        with patch.object(dialogs.filedialog, "askopenfilename", return_value=str(self.path)), \
                patch.object(dialogs, "_run", side_effect=lambda parent, title, work: work()), \
                patch.object(dialogs.messagebox, "askyesno", side_effect=[False, True]) as confirm:
            self.assertIsNone(dialogs.open_draft_dialog(None, active))
            loaded = dialogs.open_draft_dialog(None, active)
        self.assertEqual(confirm.call_count, 2)
        self.assertEqual(active.items, original)
        self.assertEqual(loaded.items, self.queue.items)
        self.file.unlink()
        with patch.object(dialogs.filedialog, "askopenfilename", return_value=str(self.path)), \
                patch.object(dialogs, "_run", side_effect=lambda parent, title, work: work()), \
                patch.object(dialogs, "_review_skipped", side_effect=[False, True]) as review:
            self.assertIsNone(dialogs.open_draft_dialog(None, active))
            loaded = dialogs.open_draft_dialog(None, active)
        self.assertEqual(review.call_count, 2)
        self.assertEqual(loaded.items, self.queue.items[1:])
        self.assertEqual(active.items, original)

    @unittest.skipIf(dialogs is None, "Tkinter is unavailable")
    def test_cancelled_file_choosers_do_no_io(self):
        with patch.object(dialogs.filedialog, "asksaveasfilename", return_value=""), \
                patch.object(dialogs.filedialog, "askopenfilename", return_value=""), \
                patch.object(dialogs, "_run", side_effect=AssertionError("unexpected I/O")):
            self.assertIsNone(dialogs.open_draft_dialog(None, self.queue))
            self.assertIsNone(dialogs.save_draft_dialog(None, self.queue))
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
