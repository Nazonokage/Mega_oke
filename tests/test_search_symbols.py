"""Tests for symbol- and accent-insensitive song search."""
import os
import time
import unittest
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication

from megaoke.app import (
    KaraokeApp,
    SearchWorker,
    _compact_search_text,
    _norm_search_text,
)
from megaoke.ui.dialogs import ProjectorSearchPanel


_SAMPLE_SONGS = [
    {"code": 1001, "name": "Don't Stop Believin'", "artistName": "Journey", "lang_id": 1, "type": "midi"},
    {"code": 1002, "name": "Closer", "artistName": "Ne-Yo", "lang_id": 1, "type": "midi"},
    {"code": 1003, "name": "Back in Black", "artistName": "AC/DC", "lang_id": 1, "type": "midi"},
    {"code": 1004, "name": "Losing My Religion", "artistName": "R.E.M.", "lang_id": 1, "type": "midi"},
    {"code": 1005, "name": "The Thrill Is Gone", "artistName": "B.B. King", "lang_id": 1, "type": "midi"},
    {"code": 1006, "name": "So What", "artistName": "P!nk", "lang_id": 1, "type": "midi"},
    {"code": 1007, "name": "Halo", "artistName": "Beyoncé", "lang_id": 1, "type": "midi"},
    {"code": 1008, "name": "Sweet Child O' Mine", "artistName": "Guns N' Roses", "lang_id": 1, "type": "midi"},
    {"code": 1009, "name": "사랑해요", "artistName": "김건모", "lang_id": 2, "type": "midi"},
    {"code": 1010, "name": "Rivera", "artistName": "Someone", "lang_id": 1, "type": "midi"},
]


def _build_index(songs):
    host = SimpleNamespace(
        song_database=songs,
        language_map={1: "ENGLISH", 2: "KOREAN"},
        projector_search_worker=None,
        search_worker=None,
        search_active=False,
        search_country_list=[],
        search_index=[],
        on_search_results_ready=lambda *_: None,
    )
    # Build index without starting QThread workers
    KaraokeApp.initialize_search_engine(host)
    if host.search_worker is not None:
        host.search_worker.stop()
    return host.search_index


def _run_search(app, index, query, search_type="TITLE"):
    worker = SearchWorker(index)
    captured = []
    worker.results_ready.connect(lambda res, cnt: captured.append((res, cnt)))
    worker.start()
    worker.request_search(query, search_type, None)
    for _ in range(100):
        app.processEvents()
        if captured:
            break
        time.sleep(0.01)
    worker.stop()
    return [row[1] for row in captured[0][0]] if captured else []


class TestSearchSymbols(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.index = _build_index(_SAMPLE_SONGS)

    def test_norm_and_compact_helpers(self):
        self.assertEqual(_norm_search_text("Don't Stop (Live)"), "DON T STOP LIVE")
        self.assertEqual(_compact_search_text("Don't Stop (Live)"), "DONT STOP LIVE")
        self.assertEqual(_compact_search_text("Ne-Yo"), "NEYO")
        self.assertEqual(_compact_search_text("AC/DC"), "ACDC")
        self.assertEqual(_compact_search_text("B.B. King"), "BB KING")
        self.assertEqual(_compact_search_text("Beyoncé"), "BEYONCE")
        self.assertEqual(_compact_search_text("사랑해요"), "사랑해요")

    def test_contractions_match_with_or_without_apostrophe(self):
        for q in ("dont stop", "don't stop", "dsb", "dtsb"):
            with self.subTest(query=q):
                titles = _run_search(self.app, self.index, q)
                self.assertIn("Don't Stop Believin'", titles)

    def test_artist_symbols_match_collapsed_and_original(self):
        cases = [
            ("neyo", "Closer"),
            ("ne-yo", "Closer"),
            ("ne yo", "Closer"),
            ("acdc", "Back in Black"),
            ("ac/dc", "Back in Black"),
            ("rem", "Losing My Religion"),
            ("r.e.m.", "Losing My Religion"),
            ("bb king", "The Thrill Is Gone"),
            ("b.b. king", "The Thrill Is Gone"),
            ("pnk", "So What"),
            ("p!nk", "So What"),
            ("guns n roses", "Sweet Child O' Mine"),
        ]
        for query, expected_title in cases:
            with self.subTest(query=query):
                titles = _run_search(self.app, self.index, query, "ARTIST")
                self.assertIn(expected_title, titles)

    def test_diacritics_and_hangul(self):
        self.assertIn("Halo", _run_search(self.app, self.index, "beyonce", "ARTIST"))
        self.assertIn("Halo", _run_search(self.app, self.index, "beyoncé", "ARTIST"))
        self.assertIn("사랑해요", _run_search(self.app, self.index, "사랑", "TITLE"))

    def test_spaceless_search_matches_titles_and_artists_without_midword_false_positives(self):
        self.assertIn("Don't Stop Believin'", _run_search(self.app, self.index, "dontstop"))
        self.assertIn("Sweet Child O' Mine", _run_search(self.app, self.index, "sweetchild"))
        self.assertIn("Sweet Child O' Mine", _run_search(self.app, self.index, "childomine"))
        self.assertIn("Sweet Child O' Mine", _run_search(self.app, self.index, "gunsnroses", "ARTIST"))
        self.assertNotIn("Rivera", _run_search(self.app, self.index, "ive"))

    def test_projector_search_allows_symbols_blocks_digits(self):
        for ch in ("'", "-", ".", "&", "!", "/", "a", " "):
            self.assertTrue(ProjectorSearchPanel._search_char_ok(ch), ch)
        for ch in ("0", "5", "9"):
            self.assertFalse(ProjectorSearchPanel._search_char_ok(ch), ch)


if __name__ == "__main__":
    unittest.main()
