"""
dotmatrix_display.py
====================
LED dot-matrix display for the Projector Remote (replaces the old VFD readout).

Behaviour (modelled on the reference DotMatrix MIDI Player)
-----------------------------------------------------------
* Idle / playing : LED animations (layered wave, X zigzag, eye, plasma,
                   ripple, spiral, rain, twinkle, waves, bouncing balls,
                   fireworks, equalizer, starfield, snake, heartbeat, tunnel, radar,
                   fire, DNA helix, checker, scanner, lava, pac-man, invaders, scope,
                   diamond, confetti, code rain, pinwheel, curtain, chase,
                   game of life, hearts, comet).  Click the matrix to skip to the next one.  First one is the layered wave, then random.
                   Slower when idle, livelier while a song plays.
* Entering a song number : the typed digits take over the matrix in block
                   digits, centred, exactly as typed (no zero padding) - the
                   number grows as digits are added and shrinks on backspace.
                   The WHOLE number has one LED colour; the next number you
                   start (after clearing / playing) gets a different colour.
                   When the entry is empty again the animations resume
                   immediately.

The grid always fills the whole widget: 16 rows, and as many columns as fit,
so the dots stay square and the display stretches with the window.

Public widget: DotMatrixDisplay - drop-in replacement for ``_VFDWidget`` (same
setters: set_code, set_spinning, set_mel_level, set_mpx_mode, set_wifi,
set_queue_count, set_playing, set_elapsed).

Pure PyQt5, no extra assets.   Preview:  python dotmatrix_display.py
"""

import math
import random
import time

from PyQt5.QtCore import Qt, QTimer, QRectF
from PyQt5.QtGui import QPainter, QColor, QFont, QPen
from PyQt5.QtWidgets import QWidget, QSizePolicy

from megaoke.ui.dotmatrix_marquee import LedMarquee

ROWS = 16            # block digits are 14 rows tall (1 row margin)
MIN_COLS = 59        # 6 block digits * 9 cols + 5 gaps

# LED colours taken from the reference dot-matrix player
_PAL = [(94, 232, 192),   # teal
        (126, 211, 33),   # lime
        (255, 92, 207),   # pink
        (255, 74, 0),     # orange-red
        (255, 200, 40),   # amber
        (80, 160, 255)]   # blue

C_OFF = (20, 24, 21)
# One colour per entered number (sampled from the reference player)
_DIGIT_PAL = [(250, 250, 106),   # yellow
              (106, 245, 235),   # cyan
              (106, 234, 16),    # green
              (228, 90, 186),    # pink
              (255, 150, 50),    # orange
              (100, 160, 255),   # blue
              (185, 130, 255)]   # purple

# Block digit font: 9 cols x 14 rows, 3-cell strokes (bold seven-segment style)
_DW, _DH = 9, 14
_ST = 3                                   # stroke thickness in LED cells
_SEG = {"a": (0, 0, _DW, _ST), "b": (_DW - _ST, 0, _ST, 8), "c": (_DW - _ST, 6, _ST, 8),
        "d": (0, _DH - _ST, _DW, _ST), "e": (0, 6, _ST, 8), "f": (0, 0, _ST, 8),
        "g": (0, 5, _DW, _ST + 1)}
_DIGIT_SEGS = {"0": "abcdef", "2": "abdeg", "3": "abcdg", "4": "bcfg",
               "5": "acdfg", "6": "acdefg", "7": "abc", "8": "abcdefg", "9": "abcdfg"}


def _build_block_font():
    font = {}
    for ch, segs in _DIGIT_SEGS.items():
        g = [[0] * _DW for _ in range(_DH)]
        for sg in segs:
            x, y, w, h = _SEG[sg]
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    g[yy][xx] = 1
        font[ch] = ["".join(str(v) for v in row) for row in g]
    # "1": centred stem with a flag and a base bar
    g = [[0] * _DW for _ in range(_DH)]
    x0 = (_DW - _ST) // 2
    for yy in range(_DH):
        for xx in range(x0, x0 + _ST):
            g[yy][xx] = 1
    for yy in range(2, 2 + _ST):
        for xx in range(0, x0):
            g[yy][xx] = 1
    for yy in range(_DH - _ST, _DH):
        for xx in range(_DW):
            g[yy][xx] = 1
    font["1"] = ["".join(str(v) for v in row) for row in g]
    # "+": centred cross (used for the "+1 / +3" voucher-accepted flash)
    g = [[0] * _DW for _ in range(_DH)]
    for yy in range(1, 12):
        for xx in range(3, 6):
            g[yy][xx] = 1
    for yy in range(5, 8):
        for xx in range(_DW):
            g[yy][xx] = 1
    font["+"] = ["".join(str(v) for v in row) for row in g]
    return font


_FONT = _build_block_font()

_ANIMS = ("layers", "xzig", "eye", "plasma", "ripple", "spiral", "rain",
          "twinkle", "waves", "bounce", "fireworks",
          "equalizer", "starfield", "snake", "heartbeat", "tunnel",
          "radar", "fire", "dna", "checker", "scanner", "lava",
          "pacman", "invaders", "scope", "diamond", "confetti", "matrix",
          "pinwheel", "curtain", "chase", "life", "hearts", "comet")


def _pal(x, v=1.0):
    """Pure LED colour from the palette (no blending, like real LEDs).
    x wraps around 0..1, v scales brightness."""
    x %= 1.0
    c = _PAL[int(x * len(_PAL)) % len(_PAL)]
    v = max(0.0, min(1.0, v))
    return (int(c[0] * v), int(c[1] * v), int(c[2] * v))


def _scale(rgb, v):
    return (int(rgb[0] * v), int(rgb[1] * v), int(rgb[2] * v))


# ═════════════════════════════════════════════════════════════════════════
class DotMatrixDisplay(QWidget):
    """LED dot matrix + status bar. See module docstring."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(200, 90)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # ── state mirrored from the app (same names as the old _VFDWidget) ──
        self._raw = ""                 # digits exactly as entered (no padding)
        self._flash = ""               # transient big text, e.g. "+3" (voucher accepted)
        self._flash_until = 0.0
        self._color_idx = -1           # colour of the number being entered
        self._spinning = False
        self._playing = False
        self._mel_level = 0
        self._mpx_mode = "STEREO"
        self._wifi_on = False
        self._queue_cnt = 0
        self._elapsed_sec = -1

        self._status_family = "Consolas"
        self._status_scale = 1.0

        # ── grid (rebuilt on resize so it always fills the widget) ──────────
        self._cols = 41
        self._rows = ROWS
        self._pitch = 8.0
        self._ox = self._oy = 0.0
        self._bar_h = 16
        self._buf = []
        self._mask = []
        self._build_grid(41)

        # ── clocks ──────────────────────────────────────────────────────────
        self._last = time.monotonic()
        self._clock = 0.0              # real seconds since creation
        self._at = 0.0                 # animation time (speed scaled)

        # ── animation scheduler ────────────────────────────────────────────
        self._anim_name = None
        self._anim_until = 0.0
        self._anim_start = 0.0
        self._anim_state = {}
        self._anim_variant = 0

        self._marquee = LedMarquee()   # custom right-to-left text (Settings > Display > Marquee)

        self._qcache = {}
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(40)          # 25 fps
        self.setAutoFillBackground(False)

    # ═════════════════════════ public API ═══════════════════════════════════
    def set_status_font(self, family: str, scale: float = 1.0):
        self._status_family = family or "Consolas"
        self._status_scale = scale or 1.0

    def set_code(self, code: str, typing: bool = False):
        """
        code   : digits as entered (no zero padding).
        typing : True while the digits are being keyed in.  When False the code
                 is just the song that is playing, so the matrix keeps
                 animating and shows no digits.
        The whole number gets one random colour when its first digit is
        entered; the next number gets a different one.
        """
        raw = "".join(ch for ch in str(code or "") if ch.isdigit())[:6] if typing else ""
        if raw and not self._raw:                      # a new entry just started
            choices = [i for i in range(len(_DIGIT_PAL)) if i != self._color_idx]
            self._color_idx = random.choice(choices)
        self._raw = raw

    def flash_text(self, text: str, seconds: float = 2.5):
        """Take over the whole matrix with big block text (e.g. "+1" / "+3"
        when a voucher is accepted) for `seconds`, then resume normally.
        Only digits and '+' can be drawn."""
        clean = "".join(ch for ch in str(text or "") if ch in _FONT)[:6]
        if not clean:
            return
        self._flash = clean
        self._flash_until = self._clock + max(0.5, float(seconds))

    def set_spinning(self, spinning: bool):
        self._spinning = bool(spinning)

    def set_mel_level(self, level: int):
        self._mel_level = level

    def set_mpx_mode(self, mode: str):
        self._mpx_mode = mode

    def set_wifi(self, on: bool):
        self._wifi_on = bool(on)

    def set_queue_count(self, n: int):
        self._queue_cnt = n

    def set_playing(self, playing: bool):
        self._playing = bool(playing)

    def set_elapsed(self, seconds: int):
        self._elapsed_sec = seconds

    def set_marquee(self, settings: dict):
        """Apply the marquee_* settings (see dotmatrix_marquee.DEFAULTS)."""
        self._marquee.apply(settings or {}, self._rows)

    # ═════════════════════════ grid / layout ════════════════════════════════
    def _build_grid(self, cols):
        self._cols = cols
        self._buf = [[None] * cols for _ in range(self._rows)]
        self._mask = [[random.random() for _ in range(cols)] for _ in range(self._rows)]
        self._anim_state = {}          # per-column animation state is stale now

    def _relayout(self):
        W, H = self.width(), self.height()
        self._bar_h = max(16, int(H * 0.15))
        aw, ah = max(20, W - 6), max(20, H - self._bar_h - 7)
        pad = 5
        iw, ih = aw - 2 * pad, ah - 2 * pad
        pitch = ih / float(self._rows)
        cols = max(MIN_COLS, int(iw / pitch))
        if cols * pitch > iw:                       # very narrow: width limits
            pitch = iw / float(cols)
        self._pitch = pitch
        self._ox = 3 + (aw - pitch * cols) / 2.0
        self._oy = 3 + (ah - pitch * self._rows) / 2.0
        if cols != self._cols:
            self._build_grid(cols)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout()

    def mousePressEvent(self, event):
        """Click the matrix to jump to the next animation."""
        if event.button() == Qt.LeftButton and not self._raw:
            self._anim_until = 0.0
        super().mousePressEvent(event)

    # ═════════════════════════ main tick ════════════════════════════════════
    def _tick(self):
        now = time.monotonic()
        dt = min(0.1, now - self._last)
        self._last = now
        if not self.isVisible():
            return                      # hidden page (compact/extended) - idle
        self._clock += dt

        if self._flash and self._clock < self._flash_until:
            self._render_flash()
        elif self._raw:                 # digits being entered take over
            self._flash = ""
            self._render_number()
        elif self._marquee.active(self._playing):
            self._render_marquee(dt)
        else:
            self._render_anim(dt)
        self.update()

    def _render_marquee(self, dt):
        """animation -> line 1 -> animation -> line 2 -> ...  (lines scroll right to left)"""
        m = self._marquee
        phase = m.step(dt, self._cols)
        if m.consume_new_anim():
            self._next_anim()                  # fresh LED animation before every line
        if phase == 'anim':
            self._render_anim(dt)
        else:
            self._clear()
            m.draw(self._buf, self._cols, self._rows)

    def _clear(self):
        for row in self._buf:
            for i in range(self._cols):
                row[i] = None

    # ═════════════════════════ NUMBER ENTRY ═════════════════════════════════
    def _render_flash(self):
        """"+N" voucher flash: green, gently pulsing."""
        pulse = 0.78 + 0.22 * math.sin(self._clock * 9.0)
        self._render_text(self._flash, _scale((106, 234, 16), pulse))

    def _render_number(self):
        """Typed digits, centred, as entered; one colour for the whole number."""
        self._render_text(self._raw, _DIGIT_PAL[self._color_idx % len(_DIGIT_PAL)])

    def _render_text(self, raw, col):
        """Block glyphs (digits and '+'), centred, one LED colour."""
        self._clear()
        buf = self._buf
        n = len(raw)
        gap = 2 if n * _DW + (n - 1) * 2 <= self._cols else 1
        total = n * _DW + (n - 1) * gap
        x0 = (self._cols - total) // 2
        y0 = (self._rows - _DH) // 2
        for i, ch in enumerate(raw):
            for r, row in enumerate(_FONT[ch]):
                for c, bit in enumerate(row):
                    if bit == "1":
                        gx = x0 + i * (_DW + gap) + c
                        if 0 <= gx < self._cols:
                            buf[y0 + r][gx] = col

    # ═════════════════════════ ANIMATIONS ═══════════════════════════════════
    def _next_anim(self):
        if self._anim_name is None:
            self._anim_name = "layers"                 # same opener as the reference
        else:
            self._anim_name = random.choice([a for a in _ANIMS if a != self._anim_name])
        self._anim_state = {}
        self._anim_variant = random.randint(0, 1)
        self._at = 0.0
        self._anim_start = self._clock
        self._anim_until = self._clock + random.uniform(9.0, 16.0)
        self._mask = [[random.random() for _ in range(self._cols)] for _ in range(self._rows)]

    def _render_anim(self, dt):
        if self._anim_name is None or self._clock >= self._anim_until:
            self._next_anim()
        speed = 1.5 if self._playing else 0.9
        sdt = dt * speed
        self._at += sdt
        self._clear()
        getattr(self, "_a_" + self._anim_name)(self._at, sdt)

        fade = (self._clock - self._anim_start) / 0.7     # dissolve-in
        if fade < 1.0:
            for r in range(self._rows):
                row, mrow = self._buf[r], self._mask[r]
                for c in range(self._cols):
                    if row[c] is not None and mrow[c] > fade:
                        row[c] = None

    # -- layered wave (olive base / magenta band / cyan crest) -----------------
    def _a_layers(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        mag = max(2, int(rows * 0.28))
        for c in range(cols):
            w = (math.sin(c * 0.17 + t * 0.9) + 0.6 * math.sin(c * 0.07 - t * 0.55)
                 + 0.3 * math.sin(c * 0.31 + t * 1.3))
            yt = int(round(rows * 0.36 + w * rows * 0.085))
            yt = max(0, min(rows - 1, yt))
            for r in range(yt, rows):
                if r == yt:
                    col = (90, 175, 215)
                elif r <= yt + mag:
                    col = (200, 24, 128)
                else:
                    k = (r - yt - mag) / float(max(1, rows - yt - mag))
                    col = _scale((84, 112, 40), 0.95 - 0.5 * k)
                buf[r][c] = col

    # -- X zigzag --------------------------------------------------------------
    def _a_xzig(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
        spacing = 15.0
        shift = (t * 3.0) % spacing
        for k in range(-6, 7):
            xk = cx + k * spacing + shift - spacing / 2
            for r in range(rows):
                off = (r - cy) * 1.15
                v = 1.0 - 0.45 * abs(r - cy) / max(1.0, cy)
                for sgn in (-1, 1):
                    x = int(round(xk + sgn * off))
                    if 0 <= x < cols:
                        buf[r][x] = _scale((170, 255, 190), v)
                    for dx in (-1, 1):
                        xx = x + dx
                        if 0 <= xx < cols and buf[r][xx] is None:
                            buf[r][xx] = _scale((60, 160, 90), v * 0.5)

    # -- eye (blue rails, pulsing diamond, orange core, sparkles) -------------
    def _a_eye(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
        for c in range(cols):
            buf[0][c] = buf[rows - 1][c] = (20, 60, 255)
        pulse = 0.5 + 0.5 * math.sin(t * 2.0)
        R = 4.2 + 1.6 * pulse
        R2 = R * 0.5
        for r in range(1, rows - 1):
            dy = abs(r - cy)
            for c in range(cols):
                d = abs(c - cx) / 2.0 + dy
                if abs(d - R) < 0.55:
                    buf[r][c] = (20, 60, 255)
                elif abs(d - R2) < 0.55:
                    buf[r][c] = (235, 70, 20)
        for sx in (-1, 1):                                  # teal pupils
            x, y = int(round(cx + sx * R2 * 1.2)), int(round(cy))
            if 0 <= x < cols:
                buf[y][x] = buf[y + 1][x] = (30, 200, 170)
        for i in range(8):                                  # twinkling sparkles
            if math.sin(t * 3.0 + i * 1.7) > -0.2:
                a = i * math.pi / 4.0
                x = int(round(cx + math.cos(a) * (R + 4) * 2.0))
                y = int(round(cy + math.sin(a) * (R + 2.5)))
                if 1 <= y < rows - 1 and 0 <= x < cols:
                    buf[y][x] = (170, 20, 90) if i % 2 else (110, 30, 140)

    # -- plasma ---------------------------------------------------------------
    def _a_plasma(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
        sin, hypot = math.sin, math.hypot
        for r in range(rows):
            for c in range(cols):
                v = (sin(c * 0.30 + t * 1.1) + sin(r * 0.55 - t * 1.4)
                     + sin((c + r) * 0.22 + t * 0.8)
                     + sin(hypot(c - cx, (r - cy) * 1.5) * 0.35 - t)) / 4.0
                n = (v + 1.0) / 2.0
                if n > 0.42:
                    buf[r][c] = _pal(n * 2.4 + t * 0.06, 0.35 + 0.65 * n)

    # -- ripple / mandala (4-way mirrored, like the reference screenshot) -----
    def _a_ripple(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
        diamond = self._anim_variant == 1
        for r in range(rows):
            dy = abs(r - cy)
            for c in range(cols):
                dx = abs(c - cx)
                d = (dx * 0.7 + dy * 1.3) if diamond else math.hypot(dx * 0.8, dy * 1.4)
                ang = math.atan2(dy, dx)
                w = math.sin(d * 0.75 - t * 3.2) + 0.35 * math.sin(ang * 4 + t)
                if w > 0.55:
                    buf[r][c] = _pal(d * 0.04 + t * 0.08, 0.45 + 0.4 * min(1.0, w))

    # -- spiral ---------------------------------------------------------------
    def _a_spiral(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
        arms = 3 if self._anim_variant == 0 else 4
        for r in range(rows):
            dy = (r - cy) * 1.6
            for c in range(cols):
                dx = c - cx
                d = math.hypot(dx, dy)
                ang = math.atan2(dy, dx)
                w = math.sin(arms * ang + d * 0.45 - t * 3.0)
                if w > 0.35:
                    buf[r][c] = _pal(ang / (2 * math.pi) + t * 0.1, 0.4 + 0.6 * w)

    # -- matrix rain ----------------------------------------------------------
    def _a_rain(self, t, dt):
        rows = self._rows
        st = self._anim_state
        if "drops" not in st:
            st["drops"] = [[random.uniform(-rows, 0), random.uniform(6, 14),
                            random.randint(4, 10)] for _ in range(self._cols)]
        buf = self._buf
        for c, d in enumerate(st["drops"]):
            d[0] += d[1] * dt
            if d[0] - d[2] > rows:
                d[0], d[1], d[2] = random.uniform(-8, -1), random.uniform(6, 14), random.randint(4, 10)
            head = int(d[0])
            for k in range(d[2]):
                y = head - k
                if 0 <= y < rows:
                    if k == 0:
                        buf[y][c] = (200, 255, 225)
                    else:
                        v = 1.0 - k / d[2]
                        buf[y][c] = (int(40 * v), int(255 * v), int(120 * v))

    # -- twinkle --------------------------------------------------------------
    def _a_twinkle(self, t, dt):
        st = self._anim_state
        stars = st.setdefault("stars", [])
        cap = int(self._cols * 1.7)
        if len(stars) < cap and random.random() < dt * cap:
            stars.append([random.randrange(self._rows), random.randrange(self._cols),
                          0.0, random.uniform(0.7, 1.8), random.random()])
        buf = self._buf
        alive = []
        for s in stars:
            s[2] += dt
            if s[2] < s[3]:
                v = math.sin(math.pi * s[2] / s[3])
                buf[s[0]][s[1]] = _pal(s[4], 0.25 + 0.75 * v)
                alive.append(s)
        st["stars"] = alive

    # -- sine waves -----------------------------------------------------------
    def _a_waves(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        cy = (rows - 1) / 2.0
        waves = ((0.0, 0.32, 1.9, 5.5, 0.0), (2.1, 0.22, -1.4, 4.0, 0.33),
                 (4.0, 0.45, 2.6, 3.0, 0.66))
        for phase, freq, spd, amp, hue in waves:
            col = _pal(hue + t * 0.03)
            dim = _scale(col, 0.35)
            for c in range(cols):
                y = int(round(cy + amp * math.sin(c * freq + t * spd + phase)))
                if 0 <= y < rows:
                    buf[y][c] = col
                    for yy in (y - 1, y + 1):
                        if 0 <= yy < rows and buf[yy][c] is None:
                            buf[yy][c] = dim

    # -- bouncing balls with trails ------------------------------------------
    def _a_bounce(self, t, dt):
        cols, rows = self._cols, self._rows
        st = self._anim_state
        xs = cols / 41.0
        if "balls" not in st:
            st["balls"] = [[random.uniform(2, cols - 3), random.uniform(2, rows - 3),
                            random.choice((-1, 1)) * random.uniform(12, 20) * xs,
                            random.choice((-1, 1)) * random.uniform(6, 11),
                            i / 3.0, []] for i in range(3)]
        buf = self._buf
        for b in st["balls"]:
            b[0] += b[2] * dt
            b[1] += b[3] * dt
            if b[0] < 0 or b[0] > cols - 1:
                b[2] = -b[2]
                b[0] = max(0.0, min(cols - 1.0, b[0]))
            if b[1] < 0 or b[1] > rows - 1:
                b[3] = -b[3]
                b[1] = max(0.0, min(rows - 1.0, b[1]))
            b[5].append((int(round(b[0])), int(round(b[1]))))
            if len(b[5]) > 8:
                b[5].pop(0)
            n = len(b[5])
            for i, (x, y) in enumerate(b[5]):
                v = (i + 1) / n
                col = _pal(b[4], 0.15 + 0.85 * v * v)
                buf[y][x] = col
                if i == n - 1:      # head: 2x2 block
                    for ox, oy in ((1, 0), (0, 1), (1, 1)):
                        if x + ox < cols and y + oy < rows:
                            buf[y + oy][x + ox] = col

    # -- fireworks ------------------------------------------------------------
    def _a_fireworks(self, t, dt):
        cols, rows = self._cols, self._rows
        st = self._anim_state
        rockets = st.setdefault("rockets", [])
        parts = st.setdefault("parts", [])
        st["next"] = st.get("next", 0.0) - dt
        if st["next"] <= 0:
            st["next"] = random.uniform(0.6, 1.3)
            rockets.append([random.uniform(6, cols - 7), rows - 1.0,
                            -random.uniform(14, 19), random.uniform(3, 8),
                            random.random()])
        buf = self._buf
        for rk in rockets[:]:
            rk[1] += rk[2] * dt
            if rk[1] <= rk[3]:
                rockets.remove(rk)
                for _ in range(random.randint(16, 24)):
                    a = random.uniform(0, 2 * math.pi)
                    sp = random.uniform(4, 11)
                    parts.append([rk[0], rk[1], math.cos(a) * sp * 1.4,
                                  math.sin(a) * sp, 0.0, random.uniform(0.7, 1.2),
                                  rk[4] + random.uniform(-0.08, 0.08)])
                continue
            x, y = int(rk[0]), int(rk[1])
            for k in range(3):
                if 0 <= y + k < rows and 0 <= x < cols:
                    buf[y + k][x] = _scale((255, 220, 140), 1.0 - k * 0.35)
        for p in parts[:]:
            p[4] += dt
            if p[4] >= p[5]:
                parts.remove(p)
                continue
            p[3] += 14 * dt                      # gravity
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            x, y = int(round(p[0])), int(round(p[1]))
            if 0 <= x < cols and 0 <= y < rows:
                buf[y][x] = _pal(p[6], 1.0 - p[4] / p[5])

    # -- equalizer bars with falling peak caps --------------------------------
    def _a_equalizer(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        st = self._anim_state
        bw = 3 if self._anim_variant == 0 else 2          # bar width
        n = max(1, cols // (bw + 1))
        lv = st.setdefault("lv", [random.random() for _ in range(n)])
        pk = st.setdefault("pk", [0.0] * n)
        tg = st.setdefault("tg", [random.random() for _ in range(n)])
        if len(lv) != n:
            st.clear()
            return
        st["tick"] = st.get("tick", 0.0) - dt
        if st["tick"] <= 0:
            st["tick"] = random.uniform(0.10, 0.22)
            for i in range(n):
                tg[i] = random.random() ** 0.7
        x0 = (cols - n * (bw + 1) + 1) // 2
        for i in range(n):
            lv[i] += (tg[i] - lv[i]) * min(1.0, dt * 9)
            h = int(lv[i] * (rows - 1)) + 1
            pk[i] = max(pk[i] - dt * 4.0, float(h))
            for r in range(h):
                y = rows - 1 - r
                k = r / float(rows)
                col = (40, 230, 90) if k < 0.5 else ((255, 200, 40) if k < 0.78 else (255, 60, 40))
                for dx in range(bw):
                    x = x0 + i * (bw + 1) + dx
                    if 0 <= x < cols:
                        buf[y][x] = col
            py = rows - 1 - min(rows - 1, int(pk[i]))
            for dx in range(bw):
                x = x0 + i * (bw + 1) + dx
                if 0 <= x < cols:
                    buf[py][x] = (240, 240, 255)

    # -- starfield flying out of the centre -----------------------------------
    def _a_starfield(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        st = self._anim_state
        cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
        stars = st.setdefault("s", [])
        want = int(cols * 1.4)
        while len(stars) < want:
            stars.append([random.uniform(0, 2 * math.pi), random.uniform(0.02, 0.5),
                          random.uniform(0.6, 1.6), random.random()])
        for s in stars[:]:
            s[1] += s[1] * s[2] * dt * 2.2 + dt * 0.4
            x = cx + math.cos(s[0]) * s[1] * cols * 0.55
            y = cy + math.sin(s[0]) * s[1] * rows * 0.75
            if not (0 <= x < cols and 0 <= y < rows):
                stars.remove(s)
                continue
            v = min(1.0, 0.25 + s[1] * 1.6)
            c = _pal(s[3], v)
            buf[int(y)][int(x)] = c
            if s[1] > 0.45:                          # close stars leave a short streak
                tx = int(cx + math.cos(s[0]) * s[1] * 0.85 * cols * 0.55)
                ty = int(cy + math.sin(s[0]) * s[1] * 0.85 * rows * 0.75)
                if 0 <= tx < cols and 0 <= ty < rows and buf[ty][tx] is None:
                    buf[ty][tx] = _scale(c, 0.45)

    # -- snake chasing food around the matrix ---------------------------------
    def _a_snake(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        st = self._anim_state
        if "body" not in st:
            st["body"] = [(cols // 2 - i, rows // 2) for i in range(6)]
            st["food"] = (random.randrange(cols), random.randrange(rows))
            st["acc"] = 0.0
            st["hue"] = random.random()
        st["acc"] += dt * 22.0
        while st["acc"] >= 1.0:
            st["acc"] -= 1.0
            hx, hy = st["body"][0]
            fx, fy = st["food"]
            opts = []
            if fx != hx:
                opts.append((1 if fx > hx else -1, 0))
            if fy != hy:
                opts.append((0, 1 if fy > hy else -1))
            random.shuffle(opts)
            moved = False
            for dx, dy in opts + [(1, 0), (0, 1), (-1, 0), (0, -1)]:
                nx, ny = (hx + dx) % cols, (hy + dy) % rows
                if (nx, ny) not in st["body"][:-1]:
                    st["body"].insert(0, (nx, ny))
                    moved = True
                    break
            if not moved:
                st.clear()
                return
            if st["body"][0] == st["food"]:
                st["food"] = (random.randrange(cols), random.randrange(rows))
                if len(st["body"]) > cols:
                    st.clear()
                    return
            else:
                st["body"].pop()
        n = len(st["body"])
        for i, (x, y) in enumerate(st["body"]):
            buf[y][x] = _pal(st["hue"] + i * 0.012, 1.0 - 0.6 * i / max(1, n))
        fx, fy = st["food"]
        if int(t * 6) % 2:
            buf[fy][fx] = (255, 70, 70)

    # -- scrolling ECG heartbeat ----------------------------------------------
    def _a_heartbeat(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        mid = rows // 2
        period = 22.0
        pulse = 0.6 + 0.4 * math.sin(t * 6.0)
        last = None
        for c in range(cols):
            ph = ((c + t * 14.0) % period) / period
            if ph < 0.10:   y = 0.0
            elif ph < 0.16: y = -2.0 * math.sin((ph - 0.10) / 0.06 * math.pi)
            elif ph < 0.30: y = 0.0
            elif ph < 0.34: y = 1.5 * (ph - 0.30) / 0.04
            elif ph < 0.40: y = 1.5 - 8.5 * (ph - 0.34) / 0.06
            elif ph < 0.46: y = -7.0 + 9.5 * (ph - 0.40) / 0.06
            elif ph < 0.50: y = 2.5 - 2.5 * (ph - 0.46) / 0.04
            elif ph < 0.62: y = 0.0
            elif ph < 0.74: y = -2.5 * math.sin((ph - 0.62) / 0.12 * math.pi)
            else:           y = 0.0
            yy = max(0, min(rows - 1, mid + int(round(y))))
            lo, hi = (yy, yy) if last is None else (min(yy, last), max(yy, last))
            for r in range(lo, hi + 1):
                buf[r][c] = _scale((255, 70, 90) if c > cols * 0.8 else (60, 255, 120),
                                   0.55 + 0.45 * pulse if c > cols * 0.8 else 1.0)
            last = yy

    # -- concentric rectangle tunnel ------------------------------------------
    def _a_tunnel(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
        for r in range(rows):
            dy = abs(r - cy) * 2.0
            for c in range(cols):
                d = max(abs(c - cx) / 2.2, dy / 2.0)
                w = (d * 0.55 - t * 2.4) % 1.0
                if w < 0.42:
                    buf[r][c] = _pal(d * 0.05 + t * 0.07, 0.35 + 0.65 * (1.0 - w / 0.42))

    # -- radar sweep with fading blips ----------------------------------------
    def _a_radar(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        st = self._anim_state
        cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
        blips = st.setdefault("b", [(random.uniform(0, 2 * math.pi), random.uniform(0.25, 1.0))
                                    for _ in range(7)])
        sweep = (t * 2.2) % (2 * math.pi)
        for r in range(rows):
            dy = (r - cy) * 2.0
            for c in range(cols):
                dx = c - cx
                d = math.hypot(dx, dy)
                if d > rows - 0.5:
                    continue
                ang = math.atan2(dy, dx) % (2 * math.pi)
                behind = (sweep - ang) % (2 * math.pi)
                if behind < 1.1:
                    buf[r][c] = _scale((40, 255, 110), 1.0 - behind / 1.1)
                elif abs(d - (rows - 1)) < 0.6 or (int(d) % 5 == 0 and (c + r) % 2 == 0):
                    buf[r][c] = (14, 70, 36)
        for a, rr in blips:
            diff = (sweep - a) % (2 * math.pi)
            if diff < 3.5:
                x = int(round(cx + math.cos(a) * rr * (rows - 1)))
                y = int(round(cy + math.sin(a) * rr * (rows - 1) / 2.0))
                if 0 <= x < cols and 0 <= y < rows:
                    buf[y][x] = _scale((255, 220, 90), 1.0 - diff / 3.5)

    # -- fire -----------------------------------------------------------------
    def _a_fire(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        st = self._anim_state
        heat = st.get("h")
        if heat is None or len(heat) != rows:
            heat = st["h"] = [[0.0] * cols for _ in range(rows)]
        for c in range(cols):
            heat[rows - 1][c] = random.uniform(0.7, 1.0)
        for r in range(rows - 1):
            below, row = heat[r + 1], heat[r]
            for c in range(cols):
                a = below[c]
                b = below[(c - 1) % cols]
                d = below[(c + 1) % cols]
                row[c] = max(0.0, (a * 2 + b + d) / 4.0 - random.uniform(0.02, 0.13))
        for r in range(rows):
            for c in range(cols):
                h = heat[r][c]
                if h > 0.12:
                    if h > 0.8:   col = (255, 245, 170)
                    elif h > 0.55: col = (255, 190, 30)
                    elif h > 0.32: col = (255, 90, 10)
                    else:          col = (150, 20, 10)
                    buf[r][c] = col

    # -- DNA double helix -----------------------------------------------------
    def _a_dna(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        cy = (rows - 1) / 2.0
        amp = rows * 0.38
        for c in range(cols):
            ph = c * 0.30 - t * 2.4
            y1 = cy + amp * math.sin(ph)
            y2 = cy - amp * math.sin(ph)
            front1 = math.cos(ph) > 0
            if c % 4 == 0:                          # rungs
                lo, hi = int(min(y1, y2)), int(max(y1, y2))
                for r in range(lo + 1, hi):
                    if 0 <= r < rows and (r + c) % 2 == 0:
                        buf[r][c] = (70, 70, 120)
            for y, front, hue in ((y1, front1, 0.0), (y2, not front1, 0.55)):
                yi = int(round(y))
                v = 1.0 if front else 0.4
                for dy in ((0, 1) if front else (0,)):
                    if 0 <= yi + dy < rows:
                        buf[yi + dy][c] = _pal(hue + 0.1, v)

    # -- moving checkerboard --------------------------------------------------
    def _a_checker(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        size = 4
        ox = int(t * 6.0)
        oy = int(math.sin(t * 0.8) * 3.0)
        for r in range(rows):
            for c in range(cols):
                if ((c + ox) // size + (r + oy) // size) % 2 == 0:
                    buf[r][c] = _pal(((c + ox) // (size * 3)) * 0.17 + t * 0.04, 0.8)

    # -- Knight-Rider scanner --------------------------------------------------
    def _a_scanner(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        span = cols - 1
        pos = abs(((t * 22.0) % (2 * span)) - span)
        direction = 1 if ((t * 22.0) % (2 * span)) < span else -1
        for r in range(rows):
            for c in range(cols):
                d = (pos - c) * direction
                if -1.5 < d < 14:
                    v = 1.0 if d <= 1.0 else max(0.0, 1.0 - d / 14.0)
                    if v > 0.08:
                        buf[r][c] = (int(255 * v), int(30 * v), int(30 * v))

    # -- lava blobs -------------------------------------------------------------
    def _a_lava(self, t, dt):
        buf, cols, rows = self._buf, self._cols, self._rows
        st = self._anim_state
        blobs = st.setdefault("bl", [[random.uniform(0, cols), random.uniform(0, rows),
                                       random.uniform(-4, 4), random.uniform(-3, 3),
                                       random.uniform(2.5, 4.5)] for _ in range(5)])
        for b in blobs:
            b[0] += b[2] * dt
            b[1] += b[3] * dt
            if b[0] < 0 or b[0] > cols: b[2] = -b[2]
            if b[1] < 0 or b[1] > rows: b[3] = -b[3]
        for r in range(rows):
            for c in range(cols):
                f = 0.0
                for b in blobs:
                    dx, dy = (c - b[0]) * 0.55, (r - b[1])
                    f += (b[4] * b[4]) / (dx * dx + dy * dy + 0.5)
                if f > 1.0:
                    k = min(1.0, (f - 1.0) / 2.0)
                    buf[r][c] = (int(255 * (0.55 + 0.45 * k)), int(60 + 150 * k), int(80 * (1 - k)))

    # ═════════════════════════ MORE ANIMATIONS ══════════════════════════════
    def _put(self, r, c, col):
        if 0 <= r < self._rows and 0 <= c < self._cols:
            self._buf[r][c] = col

    # -- Pac-Man chomping dots with a ghost on his tail ------------------------
    def _a_pacman(self, t, dt):
        cols, rows = self._cols, self._rows
        cy = rows // 2
        x = (t * 15.0) % (cols + 30) - 10
        for c in range(3, cols, 4):
            if c > x + 3:
                self._put(cy, c, (255, 190, 140))
                self._put(cy + 1, c, (255, 190, 140))
        mouth = abs(math.sin(t * 11.0)) * 0.75
        for dy in range(-5, 6):
            for dx in range(-5, 6):
                if dx * dx + dy * dy <= 27:
                    if dx > 0 and abs(math.atan2(dy, dx)) < mouth:
                        continue
                    self._put(cy + dy, int(x) + dx, (255, 220, 0))
        gx = int(x) - 15
        wig = int(t * 7) % 2
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                body = (dx * dx + dy * dy <= 18) if dy <= 0 else \
                       (dy < 4 or (dx + wig) % 2 == 0)
                if body:
                    self._put(cy + dy, gx + dx, (255, 50, 50))
        for ex in (-2, 2):
            self._put(cy - 1, gx + ex, (255, 255, 255))
            self._put(cy - 1, gx + ex + 1, (60, 80, 255))

    # -- space invaders marching, ship firing ----------------------------------
    _INV = (("0010100", "0111110", "1101011", "1111111", "0101010"),
            ("0010100", "0111110", "1101011", "1111111", "1010101"))

    def _a_invaders(self, t, dt):
        cols, rows = self._cols, self._rows
        n = max(3, min(9, (cols - 20) // 10))
        width = n * 10
        span = max(1, cols - width - 2)
        p = (t * 5.0) % (2 * span)
        off = int(p if p < span else 2 * span - p) + 1
        frame = int(t * 2) % 2
        for rr in range(2):
            for i in range(n):
                for r, line in enumerate(self._INV[frame]):
                    for c, ch in enumerate(line):
                        if ch == "1":
                            self._put(1 + rr * 6 + r, off + i * 10 + c,
                                      _pal(rr * 0.3 + i * 0.11 + t * 0.03))
        sx = int((cols / 2.0) + math.sin(t * 0.9) * (cols / 2.0 - 6))
        for c in range(-2, 3):
            self._put(rows - 2, sx + c, (80, 255, 120))
        self._put(rows - 3, sx, (80, 255, 120))
        by = rows - 4 - int((t * 14.0) % (rows - 4))
        self._put(by, sx, (255, 255, 255))

    # -- oscilloscope ------------------------------------------------------------
    def _a_scope(self, t, dt):
        cols, rows = self._cols, self._rows
        cy = rows // 2
        for r in range(1, rows, 4):
            for c in range(0, cols, 4):
                self._put(r, c, (25, 70, 40))
        env = 0.65 + 0.35 * math.sin(t * 1.3)
        for amp, k, w, ph, col in ((6.5 * env, 0.22, 5.0, 0.0, (60, 255, 120)),
                                   (4.5, 0.36, -7.0, 1.0, (80, 200, 255))):
            prev = None
            for c in range(cols):
                y = cy + int(round(amp * math.sin(c * k + t * w + ph)))
                lo, hi = (y, y) if prev is None else (min(y, prev), max(y, prev))
                for yy in range(lo, hi + 1):
                    self._put(yy, c, col)
                prev = y

    # -- expanding diamond rings ------------------------------------------------
    def _a_diamond(self, t, dt):
        cols, rows = self._cols, self._rows
        cx, cy = cols / 2.0, rows / 2.0
        for r in range(rows):
            for c in range(cols):
                d = abs(c - cx) * 0.55 + abs(r - cy)
                k = (d - t * 7.0) % 7.0
                if k < 2.0:
                    self._buf[r][c] = _pal(int((d - t * 7.0) // 7) * 0.17 + d * 0.01,
                                           1.0 - k * 0.3)

    # -- bouncing confetti --------------------------------------------------------
    def _a_confetti(self, t, dt):
        cols, rows = self._cols, self._rows
        ps = self._anim_state.setdefault("ps", [])
        if random.random() < dt * 40:
            ps.append([random.uniform(0, cols), 0.0, random.uniform(-3, 3),
                       random.uniform(0, 4), random.random(), 0.0])
        for p in ps:
            p[3] += 40.0 * dt
            p[0] += p[2] * dt
            p[1] += p[3] * dt
            p[5] += dt
            if p[1] >= rows - 1:
                p[1] = rows - 1
                p[3] = -abs(p[3]) * 0.55
            if p[0] < 0 or p[0] > cols - 1:
                p[2] = -p[2]
        ps[:] = [p for p in ps if p[5] < 5.0 and len(ps) < 200]
        for p in ps:
            self._put(int(p[1]), int(p[0]), _pal(p[4], 1.0 - p[5] / 6.0))

    # -- green code rain -------------------------------------------------------------
    def _a_matrix(self, t, dt):
        cols, rows = self._cols, self._rows
        st = self._anim_state
        hd = st.setdefault("h", [random.uniform(-rows * 2, rows) for _ in range(cols)])
        sp = st.setdefault("s", [random.uniform(6, 16) for _ in range(cols)])
        ln = st.setdefault("l", [random.randint(5, 13) for _ in range(cols)])
        for c in range(cols):
            hd[c] += sp[c] * dt
            if hd[c] - ln[c] > rows:
                hd[c] = random.uniform(-8, 0)
                sp[c] = random.uniform(6, 16)
                ln[c] = random.randint(5, 13)
            h = int(hd[c])
            for k in range(ln[c]):
                if random.random() < 0.08:
                    continue
                v = 1.0 - k / float(ln[c])
                self._put(h - k, c, (200, 255, 200) if k == 0 else (0, int(30 + 200 * v), int(30 * v)))

    # -- twin spinning pinwheels ------------------------------------------------------
    def _a_pinwheel(self, t, dt):
        cols, rows = self._cols, self._rows
        blades = 4 if self._anim_variant == 0 else 6
        cy = rows / 2.0
        for ci, (cx, sgn) in enumerate(((cols * 0.25, 1), (cols * 0.75, -1))):
            for r in range(rows):
                for c in range(int(cx - rows * 1.4), int(cx + rows * 1.4)):
                    if not 0 <= c < cols:
                        continue
                    dx, dy = c - cx, r - cy
                    if dx * dx + dy * dy > 150:
                        continue
                    a = math.atan2(dy, dx) + sgn * t * 2.2 + math.hypot(dx, dy) * 0.12 * sgn
                    s = int(((a / (2 * math.pi)) % 1.0) * blades * 2)
                    if s % 2 == 0:
                        self._buf[r][c] = _pal(s * 0.11 + ci * 0.4 + t * 0.05)

    # -- curtain / comb ------------------------------------------------------------------
    def _a_curtain(self, t, dt):
        cols, rows = self._cols, self._rows
        for c in range(cols):
            h = int((math.sin(t * 1.2 + c * 0.3) * 0.5 + 0.5) * rows)
            col = _pal(c * 0.02 + t * 0.05)
            for k in range(h):
                self._put(k if c % 2 == 0 else rows - 1 - k, c, col)

    # -- chasing border lights ---------------------------------------------------------------
    def _a_chase(self, t, dt):
        cols, rows = self._cols, self._rows
        for inset, sgn, hue in ((0, 1, 0.0), (3, -1, 0.5), (6, 1, 0.25)):
            x0, y0, x1, y1 = inset, inset, cols - 1 - inset * 2, rows - 1 - inset
            if x1 - x0 < 4 or y1 - y0 < 2:
                continue
            path = [(y0, c) for c in range(x0, x1 + 1)] + \
                   [(r, x1) for r in range(y0 + 1, y1 + 1)] + \
                   [(y1, c) for c in range(x1 - 1, x0 - 1, -1)] + \
                   [(r, x0) for r in range(y1 - 1, y0, -1)]
            n = len(path)
            head = int(t * 40.0 * sgn) % n
            for i, (r, c) in enumerate(path):
                d = ((head - i) * sgn) % n
                if d % 12 < 5:
                    self._put(r, c, _pal(hue + i / float(n), 1.0 - (d % 12) * 0.14))

    # -- Conway's Game of Life ---------------------------------------------------------------
    def _a_life(self, t, dt):
        cols, rows = self._cols, self._rows
        st = self._anim_state
        g = st.get("g")
        if g is None or st.get("reseed", 0) > 14.0:
            g = [[1 if random.random() < 0.3 else 0 for _ in range(cols)] for _ in range(rows)]
            st["g"], st["age"], st["reseed"], st["acc"] = g, [[0] * cols for _ in range(rows)], 0.0, 0.0
        st["reseed"] += dt
        st["acc"] += dt
        if st["acc"] >= 0.13:
            st["acc"] = 0.0
            new = [[0] * cols for _ in range(rows)]
            age = st["age"]
            for r in range(rows):
                for c in range(cols):
                    n = 0
                    for dr in (-1, 0, 1):
                        for dc in (-1, 0, 1):
                            if dr or dc:
                                n += g[(r + dr) % rows][(c + dc) % cols]
                    alive = n == 3 or (g[r][c] and n == 2)
                    new[r][c] = 1 if alive else 0
                    age[r][c] = age[r][c] + 1 if alive and g[r][c] else 0
            if new == g:
                st["reseed"] = 99.0
            st["g"] = g = new
        age = st["age"]
        for r in range(rows):
            for c in range(cols):
                if g[r][c]:
                    self._buf[r][c] = _pal(0.35 + min(age[r][c], 20) * 0.02)

    # -- floating hearts -------------------------------------------------------------------------
    _HEART = ("0110110", "1111111", "1111111", "0111110", "0011100", "0001000")

    def _a_hearts(self, t, dt):
        cols, rows = self._cols, self._rows
        hs = self._anim_state.setdefault("hs", [])
        if random.random() < dt * 2.5:
            hs.append([random.uniform(0, cols - 7), float(rows), random.uniform(4, 8),
                       random.uniform(0, 6.28), random.choice(((255, 60, 120), (255, 92, 207), (255, 40, 40)))])
        for h in hs:
            h[1] -= h[2] * dt
        hs[:] = [h for h in hs if h[1] > -7]
        for h in hs:
            sx = int(h[0] + math.sin(t * 2 + h[3]) * 2)
            for r, line in enumerate(self._HEART):
                for c, ch in enumerate(line):
                    if ch == "1":
                        self._put(int(h[1]) + r, sx + c, h[4])

    # -- comet on a Lissajous path ---------------------------------------------------------------------
    def _a_comet(self, t, dt):
        cols, rows = self._cols, self._rows
        hist = self._anim_state.setdefault("hist", [])
        x = cols / 2.0 + (cols / 2.0 - 4) * math.sin(t * 0.9)
        y = rows / 2.0 + (rows / 2.0 - 2) * math.sin(t * 2.3)
        hist.append((x, y))
        del hist[:-45]
        n = len(hist)
        for i, (hx, hy) in enumerate(hist):
            v = (i + 1) / float(n)
            self._put(int(hy), int(hx), _pal(0.55 - v * 0.5, v))
            if v > 0.6:
                self._put(int(hy) + 1, int(hx), _pal(0.55 - v * 0.5, v * 0.6))
        for dy in (0, 1):
            for dx in (0, 1):
                self._put(int(y) + dy, int(x) + dx, (255, 255, 255))

    # ═════════════════════════ painting ═════════════════════════════════════
    def _qc(self, rgb, alpha=255):
        key = (rgb, alpha)
        c = self._qcache.get(key)
        if c is None:
            c = QColor(rgb[0], rgb[1], rgb[2], alpha)
            self._qcache[key] = c
        return c

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        W, H = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#050505"))

        bar_h = self._bar_h
        aw, ah = W - 6, H - bar_h - 7
        if aw < 20 or ah < 20:
            p.end()
            return

        # bezel
        p.setPen(QPen(QColor("#2a2a2a"), 1))
        p.setBrush(QColor("#0a0a0a"))
        p.drawRoundedRect(QRectF(3, 3, aw, ah), 5, 5)

        cols, rows = self._cols, self._rows
        pitch, ox, oy = self._pitch, self._ox, self._oy
        s = pitch * 0.80
        m = (pitch - s) / 2.0
        buf = self._buf
        off = self._qc(C_OFF)
        p.setPen(Qt.NoPen)

        # pass 1 – unlit cells
        for r in range(rows):
            y = oy + r * pitch + m
            row = buf[r]
            for c in range(cols):
                if row[c] is None:
                    p.fillRect(QRectF(ox + c * pitch + m, y, s, s), off)
        # pass 2 – glow
        if pitch >= 5:
            g = pitch * 0.16
            for r in range(rows):
                y = oy + r * pitch + m
                row = buf[r]
                for c in range(cols):
                    if row[c] is not None:
                        p.fillRect(QRectF(ox + c * pitch + m - g, y - g, s + 2 * g, s + 2 * g),
                                   self._qc(row[c], 45))
        # pass 3 – lit cores
        for r in range(rows):
            y = oy + r * pitch + m
            row = buf[r]
            for c in range(cols):
                if row[c] is not None:
                    p.fillRect(QRectF(ox + c * pitch + m, y, s, s), self._qc(row[c]))

        self._paint_status(p, 4, H - bar_h - 1, W - 8, bar_h)
        p.end()

    def _paint_status(self, p, x, y, w, h):
        """Disc spinner + MM:SS timer (left), indicators (right)."""
        DIM = QColor("#004422")
        GREEN, AMBER = QColor("#00ff66"), QColor("#ffaa00")
        CYAN = QColor("#00ddee")

        ind = QFont("Segoe UI Symbol")
        ind.setPixelSize(max(9, int(h * 0.72)))
        small = QFont("Segoe UI", 1, QFont.Bold)
        small.setPixelSize(max(7, int(h * 0.55)))

        q_col = AMBER if self._queue_cnt > 0 else DIM
        mpx = {"STEREO": ("◄►", GREEN), "LEFT": ("◄", AMBER),
               "RIGHT": ("►", AMBER), "MIXED": ("◈", CYAN)}.get(self._mpx_mode, ("◄►", DIM))
        items = [(f"{self._queue_cnt}", q_col, small),
                 ("♫", q_col, ind),
                 ("⊛", CYAN if self._wifi_on else DIM, ind),
                 (mpx[0], mpx[1], ind),
                 ("♪" if self._mel_level > 0 else "♩", GREEN if self._mel_level > 0 else DIM, ind)]

        PAD = 5
        total = 0
        widths = []
        for text, _col, f in items:
            p.setFont(f)
            wd = p.fontMetrics().horizontalAdvance(text) + PAD
            widths.append(wd)
            total += wd

        # right cluster
        rx = x + w - total
        for (text, col, f), wd in zip(items, widths):
            p.setFont(f)
            p.setPen(col)
            p.drawText(QRectF(rx, y, wd, h), Qt.AlignVCenter | Qt.AlignLeft, text)
            rx += wd

        # spinning disc
        frames = ("◷", "◶", "◵", "◴")
        idx = int(self._clock * 6.5) % 4 if self._spinning else 0
        p.setFont(ind)
        p.setPen(GREEN if self._spinning else AMBER)
        dw = p.fontMetrics().horizontalAdvance(frames[idx]) + PAD
        p.drawText(QRectF(x, y, dw, h), Qt.AlignVCenter | Qt.AlignLeft, frames[idx])

        # timer
        if self._elapsed_sec >= 0:
            tf = QFont(self._status_family, 1, QFont.Bold)
            tf.setPixelSize(max(7, int(max(9, int(h * 0.55)) * self._status_scale)))
            p.setFont(tf)
            p.setPen(GREEN if self._playing else AMBER)
            txt = f"{self._elapsed_sec // 60:02d}:{self._elapsed_sec % 60:02d}"
            p.drawText(QRectF(x + dw + 2, y, max(0, w - total - dw - 6), h),
                       Qt.AlignVCenter | Qt.AlignLeft, txt)


# ── quick standalone preview:  python dotmatrix_display.py ────────────────
if __name__ == "__main__":
    import sys
    from PyQt5.QtWidgets import QApplication
    app = QApplication(sys.argv)
    w = DotMatrixDisplay()
    w.resize(620, 230)
    w.set_playing(True)
    w.set_spinning(True)
    w.set_elapsed(13)
    w.show()
    sys.exit(app.exec_())
