"""Recognising a song-database folder (megidx.idx + megmid).

The app has to work with whatever folder an operator points at, so the rules
for "is this a database?" live here and are tested directly.
"""
import os
import tempfile
import unittest

from megaoke.db import locate
from megaoke.db.locate import (
    DatabaseFolder,
    find_index_file,
    find_midi_pack,
    inspect_database_folder,
    is_index_file,
    is_midi_pack_file,
)


class TempFolderCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def touch(self, *names):
        for name in names:
            with open(os.path.join(self.folder, name), "wb") as fh:
                fh.write(b"x")


class TestNameRecognition(unittest.TestCase):
    def test_index_names(self):
        for name in ("megidx.idx", "megidx", "songindex.idx", "SongList.idx", "db.mgd"):
            self.assertTrue(is_index_file(name), name)

    def test_non_index_names(self):
        for name in ("megmid", "readme.txt", "song.mp3", "megvol0"):
            self.assertFalse(is_index_file(name), name)

    def test_midi_pack_names(self):
        for name in ("megmid", "megmid.dat", "songdata.dat", "pack.dat"):
            self.assertTrue(is_midi_pack_file(name), name)


class TestFindIndexFile(TempFolderCase):
    def test_finds_megidx_pair(self):
        self.touch("megidx.idx", "megmid")
        self.assertEqual(find_index_file(self.folder), os.path.join(self.folder, "megidx.idx"))

    def test_prefers_megidx_over_other_idx(self):
        self.touch("aaa.idx", "megidx.idx")
        self.assertEqual(os.path.basename(find_index_file(self.folder)), "megidx.idx")

    def test_prefers_plaintext_over_encrypted(self):
        self.touch("db.mgd", "songs.idx")
        self.assertEqual(os.path.basename(find_index_file(self.folder)), "songs.idx")

    def test_encrypted_only_is_still_usable(self):
        self.touch("db.mgd")
        self.assertEqual(os.path.basename(find_index_file(self.folder)), "db.mgd")

    def test_empty_folder(self):
        self.assertEqual(find_index_file(self.folder), "")

    def test_missing_folder(self):
        self.assertEqual(find_index_file(os.path.join(self.folder, "nope")), "")
        self.assertEqual(find_index_file(""), "")


class TestFindMidiPack(TempFolderCase):
    def test_finds_megmid_without_extension(self):
        self.touch("megidx.idx", "megmid")
        self.assertEqual(os.path.basename(find_midi_pack(self.folder)), "megmid")

    def test_prefers_megmid_over_songdata(self):
        self.touch("songdata.dat", "megmid")
        self.assertEqual(os.path.basename(find_midi_pack(self.folder)), "megmid")

    def test_no_pack(self):
        self.touch("megidx.idx")
        self.assertEqual(find_midi_pack(self.folder), "")


class TestInspectDatabaseFolder(TempFolderCase):
    def test_complete_database(self):
        self.touch("megidx.idx", "megmid")
        info = inspect_database_folder(self.folder)
        self.assertIsInstance(info, DatabaseFolder)
        self.assertTrue(info.is_usable)
        self.assertTrue(info.has_index)
        self.assertTrue(info.has_midi_pack)
        self.assertFalse(info.needs_import)

    def test_import_target_when_only_pack_present(self):
        # e.g. a site copied the MIDI pack but not the index yet
        self.touch("megmid")
        info = inspect_database_folder(self.folder)
        self.assertFalse(info.is_usable)
        self.assertTrue(info.needs_import)
        self.assertTrue(info.has_midi_pack)

    def test_empty_folder_needs_import(self):
        info = inspect_database_folder(self.folder)
        self.assertTrue(info.needs_import)
        self.assertEqual(info.describe(), "no database files")

    def test_describe_mentions_both_files(self):
        self.touch("megidx.idx", "megmid")
        text = inspect_database_folder(self.folder).describe()
        self.assertIn("megidx.idx", text)
        self.assertIn("megmid", text)

    def test_nonexistent_folder_is_not_usable(self):
        info = inspect_database_folder(os.path.join(self.folder, "missing"))
        self.assertFalse(info.is_usable)
        self.assertTrue(info.needs_import)


class TestAppDelegatesToLocator(unittest.TestCase):
    def test_find_song_index_path_uses_single_implementation(self):
        import inspect

        from megaoke.app import KaraokeApp

        source = inspect.getsource(KaraokeApp._find_song_index_path)
        self.assertIn("find_index_file", source)
        self.assertNotIn("os.listdir", source)


if __name__ == "__main__":
    unittest.main()
