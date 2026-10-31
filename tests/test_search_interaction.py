"""Mouse selection and Escape follow the same state as the visible search."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QImage, QPainter, QFontDatabase
from PyQt5.QtWidgets import QApplication
from PyQt5.QtTest import QTest

from megaoke.app import KaraokeApp
from megaoke.ui.painter import VanbascoPainter


class TestSearchInteraction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        for name in ('segoeui.ttf', 'arial.ttf', 'arialbd.ttf'):
            QFontDatabase.addApplicationFont('C:/Windows/Fonts/' + name)

    def make_search(self, style, playing, scale=1):
        painter = VanbascoPainter()
        painter.resize(1280, 720)
        self.addCleanup(painter.close)
        painter.show_lyrics = playing
        painter.overlay_ui_style = style
        painter.overlay_scale = scale
        results = [('23131', '#Selfie', 'The Chainsmokers')] + [
            (str(i), f'Song {i}', 'Artist') for i in range(1, 30)]
        mode = 'PLAYING_SMALL' if playing else 'IDLE_LARGE'
        painter.set_search_state(True, mode, '', 'abc', 'ALL', results, 0, len(results))
        state = SimpleNamespace(
            painter=painter, search_active=True, search_filtered_results=results,
            search_selection_index=0, current_song_code_playing='active' if playing else '',
            sync_search_ui=Mock(), reserve_song=Mock(), play_song_by_code=Mock())
        def sync():
            painter.set_search_state(state.search_active, mode, '', 'abc', 'ALL', results,
                                     state.search_selection_index, len(results))
        state.sync_search_ui.side_effect = sync
        def toggle():
            state.search_active = not state.search_active
            painter.overlay_renderer.hide_touch_popup()
        state.toggle_search = Mock(side_effect=toggle)
        painter.search_row_selected.connect(lambda index: KaraokeApp._on_search_row_selected(state, index))
        return painter, state

    def render(self, painter):
        image = QImage(painter.size(), QImage.Format_ARGB32)
        image.fill(Qt.black)
        brush = QPainter(image)
        try:
            painter.overlay_renderer.paint_search(brush, painter.width(), painter.height())
        finally:
            brush.end()

    def test_bottom_row_click_and_enter_use_that_song_in_both_styles(self):
        for style in ('Default', 'Legacy'):
            for playing in (False, True):
                for scale in (.8, 1, 1.4):
                    with self.subTest(style=style, playing=playing, scale=scale):
                        painter, state = self.make_search(style, playing, scale)
                        self.render(painter)
                        rows = painter.overlay_renderer._renderer()._search_row_rects
                        expected, rect = rows[-1]
                        self.assertGreater(expected, 0)
                        point = rect.center()
                        painter.handle_search_click(point.x(), point.y())
                        self.assertEqual(state.search_selection_index, expected)
                        self.assertEqual(painter.overlay_renderer._touch_popup_song['code'], str(expected))
                        KaraokeApp.handle_search_input(state, Qt.Key_Return, '')
                        action = state.reserve_song if playing else state.play_song_by_code
                        action.assert_called_once_with(str(expected))

    def test_escape_dismisses_song_popup_then_search(self):
        painter, state = self.make_search('Legacy', True)
        painter.overlay_renderer.show_touch_popup({'code': '4', 'title': 'Song 4'})
        KaraokeApp.handle_search_input(state, Qt.Key_Escape, '')
        self.assertFalse(painter.overlay_renderer.touch_popup_active)
        self.assertTrue(state.search_active)
        state.toggle_search.assert_not_called()
        KaraokeApp.handle_search_input(state, Qt.Key_Escape, '')
        self.assertFalse(state.search_active)

    def test_escape_closes_f1_guide_with_text_focused(self):
        from megaoke.ui.help_dialog import ShortcutGuideDialog
        guide = ShortcutGuideDialog([], {})
        self.addCleanup(guide.close)
        guide.show()
        guide.learn_browser.setFocus()
        self.app.processEvents()
        QTest.keyClick(guide.learn_browser, Qt.Key_Escape)
        self.assertFalse(guide.isVisible())

    def test_escape_backs_out_of_projector_remote(self):
        from megaoke.ui.dialogs import RemoteControlWindow
        for fullscreen, searching in ((True, True), (False, True), (False, False)):
            with self.subTest(fullscreen=fullscreen, searching=searching):
                remote = SimpleNamespace(isFullScreen=lambda: fullscreen,
                                         _search_panel_open=searching, _exit_fullscreen=Mock(),
                                         set_search_panel_visible=Mock(), setFocus=Mock(), close=Mock())
                event = Mock()
                event.key.return_value = Qt.Key_Escape
                RemoteControlWindow.keyPressEvent(remote, event)
                if fullscreen:
                    remote._exit_fullscreen.assert_called_once_with()
                elif searching:
                    remote.set_search_panel_visible.assert_called_once_with(False)
                else:
                    remote.close.assert_called_once_with()
                event.accept.assert_called_once_with()
