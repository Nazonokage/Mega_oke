"""Manual Next asks before it cuts off the song that is playing."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt5.QtWidgets import QDialog

from megaoke.app import KaraokeApp


def _playing_app():
    app = SimpleNamespace(
        _manual_skip_blocked=lambda: False,
        current_song_code_playing='012345',
        is_projector_mode=False,
        remote_window=None,
        log_to_status=Mock(),
        on_next_song=Mock(),
        painter=SimpleNamespace(
            ui_state='PLAYING',
            info_text_playing='Bohemian Rhapsody - Queen',
            info_text_next='Sweet Child O Mine - Guns N Roses',
            start_graphics_fadeout=Mock(),
        ),
    )
    app._confirm_skip_current_song = lambda: KaraokeApp._confirm_skip_current_song(app)
    app._skip_confirm_parent = lambda: KaraokeApp._skip_confirm_parent(app)
    return app


class TestSkipConfirm(unittest.TestCase):
    def test_no_keeps_the_current_song(self):
        app = _playing_app()
        with patch('megaoke.app.SkipSongDialog') as dialog:
            dialog.return_value.exec_.return_value = QDialog.Rejected
            KaraokeApp._on_next_with_fadeout(app)
        dialog.assert_called_once_with(
            'Bohemian Rhapsody - Queen',
            'Sweet Child O Mine - Guns N Roses',
            app,
        )
        app.painter.start_graphics_fadeout.assert_not_called()
        app.on_next_song.assert_not_called()
        app.log_to_status.assert_called_once_with('Kept the current song.')

    def test_yes_fades_into_the_next_song(self):
        app = _playing_app()
        with patch('megaoke.app.SkipSongDialog') as dialog:
            dialog.return_value.exec_.return_value = QDialog.Accepted
            KaraokeApp._on_next_with_fadeout(app)
        app.painter.start_graphics_fadeout.assert_called_once_with(callback=app.on_next_song)

    def test_idle_next_does_not_ask(self):
        app = SimpleNamespace(
            _manual_skip_blocked=lambda: False,
            current_song_code_playing='',
            painter=SimpleNamespace(ui_state='IDLE'),
            on_next_song=Mock(),
            log_to_status=Mock(),
        )
        app._confirm_skip_current_song = lambda: KaraokeApp._confirm_skip_current_song(app)
        with patch('megaoke.app.SkipSongDialog') as dialog:
            KaraokeApp._on_next_with_fadeout(app)
        dialog.assert_not_called()
        app.on_next_song.assert_called_once_with()

    def test_empty_queue_is_described_as_nothing_queued(self):
        app = _playing_app()
        app.painter.info_text_next = 'None'
        with patch('megaoke.app.SkipSongDialog') as dialog:
            dialog.return_value.exec_.return_value = QDialog.Rejected
            KaraokeApp._on_next_with_fadeout(app)
        self.assertEqual(dialog.call_args.args[1], 'Nothing queued')

    def test_score_screen_next_still_advances_without_asking(self):
        app = _playing_app()
        app.painter.ui_state = 'RANKING'
        with patch('megaoke.app.SkipSongDialog') as dialog:
            KaraokeApp.request_manual_next(app)
        dialog.assert_not_called()
        app.on_next_song.assert_called_once_with()

    def test_projector_confirm_is_parented_to_the_laptop_remote(self):
        app = _playing_app()
        app.is_projector_mode = True
        app.remote_window = SimpleNamespace(isVisible=lambda: True)
        with patch('megaoke.app.SkipSongDialog') as dialog:
            dialog.return_value.exec_.return_value = QDialog.Rejected
            KaraokeApp._on_next_with_fadeout(app)
        self.assertIs(dialog.call_args.args[2], app.remote_window)

    def test_play_now_from_search_asks_before_cutting_off_current_song(self):
        app = _playing_app()
        app.play_song_by_code = Mock()
        app.find_song_by_code = lambda c: {'name': 'Halo', 'artistName': 'Beyoncé'}
        app._confirm_play_song = lambda c: KaraokeApp._confirm_play_song(app, c)
        with patch('megaoke.app.SkipSongDialog') as dialog:
            dialog.return_value.exec_.return_value = QDialog.Rejected
            self.assertFalse(KaraokeApp.request_play_song(app, '001007'))
        dialog.assert_called_once_with(
            'Bohemian Rhapsody - Queen',
            'Halo - Beyoncé',
            app,
        )
        app.play_song_by_code.assert_not_called()

        with patch('megaoke.app.SkipSongDialog') as dialog:
            dialog.return_value.exec_.return_value = QDialog.Accepted
            self.assertTrue(KaraokeApp.request_play_song(app, '001007'))
        app.play_song_by_code.assert_called_once_with('001007')
