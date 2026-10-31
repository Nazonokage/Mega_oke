"""Space taps toggle playback; a three-second hold advances once."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtCore import Qt
from megaoke.app import KaraokeApp


class TestSpaceHold(unittest.TestCase):
    def test_final_ten_seconds_boundary_and_unknown_duration(self):
        app = SimpleNamespace(current_song_code_playing='1', current_song_duration_ms=100000,
                              current_play_time_ms=Mock(return_value=89999))
        self.assertFalse(KaraokeApp._manual_skip_blocked(app))
        app.current_play_time_ms.return_value = 90000
        self.assertTrue(KaraokeApp._manual_skip_blocked(app))
        app.current_song_duration_ms = 0
        self.assertFalse(KaraokeApp._manual_skip_blocked(app))
        app.song_is_ending = True
        self.assertTrue(KaraokeApp._manual_skip_blocked(app))

    def test_hold_cannot_skip_after_entering_final_ten_seconds(self):
        app = self.make_app()
        app.current_song_duration_ms = 100000
        app.current_play_time_ms = Mock(side_effect=[89000, 91000])
        hold = app._keyboard_hold
        with patch('megaoke.app.time.monotonic', return_value=11.0), patch('megaoke.app.QTimer.singleShot'):
            KaraokeApp._update_space_hold(app, hold)
        with patch('megaoke.app.time.monotonic', return_value=13.0):
            KaraokeApp._finish_space_hold(app, hold)
        app._on_next_with_fadeout.assert_not_called()
        self.assertIsNone(app._keyboard_hold)
        self.assertEqual(app.painter.skip_hold_remaining, 0)

    def test_short_space_tap_still_pauses_in_final_ten_seconds(self):
        app = self.make_app()
        app.current_song_duration_ms = 30000
        app.current_play_time_ms = Mock(return_value=25000)
        self.release(app, 10.1)
        app.on_play_pause.assert_called_once_with()
        app._on_next_with_fadeout.assert_not_called()

    def test_manual_skip_and_stop_wait_when_song_is_finishing(self):
        app = SimpleNamespace(_manual_skip_blocked=lambda: True, log_to_status=Mock(),
                              voucher_entry_active=False, painter=SimpleNamespace(ui_state='PLAYING'),
                              on_stop=Mock(), on_next_song=Mock())
        KaraokeApp._on_next_with_fadeout(app)
        KaraokeApp.trigger_stop(app)
        app.on_stop.assert_not_called()
        app.on_next_song.assert_not_called()

    def make_app(self):
        app = SimpleNamespace(
            _keyboard_hold=(Qt.Key_Space, 10.0),
            search_active=False, voucher_entry_active=False,
            current_song_code_playing="12345",
            painter=SimpleNamespace(show_lyrics=True, ui_state="PLAYING", update=Mock(), overlay_renderer=Mock()),
            _on_next_with_fadeout=Mock(), on_play_pause=Mock(), handle_search_input=Mock(),
        )
        app._space_playback_allowed = lambda: KaraokeApp._space_playback_allowed(app)
        app._finish_space_hold = lambda hold: KaraokeApp._finish_space_hold(app, hold)
        def close_search():
            app.search_active = False
            app._keyboard_hold = None
        app.toggle_search = Mock(side_effect=close_search)
        return app

    def release(self, app, when, repeat=False):
        event = Mock()
        event.key.return_value = Qt.Key_Space
        event.isAutoRepeat.return_value = repeat
        with patch("megaoke.app.time.monotonic", return_value=when):
            KaraokeApp.keyReleaseEvent(app, event)

    def test_tap_toggles_playback_on_release(self):
        app = self.make_app()
        self.release(app, 10.2)
        app.on_play_pause.assert_called_once_with()
        app._on_next_with_fadeout.assert_not_called()
        self.assertIsNone(app._keyboard_hold)

    def test_release_during_countdown_cancels_without_pausing(self):
        app = self.make_app()
        self.release(app, 12.9)
        app.on_play_pause.assert_not_called()
        app._on_next_with_fadeout.assert_not_called()

    def test_three_second_release_skips_without_toggling_pause(self):
        app = self.make_app()
        self.release(app, 13.0)
        app._on_next_with_fadeout.assert_called_once_with()
        app.on_play_pause.assert_not_called()

    def test_timer_skips_once_even_if_space_stays_held(self):
        app = self.make_app()
        hold = app._keyboard_hold
        with patch("megaoke.app.time.monotonic", return_value=13.0):
            app._finish_space_hold(hold)
            app._finish_space_hold(hold)
        self.release(app, 30.0, repeat=True)
        self.release(app, 60.0)
        app._on_next_with_fadeout.assert_called_once_with()
        app.on_play_pause.assert_not_called()

    def test_old_timer_cannot_affect_new_press(self):
        app = self.make_app()
        old_hold = app._keyboard_hold
        app._keyboard_hold = (Qt.Key_Space, 20.0)
        with patch("megaoke.app.time.monotonic", return_value=30.0):
            app._finish_space_hold(old_hold)
        app._on_next_with_fadeout.assert_not_called()

    def test_auto_repeat_release_does_not_toggle_or_consume(self):
        app = self.make_app()
        self.release(app, 11.0, repeat=True)
        app.on_play_pause.assert_not_called()
        self.assertIsNotNone(app._keyboard_hold)

    def test_transition_or_overlay_cancels_skip(self):
        for state in ("SCORING", "RANKING", "LOADING"):
            app = self.make_app()
            app.painter.ui_state = state
            self.release(app, 13.0)
            app._on_next_with_fadeout.assert_not_called()
        app = self.make_app()
        app.search_active = True
        self.release(app, 13.0)
        app.toggle_search.assert_called_once_with()
        app._on_next_with_fadeout.assert_called_once_with()

    def test_idle_hold_does_not_start_or_skip_a_song(self):
        app = self.make_app()
        app.current_song_code_playing = ""
        self.release(app, 13.0)
        app._on_next_with_fadeout.assert_not_called()
        app.on_play_pause.assert_not_called()

    def test_countdown_closes_search_and_preserves_hold(self):
        app = self.make_app()
        app.search_active = True
        hold = app._keyboard_hold
        with patch("megaoke.app.time.monotonic", return_value=11.0), patch("megaoke.app.QTimer.singleShot"):
            KaraokeApp._update_space_hold(app, hold)
        app.toggle_search.assert_called_once_with()
        self.assertIs(app._keyboard_hold, hold)
        self.assertEqual(app.painter.skip_hold_remaining, 2.0)
        app.painter.overlay_renderer.hide_touch_popup.assert_called_once_with()

    def test_space_tap_in_search_types_space_without_pausing(self):
        app = self.make_app()
        app.search_active = True
        app._keyboard_hold = (Qt.Key_Space, 10.0, True)
        self.release(app, 10.1)
        app.handle_search_input.assert_called_once_with(Qt.Key_Space, " ")
        app.on_play_pause.assert_not_called()
        app.toggle_search.assert_not_called()

    def test_search_letters_bypass_global_shortcuts(self):
        for text in ("m", "r", "i", "k", "s", "n"):
            app = self.make_app()
            app.search_active = True
            app.is_projector_mode = False
            app.music_box_active = False
            event = Mock()
            event.key.return_value = ord(text.upper())
            event.text.return_value = text
            event.modifiers.return_value = Qt.NoModifier
            KaraokeApp.keyPressEvent(app, event)
            app.handle_search_input.assert_called_once_with(ord(text.upper()), text)
