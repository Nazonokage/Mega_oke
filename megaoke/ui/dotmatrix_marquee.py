"""
dotmatrix_marquee.py
====================
Custom right-to-left LED marquee for the Projector Remote's dot-matrix display
(see dotmatrix_display.DotMatrixDisplay).

Cycle (repeats forever):
    animation -> line 1 -> animation -> line 2 -> animation -> line 3 ...

* 3-5 custom text lines (empty lines are skipped).
* The "animation" is one of the dot matrix's own LED animations; a fresh one
  is started before every line and plays for ``marquee_anim_sec`` seconds.
* "Show When" setting: idle only (default), while playing, or always.
* Each line then scrolls across the LED grid from the right edge to the left.
* Text is rasterised from any installed font into LED dots, so every language
  the font supports works.

This module is pure logic (no widget); DotMatrixDisplay owns one LedMarquee
and asks it to draw into the LED buffer.
"""

from PyQt5.QtGui import QImage, QPainter, QColor, QFont, QFontMetrics

MAX_LINES = 5
MIN_LINES = 3

# Options for the "Show When" combo in Settings > Display > Marquee
SHOW_WHEN = ["Idle only", "While playing", "Always"]

DEFAULTS = {
    'marquee_enabled': False,
    'marquee_show_when': 'Idle only',  # one of SHOW_WHEN
    'marquee_line_count': 3,
    'marquee_lines': ["Welcome to MegaOke!", "Sing your heart out!",
                      "Select a song and enjoy!", "", ""],
    'marquee_speed': 14,             # LED columns per second
    'marquee_anim_sec': 4,           # LED animation length before each line
    'marquee_font_family': 'Arial',
    'marquee_bold': True,
    'marquee_color': '#ffc828',
    'marquee_cycle_colors': False,   # different LED colour for every line
}

_CYCLE_PAL = [(250, 250, 106), (106, 245, 235), (106, 234, 16), (228, 90, 186),
              (255, 150, 50), (100, 160, 255), (185, 130, 255)]


def _rasterize(text, family, bold, rows):
    """Text -> list of columns, each a list of `rows` booleans (lit / unlit)."""
    f = QFont(family or "Arial")
    f.setPixelSize(max(6, rows - 3))
    f.setBold(bool(bold))
    f.setStyleStrategy(QFont.NoAntialias)
    fm = QFontMetrics(f)
    w = max(1, fm.horizontalAdvance(text) + 2)
    img = QImage(w, rows, QImage.Format_ARGB32)
    img.fill(0)
    p = QPainter(img)
    p.setFont(f)
    p.setPen(QColor(255, 255, 255))
    p.setRenderHint(QPainter.TextAntialiasing, False)
    baseline = (rows + fm.ascent() - fm.descent()) // 2
    p.drawText(1, baseline, text)
    p.end()
    return [[((img.pixel(x, y) >> 24) & 0xFF) >= 128 for y in range(rows)]
            for x in range(w)]


class LedMarquee:
    def __init__(self):
        self.cfg = dict(DEFAULTS)
        self.enabled = False
        self.bitmaps = []
        self.idx = -1
        self.phase = 'anim'          # 'anim' | 'scroll'
        self._t = 0.0
        self._x = 0.0
        self._new_anim = True

    # ── configuration ────────────────────────────────────────────────
    def apply(self, settings, rows):
        cfg = dict(DEFAULTS)
        for k in DEFAULTS:
            if settings.get(k) is not None:
                cfg[k] = settings[k]
        self.cfg = cfg
        self.enabled = bool(cfg['marquee_enabled'])

        count = max(MIN_LINES, min(MAX_LINES, int(cfg['marquee_line_count'])))
        raw = list(cfg['marquee_lines'] or [])
        raw += [""] * (MAX_LINES - len(raw))
        lines = [t.strip() for t in raw[:count] if t and t.strip()]
        self.bitmaps = [_rasterize(t, str(cfg['marquee_font_family']),
                                   cfg['marquee_bold'], rows) for t in lines]
        self.idx = 0                 # restart the cycle: animation -> line 1
        self._begin_anim()

    # ── cycle ────────────────────────────────────────────────────────
    def _begin_anim(self):
        self.phase = 'anim'
        self._t = 0.0
        self._new_anim = True

    def active(self, playing):
        """Whether the marquee should run, based on the 'Show When' setting."""
        if not (self.enabled and self.bitmaps):
            return False
        when = str(self.cfg.get('marquee_show_when') or SHOW_WHEN[0])
        if when == "Always":
            return True
        if when == "While playing":
            return bool(playing)
        return not playing           # "Idle only" (default / unknown value)

    def consume_new_anim(self):
        """True once at the start of each animation phase (host starts a new LED animation)."""
        n, self._new_anim = self._new_anim, False
        return n

    def step(self, dt, cols):
        """Advance the cycle; returns the current phase ('anim' or 'scroll')."""
        if self.phase == 'anim':
            self._t += dt
            if self._t >= max(0.5, float(self.cfg['marquee_anim_sec'])):
                self.phase = 'scroll'
                self._x = float(cols)                    # enter from the right edge
        else:
            self._x -= max(1.0, float(self.cfg['marquee_speed'])) * dt
            if self._x + len(self.bitmaps[self.idx]) < 0:
                self.idx = (self.idx + 1) % len(self.bitmaps)
                self._begin_anim()
        return self.phase

    def draw(self, buf, cols, rows):
        bm = self.bitmaps[self.idx]
        if self.cfg['marquee_cycle_colors']:
            color = _CYCLE_PAL[self.idx % len(_CYCLE_PAL)]
        else:
            c = QColor(str(self.cfg['marquee_color']))
            if not c.isValid():
                c = QColor('#ffc828')
            color = (c.red(), c.green(), c.blue())
        x0 = int(round(self._x))
        for ci, colbits in enumerate(bm):
            gx = x0 + ci
            if 0 <= gx < cols:
                for r in range(min(rows, len(colbits))):
                    if colbits[r]:
                        buf[r][gx] = color
