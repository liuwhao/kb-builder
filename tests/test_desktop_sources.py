"""Queue and snapshot tests using synthetic files, including Windows junctions."""

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.desktop_sources import SourceQueue, stage_sources
from ragflow_kb_builder.file_scanner import scan_files


class DesktopSourceTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name)
        self.docs = self.root / "资料"
        self.docs.mkdir()

    def write(self, relative, data=b"contents"):
        path = self.docs / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_folder_preview_exclusions_and_overlapping_selections(self):
        one = self.write("指南.md")
        self.write("子目录/制度.docx")
        for name in ("~$占用.docx", ".hidden.md", "empty.txt", "large.pdf", "private/one.txt", "old.doc", "unknown.bin"):
            self.write(name, b"" if name == "empty.txt" else b"0123456789" if name == "large.pdf" else b"x")
        queue = SourceQueue(max_file_bytes=9, exclude_patterns=["private"])
        self.assertEqual(queue.add_files([one, one]).duplicates, 1)
        summary = queue.add_folder(self.docs)
        self.assertEqual((summary.added, summary.duplicates), (1, 1))
        self.assertEqual({r.relative_path for r in summary.skipped}, {
            "~$占用.docx", ".hidden.md", "empty.txt", "large.pdf", "private", "old.doc", "unknown.bin",
        })
        self.assertEqual({r.kind for r in queue.items}, {"file", "folder"})
        first, other = queue.items
        self.assertEqual(other.display_source, "资料/子目录/制度.docx")
        queue.remove([first.key])
        self.assertEqual(queue.items, (other,))
        self.assertEqual(queue.add_files([one]).added, 1)
        self.assertEqual(queue.add_folder(self.docs / "missing").added, 0)
        queue.clear()
        self.assertFalse(queue.items)

    def test_same_basename_identity_is_independent_of_batch_and_order(self):
        left = self.write("甲/制度.md")
        right = self.write("乙/制度.md")
        queue = SourceQueue()
        queue.add_files([left, right])
        expected = {row.path: row.relative_path for row in queue.items}
        self.assertEqual(len(set(expected.values())), 2)
        for paths in ([right, left], [left], [right]):
            queue.clear()
            queue.add_files(paths)
            self.assertEqual([r.relative_path for r in queue.items], [expected[p] for p in paths])
        queue.clear()
        queue.add_folder(self.docs)
        self.assertEqual({row.path: row.relative_path for row in queue.items}, expected)

    def test_reused_inode_is_admitted_and_removing_stale_row_preserves_hardlink_deduplication(self):
        from ragflow_kb_builder.desktop_sources import _stamp

        new = self.write("new.md")
        alias = self.docs / "alias.md"
        os.link(new, alias)
        for missing in (True, False):
            with self.subTest(missing=missing):
                old = self.write("old.md")
                queue = SourceQueue()
                # Model an older file that occupied exactly the new file's inode.
                # This does not depend on when the host filesystem recycles its IDs.
                with patch("ragflow_kb_builder.desktop_sources._stamp", return_value=_stamp(new.stat())):
                    queue.add_files([old])
                old.unlink()
                if not missing:
                    self.write("old.md", b"replacement at old path")
                result = queue.add_files([new])
                self.assertEqual((result.added, result.duplicates), (1, 0))
                stale, live = queue.items
                self.assertEqual((stale.path, live.path), (old, new))
                queue.remove(stale.key)
                result = queue.add_files([alias])
                self.assertEqual((result.added, result.duplicates), (0, 1))
                self.assertEqual(queue.items, (live,))
                queue.remove(live.key)
                self.assertEqual(queue.add_files([alias]).added, 1)

    def test_named_text_validation_duplicates_and_filter_updates(self):
        queue = SourceQueue()
        for name, content in (("", "内容"), ("..", "内容"), ("../私有内容", "x"), ("正常", "\n ")):
            with self.subTest(name=name), self.assertRaises(ValueError):
                queue.add_text(name, content)
        queue.add_text("交接", "工单一\r\n工单二")
        first, = queue.items
        self.assertEqual((first.name, first.kind, first.path), ("交接.txt", "text", None))
        self.assertEqual(queue.add_text("交接.txt", "工单一\r\n工单二").duplicates, 1)
        with self.assertRaisesRegex(ValueError, "同名"):
            queue.add_text("交接", "另一份内容")
        queue.set_filters(max_file_bytes=1, exclude_patterns=())
        self.assertEqual(len(queue.add_text("新项", "中").skipped), 1)
        self.assertEqual(queue.items, (first,))

    def test_staging_is_scannable_isolated_and_has_exact_provenance(self):
        source = self.write("制度.md", b"A" * (2 * 1024**2 + 7))
        queue = SourceQueue()
        queue.add_files([source])
        queue.add_text("补充", "两行\r\n文字")
        snapshot = queue.items
        queue.clear()
        with stage_sources(snapshot) as first:
            manifest = json.loads(first.manifest_path.read_text(encoding="utf-8"))
            self.assertEqual(manifest["version"], 1)
            self.assertNotIn(first.input_dir, first.manifest_path.parents)
            scanned, skipped = scan_files(first.input_dir)
            self.assertFalse(skipped)
            self.assertEqual({f.relative_path for f in scanned}, set(manifest["sources"]))
            for item in snapshot:
                meta = manifest["sources"][item.relative_path]
                payload = (first.input_dir / item.relative_path).read_bytes()
                self.assertEqual(payload, source.read_bytes() if item.path else "两行\r\n文字".encode("utf-8"))
                self.assertEqual(meta["sha256"], hashlib.sha256(payload).hexdigest())
                self.assertEqual(meta["size"], len(payload))
                self.assertEqual(meta["original_path"], str(item.path) if item.path else item.relative_path)
                self.assertEqual(meta["name"], item.name)
            with stage_sources(snapshot) as second:
                self.assertNotEqual(first.input_dir, second.input_dir)
                (first.input_dir / snapshot[0].relative_path).write_bytes(b"changed only in staging")
                self.assertEqual((second.input_dir / snapshot[0].relative_path).read_bytes(), source.read_bytes())
            self.assertFalse(second.input_dir.exists())
        self.assertFalse(first.manifest_path.exists())
        self.assertEqual(source.stat().st_size, 2 * 1024**2 + 7)

    def test_edit_text_is_atomic_and_keeps_list_position(self):
        queue = SourceQueue()
        queue.add_text("A", "first")
        queue.add_text("B", "second")
        first, second = queue.items
        self.assertEqual(queue.edit_text(first.key, "A", "first").duplicates, 1)
        for title, content in (("B", "conflict"), ("", "invalid"), ("A", "")):
            with self.assertRaises(ValueError):
                queue.edit_text(first.key, title, content)
        queue.set_filters(max_file_bytes=6)
        self.assertTrue(queue.edit_text(first.key, "C", "longer text").skipped)
        self.assertEqual(queue.items, (first, second))
        self.assertEqual(queue.edit_text(first.key, "C", "change").added, 1)
        updated, last = queue.items
        self.assertEqual((updated.name, updated.content, last), ("C.txt", b"change", second))
        self.assertNotEqual(first.key, updated.key)

    def test_changed_or_missing_source_cleans_all_partial_copies(self):
        path = self.write("资料.md")
        staging = self.root / "staging"
        staging.mkdir()
        queue = SourceQueue()
        queue.add_text("先复制", "此项会先写入临时目录")
        queue.add_files([path])
        path.write_bytes(b"changed payload")
        for delete in (False, True):
            if delete:
                path.unlink()
            with patch.object(tempfile, "tempdir", str(staging)):
                with self.assertRaisesRegex(ValueError, "重新添加"), stage_sources(queue.items):
                    self.fail("A stale input was staged")
            self.assertFalse(list(staging.iterdir()))
        with self.assertRaisesRegex(ValueError, "先添加"), stage_sources(()):
            self.fail("An empty snapshot was staged")

    def test_external_links_are_not_traversed_during_add_or_after_selection(self):
        external = self.root / "outside"
        external.mkdir()
        (external / "record.txt").write_bytes(b"external")
        link = self.docs / "shortcut"

        def create_link(destination):
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(external), str(destination))
            else:
                destination.symlink_to(external, target_is_directory=True)

        create_link(link)
        queue = SourceQueue()
        self.assertTrue(queue.add_folder(link).skipped)
        self.assertTrue(queue.add_files([link / "record.txt"]).skipped)
        self.assertTrue(queue.add_folder(self.docs).skipped)
        self.assertFalse(queue.items)
        old = self.write("local/record.txt", b"ordinary")
        queue.add_files([old])
        old.unlink()
        old.parent.rmdir()
        create_link(old.parent)
        with self.assertRaisesRegex(ValueError, "重新添加"), stage_sources(queue.items):
            self.fail("A replaced folder was followed")
        self.assertEqual((external / "record.txt").read_bytes(), b"external")


if __name__ == "__main__":
    unittest.main()
