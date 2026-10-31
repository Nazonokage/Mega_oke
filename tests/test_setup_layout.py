import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from PyQt5.QtCore import QRectF
from PyQt5.QtGui import QImage, QPainter, QColor, QFontDatabase
from PyQt5.QtWidgets import QApplication, QWidget
from megaoke.ui.setup_screen import SetupScreen
from megaoke.ui.help_dialog import ShortcutGuideDialog


class TestSetupLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        for name in ('arial.ttf', 'segoeui.ttf', 'arialbd.ttf'):
            QFontDatabase.addApplicationFont('C:/Windows/Fonts/' + name)

    def test_compact_setup_preserves_lyrics_and_navigation(self):
        for w, h in ((1280,720), (1920,1080), (854,480)):
            host = QWidget()
            host.show_lyrics = True
            screen = SetupScreen(host)
            screen._visible = True
            screen.load_settings({})
            image = QImage(w, h, QImage.Format_ARGB32)
            image.fill(QColor('white'))
            painter = QPainter(image)
            try:
                screen.draw(painter, QRectF(0,0,w,h))
            finally:
                painter.end()
            self.assertLessEqual(screen._outer_rect.bottom(), h*.62+.01)
            self.assertEqual(image.pixelColor(w//2, int(h*.7)), QColor('white'))
            for rect in screen._left_rows:
                self.assertLessEqual(rect.bottom(), screen._outer_rect.bottom())
            if w == 1280:
                image.save('.pir_tmp/setup_preview.png')

    def test_guide_has_separate_getting_started_page(self):
        guide = ShortcutGuideDialog([], {})
        self.assertEqual(guide.tabs.count(), 2)
        self.assertIn('Find your next song', guide.learn_browser.toPlainText())
        guide.grab().save('.pir_tmp/guide_preview.png')

    def test_opening_setup_during_song_does_not_pause_video(self):
        host = QWidget()
        host.show_lyrics = True
        screen = SetupScreen(host)
        video = SimpleNamespace(player=Mock())
        screen.set_main_window(SimpleNamespace(painter=host, video_thread=video))
        screen._suppress_app_ui(True)
        screen._suppress_app_ui(False)
        video.player.set_pause.assert_not_called()

    def test_first_use_opens_guide_but_seen_profile_does_not(self):
        from megaoke.app import KaraokeApp
        for seen in (False, True):
            app = SimpleNamespace(settings={'welcome_guide_seen': seen},
                                  isVisible=lambda: True, show_shortcut_guide=Mock())
            KaraokeApp._maybe_show_welcome_guide(app)
            self.assertEqual(app.show_shortcut_guide.call_count, 0 if seen else 1)

    def test_dismissing_guide_records_first_use(self):
        from megaoke.app import KaraokeApp
        host = QWidget()
        host.resize(1280, 720)
        host.settings = {}
        host.KEY_BINDING_ACTIONS = []
        host.key_bindings = {}
        host.save_config = Mock()
        guide = KaraokeApp.show_shortcut_guide(host)
        guide.reject()
        self.assertTrue(host.settings['welcome_guide_seen'])
        host.save_config.assert_called_once_with()

    def test_f1_saved_search_binding_migrates_to_ctrl_f(self):
        from megaoke.app import KaraokeApp
        app = SimpleNamespace(settings={'key_open_menu': 'F1'},
                              KEY_BINDING_ACTIONS=KaraokeApp.KEY_BINDING_ACTIONS)
        KaraokeApp.load_key_bindings(app)
        self.assertEqual(app.key_bindings['key_open_menu'].toString(), 'Ctrl+F')
