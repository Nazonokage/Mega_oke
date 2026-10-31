import unittest
from unittest.mock import Mock, patch
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFontDatabase
from PyQt5.QtWidgets import QApplication, QWidget
from PyQt5.QtTest import QTest
from megaoke.ui.playback_controls import PlaybackControls


class TestPlaybackControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/segoeui.ttf')

    def setUp(self):
        self.host = QWidget()
        self.host.resize(1280,720)
        self.controls = PlaybackControls(self.host)
        self.controls.position()
        self.host.show()
        self.app.processEvents()
        self.addCleanup(self.host.close)
        self.addCleanup(self.controls.panel.close)

    def test_search_settings_are_accessible_icon_buttons(self):
        for button,signal,name in ((self.controls.search,self.controls.search_requested,'Search'),
                                   (self.controls.settings,self.controls.settings_requested,'Settings')):
            callback=Mock()
            signal.connect(callback)
            QTest.mouseClick(button,Qt.LeftButton)
            callback.assert_called_once()
            self.assertFalse(button.icon().isNull())
            self.assertEqual(button.accessibleName(),name)
            self.assertTrue(button.toolTip())
        self.assertFalse(hasattr(self.controls,'skip'))
        self.assertIs(self.controls.pause.parentWidget(), self.controls.panel)
        self.assertFalse(hasattr(self.controls, 'stop'))
        self.assertIs(self.controls.next.parentWidget(), self.controls.panel)

    def test_up_next_opens_separate_window_and_toggles_closed(self):
        self.controls.set_queue([('12345','Song One','Artist One'),('67890','Song Two','Artist Two')])
        QTest.mouseClick(self.controls.queue,Qt.LeftButton)
        self.assertTrue(self.controls.panel.isVisible())
        self.assertTrue(self.controls.panel.isWindow())
        self.assertFalse(self.controls.panel.isModal())
        self.assertIn('Song One',self.controls.songs.item(0).text())
        self.assertIn('Artist Two',self.controls.songs.item(1).text())
        self.assertEqual(self.controls.queue.text(),'Up next (2)')
        QTest.mouseClick(self.controls.queue,Qt.LeftButton)
        self.assertFalse(self.controls.panel.isVisible())

    def test_escape_closes_upcoming_window(self):
        QTest.mouseClick(self.controls.queue,Qt.LeftButton)
        QTest.keyClick(self.controls.panel,Qt.Key_Escape)
        self.assertFalse(self.controls.panel.isVisible())

    def test_queue_window_reused_and_titles_refresh(self):
        window=self.controls.panel
        for _ in range(3):
            self.controls._toggle_queue()
            self.controls.panel.close()
        self.controls.set_queue([('42','New title','Artist')])
        self.assertIs(self.controls.panel,window)
        self.assertEqual(self.controls.songs.count(),1)
        self.assertIn('New title',self.controls.songs.item(0).text())
        self.controls.grab().save('.pir_tmp/mouse_controls_preview.png')

    def test_empty_queue_has_helpful_message(self):
        self.controls.set_queue([])
        self.assertIn('No upcoming songs',self.controls.songs.item(0).text())
        self.assertTrue(self.controls.settings.isEnabled())

    def test_arrow_reorder_preserves_selection_and_underlines_new_next(self):
        from megaoke.karaoke.queue import QueueManager
        queue = QueueManager()
        entries = [queue.add(code) for code in ('1', '2', '1')]
        def refresh():
            self.controls.set_queue([(entry.code, 'Song '+entry.code, '') for entry in queue.entries()],
                                    [entry.slot_id for entry in queue.entries()])
        def reorder(order):
            self.assertTrue(queue.reorder(order))
            refresh()
        self.controls.queue_reordered.connect(reorder)
        refresh()
        self.controls._toggle_queue()
        self.controls.songs.setCurrentRow(2)
        QTest.mouseClick(self.controls.move_up, Qt.LeftButton)
        self.assertEqual([entry.slot_id for entry in queue.entries()], [entries[0].slot_id, entries[2].slot_id, entries[1].slot_id])
        self.assertEqual(self.controls.songs.currentItem().data(Qt.UserRole), entries[2].slot_id)
        QTest.mouseClick(self.controls.move_up, Qt.LeftButton)
        self.assertIs(queue.entries()[0], entries[2])
        self.assertTrue(self.controls.songs.item(0).font().underline())
        self.assertFalse(self.controls.songs.item(1).font().underline())
        self.assertFalse(self.controls.move_up.isEnabled())
        removed = Mock()
        self.controls.remove_requested.connect(removed)
        QTest.mouseClick(self.controls.remove, Qt.LeftButton)
        removed.assert_called_once_with(entries[2].slot_id)

    def test_drag_order_waits_for_drop_to_finish_and_ignores_stale_snapshot(self):
        from PyQt5.QtCore import QModelIndex
        self.controls.set_queue([('1', 'One', ''), ('2', 'Two', '')], [11, 22])
        moved = self.controls.songs.model().moveRows(QModelIndex(), 0, 1, QModelIndex(), 2)
        self.assertTrue(moved)
        callback = Mock()
        self.controls.queue_reordered.connect(callback)
        self.controls._queue_dropped()
        callback.assert_not_called()
        self.app.processEvents()
        callback.assert_called_once_with([22, 11])
        callback.reset_mock()
        self.controls._queue_dropped()
        self.controls.set_queue([('2', 'Two', '')], [22])
        self.app.processEvents()
        callback.assert_not_called()

    def test_added_notice_shows_title_without_blocking_input_and_expires(self):
        self.controls.notify_song_added('Song Title', 'Artist')
        self.assertTrue(self.controls.notice.isVisible())
        self.assertIn('Song Title', self.controls.notice.accessibleName())
        self.assertTrue(self.controls.notice.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.controls.notice_timer.start(1)
        QTest.qWait(20)
        self.assertFalse(self.controls.notice.isVisible())

    def test_added_notice_stays_above_panels_and_clear_of_navigation(self):
        for width, height in ((854, 480), (1280, 720), (1920, 1080)):
            self.host.resize(width, height)
            self.controls.notify_song_added('Hymn For The Weekend', 'Coldplay')
            self.assertLess(self.controls.notice.geometry().bottom(), height*.10)
            self.assertFalse(self.controls.notice.geometry().intersects(self.controls.geometry()))

    def test_delete_key_targets_only_selected_reservation(self):
        self.controls.set_queue([('1', 'Same Song', ''), ('1', 'Same Song', '')], [10, 20])
        callback = Mock()
        self.controls.remove_requested.connect(callback)
        self.controls._toggle_queue()
        self.controls.songs.setCurrentRow(1)
        self.controls.panel.activateWindow()
        self.controls.songs.setFocus()
        self.app.processEvents()
        QTest.keyClick(self.controls.songs, Qt.Key_Delete)
        callback.assert_called_once_with(20)

    def test_two_buttons_pause_and_single_click_skip(self):
        pause, next_song = Mock(),Mock()
        self.controls.pause_requested.connect(pause)
        self.controls.next_requested.connect(next_song)
        self.controls._toggle_queue()
        self.controls.set_playback(True,False)
        QTest.mouseClick(self.controls.pause,Qt.LeftButton)
        pause.assert_called_once()
        QTest.mouseClick(self.controls.next,Qt.LeftButton)
        next_song.assert_called_once()
        self.assertEqual(self.controls.next.text(),'Skip')
        self.assertFalse(hasattr(self.controls, 'stop'))
        # Another click during the transition must not consume another song.
        QTest.mouseClick(self.controls.next,Qt.LeftButton)
        next_song.assert_called_once()
        self.controls.set_playback(True,True)
        self.assertEqual(self.controls.pause.text(),'Play')

    def test_final_seconds_disable_skip_but_keep_pause_available(self):
        self.controls.set_playback(True, False, skip_allowed=False)
        self.assertFalse(self.controls.next.isEnabled())
        self.assertTrue(self.controls.pause.isEnabled())
        self.assertIn('10 seconds', self.controls.next.toolTip())

    def test_readable_selection_and_translucent_surface(self):
        from PyQt5.QtGui import QPalette, QColor
        self.controls.set_queue([('35518','Mama Mia','Abba')])
        self.controls._toggle_queue()
        self.controls.songs.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(self.controls.songs.palette().color(QPalette.HighlightedText),QColor('#ffffff'))
        self.assertTrue(self.controls.panel.testAttribute(Qt.WA_TranslucentBackground))
        self.controls.set_playback(True,False)
        image = self.controls.panel.grab().toImage()
        self.assertLess(image.pixelColor(5,150).alpha(),255)
        image.save('.pir_tmp/up_next_preview.png')
        # Composite over a bright test background to inspect actual visibility.
        from PyQt5.QtGui import QImage, QPainter, QLinearGradient
        from PyQt5.QtCore import QRectF
        preview = QImage(image.size(),QImage.Format_ARGB32)
        preview.fill(QColor('#2c8a46'))
        painter = QPainter(preview)
        for x in range(0,image.width(),80):
            painter.fillRect(QRectF(x,0,40,image.height()),QColor('#75b83b'))
        painter.drawImage(0,0,image)
        painter.end()
        preview.save('.pir_tmp/up_next_transparency_preview.png')


class TestPlaybackWindowTransitions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from types import SimpleNamespace
        from PyQt5.QtCore import pyqtSignal
        from megaoke.ui.setup_screen import install_setup_screen
        from megaoke.app import KaraokeApp

        class MockPainter(QWidget):
            setup_requested = pyqtSignal()
            def __init__(self):
                super().__init__()
                self.show_lyrics = False
                self.ui_state = 'IDLE'
                self.search_active = False
                self.idle_mode = 'SELECT'
                self.overlay_renderer = SimpleNamespace(hide_touch_popup=Mock())

        self.win = QWidget()
        self.win.settings = {}
        self.win.search_active = False
        self.win._fkeys_locked = lambda: False
        self.win._on_voucher_screen = lambda: False
        self.win._ask_setup_password = lambda: True
        self.win.apply_settings = Mock()
        self.win.save_config = Mock()

        self.painter = MockPainter()
        self.win.painter = self.painter
        self.win.overlay_container = QWidget(self.win)
        self.controls = PlaybackControls(self.win.overlay_container)
        self.win.mouse_controls = self.controls

        self.win._mouse_open_search = lambda: KaraokeApp._mouse_open_search(self.win)
        self.win._mouse_open_settings = lambda: KaraokeApp._mouse_open_settings(self.win)
        self.win._mouse_open_queue = lambda: KaraokeApp._mouse_open_queue(self.win)
        self.win.toggle_search = lambda: KaraokeApp.toggle_search(self.win)
        self.win.sync_search_ui = Mock()
        self.win.update_search_results = Mock()
        self.win.idle_cycle_timer = SimpleNamespace(stop=Mock(), start=Mock())

        self.controls.search_requested.connect(self.win._mouse_open_search)
        self.controls.settings_requested.connect(self.win._mouse_open_settings)
        self.controls.queue_opening.connect(self.win._mouse_open_queue)

        self.win.setup_screen = install_setup_screen(self.painter, self.win)
        self.app.installEventFilter(self.win)
        self.addCleanup(self.app.removeEventFilter, self.win)
        self.win.show()
        self.app.processEvents()

        self.addCleanup(self.win.close)
        self.addCleanup(self.controls.panel.close)

    def test_settings_to_search_and_up_next_without_esc(self):
        # Open setup
        self.win.setup_screen.show()
        self.assertTrue(self.win.setup_screen.is_visible())

        # Click Search directly from settings
        QTest.mouseClick(self.controls.search, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(self.win.setup_screen.is_visible())

        self.assertTrue(self.win.search_active)

        # Click Settings directly from search
        QTest.mouseClick(self.controls.settings, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(self.win.search_active)
        self.assertTrue(self.win.setup_screen.is_visible())

        # Click Up next directly from settings
        QTest.mouseClick(self.controls.queue, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(self.win.setup_screen.is_visible())
        self.assertTrue(self.controls.panel.isVisible())

        # Click Search directly from Up next
        QTest.mouseClick(self.controls.search, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(self.controls.panel.isVisible())
        self.assertTrue(self.win.search_active)

        # Click Up next directly from search
        QTest.mouseClick(self.controls.queue, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(self.win.search_active)
        self.assertTrue(self.controls.panel.isVisible())

        # Click Settings directly from Up next
        QTest.mouseClick(self.controls.settings, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(self.controls.panel.isVisible())
        self.assertTrue(self.win.setup_screen.is_visible())

        # Click Settings directly from settings toggles it closed
        QTest.mouseClick(self.controls.settings, Qt.LeftButton)
        self.app.processEvents()
        self.assertFalse(self.win.setup_screen.is_visible())

    def test_switching_keeps_settings_draft_without_applying(self):
        self.win.setup_screen.load_settings({'music_box_enabled': False})
        self.win.setup_screen.show()
        self.win.setup_screen._draft['music_box_enabled'] = True
        QTest.mouseClick(self.controls.search, Qt.LeftButton)
        self.win.apply_settings.assert_not_called()
        QTest.mouseClick(self.controls.settings, Qt.LeftButton)
        self.assertTrue(self.win.setup_screen._draft['music_box_enabled'])

    def test_native_window_clicks_switch_out_of_settings(self):
        # A real mouse enters Qt through QWindow, before reaching QPushButton.
        self.win.resize(1280, 720)
        self.win.overlay_container.setGeometry(self.win.rect())
        self.controls.position()
        self.controls.show()
        self.app.processEvents()
        for button, target in ((self.controls.search, 'search'), (self.controls.queue, 'queue')):
            self.win.search_active = False
            self.controls.panel.hide()
            self.win.setup_screen.show()
            position = button.mapTo(self.win, button.rect().center())
            QTest.mouseClick(self.win.windowHandle(), Qt.LeftButton, pos=position)
            self.app.processEvents()
            self.assertFalse(self.win.setup_screen.is_visible(), target)
            self.assertTrue(self.win.search_active if target == 'search' else self.controls.panel.isVisible())

    def test_escape_closes_settings_through_native_window(self):
        self.win.setup_screen.load_settings({})
        self.win.setup_screen.show()
        self.win.activateWindow()
        self.win.setFocus()
        self.app.processEvents()
        QTest.keyClick(self.win.windowHandle(), Qt.Key_Escape)
        self.app.processEvents()
        self.assertFalse(self.win.setup_screen.is_visible())
