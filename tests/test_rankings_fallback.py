"""Rankings must survive a read-only song folder.

Rankings live in the song-database folder by default, which is often not
writable (write-protected drive, network share, restricted token). Losing the
score table because of that is unacceptable, so there are fallbacks now.
"""
import json
import os
import shutil
import tempfile
import unittest

from PyQt5.QtWidgets import QApplication

_app = None
_window = None
_PROFILE = None
_ORIGINAL_CANDIDATES = None


def setUpModule():
    """Keep KaraokeApp away from the developer's real settings file."""
    global _PROFILE, _ORIGINAL_CANDIDATES
    from megaoke.core import settings_store

    _PROFILE = tempfile.mkdtemp(prefix="megaoke_rankings_")
    _ORIGINAL_CANDIDATES = settings_store.candidate_paths
    settings_store.candidate_paths = lambda: [
        os.path.join(_PROFILE, "megaoke.json"),
        os.path.join(_PROFILE, "LocalAppData", "MegaOke", "settings.json"),
    ]


def tearDownModule():
    from megaoke.core import settings_store

    if _ORIGINAL_CANDIDATES is not None:
        settings_store.candidate_paths = _ORIGINAL_CANDIDATES
    if _PROFILE:
        shutil.rmtree(_PROFILE, ignore_errors=True)


def build_window():
    global _app, _window
    if _window is None:
        _app = QApplication.instance() or QApplication([])
        from megaoke.app import KaraokeApp

        _window = KaraokeApp()
        _window.start_video_playback = lambda *a, **k: None
        _window.update_idle_display = lambda *a, **k: None
    return _window


class TestRankingsFallback(unittest.TestCase):
    def setUp(self):
        self.window = build_window()
        self._tmp = tempfile.TemporaryDirectory()
        # A directory where rankings.json should be = "cannot write here".
        self.blocked = os.path.join(self._tmp.name, "rankings.json")
        os.makedirs(self.blocked)
        self.good = os.path.join(self._tmp.name, "state", "rankings.json")
        self.window._ranking_candidates = lambda: [self.blocked, self.good]
        self.window.rankings = []

    def tearDown(self):
        self._tmp.cleanup()

    def test_saves_to_the_next_candidate_when_the_first_fails(self):
        self.window.rankings = [{"name": "A", "score": 90}]
        self.assertTrue(self.window.save_rankings())
        with open(self.good, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)[0]["score"], 90)

    def test_loads_from_the_fallback(self):
        os.makedirs(os.path.dirname(self.good), exist_ok=True)
        with open(self.good, "w", encoding="utf-8") as handle:
            json.dump([{"name": "B", "score": 77}], handle)
        self.window.load_rankings()
        self.assertEqual(self.window.rankings[0]["name"], "B")

    def test_round_trip_survives_restart(self):
        self.window.rankings = [{"name": "C", "score": 55}]
        self.assertTrue(self.window.save_rankings())
        self.window.rankings = []
        self.window.load_rankings()
        self.assertEqual(self.window.rankings[0]["score"], 55)

    def test_reports_failure_when_nothing_is_writable(self):
        other = os.path.join(self._tmp.name, "also_blocked.json")
        os.makedirs(other)
        self.window._ranking_candidates = lambda: [self.blocked, other]
        self.window.rankings = [{"name": "D"}]
        self.assertFalse(self.window.save_rankings())


if __name__ == "__main__":
    unittest.main()
