"""Queue feedback and editing preserve playback and the visible song numbers."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from PyQt5.QtCore import Qt, QRectF
from PyQt5.QtGui import QImage, QPainter, QFontDatabase
from PyQt5.QtWidgets import QApplication
from megaoke.app import KaraokeApp
from megaoke.karaoke.queue import QueueManager
from megaoke.ui.painter import VanbascoPainter


class TestQueueFeedback(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        for name in ('segoeui.ttf', 'arial.ttf', 'arialbd.ttf'):
            QFontDatabase.addApplicationFont('C:/Windows/Fonts/' + name)

    def test_pause_does_not_change_pixels_in_queue_number_band(self):
        for style in ('Default', 'Legacy'):
            for scale in (.8, 1, 1.6):
                with self.subTest(style=style, scale=scale):
                    host = VanbascoPainter()
                    self.addCleanup(host.close)
                    host.overlay_ui_style = style
                    host.overlay_scale = scale
                    host.show_reservation_queue = True
                    host.pause_mode = True
                    host.set_queue(['293', '269'], 2)
                    image = QImage(1280, 720, QImage.Format_ARGB32)
                    image.fill(Qt.black)
                    brush = QPainter(image)
                    try:
                        host.draw_persistent_overlays(brush, 1280, 720)
                        boundary = int(host._reservation_row_bottom_y)
                        numbers = image.copy(0, 0, 1280, boundary)
                        host.draw_pause_indicator(brush, 1280, 720)
                    finally:
                        brush.end()
                    self.assertEqual(image.copy(0, 0, 1280, boundary), numbers)
                    self.assertGreater(host._pause_indicator_rect.top(), boundary)
                    if style == 'Legacy' and scale == 1:
                        image.save('.pir_tmp/queue_pause_preview.png')

    def make_reservation_app(self):
        queue = QueueManager()
        return SimpleNamespace(
            current_song_code_playing='active', song_queue=queue,
            _coin_can_reserve=lambda: True, _queue_entry_ids=lambda: set(),
            find_song_by_code=lambda code: {'code': '293', 'name': 'Song Title', 'artistName': 'Artist', 'type': 'midi'},
            _tag_new_queue_entry=Mock(), update_queue_ui=Mock(), broadcast_remote_state=Mock(),
            log_to_status=Mock(), _ticket_log_suffix=lambda: '', mouse_controls=Mock(),
            current_song_code_input='', playback_song_code_input='')

    def test_successful_reservations_show_the_song_title(self):
        for method in (KaraokeApp.reserve_song, KaraokeApp.reserve_song_first):
            app = self.make_reservation_app()
            method(app, '293')
            self.assertEqual(app.song_queue.codes(), ['293'])
            self.assertIn('Song Title', app.mouse_controls.notify_song_added.call_args.args)

    def test_failed_reservation_does_not_show_added_message(self):
        app = self.make_reservation_app()
        app.find_song_by_code = lambda _: None
        KaraokeApp.reserve_song(app, '999')
        self.assertTrue(app.song_queue.is_empty())
        app.mouse_controls.notify_song_added.assert_not_called()

    def test_reorder_preserves_selected_reservation_and_rejects_stale_drop(self):
        queue = QueueManager()
        one, two = queue.add('100'), queue.add('200')
        app = SimpleNamespace(song_queue=queue, queue_selection_index=1,
                              update_queue_ui=Mock(), broadcast_remote_state=Mock())
        KaraokeApp._reorder_upcoming_songs(app, [two.slot_id, one.slot_id])
        self.assertEqual(app.queue_selection_index, 0)
        app.broadcast_remote_state.assert_called_once()
        queue.pop_next()
        KaraokeApp._reorder_upcoming_songs(app, [two.slot_id, one.slot_id])
        self.assertEqual(queue.codes(), ['100'])
        app.broadcast_remote_state.assert_called_once()

    def test_remove_selected_duplicate_leaves_the_other_reservation(self):
        queue = QueueManager()
        first, second = queue.add('100'), queue.add('100')
        app = SimpleNamespace(song_queue=queue, queue_selection_index=-1,
                              log_to_status=Mock(), find_song_by_code=lambda _: {'name': 'Same Song'},
                              queue_selection_timer=Mock(), update_queue_ui=Mock(), broadcast_remote_state=Mock())
        app.cancel_selected_reservation = lambda: KaraokeApp.cancel_selected_reservation(app)
        KaraokeApp._remove_upcoming_song(app, second.slot_id)
        self.assertEqual(queue.entries(), [first])
        self.assertIs(queue.entries()[0], first)
        app.broadcast_remote_state.assert_called_once_with()
