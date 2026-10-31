"""
ui_overlays.py — MegaOke Next-Gen Overlay Rendering Module
============================================================
Provides two rendering backends for all in-screen overlays:

  • OverlayStyle.DEFAULT  — New "Neon Glass" design (glassmorphic cards,
                            geometric SVG-style icons, gradient accents).
                            Matches the New Songs / Ranking UI language.

  • OverlayStyle.LEGACY   — Original flat-pill design (existing behaviour,
                            identical to what was previously in ui_painter.py).

Both backends are accessed through a single public entry point:

    from megaoke.ui.overlays import OverlayRenderer

    # In VanbascoPainter.__init__ (or wherever painter lives):
    self.overlay_renderer = OverlayRenderer(painter_ref=self)

    # Trigger any overlay (replaces trigger_overlay):
    self.overlay_renderer.trigger("VOLUME", value=72, min_v=0, max_v=100)
    self.overlay_renderer.trigger("KEY",    value=-3, min_v=-8, max_v=8)
    self.overlay_renderer.trigger("TEMPO",  value=2,  min_v=-8, max_v=8)
    self.overlay_renderer.trigger("BGV",    value="Beach Summer")
    self.overlay_renderer.trigger("LINK",   value="SMART LINK ON")
    ...

    # Paint (called from paintEvent after all other layers):
    self.overlay_renderer.paint(painter, w, h)

    # Search overlay (replaces draw_search_overlay):
    self.overlay_renderer.paint_search(painter, w, h)

Settings bridge
---------------
The painter's `settings` dict (or individual attributes) is read at paint
time so hot-reload from SettingsDialog works without restarting:

    self.settings['overlay_ui_style'] = 'Default'   # or 'Legacy'

The SettingsDialog should persist 'overlay_ui_style' just like it does for
'newsong_ui_style'.  See the Settings hook section at the bottom of this file.
"""

from __future__ import annotations
import math
import random
from enum import Enum
from typing import TYPE_CHECKING

from PyQt5.QtCore import Qt, QRectF, QPointF, QTimer, QSizeF
from PyQt5.QtGui import (
    QPainter, QColor, QLinearGradient, QRadialGradient,
    QPen, QBrush, QFont, QFontMetrics, QPainterPath,
    QConicalGradient,
)

if TYPE_CHECKING:
    from megaoke.ui.painter import VanbascoPainter


# ─────────────────────────────────────────────────────────────────────────────
# Public constants
# ─────────────────────────────────────────────────────────────────────────────

def search_window_start(sd: dict, n_results: int, rows_vis: int) -> int:
    """
    Sliding-window start index for the search list.

    The highlight bar travels down the visible rows and the list only scrolls
    once the bar reaches the top / bottom row (instead of pinning the bar to
    the middle row). The start is remembered in sd['start'] so the painter,
    the Legacy renderer and touch hit-testing all agree on the same window.
    """
    if n_results <= rows_vis:
        start = 0
    else:
        sel   = sd.get("selection", 0)
        start = sd.get("start", 0)
        if sel < start:
            start = sel
        elif sel >= start + rows_vis:
            start = sel - rows_vis + 1
        start = max(0, min(start, n_results - rows_vis))
    sd["start"] = start
    return start


class OverlayStyle(str, Enum):
    DEFAULT = "Default"
    LEGACY  = "Legacy"


# ─────────────────────────────────────────────────────────────────────────────
# Geometry helpers
# ─────────────────────────────────────────────────────────────────────────────

def _is_text_only_bg(ov_type: str) -> bool:
    """Returns True for all background/camera overlay types that should render
    as text-only (no progress bar).  Covers both BGV folder types and the
    solid-colour, image, and camera variants triggered by F7 cycling."""
    return ("BGV" in ov_type or "BG" in ov_type or
            "CAM" in ov_type or ov_type.startswith("📷"))


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _pct(value: float, min_v: float, max_v: float) -> float:
    """Normalise value to [0, 1]."""
    rng = max_v - min_v
    if rng == 0:
        return 0.0
    return _clamp((value - min_v) / rng, 0.0, 1.0)


# ─────────────────────────────────────────────────────────────────────────────
# Colour palette  (shared between Default renderer draw helpers)
# ─────────────────────────────────────────────────────────────────────────────

_C = {
    # Glass panel
    "glass_fill":     QColor(12,  14,  22, 210),
    "glass_border":   QColor(255, 255, 255, 28),
    "glass_shine":    QColor(255, 255, 255, 18),

    # Accent pair — cyan / violet
    "accent_a":       QColor(  0, 212, 210, 255),   # cyan
    "accent_b":       QColor(139,  92, 246, 255),   # violet

    # Per-overlay accent colours
    "vol_lo":         QColor(  6, 214, 160, 255),   # teal-green
    "vol_hi":         QColor(255,  82,  82, 255),   # red
    "key_nat":        QColor( 34, 211, 238, 255),   # sky-blue (natural = 0)
    "key_sharp":      QColor(250, 204,  21, 255),   # amber (positive)
    "key_flat":       QColor(139,  92, 246, 255),   # violet (negative)
    "tempo_slow":     QColor( 96, 165, 250, 255),   # blue
    "tempo_fast":     QColor(248, 113, 113, 255),   # red
    "tempo_nat":      QColor( 52, 211, 153, 255),   # emerald
    "melody_fill":    QColor( 52, 211, 153, 255),   # emerald
    "bgv_accent":     QColor(251, 146,  60, 255),   # orange
    "link_on":        QColor( 16, 185, 129, 255),   # emerald
    "link_off":       QColor(239,  68,  68, 255),   # red
    "mode_accent":    QColor(167, 139, 250, 255),   # lavender
    "mp3vol_accent":  QColor(251, 191,  36, 255),   # gold

    # Text
    "text_primary":   QColor(240, 240, 255, 255),
    "text_secondary": QColor(160, 165, 200, 255),
    "text_dim":       QColor(100, 105, 140, 200),
    "dot_inactive":   QColor( 40,  45,  70, 255),
    "dot_ghost":      QColor( 60,  65,  90, 200),

    # Icon strokes
    "icon_stroke":    QColor(200, 205, 255, 210),
}


# ─────────────────────────────────────────────────────────────────────────────
# SVG-style icon painter  (vector geometry, no emoji, no image files)
# ─────────────────────────────────────────────────────────────────────────────

class _IconPainter:
    """
    Draws crisp, vector-geometric icons via QPainterPath.
    All icons are normalised to a 1×1 square; the caller supplies a QRectF.
    """

    @staticmethod
    def _prep(p: QPainter, rect: QRectF, color: QColor, stroke: float = 2.0,
              fill: QColor | None = None) -> tuple:
        cx = rect.center().x()
        cy = rect.center().y()
        r  = min(rect.width(), rect.height()) / 2.0
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        pen = QPen(color, stroke, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        if fill:
            p.setBrush(QBrush(fill))
        else:
            p.setBrush(Qt.NoBrush)
        return cx, cy, r

    # ── Volume (speaker + waves) ────────────────────────────────────────────
    @staticmethod
    def volume(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=1.8)
        # Body
        bw = r * 0.45
        bh = r * 0.55
        bx = cx - r * 0.55
        by = cy - bh / 2
        body = QRectF(bx, by, bw, bh)
        p.fillRect(body, color)
        # Cone
        cone = QPainterPath()
        cone.moveTo(bx + bw, cy - bh / 2)
        cone.lineTo(bx + bw + r * 0.45, cy - r * 0.72)
        cone.lineTo(bx + bw + r * 0.45, cy + r * 0.72)
        cone.lineTo(bx + bw, cy + bh / 2)
        cone.closeSubpath()
        p.fillPath(cone, color)
        # Wave arcs
        p.setBrush(Qt.NoBrush)
        wave_pen = QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap)
        p.setPen(wave_pen)
        for arc_r in (r * 0.62, r * 0.90):
            arc_rect = QRectF(cx + r * 0.12 - arc_r, cy - arc_r, arc_r * 2, arc_r * 2)
            p.drawArc(arc_rect, -50 * 16, 100 * 16)
        p.restore()

    # ── Key / Musical Note ──────────────────────────────────────────────────
    @staticmethod
    def musical_key(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=1.8)
        # Stem
        stem = QPainterPath()
        stem.moveTo(cx + r * 0.1, cy + r * 0.85)
        stem.lineTo(cx + r * 0.1, cy - r * 0.60)
        p.drawPath(stem)
        # Note head
        note_rx = r * 0.38
        note_ry = r * 0.26
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(cx - r * 0.18, cy + r * 0.65), note_rx, note_ry)
        # Flag
        flag = QPainterPath()
        flag.moveTo(cx + r * 0.1, cy - r * 0.60)
        flag.cubicTo(cx + r * 0.7, cy - r * 0.15,
                     cx + r * 0.7, cy + r * 0.18,
                     cx + r * 0.1, cy + r * 0.22)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(flag)
        # Sharp symbol (two pairs of lines forming # on left)
        sharp_x = cx - r * 0.72
        for dy in (-r * 0.12, r * 0.12):
            p.drawLine(QPointF(sharp_x - r * 0.14, cy + dy),
                       QPointF(sharp_x + r * 0.14, cy + dy))
        for dx in (-r * 0.07, r * 0.07):
            p.drawLine(QPointF(sharp_x + dx, cy - r * 0.22),
                       QPointF(sharp_x + dx, cy + r * 0.22))
        p.restore()

    # ── Tempo (metronome pendulum) ──────────────────────────────────────────
    @staticmethod
    def tempo(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=1.8)
        # Trapezoid body
        body = QPainterPath()
        top_w = r * 0.60
        bot_w = r * 0.90
        top_y = cy - r * 0.80
        bot_y = cy + r * 0.82
        body.moveTo(cx - top_w / 2, top_y)
        body.lineTo(cx + top_w / 2, top_y)
        body.lineTo(cx + bot_w / 2, bot_y)
        body.lineTo(cx - bot_w / 2, bot_y)
        body.closeSubpath()
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawPath(body)
        # Pendulum (angled 20° right)
        angle_rad = math.radians(20)
        px_end = cx + r * 0.5 * math.sin(angle_rad)
        py_end = cy - r * 0.5 * math.cos(angle_rad)
        p.drawLine(QPointF(cx, cy + r * 0.55), QPointF(px_end, py_end))
        # Bob
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(px_end, py_end), r * 0.12, r * 0.12)
        # Center dot
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(color, 1.6))
        p.drawEllipse(QPointF(cx, cy + r * 0.55), r * 0.07, r * 0.07)
        p.restore()

    # ── Melody / Music notes (double eighth) ───────────────────────────────
    @staticmethod
    def melody(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=1.8)
        # Two note heads + stems + beam
        note_ry = r * 0.22
        note_rx = r * 0.32
        # Left note head
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        lx = cx - r * 0.38
        p.drawEllipse(QPointF(lx, cy + r * 0.58), note_rx, note_ry)
        # Right note head
        rx2 = cx + r * 0.28
        p.drawEllipse(QPointF(rx2, cy + r * 0.40), note_rx, note_ry)
        # Stems
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(lx + note_rx, cy + r * 0.58),
                   QPointF(lx + note_rx, cy - r * 0.56))
        p.drawLine(QPointF(rx2 + note_rx, cy + r * 0.40),
                   QPointF(rx2 + note_rx, cy - r * 0.56))
        # Beam
        p.drawLine(QPointF(lx + note_rx, cy - r * 0.56),
                   QPointF(rx2 + note_rx, cy - r * 0.56))
        p.restore()

    # ── BGV / Video camera ─────────────────────────────────────────────────
    @staticmethod
    def bgv(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=1.8)
        # Camera body
        bw, bh = r * 1.10, r * 0.72
        bx = cx - bw * 0.58
        by = cy - bh / 2
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawRoundedRect(QRectF(bx, by, bw, bh), r * 0.10, r * 0.10)
        # Lens
        lens_cx = cx - r * 0.08
        p.drawEllipse(QPointF(lens_cx, cy), r * 0.32, r * 0.32)
        p.drawEllipse(QPointF(lens_cx, cy), r * 0.18, r * 0.18)
        # Viewfinder notch
        vf = QPainterPath()
        vf.moveTo(bx + bw, cy - r * 0.26)
        vf.lineTo(bx + bw + r * 0.30, cy - r * 0.46)
        vf.lineTo(bx + bw + r * 0.30, cy + r * 0.46)
        vf.lineTo(bx + bw, cy + r * 0.26)
        p.drawPath(vf)
        p.restore()

    # ── Smart Link / WiFi ──────────────────────────────────────────────────
    @staticmethod
    def smart_link(p: QPainter, rect: QRectF, color: QColor, active: bool = True):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=1.8)
        base_y = cy + r * 0.55
        # Dot
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(cx, base_y), r * 0.10, r * 0.10)
        # Arcs (3 arcs, dimmed if inactive)
        p.setBrush(Qt.NoBrush)
        for i, arc_r in enumerate((r * 0.34, r * 0.58, r * 0.82)):
            arc_alpha = 255 if active else (80 - i * 20)
            arc_color = QColor(color.red(), color.green(), color.blue(),
                               max(0, arc_alpha))
            p.setPen(QPen(arc_color, 1.8, Qt.SolidLine, Qt.RoundCap))
            arc_rect = QRectF(cx - arc_r, base_y - arc_r, arc_r * 2, arc_r * 2)
            p.drawArc(arc_rect, 30 * 16, 120 * 16)
        p.restore()

    # ── Mode / Repeat ──────────────────────────────────────────────────────
    @staticmethod
    def mode(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=1.8)
        # Two looping arrows forming a circle
        for flip in (1, -1):
            arc = QPainterPath()
            arc.arcMoveTo(cx - r * 0.58, cy - r * 0.58, r * 1.16, r * 1.16,
                          90 + flip * 15)
            arc.arcTo(cx - r * 0.58, cy - r * 0.58, r * 1.16, r * 1.16,
                      90 + flip * 15, flip * 155)
            p.setPen(QPen(color, 1.9, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(arc)
            # Arrowhead
            tip = arc.currentPosition()
            arrow = QPainterPath()
            arrow.moveTo(tip)
            angle = math.radians(180 + flip * 50)
            arrow.lineTo(tip.x() + math.cos(angle - 0.4) * r * 0.22,
                         tip.y() + math.sin(angle - 0.4) * r * 0.22)
            arrow.moveTo(tip)
            arrow.lineTo(tip.x() + math.cos(angle + 0.4) * r * 0.22,
                         tip.y() + math.sin(angle + 0.4) * r * 0.22)
            p.drawPath(arrow)
        p.restore()

    # ── Audio / Headphones ─────────────────────────────────────────────────
    @staticmethod
    def audio(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=1.9)
        # Arc band
        p.setBrush(Qt.NoBrush)
        band_rect = QRectF(cx - r * 0.72, cy - r * 0.62, r * 1.44, r * 1.44)
        p.drawArc(band_rect, 0, 180 * 16)
        # Left cup
        p.drawRoundedRect(QRectF(cx - r * 0.82, cy + r * 0.08, r * 0.30, r * 0.48),
                          r * 0.08, r * 0.08)
        # Right cup
        p.drawRoundedRect(QRectF(cx + r * 0.52, cy + r * 0.08, r * 0.30, r * 0.48),
                          r * 0.08, r * 0.08)
        p.restore()

    # ── Search / Magnifier ─────────────────────────────────────────────────
    @staticmethod
    def search(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=2.0)
        lens_cx = cx - r * 0.10
        lens_cy = cy - r * 0.10
        lens_r  = r * 0.52
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QPointF(lens_cx, lens_cy), lens_r, lens_r)
        # Handle
        hx1 = lens_cx + lens_r * math.cos(math.radians(135))
        hy1 = lens_cy + lens_r * math.sin(math.radians(135))
        p.drawLine(QPointF(hx1, hy1),
                   QPointF(hx1 + r * 0.45, hy1 + r * 0.45))
        p.restore()

    # ── MP3 Volume / Audio wave bars ───────────────────────────────────────
    @staticmethod
    def mp3_vol(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=2.0)
        # 5 equalizer bars, varying heights
        bar_w = r * 0.24
        heights = (r * 0.55, r * 0.90, r * 0.65, r * 1.0, r * 0.45)
        total_w = bar_w * len(heights) + r * 0.12 * (len(heights) - 1)
        start_x = cx - total_w / 2
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        for i, bh in enumerate(heights):
            bx = start_x + i * (bar_w + r * 0.12)
            p.drawRoundedRect(QRectF(bx, cy - bh / 2, bar_w, bh), bar_w * 0.3, bar_w * 0.3)
        p.restore()

    # ── Generic fallback ───────────────────────────────────────────────────
    @staticmethod
    def generic_dot(p: QPainter, rect: QRectF, color: QColor):
        cx, cy, r = _IconPainter._prep(p, rect, color, stroke=1.8)
        p.setBrush(color)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(cx, cy), r * 0.55, r * 0.55)
        p.restore()


# ─────────────────────────────────────────────────────────────────────────────
# Default renderer  — "Neon Glass" style
# ─────────────────────────────────────────────────────────────────────────────

class _DefaultRenderer:
    """
    Renders all overlays (status + search) in the new "Neon Glass" style.
    """

    # Sizes (logical px, before overlay_scale)
    _CARD_H   = 72.0
    _CARD_W   = 680.0   # max width; clipped to screen * 0.72
    _ICON_SZ  = 52.0
    _PAD      = 20.0
    _RADIUS   = 16.0
    _DOT_D    = 16.0    # indicator dot diameter
    _DOT_GAP  =  5.0

    def __init__(self, painter_ref: "VanbascoPainter"):
        self.pr = painter_ref   # back-reference to painter for settings / scale
        # Pill hit-rects in screen coords, refreshed each paint_search call
        self._pill_rects: dict = {}   # key: 'genre'|'search_type'|'sub_genre' -> QRectF

    # ── Public: paint a status overlay card ─────────────────────────────────
    def paint_status(self, p: QPainter, w: float, h: float,
                     ov_type: str, ov_value, ov_min: float, ov_max: float):
        """Render one status overlay card."""
        scale = getattr(self.pr, "overlay_scale", 1.0)

        card_w = min(self._CARD_W, w * 0.72)
        card_h = self._CARD_H
        # Position near top of screen, horizontally centered
        card_x = (w - card_w * scale) / 2
        card_y = h * 0.06

        p.save()
        p.translate(card_x + card_w * scale / 2, card_y + card_h * scale / 2)
        p.scale(scale, scale)
        p.translate(-card_w / 2, -card_h / 2)

        self._draw_glass_card(p, 0, 0, card_w, card_h, ov_type)
        icon_rect = QRectF(self._PAD, (card_h - self._ICON_SZ) / 2,
                           self._ICON_SZ, self._ICON_SZ)
        self._draw_icon(p, ov_type, icon_rect, ov_value)
        self._draw_label(p, ov_type, card_h, card_w, icon_rect)
        self._draw_value_area(p, ov_type, ov_value, ov_min, ov_max, card_w, card_h)
        p.restore()

    # ── Public: paint search overlay ────────────────────────────────────────
    def paint_search(self, p: QPainter, w: float, h: float, search_data: dict,
                     search_mode: str, fonts: dict, overlay_scale: float):
        """Full search panel — adapts to IDLE_LARGE vs PLAYING (compact)."""
        is_compact = (search_mode != "IDLE_LARGE")
        margin_x = 46.0
        scale = overlay_scale

        box_w   = (w - margin_x * 2) / scale
        box_h   = ((h * 0.46) / scale) if is_compact else ((h - h * 0.12 - h * 0.04) / scale)
        box_w   = max(320.0, box_w)

        start_y = h * 0.10

        p.save()
        p.translate(margin_x, start_y)
        p.scale(scale, scale)

        self._draw_search_panel(p, box_w, box_h, search_data, is_compact, fonts)
        p.restore()

        # Convert pill logical rects to screen coords for hit-testing
        self._pill_rects = {}
        for key, lr in getattr(self, '_last_pill_logical_rects', {}).items():
            sx = margin_x + lr.x() * scale
            sy = start_y  + lr.y() * scale
            sw = lr.width()  * scale
            sh = lr.height() * scale
            from PyQt5.QtCore import QRectF as _RF
            self._pill_rects[key] = _RF(sx, sy, sw, sh)

    # ── Glass card background ────────────────────────────────────────────────
    def _draw_glass_card(self, p: QPainter, x: float, y: float,
                         w: float, h: float, ov_type: str):
        r = self._RADIUS
        rect = QRectF(x, y, w, h)

        # Main fill
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QBrush(_C["glass_fill"]))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(rect, r, r)

        # Top specular shine strip
        shine_h = h * 0.30
        shine_grad = QLinearGradient(x, y, x, y + shine_h)
        shine_grad.setColorAt(0.0, _C["glass_shine"])
        shine_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(QBrush(shine_grad))
        clip = QPainterPath()
        clip.addRoundedRect(rect, r, r)
        p.setClipPath(clip)
        p.drawRect(QRectF(x, y, w, shine_h))
        p.setClipping(False)

        # Border
        accent = self._accent_for_type(ov_type)
        border_grad = QLinearGradient(x, y, x + w, y)
        border_grad.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        border_grad.setColorAt(0.25, QColor(accent.red(), accent.green(), accent.blue(), 140))
        border_grad.setColorAt(0.75, QColor(255, 255, 255, 60))
        border_grad.setColorAt(1.0, QColor(accent.red(), accent.green(), accent.blue(), 0))
        p.setPen(QPen(QBrush(border_grad), 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.7, 0.7, -0.7, -0.7), r, r)
        p.restore()

    # ── Icon dispatch ────────────────────────────────────────────────────────
    def _draw_icon(self, p: QPainter, ov_type: str, rect: QRectF, value):
        accent = self._accent_for_type(ov_type)

        if ov_type == "VOLUME":
            _IconPainter.volume(p, rect, accent)
        elif ov_type == "KEY":
            _IconPainter.musical_key(p, rect, accent)
        elif ov_type == "TEMPO":
            _IconPainter.tempo(p, rect, accent)
        elif ov_type in ("MELODY", "MP3 VOL"):
            _IconPainter.melody(p, rect, accent)
        elif "BGV" in ov_type:
            _IconPainter.bgv(p, rect, accent)
        elif _is_text_only_bg(ov_type):
            # Solid Color / Image / Camera BG types — reuse bgv icon
            _IconPainter.bgv(p, rect, accent)
        elif ov_type == "LINK":
            is_on = "ON" in str(value).upper()
            _IconPainter.smart_link(p, rect, accent, active=is_on)
        elif ov_type == "MPX":
            _IconPainter.audio(p, rect, accent)
        elif ov_type == "MODE":
            _IconPainter.mode(p, rect, accent)
        else:
            _IconPainter.generic_dot(p, rect, accent)

    # ── Label (type name, left side) ────────────────────────────────────────
    def _draw_label(self, p: QPainter, ov_type: str, card_h: float, card_w: float, icon_rect: QRectF):
        label_map = {
            "VOLUME":  "VOLUME",
            "KEY":     "KEY / PITCH",
            "TEMPO":   "TEMPO",
            "MELODY":  "MELODY",
            "MP3 VOL": "VOCAL VOL",
            "MPX":     "AUDIO MODE",
            "MODE":    "MODE",
            "LINK":    "SMART LINK",
        }
        # BGV / camera / background overlay types — all show "BGV" as the label
        if _is_text_only_bg(ov_type):
            text = "BGV"
        else:
            text = label_map.get(ov_type, ov_type)

        font = QFont("Arial", 18, QFont.Bold)
        font.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
        p.save()
        p.setFont(font)
        p.setPen(_C["text_secondary"])
        label_x = icon_rect.right() + self._PAD * 0.8
        label_w = card_w * 0.30   # fixed width column for label
        # Full card height — label is vertically centred in the card
        label_rect = QRectF(label_x, 0, label_w, card_h)
        p.drawText(label_rect, Qt.AlignVCenter | Qt.AlignLeft, text)
        p.restore()

    # ── Value area (right 60% of card) ──────────────────────────────────────
    def _draw_value_area(self, p: QPainter, ov_type: str,
                         value, min_v: float, max_v: float,
                         card_w: float, card_h: float):
        # Layout: icon | label (30%) | value area (remaining right portion)
        label_x    = self._PAD + self._ICON_SZ + self._PAD * 0.8
        label_w    = card_w * 0.30
        area_x     = label_x + label_w + self._PAD * 0.5
        area_w     = card_w - area_x - self._PAD
        bar_y      = card_h / 2   # bar centered vertically in card

        # Reserve fixed space for the badge so bar fill never overlaps it
        _BADGE_W = 64.0
        bar_w    = area_w - _BADGE_W
        badge_x  = area_x + bar_w + 6

        # TEXT-ONLY overlays
        if ov_type in ("MPX", "MODE", "LINK") or _is_text_only_bg(ov_type):
            self._draw_text_value(p, str(value), area_x, bar_y,
                                  area_w, card_h, ov_type)
            return

        # KEY (stepped ±8 with centre-zero visual)
        if ov_type == "KEY":
            self._draw_stepped_bar(p, int(value), -8, 8,
                                   area_x, bar_y, bar_w, "key")
            self._draw_numeric_badge(p, int(value), badge_x, bar_y, ov_type)
            return

        # TEMPO (stepped ±8)
        if ov_type == "TEMPO":
            self._draw_stepped_bar(p, int(value), -8, 8,
                                   area_x, bar_y, bar_w, "tempo")
            self._draw_numeric_badge(p, int(value), badge_x, bar_y, ov_type)
            return

        # MELODY (0-8 levels, green fill)
        if ov_type == "MELODY":
            self._draw_level_bar(p, int(value), 8,
                                 area_x, bar_y, bar_w,
                                 _C["melody_fill"])
            self._draw_numeric_badge(p, int(value), badge_x, bar_y, ov_type)
            return

        # VOLUME / MP3 VOL (0-100 percent bar)
        try:
            val_f = float(value)
        except Exception:
            val_f = float(min_v)
        pct = _pct(val_f, min_v, max_v)
        self._draw_smooth_bar(p, pct, area_x, bar_y, bar_w, ov_type)
        self._draw_pct_badge(p, pct, badge_x, bar_y)

    # ── Sub-helpers: bar renderers ───────────────────────────────────────────

    def _draw_smooth_bar(self, p: QPainter, pct: float,
                         x: float, y: float, w: float, ov_type: str):
        """Smooth gradient progress bar."""
        h = self._DOT_D * 1.4   # thicker bar for bigger card
        y -= h / 2
        r = h / 2

        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        # Track
        p.setBrush(QBrush(_C["dot_inactive"]))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(x, y, w, h), r, r)
        # Fill
        fill_w = max(r * 2, w * pct)
        if ov_type == "VOLUME":
            grad = QLinearGradient(x, y, x + fill_w, y)
            grad.setColorAt(0.0, _C["vol_lo"])
            grad.setColorAt(0.7, QColor(255, 200, 0, 255))
            grad.setColorAt(1.0, _C["vol_hi"])
        elif ov_type == "MP3 VOL":
            grad = QLinearGradient(x, y, x + fill_w, y)
            grad.setColorAt(0.0, _C["accent_a"])
            grad.setColorAt(1.0, _C["mp3vol_accent"])
        else:
            grad = QLinearGradient(x, y, x + fill_w, y)
            grad.setColorAt(0.0, _C["accent_a"])
            grad.setColorAt(1.0, _C["accent_b"])

        p.setBrush(QBrush(grad))
        p.drawRoundedRect(QRectF(x, y, fill_w, h), r, r)
        # Thumb glow — centred exactly on the right tip of the filled bar
        thumb_tip_x = x + fill_w - r   # centre of the rounded right cap
        thumb_tip_y = y + r            # vertical centre of the bar
        glow_r      = r * 3.5          # radial spread
        thumb_glow  = QRadialGradient(thumb_tip_x, thumb_tip_y, glow_r)
        accent = self._accent_for_type(ov_type)
        thumb_glow.setColorAt(0.0, QColor(accent.red(), accent.green(), accent.blue(), 110))
        thumb_glow.setColorAt(0.4, QColor(accent.red(), accent.green(), accent.blue(),  45))
        thumb_glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(QBrush(thumb_glow))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(thumb_tip_x - glow_r, thumb_tip_y - glow_r,
                             glow_r * 2,            glow_r * 2))
        p.restore()

    def _draw_stepped_bar(self, p: QPainter, value: int,
                          min_v: int, max_v: int,
                          x: float, y: float, w: float, kind: str):
        """Dot-strip bar for KEY and TEMPO — small fixed-size dots."""
        steps    = max_v - min_v + 1   # 17 for ±8
        # Use a small fixed dot size so KEY/TEMPO look like mini indicators
        d_s      = min(14.0, (w - (steps - 1) * 3.0) / steps)
        d_s      = max(8.0, d_s)
        gap_s    = 3.0
        slot_w   = d_s + gap_s
        seg_h    = self._CARD_H * 0.55   # match melody bar height
        zero_idx = -min_v               # index of the zero step

        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)

        for i in range(steps):
            step_val = min_v + i
            dx = x + i * slot_w

            if i == zero_idx:
                col = (_C["tempo_nat"] if kind == "tempo" else _C["key_nat"]) \
                      if value == 0 else _C["dot_ghost"]
            elif step_val == value:
                if kind == "key":
                    col = _C["key_sharp"] if value > 0 else _C["key_flat"]
                else:
                    col = _C["tempo_fast"] if value > 0 else _C["tempo_slow"]
            else:
                col = _C["dot_inactive"]

            p.setBrush(QBrush(col))
            p.drawRoundedRect(QRectF(dx, y - seg_h / 2, d_s, seg_h), 3.0, 3.0)

        p.restore()

    def _draw_level_bar(self, p: QPainter, value: int, steps: int,
                        x: float, y: float, w: float, color: QColor):
        """Level bar (e.g. Melody) — large squares filling available width."""
        gap_s  = 5.0              # fixed gap between squares
        slot_w = (w - gap_s * (steps - 1)) / steps
        d_s    = slot_w          # full slot width (no extra gap ratio)
        seg_h  = self._CARD_H * 0.55    # same height as stepped bar

        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)

        for i in range(steps):
            dx = x + i * (d_s + gap_s)
            lit = i < value
            base_col = color if lit else _C["dot_inactive"]
            if lit:
                hue_shift = int(i * 8)
                brighter = QColor(base_col)
                h, s, v, a = brighter.getHsv()
                brighter.setHsv(_clamp(h + hue_shift, 0, 359), s, v, a)
                base_col = brighter
            p.setBrush(QBrush(base_col))
            p.drawRoundedRect(QRectF(dx, y - seg_h / 2, d_s, seg_h), 3.0, 3.0)

        p.restore()

    def _draw_text_value(self, p: QPainter, text: str,
                         x: float, y: float, w: float, card_h: float,
                         ov_type: str):
        """Text display for non-scalar overlays."""
        accent = self._accent_for_type(ov_type)
        font = QFont("Arial", 20, QFont.Bold)
        fm = QFontMetrics(font)
        text_w = fm.horizontalAdvance(text)

        # Pill background
        pill_h = card_h * 0.58
        pill_w = min(w, text_w + 52.0)
        pill_x = x
        pill_y = card_h / 2 - pill_h / 2

        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        pill_bg = QColor(accent.red(), accent.green(), accent.blue(), 40)
        p.setBrush(QBrush(pill_bg))
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 120), 1.2))
        p.drawRoundedRect(QRectF(pill_x, pill_y, pill_w, pill_h),
                          pill_h / 2, pill_h / 2)

        # Text
        p.setFont(font)
        p.setPen(accent)
        fm2 = QFontMetrics(font)
        text_display = fm2.elidedText(text, Qt.ElideRight, int(pill_w - 24))
        p.drawText(QRectF(pill_x, pill_y, pill_w, pill_h),
                   Qt.AlignCenter, text_display)
        p.restore()

    def _draw_numeric_badge(self, p: QPainter, value: int,
                            x: float, y: float, ov_type: str):
        """Small numeric badge (e.g. +3 / -2 for KEY/TEMPO, plain for MELODY)."""
        accent = self._accent_for_type(ov_type)
        if ov_type in ("KEY", "TEMPO"):
            prefix = "+" if value > 0 else ""
        else:
            prefix = ""
        text = f"{prefix}{value}"
        font = QFont("Arial", 18, QFont.Bold)
        fm = QFontMetrics(font)
        tw = fm.horizontalAdvance(text)
        bw = max(44.0, tw + 14.0)
        bh = 32.0
        by = y - bh / 2

        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 50))
        p.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 130), 1.1))
        p.drawRoundedRect(QRectF(x, by, bw, bh), bh / 2, bh / 2)
        p.setFont(font)
        p.setPen(accent)
        p.drawText(QRectF(x, by, bw, bh), Qt.AlignCenter, text)
        p.restore()

    def _draw_pct_badge(self, p: QPainter, pct: float, x: float, y: float):
        text = f"{int(pct * 100)}%"
        font = QFont("Arial", 17, QFont.Bold)
        p.save()
        p.setFont(font)
        p.setPen(_C["text_primary"])   # bright white — always readable
        fm = QFontMetrics(font)
        bh = 30.0
        bw = max(56.0, float(fm.horizontalAdvance(text)) + 14)
        p.drawText(QRectF(x, y - bh / 2, bw, bh), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.restore()

    # ── Accent colour per overlay type ──────────────────────────────────────
    @staticmethod
    def _accent_for_type(ov_type: str) -> QColor:
        mapping = {
            "VOLUME":  _C["vol_lo"],
            "KEY":     _C["key_nat"],
            "TEMPO":   _C["tempo_nat"],
            "MELODY":  _C["melody_fill"],
            "MP3 VOL": _C["mp3vol_accent"],
            "MPX":     _C["accent_a"],
            "MODE":    _C["mode_accent"],
            "LINK":    _C["link_on"],
        }
        if "BGV" in ov_type:
            return _C["bgv_accent"]
        if _is_text_only_bg(ov_type):
            return _C["bgv_accent"]
        if "LINK" in ov_type:
            return _C["link_on"]
        return mapping.get(ov_type, _C["accent_a"])

    # ── Search panel (new style) ─────────────────────────────────────────────
    def _draw_search_panel(self, p: QPainter, box_w: float, box_h: float,
                           sd: dict, is_compact: bool, fonts: dict):
        r = 12.0 if is_compact else 16.0
        pad = 14.0 if is_compact else 22.0
        row_font = fonts.get("row", QFont("Arial", 22, QFont.Bold))
        head_font = fonts.get("head", QFont("Arial", 22, QFont.Bold))
        footer_font = fonts.get("footer", QFont("Arial", 11, QFont.Bold))

        # Panel glass background
        panel_bg = QColor(10, 12, 20, 225)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QBrush(panel_bg))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(0, 0, box_w, box_h), r, r)

        # Top accent stripe
        stripe_h = 3.0
        stripe_grad = QLinearGradient(0, 0, box_w, 0)
        stripe_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        stripe_grad.setColorAt(0.2, _C["accent_b"])
        stripe_grad.setColorAt(0.5, _C["accent_a"])
        stripe_grad.setColorAt(0.8, _C["accent_b"])
        stripe_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        clip_path = QPainterPath()
        clip_path.addRoundedRect(QRectF(0, 0, box_w, box_h), r, r)
        p.setClipPath(clip_path)
        p.setBrush(QBrush(stripe_grad))
        p.drawRect(QRectF(0, 0, box_w, stripe_h))
        p.setClipping(False)

        # Border
        border_grad = QLinearGradient(0, 0, box_w, 0)
        border_grad.setColorAt(0.0, QColor(139, 92, 246, 0))
        border_grad.setColorAt(0.3, QColor(139, 92, 246, 90))
        border_grad.setColorAt(0.7, QColor(0, 212, 210, 80))
        border_grad.setColorAt(1.0, QColor(0, 212, 210, 0))
        p.setPen(QPen(QBrush(border_grad), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(0.75, 0.75, box_w - 1.5, box_h - 1.5), r, r)
        p.restore()

        # ── Header ───────────────────────────────────────────────────────────
        elem_h = 52.0 if not is_compact else 38.0
        header_h = elem_h + pad * 2 if not is_compact else elem_h + pad

        # Search icon + label
        icon_sz = 44.0 if not is_compact else 30.0
        icon_rect = QRectF(pad, (header_h - icon_sz) / 2, icon_sz, icon_sz)
        _IconPainter.search(p, icon_rect, _C["accent_a"])

        label_x = pad + icon_sz + 12.0
        label_w = 150.0 if not is_compact else 100.0

        p.save()
        lbl_font = QFont("Arial", 22, QFont.Bold) if not is_compact else QFont("Arial", 15, QFont.Bold)
        lbl_font.setLetterSpacing(QFont.AbsoluteSpacing, 1.2 if not is_compact else 0.5)
        p.setFont(lbl_font)
        p.setPen(_C["text_primary"])
        p.drawText(QRectF(label_x, 0, label_w, header_h),
                   Qt.AlignVCenter | Qt.AlignLeft, "Search")
        p.restore()

        # Input box
        right_edge = box_w - pad
        input_w = max(130.0, box_w * 0.34)
        input_x = right_edge - input_w
        input_rect = QRectF(input_x, (header_h - elem_h) / 2, input_w, elem_h)

        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        # Input bg — glassy
        p.setBrush(QColor(255, 255, 255, 16))
        p.setPen(QPen(QColor(255, 255, 255, 50), 1.2))
        p.drawRoundedRect(input_rect, 8, 8)
        # Cursor text
        p.setFont(head_font)
        p.setPen(_C["text_primary"])
        cursor_text = sd.get("input", "") + "|"
        p.drawText(input_rect.adjusted(10, 0, -10, 0),
                   Qt.AlignVCenter | Qt.AlignLeft, cursor_text)
        p.restore()

        # Filter pills — layout matches Legacy: [ALL(genre)] [TITLE(type)] [Full Song(sub_genre)]
        # Pills fill the space between the "SEARCH" label and the input box.
        spacing    = 10.0
        pills_start = label_x + label_w + 8.0
        pills_end   = input_x - spacing
        avail_pills = pills_end - pills_start

        pill_font = QFont("Arial", 19, QFont.Bold) if not is_compact else QFont("Arial", 15, QFont.Bold)
        pill_h = elem_h * 1.02          # slightly taller than elem_h for presence
        pill_y = (header_h - pill_h) / 2

        if avail_pills > 80:
            # Divide evenly into 3 pills with gaps; genre(ALL) gets any leftover
            n_gaps   = 2
            each_w   = (avail_pills - spacing * n_gaps) / 3.0
            genre_w  = each_w + (avail_pills - spacing * n_gaps - each_w * 3)  # absorb rounding
            type_w   = each_w
            fs_w     = each_w

            genre_x  = pills_start
            type_x   = genre_x + genre_w + spacing
            fs_x     = type_x  + type_w  + spacing

            genre_rect_l = QRectF(genre_x, pill_y, genre_w, pill_h)
            type_rect_l  = QRectF(type_x,  pill_y, type_w,  pill_h)
            fs_rect_l    = QRectF(fs_x,    pill_y, fs_w,    pill_h)

            # Store logical rects for screen-coord conversion in paint_search
            self._last_pill_logical_rects = {
                'genre':       genre_rect_l,
                'search_type': type_rect_l,
                'sub_genre':   fs_rect_l,
            }

            # Genre pill (ALL) — blue
            self._draw_filter_pill(p, genre_rect_l,
                                   sd.get("genre", "ALL"),
                                   QColor("#0D47A1"), QColor("#90CAF9"), pill_font)
            # Type pill (TITLE) — red
            self._draw_filter_pill(p, type_rect_l,
                                   sd.get("search_type", "TITLE"),
                                   QColor("#B71C1C"), QColor("#EF9A9A"), pill_font)
            # Sub-genre pill (Full Song) — green
            self._draw_filter_pill(p, fs_rect_l,
                                   sd.get("sub_genre", "Full Song"),
                                   QColor("#1B5E20"), QColor("#A5D6A7"), pill_font)
        else:
            self._last_pill_logical_rects = {}

        # ── Divider ───────────────────────────────────────────────────────────
        div_y = header_h + 2.0
        div_grad = QLinearGradient(0, div_y, box_w, div_y)
        div_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        div_grad.setColorAt(0.2, _C["accent_b"])
        div_grad.setColorAt(0.5, _C["accent_a"])
        div_grad.setColorAt(0.8, _C["accent_b"])
        div_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.save()
        p.setPen(QPen(QBrush(div_grad), 1.5))
        p.drawLine(QPointF(0, div_y), QPointF(box_w, div_y))
        p.restore()

        # ── Results list ─────────────────────────────────────────────────────
        footer_h = 62.0 if not is_compact else 52.0
        rows_vis  = 10 if not is_compact else 5
        list_y    = div_y + 4.0
        list_h    = box_h - list_y - footer_h - 6.0
        row_h     = list_h / rows_vis

        results = sd.get("results", [])
        sel_idx = sd.get("selection", 0)
        total   = sd.get("total", len(results))

        start_idx = search_window_start(sd, len(results), rows_vis)

        visible = results[start_idx: start_idx + rows_vis]

        p.save()
        clip_list = QPainterPath()
        clip_list.addRect(QRectF(0, list_y, box_w, list_h))
        p.setClipPath(clip_list)

        fm_row = QFontMetrics(row_font)
        col_code_w   = max(80.0,  box_w * 0.11)
        col_badge_w  = 52.0
        col_badge_gap = 8.0
        col_artist_w = max(120.0, box_w * 0.34)
        col_title_w  = max(60.0,  box_w - col_code_w - col_badge_w -
                           col_badge_gap - col_artist_w - pad * 2)

        for i, item in enumerate(visible):
            cur_idx = start_idx + i
            ry = list_y + i * row_h
            is_sel = (cur_idx == sel_idx)

            if is_sel:
                # Selected row — rich glassmorphic red highlight
                sel_rect = QRectF(pad / 2, ry + 1, box_w - pad, row_h - 2)

                # Layer 1: Deep dark base
                p.setBrush(QColor(60, 0, 0, 200))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(sel_rect, 6, 6)

                # Layer 2: Red gradient fill
                sel_bg_grad = QLinearGradient(0, ry, box_w, ry)
                sel_bg_grad.setColorAt(0.0, QColor( 34,  80, 180,  50))
                sel_bg_grad.setColorAt(0.3, QColor(190,  30,  30, 210))
                sel_bg_grad.setColorAt(0.7, QColor(160,  20,  20, 200))
                sel_bg_grad.setColorAt(1.0, QColor( 90,   8,   8, 185))
                p.setBrush(QBrush(sel_bg_grad))
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(sel_rect, 6, 6)

                # Clip all glass layers to the pill shape
                sel_clip = QPainterPath()
                sel_clip.addRoundedRect(sel_rect, 6, 6)
                p.save()
                p.setClipPath(sel_clip)

                # Layer 3: Top shine stripe (strong glass highlight)
                shine_grad = QLinearGradient(0, ry + 1, 0, ry + row_h * 0.48)
                shine_grad.setColorAt(0.0,  QColor(255, 255, 255, 75))
                shine_grad.setColorAt(0.4,  QColor(255, 200, 200, 30))
                shine_grad.setColorAt(1.0,  QColor(255, 255, 255,  0))
                p.setBrush(QBrush(shine_grad))
                p.setPen(Qt.NoPen)
                p.drawRect(QRectF(sel_rect.left(), sel_rect.top(),
                                  sel_rect.width(), sel_rect.height() * 0.48))

                # Layer 4: Bottom faint reflection
                refl_grad = QLinearGradient(0, ry + row_h * 0.72, 0, ry + row_h)
                refl_grad.setColorAt(0.0, QColor(255, 255, 255,  0))
                refl_grad.setColorAt(1.0, QColor(255, 120, 120, 22))
                p.setBrush(QBrush(refl_grad))
                p.setPen(Qt.NoPen)
                p.drawRect(QRectF(sel_rect.left(), sel_rect.top() + sel_rect.height() * 0.72,
                                  sel_rect.width(), sel_rect.height() * 0.28))

                # Layer 5: Inner top shadow (darkens very top edge so shine pops)
                inner_shad = QLinearGradient(0, ry + 1, 0, ry + 5)
                inner_shad.setColorAt(0.0, QColor(0, 0, 0, 50))
                inner_shad.setColorAt(1.0, QColor(0, 0, 0,  0))
                p.setBrush(QBrush(inner_shad))
                p.setPen(Qt.NoPen)
                p.drawRect(QRectF(sel_rect.left(), sel_rect.top(), sel_rect.width(), 5))

                p.setClipping(False)
                p.restore()

                # Layer 6: Outer rim — gradient border (top bright, sides/bottom fade)
                p.save()
                p.setRenderHint(QPainter.Antialiasing)
                rim_top = QLinearGradient(sel_rect.left(), sel_rect.top(),
                                          sel_rect.right(), sel_rect.top())
                rim_top.setColorAt(0.0, QColor(255, 255, 255,   0))
                rim_top.setColorAt(0.2, QColor(255, 180, 180, 110))
                rim_top.setColorAt(0.5, QColor(255, 255, 255,  90))
                rim_top.setColorAt(0.8, QColor(255, 120, 120,  90))
                rim_top.setColorAt(1.0, QColor(255, 255, 255,   0))
                p.setPen(QPen(QBrush(rim_top), 1.3))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(sel_rect.adjusted(0.65, 0.65, -0.65, -0.65), 6, 6)
                p.restore()

                # Left accent bar
                p.setBrush(_C["accent_a"])
                p.setPen(Qt.NoPen)
                p.drawRoundedRect(QRectF(0, ry + 3, 4, row_h - 6), 2, 2)
            elif i % 2 == 1:
                p.fillRect(QRectF(0, ry, box_w, row_h), QColor(255, 255, 255, 9))

            text_y = ry + row_h / 2 + fm_row.ascent() / 2 - 2

            str_code   = str(item[0]) if len(item) > 0 else ""
            str_title  = str(item[1]) if len(item) > 1 else ""
            str_artist = str(item[2]) if len(item) > 2 else ""
            s_type     = str(item[3]).lower() if len(item) > 3 else "midi"

            x_code   = pad
            x_badge  = x_code + col_code_w
            x_title  = x_badge + col_badge_w + col_badge_gap
            x_artist = box_w - col_artist_w - pad

            elided_title  = fm_row.elidedText(str_title,  Qt.ElideRight, int(col_title_w))
            elided_artist = fm_row.elidedText(str_artist, Qt.ElideRight, int(col_artist_w))

            # Type badge
            badge_colors = {
                "user_mtv": (QColor("#F59E0B"), "MTV", QColor("#1C1917")),
                "user_mp3": (QColor("#10B981"), "MP3", QColor("white")),
                "mp3":      (QColor("#EF4444"), "MP3", QColor("white")),
                "mtv":      (QColor("#F97316"), "MTV", QColor("white")),
            }
            badge_col, badge_txt, badge_txt_col = badge_colors.get(
                s_type, (QColor("#06B6D4"), "MIDI", QColor("white")))

            badge_h_sz = row_h * 0.48
            badge_y    = ry + (row_h - badge_h_sz) / 2
            badge_rect = QRectF(x_badge, badge_y, col_badge_w, badge_h_sz)
            badge_r    = badge_h_sz / 2

            p.save()
            p.setRenderHint(QPainter.Antialiasing)

            # Badge glass clip
            badge_clip = QPainterPath()
            badge_clip.addRoundedRect(badge_rect, badge_r, badge_r)

            # Layer 1: Dark base
            p.setBrush(QColor(
                max(0, badge_col.red()   - 50),
                max(0, badge_col.green() - 50),
                max(0, badge_col.blue()  - 50), 220))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(badge_rect, badge_r, badge_r)

            # Layer 2: Colour gradient fill
            badge_fill = QLinearGradient(badge_rect.left(), badge_rect.top(),
                                         badge_rect.left(), badge_rect.bottom())
            badge_fill.setColorAt(0.0, QColor(
                min(255, badge_col.red()   + 60),
                min(255, badge_col.green() + 60),
                min(255, badge_col.blue()  + 60), 255))
            badge_fill.setColorAt(0.5, QColor(badge_col.red(), badge_col.green(), badge_col.blue(), 255))
            badge_fill.setColorAt(1.0, QColor(
                max(0, badge_col.red()   - 25),
                max(0, badge_col.green() - 25),
                max(0, badge_col.blue()  - 25), 255))
            p.setBrush(QBrush(badge_fill))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(badge_rect, badge_r, badge_r)

            # Layer 3: Top shine (clipped)
            p.setClipPath(badge_clip)
            badge_shine = QLinearGradient(badge_rect.left(), badge_rect.top(),
                                          badge_rect.left(), badge_rect.top() + badge_h_sz * 0.44)
            badge_shine.setColorAt(0.0, QColor(255, 255, 255, 100))
            badge_shine.setColorAt(0.5, QColor(255, 255, 255,  40))
            badge_shine.setColorAt(1.0, QColor(255, 255, 255,   0))
            p.setBrush(QBrush(badge_shine))
            p.setPen(Qt.NoPen)
            p.drawRect(QRectF(badge_rect.left(), badge_rect.top(),
                              badge_rect.width(), badge_h_sz * 0.44))

            # Layer 4: Bottom faint reflection
            badge_refl = QLinearGradient(badge_rect.left(), badge_rect.bottom() - badge_h_sz * 0.25,
                                         badge_rect.left(), badge_rect.bottom())
            badge_refl.setColorAt(0.0, QColor(255, 255, 255,  0))
            badge_refl.setColorAt(1.0, QColor(255, 255, 255, 22))
            p.setBrush(QBrush(badge_refl))
            p.setPen(Qt.NoPen)
            p.drawRect(QRectF(badge_rect.left(), badge_rect.bottom() - badge_h_sz * 0.25,
                              badge_rect.width(), badge_h_sz * 0.25))
            p.setClipping(False)

            # Layer 5: Border glow
            p.setPen(QPen(QColor(
                min(255, badge_col.red()   + 80),
                min(255, badge_col.green() + 80),
                min(255, badge_col.blue()  + 80), 200), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(badge_rect.adjusted(0.6, 0.6, -0.6, -0.6), badge_r, badge_r)

            # Text with shadow
            badge_font = QFont(row_font)
            badge_font.setPointSizeF(max(7.0, row_font.pointSizeF() * 0.52))
            p.setFont(badge_font)
            p.setPen(QColor(0, 0, 0, 90))
            p.drawText(badge_rect.translated(0, 1), Qt.AlignCenter, badge_txt)
            p.setPen(badge_txt_col)
            p.drawText(badge_rect, Qt.AlignCenter, badge_txt)
            p.restore()

            # Row text colours
            p.setFont(row_font)
            if is_sel:
                col_code_c   = QColor("white")
                col_title_c  = QColor("white")
                col_artist_c = QColor("white")
            else:
                col_code_c   = QColor("#FCD34D")  # amber
                col_title_c  = _C["text_primary"]
                col_artist_c = QColor("#6EE7B7")  # emerald

            p.setPen(col_code_c)
            p.drawText(QPointF(x_code, text_y), str_code)
            p.setPen(col_title_c)
            p.drawText(QPointF(x_title, text_y), elided_title)
            p.setPen(col_artist_c)
            p.drawText(QPointF(x_artist, text_y), elided_artist)

        p.restore()

        # ── Footer ───────────────────────────────────────────────────────────
        footer_y = box_h - footer_h

        # ── Unified footer glass pill ──────────────────────────────────────────
        fp_margin = 5.0
        fp_h   = footer_h - fp_margin * 2
        fp_y   = footer_y + fp_margin
        fp_x   = pad
        fp_w   = box_w - pad * 2
        fp_r   = fp_h / 2

        fp_clip = QPainterPath()
        fp_clip.addRoundedRect(QRectF(fp_x, fp_y, fp_w, fp_h), fp_r, fp_r)

        p.save()
        p.setRenderHint(QPainter.Antialiasing)

        # Layer 1: Dark glass base
        p.setBrush(QColor(18, 20, 35, 210))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(fp_x, fp_y, fp_w, fp_h), fp_r, fp_r)

        # Layer 2: Subtle cyan→violet horizontal gradient tint
        fp_fill = QLinearGradient(fp_x, fp_y, fp_x + fp_w, fp_y)
        fp_fill.setColorAt(0.0,  QColor(  0, 180, 210,  18))
        fp_fill.setColorAt(0.5,  QColor( 80,  60, 160,  22))
        fp_fill.setColorAt(1.0,  QColor(  0, 180, 210,  18))
        p.setBrush(QBrush(fp_fill))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(fp_x, fp_y, fp_w, fp_h), fp_r, fp_r)

        # Layer 3: Top shine (clipped)
        p.setClipPath(fp_clip)
        fp_shine = QLinearGradient(fp_x, fp_y, fp_x, fp_y + fp_h * 0.45)
        fp_shine.setColorAt(0.0, QColor(255, 255, 255, 55))
        fp_shine.setColorAt(1.0, QColor(255, 255, 255,  0))
        p.setBrush(QBrush(fp_shine))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(fp_x, fp_y, fp_w, fp_h * 0.45))
        p.setClipping(False)

        # Layer 4: Border — cyan/violet gradient
        fp_border = QLinearGradient(fp_x, fp_y, fp_x + fp_w, fp_y)
        fp_border.setColorAt(0.0,  QColor(  0, 212, 210,   0))
        fp_border.setColorAt(0.2,  QColor(  0, 212, 210,  80))
        fp_border.setColorAt(0.5,  QColor(139,  92, 246,  90))
        fp_border.setColorAt(0.8,  QColor(  0, 212, 210,  80))
        fp_border.setColorAt(1.0,  QColor(  0, 212, 210,   0))
        p.setPen(QPen(QBrush(fp_border), 1.2))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(fp_x + 0.6, fp_y + 0.6, fp_w - 1.2, fp_h - 1.2), fp_r, fp_r)
        p.restore()

        # ── Layout constants ─────────────────────────────────────────────────
        # Two-row layout inside pill: [chip row] then [label row]
        # chip_h + label_h + gap + top/bottom padding = fp_h
        inner_pad_v = 5.0                          # top & bottom padding inside pill
        row_gap     = 2.0                          # gap between chip bottom and label top
        key_font    = QFont("Arial", 11 if not is_compact else 9,  QFont.Bold)
        desc_font   = QFont("Arial",  9 if not is_compact else 7)
        k_fm_ref    = QFontMetrics(key_font)
        d_fm_ref    = QFontMetrics(desc_font)
        k_h         = k_fm_ref.height() + (8 if not is_compact else 6)   # chip height
        d_h         = d_fm_ref.height()                                   # label height
        total_rows  = k_h + row_gap + d_h
        rows_top    = fp_y + (fp_h - total_rows) / 2                      # vertically centred
        chip_y      = rows_top
        label_y     = rows_top + k_h + row_gap

        # ── Count badge (left side) ──────────────────────────────────────────
        count_str   = f"{sel_idx + 1} / {total}"
        count_font  = QFont("Arial", 13 if not is_compact else 11, QFont.Bold)
        count_fm    = QFontMetrics(count_font)
        count_w     = count_fm.horizontalAdvance(count_str) + 28.0
        count_h     = fp_h - inner_pad_v * 2
        count_x     = fp_x + 8.0
        count_cy    = fp_y + inner_pad_v

        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        cnt_grad = QLinearGradient(count_x, count_cy, count_x, count_cy + count_h)
        cnt_grad.setColorAt(0.0, QColor( 0, 180, 200, 55))
        cnt_grad.setColorAt(1.0, QColor( 0, 100, 140, 30))
        p.setBrush(QBrush(cnt_grad))
        p.setPen(QPen(QColor(0, 212, 210, 70), 1.0))
        p.drawRoundedRect(QRectF(count_x, count_cy, count_w, count_h),
                          count_h / 2, count_h / 2)
        p.setFont(count_font)
        p.setPen(_C["accent_a"])
        p.drawText(QRectF(count_x, count_cy, count_w, count_h), Qt.AlignCenter, count_str)
        p.restore()

        # ── Keyboard hints ───────────────────────────────────────────────────
        hints = [
            ("F5", "Country"), ("F6", "Type"), ("←→", "Genre"),
            ("F8", "Play"), ("ENTER", "Reserve"), ("F1", "Exit"),
        ]
        hint_area_x = fp_x + 8.0 + count_w + 8.0
        hint_area_w = fp_w - (hint_area_x - fp_x) - 8.0
        hint_col_w  = hint_area_w / max(len(hints), 1)

        for i, (key_txt, desc_txt) in enumerate(hints):
            hx  = hint_area_x + i * hint_col_w
            hcx = hx + hint_col_w / 2

            # Register a touch target for the "Exit" hint column (whole
            # column, chip + label, so it's comfortably tappable — mirrors
            # the F1 key shortcut). Reuses the same logical-rect ->
            # screen-rect pipeline already used for the filter pills, so
            # no separate hit-testing plumbing or layout change is needed.
            if desc_txt == "Exit":
                self._last_pill_logical_rects['exit'] = QRectF(hx, chip_y, hint_col_w, fp_h - (chip_y - fp_y))

            # Chip width based on actual text
            k_fm  = QFontMetrics(key_font)
            k_w   = k_fm.horizontalAdvance(key_txt) + (16 if not is_compact else 12)
            k_x   = hcx - k_w / 2
            k_r   = k_h / 2

            p.save()
            p.setRenderHint(QPainter.Antialiasing)

            # Chip clip
            k_clip = QPainterPath()
            k_clip.addRoundedRect(QRectF(k_x, chip_y, k_w, k_h), k_r, k_r)

            # Chip base
            p.setBrush(QColor(255, 255, 255, 25))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(k_x, chip_y, k_w, k_h), k_r, k_r)

            # Chip top shine
            p.setClipPath(k_clip)
            k_shine = QLinearGradient(k_x, chip_y, k_x, chip_y + k_h * 0.5)
            k_shine.setColorAt(0.0, QColor(255, 255, 255, 65))
            k_shine.setColorAt(1.0, QColor(255, 255, 255,  0))
            p.setBrush(QBrush(k_shine))
            p.setPen(Qt.NoPen)
            p.drawRect(QRectF(k_x, chip_y, k_w, k_h * 0.5))
            p.setClipping(False)

            # Chip border
            p.setPen(QPen(QColor(255, 255, 255, 60), 0.9))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(k_x + 0.5, chip_y + 0.5, k_w - 1, k_h - 1), k_r, k_r)

            # Key text
            p.setFont(key_font)
            p.setPen(QColor(255, 255, 255, 235))
            p.drawText(QRectF(k_x, chip_y, k_w, k_h), Qt.AlignCenter, key_txt)
            p.restore()

            # Description label — centred under chip
            p.save()
            p.setFont(desc_font)
            p.setPen(_C["text_dim"])
            p.drawText(QRectF(hx, label_y, hint_col_w, d_h + 2),
                       Qt.AlignCenter | Qt.AlignTop, desc_txt)
            p.restore()

    # ── Touch-action popup ───────────────────────────────────────────────────
    def paint_touch_popup(self, p: QPainter, w: float, h: float,
                          song: dict) -> dict:
        """
        Draws a centred glass popup with song info and four action buttons.
        Returns a dict mapping action key -> QRectF in SCREEN coords for hit-testing.
        """
        title  = song.get("title",  "")
        artist = song.get("artist", "")

        pop_w = min(600.0, w * 0.85)
        # Taller card: enough room for title + artist + divider + buttons with padding
        pop_h = 260.0
        pop_x = (w - pop_w) / 2
        pop_y = (h - pop_h) / 2
        rad   = 20.0

        p.save()
        p.setRenderHint(QPainter.Antialiasing)

        # Scrim
        p.setBrush(QColor(0, 0, 0, 160))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(0, 0, w, h))

        # Glass card base
        card_rect = QRectF(pop_x, pop_y, pop_w, pop_h)
        p.setBrush(QColor(14, 16, 28, 235))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(card_rect, rad, rad)

        # Clip path for shine/stripe effects
        shine_clip = QPainterPath()
        shine_clip.addRoundedRect(card_rect, rad, rad)

        # Top shine
        p.setClipPath(shine_clip)
        shine_g = QLinearGradient(pop_x, pop_y, pop_x, pop_y + pop_h * 0.35)
        shine_g.setColorAt(0.0, QColor(255, 255, 255, 22))
        shine_g.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(QBrush(shine_g))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(pop_x, pop_y, pop_w, pop_h * 0.35))

        # Top accent stripe
        stripe_g = QLinearGradient(pop_x, pop_y, pop_x + pop_w, pop_y)
        stripe_g.setColorAt(0.0, QColor(0, 0, 0, 0))
        stripe_g.setColorAt(0.3, _C["accent_b"])
        stripe_g.setColorAt(0.7, _C["accent_a"])
        stripe_g.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(QBrush(stripe_g))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(pop_x, pop_y, pop_w, 3))
        p.setClipping(False)

        # Border
        border_g = QLinearGradient(pop_x, pop_y, pop_x + pop_w, pop_y)
        border_g.setColorAt(0.0,  QColor(139,  92, 246,  0))
        border_g.setColorAt(0.25, QColor(139,  92, 246, 90))
        border_g.setColorAt(0.75, QColor(  0, 212, 210, 80))
        border_g.setColorAt(1.0,  QColor(  0, 212, 210,  0))
        p.setPen(QPen(QBrush(border_g), 1.5))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(card_rect.adjusted(0.75, 0.75, -0.75, -0.75), rad, rad)

        # Song title + artist info — fixed row heights, no overflow
        pad_x      = 28.0
        info_top   = pop_y + 20.0
        title_row_h = 36.0
        artist_row_h = 28.0
        title_font = QFont("Arial", 20, QFont.Bold)
        art_font   = QFont("Arial", 14)
        fm_t = QFontMetrics(title_font)
        fm_a = QFontMetrics(art_font)
        avail_text_w = int(pop_w - pad_x * 2)

        p.setFont(title_font)
        p.setPen(_C["text_primary"])
        title_el = fm_t.elidedText(title, Qt.ElideRight, avail_text_w)
        p.drawText(QRectF(pop_x + pad_x, info_top, avail_text_w, title_row_h),
                   Qt.AlignLeft | Qt.AlignVCenter, title_el)

        # Artist — singer label in secondary colour
        p.setFont(art_font)
        p.setPen(_C["text_secondary"])
        artist_el = fm_a.elidedText(artist, Qt.ElideRight, avail_text_w)
        p.drawText(QRectF(pop_x + pad_x, info_top + title_row_h + 2.0, avail_text_w, artist_row_h),
                   Qt.AlignLeft | Qt.AlignVCenter, artist_el)

        # Divider — anchored below the artist row, not at a fixed offset from pop_y
        div_y2 = info_top + title_row_h + 2.0 + artist_row_h + 12.0
        div_g = QLinearGradient(pop_x, div_y2, pop_x + pop_w, div_y2)
        div_g.setColorAt(0.0, QColor(0, 0, 0, 0))
        div_g.setColorAt(0.2, _C["accent_b"])
        div_g.setColorAt(0.8, _C["accent_a"])
        div_g.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(QPen(QBrush(div_g), 1.2))
        p.drawLine(QPointF(pop_x, div_y2), QPointF(pop_x + pop_w, div_y2))

        # Action buttons — fill remaining space below divider
        btn_defs = [
            ("RES",    "Reserve",  QColor("#1565C0"), QColor("#90CAF9")),
            ("PLAY",   "Play",     QColor("#1B5E20"), QColor("#A5D6A7")),
            ("FIRST",  "1st Res",  QColor("#4A148C"), QColor("#CE93D8")),
            ("CANCEL", "Cancel",   QColor("#B71C1C"), QColor("#EF9A9A")),
        ]
        n       = len(btn_defs)
        gap     = 10.0
        btn_top_pad = 14.0
        btn_bot_pad = 14.0
        btn_y   = div_y2 + btn_top_pad
        btn_h   = pop_h - (btn_y - pop_y) - btn_bot_pad   # fill to bottom
        btn_h   = max(44.0, min(btn_h, 52.0))             # cap height so buttons stay pill-shaped
        btn_w   = (pop_w - pad_x * 2 - gap * (n - 1)) / n
        btn_fnt = QFont("Arial", 14, QFont.Bold)
        btn_rects: dict = {}

        for i, (key, label, bg, fg) in enumerate(btn_defs):
            bx = pop_x + pad_x + i * (btn_w + gap)
            br = QRectF(bx, btn_y, btn_w, btn_h)
            btn_rects[key] = br
            self._draw_filter_pill(p, br, label, bg, fg, btn_fnt)

        p.restore()
        return btn_rects

    def _draw_filter_pill(self, p: QPainter, rect: QRectF, text: str,
                          bg: QColor, border: QColor, font: QFont):
        """Rich glassmorphic pill with multi-layer shine, inner shadow, edge glow, and bottom reflection."""
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = rect.height() / 2

        # Clip path — reused for all layered effects
        pill_clip = QPainterPath()
        pill_clip.addRoundedRect(rect, r, r)

        # ── Layer 1: Deep base fill (dark-tinted version of bg) ──
        base_dark = QColor(
            max(0, bg.red()   - 40),
            max(0, bg.green() - 40),
            max(0, bg.blue()  - 40), 230)
        p.setBrush(QBrush(base_dark))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(rect, r, r)

        # ── Layer 2: Vertical colour gradient (rich mid tones) ──
        fill_grad = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        top_col = QColor(
            min(255, bg.red()   + 70),
            min(255, bg.green() + 70),
            min(255, bg.blue()  + 70), 255)
        mid_col = QColor(bg.red(), bg.green(), bg.blue(), 255)
        bot_col = QColor(
            max(0, bg.red()   - 30),
            max(0, bg.green() - 30),
            max(0, bg.blue()  - 30), 255)
        fill_grad.setColorAt(0.0,  top_col)
        fill_grad.setColorAt(0.45, mid_col)
        fill_grad.setColorAt(1.0,  bot_col)
        p.setBrush(QBrush(fill_grad))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(rect, r, r)

        # ── Layer 3: Glass shine (top 42% — strong highlight stripe) ──
        p.setClipPath(pill_clip)
        shine_grad = QLinearGradient(rect.left(), rect.top(),
                                     rect.left(), rect.top() + rect.height() * 0.42)
        shine_grad.setColorAt(0.0,  QColor(255, 255, 255, 110))
        shine_grad.setColorAt(0.35, QColor(255, 255, 255,  55))
        shine_grad.setColorAt(1.0,  QColor(255, 255, 255,   0))
        p.setBrush(QBrush(shine_grad))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(rect.left(), rect.top(),
                          rect.width(), rect.height() * 0.42))

        # ── Layer 4: Bottom reflection (faint inverse glow) ──
        refl_grad = QLinearGradient(rect.left(), rect.bottom() - rect.height() * 0.28,
                                    rect.left(), rect.bottom())
        refl_grad.setColorAt(0.0, QColor(255, 255, 255,  0))
        refl_grad.setColorAt(1.0, QColor(255, 255, 255, 28))
        p.setBrush(QBrush(refl_grad))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(rect.left(), rect.bottom() - rect.height() * 0.28,
                          rect.width(), rect.height() * 0.28))

        # ── Layer 5: Inner shadow (dark rim just inside top edge) ──
        inner_shadow = QLinearGradient(rect.left(), rect.top(),
                                       rect.left(), rect.top() + 4)
        inner_shadow.setColorAt(0.0, QColor(0, 0, 0, 60))
        inner_shadow.setColorAt(1.0, QColor(0, 0, 0,  0))
        p.setBrush(QBrush(inner_shadow))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(rect.left(), rect.top(), rect.width(), 4))

        p.setClipping(False)

        # ── Layer 6: Outer border — dual stroke (glow colour + white inner edge) ──
        # Glow border
        glow_col = QColor(
            min(255, border.red()   + 40),
            min(255, border.green() + 40),
            min(255, border.blue()  + 40), 220)
        p.setPen(QPen(glow_col, 1.8))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.9, 0.9, -0.9, -0.9), r, r)

        # ── Layer 7: Text with soft shadow ──
        fm = QFontMetrics(font)
        avail = rect.width() - 16
        text_w = fm.horizontalAdvance(text)
        scale_f = min(1.0, avail / max(text_w, 1))
        use_font = QFont(font)
        use_font.setPointSizeF(max(10.0, font.pointSizeF() * scale_f))
        p.setFont(use_font)
        # Shadow pass
        p.setPen(QColor(0, 0, 0, 100))
        p.drawText(rect.translated(0, 1.5), Qt.AlignCenter, text)
        # Main text
        p.setPen(QColor(255, 255, 255, 245))
        p.drawText(rect, Qt.AlignCenter, text)

        p.restore()


# ─────────────────────────────────────────────────────────────────────────────
# Legacy renderer  — thin wrapper around the original draw_status_bar logic
# ─────────────────────────────────────────────────────────────────────────────

class _LegacyRenderer:
    """
    Delegates to the original draw_status_bar / draw_search_overlay
    already present on the VanbascoPainter instance.
    This wrapper keeps the public interface consistent.
    """

    def __init__(self, painter_ref: "VanbascoPainter"):
        self.pr = painter_ref
        # Pill hit-rects in screen coords, refreshed each paint_search call
        self._pill_rects: dict = {}   # key: 'genre'|'search_type'|'sub_genre' -> QRectF

    def paint_status(self, p: QPainter, w: float, h: float,
                     ov_type: str, ov_value, ov_min: float, ov_max: float):
        # Temporarily set painter state as the original code expects it
        self.pr.overlay_type  = ov_type
        self.pr.overlay_value = ov_value
        self.pr.overlay_min   = ov_min
        self.pr.overlay_max   = ov_max
        self.pr.draw_status_bar(p, w, h)

    def paint_search(self, p: QPainter, w: float, h: float, search_data: dict,
                     search_mode: str, fonts: dict, overlay_scale: float):
        # The original method reads from self.pr.search_data directly
        # Capture pill rects after painting
        self._pill_rects = {}
        self.pr.draw_search_overlay(p, w, h)
        # Harvest pill screen rects from the painter after draw
        if hasattr(self.pr, '_last_pill_rects'):
            self._pill_rects = self.pr._last_pill_rects

    def paint_touch_popup(self, p: QPainter, w: float, h: float, song: dict) -> dict:
        """Legacy flat-pill styled action popup."""
        title  = song.get("title",  "")
        artist = song.get("artist", "")

        pop_w = min(560.0, w * 0.82)
        pop_h = 195.0
        pop_x = (w - pop_w) / 2
        pop_y = (h - pop_h) / 2

        p.save()
        p.setRenderHint(QPainter.Antialiasing)

        # Scrim
        p.setBrush(QColor(0, 0, 0, 170))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(0, 0, w, h))

        # Card background — flat dark with white border (legacy style)
        card_rect = QRectF(pop_x, pop_y, pop_w, pop_h)
        p.setBrush(QColor(30, 30, 30, 245))
        p.setPen(QPen(QColor("white"), 3))
        p.drawRoundedRect(card_rect, 10, 10)

        # Header bar (top accent strip)
        p.setBrush(QColor(200, 0, 33))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(pop_x, pop_y, pop_w, 46), 10, 10)
        # flatten bottom corners of header
        p.drawRect(QRectF(pop_x, pop_y + 26, pop_w, 20))

        # Title text in header
        title_font = QFont("Arial", 19, QFont.Bold)
        fm_t = QFontMetrics(title_font)
        pad_x = 20.0
        avail_w = int(pop_w - pad_x * 2)
        title_el = fm_t.elidedText(title, Qt.ElideRight, avail_w)
        p.setFont(title_font)
        p.setPen(QColor("white"))
        p.drawText(QRectF(pop_x + pad_x, pop_y + 2, avail_w, 42),
                   Qt.AlignLeft | Qt.AlignVCenter, title_el)

        # Artist text below header
        art_font = QFont("Arial", 14)
        fm_a = QFontMetrics(art_font)
        artist_el = fm_a.elidedText(artist, Qt.ElideRight, avail_w)
        p.setFont(art_font)
        p.setPen(QColor("#aaaaaa"))
        p.drawText(QRectF(pop_x + pad_x, pop_y + 52, avail_w, 26),
                   Qt.AlignLeft | Qt.AlignVCenter, artist_el)

        # Divider
        div_y = pop_y + 88.0
        p.setPen(QPen(QColor(80, 80, 80), 1))
        p.drawLine(QPointF(pop_x + 10, div_y), QPointF(pop_x + pop_w - 10, div_y))

        # Action buttons — 4 flat coloured pills
        btn_defs = [
            ("RES",    "Reserve",  QColor("#1565C0")),
            ("PLAY",   "Play",     QColor("#2E7D32")),
            ("FIRST",  "1st Res",  QColor("#6A1B9A")),
            ("CANCEL", "Cancel",   QColor("#B71C1C")),
        ]
        n       = len(btn_defs)
        gap     = 10.0
        btn_h   = 56.0
        btn_w   = (pop_w - pad_x * 2 - gap * (n - 1)) / n
        btn_top = div_y + 14.0
        btn_fnt = QFont("Arial", 14, QFont.Bold)
        fm_b    = QFontMetrics(btn_fnt)
        btn_rects: dict = {}

        for i, (key, label, bg) in enumerate(btn_defs):
            bx = pop_x + pad_x + i * (btn_w + gap)
            br = QRectF(bx, btn_top, btn_w, btn_h)
            btn_rects[key] = br

            # pill bg
            p.setBrush(bg)
            p.setPen(QPen(QColor("white"), 2))
            p.drawRoundedRect(br, btn_h / 2, btn_h / 2)

            # pill text
            tw = fm_b.horizontalAdvance(label)
            scale_f = min(1.0, (btn_w - 16) / max(tw, 1))
            use_fnt = QFont(btn_fnt)
            use_fnt.setPointSizeF(max(9.0, btn_fnt.pointSizeF() * scale_f))
            p.setFont(use_fnt)
            p.setPen(QColor("white"))
            p.drawText(br, Qt.AlignCenter, label)

        p.restore()
        return btn_rects


# ─────────────────────────────────────────────────────────────────────────────
# Public façade
# ─────────────────────────────────────────────────────────────────────────────

class OverlayRenderer:
    """
    Single entry point for all overlay rendering.

    Usage (inside VanbascoPainter):

        # construction
        self.overlay_renderer = OverlayRenderer(painter_ref=self)

        # trigger (replaces trigger_overlay calls in main.py)
        self.overlay_renderer.trigger("VOLUME", 75, 0, 100)

        # paint (call from paintEvent after all other layers)
        self.overlay_renderer.paint(painter, w, h)

        # search panel (call from paintEvent when search is active)
        self.overlay_renderer.paint_search(painter, w, h)
    """

    def __init__(self, painter_ref: "VanbascoPainter"):
        self.pr = painter_ref
        self._default = _DefaultRenderer(painter_ref)
        self._legacy  = _LegacyRenderer(painter_ref)

        # Internal overlay state
        self._active    = False
        self._type      = "VOLUME"
        self._value     = 0
        self._min       = 0
        self._max       = 100
        self._timer     = QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._hide)

        # Touch / click popup state
        self._touch_popup_active  = False
        self._touch_popup_song    = None   # dict: {code, title, artist}
        # Cached button rects in SCREEN coords (filled by paint_touch_popup)
        self._touch_btn_rects: dict = {}   # key -> QRectF

        # Scroll offset for the search result list (in rows)
        self._scroll_offset: int = 0
        # Cached pill rects for click-through (screen coords), refreshed each paint
        self._pill_rects: dict = {}   # key: 'genre'|'search_type'|'sub_genre' -> QRectF

    # ── Style selector ───────────────────────────────────────────────────────
    @property
    def _style(self) -> OverlayStyle:
        style_str = getattr(self.pr, "overlay_ui_style", OverlayStyle.DEFAULT.value)
        try:
            return OverlayStyle(style_str)
        except ValueError:
            return OverlayStyle.DEFAULT

    def _renderer(self):
        return self._default if self._style == OverlayStyle.DEFAULT else self._legacy

    # ── Trigger ─────────────────────────────────────────────────────────────
    def trigger(self, ov_type: str, value=0, min_v: float = 0, max_v: float = 100,
                duration_ms: int = 2200):
        """Show an overlay card for `duration_ms` milliseconds."""
        self._active = True
        self._type   = ov_type
        self._value  = value
        self._min    = min_v
        self._max    = max_v

        # Keep painter attrs in sync for legacy code that reads them
        self.pr.overlay_active = True
        self.pr.overlay_type   = ov_type
        self.pr.overlay_value  = value
        self.pr.overlay_min    = min_v
        self.pr.overlay_max    = max_v

        self._timer.start(duration_ms)
        self.pr.update()

    def _hide(self):
        self._active = False
        self.pr.overlay_active = False
        self.pr.update()

    # ── Paint ────────────────────────────────────────────────────────────────
    def paint(self, p: QPainter, w: float, h: float):
        """Call from paintEvent when self.pr.overlay_active is True."""
        if not self._active:
            return
        self._renderer().paint_status(p, w, h,
                                      self._type, self._value,
                                      self._min, self._max)

    def paint_search(self, p: QPainter, w: float, h: float):
        """Call from paintEvent when self.pr.search_active is True."""
        fonts = {
            "row":    self.pr.search_font_row,
            "head":   self.pr.search_head_font_large,
            "footer": self.pr.search_footer_font_large,
        }
        self._renderer().paint_search(p, w, h,
                                      self.pr.search_data,
                                      self.pr.search_mode,
                                      fonts,
                                      getattr(self.pr, "overlay_scale", 1.0))
        # Draw touch popup on top if active — use style-appropriate renderer
        if self._touch_popup_active and self._touch_popup_song:
            renderer = self._renderer()
            if hasattr(renderer, 'paint_touch_popup'):
                self._touch_btn_rects = renderer.paint_touch_popup(
                    p, w, h, self._touch_popup_song)
            else:
                self._touch_btn_rects = self._default.paint_touch_popup(
                    p, w, h, self._touch_popup_song)

    # ── Touch popup control ──────────────────────────────────────────────────
    def show_touch_popup(self, song: dict):
        """Show the action popup for a tapped song row."""
        self._touch_popup_song   = song
        self._touch_popup_active = True
        self._touch_btn_rects    = {}
        self.pr.update()

    def hide_touch_popup(self):
        """Dismiss the popup without any action."""
        self._touch_popup_active = False
        self._touch_popup_song   = None
        self._touch_btn_rects    = {}
        self.pr.update()

    @property
    def touch_popup_active(self) -> bool:
        return self._touch_popup_active

    # ── Scroll helper ────────────────────────────────────────────────────────
    def scroll_search(self, delta: int):
        """
        Scroll the search result list by `delta` rows.
        delta > 0 scrolls down; delta < 0 scrolls up.
        """
        sd      = self.pr.search_data
        results = sd.get("results", [])
        total   = len(results)
        if total == 0:
            return
        sel     = sd.get("selection", 0)
        new_sel = max(0, min(total - 1, sel + delta))
        sd["selection"] = new_sel
        self.pr.update()

    # ── Pill hit-test ────────────────────────────────────────────────────────
    def hit_test_pill(self, x: float, y: float):
        """
        Returns the filter pill key ('genre', 'search_type', 'sub_genre') or
        the 'exit' hint-column key if (x, y) falls inside one, else None.
        Works for both Default and Legacy renderers.
        """
        from PyQt5.QtCore import QPointF
        pt = QPointF(x, y)
        for rects in (
            getattr(self._default, '_pill_rects', {}),
            getattr(self._legacy,  '_pill_rects', {}),
        ):
            for key, rect in rects.items():
                if rect.contains(pt):
                    return key
        return None

    # ── Hit-testing helpers ──────────────────────────────────────────────────
    def hit_test_popup_button(self, x: float, y: float) -> str | None:
        """
        Returns the action key ('RES','PLAY','FIRST','CANCEL') if (x,y) hits
        a popup button, else None.
        """
        from PyQt5.QtCore import QPointF
        pt = QPointF(x, y)
        for key, rect in self._touch_btn_rects.items():
            if rect.contains(pt):
                return key
        return None

    def hit_test_search_row(self, x: float, y: float) -> int | None:
        """
        Returns the result-list index of the row under (x,y), or None.
        Mirrors the geometry of _draw_search_panel's row layout.
        """
        if not self.pr.search_active:
            return None

        scale     = getattr(self.pr, "overlay_scale", 1.0)
        w         = float(self.pr.width())
        h         = float(self.pr.height())
        margin_x  = 46.0
        start_y   = h * 0.10
        is_compact = (self.pr.search_mode != "IDLE_LARGE")

        box_w = max(320.0, (w - margin_x * 2) / scale)
        box_h = ((h * 0.46) / scale) if is_compact else ((h - h * 0.12 - h * 0.04) / scale)

        # Transform click into panel-local coords
        lx = (x - margin_x) / scale
        ly = (y - start_y)  / scale

        if lx < 0 or lx > box_w or ly < 0 or ly > box_h:
            return None

        # Reproduce header / divider geometry from _draw_search_panel
        pad      = 14.0 if is_compact else 22.0
        elem_h   = 38.0 if is_compact else 52.0
        header_h = elem_h + pad if is_compact else elem_h + pad * 2
        div_y    = header_h + 2.0
        footer_h = 52.0 if is_compact else 62.0
        rows_vis = 5  if is_compact else 10
        list_y   = div_y + 4.0
        list_h   = box_h - list_y - footer_h - 6.0
        row_h    = list_h / rows_vis

        if ly < list_y or ly > list_y + list_h:
            return None

        sd       = self.pr.search_data
        results  = sd.get("results", [])
        sel_idx  = sd.get("selection", 0)

        start_idx = search_window_start(sd, len(results), rows_vis)

        row_i = int((ly - list_y) / row_h)
        if 0 <= row_i < rows_vis:
            abs_idx = start_idx + row_i
            if 0 <= abs_idx < len(results):
                return abs_idx
        return None


# ─────────────────────────────────────────────────────────────────────────────
# Integration guide (not executed — for reference only)
# ─────────────────────────────────────────────────────────────────────────────
#
# ① In VanbascoPainter.__init__, after existing init code:
#
#       from ui_overlays import OverlayRenderer
#       self.overlay_renderer = OverlayRenderer(painter_ref=self)
#
#
# ② In VanbascoPainter.paintEvent, replace:
#
#       if self.overlay_active:
#           self.draw_status_bar(painter, w, h)
#       ...
#       if self.search_active:
#           self.draw_search_overlay(painter, w, h)
#
#   With:
#
#       if self.overlay_active:
#           self.overlay_renderer.paint(painter, w, h)
#       ...
#       if self.search_active:
#           self.overlay_renderer.paint_search(painter, w, h)
#
#
# ③ In VanbascoPainter.trigger_overlay (keep it for backward compat), add:
#
#       # At the END of the existing method body:
#       if hasattr(self, 'overlay_renderer'):
#           self.overlay_renderer.trigger(mode, value, min_v, max_v)
#
#
# ④ In SettingsDialog — add to the Display tab (alongside overlay_scale_spin):
#
#       overlay_style_row = QHBoxLayout()
#       overlay_style_row.addWidget(QLabel("Overlay UI Style:"))
#       self.overlay_style_combo = QComboBox()
#       self.overlay_style_combo.addItems(["Default", "Legacy"])
#       self.overlay_style_combo.setCurrentText(
#           self.current_settings.get('overlay_ui_style', 'Default'))
#       overlay_style_row.addWidget(self.overlay_style_combo)
#       display_layout.addLayout(overlay_style_row)
#       display_layout.addWidget(
#           QLabel("Default = new Neon Glass style. Legacy = original flat-pill style."))
#
#   And in collect_settings() / save():
#
#       'overlay_ui_style': self.overlay_style_combo.currentText(),
#
#   And in _apply_settings() / set_idle_fonts_and_colors():
#
#       # (already handled — OverlayRenderer reads settings dict at paint time)
#
# ─────────────────────────────────────────────────────────────────────────────