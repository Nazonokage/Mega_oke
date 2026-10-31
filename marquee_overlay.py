"""
marquee_overlay.py
==================
Customizable right-to-left scrolling marquee drawn over the main karaoke
screen (idle and/or playing).

Cycle logic (repeats forever):
    animation -> line 1 -> animation -> line 2 -> animation -> line 3 ...

* 3-5 custom text lines (empty lines are skipped).
* Each line scrolls from the right edge to the left edge.
* The "animation" is a short strip effect played before every line
  (Glint Sweep / Flash / Fade Pulse / None).

Pure PyQt5.  The widget is transparent to the mouse and sized/positioned by
itself; the host only needs to call apply_settings(), reposition() on resize.
"""

import math
import time

from PyQt5.QtCore import Qt, QTimer, QRectF
from PyQt5.QtGui import (QPainter, QColor, QFont, QFontMetrics, QPainterPath,
                         QPen, QLinearGradient)
from PyQt5.QtWidgets import QWidget

MAX_LINES = 5
MIN_LINES = 3

ANIMATIONS = ("Glint Sweep", "Flash", "Fade Pulse", "None")
POSITIONS = ("Top", "Bottom")
SHOW_WHEN = ("Always", "Idle Only", "Playing Only")

DEFAULTS = {
    'marquee_enabled': False,
    'marquee_line_count': 3,
    'marquee_lines': ["Welcome to MegaOke!", "Sing your heart out!", "Select a song and enjoy!", "", ""],
    'marquee_speed': 160,            # pixels per second
    'marquee_position': 'Bottom',
    'marquee_show_when': 'Always',
    'marquee_font_family': 'Arial',
    'marquee_font_size': 32,
    'marquee_bold': True,
    'marquee_text_color': '#ffffff',
    'marquee_outline_color': '#000000',
    'marquee_outline_width': 2,
    'marquee_bg_enabled': True,
    'marquee_bg_color': '#000000',
    'marquee_bg_opacity': 55,        # percent
    'marquee_animation': 'Glint Sweep',
    'marquee_anim_ms': 1200,
    'marquee_margin': 0,             # px gap from the screen edge
}


def _qcol(v, default):
    c = QColor(v) if not isinstance(v, QColor) else v
    return c if c.isValid() else QColor(default)


class MarqueeOverlay(QWidget):
    def __init__(self, parent, state_getter=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.NoFocus)
        self._state_getter = state_getter   # returns painter.ui_state

        self._cfg = dict(DEFAULTS)
        self._lines = []
        self._line_idx = -1
        self._phase = 'anim'                # 'anim' | 'scroll'
        self._phase_t = 0.0                 # seconds into current phase
        self._text_x = 0.0
        self._text_w = 0.0
        self._last = time.monotonic()

        self._font = QFont('Arial', 32, QFont.Bold)
        self._bar_h = 60

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.hide()

    # ── configuration ──────────────────────────────────────────────────
    def apply_settings(self, settings):
        cfg = dict(DEFAULTS)
        for k in DEFAULTS:
            if k in settings and settings[k] is not None:
                cfg[k] = settings[k]
        self._cfg = cfg

        count = max(MIN_LINES, min(MAX_LINES, int(cfg['marquee_line_count'])))
        raw = list(cfg['marquee_lines'] or [])
        raw += [""] * (MAX_LINES - len(raw))
        self._lines = [t.strip() for t in raw[:count] if t and t.strip()]

        f = QFont(str(cfg['marquee_font_family']), max(8, int(cfg['marquee_font_size'])))
        f.setBold(bool(cfg['marquee_bold']))
        self._font = f
        fm = QFontMetrics(f)
        self._bar_h = fm.height() + 2 * max(4, int(cfg['marquee_outline_width']) + 4)

        # restart the cycle so edits take effect right away
        self._line_idx = -1
        self._begin_next_line()
        self.reposition()

        if cfg['marquee_enabled'] and self._lines:
            if not self._timer.isActive():
                self._last = time.monotonic()
                self._timer.start()
        else:
            self._timer.stop()
            self.hide()

    def reposition(self):
        p = self.parentWidget()
        if p is None:
            return
        m = max(0, int(self._cfg.get('marquee_margin', 0)))
        w = p.width()
        y = m if self._cfg.get('marquee_position') == 'Top' else p.height() - self._bar_h - m
        self.setGeometry(0, max(0, y), w, self._bar_h)
        self.raise_()

    # ── cycle logic: animation -> line -> animation -> line ...─────────
    def _begin_next_line(self):
        if not self._lines:
            return
        self._line_idx = (self._line_idx + 1) % len(self._lines)
        fm = QFontMetrics(self._font)
        self._text_w = float(fm.horizontalAdvance(self._lines[self._line_idx]))
        self._phase = 'anim'
        self._phase_t = 0.0
        if self._anim_seconds() <= 0:
            self._start_scroll()

    def _start_scroll(self):
        self._phase = 'scroll'
        self._phase_t = 0.0
        self._text_x = float(self.width())   # enter from the right edge

    def _anim_seconds(self):
        if self._cfg['marquee_animation'] == 'None':
            return 0.0
        return max(0.1, int(self._cfg['marquee_anim_ms']) / 1000.0)

    def _visible_now(self):
        mode = self._cfg['marquee_show_when']
        if mode == 'Always' or self._state_getter is None:
            return True
        try:
            st = self._state_getter()
        except Exception:
            return True
        if mode == 'Idle Only':
            return st == 'IDLE'
        return st == 'PLAYING'

    def _tick(self):
        now = time.monotonic()
        dt = min(0.1, now - self._last)
        self._last = now

        vis = self._visible_now()
        if vis != self.isVisible():
            self.setVisible(vis)
            if vis:
                self.reposition()
        if not vis or not self._lines:
            return

        self._phase_t += dt
        if self._phase == 'anim':
            if self._phase_t >= self._anim_seconds():
                self._start_scroll()
        else:
            self._text_x -= float(self._cfg['marquee_speed']) * dt
            if self._text_x + self._text_w < 0:
                self._begin_next_line()
        self.update()

    # ── painting ───────────────────────────────────────────────────────
    def paintEvent(self, event):
        if not self._lines:
            return
        cfg = self._cfg
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        w, h = self.width(), self.height()

        # background strip
        if cfg['marquee_bg_enabled']:
            bg = _qcol(cfg['marquee_bg_color'], '#000000')
            bg.setAlpha(int(255 * max(0, min(100, int(cfg['marquee_bg_opacity']))) / 100.0))
            p.fillRect(0, 0, w, h, bg)

        if self._phase == 'anim':
            self._paint_animation(p, w, h)
        else:
            self._paint_text(p, w, h)
        p.end()

    def _paint_animation(self, p, w, h):
        kind = self._cfg['marquee_animation']
        dur = max(0.001, self._anim_seconds())
        t = max(0.0, min(1.0, self._phase_t / dur))
        accent = _qcol(self._cfg['marquee_text_color'], '#ffffff')

        if kind == 'Glint Sweep':
            # bright diagonal bar moving right -> left across the strip
            bar_w = max(60.0, w * 0.18)
            x = (1.0 - t) * (w + bar_w) - bar_w
            g = QLinearGradient(x, 0, x + bar_w, 0)
            c0, c1 = QColor(accent), QColor(accent)
            c0.setAlpha(0)
            c1.setAlpha(200)
            g.setColorAt(0.0, c0)
            g.setColorAt(0.5, c1)
            g.setColorAt(1.0, c0)
            p.fillRect(QRectF(x, 0, bar_w, h), g)
        elif kind == 'Flash':
            a = int(190 * abs(math.sin(t * math.pi * 3)))
            c = QColor(accent)
            c.setAlpha(a)
            p.fillRect(0, 0, w, h, c)
        elif kind == 'Fade Pulse':
            a = int(160 * math.sin(t * math.pi))
            c = QColor(accent)
            c.setAlpha(max(0, a))
            p.fillRect(0, 0, w, h, c)

    def _paint_text(self, p, w, h):
        cfg = self._cfg
        text = self._lines[self._line_idx]
        fm = QFontMetrics(self._font)
        baseline = (h + fm.ascent() - fm.descent()) / 2.0

        path = QPainterPath()
        path.addText(self._text_x, baseline, self._font, text)

        ow = int(cfg['marquee_outline_width'])
        if ow > 0:
            p.setPen(QPen(_qcol(cfg['marquee_outline_color'], '#000000'), ow * 2,
                          Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(_qcol(cfg['marquee_text_color'], '#ffffff'))
        p.drawPath(path)
