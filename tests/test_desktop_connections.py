import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from ragflow_kb_builder.desktop_connections import forget_target, list_targets, load_latest, store_target, target_id
from ragflow_kb_builder.desktop_profiles import Profile, save_profile


class ConnectionLibraryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.p = Profile("dify", "https://EXAMPLE.test:443/v1/", "Kb-One", api_key="a-fixture-secret")

    def test_multiple_targets_concurrent_and_deduplicated(self):
        destinations = [replace(self.p, dataset=f"set-{i}") for i in range(9)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda p: store_target(p, directory=self.directory), destinations * 2))
        rows, skipped = list_targets("dify", self.directory)
        self.assertEqual((len(rows), skipped), (9, 0))
        self.assertTrue(all(not r.profile.api_key for r in rows))
        target = replace(destinations[2], base_url="https://example.test/v1")
        store_target(target, directory=self.directory)
        self.assertEqual(load_latest("dify", self.directory), replace(target, api_key=""))
        self.assertNotEqual(target_id(self.p), target_id(replace(self.p, dataset="kb-one")))
        self.assertNotEqual(target_id(self.p), target_id(replace(self.p, base_url="https://example.test/V1")))
        self.assertEqual(len(list_targets("dify", self.directory)[0]), 9)
        self.assertEqual(list_targets("weknora", self.directory), ([], 0))

    def test_legacy_in_place_and_unreadable_neighbors(self):
        save_profile(self.p, directory=self.directory)
        store_target(replace(self.p, dataset="另一个"), directory=self.directory)
        store_target(replace(self.p, base_url="https://example.test/v1"), directory=self.directory)
        root = self.directory / "targets" / "dify"
        (root / "corrupt.json").write_text("{", encoding="utf8")
        items, skipped = list_targets("dify", self.directory)
        self.assertEqual((len(items), skipped), (2, 1))
        entry = next(row for row in items if row.profile.dataset == self.p.dataset)
        self.assertEqual(entry.path, self.directory / "dify.json")
        self.assertEqual(entry.open().dataset, self.p.dataset)
        forget_target(entry)
        self.assertEqual([r.profile.dataset for r in list_targets("dify", self.directory)[0]], ["另一个"])

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_secrets_decrypted_only_for_chosen_target(self):
        store_target(self.p, remember_key=True, directory=self.directory)
        store_target(replace(self.p, dataset="B", api_key="second-key"), remember_key=True, directory=self.directory)
        with patch("ragflow_kb_builder.desktop_profiles._crypt_key", side_effect=AssertionError("bulk decrypt")):
            rows, _ = list_targets("dify", self.directory)
        a, b = sorted(rows, key=lambda r: r.profile.dataset, reverse=True)
        self.assertEqual(a.open().api_key, self.p.api_key)
        self.assertEqual(b.open().api_key, "second-key")
        self.assertNotIn(self.p.api_key, a.path.read_text("utf8"))
        store_target(self.p, directory=self.directory)
        self.assertNotIn("protected_key", json.loads(a.path.read_bytes()))
        self.assertEqual(b.open().api_key, "second-key")

    def test_same_target_saved_by_both_versions_can_be_forgotten(self):
        store_target(self.p, directory=self.directory)
        save_profile(self.p, directory=self.directory)
        rows, _ = list_targets("dify", self.directory)
        self.assertEqual(len(rows), 1)
        forget_target(rows[0])
        self.assertFalse(list_targets("dify", self.directory)[0])
