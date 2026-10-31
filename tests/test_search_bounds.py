"""Playback search must never paint below its fixed lower boundary."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from PyQt5.QtCore import Qt, QRectF
from PyQt5.QtGui import QFont, QImage, QPainter, QColor
from PyQt5.QtWidgets import QApplication
from megaoke.ui.overlays import OverlayRenderer


class TestSearchBounds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def render(self, height, playing, popup, count=10, scale=1.0):
        backend = Mock()
        # Deliberately overdraw to verify the boundary clips all search layers.
        backend.paint_search.side_effect = lambda p, *args: p.fillRect(
            QRectF(0, 0, 800, height), QColor("red"))
        def draw_popup(p, w, h, song):
            p.fillRect(QRectF(0, 0, w, h), QColor("blue"))
            return {"RES": QRectF(0, h - 30, 100, 30)}
        backend.paint_touch_popup.side_effect = draw_popup
        pr = SimpleNamespace(
            show_lyrics=playing, search_mode="IDLE_LARGE", overlay_scale=scale,
            search_data={"results": [None] * count}, search_font_row=QFont(),
            search_head_font_large=QFont(), search_footer_font_large=QFont(),
        )
        renderer = SimpleNamespace(
            pr=pr, _renderer=lambda: backend, _default=backend,
            _touch_popup_active=popup, _touch_popup_song={"title": "Song"},
        )
        image = QImage(800, height, QImage.Format_ARGB32)
        image.fill(Qt.white)
        painter = QPainter(image)
        try:
            OverlayRenderer.paint_search(renderer, painter, 800.0, float(height))
        finally:
            painter.end()
        return image, renderer, backend

    def test_playback_boundary_independent_of_result_count_and_scale(self):
        for height in (240, 480, 1080):
            for count, scale in ((0, 0.5), (10, 1.0), (1000, 2.0)):
                image, renderer, backend = self.render(height, True, False, count, scale)
                self.assertEqual(image.pixelColor(400, int(height * .62) + 2), QColor("white"))
                self.assertEqual(backend.paint_search.call_args.args[4], "PLAYING_SMALL")

    def test_popup_and_click_targets_stay_above_boundary(self):
        for height in (240, 480, 1080):
            image, renderer, _ = self.render(height, True, True)
            self.assertEqual(image.pixelColor(400, int(height * .62) + 2), QColor("white"))
            for rect in renderer._touch_btn_rects.values():
                self.assertLessEqual(rect.bottom(), height * .62 + .001)

    def test_idle_keeps_full_size_search(self):
        image, _, backend = self.render(480, False, False)
        self.assertEqual(image.pixelColor(400, 470), QColor("red"))
        self.assertEqual(backend.paint_search.call_args.args[4], "IDLE_LARGE")

    def test_skip_countdown_draws_only_at_top(self):
        from megaoke.ui.painter import VanbascoPainter
        image = QImage(800, 480, QImage.Format_ARGB32)
        image.fill(Qt.white)
        painter = QPainter(image)
        try:
            VanbascoPainter.draw_skip_hold_indicator(
                SimpleNamespace(skip_hold_remaining=2.0), painter, 800.0, 480.0)
        finally:
            painter.end()
        self.assertNotEqual(image.pixelColor(400, 25), QColor("white"))
        self.assertEqual(image.pixelColor(400, 300), QColor("white"))
