"""Local run readiness and optional content comparison, with selected temporary sources only."""

import os
import sys
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ragflow_kb_builder.desktop_preflight import find_content_copies, inspect_batch, source_label
from ragflow_kb_builder.desktop_profiles import Profile
from ragflow_kb_builder.desktop_sources import SourceQueue, source_digest


class PreflightTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.queue = SourceQueue()

    def file(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        self.assertEqual(self.queue.add_files([path]).added, 1)
        return path

    def test_offline_counts_formats_utf8_bytes_and_ignores_live_fields(self):
        self.file("playbook.MD", b"# Review")
        self.queue.add_text("手写", "检查")
        profile = Profile(base_url="not-a-url", api_key="密钥\n", model="invalid@")
        with patch("socket.socket", side_effect=AssertionError("preflight attempted a network call")), \
             patch("ragflow_kb_builder.desktop_preflight.source_digest", side_effect=AssertionError("hashed input")):
            report = inspect_batch(self.queue.items, profile, True)
        self.assertTrue(report.ready)
        self.assertEqual((report.total, report.available, report.total_bytes), (2, 2, 14))
        self.assertEqual(dict(report.formats), {"MD": 1, "TXT": 1})
        self.assertEqual(list(self.root.iterdir()), [self.root / "playbook.MD"])

    def test_empty_queue_and_all_missing_fields_are_actionable(self):
        report = inspect_batch((), Profile(), False)
        self.assertFalse(report.ready)
        self.assertEqual(report.issues[0].area, "sources")
        self.assertEqual({i.label for i in report.issues if i.area == "connection"},
                         {"知识库名称", "嵌入模型", "知识库 API Key", "API 服务地址"})
        self.assertEqual(len(inspect_batch((), Profile(), True).issues), 1)

    def test_online_uses_provider_validators_and_never_sends_or_exposes_key(self):
        self.queue.add_text("待处理", "内容")
        with patch("requests.sessions.Session.request", side_effect=AssertionError("unexpected API call")):
            for provider in ("ragflow", "dify", "weknora"):
                with self.subTest(provider=provider):
                    key = "secret-123"
                    profile = Profile(provider, "https://example.invalid/v1", "kb-" + key, "model", api_key=key)
                    result = inspect_batch(self.queue.items, profile, False)
                    self.assertTrue(result.ready)
                    self.assertNotIn(key, str(asdict(result)))
                    bad = replace(profile, base_url=f"https://user:{key}@example.invalid", api_key=key)
                    result = inspect_batch(self.queue.items, bad, False)
                    self.assertFalse(result.ready)
                    self.assertNotIn(key, str(asdict(result)))
                    placeholder = replace(profile, api_key="replace_with_your_api_key", base_url="invalid")
                    result = inspect_batch(self.queue.items, placeholder, False)
                    self.assertEqual(len(result.issues), 2, result.issues)
            profile = Profile("dify", "https://dify.invalid", "bad/id", api_key="demo")
            self.assertIn("知识库 ID", inspect_batch(self.queue.items, profile, False).issues[0].message)
            self.assertFalse(inspect_batch(self.queue.items, Profile("unknown"), True).ready)

    def test_changed_missing_unreadable_and_replaced_files(self):
        gone = self.file("gone.md", b"d")
        stale = self.file("revision.md", b"aa")
        replaced = self.file("folder-now.txt", b"file")
        self.queue.add_text("保留", "文本")
        gone.unlink()
        stale.write_bytes(b"bb")
        os.utime(stale, ns=(stale.stat().st_atime_ns, stale.stat().st_mtime_ns + 2_000_000_000))
        replaced.unlink()
        replaced.mkdir()
        report = inspect_batch(self.queue.items, Profile(), True)
        self.assertEqual(report.available, 1)
        self.assertEqual(report.total, 4)
        self.assertEqual([i.label for i in report.issues], [str(gone), str(stale), str(replaced)])
        self.assertIn("移动", report.issues[0].message)
        self.assertIn("变更", report.issues[1].message)
        path = self.file("locked.md", b"lock")
        with patch("ragflow_kb_builder.desktop_preflight.os.open", side_effect=PermissionError("denied")):
            result = inspect_batch(self.queue.items[-1:], Profile(), True)
        self.assertEqual(result.issues[0].label, str(path))
        self.assertIn("读取权限", result.issues[0].message)

    def test_note_snapshot_and_staging_name_guards(self):
        self.queue.add_text("手册", "内容")
        note = self.queue.items[0]
        for bad in (replace(note, size=1), replace(note, name="old.doc"), replace(note, content=None),
                    replace(note, relative_path="../out.md")):
            self.assertFalse(inspect_batch([bad], Profile(), True).ready)
        self.assertIn("输出路径", inspect_batch([note, note], Profile(), True).issues[0].message)

    def test_duplicate_groups_compare_only_same_size_and_do_not_modify_queue(self):
        left = self.file("teamA/notes.txt", b"same")
        right = self.file("teamB/notes.txt", b"same")
        other = self.file("other.md", b"else")
        self.file("unique.md", b"unique")
        stale = self.file("stale.txt", b"same")
        self.queue.add_text("另存笔记", "same")
        original = self.queue.items
        stale.unlink()
        with patch("ragflow_kb_builder.desktop_preflight.source_digest", wraps=source_digest) as digest:
            result = find_content_copies(original)
        self.assertEqual(result.candidates, 5)
        self.assertEqual(tuple(source_label(item) for item in result.groups[0]),
                         (str(left), str(right), "粘贴文本/另存笔记.txt"))
        self.assertEqual(len(result.unreadable), 1)
        self.assertEqual(result.unreadable[0].label, str(stale))
        self.assertEqual({call.args[0].name for call in digest.call_args_list},
                         {"notes.txt", other.name, "另存笔记.txt", "stale.txt"})
        self.assertEqual(self.queue.items, original)
        self.assertEqual(result.removal_keys(0, original[1].key), (original[0].key, original[-1].key))
        with self.assertRaises(ValueError):
            result.removal_keys(0, original[2].key)
        with self.assertRaises(ValueError):
            result.removal_keys(-1, original[1].key)
        self.assertTrue(inspect_batch(original[:2], Profile(), True).ready)
        stamp = right.stat()
        right.write_bytes(b"edit")
        os.utime(right, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        with self.assertRaises(ValueError):
            result.removal_keys(0, original[1].key)
        # A platform whose path timestamps match can only distinguish these by recomputing the digest.
        with patch("ragflow_kb_builder.desktop_preflight.source_digest", side_effect=["original", "changed"]):
            with self.assertRaisesRegex(ValueError, "内容已不同"):
                result.removal_keys(0, original[1].key)
        right.unlink()
        with self.assertRaises(ValueError):
            result.removal_keys(0, original[1].key)
        with self.assertRaises(InterruptedError):
            find_content_copies(original, cancelled=lambda: True)
