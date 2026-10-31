"""Settings should preserve live media unless the background configuration changes."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from megaoke.app import KaraokeApp
from megaoke.ui.setup_screen import SetupScreen


class TestSettingsMedia(unittest.TestCase):
    def make_app(self):
        return SimpleNamespace(
            settings={'bg_type': 'Solid Color'}, painter=Mock(),
            BACKGROUND_SETTING_KEYS=KaraokeApp.BACKGROUND_SETTING_KEYS,
            start_video_playback=Mock(), start_camera_background=Mock(),
            stop_camera_background=Mock(), log_to_status=Mock(), save_config=Mock(),
        )

    def apply_background(self, app):
        with patch('megaoke.app.video_available', return_value=False):
            KaraokeApp._apply_background_settings(app)

    def test_unrelated_changes_do_not_restart_video_or_rebuild_playlist(self):
        app = self.make_app()
        self.apply_background(app)
        app.settings['font_size'] = 72
        app.settings['key_mute'] = 'Ctrl+M'
        self.apply_background(app)
        app.start_video_playback.assert_called_once()
        app.painter.set_background_videos.assert_called_once()
        app.painter.set_background_images.assert_called_once()

    def test_background_changes_reconfigure_once(self):
        app = self.make_app()
        self.apply_background(app)
        app.settings['video_resolution'] = '1080p'
        self.apply_background(app)
        self.apply_background(app)
        self.assertEqual(app.start_video_playback.call_count, 2)

    def test_in_place_playlist_change_is_detected(self):
        app = self.make_app()
        app.settings['background_videos'] = ['first.mp4']
        self.apply_background(app)
        app.settings['background_videos'].append('second.mp4')
        self.apply_background(app)
        self.assertEqual(app.start_video_playback.call_count, 2)

    def test_intro_can_be_explicitly_disabled(self):
        app = SimpleNamespace(settings={'startup_sound_enabled': False}, midi_sfx=Mock())
        KaraokeApp.play_intro(app)
        app.midi_sfx.play.assert_not_called()

    def test_intro_is_enabled_by_default(self):
        app = SimpleNamespace(settings={},
                              midi_sfx=Mock(), log_to_status=Mock(), current_master_vol=40)
        with patch('megaoke.app.os.path.exists', return_value=True), patch('megaoke.app.log_intro'):
            KaraokeApp.play_intro(app)
        app.midi_sfx.play.assert_called_once()

    def test_unchanged_setup_does_not_apply_or_save(self):
        app = SimpleNamespace(settings={'font_size': 48}, apply_settings=Mock(), save_config=Mock())
        screen = SimpleNamespace(_draft={'font_size': 48})
        SetupScreen.apply_changes(screen, app)
        app.apply_settings.assert_not_called()
        app.save_config.assert_not_called()

    def test_setup_changes_apply_once_then_become_baseline(self):
        app = SimpleNamespace(settings={'font_size': 48}, apply_settings=Mock(), save_config=Mock())
        screen = SimpleNamespace(_draft={'font_size': 60}, load_settings=Mock())
        SetupScreen.apply_changes(screen, app)
        SetupScreen.apply_changes(screen, app)
        app.apply_settings.assert_called_once()
        app.save_config.assert_called_once()
        self.assertEqual(app.settings['font_size'], 60)
