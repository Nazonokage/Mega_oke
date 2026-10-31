"""End-to-end voucher flow on the real window: type a code, get songs.

The credit ledger itself is unit-tested in test_credits.py; this covers the UI
path an operator actually uses (coin mode -> voucher entry -> redeem -> balance),
because that is where the feature can silently disappear (e.g. coin mode off).

Video playback is stubbed: a real BGV would spawn a decoder thread.
"""
import os
import shutil
import tempfile
import unittest

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from megaoke.core import credits

_app = None
_window = None
_PROFILE = None
_ORIGINAL_CANDIDATES = None
DEFAULT_COIN_MODE = None


def setUpModule():
    """Keep KaraokeApp away from the developer's real settings file."""
    global _PROFILE, _ORIGINAL_CANDIDATES
    from megaoke.core import settings_store

    _PROFILE = tempfile.mkdtemp(prefix="megaoke_voucher_")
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


def qapp():
    global _app
    _app = QApplication.instance() or QApplication([])
    return _app


def build_window():
    global _window, DEFAULT_COIN_MODE
    if _window is None:
        qapp()
        from megaoke.app import KaraokeApp

        _window = KaraokeApp()
        DEFAULT_COIN_MODE = _window.settings.get("coin_mode_enabled")
        _window.start_video_playback = lambda *a, **k: None
        _window.update_idle_display = lambda *a, **k: None
    return _window


class TestVoucherFlow(unittest.TestCase):
    def test_ships_in_free_mode(self):
        """Coin mode is opt-in: a fresh install must not demand vouchers."""
        self.assertIs(DEFAULT_COIN_MODE, False)

    def setUp(self):
        self.window = build_window()
        self._tmp = tempfile.TemporaryDirectory()
        self.window.credits = credits.CreditStore(
            path=os.path.join(self._tmp.name, "credits.json"))
        self.window.settings["coin_mode_enabled"] = True
        self.window.painter.set_idle_state(True)
        self.window.painter.idle_text = "Select a Song"
        self.window.voucher_entry_active = False
        self.window.voucher_input_buffer = ""

    def tearDown(self):
        self._tmp.cleanup()

    def type_code(self, code):
        self.window._start_voucher_entry()
        self.assertTrue(self.window.voucher_entry_active, "voucher entry did not start")
        for char in code:
            self.window.handle_voucher_input(0, char)
        self.window.handle_voucher_input(Qt.Key_Return, "")

    def test_typing_a_valid_code_adds_songs(self):
        code = credits.format_code("B", "K9X")
        self.type_code(code)
        self.assertEqual(self.window.credits.balance, credits.TIERS["B"]["songs"])
        self.assertFalse(self.window.voucher_entry_active)

    def test_invalid_code_is_rejected_and_balance_unchanged(self):
        self.type_code("AAAAAA")
        self.assertEqual(self.window.credits.balance, 0)
        self.assertFalse(self.window.voucher_entry_active)

    def test_same_code_cannot_be_used_twice(self):
        code = credits.format_code("A", "M3K")
        self.type_code(code)
        first = self.window.credits.balance
        self.type_code(code)
        self.assertEqual(self.window.credits.balance, first)

    def test_voucher_entry_does_nothing_in_free_mode(self):
        self.window.set_coin_mode(False)
        self.window.toggle_voucher_entry()
        self.assertFalse(self.window.voucher_entry_active)

    def test_remote_redeem_path_works_too(self):
        # The projector remote / phone uses redeem_voucher_code().
        code = credits.format_code("A", "T7R")
        self.window.redeem_voucher_code(code)
        self.assertEqual(self.window.credits.balance, credits.TIERS["A"]["songs"])


if __name__ == "__main__":
    unittest.main()
