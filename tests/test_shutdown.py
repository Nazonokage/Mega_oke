"""Exit cleanup is shared, repeatable, and independent of playback UI state."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from megaoke.app import KaraokeApp


class TestShutdown(unittest.TestCase):
    def make_app(self):
        app = SimpleNamespace(
            setEnabled=Mock(), status_label=Mock(), findChildren=lambda cls: [],
            painter=SimpleNamespace(bg_timer=Mock(), skip_hold_remaining=2),
            setup_screen=SimpleNamespace(_blink_timer=Mock()),
            save_config=Mock(), save_rankings=Mock(),
        )
        return app

    def test_shutdown_stops_all_media_even_during_scoring_and_is_idempotent(self):
        app = self.make_app()
        app.painter.ui_state = 'SCORING'
        app.video_thread = Mock()
        app.remote_thread = Mock()
        app.player_thread = Mock()
        app.music_box_midi_thread = Mock()
        app.intro_player = Mock()
        app.mp3_player = Mock()
        app.music_box_player = Mock()
        app.midi_sfx = SimpleNamespace(_thread=None, stop=Mock())
        KaraokeApp._begin_shutdown(app)
        KaraokeApp._begin_shutdown(app)
        app.video_thread.request_stop.assert_called_once()
        app.remote_thread.request_stop.assert_called_once()
        app.player_thread.stop.assert_called_once()
        app.music_box_midi_thread.stop.assert_called_once()
        app.intro_player.stop.assert_called_once()
        app.mp3_player.stop.assert_called_once()
        app.music_box_player.stop.assert_called_once()
        app.midi_sfx.stop.assert_called_once()
        app.save_config.assert_called_once()
        app.save_rankings.assert_called_once()
        self.assertIsNone(app._keyboard_hold)

    def test_close_waits_for_workers_before_accepting(self):
        app = SimpleNamespace(_begin_shutdown=Mock(), _poll_shutdown=Mock())
        event = Mock()
        with patch('megaoke.app.QTimer.singleShot') as schedule:
            KaraokeApp.closeEvent(app, event)
            schedule.assert_called_once_with(0, app._poll_shutdown)
        event.ignore.assert_called_once()
        app._begin_shutdown.assert_called_once()
        app._poll_shutdown.assert_not_called()
        app._shutdown_complete = True
        KaraokeApp.closeEvent(app, event)
        event.accept.assert_called_once()

    def test_running_workers_keep_cleanup_pending(self):
        qt = Mock()
        qt.isRunning.return_value = True
        app = SimpleNamespace(_shutdown_workers=[qt], _shutdown_midi=[])
        self.assertTrue(KaraokeApp._shutdown_pending(app))
        qt.isRunning.return_value = False
        midi = Mock()
        midi.is_alive.return_value = True
        app._shutdown_midi = [midi]
        self.assertTrue(KaraokeApp._shutdown_pending(app))
        midi.is_alive.return_value = False
        self.assertFalse(KaraokeApp._shutdown_pending(app))

    def test_deleted_video_worker_does_not_crash_shutdown_poll(self):
        from PyQt5 import sip
        from megaoke.media.video_cv import CvVideoWorker
        worker = CvVideoWorker('unused.mp4')
        sip.delete(worker)
        app = SimpleNamespace(_shutdown_workers=[worker], _shutdown_midi=[])
        self.assertFalse(KaraokeApp._shutdown_pending(app))

    def test_quit_fallback_joins_workers_before_finishing(self):
        qt, midi = Mock(), Mock()
        app = SimpleNamespace(_begin_shutdown=Mock(), _shutdown_workers=[qt],
                              _shutdown_midi=[midi], _finish_shutdown=Mock())
        KaraokeApp.shutdown(app)
        qt.wait.assert_called_once()
        midi.join.assert_called_once()
        app._finish_shutdown.assert_called_once()

    def test_queued_callbacks_do_not_restart_playback_while_closing(self):
        app = SimpleNamespace(_closing=True)
        KaraokeApp.play_intro(app)
        KaraokeApp.trigger_music_box(app)
        KaraokeApp._rearm_music_box(app)
        KaraokeApp.on_next_song(app)
        KaraokeApp._on_song_loaded(app, {})
        KaraokeApp.play_song_by_code(app, '12345')
        KaraokeApp.start_video_playback(app)

    def test_real_main_window_close_completes_cleanup(self):
        import time
        from PyQt5.QtWidgets import QApplication
        from PyQt5.QtTest import QTest
        app = QApplication.instance() or QApplication([])
        app.setQuitOnLastWindowClosed(False)
        import tempfile
        from pathlib import Path
        profile = tempfile.TemporaryDirectory(prefix='megaoke_exit_test_')
        self.addCleanup(profile.cleanup)
        paths = patch('megaoke.core.settings_store.candidate_paths',
                      return_value=[str(Path(profile.name) / 'settings.json')])
        paths.start()
        self.addCleanup(paths.stop)
        window = KaraokeApp()
        window.save_rankings = Mock()
        window.show()
        app.processEvents()
        window.close()
        deadline = time.monotonic() + 5
        while not getattr(window, '_shutdown_complete', False) and time.monotonic() < deadline:
            QTest.qWait(20)
        self.assertTrue(window._shutdown_complete)
        self.assertFalse(window.isVisible())
        self.assertFalse(window._shutdown_pending())
        window.shutdown()  # Repeated quit notification remains safe.

    def test_native_synth_closes_streams_before_soundfont_and_device(self):
        import threading
        from megaoke.media.bassmidi import BassMidiDriver
        order = []
        driver = SimpleNamespace(
            _lock=threading.RLock(), _bass_inited=True,
            _close_streams_locked=lambda: order.append('streams'),
            _free_soundfont_locked=lambda: order.append('font'),
            _bass=SimpleNamespace(BASS_Free=lambda: order.append('device')),
        )
        BassMidiDriver.close_stream(driver)
        self.assertEqual(order, ['streams', 'font', 'device'])
        self.assertFalse(driver._bass_inited)

    def test_shutdown_waits_for_sfx_watchers(self):
        app = self.make_app()
        watcher = Mock()
        app.midi_sfx = SimpleNamespace(_thread=None, _watchers=[watcher], stop=Mock())
        KaraokeApp._begin_shutdown(app)
        self.assertIn(watcher, app._shutdown_midi)

    def test_digit_sound_player_is_lazy_until_needed(self):
        from megaoke.app import SoundBank
        with patch('megaoke.app.QMediaPlayer', side_effect=AssertionError('unneeded media service')):
            bank = SoundBank()
            bank.play_digit('not a digit')
            bank.stop()
            bank.release()
            self.assertIsNone(bank.player)

    def test_scoring_sound_player_is_lazy_until_needed(self):
        from megaoke.media.audio import SFXPlayer
        with patch('megaoke.media.audio.QMediaPlayer', side_effect=AssertionError('unneeded media service')):
            player = SFXPlayer()
            player.setVolume(25)
            player.stop()
            player.release()
            self.assertIsNone(player._player)

    def test_shutdown_recognizes_deleted_native_player_without_callback(self):
        from PyQt5.QtCore import QObject
        from PyQt5 import sip
        native = QObject()
        sip.delete(native)
        player = SimpleNamespace(player=native, release_pending=True)
        def released():
            player.release_pending = False
            player.player = None
        player._released = released
        app = SimpleNamespace(_shutdown_workers=[],_shutdown_midi=[],sound_bank=player)
        self.assertFalse(KaraokeApp._shutdown_pending(app))
        self.assertFalse(player.release_pending)
