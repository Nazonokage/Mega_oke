"""
scoring.py — MegaOke Score Display Module
==========================================
Provides four score screen render modes.

Modes
-----
  Default  — The original arcade lotto-orb style
  New      — Glassmorphic flat UI; fully color-customisable; no background image
  Lotto    — Lotto ball style; customisable ball size, color, font, animations
  Mega     — Full-screen background image; animated gradient / outlined / beveled
             number text; animated greeting and background; font + color customisation

Two independent animation axes (Lotto & Mega)
---------------------------------------------
  count_style   — How the score NUMBER fills in during the count-up timer
                  "Default"      : plain 0 → final (original behaviour)
                  "Slot Machine" : each digit column spins and settles L→R
                  "Random"       : all digits scramble, then snap at ~85 %
                  "Reveal"       : number stays hidden (shows ---) until done

  num_animation — Opening IN-animation applied to the number block
                  Lotto : "None" | "Stamp" | "Scroll" | "Bounce"
                  Mega  : "None" | "Stamp" | "Scroll" | "Bounce" | "Flip"

Public API
----------
  draw_score(painter, w, h, painter_obj)
  apply_score_settings(painter_obj, settings)
"""

from __future__ import annotations
import math
import time
from typing import TYPE_CHECKING

from PyQt5.QtGui import (
    QColor, QFont, QFontMetrics, QPen, QBrush,
    QPainterPath, QLinearGradient, QRadialGradient, QPixmap, QTransform,
)
from PyQt5.QtCore import Qt, QRectF, QPointF

if TYPE_CHECKING:
    from PyQt5.QtGui import QPainter

# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _draw_text_outlined(painter, x, y, text, font, color, outline_color,
                        outline_thick=3):
    painter.save()
    painter.setRenderHint(painter.Antialiasing)
    painter.setFont(font)
    path = QPainterPath()
    path.addText(QPointF(x, y), font, text)
    if outline_thick > 0:
        pen = QPen(outline_color, outline_thick * 2,
                   Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.strokePath(path, pen)
    painter.fillPath(path, QBrush(color))
    painter.restore()


def _draw_text_gradient(painter, x, y, text, font, color_top, color_bot,
                        outline_color, outline_thick=3):
    painter.save()
    painter.setRenderHint(painter.Antialiasing)
    path = QPainterPath()
    path.addText(QPointF(x, y), font, text)
    br = path.boundingRect()
    if br.isEmpty():
        painter.restore()
        return
    lg = QLinearGradient(br.topLeft(), br.bottomLeft())
    lg.setColorAt(0.0, color_top)
    lg.setColorAt(1.0, color_bot)
    if outline_thick > 0:
        pen = QPen(outline_color, outline_thick * 2,
                   Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.strokePath(path, pen)
    painter.fillPath(path, QBrush(lg))
    painter.restore()


def _draw_text_beveled(painter, x, y, text, font, color, outline_color,
                       bevel_color=None, outline_thick=3):
    """
    Bevel: thin raised edge, flat solid face — like embossed metal text.
    The edge depth is kept small (~2 % of em) so it reads as a crisp bevel
    rather than a puffy cartoon outline.
    """
    painter.save()
    painter.setRenderHint(painter.Antialiasing)

    if bevel_color is None:
        bevel_color = QColor(255, 255, 255, 230)

    fm      = QFontMetrics(font)
    em      = max(fm.ascent(), 1)
    # Keep the bevel edge thin — 2 % of em, min 2 px, max 8 px
    bevel_d = max(2, min(8, int(em * 0.022)))
    # Shadow is slightly deeper
    shadow_d = max(3, min(14, int(em * 0.04)))

    # 1. Soft drop shadow
    shadow_path = QPainterPath()
    shadow_path.addText(QPointF(x + shadow_d, y + shadow_d), font, text)
    painter.fillPath(shadow_path, QBrush(QColor(0, 0, 0, 120)))

    # 2. Dark bottom-right bevel face (color.darker shifted by bevel_d)
    dark_path = QPainterPath()
    dark_path.addText(QPointF(x + bevel_d, y + bevel_d), font, text)
    painter.fillPath(dark_path, QBrush(color.darker(220)))

    # 3. Outer stroke
    main_path = QPainterPath()
    main_path.addText(QPointF(x, y), font, text)
    if outline_thick > 0:
        pen = QPen(outline_color, outline_thick * 2,
                   Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.strokePath(main_path, pen)

    # 4. Flat solid main face — pure base color
    painter.fillPath(main_path, QBrush(color))

    # 5. Bright top-left bevel edge — only the thin protruding crescent
    hi_path = QPainterPath()
    hi_path.addText(QPointF(x - bevel_d, y - bevel_d), font, text)
    edge_only = hi_path.subtracted(main_path)
    painter.fillPath(edge_only, QBrush(bevel_color))

    painter.restore()


def _center_x(total_w, text_w):
    return (total_w - text_w) / 2.0


# ---------------------------------------------------------------------------
# Animation phase helper
# ---------------------------------------------------------------------------

def _anim_phase(p):
    return getattr(p, 'score_mega_anim_phase', 0.0)


# ---------------------------------------------------------------------------
# IN-animation helpers  (applied to the rendered number block)
# These run on score_mega_anim_phase (looping timer) — NOT on count progress.
# ---------------------------------------------------------------------------

def _stamp_scale(phase, ramp=0.18):
    """Big → overshoot → settle at 1.0."""
    if phase < ramp:
        t = phase / ramp
        return 2.0 - 1.15 * (3 * t * t - 2 * t * t * t)
    return 1.0


def _bounce_offset_y(phase, amplitude=0.04, h=1.0):
    return math.sin(phase * math.pi * 2) * amplitude * h


def _scroll_offset_y(phase, h, ramp=0.35):
    """Fly in from below, ease to rest."""
    if phase < ramp:
        t = phase / ramp
        ease = 1.0 - (1.0 - t) ** 3
        return (1.0 - ease) * h * 0.55
    return 0.0


def _flip_transform(painter, cx, cy, phase, ramp=0.25):
    """3-D card-flip. Returns True while the back is showing."""
    if phase >= ramp:
        return False
    t = phase / ramp
    angle = 90.0 * (1.0 - t)
    scale_y = math.cos(math.radians(angle))
    if scale_y < 0.05:
        return True
    tr = QTransform()
    tr.translate(cx, cy)
    tr.scale(1.0, max(0.05, scale_y))
    tr.translate(-cx, -cy)
    painter.setTransform(tr, True)
    return False


# ---------------------------------------------------------------------------
# COUNT-STYLE helpers  (applied per-digit during the count-up phase)
# These are driven by count_progress (display_score / target_score).
# ---------------------------------------------------------------------------

def _slot_digit(target_digit: str, progress: float, col_idx: int, n_cols: int) -> str:
    """
    Slot-machine: columns settle sequentially left → right.
    progress 0.0 = all spinning; 1.0 = all settled.
    """
    settle_start = col_idx / n_cols
    settle_end   = (col_idx + 1) / n_cols
    if progress >= settle_end:
        return target_digit
    local = ((progress - settle_start) / (settle_end - settle_start)
             if progress > settle_start else 0.0)
    spin_step = int((1.0 - local) * 18)
    return str((int(target_digit) + spin_step) % 10)


def _random_digit(target_digit: str, progress: float, col_idx: int, seed: int) -> str:
    """
    All digits scramble randomly; snap to real value at ≥ 85 % progress.
    """
    if progress >= 0.85:
        return target_digit
    return str((int(progress * 60) + col_idx * 7 + seed) % 10)


def _build_count_str(target_str: str, display_score: float, target_score: float,
                     count_style: str) -> str:
    """
    Returns the string that should be painted for the current animation frame.

    count_style options
    -------------------
    "Default"      : standard count-up  (show display_score directly)
    "Slot Machine" : per-digit slot spin settling L→R
    "Random"       : scrambled digits → snap at 85 %
    "Reveal"       : show '—' placeholders until count finishes, then reveal
    """
    progress = (display_score / target_score) if target_score > 0 else 1.0
    progress = max(0.0, min(1.0, progress))
    n        = len(target_str)
    seed     = int(target_score) % 97

    if count_style == 'Slot Machine':
        return ''.join(
            _slot_digit(ch, progress, i, n)
            for i, ch in enumerate(target_str)
        )
    elif count_style == 'Random':
        return ''.join(
            _random_digit(ch, progress, i, seed)
            for i, ch in enumerate(target_str)
        )
    elif count_style == 'Reveal':
        if progress >= 1.0:
            return target_str
        return '—' * n
    else:
        # Default: plain count-up
        return str(int(display_score))


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def draw_score(painter, w: float, h: float, p):
    mode = getattr(p, 'score_display_mode', 'Default')
    sd   = p.score_data
    # 'score'        = current animated display value (counts 0 → target)
    # 'target_score' = the final value (fixed for the whole animation)
    display_score = sd.get('score', 0)
    target_score  = sd.get('target_score', display_score)   # fallback for old callers
    greeting      = sd.get('greeting', '')
    greeting_vis  = sd.get('greeting_visible', True)

    if mode == 'New':
        _draw_new(painter, w, h, p, display_score, greeting, greeting_vis)
    elif mode == 'Lotto':
        _draw_lotto(painter, w, h, p, display_score, target_score, greeting, greeting_vis)
    elif mode == 'Mega':
        _draw_mega(painter, w, h, p, display_score, target_score, greeting, greeting_vis)
    else:
        _draw_default(painter, w, h, p, display_score, greeting, greeting_vis)


# ---------------------------------------------------------------------------
# Mode: Default
# ---------------------------------------------------------------------------

def _draw_default(painter, w: float, h: float, p,
                  display_score, greeting: str, greeting_vis: bool):
    cx        = w / 2.0
    score_str = str(int(display_score))

    orb_r   = h * 0.115
    orb_gap = orb_r * 0.30
    n       = len(score_str)
    start_x = cx - (n * orb_r * 2 + (n - 1) * orb_gap) / 2
    orb_cy  = h * 0.34

    ring_color = getattr(p, 'score_lotto_ring_color', QColor(80, 220, 160))

    for i, ch in enumerate(score_str):
        ox = start_x + i * (orb_r * 2 + orb_gap) + orb_r
        oy = orb_cy
        orb_rect = QRectF(ox - orb_r, oy - orb_r, orb_r * 2, orb_r * 2)

        painter.setBrush(QBrush(QColor(20, 20, 20, 200)))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(orb_rect.adjusted(-4, -4, 4, 4))

        painter.setBrush(Qt.NoBrush)
        painter.setPen(QPen(ring_color, orb_r * 0.10))
        painter.drawEllipse(orb_rect)

        rg = QRadialGradient(
            QPointF(ox - orb_r * 0.2, oy - orb_r * 0.25), orb_r * 0.9)
        rg.setColorAt(0.0, QColor(255, 255, 255, 240))
        rg.setColorAt(0.6, QColor(200, 210, 210, 230))
        rg.setColorAt(1.0, QColor(140, 160, 160, 200))
        painter.setBrush(QBrush(rg))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(orb_rect)

        dig_font = QFont('Arial Black', int(orb_r * 1.05), QFont.Black)
        dig_fm   = QFontMetrics(dig_font)
        dig_w    = dig_fm.horizontalAdvance(ch)
        dig_x    = ox - dig_w / 2
        dig_y    = oy + dig_fm.ascent() / 2 - dig_fm.descent() / 2
        p._draw_text_with_outline(
            painter, dig_x, dig_y, ch, dig_font,
            QColor(245, 245, 245), QColor(30, 30, 30),
            False, QColor('#ffffff'), 0, int(orb_r * 0.10),
            use_cache=False)

        gloss = QRectF(ox - orb_r * 0.55, oy - orb_r * 0.80,
                       orb_r * 1.10, orb_r * 0.70)
        lg = QLinearGradient(gloss.topLeft(), gloss.bottomLeft())
        lg.setColorAt(0.0, QColor(255, 255, 255, 110))
        lg.setColorAt(1.0, QColor(255, 255, 255, 0))
        gpath = QPainterPath()
        gpath.addEllipse(gloss)
        painter.setClipPath(gpath)
        painter.fillRect(gloss, QBrush(lg))
        painter.setClipping(False)

    if greeting and greeting_vis:
        _draw_default_pill(painter, w, h, p, greeting, cx)


def _draw_default_pill(painter, w, h, p, greeting, cx):
    greet_font = QFont('Arial', int(h * 0.055), QFont.Bold)
    greet_font.setItalic(True)
    greet_fm   = QFontMetrics(greet_font)
    pad_x = h * 0.045; pad_y = h * 0.018
    text_w = greet_fm.horizontalAdvance(greeting)
    pill_w = text_w + pad_x * 2
    pill_h = greet_fm.height() + pad_y * 2
    pill_x = cx - pill_w / 2
    pill_y = h * 0.66
    pill_r = QRectF(pill_x, pill_y, pill_w, pill_h)
    radius = pill_h / 2

    painter.setBrush(QBrush(QColor(0, 0, 0, 120)))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(pill_r.adjusted(4, 4, 4, 4), radius, radius)

    lg2 = QLinearGradient(pill_r.topLeft(), pill_r.bottomLeft())
    lg2.setColorAt(0.0, QColor(70, 160, 255, 240))
    lg2.setColorAt(0.5, QColor(30, 100, 220, 240))
    lg2.setColorAt(1.0, QColor(10,  60, 180, 240))
    painter.setBrush(QBrush(lg2))
    painter.setPen(QPen(QColor(10, 30, 120), 3))
    painter.drawRoundedRect(pill_r, radius, radius)

    gloss2 = QRectF(pill_x + 6, pill_y + 4, pill_w - 12, pill_h * 0.42)
    lg3 = QLinearGradient(gloss2.topLeft(), gloss2.bottomLeft())
    lg3.setColorAt(0.0, QColor(255, 255, 255, 90))
    lg3.setColorAt(1.0, QColor(255, 255, 255, 0))
    gp2 = QPainterPath()
    gp2.addRoundedRect(gloss2, radius * 0.8, radius * 0.8)
    painter.fillPath(gp2, QBrush(lg3))

    text_x = cx - text_w / 2
    text_y = pill_y + pad_y + greet_fm.ascent()
    p._draw_text_with_outline(
        painter, text_x, text_y, greeting, greet_font,
        QColor(255, 255, 255), QColor(0, 30, 100),
        False, QColor('#ffffff'), 0, 3, use_cache=False)


# ---------------------------------------------------------------------------
# Mode: New  (Glassmorphic flat UI)
# ---------------------------------------------------------------------------

def _draw_new(painter, w: float, h: float, p,
              display_score, greeting: str, greeting_vis: bool):
    cx = w / 2.0
    cy = h / 2.0

    num_color    = getattr(p, 'score_new_num_color',      QColor('#ffffff'))
    greet_color  = getattr(p, 'score_new_greeting_color',  QColor('#e0e0e0'))
    accent_color = getattr(p, 'score_new_accent_color',    QColor('#00d5d5'))
    bg_color     = getattr(p, 'score_new_bg_color',        QColor(20, 20, 40, 200))
    base_font    = getattr(p, 'score_num_font', QFont('Arial', 80))
    font_fam     = base_font.family()
    num_size     = max(28, min(base_font.pointSize(), int(h * 0.13)))

    card_w = min(w * 0.65, 720.0)
    card_h = h * 0.48
    card_x = cx - card_w / 2
    card_y = cy - card_h / 2 - h * 0.03
    card_rect = QRectF(card_x, card_y, card_w, card_h)
    radius    = 24.0

    ar, ag, ab = accent_color.red(), accent_color.green(), accent_color.blue()
    r,  g,  b  = bg_color.red(),     bg_color.green(),     bg_color.blue()

    painter.setBrush(QBrush(QColor(0, 0, 0, 90)))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(card_rect.adjusted(6, 8, 6, 8), radius, radius)

    glass_lg = QLinearGradient(card_rect.topLeft(), card_rect.bottomLeft())
    glass_lg.setColorAt(0.0, QColor(r, g, b, 215))
    glass_lg.setColorAt(1.0, QColor(r, g, b, 170))
    painter.setBrush(QBrush(glass_lg))
    painter.setPen(QPen(QColor(ar, ag, ab, 160), 2))
    painter.drawRoundedRect(card_rect, radius, radius)

    gloss = QRectF(card_x + 8, card_y + 6, card_w - 16, card_h * 0.32)
    lg_g  = QLinearGradient(gloss.topLeft(), gloss.bottomLeft())
    lg_g.setColorAt(0.0, QColor(255, 255, 255, 60))
    lg_g.setColorAt(1.0, QColor(255, 255, 255, 0))
    gp = QPainterPath()
    gp.addRoundedRect(gloss, radius * 0.7, radius * 0.7)
    painter.fillPath(gp, QBrush(lg_g))

    bar_rect = QRectF(card_x, card_y, card_w, 5.0)
    bar_lg   = QLinearGradient(bar_rect.topLeft(), bar_rect.topRight())
    bar_lg.setColorAt(0.0, QColor(ar, ag, ab, 0))
    bar_lg.setColorAt(0.3, accent_color)
    bar_lg.setColorAt(0.7, accent_color)
    bar_lg.setColorAt(1.0, QColor(ar, ag, ab, 0))
    painter.setBrush(QBrush(bar_lg))
    painter.setPen(Qt.NoPen)
    painter.drawRoundedRect(bar_rect, radius, radius)

    lbl_font = QFont(font_fam, max(10, num_size // 4))
    lbl_font.setLetterSpacing(QFont.AbsoluteSpacing, 3)
    lbl_fm   = QFontMetrics(lbl_font)
    lbl_text = "SCORE"
    lbl_w    = lbl_fm.horizontalAdvance(lbl_text)
    lbl_x    = cx - lbl_w / 2
    lbl_y    = card_y + card_h * 0.22
    _draw_text_outlined(painter, lbl_x, lbl_y, lbl_text, lbl_font,
                        QColor(ar, ag, ab, 200), QColor(0, 0, 0, 120),
                        outline_thick=1)

    score_str = str(int(display_score))
    num_font  = QFont(font_fam, num_size, QFont.Bold)
    num_fm    = QFontMetrics(num_font)
    num_w     = num_fm.horizontalAdvance(score_str)
    num_x     = cx - num_w / 2
    num_y     = card_y + card_h * (0.54 if (greeting and greeting_vis) else 0.62)

    glow_rg = QRadialGradient(QPointF(cx, num_y - num_fm.ascent() * 0.4),
                               max(num_w * 0.65, 60))
    glow_rg.setColorAt(0.0, QColor(ar, ag, ab, 55))
    glow_rg.setColorAt(1.0, QColor(0, 0, 0, 0))
    painter.setBrush(QBrush(glow_rg))
    painter.setPen(Qt.NoPen)
    painter.drawEllipse(QPointF(cx, num_y - num_fm.ascent() * 0.4),
                        max(num_w * 0.65, 60), num_fm.height() * 0.65)

    _draw_text_outlined(painter, num_x, num_y, score_str, num_font,
                        num_color, QColor(0, 0, 0, 180), outline_thick=3)

    pts_font = QFont(font_fam, max(12, num_size // 4))
    pts_fm   = QFontMetrics(pts_font)
    pts_x    = cx + num_w / 2 + 8
    pts_y    = num_y
    _draw_text_outlined(painter, pts_x, pts_y, 'pts', pts_font,
                        QColor(ar, ag, ab, 200), QColor(0, 0, 0, 150),
                        outline_thick=2)

    div_y = card_y + card_h * 0.72
    painter.setPen(QPen(QColor(ar, ag, ab, 80), 1))
    painter.drawLine(QPointF(card_x + 30, div_y),
                     QPointF(card_x + card_w - 30, div_y))

    if greeting and greeting_vis:
        gr_size = max(14, num_size // 4)
        gr_font = QFont(font_fam, gr_size, QFont.Bold)
        gr_font.setItalic(True)
        gr_fm   = QFontMetrics(gr_font)
        gr_w    = gr_fm.horizontalAdvance(greeting)
        gr_x    = cx - gr_w / 2
        gr_y    = card_y + card_h * 0.90
        _draw_text_outlined(painter, gr_x, gr_y, greeting, gr_font,
                            greet_color, QColor(0, 0, 0, 180), outline_thick=2)


# ---------------------------------------------------------------------------
# Mode: Lotto
# ---------------------------------------------------------------------------

def _draw_lotto(painter, w: float, h: float, p,
                display_score, target_score, greeting: str, greeting_vis: bool):
    """
    Lotto balls.

    count_style  — "Default" | "Slot Machine" | "Random" | "Reveal"
                   Controls how the digit fills during the score count-up.

    num_animation — "None" | "Stamp" | "Scroll" | "Bounce"
                   Opening IN-animation on the ball group (no Flip in Lotto).
    """
    cx        = w / 2.0
    phase     = _anim_phase(p)
    target_str = str(int(target_score)) if target_score > 0 else '0'

    ball_diam = getattr(p, 'score_lotto_ball_size', 0)
    if ball_diam <= 0:
        ball_diam = int(h * 0.225)
    ball_r  = ball_diam / 2.0
    gap     = ball_r * 0.22
    n       = len(target_str)
    total_w = n * ball_diam + (n - 1) * gap
    start_x = cx - total_w / 2
    ball_cy = h * 0.36

    ball_fill   = getattr(p, 'score_lotto_ball_color',   QColor('#e53935'))
    ring_col    = getattr(p, 'score_lotto_ring_color',   QColor('#ffee58'))
    num_col     = getattr(p, 'score_lotto_num_color',    QColor('#ffffff'))
    font_fam    = getattr(p, 'score_lotto_font_family',  'Arial Black')
    count_style = getattr(p, 'score_lotto_count_style',  'Default')
    animation   = getattr(p, 'score_lotto_animation',    'None')
    show_ring   = getattr(p, 'score_lotto_show_ring',    True)
    show_band   = getattr(p, 'score_lotto_show_band',    True)

    # ── Count style: build the digit string to display ────────────────────
    disp_str = _build_count_str(target_str, display_score, target_score, count_style)

    # ── In-animation: offsets / transforms on the whole ball group ────────
    group_offset_y = 0.0
    group_scale    = 1.0

    if animation == 'Bounce':
        group_offset_y = _bounce_offset_y(phase, amplitude=0.035, h=h)
    elif animation == 'Stamp':
        group_scale = _stamp_scale(phase)
    elif animation == 'Scroll':
        group_offset_y = _scroll_offset_y(phase, h)

    painter.save()

    # Apply group transform if needed
    if group_scale != 1.0:
        tr = QTransform()
        tr.translate(cx, ball_cy)
        tr.scale(group_scale, group_scale)
        tr.translate(-cx, -ball_cy)
        painter.setTransform(tr, True)

    # Pad disp_str to same length as target_str so ball positions stay stable
    while len(disp_str) < n:
        disp_str = '0' + disp_str

    for i, ch in enumerate(disp_str):
        ox = start_x + i * (ball_diam + gap) + ball_r
        oy = ball_cy + group_offset_y
        orb_rect = QRectF(ox - ball_r, oy - ball_r, ball_diam, ball_diam)

        # Shadow
        painter.setBrush(QBrush(QColor(0, 0, 0, 130)))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(orb_rect.adjusted(4, 5, 4, 5))

        # Outer ring
        if show_ring:
            painter.setBrush(QBrush(ring_col))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(orb_rect.adjusted(-5, -5, 5, 5))

        # Ball fill
        rg = QRadialGradient(
            QPointF(ox - ball_r * 0.28, oy - ball_r * 0.32), ball_r * 0.95)
        rg.setColorAt(0.0, ball_fill.lighter(150))
        rg.setColorAt(0.55, ball_fill)
        rg.setColorAt(1.0, ball_fill.darker(160))
        painter.setBrush(QBrush(rg))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(orb_rect)

        # White band
        if show_band:
            band_h    = ball_r * 0.55
            band_rect = QRectF(ox - ball_r, oy - band_h / 2, ball_diam, band_h)
            band_path = QPainterPath()
            band_path.addEllipse(orb_rect)
            band_clip = QPainterPath()
            band_clip.addRect(band_rect)
            painter.fillPath(band_path.intersected(band_clip),
                             QBrush(QColor(255, 255, 255, 230)))

        # Digit — clipped to ball circle
        dig_size = max(10, int(ball_r * 1.10))
        dig_font = QFont(font_fam, dig_size, QFont.Black)
        dig_fm   = QFontMetrics(dig_font)
        dig_w    = dig_fm.horizontalAdvance(ch)
        dig_x    = ox - dig_w / 2
        dig_y    = oy + dig_fm.ascent() / 2 - dig_fm.descent() / 2

        clip_path = QPainterPath()
        clip_path.addEllipse(orb_rect)
        painter.save()
        painter.setClipPath(clip_path)
        _draw_text_outlined(painter, dig_x, dig_y, ch,
                            dig_font, num_col, QColor(0, 0, 0, 200), outline_thick=2)
        painter.restore()

        # Gloss (on top of digit)
        gloss = QRectF(ox - ball_r * 0.58, oy - ball_r * 0.82,
                       ball_r * 1.15, ball_r * 0.68)
        lg_g = QLinearGradient(gloss.topLeft(), gloss.bottomLeft())
        lg_g.setColorAt(0.0, QColor(255, 255, 255, 130))
        lg_g.setColorAt(1.0, QColor(255, 255, 255, 0))
        gp = QPainterPath()
        gp.addEllipse(gloss)
        painter.setClipPath(gp)
        painter.fillRect(gloss, QBrush(lg_g))
        painter.setClipping(False)

    painter.restore()

    if greeting and greeting_vis:
        _draw_lotto_banner(painter, w, h, p, greeting, cx,
                           ball_cy + ball_r)


def _draw_lotto_banner(painter, w, h, p, greeting, cx, orb_bottom_y):
    font_fam = getattr(p, 'score_lotto_font_family', 'Arial Black')
    num_col  = getattr(p, 'score_lotto_num_color',   QColor('#ffffff'))
    ring_col = getattr(p, 'score_lotto_ring_color',  QColor('#ffee58'))

    banner_y = orb_bottom_y + h * 0.04

    bn_font = QFont(font_fam, int(h * 0.048), QFont.Bold)
    bn_fm   = QFontMetrics(bn_font)
    pad_x = h * 0.038; pad_y = h * 0.016
    bw = bn_fm.horizontalAdvance(greeting) + pad_x * 2
    bh = bn_fm.height() + pad_y * 2
    bx = cx - bw / 2
    by = banner_y

    lg = QLinearGradient(QPointF(bx, by), QPointF(bx + bw, by))
    lg.setColorAt(0.0, ring_col.darker(130))
    lg.setColorAt(0.5, ring_col)
    lg.setColorAt(1.0, ring_col.darker(130))
    painter.setBrush(QBrush(lg))
    painter.setPen(QPen(QColor(0, 0, 0, 180), 2))
    painter.drawRoundedRect(QRectF(bx, by, bw, bh), bh / 2, bh / 2)

    txt_x = cx - bn_fm.horizontalAdvance(greeting) / 2
    txt_y = by + pad_y + bn_fm.ascent()
    _draw_text_outlined(painter, txt_x, txt_y, greeting, bn_font,
                        QColor(30, 20, 0), QColor(0, 0, 0, 100), outline_thick=1)


# ---------------------------------------------------------------------------
# Mode: Mega
# ---------------------------------------------------------------------------

def _draw_mega(painter, w: float, h: float, p,
               display_score, target_score, greeting: str, greeting_vis: bool):
    """
    Fullscreen BG + fancy number.

    count_style   — "Default" | "Slot Machine" | "Random" | "Reveal"
                    Controls digit fill during the count-up.

    num_animation — "None" | "Stamp" | "Scroll" | "Bounce" | "Flip"
                    Opening IN-animation on the number block.
    """
    cx    = w / 2.0
    phase = _anim_phase(p)
    target_str = str(int(target_score)) if target_score > 0 else '0'

    # ── One-shot timing for the greeting's fade-in ──────────────────────────
    # The glow, spikes, and star halo run on `phase`, a timer that loops
    # (score_mega_anim_phase wraps every ~4s). That's fine for ambient
    # sparkle, but using it for the greeting fade-in caused it to snap back
    # to invisible and fade in again every loop. This timer is wall-clock
    # based, starts only once the number finishes counting up, and never
    # repeats for the rest of the scoring session.
    now = time.time()
    if getattr(p, '_mega_score_session_target', None) != target_score:
        p._mega_score_session_target = target_score
        p._mega_number_done_time = None

    if display_score >= target_score and getattr(p, '_mega_number_done_time', None) is None:
        p._mega_number_done_time = now

    done_time = getattr(p, '_mega_number_done_time', None)

    # 1. Fullscreen background
    movie  = getattr(p, 'score_mega_bg_movie', None)
    pixmap = getattr(p, 'score_mega_bg_pixmap', None)
    if movie and not movie.currentPixmap().isNull():
        _draw_pixmap_fullscreen(painter, w, h, movie.currentPixmap())
    elif pixmap and not pixmap.isNull():
        _draw_pixmap_fullscreen(painter, w, h, pixmap)

    # 2. Vignette overlay
    pulse = 0.5 + 0.5 * math.sin(phase * math.pi * 2)
    vg = QRadialGradient(QPointF(cx, h * 0.44), max(w, h) * 0.55)
    vg.setColorAt(0.0, QColor(0, 0, 0, int(60 + 30 * pulse)))
    vg.setColorAt(0.6, QColor(0, 0, 0, int(90 + 20 * pulse)))
    vg.setColorAt(1.0, QColor(0, 0, 0, 180))
    painter.setBrush(QBrush(vg))
    painter.setPen(Qt.NoPen)
    painter.drawRect(QRectF(0, 0, w, h))

    # 3. Score number
    num_style   = getattr(p, 'score_mega_num_style',          'Gradient')
    font_fam    = getattr(p, 'score_mega_font_family',        'Arial Black')
    c1          = getattr(p, 'score_mega_num_color',          QColor('#ffffff'))
    c2          = getattr(p, 'score_mega_num_color2',         QColor('#ffcc00'))
    out_col     = getattr(p, 'score_mega_num_outline_color',  QColor('#000000'))
    out_thick   = getattr(p, 'score_mega_num_outline_thick',  6)
    count_style = getattr(p, 'score_mega_count_style',        'Default')
    animation   = getattr(p, 'score_mega_num_animation',      'None')

    # ── Count style: build the digit string ──────────────────────────────
    disp_str = _build_count_str(target_str, display_score, target_score, count_style)

    num_font = QFont(font_fam, 1, QFont.Black)
    num_size_pct = getattr(p, 'score_mega_num_size', 22) / 100.0
    num_font.setPixelSize(max(40, int(h * num_size_pct)))
    num_fm   = QFontMetrics(num_font)

    # Use boundingRect for true visual centering — avoids ascent/descent guesswork
    # We need a baseline y; derive it so the visual rect is centered at h * 0.45
    tight_rect = num_fm.boundingRect(disp_str)   # relative to baseline at (0,0)
    num_w      = tight_rect.width()
    num_h      = tight_rect.height()
    base_x     = cx - num_w / 2 - tight_rect.left()          # correct for left bearing
    # Center the visual rect vertically around h * 0.45
    base_y     = h * 0.45 - tight_rect.top() - num_h / 2

    # ── In-animation: offsets / transforms ───────────────────────────────
    anim_offset_y = 0.0
    anim_scale    = 1.0
    do_flip       = False

    if animation == 'Bounce':
        anim_offset_y = _bounce_offset_y(phase, amplitude=0.035, h=h)
    elif animation == 'Stamp':
        anim_scale = _stamp_scale(phase)
    elif animation == 'Scroll':
        anim_offset_y = _scroll_offset_y(phase, h)
    elif animation == 'Flip':
        do_flip = True

    num_x = base_x
    num_y = base_y + anim_offset_y

    # ── Rainbow blinking star halo ────────────────────────────────────────
    vis_cx = cx
    vis_cy = num_y + tight_rect.top() + num_h / 2

    # Rainbow hue cycles continuously, pastel/light saturation
    hue        = (phase * 360.0) % 360.0
    star_color = QColor.fromHsvF(hue / 360.0, 0.55, 1.0)

    # Blink: fast pulsing alpha (2× the phase frequency for a twinkle feel)
    blink      = 0.5 + 0.5 * math.sin(phase * math.pi * 4)
    star_alpha = int(120 + 100 * blink)

    # Soft radial glow — gradient radius is glow_r, rect is 3× larger so the
    # fade reaches alpha=0 well before any rect boundary is painted
    glow_r  = num_w * 0.82
    glow_rg = QRadialGradient(QPointF(vis_cx, vis_cy), glow_r)
    glow_rg.setColorAt(0.0,  QColor(star_color.red(), star_color.green(),
                                    star_color.blue(), star_alpha))
    glow_rg.setColorAt(0.45, QColor(star_color.red(), star_color.green(),
                                    star_color.blue(), star_alpha // 5))
    glow_rg.setColorAt(0.75, QColor(0, 0, 0, 0))
    glow_rg.setColorAt(1.0,  QColor(0, 0, 0, 0))
    painter.setBrush(QBrush(glow_rg))
    painter.setPen(Qt.NoPen)
    pad = glow_r * 3.0    # rect is much larger than gradient — edge is never reached
    painter.drawRect(QRectF(vis_cx - pad, vis_cy - pad, pad * 2, pad * 2))

    # Star spikes — 8-point star, slow spin, soft feathered beams
    spike_l     = num_h * (0.62 + 0.12 * blink)
    star_rotate = (phase * 45.0) % 360.0

    painter.save()
    painter.translate(vis_cx, vis_cy)
    painter.rotate(star_rotate)

    spike_tip = QColor(255, 255, 255, min(255, star_alpha + 60))

    for angle in range(0, 360, 45):
        painter.save()
        painter.rotate(angle)

        # Gradient radius = spike_l * 0.6; rect is 4× wider and 2× taller
        # so the gradient dissolves to zero before touching any edge
        rg = QRadialGradient(QPointF(0, -spike_l * 0.5), spike_l * 0.6)
        rg.setFocalPoint(QPointF(0, -spike_l * 0.85))
        rg.setColorAt(0.0,  spike_tip)
        rg.setColorAt(0.22, QColor(star_color.red(), star_color.green(),
                                   star_color.blue(), int(star_alpha * 0.5)))
        rg.setColorAt(0.65, QColor(0, 0, 0, 0))
        rg.setColorAt(1.0,  QColor(0, 0, 0, 0))

        painter.setBrush(QBrush(rg))
        painter.setPen(Qt.NoPen)
        # Rect is much larger than the gradient radius — no boundary ever shows
        painter.drawRect(QRectF(-spike_l * 2.0, -spike_l * 2.0,
                                 spike_l * 4.0,  spike_l * 4.0))

        painter.restore()

    # Bright center dot
    center_r = num_h * 0.045
    cg = QRadialGradient(QPointF(0, 0), center_r * 2.0)
    cg.setColorAt(0.0,  QColor(255, 255, 255, 240))
    cg.setColorAt(0.35, QColor(star_color.red(), star_color.green(),
                               star_color.blue(), 120))
    cg.setColorAt(0.7,  QColor(0, 0, 0, 0))
    cg.setColorAt(1.0,  QColor(0, 0, 0, 0))
    painter.setBrush(QBrush(cg))
    painter.setPen(Qt.NoPen)
    d = center_r * 6.0   # rect much larger than gradient radius
    painter.drawRect(QRectF(-d, -d, d * 2, d * 2))

    painter.restore()
    # ─────────────────────────────────────────────────────────────────────

    painter.save()
    skip_num = False

    # Pivot for Stamp/Flip is the visual center of the glyph block
    pivot_y = num_y + tight_rect.top() + num_h / 2

    if do_flip:
        skip_num = _flip_transform(painter, cx, pivot_y, phase)
    elif anim_scale != 1.0:
        tr = QTransform()
        tr.translate(cx, pivot_y)
        tr.scale(anim_scale, anim_scale)
        tr.translate(-cx, -pivot_y)
        painter.setTransform(tr, True)

    if not skip_num:
        if num_style == 'Gradient':
            _draw_text_gradient(painter, num_x, num_y, disp_str, num_font,
                                c1, c2, out_col, outline_thick=out_thick)
        elif num_style == 'Beveled':
            _draw_text_beveled(painter, num_x, num_y, disp_str, num_font,
                               c1, out_col, outline_thick=out_thick)
        else:
            _draw_text_outlined(painter, num_x, num_y, disp_str, num_font,
                                c1, out_col, outline_thick=out_thick)

    painter.restore()

    # 4. Greeting
    if greeting and greeting_vis:
        gr_col  = getattr(p, 'score_mega_greeting_color', QColor('#ffee58'))
        gr_size = int(h * 0.058)
        gr_font = QFont(font_fam, gr_size, QFont.Bold)
        gr_font.setItalic(True)
        gr_fm   = QFontMetrics(gr_font)
        gr_w    = gr_fm.horizontalAdvance(greeting)
        gr_x    = cx - gr_w / 2
        gr_y    = h * 0.74

        greeting_fade_dur = 0.5  # short, one-shot fade-in — does not loop
        if done_time is not None:
            since_done = now - done_time
            greeting_alpha = min(1.0, since_done / greeting_fade_dur) if greeting_fade_dur > 0 else 1.0
        else:
            greeting_alpha = 0.0  # number hasn't landed yet — stay hidden
        anim_alpha = int(255 * max(0.0, greeting_alpha))
        fade_col   = QColor(gr_col.red(), gr_col.green(), gr_col.blue(), anim_alpha)
        fade_out   = QColor(0, 0, 0, int(200 * anim_alpha / 255))

        _draw_text_outlined(painter, gr_x, gr_y, greeting, gr_font,
                            fade_col, fade_out, outline_thick=3)


def _draw_pixmap_fullscreen(painter, w: float, h: float, pixmap):
    src_rect = QRectF(pixmap.rect())
    src_w = pixmap.width()
    src_h = pixmap.height()
    if src_w == 0 or src_h == 0:
        return
    scale = max(w / src_w, h / src_h)
    dst_w = src_w * scale
    dst_h = src_h * scale
    off_x = (w - dst_w) / 2
    off_y = (h - dst_h) / 2
    painter.drawPixmap(QRectF(off_x, off_y, dst_w, dst_h), pixmap, src_rect)


# ---------------------------------------------------------------------------
# Settings integration
# ---------------------------------------------------------------------------

def apply_score_settings(painter_obj, settings: dict):
    """
    Called from SettingsDialog.accept() or on_settings_applied().
    Writes all score-mode fields onto the painter widget.
    """
    def qc(key, default='#ffffff'):
        val = settings.get(key, default)
        if isinstance(val, QColor):
            return val
        try:
            c = QColor(val)
            return c if c.isValid() else QColor(default)
        except Exception:
            return QColor(default)

    painter_obj.score_display_mode = settings.get('score_display_mode', 'Default')

    # New mode
    painter_obj.score_new_num_color      = qc('score_new_num_color',      '#ffffff')
    painter_obj.score_new_greeting_color = qc('score_new_greeting_color', '#e0e0e0')
    painter_obj.score_new_accent_color   = qc('score_new_accent_color',   '#00d5d5')
    painter_obj.score_new_bg_color       = qc('score_new_bg_color',       '#14142860')

    # Lotto mode
    painter_obj.score_lotto_ball_size    = int(settings.get('score_lotto_ball_size', 0))
    painter_obj.score_lotto_ball_color   = qc('score_lotto_ball_color',   '#e53935')
    painter_obj.score_lotto_ring_color   = qc('score_lotto_ring_color',   '#ffee58')
    painter_obj.score_lotto_num_color    = qc('score_lotto_num_color',    '#ffffff')
    painter_obj.score_lotto_font_family  = settings.get('score_lotto_font_family', 'Arial Black')
    painter_obj.score_lotto_count_style  = settings.get('score_lotto_count_style',  'Default')
    painter_obj.score_lotto_animation    = settings.get('score_lotto_animation',    'None')
    painter_obj.score_lotto_show_ring    = bool(settings.get('score_lotto_show_ring', True))
    painter_obj.score_lotto_show_band    = bool(settings.get('score_lotto_show_band', True))

    # Mega mode
    painter_obj.score_mega_num_style         = settings.get('score_mega_num_style', 'Gradient')
    painter_obj.score_mega_num_color         = qc('score_mega_num_color',         '#ffffff')
    painter_obj.score_mega_num_color2        = qc('score_mega_num_color2',        '#ffcc00')
    painter_obj.score_mega_num_outline_color = qc('score_mega_num_outline_color', '#000000')
    painter_obj.score_mega_num_outline_thick = int(settings.get('score_mega_num_outline_thick', 6))
    painter_obj.score_mega_font_family       = settings.get('score_mega_font_family', 'Arial Black')
    painter_obj.score_mega_num_size          = int(settings.get('score_mega_num_size', 22))
    painter_obj.score_mega_greeting_color    = qc('score_mega_greeting_color', '#ffee58')
    painter_obj.score_mega_count_style       = settings.get('score_mega_count_style',  'Default')
    painter_obj.score_mega_num_animation     = settings.get('score_mega_num_animation', 'None')

    new_path = settings.get('score_mega_bg_image_path', '')
    old_path = getattr(painter_obj, 'score_mega_bg_image_path', '')
    painter_obj.score_mega_bg_image_path = new_path

    if new_path != old_path:
        _reload_mega_bg(painter_obj, new_path)

    if not hasattr(painter_obj, 'score_mega_anim_phase'):
        painter_obj.score_mega_anim_phase = 0.0


def _reload_mega_bg(painter_obj, path: str):
    try:
        from PyQt5.QtGui import QMovie as _QMovie
    except ImportError:
        _QMovie = None

    painter_obj.score_mega_bg_pixmap = None
    painter_obj.score_mega_bg_movie  = None

    if not path:
        return

    import os
    if not os.path.exists(path):
        return

    if _QMovie and path.lower().endswith('.gif'):
        movie = _QMovie(path)
        movie.start()
        painter_obj.score_mega_bg_movie = movie
    else:
        px = QPixmap(path)
        if not px.isNull():
            painter_obj.score_mega_bg_pixmap = px


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

SCORE_DEFAULTS = {
    'score_display_mode':            'Default',

    'score_new_num_color':           '#ffffff',
    'score_new_greeting_color':      '#e0e0e0',
    'score_new_accent_color':        '#00d5d5',
    'score_new_bg_color':            '#141428',

    'score_lotto_ball_size':         0,
    'score_lotto_ball_color':        '#e53935',
    'score_lotto_ring_color':        '#ffee58',
    'score_lotto_show_ring':         True,
    'score_lotto_show_band':         True,
    'score_lotto_num_color':         '#ffffff',
    'score_lotto_font_family':       'Arial Black',
    'score_lotto_count_style':       'Default',
    'score_lotto_animation':         'None',

    'score_mega_num_style':          'Gradient',
    'score_mega_num_color':          '#ffffff',
    'score_mega_num_color2':         '#ffcc00',
    'score_mega_num_outline_color':  '#000000',
    'score_mega_num_outline_thick':  6,
    'score_mega_font_family':        'Arial Black',
    'score_mega_num_size':           22,
    'score_mega_greeting_color':     '#ffee58',
    'score_mega_bg_image_path':      '',
    'score_mega_count_style':        'Default',
    'score_mega_num_animation':      'None',
}