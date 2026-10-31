"""Settings persistence: primary file, fallback file, failure reporting.

The bug this locks down: on a read-only Windows profile, save_config() swallowed
the error, so a chosen song-database folder was never remembered and the app
asked again on the next start.
"""
import json
import os
import tempfile
import unittest

from megaoke.core import settings_store


class TestCandidates(unittest.TestCase):
    def test_primary_localappdata_then_portable(self):
        paths = settings_store.candidate_paths()
        self.assertEqual(len(paths), 3)
        self.assertTrue(paths[0].endswith("megaoke.json"))
        self.assertTrue(paths[1].endswith("settings.json"))
        self.assertEqual(paths[1], os.path.join(settings_store.user_data_dir(), "settings.json"))
        self.assertTrue(paths[2].endswith("megaoke_settings.json"))

    def test_user_data_dir_is_per_user(self):
        self.assertTrue(settings_store.user_data_dir())
        self.assertTrue(os.path.isabs(settings_store.user_data_dir()))


class TestReadWrite(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.primary = os.path.join(self._tmp.name, "megaoke.json")
        self.fallback = os.path.join(self._tmp.name, "sub", "settings.json")
        self.paths = [self.primary, self.fallback]

    def tearDown(self):
        self._tmp.cleanup()

    def test_writes_primary_when_possible(self):
        path, error = settings_store.write_settings({"a": 1}, self.paths)
        self.assertEqual(path, self.primary)
        self.assertIsNone(error)
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"a": 1})

    def test_falls_back_when_primary_is_not_a_file(self):
        # A directory in place of the file makes the write fail, like a locked
        # or read-only profile does.
        os.makedirs(self.primary)
        path, error = settings_store.write_settings({"a": 2}, self.paths)
        self.assertEqual(path, self.fallback)
        self.assertIsNone(error)
        with open(path, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"a": 2})

    def test_reports_when_every_candidate_fails(self):
        os.makedirs(self.primary)
        os.makedirs(self.fallback)
        path, error = settings_store.write_settings({"a": 3}, self.paths)
        self.assertIsNone(path)
        self.assertIn("settings.json", error)  # carries the reasons

    def test_uses_the_portable_file_when_the_first_two_fail(self):
        os.makedirs(self.primary)
        os.makedirs(self.fallback)
        portable = os.path.join(self._tmp.name, "megaoke_settings.json")
        path, error = settings_store.write_settings(
            {"a": 4}, [self.primary, self.fallback, portable])
        self.assertEqual(path, portable)
        self.assertIsNone(error)

    def test_read_prefers_the_newest_file(self):
        settings_store.write_settings({"from": "primary"}, self.paths)
        os.makedirs(os.path.dirname(self.fallback), exist_ok=True)
        with open(self.fallback, "w", encoding="utf-8") as fh:
            json.dump({"from": "fallback"}, fh)
        os.utime(self.fallback, (2_000_000_000, 2_000_000_000))
        os.utime(self.primary, (1_000_000_000, 1_000_000_000))
        data, path = settings_store.read_settings(self.paths)
        self.assertEqual(data, {"from": "fallback"})
        self.assertEqual(path, self.fallback)

    def test_read_missing_files_returns_none(self):
        data, path = settings_store.read_settings(self.paths)
        self.assertIsNone(data)
        self.assertEqual(path, "")

    def test_read_corrupt_file_is_tolerated(self):
        with open(self.primary, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        data, _path = settings_store.read_settings(self.paths)
        self.assertIsNone(data)

    def test_write_is_atomic(self):
        settings_store.write_settings({"a": 1}, self.paths)
        settings_store.write_settings({"a": 2}, self.paths)
        self.assertFalse(os.path.exists(self.primary + ".tmp"))
        with open(self.primary, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), {"a": 2})


if __name__ == "__main__":
    unittest.main()
