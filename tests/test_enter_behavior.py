"""What Enter should do — the rule the operator cares about most.

`Enter` opens the song search when nothing is typed, plays/reserves a typed
code, and resumes when paused. Search itself handles Enter to pick a result.
"""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from megaoke.app import (
    ENTER_OPEN_SEARCH,
    ENTER_PLAY_CODE,
    ENTER_RESERVE_CODE,
    ENTER_RESUME,
    enter_action,
)


class TestEnterAction(unittest.TestCase):
    def test_enter_handler_opens_search_without_a_code(self):
        from megaoke.app import KaraokeApp
        app = SimpleNamespace(painter=SimpleNamespace(ui_state='PLAYING', show_lyrics=True),
                              current_song_code_playing='12345', playback_song_code_input='',
                              search_active=False, is_paused=False, _mouse_open_search=Mock())
        KaraokeApp.on_enter_key(app)
        app._mouse_open_search.assert_called_once_with()

    def test_paused_resumes(self):
        self.assertEqual(enter_action(False, False, True, True), ENTER_RESUME)

    def test_typed_code_plays_when_idle(self):
        self.assertEqual(enter_action(True, False, False, False), ENTER_PLAY_CODE)

    def test_typed_code_reserves_while_playing(self):
        self.assertEqual(enter_action(True, False, False, True), ENTER_RESERVE_CODE)

    def test_enter_without_a_code_opens_search(self):
        self.assertEqual(enter_action(False, False, False, False), ENTER_OPEN_SEARCH)

    def test_enter_during_playback_also_opens_search(self):
        self.assertEqual(enter_action(False, False, False, True), ENTER_OPEN_SEARCH)

    def test_inside_search_enter_belongs_to_the_search(self):
        self.assertEqual(enter_action(False, True, False, False), "")


if __name__ == "__main__":
    unittest.main()
