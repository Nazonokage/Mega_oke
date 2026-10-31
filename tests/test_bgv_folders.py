"""Re-pointing background-video folders after the content moves.

Reproduces the real situation: settings say E:\\Classic but the folder now lives
at E:\\Documents\\karaoke_data\\Classic.
"""
import os
import tempfile
import unittest

from megaoke.media import bgv_folders
from megaoke.media.bgv_folders import find_replacement, repair, split_existing


class TempTreeCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def mkdir(self, *parts):
        path = os.path.join(self.root, *parts)
        os.makedirs(path, exist_ok=True)
        return path


class TestSplit(TempTreeCase):
    def test_separates_existing_from_missing(self):
        real = self.mkdir("Classic")
        existing, missing = split_existing([real, os.path.join(self.root, "Gone")])
        self.assertEqual(existing, [real])
        self.assertEqual(missing, [os.path.join(self.root, "Gone")])


class TestFindReplacement(TempTreeCase):
    def test_matches_by_basename_under_a_root(self):
        self.mkdir("karaoke_data", "Classic")
        found = find_replacement(r"E:\Classic", [self.mkdir("karaoke_data")])
        self.assertEqual(os.path.basename(found), "Classic")
        self.assertIn("karaoke_data", found)

    def test_is_case_insensitive(self):
        self.mkdir("karaoke_data", "classic")
        found = find_replacement(r"E:\CLASSIC", [self.mkdir("karaoke_data")])
        self.assertTrue(found.endswith("classic"))

    def test_returns_empty_without_a_match(self):
        self.mkdir("karaoke_data", "Other")
        self.assertEqual(find_replacement(r"E:\Classic", [self.mkdir("karaoke_data")]), "")

    def test_ignores_missing_roots(self):
        self.assertEqual(find_replacement(r"E:\Classic", [os.path.join(self.root, "nope")]), "")


class TestRepair(TempTreeCase):
    def test_moved_folders_are_repointed_and_kept_in_order(self):
        data = self.mkdir("karaoke_data")
        self.mkdir("karaoke_data", "Music Video 2")
        self.mkdir("karaoke_data", "Classic")
        folders = [r"E:\Music Video 2", r"E:\Classic"]
        repaired, changed, unresolved = repair(folders, [data])
        self.assertEqual(len(repaired), 2)
        self.assertEqual(set(changed), set(folders))
        self.assertEqual(unresolved, [])
        self.assertTrue(repaired[0].endswith("Music Video 2"))
        self.assertTrue(repaired[1].endswith("Classic"))

    def test_existing_folders_are_left_alone(self):
        real = self.mkdir("Nature 1")
        repaired, changed, unresolved = repair([real], [self.root])
        self.assertEqual(repaired, [real])
        self.assertEqual(changed, {})
        self.assertEqual(unresolved, [])

    def test_unresolved_folders_are_kept_and_reported(self):
        data = self.mkdir("karaoke_data")
        repaired, changed, unresolved = repair([r"E:\Not Here"], [data])
        # Never delete the operator's configuration just because the search
        # roots were wrong at this moment (that is how the BGV list got wiped).
        self.assertEqual(repaired, [r"E:\Not Here"])
        self.assertEqual(changed, {})
        self.assertEqual(unresolved, [r"E:\Not Here"])

    def test_repair_with_no_usable_roots_keeps_everything(self):
        folders = [r"E:\Classic", r"E:\Nature 1"]
        repaired, changed, unresolved = repair(folders, [])
        self.assertEqual(repaired, folders)
        self.assertEqual(changed, {})
        self.assertEqual(unresolved, folders)

    def test_duplicate_matches_are_not_added_twice(self):
        data = self.mkdir("karaoke_data")
        target = self.mkdir("karaoke_data", "Classic")
        repaired, changed, _ = repair([r"E:\Classic", r"F:\Classic"], [data])
        self.assertEqual(repaired, [target])
        self.assertEqual(len(changed), 1)

    def test_empty_input(self):
        self.assertEqual(repair([], [self.root]), ([], {}, []))


if __name__ == "__main__":
    unittest.main()
