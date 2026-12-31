import re
import os 
from megaoke.media.audio import get_output_names
from PyQt5.QtWidgets import QSizePolicy
import json
from megaoke.core.config import (
    APP_ROOT, HAVE_VLC, NEW_SONGS_PATH, RANKING_PATH, get_default_ui_font_family,
)
from typing import Dict, List
from megaoke.core.licensing import get_hwid, LicenseManager
from megaoke.services.diagnostics import DiagnosticDialog
from megaoke.ui.changelogs import ChangelogDialog
import datetime
try:
    from megaoke.ui.dotmatrix_display import DotMatrixDisplay
except Exception as _dm_err:     # keep the old VFD readout as a fallback
    print(f"[DotMatrix] unavailable, using VFD: {_dm_err}")
    DotMatrixDisplay = None

try:
    import cv2 as _cv2_dialogs
    _HAVE_CV2_DIALOGS = True
except ImportError:
    _cv2_dialogs = None
    _HAVE_CV2_DIALOGS = False

from PyQt5.QtCore import QThread, pyqtSignal as _pyqtSignal

def _get_camera_device_names():
    """
    Returns a dict mapping device index -> human-readable name.
    Tries platform-specific APIs first; falls back to empty dict so callers
    can use a generic "Camera N" label instead.

    Windows: uses pygrabber (DirectShow enumeration) when available, then
             falls back to the Windows Media Foundation device list via the
             mf (Media Foundation) backend string embedded in OpenCV.
    Other platforms: returns {} so the caller falls back to "Camera N".
    """
    names: dict = {}
    import sys as _sys
    if _sys.platform != "win32":
        return names

    # --- Attempt 1: pygrabber (pip install pygrabber) ---
    try:
        from pygrabber.dshow_graph import FilterGraph
        graph = FilterGraph()
        device_list = graph.get_input_device_filter_names()
        for idx, name in enumerate(device_list):
            names[idx] = name
        return names
    except Exception:
        pass

    # --- Attempt 2: Windows Media Foundation via comtypes / wmi ---
    try:
        import wmi
        c = wmi.WMI()
        for idx, dev in enumerate(c.Win32_PnPEntity(PNPClass="Camera")):
            names[idx] = dev.Name
        if names:
            return names
    except Exception:
        pass

    return names


class _CameraScanner(QThread):
    """
    Scans capture device indices in a background thread to avoid blocking
    the settings dialog UI.  Emits scan_done(list_of_(index, label)) when
    finished.  Labels use the real device name when it can be resolved;
    otherwise falls back to "Camera N".
    """
    scan_done = _pyqtSignal(list)   # [(device_index, label), …]

    def __init__(self, max_test=6, parent=None):
        super().__init__(parent)
        self.max_test = max_test

    def run(self):
        found = []
        if not _HAVE_CV2_DIALOGS:
            self.scan_done.emit(found)
            return

        # Resolve real device names once before probing indices
        device_names = _get_camera_device_names()

        for i in range(self.max_test):
            try:
                # CAP_DSHOW is much faster to open/probe on Windows
                backend = _cv2_dialogs.CAP_DSHOW if hasattr(_cv2_dialogs, 'CAP_DSHOW') else _cv2_dialogs.CAP_ANY
                cap = _cv2_dialogs.VideoCapture(i, backend)
                if cap.isOpened():
                    # Use real name when available, fall back to generic label
                    name = device_names.get(i, f"Camera {i}")
                    label = f"[{i}] {name}"
                    found.append((i, label))
                    cap.release()
            except Exception:
                pass
        self.scan_done.emit(found)
from PyQt5.QtWidgets import (QApplication, QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                             QGridLayout, QLabel, QFrame, QShortcut, QDialog, QGroupBox,
                             QLineEdit, QMessageBox, QTabWidget, QListWidget, QListWidgetItem,
                             QTableWidget, QAbstractItemView, QHeaderView, QTableWidgetItem,
                             QSpinBox, QDoubleSpinBox, QComboBox, QFileDialog, QDialogButtonBox, QFormLayout,
                             QScrollArea, QCheckBox, QFontComboBox, QColorDialog, QRadioButton, QMenu,
                             QGraphicsOpacityEffect, QTextEdit, QStackedWidget)

from PyQt5.QtGui import (QFont, QIcon, QKeySequence, QKeyEvent, QColor, QPixmap, QPainter,
                          QPainterPath, QFontMetrics, QPalette)
from PyQt5.QtCore import Qt, QSize, QTimer, QEvent, QThread, pyqtSignal as _pyqtSignal
from megaoke.resources import resources_rc

class _MidiNamesWorker(QThread):
    """Queries MIDI output names off the UI thread to avoid blocking the Settings dialog."""
    names_ready = _pyqtSignal(list)

    def run(self):
        try:
            from megaoke.media.audio import get_output_names
            names = get_output_names()
        except Exception:
            names = []
        self.names_ready.emit(names)

class _OutlineLabel(QLabel):
    """QLabel that draws a solid text outline using QPainter strokes."""
    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._outline_color = QColor("#000000")
        self._outline_width = 0  # 0 = no outline
        self._text_color = QColor("#ffffff")
        self._no_wrap = False   # set True to force single-line rendering

    def set_preview_style(self, text_color, outline_color, outline_width, font, alignment):
        self._text_color = text_color
        self._outline_color = outline_color
        self._outline_width = outline_width
        self.setFont(font)
        self.setAlignment(alignment)
        self.update()

    def paintEvent(self, event):
        if self._outline_width <= 0:
            super().paintEvent(event)
            return
        from PyQt5.QtGui import QPen
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)

        rect = self.rect()
        text = self.text()
        fnt = self.font()
        align = self.alignment()

        path = QPainterPath()
        fm = QFontMetrics(fnt)
        if self._no_wrap:
            lines = [text]
        else:
            lines = []
            words = text.split()
            cur = ""
            for w in words:
                test = (cur + " " + w).strip()
                if fm.horizontalAdvance(test) <= rect.width() - 8:
                    cur = test
                else:
                    if cur:
                        lines.append(cur)
                    cur = w
            if cur:
                lines.append(cur)
            if not lines:
                lines = [text]

        line_h = fm.height()
        total_h = line_h * len(lines)
        y_start = (rect.height() - total_h) // 2 + fm.ascent()

        for i, line in enumerate(lines):
            lw = fm.horizontalAdvance(line)
            if align & Qt.AlignHCenter:
                x = (rect.width() - lw) // 2
            elif align & Qt.AlignRight:
                x = rect.width() - lw - 4
            else:
                x = 4
            path.addText(x, y_start + i * line_h, fnt, line)

        from PyQt5.QtGui import QPen
        painter.setPen(QPen(self._outline_color, self._outline_width * 2,
                            Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

        painter.setPen(Qt.NoPen)
        painter.setBrush(self._text_color)
        painter.drawPath(path)
        painter.end()


class LyricAnimPreviewWidget(QWidget):
    """
    Live animation preview for the Lyrics > Animation settings tab.

    Correct karaoke behavior:
      STEADY STATE  : Line 1 (highlight color, top) + Line 2 (highlight color, bottom)
                      — both lines are highlighted because they are the current active pair.
      ON TRANSITION : Both Line 1 AND Line 2 are replaced simultaneously.
                      New Line 1 animates into the top position,
                      New Line 2 animates into the bottom position,
                      using the exact same transition effect at the same time.
    In 4-line mode the two lines above are shown dimmed (already-sung context).
    """

    _BUDGET = {
        'Fade In':          15,
        'Slide Up':         15,
        'Crossfade':        15,
        'Flip':             20,
        'Squeeze':          20,
        'CRT TV':           20,
        'Push Up':          16,
        'Pop Bounce':       24,
        'Left Right Slide': 28,
        'Wipe':             40,
        'Cut':              1,
    }

    _RANDOM_POOL = [
        'Fade In', 'Crossfade', 'Slide Up', 'Push Up', 'Wipe',
        'Left Right Slide', 'Flip', 'Squeeze', 'Pop Bounce', 'CRT TV', 'Cut',
    ]

    # Four sample lyric lines — displayed in pairs, cycling every transition
    # Pair A = lines[0], lines[1]   Pair B = lines[2], lines[3]
    _LINES = [
        "Kantahan to the Max,",
        "Enjoy Karaoke!",
        "With Megaoke!",
        "i-MEGA mo na Yan!",
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(140)
        self.setMinimumWidth(300)

        self._mode          = 'Off'
        self._active_mode   = 'Off'
        self._frame         = 0
        self._frames_total  = 15
        self._running       = False
        # _generation: 0 = showing pair A, 1 = showing pair B, 2 = pair A, …
        self._generation    = 0

        # Shared animation params (both lines animate identically)
        self._alpha         = 255
        self._old_alpha     = 255
        self._offset_y      = 0.0
        self._offset_x      = 0.0
        self._scale_y       = 1.0
        self._scale_x       = 1.0
        self._flip_phase    = 2
        self._slide_dir     = 1
        self._wipe_dir      = 'L2R'

        # Config synced from SettingsDialog
        self._is_4lines        = False
        self._outline_enabled  = True
        self._outline_width    = 2
        self._outline_color    = QColor('#000000')
        self._hl_outline_color = QColor('#ffffff')

        self._base_color = QColor('#ffffff')
        self._hl_color   = QColor('#ffff00')

        self._font_family = 'Arial'
        self._font_pt     = 20
        self._font_bold   = True
        self._font_italic = False

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(16)
        self._tick_timer.timeout.connect(self._step)

        self._loop_timer = QTimer(self)
        self._loop_timer.setSingleShot(True)
        self._loop_timer.timeout.connect(self._start_transition)

    # ── public API ────────────────────────────────────────────────────

    def set_mode(self, mode: str):
        self._mode = mode
        self._tick_timer.stop()
        self._loop_timer.stop()
        self._reset_state()
        self.update()
        if mode != 'Off':
            self._loop_timer.start(600)

    def set_colors(self, base: QColor, highlight: QColor):
        self._base_color = base
        self._hl_color   = highlight
        self.update()

    def set_font(self, font: QFont):
        self._font_family = font.family()
        self._font_bold   = font.bold()
        self._font_italic = font.italic()
        self._font_pt     = max(8, font.pointSize())
        self.update()

    def set_line_mode(self, is_4lines: bool):
        self._is_4lines = is_4lines
        self.setMinimumHeight(200 if is_4lines else 140)
        self.update()

    def set_outline(self, enabled: bool, width: int,
                    base_outline: QColor, hl_outline: QColor):
        self._outline_enabled  = enabled
        self._outline_width    = width
        self._outline_color    = base_outline
        self._hl_outline_color = hl_outline
        self.update()

    def stop(self):
        self._tick_timer.stop()
        self._loop_timer.stop()

    # ── helpers ───────────────────────────────────────────────────────

    def _make_font(self):
        lines   = 4 if self._is_4lines else 2
        h_avail = max(60, self.height() - 16)
        h_per   = h_avail / (lines + 0.5)
        auto_pt = max(9, int(h_per / 1.45))
        pt      = min(self._font_pt, auto_pt)
        f = QFont(self._font_family, pt)
        f.setBold(self._font_bold)
        f.setItalic(self._font_italic)
        return f

    def _current_pair(self):
        """Return (line1_text, line2_text) for the currently SHOWING pair."""
        base = (self._generation % 2) * 2
        return self._LINES[base % 4], self._LINES[(base + 1) % 4]

    def _incoming_pair(self):
        """Return (line1_text, line2_text) for the pair ANIMATING IN."""
        base = ((self._generation + 1) % 2) * 2
        return self._LINES[base % 4], self._LINES[(base + 1) % 4]

    def _context_lines(self):
        """Return (ctx_upper, ctx_lower) for 4-line mode (already-sung lines above)."""
        # These are the two lines from the pair before _current_pair
        base = ((self._generation + 1) % 2) * 2   # same as incoming (cycles)
        return self._LINES[base % 4], self._LINES[(base + 1) % 4]

    def _start_transition(self):
        import random as _r
        m = (_r.choice(self._RANDOM_POOL) if self._mode == 'Random' else self._mode)
        if m == 'Off':
            self._reset_state()
            self.update()
            return

        self._active_mode  = m
        self._frames_total = self._BUDGET.get(m, 15)
        self._frame        = 0
        self._running      = True

        self._alpha        = 0
        self._old_alpha    = 255
        self._offset_y     = 0.0
        self._offset_x     = 0.0
        self._scale_y      = 0.0 if m in ('Flip', 'Squeeze', 'Pop Bounce') else 1.0
        self._scale_x      = 0.0 if m == 'CRT TV' else 1.0
        self._flip_phase   = 2

        if m == 'Push Up':
            self._offset_y = float(self.height())
            self._alpha    = 255
        elif m == 'Slide Up':
            self._offset_y = max(30.0, self.height() * 0.22)
        elif m == 'Left Right Slide':
            self._offset_x = float(self.width()) * self._slide_dir
            self._slide_dir *= -1
        elif m == 'Wipe':
            self._offset_x = 0.0
            self._alpha    = 255
            import random as _r2
            self._wipe_dir = _r2.choice(['L2R', 'R2L', 'T2B', 'B2T'])
        elif m == 'Cut':
            self._alpha = 255

        if not self._tick_timer.isActive():
            self._tick_timer.start()

    def _reset_state(self):
        self._running    = False
        self._frame      = 0
        self._alpha      = 255
        self._old_alpha  = 0
        self._offset_y   = 0.0
        self._offset_x   = 0.0
        self._scale_y    = 1.0
        self._scale_x    = 1.0
        self._flip_phase = 2

    def _step(self):
        import math as _math
        m      = self._active_mode
        FRAMES = self._frames_total
        self._frame = min(FRAMES, self._frame + 1)
        t    = self._frame / FRAMES
        ease = 1.0 - (1.0 - t) ** 2

        if m == 'Fade In':
            self._alpha = int(ease * 255)
        elif m == 'Slide Up':
            self._alpha    = min(255, int(ease * 255))
            init           = max(30.0, self.height() * 0.22)
            self._offset_y = max(0.0, init * (1.0 - ease))
        elif m == 'Crossfade':
            self._alpha     = int(ease * 255)
            self._old_alpha = 255 - self._alpha
        elif m == 'Flip':
            # Old line is cut instantly; only the new line animates in.
            self._scale_y = ease
            self._alpha   = 255
        elif m == 'Squeeze':
            # Old line is cut instantly; only the new line animates in.
            self._scale_y = ease
            self._alpha   = 255
        elif m == 'Push Up':
            self._alpha    = 255
            self._offset_y = max(0.0, float(self.height()) * (1.0 - ease))
        elif m == 'Pop Bounce':
            decay         = _math.exp(-t * 4.5)
            spring        = 1.0 - decay * _math.cos(t * _math.pi * 3.5)
            self._scale_y = max(0.0, spring)
            self._alpha   = 255
        elif m == 'Left Right Slide':
            e3             = 1.0 - (1.0 - t) ** 3
            sign           = 1 if self._offset_x >= 0 else -1
            self._offset_x = sign * float(self.width()) * (1.0 - e3)
            self._alpha    = min(255, int((t / 0.3) * 255))
        elif m == 'CRT TV':
            self._scale_x = ease
            self._alpha   = int(ease * 255)
        elif m == 'Wipe':
            self._offset_x = t * t * (3.0 - 2.0 * t)
            self._alpha    = 255
        elif m == 'Cut':
            self._alpha = 255

        if self._frame >= FRAMES:
            self._tick_timer.stop()
            # Advance to the next pair
            self._generation += 1
            self._reset_state()
            self._loop_timer.start(900)

        self.update()

    # ── painting ──────────────────────────────────────────────────────

    def paintEvent(self, event):
        from PyQt5.QtGui import QPainter, QPen, QPainterPath, QFontMetrics
        from PyQt5.QtCore import Qt

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        p.fillRect(self.rect(), QColor('#111111'))

        w   = self.width()
        h   = self.height()
        fnt = self._make_font()
        fm  = QFontMetrics(fnt)
        lh  = fm.height()
        gap = max(2, int(lh * 0.18))
        ow  = self._outline_width if self._outline_enabled else 0

        def _draw_line(txt, cx, cy, color, alpha=255, outline_col=None,
                       scale_y=1.0, scale_x=1.0, clip_frac=None, clip_dir='L2R', offs_x=0.0):
            if not txt:
                return
            col = QColor(color)
            col.setAlpha(max(0, min(255, int(alpha))))
            tw  = fm.horizontalAdvance(txt)
            tx  = cx - tw / 2 + offs_x
            ty  = cy + fm.ascent() - lh / 2
            path = QPainterPath()
            path.addText(tx, ty, fnt, txt)

            p.save()
            if abs(scale_y - 1.0) > 0.001:
                p.translate(0.0, cy)
                p.scale(1.0, max(0.001, scale_y))
                p.translate(0.0, -cy)
            if abs(scale_x - 1.0) > 0.001:
                p.translate(cx, 0.0)
                p.scale(max(0.001, scale_x), 1.0)
                p.translate(-cx, 0.0)
            if clip_frac is not None:
                if clip_dir in ('L2R', 'R2L'):
                    cw = int(clip_frac * w)
                    cx0 = 0 if clip_dir == 'L2R' else (w - cw)
                    p.setClipRect(cx0, 0, cw, h)
                else:
                    ch = int(clip_frac * h)
                    cy0 = 0 if clip_dir == 'T2B' else (h - ch)
                    p.setClipRect(0, cy0, w, ch)
            if ow > 0 and outline_col is not None:
                oc = QColor(outline_col)
                oc.setAlpha(max(0, min(255, int(alpha))))
                p.setPen(QPen(oc, ow * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                p.setBrush(Qt.NoBrush)
                p.drawPath(path)
            p.setPen(Qt.NoPen)
            p.setBrush(col)
            p.drawPath(path)
            p.restore()

        # ── Compute Y positions ───────────────────────────────────────
        # 2-line mode:  [cy1] Line 1 (highlight)
        #               [cy2] Line 2 (highlight)
        #
        # 4-line mode:  [cy_ca] context line A (dim, already sung)
        #               [cy_cb] context line B (dim, already sung)
        #               [cy1]   Line 1 (highlight)  ← transitions here
        #               [cy2]   Line 2 (highlight)  ← transitions here
        if self._is_4lines:
            total_h = 4 * lh + 3 * gap
            y0      = (h - total_h) // 2 + lh // 2
            cy_ca   = y0
            cy_cb   = y0 + lh + gap
            cy1     = y0 + 2 * (lh + gap)
            cy2     = y0 + 3 * (lh + gap)
        else:
            total_h = 2 * lh + gap
            y0      = (h - total_h) // 2 + lh // 2
            cy1     = y0
            cy2     = y0 + lh + gap

        # Current pair = fully highlighted, both lines shown in hl_color
        cur1, cur2 = self._current_pair()
        # Incoming pair = the NEW lines that transition IN
        inc1, inc2 = self._incoming_pair()
        # Context = lines shown dimly above in 4-line mode
        ctx_a, ctx_b = self._context_lines()

        m = self._active_mode

        # ── 4-line context (always static, drawn first / behind) ──────
        if self._is_4lines:
            dim = QColor(self._base_color)
            _draw_line(ctx_a, w // 2, cy_ca, dim, 130,
                       outline_col=self._outline_color)
            _draw_line(ctx_b, w // 2, cy_cb, dim, 160,
                       outline_col=self._outline_color)

        # ── STEADY STATE (no animation running) ──────────────────────
        # Both Line 1 and Line 2 shown in highlight color.
        if not self._running or m == 'Off':
            _draw_line(cur1, w // 2, cy1, self._hl_color, 255,
                       outline_col=self._hl_outline_color)
            _draw_line(cur2, w // 2, cy2, self._hl_color, 255,
                       outline_col=self._hl_outline_color)
            p.end()
            return

        # ── TRANSITION: both lines animate in simultaneously ──────────
        # Helper: draw ONE line with the current animation state.
        # cy = target Y position for that line (cy1 or cy2).

        def _draw_animated(new_txt, old_txt, cy):
            if m == 'Crossfade':
                _draw_line(old_txt, w // 2, cy, self._hl_color, self._old_alpha,
                           outline_col=self._hl_outline_color)
                _draw_line(new_txt, w // 2, cy, self._hl_color, self._alpha,
                           outline_col=self._hl_outline_color)

            elif m in ('Flip', 'Squeeze', 'Pop Bounce'):
                # Old line is cut out instantly; only the new line animates in.
                _draw_line(new_txt, w // 2, cy, self._hl_color, 255,
                           outline_col=self._hl_outline_color,
                           scale_y=max(0.001, self._scale_y))

            elif m == 'CRT TV':
                _draw_line(new_txt, w // 2, cy, self._hl_color, self._alpha,
                           outline_col=self._hl_outline_color,
                           scale_x=max(0.001, self._scale_x))

            elif m == 'Wipe':
                _draw_line(new_txt, w // 2, cy, self._hl_color, 255,
                           outline_col=self._hl_outline_color,
                           clip_frac=self._offset_x, clip_dir=self._wipe_dir)

            elif m == 'Cut':
                _draw_line(new_txt, w // 2, cy, self._hl_color, 255,
                           outline_col=self._hl_outline_color)

            elif m == 'Left Right Slide':
                _draw_line(new_txt, w // 2, cy, self._hl_color, self._alpha,
                           outline_col=self._hl_outline_color,
                           offs_x=self._offset_x)

            elif m in ('Slide Up', 'Push Up'):
                # Line slides up into cy from below
                _draw_line(new_txt, w // 2, cy + int(self._offset_y),
                           self._hl_color, self._alpha,
                           outline_col=self._hl_outline_color)

            else:
                # Fade In (and any unknown mode)
                _draw_line(new_txt, w // 2, cy, self._hl_color, self._alpha,
                           outline_col=self._hl_outline_color)

        # Draw both animated lines using the same params
        _draw_animated(inc1, cur1, cy1)
        _draw_animated(inc2, cur2, cy2)

        p.end()

    def showEvent(self, event):
        super().showEvent(event)
        if self._mode != 'Off':
            self._loop_timer.start(400)

    def hideEvent(self, event):
        super().hideEvent(event)
        self._tick_timer.stop()
        self._loop_timer.stop()


class ActivationDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Activate MegaOke")
        self.resize(450, 400) # Slightly larger for readability

        layout = QVBoxLayout(self)

        # License Status Section
        status_group = QGroupBox("Current Status")
        status_layout = QVBoxLayout(status_group)

        self.status_label = QLabel("Checking...")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setFont(QFont("Arial", 12, QFont.Bold))
        status_layout.addWidget(self.status_label)

        self.refresh_status()
        layout.addWidget(status_group)

        layout.addWidget(QLabel("Activation Details"))

        # 1 Display Formatted Request Key
        self.hwid = LicenseManager.get_hwid()
        # Chunk into groups of 4: AAAA-BBBB-CCCC-DDDD
        formatted_hwid = '-'.join(self.hwid[i:i+4] for i in range(0, len(self.hwid), 4))

        layout.addWidget(QLabel("Your Request Key (Send this to Admin):"))
        req_layout = QHBoxLayout()

        self.request_key_edit = QLineEdit(formatted_hwid)
        self.request_key_edit.setReadOnly(True)
        self.request_key_edit.setAlignment(Qt.AlignCenter)
        self.request_key_edit.setFont(QFont("Consolas", 14, QFont.Bold))
        self.request_key_edit.setStyleSheet("color: #007acc; background: #f0f0f0; border: 1px solid #ccc;")

        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setCursor(Qt.PointingHandCursor)
        self.copy_btn.setToolTip("Copy Request Key to Clipboard")
        self.copy_btn.setFixedHeight(self.request_key_edit.sizeHint().height())
        self.copy_btn.clicked.connect(self.copy_to_clipboard)

        layout.addLayout(req_layout)
        layout.addWidget(self.request_key_edit)

        req_layout.addWidget(self.request_key_edit)
        req_layout.addWidget(self.copy_btn)

        layout.addWidget(QLabel("Name:"))
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Enter the name used for license")
        layout.addWidget(self.name_edit)

        layout.addWidget(QLabel("Activation Key:"))
        self.activation_key_edit = QLineEdit()
        self.activation_key_edit.setPlaceholderText("XXXX-XXXX-XXXX-XXXX-XXXX-XXXX")
        self.activation_key_edit.setAlignment(Qt.AlignCenter)
        self.activation_key_edit.setFont(QFont("Consolas", 12))
        layout.addWidget(self.activation_key_edit)

        # Add a note for the user
        note = QLabel("Note: Dashes (-) are optional when typing.")
        note.setStyleSheet("color: gray; font-style: italic; font-size: 10px;")
        layout.addWidget(note)

        btn_layout = QHBoxLayout()
        self.activate_btn = QPushButton("Activate Now")
        self.activate_btn.setMinimumHeight(35)
        self.activate_btn.clicked.connect(self.activate)

        self.cancel_btn = QPushButton("Close")
        self.cancel_btn.setMinimumHeight(35)
        self.cancel_btn.clicked.connect(self.reject)

        btn_layout.addWidget(self.activate_btn)
        btn_layout.addWidget(self.cancel_btn)
        layout.addLayout(btn_layout)

    def refresh_status(self):
        """Checks license manager and updates the status label color/text."""
        code, msg = LicenseManager.check_license_status()
        self.status_label.setText(f"{code}: {msg}")

        if code == 'VALID':
            self.status_label.setStyleSheet("color: white; background-color: green; padding: 10px; border-radius: 5px;")
        elif code == 'TRIAL':
            self.status_label.setStyleSheet("color: black; background-color: orange; padding: 10px; border-radius: 5px;")
        else:
            self.status_label.setStyleSheet("color: white; background-color: red; padding: 10px; border-radius: 5px;")

    def copy_to_clipboard(self):
        clipboard = QApplication.clipboard()
        clipboard.setText(self.request_key_edit.text())

        # Visual feedback
        original_text = self.copy_btn.text()
        self.copy_btn.setText("Copied!")
        self.copy_btn.setStyleSheet("background-color: #4CAF50; color: white;") # Green

        # Revert button state after 2 seconds
        QTimer.singleShot(2000, lambda: self._reset_copy_btn(original_text))

    def _reset_copy_btn(self, text):
        try:
            self.copy_btn.setText(text)
            self.copy_btn.setStyleSheet("")
        except RuntimeError:
            pass # Handle case where dialog closed before timer ended

    def activate(self):
        name = self.name_edit.text().strip()
        key_raw = self.activation_key_edit.text().strip()

        if not name or not key_raw:
            QMessageBox.warning(self, "Error", "Please fill all fields.")
            return

        # CALL THE NEW MANAGER
        success, months = LicenseManager.activate_license(name, key_raw)

        if success:
            duration_str = "Lifetime" if months > 1000 else f"{months} months"
            QMessageBox.information(self, "Success", f"Activation Successful!\nValid for: {duration_str}.\nPlease restart the app.")
            self.refresh_status()
            self.accept()
        else:
            QMessageBox.critical(self, "Activation Failed", "Invalid Key or Write Error.\nCheck Name and Key.")

class _MarqueeLabel(QLabel):
    """Single-line scrolling marquee label. Text scrolls left when too wide to fit."""

    def __init__(self, text="", parent=None):
        super().__init__(parent)
        self._full_text = text
        self._offset    = 0
        self._direction = 1          # 1 = scrolling left, -1 = right
        self._pause_ticks = 0        # pause at start/end before scrolling
        self._last_avail  = -1       # track layout width changes
        self.setFixedHeight(self.fontMetrics().height() + 4)

        self._scroll_timer = QTimer(self)
        self._scroll_timer.timeout.connect(self._scroll_step)
        self._scroll_timer.start(35)   # ~28 fps

        if text:
            self._reset_scroll()

    def setText(self, text):
        self._full_text = text or ""
        self._reset_scroll()
        self.update()

    def text(self):
        return self._full_text

    def _reset_scroll(self):
        """Reset scroll state to beginning. Safe to call at any time."""
        self._offset      = 0
        self._direction   = 1
        self._pause_ticks = 45   # hold at start before scrolling

    def resizeEvent(self, event):
        """Re-evaluate scrolling whenever the widget is resized."""
        super().resizeEvent(event)
        avail = self.width() - 8
        if avail != self._last_avail:
            self._last_avail = avail
            self._reset_scroll()
            self.update()

    def _scroll_step(self):
        avail = self.width() - 8
        if avail <= 0:
            return   # not yet laid out — wait
        # If avail changed since last tick (e.g. window resize), re-check
        if avail != self._last_avail:
            self._last_avail = avail
            self._reset_scroll()
            self.update()
            return
        fm     = self.fontMetrics()
        text_w = fm.horizontalAdvance(self._full_text)
        if text_w <= avail:
            # Text fits — no scrolling needed; make sure offset is zeroed
            if self._offset != 0:
                self._offset = 0
                self.update()
            return
        # Text is wider than the widget — scroll it
        if self._pause_ticks > 0:
            self._pause_ticks -= 1
            return
        self._offset += self._direction
        max_offset = text_w - avail
        if self._offset >= max_offset:
            self._offset      = max_offset
            self._pause_ticks = 55
            self._direction   = -1
        elif self._offset <= 0:
            self._offset      = 0
            self._pause_ticks = 55
            self._direction   = 1
        self.update()

    def paintEvent(self, event):
        from PyQt5.QtGui import QPainter as _QPainter
        p = _QPainter(self)
        p.setClipRect(self.rect())
        p.setPen(self.palette().color(self.foregroundRole()))
        p.setFont(self.font())
        fm = self.fontMetrics()
        y  = (self.height() + fm.ascent() - fm.descent()) // 2
        p.drawText(4 - self._offset, y, self._full_text)
        p.end()


class _VFDWidget(QWidget):
    """
    Green-phosphor VFD-style display:
      • Large 6-digit song-code number
      • Bottom bar with:
          spinning disc (left) | digits | melody♪  MPX-icon  WiFi  Queue-count  ▶/⏸ (right)
    """

    # ── geometry constants ──────────────────────────────────────────────────
    _DISC_FRAMES = [
        # 8 unicode "spinning disc" frames – chosen for smooth rotation feel
        "◉", "◎", "◉", "◎",   # simple pulse when full animation not available
    ]
    # Better-looking frames using block elements
    _DISC_FRAMES = ["◷", "◶", "◵", "◴"]

    # ── VFD font – loaded once at class level ───────────────────────────────
    _VFD_FONT_FAMILY: str = ""   # resolved on first instantiation
    # DS-Digital renders visually larger than Consolas at identical pixel sizes,
    # so we scale down when the TTF is active.
    # 1.0 = no scaling (fallback Consolas); 0.82 = shrink for DS-DIGII.TTF.
    _VFD_FONT_SCALE: float = 1.0

    @classmethod
    def _load_vfd_font(cls):
        """
        Loads DS-DIGII.TTF from <APP_ROOT>/assets/fonts/ via
        QFontDatabase so no system installation is needed.
        Falls back to Consolas if the file is missing or fails to load.
        """
        if cls._VFD_FONT_FAMILY:
            return   # already resolved

        from PyQt5.QtGui import QFontDatabase as _FDB
        ttf_path = os.path.join(APP_ROOT, "assets", "fonts", "DS-DIGII.TTF")
        font_id = _FDB.addApplicationFont(ttf_path)
        if font_id != -1:
            families = _FDB.applicationFontFamilies(font_id)
            if families:
                cls._VFD_FONT_FAMILY = families[0]
                cls._VFD_FONT_SCALE  = 0.82   # DS-Digital is visually larger; shrink it
                print(f"[VFD] Loaded font '{cls._VFD_FONT_FAMILY}' from {ttf_path}")
                return
        # Fallback – Consolas needs no size correction
        cls._VFD_FONT_FAMILY = "Consolas"
        cls._VFD_FONT_SCALE  = 1.0
        print(f"[VFD] DS-DIGII.TTF not found at {ttf_path!r}; falling back to Consolas")

    def __init__(self, parent=None):
        super().__init__(parent)
        self._load_vfd_font()   # ensure font is registered before first paint
        self.setMinimumSize(200, 90)

        self._code      = "000000"
        self._disc_idx  = 0
        self._spinning  = False       # True when song is playing (not paused)
        self._mel_level = 0           # 0-8; 0 means no melody
        self._mpx_mode  = "STEREO"   # STEREO / LEFT / RIGHT / MIXED
        self._wifi_on   = False
        self._queue_cnt = 0
        self._playing   = False       # True = ▶, False = ⏸/■
        self._elapsed_sec = -1        # -1 = no song / hide timer

        # Spin timer
        self._spin_timer = QTimer(self)
        self._spin_timer.timeout.connect(self._advance_disc)
        self._spin_timer.start(150)

        # Overall repaint timer so indicators stay live
        self._repaint_timer = QTimer(self)
        self._repaint_timer.timeout.connect(self.update)
        self._repaint_timer.start(500)

        self.setAutoFillBackground(False)

    # ── public setters ──────────────────────────────────────────────────────
    def set_code(self, code: str, typing: bool = False):
        self._code = (code or "000000").zfill(6)
        self.update()

    def set_spinning(self, spinning: bool):
        self._spinning = spinning
        self.update()

    def set_mel_level(self, level: int):
        self._mel_level = level
        self.update()

    def set_mpx_mode(self, mode: str):
        self._mpx_mode = mode
        self.update()

    def set_wifi(self, on: bool):
        self._wifi_on = on
        self.update()

    def set_queue_count(self, n: int):
        self._queue_cnt = n
        self.update()

    def set_playing(self, playing: bool):
        self._playing = playing
        self.update()

    def set_elapsed(self, seconds: int):
        """Set playback position in whole seconds (-1 hides the timer)."""
        if self._elapsed_sec != seconds:
            self._elapsed_sec = seconds
            self.update()

    # ── internal ────────────────────────────────────────────────────────────
    def _advance_disc(self):
        if self._spinning:
            self._disc_idx = (self._disc_idx + 1) % len(self._DISC_FRAMES)
            self.update()

    # ── paint ───────────────────────────────────────────────────────────────
    def paintEvent(self, event):
        from PyQt5.QtGui import (QPainter as _P, QColor as _C,
                                  QFont as _F, QPen as _Pen,
                                  QLinearGradient as _LG)
        from PyQt5.QtCore import QRect as _R

        p = _P(self)
        p.setRenderHint(_P.Antialiasing)
        W, H = self.width(), self.height()

        # Background – deep phosphor-green tinted black
        p.fillRect(self.rect(), _C("#050f05"))

        GREEN   = _C("#00ff66")
        DIM     = _C("#004422")
        AMBER   = _C("#ffaa00")
        CYAN    = _C("#00ddee")
        WHITE   = _C("#ccffcc")

        # ── digit area (top portion) ────────────────────────────────────────
        digit_h = int(H * 0.62)
        digit_font = _F(self._VFD_FONT_FAMILY, 1, _F.Bold)
        # Fit-to-widget: largest pixel size whose 6 digits fit BOTH the width
        # and the digit-area height, so a wider/taller display = bigger numbers.
        from PyQt5.QtGui import QFontMetrics as _FM
        lo, hi, best = 8, 500, 8
        max_w, max_h = max(10, W - 14), max(10, digit_h - 2)
        while lo <= hi:
            mid = (lo + hi) // 2
            digit_font.setPixelSize(mid)
            fmd = _FM(digit_font)
            if fmd.horizontalAdvance(self._code) <= max_w and fmd.height() <= max_h:
                best, lo = mid, mid + 1
            else:
                hi = mid - 1
        digit_font.setPixelSize(best)
        p.setFont(digit_font)
        p.setPen(GREEN)
        digit_rect = _R(0, 2, W, digit_h)
        p.drawText(digit_rect, Qt.AlignHCenter | Qt.AlignVCenter, self._code)

        # subtle scanline separator
        p.setPen(_Pen(DIM, 1))
        sep_y = digit_h + 2
        p.drawLine(6, sep_y, W - 6, sep_y)

        # ── indicator bar (bottom) ──────────────────────────────────────────
        bar_top = sep_y + 3
        bar_h   = H - bar_top - 3
        if bar_h < 10:
            p.end(); return

        ind_font = _F("Segoe UI", 1)
        ind_font.setPixelSize(max(9, int(bar_h * 0.72)))
        p.setFont(ind_font)
        fm = p.fontMetrics()

        # helper: draw a coloured glyph and return x after it
        PAD = 5
        x = PAD
        cy = bar_top + bar_h // 2 + fm.ascent() // 2 - 1   # baseline centred in bar

        def draw_glyph(glyph, color, bold=False):
            nonlocal x
            f2 = _F(ind_font)
            f2.setBold(bold)
            p.setFont(f2)
            fm2 = p.fontMetrics()
            p.setPen(color)
            p.drawText(x, cy, glyph)
            x += fm2.horizontalAdvance(glyph) + PAD
            p.setFont(ind_font)

        # ── right-side cluster – measure FIRST so we know the budget ───────
        # (▶/⏸ removed from here — the disc glyph on the left covers it)
        right_items = []

        # Queue count — stored as two separate items: bold small digit + note glyph
        # We render them individually so the number can be bold/small independently.
        q_color = AMBER if self._queue_cnt > 0 else DIM
        right_items.append((f"{self._queue_cnt}", q_color, True))   # bold digit
        right_items.append(("♫", q_color, False))                   # normal note

        # WiFi / smart link
        wifi_color = CYAN if self._wifi_on else DIM
        right_items.append(("⊛", wifi_color, False))

        # MPX / audio channel icon
        mpx_map = {
            "STEREO": ("◄►", GREEN),
            "LEFT":   ("◄",  AMBER),
            "RIGHT":  ("►",  AMBER),
            "MIXED":  ("◈",  CYAN),
        }
        mpx_glyph, mpx_color = mpx_map.get(self._mpx_mode, ("◄►", DIM))
        right_items.append((mpx_glyph, mpx_color, False))

        # Melody music note
        mel_color = GREEN if self._mel_level > 0 else DIM
        mel_glyph = "♪" if self._mel_level > 0 else "♩"
        right_items.append((mel_glyph, mel_color, False))

        # Measure total width of right cluster up-front
        # right_items entries: (glyph, color, bold)
        # Queue digit is bold+small; we measure it with a smaller font.
        total_r = 0
        widths  = []
        small_font = _F("Segoe UI", 1, _F.Bold)
        small_font.setPixelSize(max(7, int(bar_h * 0.55)))
        for glyph, _color, bold in right_items:
            if bold:
                p.setFont(small_font)
                w = p.fontMetrics().horizontalAdvance(glyph) + PAD
                p.setFont(ind_font)
            else:
                w = fm.horizontalAdvance(glyph) + PAD
            widths.append(w)
            total_r += w

        # ── Spinning disc (left) ────────────────────────────────────────────
        disc_glyph = self._DISC_FRAMES[self._disc_idx]   # freeze in place when paused; no icon swap
        disc_color = GREEN if self._spinning else AMBER
        draw_glyph(disc_glyph, disc_color)

        # small gap
        x += 2

        # ── MM:SS playback timer – same pixel size as the spinner/ind_font ────
        if self._elapsed_sec >= 0:
            mm = self._elapsed_sec // 60
            ss = self._elapsed_sec % 60
            time_str = f"{mm:02d}:{ss:02d}"
            time_color = GREEN if self._playing else AMBER
            right_cluster_x = W - PAD - total_r
            avail_w = right_cluster_x - x - PAD
            if avail_w > 0:
                # Slightly smaller than the spinner so it doesn't overflow into
                # the right-side reservation cluster; apply VFD scale for TTF.
                time_px = max(7, int(max(9, int(bar_h * 0.55)) * self._VFD_FONT_SCALE))
                time_font = _F(self._VFD_FONT_FAMILY, 1, _F.Bold)
                time_font.setPixelSize(time_px)
                p.setFont(time_font)
                p.setPen(time_color)
                time_rect = _R(x, bar_top, avail_w, bar_h)
                p.drawText(time_rect, Qt.AlignVCenter | Qt.AlignLeft, time_str)
                p.setFont(ind_font)

        # ── Draw right cluster (right-aligned) ───────────────────────────────
        rx = W - PAD - total_r
        for (glyph, color, bold), w in zip(right_items, widths):
            if bold:
                p.setFont(small_font)
                fm_s = p.fontMetrics()
                cy_s = bar_top + bar_h // 2 + fm_s.ascent() // 2 - 1
                p.setPen(color)
                p.drawText(rx, cy_s, glyph)
                p.setFont(ind_font)
            else:
                p.setPen(color)
                p.drawText(rx, cy, glyph)
            rx += w

        p.end()


# ═════════════════════════════════════════════════════════════════════════
# Projector Remote — side song-search panel
# Uses the SAME ranked matcher as the F1 on-screen search (SearchWorker:
# title/artist starts-with → word-starts-with → word initials, numeric
# code jump, language-group filter, TITLE/ARTIST toggle) and the SAME
# row actions as the F12 list (R = reserve, 1st = reserve first, ▶ = play).
# ═════════════════════════════════════════════════════════════════════════
from PyQt5.QtCore import Qt as _Qt, QTimer as _QTimer, QEvent as _QEvent
from PyQt5.QtWidgets import (QWidget as _QWidget, QVBoxLayout as _QVBoxLayout,
                             QHBoxLayout as _QHBoxLayout, QLineEdit as _QLineEdit,
                             QComboBox as _QComboBox, QPushButton as _QPushButton,
                             QLabel as _QLabel, QTableWidget as _QTableWidget,
                             QTableWidgetItem as _QTableWidgetItem,
                             QHeaderView as _QHeaderView,
                             QAbstractItemView as _QAbstractItemView,
                             QSizePolicy as _QSizePolicy, QFrame as _QFrame)
from megaoke.core import credits as _credits


class ProjectorVoucherBox(_QFrame):
    """Coin Mode only: type a voucher code (letters + digits) and press ENTER.
    Redeems through the main app, which then flashes +N on the LED matrix."""
    HINT = "Enter voucher to add credits"
    SUB_HINT = "Type the code, press ENTER"

    _STYLE = """
        QFrame#voucherBox { background-color: #12607f; border-radius: 6px; }
        QFrame#voucherBox QLabel { background: transparent; color: #ffffff; font-weight: normal; }
        QFrame#voucherBox QLineEdit {
            background-color: #0b3d52; border: 1px solid #2a8fb5; border-radius: 4px;
            color: #ffd700; font-family: Consolas, 'Courier New', monospace;
            font-size: 26px; font-weight: bold; padding: 4px;
        }
        QFrame#voucherBox QLineEdit:focus { border: 2px solid #ffffff; }
    """

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.app = main_app
        self.setObjectName("voucherBox")
        self.setStyleSheet(self._STYLE)
        self.setSizePolicy(_QSizePolicy.Expanding, _QSizePolicy.Fixed)
        self.setFixedHeight(140)

        v = _QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 10)
        v.setSpacing(6)

        self.lbl = _QLabel(self.HINT)
        self.lbl.setAlignment(_Qt.AlignCenter)
        self.lbl.setStyleSheet("font-size: 20px;")
        v.addWidget(self.lbl)

        self.edit = _QLineEdit()
        self.edit.setPlaceholderText("CODE")
        self.edit.setMaxLength(_credits.CODE_LEN)
        self.edit.setAlignment(_Qt.AlignCenter)
        self.edit.textEdited.connect(self._sanitize)
        self.edit.installEventFilter(self)
        self._row = _QHBoxLayout()
        self._row.setSpacing(8)
        self._row.addWidget(self.edit, 1)
        v.addLayout(self._row)

        self.status = _QLabel(self.SUB_HINT)
        self.status.setAlignment(_Qt.AlignCenter)
        self.status.setStyleSheet("font-size: 13px; color: #bfe6f5;")
        v.addWidget(self.status)

        self._reset_timer = _QTimer(self)
        self._reset_timer.setSingleShot(True)
        self._reset_timer.timeout.connect(self._reset_hint)

    def add_side_widgets(self, left, right):
        """Full-screen remote: credits strip left of the code, ticket
        dropdown right of it."""
        self._row.insertWidget(0, left)
        self._row.addWidget(right)

    def _sanitize(self, text):
        clean = "".join(ch for ch in text.upper() if ch.isalnum() and ch.isascii())[:_credits.CODE_LEN]
        if clean != text:
            self.edit.setText(clean)

    def focus_entry(self):
        self.edit.setFocus()
        self.edit.selectAll()

    def _submit(self):
        code = self.edit.text().strip()
        if not code:
            self.show_result(False, 0, "Type the voucher code first.")
            return
        redeem = getattr(self.app, 'redeem_voucher_code', None)
        if callable(redeem):
            ok, _msg = redeem(code)  # the app reports back through show_result()
        else:
            # Older main file without redeem_voucher_code(): redeem directly.
            # Every accepted code ADDS its songs to the running balance.
            try:
                songs = _credits.validate_code(code)[2] or 0
                ok, msg = self.app.credits.redeem(code)
                if ok:
                    self.app._update_credit_counter()
                    win = getattr(self.app, 'remote_window', None)
                    if win is not None:
                        win.on_voucher_result(True, songs, msg)
                else:
                    self.show_result(False, 0, msg)
            except Exception as e:
                self.show_result(False, 0, f"Voucher error: {e}")
                return
        if ok:
            self.edit.clear()
            self.edit.clearFocus()   # so the next digits go to the song code
        else:
            self.edit.selectAll()

    def show_result(self, ok, songs, message):
        if ok:
            self.status.setStyleSheet("font-size: 14px; font-weight: bold; color: #9dff9d;")
            self.status.setText(f"\u2714 {message}")
        else:
            self.status.setStyleSheet("font-size: 14px; font-weight: bold; color: #ff9a9a;")
            self.status.setText(f"\u2716 {message}")
        self._reset_timer.start(3500)

    def _reset_hint(self):
        self.status.setStyleSheet("font-size: 13px; color: #bfe6f5;")
        self.status.setText(self.SUB_HINT)

    def eventFilter(self, obj, ev):
        # QLineEdit ignores Return/Enter, which would bubble up to the remote
        # window and be forwarded to the main app as PLAY - consume them here.
        if obj is self.edit and ev.type() == _QEvent.KeyPress:
            k = ev.key()
            if k in (_Qt.Key_Return, _Qt.Key_Enter):
                self._submit()
                return True
            if k == _Qt.Key_Escape:
                self.edit.clear()
                self.edit.clearFocus()
                return True
        return super().eventFilter(obj, ev)


class ProjectorSearchPanel(_QWidget):
    PANEL_WIDTH = 400                    # minimum width (panel otherwise shares space 50/50)
    PAGE_SIZE = 300                      # rows rendered per page (scroll loads more)
    _PLAYABLE = ('midi', 'mp3', 'mtv', 'user_mtv', 'user_mp3', 'user_midi')

    _STYLE = """
        QWidget { background-color: #222; color: #eee; }
        QLineEdit, QComboBox {
            background-color: #111; border: 1px solid #444; border-radius: 4px;
            padding: 9px; font-size: 16px; font-weight: normal; color: #fff;
        }
        QLineEdit:focus, QComboBox:focus { border-color: #00bcd4; }
        QComboBox QAbstractItemView { background: #1a1a1a; color: #eee; selection-background-color: #00bcd4; selection-color: black; }
        QTableWidget {
            background-color: #1a1a1a; alternate-background-color: #222;
            border: 1px solid #444; gridline-color: #2c2c2c; font-size: 15px; font-weight: normal;
        }
        QTableWidget::item:selected { background-color: #00bcd4; color: black; }
        QHeaderView::section {
            background-color: #2b2b2b; color: #aaa; border: none;
            border-right: 1px solid #1a1a1a; padding: 4px; font-weight: bold;
        }
        QPushButton {
            background-color: #333; border: 1px solid #444; border-radius: 4px;
            padding: 12px; font-weight: bold; font-size: 15px;
        }
        QPushButton:hover { background-color: #444; border-color: #555; }
        QPushButton:pressed { background-color: #00bcd4; color: black; }
        QLabel { font-weight: bold; color: #aaa; }
    """

    def __init__(self, main_app, parent=None):
        super().__init__(parent)
        self.app = main_app
        self.setMinimumWidth(self.PANEL_WIDTH)
        self.setSizePolicy(_QSizePolicy.Expanding, _QSizePolicy.Expanding)
        self.setStyleSheet(self._STYLE)

        self._results = []            # raw worker output (code, name, artist, type)
        self._shown = 0               # how many of the filtered rows are rendered
        self._filtered = []           # playable rows only
        self._truncated = False
        self._search_type = "TITLE"
        self._worker = None
        self._country_sig = None

        v = _QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(6)

        title = _QLabel("🔍 SONG SEARCH")
        title.setAlignment(_Qt.AlignCenter)
        title.setStyleSheet("color: #00bcd4; font-size: 14px;")
        v.addWidget(title)

        self.search_box = _QLineEdit()
        self.search_box.setPlaceholderText("Title or singer (letters only)…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.setToolTip(
            "Letters only - numbers go to the song code, vouchers have their own box.\n"
            "Enter = Reserve   •   Shift+Enter = 1st   •   Ctrl+Enter = Play now\n"
            "↑/↓ = move selection   •   Esc = close search")
        self.search_box.installEventFilter(self)
        v.addWidget(self.search_box)

        opts = _QHBoxLayout()
        opts.setSpacing(6)
        self.combo_lang = _QComboBox()
        self.combo_lang.setFocusPolicy(_Qt.NoFocus)
        opts.addWidget(self.combo_lang, 1)
        self.btn_type = _QPushButton("By: TITLE")
        self.btn_type.setFocusPolicy(_Qt.NoFocus)
        self.btn_type.setStyleSheet(
            "QPushButton { background-color: #0d3b66; border-color: #0d3b66; color: white; }"
            "QPushButton:hover { background-color: #144a7c; }")
        self.btn_type.clicked.connect(self._toggle_type)
        opts.addWidget(self.btn_type)
        v.addLayout(opts)

        self.table = _QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Code", "Title", "Singer"])
        self.table.setSelectionBehavior(_QAbstractItemView.SelectRows)
        self.table.setSelectionMode(_QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(_QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setFocusPolicy(_Qt.NoFocus)
        self.table.setVerticalScrollMode(_QAbstractItemView.ScrollPerPixel)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, _QHeaderView.Fixed)
        hh.setSectionResizeMode(1, _QHeaderView.Stretch)
        hh.setSectionResizeMode(2, _QHeaderView.Stretch)
        self.table.setColumnWidth(0, 80)
        self.table.itemDoubleClicked.connect(lambda it: self._act_reserve())
        self.table.verticalScrollBar().valueChanged.connect(self._maybe_load_more)
        v.addWidget(self.table, 1)

        self.lbl_count = _QLabel("")
        self.lbl_count.setStyleSheet("color: #777; font-size: 11px; font-weight: normal;")
        v.addWidget(self.lbl_count)

        # Coin Mode only: voucher entry. In Free Mode it is hidden and the
        # song list simply grows into the freed space.
        self.voucher_box = ProjectorVoucherBox(self.app)
        v.addWidget(self.voucher_box)
        self.sync_coin_mode()

        # Light debounce so fast typing doesn't re-render the table every key;
        # the worker itself already drops superseded requests.
        self._timer = _QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._request)
        self.search_box.textChanged.connect(lambda _t: self._timer.start())
        self.search_box.textEdited.connect(self._sanitize_search)
        self.combo_lang.currentIndexChanged.connect(lambda _i: self._request())

        self._rebuild_languages()

    # ── plumbing ─────────────────────────────────────────────────────────
    def _get_worker(self):
        """Dedicated SearchWorker (same class/index as F1) owned by the main app."""
        getter = getattr(self.app, 'get_projector_search_worker', None)
        worker = getter() if callable(getter) else None
        if worker is not None and worker is not self._worker:
            if self._worker is not None:
                try:
                    self._worker.results_ready.disconnect(self._on_results)
                except Exception:
                    pass
            worker.results_ready.connect(self._on_results)
            self._worker = worker
        return self._worker

    def _rebuild_languages(self):
        groups = list(getattr(self.app, 'search_country_list', []) or [])
        if not groups:
            groups = [(None, "ALL")]
        sig = tuple(name for _ids, name in groups)
        if sig == self._country_sig:
            return
        self._country_sig = sig
        prev = self.combo_lang.currentText()
        self.combo_lang.blockSignals(True)
        self.combo_lang.clear()
        for ids, name in groups:
            self.combo_lang.addItem(name, ids)
        idx = self.combo_lang.findText(prev)
        self.combo_lang.setCurrentIndex(idx if idx >= 0 else 0)
        self.combo_lang.blockSignals(False)

    def _toggle_type(self):
        self._search_type = "ARTIST" if self._search_type == "TITLE" else "TITLE"
        self.btn_type.setText(f"By: {self._search_type}")
        self._request()

    def _request(self):
        worker = self._get_worker()
        if worker is None:
            self.table.setRowCount(0)
            self.lbl_count.setText("Song database not loaded.")
            return
        ids = self.combo_lang.currentData()
        worker.request_search(self.search_box.text(), self._search_type, ids)

    def focus_search(self):
        self.search_box.setFocus()
        self.search_box.selectAll()

    @staticmethod
    def _search_char_ok(ch):
        return ch.isprintable() and not ch.isdigit()

    def _sanitize_search(self, text):
        """Printable non-digit characters only - strips digits from typing,
        pasting or IME so the box can never collide with the song code or
        voucher entry, while allowing symbols like ' - . & in titles/artists."""
        clean = "".join(ch for ch in text if self._search_char_ok(ch))
        if clean != text:
            pos = self.search_box.cursorPosition()
            removed = sum(1 for ch in text[:pos] if not self._search_char_ok(ch))
            self.search_box.blockSignals(True)
            self.search_box.setText(clean)
            self.search_box.setCursorPosition(max(0, pos - removed))
            self.search_box.blockSignals(False)
            self._timer.start()

    def sync_coin_mode(self):
        """Show the voucher box only while Coin Mode is on."""
        try:
            coin = bool(self.app.coin_mode_enabled())
        except Exception:
            coin = False
        self.voucher_box.setVisible(coin)

    def showEvent(self, e):
        super().showEvent(e)
        self.sync_coin_mode()
        self._rebuild_languages()
        self._request()          # picks up a freshly (re)loaded database

    # ── results ──────────────────────────────────────────────────────────
    def _on_results(self, results, count):
        if not self.isVisible():
            return
        self._filtered = [r for r in results if r[3] in self._PLAYABLE]
        self._truncated = (count == -1)
        self._shown = 0
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(0)
        self._append_rows()
        self.table.setUpdatesEnabled(True)
        if self.table.rowCount():
            self.table.selectRow(0)
        self.table.scrollToTop()

    def _append_rows(self):
        chunk = self._filtered[self._shown:self._shown + self.PAGE_SIZE]
        if not chunk:
            self._update_count()
            return
        start = self.table.rowCount()
        self.table.setRowCount(start + len(chunk))
        for i, (code, name, artist, stype) in enumerate(chunk):
            r = start + i
            self.table.setItem(r, 0, _QTableWidgetItem(str(code).zfill(6)))
            self.table.setItem(r, 1, _QTableWidgetItem(name or ""))
            self.table.setItem(r, 2, _QTableWidgetItem(artist or ""))
        self._shown += len(chunk)
        self._update_count()

    def _maybe_load_more(self, value):
        sb = self.table.verticalScrollBar()
        if self._shown < len(self._filtered) and value >= sb.maximum() - 40:
            self._append_rows()

    def _update_count(self):
        n = len(self._filtered)
        total = f"{n}+" if self._truncated else str(n)
        self.lbl_count.setText(f"{total} song(s)" if self._shown >= n
                               else f"Showing {self._shown} of {total} — scroll for more")

    # ── actions (same app calls as the F12 list) ─────────────────────────
    def _selected_code(self):
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return item.text() if item else None

    def _act_reserve(self):
        code = self._selected_code()
        if code:
            self.app.reserve_song(code)

    def _act_first(self):
        code = self._selected_code()
        if code:
            self.app.reserve_song_first(code)

    def _act_play(self):
        code = self._selected_code()
        if code:
            if hasattr(self.app, 'request_play_song'):
                self.app.request_play_song(code)
            else:
                self.app.play_song_by_code(code)

    # ── keyboard handling inside the search box ──────────────────────────
    def eventFilter(self, obj, ev):
        # QLineEdit ignores Return/Enter, which would bubble up to
        # RemoteControlWindow.keyPressEvent and be forwarded to the main app
        # as PLAY. Consume the keys we care about here.
        if obj is self.search_box and ev.type() == _QEvent.KeyPress:
            k = ev.key()
            # Digits belong to the song code: hand them straight to the main
            # app instead of typing them into the (letters-only) search box.
            if _Qt.Key_0 <= k <= _Qt.Key_9 and not (
                    ev.modifiers() & (_Qt.ControlModifier | _Qt.AltModifier | _Qt.MetaModifier)):
                QApplication.sendEvent(self.app, ev)
                return True
            # Backspace erases the typed song code first (like the digits that
            # were forwarded above); with no code typed it edits the search text.
            if k == _Qt.Key_Backspace and not (
                    ev.modifiers() & (_Qt.ControlModifier | _Qt.AltModifier | _Qt.MetaModifier)):
                typed = (getattr(self.app, 'playback_song_code_input', '') or
                         getattr(self.app, 'current_song_code_input', '') or '')
                if typed:
                    QApplication.sendEvent(self.app, ev)
                    return True
            if k in (_Qt.Key_Return, _Qt.Key_Enter):
                mods = ev.modifiers()
                if mods & _Qt.ControlModifier:
                    self._act_play()
                elif mods & _Qt.ShiftModifier:
                    self._act_first()
                else:
                    self._act_reserve()
                return True
            if k in (_Qt.Key_Down, _Qt.Key_Up):
                n = self.table.rowCount()
                if n:
                    row = self.table.currentRow()
                    row = max(0, min(n - 1, row + (1 if k == _Qt.Key_Down else -1)))
                    self.table.selectRow(row)
                    self.table.scrollToItem(self.table.item(row, 0))
                return True
            if k == _Qt.Key_Escape:
                remote = self.window()
                if hasattr(remote, 'set_search_panel_visible'):
                    remote.set_search_panel_visible(False)
                    remote.setFocus()
                else:
                    self.hide()
                return True
        return super().eventFilter(obj, ev)


class SkipSongDialog(QDialog):
    """Confirms a manual Next that would cut off the song currently playing."""

    def __init__(self, playing, upcoming, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Play next song?")
        self.setModal(True)
        self.setMinimumWidth(480)
        self.setStyleSheet("""
            QDialog { background-color: #1b2838; }
            QLabel { color: #e8eef8; background: transparent; }
            QPushButton {
                color: white; background: #254154; border: none; border-radius: 6px;
                padding: 10px 18px; font: bold 15px 'Segoe UI'; min-width: 140px;
            }
            QPushButton:hover { background: #326074; }
            QPushButton:focus { border: 2px solid #7ce2df; }
            QPushButton#keep { background: #1f6f4a; }
            QPushButton#keep:hover { background: #26875a; }
            QPushButton#skip { background: #8e24aa; }
            QPushButton#skip:hover { background: #9c27b0; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(8)

        title = QLabel("Are you sure you want to play the next song now?")
        title.setWordWrap(True)
        title.setStyleSheet("color: #ffffff; font: bold 18px 'Segoe UI';")
        layout.addWidget(title)

        warning = QLabel("This will skip the current song.")
        warning.setWordWrap(True)
        warning.setStyleSheet("color: #ffcc80; font: 15px 'Segoe UI';")
        layout.addWidget(warning)

        layout.addWidget(self._song_block("NOW PLAYING", playing or "—", "#00bcd4"))
        layout.addWidget(self._song_block("UP NEXT", upcoming or "Nothing queued", "#ffb74d"))

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        keep = QPushButton("Keep this song")
        keep.setObjectName("keep")
        keep.setAutoDefault(True)
        keep.setDefault(True)
        keep.clicked.connect(self.reject)
        skip = QPushButton("Play next")
        skip.setObjectName("skip")
        skip.setAutoDefault(False)
        skip.clicked.connect(self.accept)
        buttons.addWidget(keep)
        buttons.addWidget(skip)
        layout.addSpacing(8)
        layout.addLayout(buttons)
        keep.setFocus()

    @staticmethod
    def _song_block(caption, text, color):
        frame = QFrame()
        frame.setStyleSheet(
            "QFrame { background: #101820; border: 1px solid #345; border-radius: 6px; }"
            "QLabel { border: none; background: transparent; }")
        column = QVBoxLayout(frame)
        column.setContentsMargins(12, 8, 12, 8)
        column.setSpacing(2)
        cap = QLabel(caption)
        cap.setStyleSheet(f"color: {color}; font: bold 11px 'Segoe UI';")
        name = QLabel(text)
        name.setWordWrap(True)
        name.setStyleSheet("color: #ffffff; font: bold 16px 'Segoe UI';")
        column.addWidget(cap)
        column.addWidget(name)
        return frame


class DuplicateQueueDialog(QDialog):
    """Confirms reserving a song that is already present in the queue."""

    def __init__(self, song_label, code_str="", position_text="", parent=None):
        super().__init__(parent)
        self.setWindowTitle("Song already in queue")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.setStyleSheet("""
            QDialog { background-color: #1b2838; }
            QLabel { color: #e8eef8; background: transparent; }
            QPushButton {
                color: white; background: #254154; border: none; border-radius: 6px;
                padding: 10px 18px; font: bold 15px 'Segoe UI'; min-width: 140px;
            }
            QPushButton:hover { background: #326074; }
            QPushButton:focus { border: 2px solid #7ce2df; }
            QPushButton#cancel { background: #254154; }
            QPushButton#cancel:hover { background: #326074; }
            QPushButton#reserve { background: #1f6f4a; }
            QPushButton#reserve:hover { background: #26875a; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(8)

        title = QLabel("This song is already in the queue.")
        title.setWordWrap(True)
        title.setStyleSheet("color: #ffffff; font: bold 18px 'Segoe UI';")
        layout.addWidget(title)

        sub = QLabel("Do you want to reserve another copy?")
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #ffcc80; font: 15px 'Segoe UI';")
        layout.addWidget(sub)

        detail_text = song_label or code_str or "Unknown Song"
        if code_str and code_str not in detail_text:
            detail_text = f"{code_str} · {detail_text}"
        caption = f"ALREADY QUEUED ({position_text})" if position_text else "ALREADY QUEUED"
        layout.addWidget(SkipSongDialog._song_block(caption, detail_text, "#00bcd4"))

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.setObjectName("cancel")
        cancel_btn.setAutoDefault(True)
        cancel_btn.setDefault(True)
        cancel_btn.clicked.connect(self.reject)
        reserve_btn = QPushButton("Reserve anyway")
        reserve_btn.setObjectName("reserve")
        reserve_btn.setAutoDefault(False)
        reserve_btn.clicked.connect(self.accept)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(reserve_btn)
        layout.addSpacing(8)
        layout.addLayout(buttons)
        cancel_btn.setFocus()


class RemoteControlWindow(QWidget):
    # ── style sheets for the two layout modes ───────────────────────────────
    _COMPACT_STYLE = """
        QWidget { background-color: #222; color: #eee; }
        QPushButton {
            background-color: #333; border: 1px solid #444;
            border-radius: 4px; padding: 8px; font-weight: bold; font-size: 13px;
        }
        QPushButton:hover { background-color: #444; border-color: #555; }
        QPushButton:pressed { background-color: #00bcd4; color: black; }
        QLabel { font-weight: bold; color: #aaa; }
        QFrame { color: #444; }
        QScrollArea { border: none; }
        QScrollBar:vertical {
            background: #1a1a1a; width: 10px; margin: 0px; border-radius: 5px;
        }
        QScrollBar::handle:vertical {
            background: #555; min-height: 20px; border-radius: 5px;
        }
        QScrollBar::handle:vertical:hover { background: #00bcd4; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
    """

    _EXTENDED_STYLE = """
        QWidget { background-color: #222; color: #eee; }
        QPushButton {
            background-color: #333; border: 1px solid #444;
            border-radius: 8px; padding: 20px; font-weight: bold; font-size: 20px;
        }
        QPushButton:hover { background-color: #444; border-color: #555; }
        QPushButton:pressed { background-color: #00bcd4; color: black; }
        QLabel { font-weight: bold; color: #aaa; }
        QFrame { color: #444; }
        QScrollArea { border: none; }
        QScrollBar:vertical {
            background: #1a1a1a; width: 14px; margin: 0px; border-radius: 7px;
        }
        QScrollBar::handle:vertical {
            background: #555; min-height: 30px; border-radius: 7px;
        }
        QScrollBar::handle:vertical:hover { background: #00bcd4; }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
    """

    def __init__(self, main_app):
        super().__init__()
        self.app = main_app
        self.setWindowTitle("Projector Remote Control")
        self.setWindowIcon(QIcon(":/icons/remote.ico"))
        self._search_panel_open = True      # side panel starts open
        self._saved_had_panel = True
        self.resize(self._default_width(), 720)
        self.setMinimumSize(460 + self._panel_extra_width(), 490)
        self.setMaximumHeight(720)
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint)

        # Remembers window geometry from before switching to Extended view,
        # so we can restore it when switching back to Compact.
        self._saved_compact_geometry = None
        self.view_mode = 'compact'   # 'compact' | 'extended'

        # Buttons by id ('PLAY', 'D5', ...) so physical key presses can light
        # the matching on-screen button (see light_key_event).
        self._key_btns = {}
        self._lit = {}
        self._credit_labels = []
        self._ticket_pickers = []       # orange ticket dropdowns (one per page)
        self._fs_active = False
        self._left_coin_widgets = []    # credits/ticket widgets in the left column
        self._box_coin_widgets = []     # ...and the copies beside the voucher code
        self._ticket_sig = None
        self._latched = {}              # digit button -> original stylesheet
        self._retracting = {}           # button -> original stylesheet (mid-retract)
        self._retract_q = set()
        self._latch_block = None        # typed code that was just reserved
        self._fs_restore = None
        self._fs_orig_styles = {}
        self._lyric_orig_style = None

        self.KEY_MAP = {
            # Direct method calls — no key event needed, no mismatch possible
            'PLAY':       'on_enter_key',
            'STOP':       'on_stop',
            'NEXT':       'request_manual_next',
            'REPEAT':     'toggle_playback_mode',
            'KEY_UP':     'on_transpose_up',
            'KEY_DOWN':   'on_transpose_down',
            'MELODY':     'on_melody_cycle',
            'MPX':        'on_mpx',
            'VOL_UP':     'on_volume_up',
            'VOL_DOWN':   'on_volume_down',
            'TEMPO_UP':   'on_tempo_up',
            'TEMPO_DOWN': 'on_tempo_down',
            'BGV':        'cycle_background_mode',
            'RESERVE':    'reserve_song',
            'REPLAY':     'replay_song',
            'QUEUER':     'nav_queue_right',
            'QUEUEL':     'nav_queue_left',
            'CAN':        'cancel_selected_reservation',
            # Still key-based — no zero-arg method exists / digit input needed
            'VOL_MUTE':   Qt.Key_9,
            '1RSV':       Qt.Key_Tab,
            'CLEAR':      'clear_number_input',
        }

        self.setStyleSheet(self._COMPACT_STYLE)

        # Outer row: [ controls body | song-search side panel ]
        self._top_layout = QVBoxLayout(self)
        self._top_layout.setContentsMargins(0, 0, 0, 0)
        self._top_layout.setSpacing(0)
        # Full-screen only: the LED screen sits here, across the whole width.
        self._fs_top = QWidget()
        self._fs_top_l = QHBoxLayout(self._fs_top)
        self._fs_top_l.setContentsMargins(10, 8, 10, 0)
        self._fs_top.setVisible(False)
        self._top_layout.addWidget(self._fs_top)
        self._outer_layout = QHBoxLayout()
        self._top_layout.addLayout(self._outer_layout, 1)
        self._outer_layout.setContentsMargins(0, 0, 0, 0)
        self._outer_layout.setSpacing(0)
        self._body = QWidget()
        layout = QVBoxLayout(self._body)
        layout.setSpacing(6)
        layout.setContentsMargins(10, 8, 10, 8)
        self._root_layout = layout
        self._outer_layout.addWidget(self._body, 1)

        # Song-search side panel (shares F1's matcher + F12's row actions)
        self.search_panel = ProjectorSearchPanel(self.app)
        _bc, _bp = self._make_credit_label(), self._make_ticket_picker()
        _bc.setMinimumWidth(170)
        _bp.setMinimumWidth(190)
        self.search_panel.voucher_box.add_side_widgets(_bc, _bp)
        self._box_coin_widgets = [_bc, _bp]
        side = QVBoxLayout()
        side.setContentsMargins(0, 8, 10, 8)
        side.addWidget(self.search_panel)
        self._side_container = QWidget()
        self._side_container.setLayout(side)
        self._side_container.setMinimumWidth(ProjectorSearchPanel.PANEL_WIDTH + 10)
        # Equal stretch: controls and song search each get half the window
        self._outer_layout.setStretch(0, 1)
        self._outer_layout.addWidget(self._side_container, 1)

        # --- Status row (status label + Extended-view switch) ---
        status_row = QHBoxLayout()
        status_row.setSpacing(8)

        self.status_label = QLabel("PROJECTOR MODE ACTIVE")
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet("color: #00bcd4; font-size: 14px; margin-bottom: 5px;")
        status_row.addWidget(self.status_label, 1)

        self.fs_btn = QPushButton("\u26f6 Full Screen")
        self.fs_btn.setFocusPolicy(Qt.NoFocus)
        self.fs_btn.setToolTip("Full-screen remote control (F11, Esc to leave)")
        self.fs_btn.setStyleSheet("QPushButton { padding: 4px 10px; font-size: 12px; }")
        self.fs_btn.clicked.connect(self.toggle_fullscreen)
        status_row.addWidget(self.fs_btn)

        layout.addLayout(status_row)

        # Keyboard shortcuts (work even while the search box has focus)
        self._sc_search = QShortcut(QKeySequence("Ctrl+D"), self)
        self._sc_search.setContext(Qt.WindowShortcut)
        self._sc_search.activated.connect(self.toggle_search_panel)
        self._sc_fullscreen = QShortcut(QKeySequence("F11"), self)
        self._sc_fullscreen.setContext(Qt.WindowShortcut)
        self._sc_fullscreen.activated.connect(self.toggle_fullscreen)
        self._sc_extended = QShortcut(QKeySequence("Ctrl+E"), self)
        self._sc_extended.setContext(Qt.WindowShortcut)
        self._sc_extended.activated.connect(self.toggle_view_mode)

        # ── 1-second ticker so MM:SS and VFD indicators stay live ──────────
        self._vfd_ticker = QTimer(self)
        self._vfd_ticker.setInterval(1000)
        self._vfd_ticker.timeout.connect(self.refresh_status)
        self._vfd_ticker.start()

        # Fast timer so typed digits appear on the dot matrix immediately
        # (refresh_status only runs once a second).
        self._dot_fast_timer = QTimer(self)
        self._dot_fast_timer.setInterval(100)
        self._dot_fast_timer.timeout.connect(self._sync_dot_code)
        self._dot_fast_timer.start()

        # --- Page stack: Compact and Extended are two independent pages, ---
        # each with their own complete layout (info panel, controls, exit
        # button). This avoids fighting over shared stretch factors between
        # the two very different arrangements.
        self._page_stack = QStackedWidget()
        self._page_stack.addWidget(self._build_compact_page())
        self._page_stack.addWidget(self._build_extended_page())
        self._page_stack.setCurrentIndex(0)
        layout.addWidget(self._page_stack, 1)

        self.refresh_status()

    def _build_compact_page(self):
        """
        Compact page: info panel (full width) → controls (full width,
        scrollable) → exit button (full width). Matches the original
        small-remote-window layout exactly.
        """
        page = QWidget()
        v = QVBoxLayout(page)
        v.setSpacing(6)
        v.setContentsMargins(0, 0, 0, 0)

        info_panel = self._build_info_panel()
        v.addWidget(info_panel)
        v.addWidget(self._left_coin(self._make_credit_label()))
        v.addWidget(self._left_coin(self._make_ticket_picker()))

        v.addWidget(self._build_compact_controls(), 1)


        return page

    def _build_extended_page(self):
        """
        Extended page: a strict two-column layout.
          Left column  = info panel (VFD) + lyric sheet view + Exit button,
                          all confined to the left column's width.
          Right column = controls grid only, confined to the right column.
        """
        page = QWidget()
        outer = QHBoxLayout(page)
        outer.setSpacing(10)
        outer.setContentsMargins(0, 0, 0, 0)

        # ── Left column ─────────────────────────────────────────────────
        left_col = QVBoxLayout()
        left_col.setSpacing(8)

        info_panel_ext = self._build_info_panel(extended=True)
        left_col.addWidget(info_panel_ext)
        left_col.addWidget(self._left_coin(self._make_credit_label()))
        left_col.addWidget(self._left_coin(self._make_ticket_picker()))
        self._ext_left_col, self._ext_info_panel = left_col, info_panel_ext

        lyric_col = QVBoxLayout()
        lyric_col.setSpacing(4)

        self.lyric_sheet_label = QLabel("Lyric sheet view")
        self.lyric_sheet_label.setAlignment(Qt.AlignCenter)
        self.lyric_sheet_label.setStyleSheet("color: #4fc3f7; font-size: 14px;")
        lyric_col.addWidget(self.lyric_sheet_label)

        self.lyric_sheet_view = QTextEdit()
        self.lyric_sheet_view.setReadOnly(True)
        self.lyric_sheet_view.setStyleSheet("""
            QTextEdit {
                background-color: #ffffff; color: #111111;
                border-radius: 6px; padding: 18px;
                font-family: Arial; font-size: 22px; font-weight: bold; border: none;
            }
        """)
        self.lyric_sheet_view.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.lyric_sheet_view.setFont(QFont("Arial"))
        lyric_col.addWidget(self.lyric_sheet_view, 1)

        lyric_container = QWidget()
        lyric_container.setLayout(lyric_col)
        left_col.addWidget(lyric_container, 1)
        # Kept for backward-compat with refresh_status's visibility checks —
        # always visible on this page since the whole page IS the extended view.
        self._lyric_sheet_container = lyric_container

        # Cache of the last song's parsed lines, so we only rebuild the HTML
        # when the song or the current line actually changes (cheap no-op otherwise).
        self._lyric_sheet_song_id = None
        self._lyric_sheet_last_top_idx = None


        self._ext_left_widget = QWidget()
        self._ext_left_widget.setLayout(left_col)
        outer.addWidget(self._ext_left_widget, 1)

        # ── Right column: controls only ────────────────────────────────
        # No alignment flag here on purpose: Qt.AlignTop would lock this
        # panel to its size hint and leave dead space below it whenever the
        # window is enlarged or maximized. Leaving it unaligned lets the
        # panel — and the stretch factors inside _build_extended_controls —
        # grow to fill the full column height instead.
        outer.addWidget(self._build_extended_controls(), 1)

        return page

    def _build_info_panel(self, extended: bool = False):
        """
        Builds the VFD + scrolling Now Playing/Next/Input info panel.
        Called once per page (compact/extended); widget references are
        stored under mode-specific attribute names (vfd_compact / vfd_extended,
        etc.) so refresh_status() can update whichever page(s) exist.
        """
        suffix = "extended" if extended else "compact"
        info_panel = QFrame()
        info_panel.setStyleSheet(
            "QFrame { background-color: #000; border: 1px solid #444; border-radius: 6px; }"
        )
        info_layout = QHBoxLayout(info_panel)
        info_layout.setContentsMargins(8, 8, 8, 8)
        info_layout.setSpacing(10)

        # ── VFD widget – song code / timer, same display the operator already has ──
        if DotMatrixDisplay is not None:
            _VFDWidget._load_vfd_font()          # reuse DS-Digital for the timer
            vfd = DotMatrixDisplay()
            vfd.set_status_font(_VFDWidget._VFD_FONT_FAMILY, _VFDWidget._VFD_FONT_SCALE)
        else:
            vfd = _VFDWidget()
        vfd.setMinimumSize(230, 120)
        vfd.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        info_layout.addWidget(vfd, 1)
        setattr(self, f"vfd_{suffix}", vfd)

        # The TV only shows the song. These two lines stay on the laptop.
        songs = QWidget()
        songs.setMinimumWidth(240)
        songs.setStyleSheet("background: transparent;")
        songs_layout = QVBoxLayout(songs)
        songs_layout.setContentsMargins(2, 0, 2, 0)
        songs_layout.setSpacing(1)
        songs_layout.addWidget(self._song_readout(
            "NOW PLAYING", "#00bcd4", f"now_playing_marquee_{suffix}"))
        songs_layout.addWidget(self._song_readout(
            "UP NEXT", "#ffb74d", f"next_song_marquee_{suffix}"))
        info_layout.addWidget(songs)

        info_panel.setMinimumHeight(210)
        return info_panel

    def _song_readout(self, caption, color, attr):
        """Caption plus a scrolling title line. refresh_status() fills the line."""
        block = QWidget()
        block.setStyleSheet("background: transparent;")
        column = QVBoxLayout(block)
        column.setContentsMargins(0, 2, 0, 0)
        column.setSpacing(0)
        cap = QLabel(caption)
        cap.setStyleSheet(
            f"color: {color}; font: bold 11px 'Segoe UI'; background: transparent; border: none;")
        line = _MarqueeLabel("—")
        font = QFont("Segoe UI", 11)
        font.setBold(True)
        line.setFont(font)
        line.setFixedHeight(line.fontMetrics().height() + 6)
        palette = line.palette()
        palette.setColor(QPalette.WindowText, QColor("#ffffff"))
        line.setPalette(palette)
        line.setStyleSheet("color: #ffffff; background: transparent; border: none;")
        setattr(self, attr, line)
        column.addWidget(cap)
        column.addWidget(line)
        return block

    def _make_credit_label(self):
        """'COIN CREDITS: n' strip under the LED matrix (Coin Mode only)."""
        lbl = QLabel("")
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setStyleSheet(
            "QLabel { color: #ff9800; background-color: #111; border: 1px solid #ff9800;"
            " border-radius: 4px; padding: 4px; font-size: 15px; font-weight: bold; }")
        lbl.setVisible(False)
        self._credit_labels.append(lbl)
        return lbl

    def _left_coin(self, w):
        self._left_coin_widgets.append(w)
        return w

    def _coin_allowed(self, w):
        """Credits + ticket dropdown sit beside the voucher code whenever the
        search panel is open (windowed and full screen); only when it is
        closed do they fall back to the left column."""
        gone = self._left_coin_widgets if self._search_panel_open else self._box_coin_widgets
        return w not in gone

    def _make_ticket_picker(self):
        """Orange voucher-ticket dropdown. Lives ONLY here in the Remote
        (Projector Mode) - never on the main screen."""
        cb = QComboBox()
        cb.setFocusPolicy(Qt.NoFocus)
        cb.setVisible(False)
        cb.setStyleSheet(
            "QComboBox { background-color: #111; color: #ff9800; border: 2px solid #ff9800;"
            " border-radius: 6px; padding: 4px 10px; font-family: 'Courier New', monospace;"
            " font-weight: bold; font-size: 14px; }"
            "QComboBox::drop-down { border: 0; width: 22px; }"
            "QComboBox QAbstractItemView { background: #111; color: #ff9800;"
            " selection-background-color: #ff9800; selection-color: #000; }")
        cb.activated[int].connect(lambda idx, c=cb: self._on_ticket_picked(c, idx))
        self._ticket_pickers.append(cb)
        return cb

    def _on_ticket_picked(self, cb, idx):
        try:
            self.app.select_ticket(cb.itemData(idx))
        except Exception:
            pass

    def refresh_tickets(self, force=False):
        """Called by the main app (and refresh_status) to rebuild the dropdowns."""
        pickers = self._ticket_pickers
        if not pickers:
            return
        try:
            items, cur = self.app.ticket_picker_model()
        except Exception:
            items, cur = [], 0
        if not items:
            for cb in pickers:
                cb.setVisible(False)
            self._ticket_sig = None
            return
        if any(cb.view().isVisible() for cb in pickers):
            return                          # don't rebuild under an open popup
        sig = (cur, tuple(items))
        if sig == self._ticket_sig and not force and not any(
                cb.isHidden() and self._coin_allowed(cb) for cb in pickers):
            return
        self._ticket_sig = sig
        for cb in pickers:
            cb.blockSignals(True)
            cb.clear()
            for text, tid in items:
                cb.addItem(text, tid)
            cb.setCurrentIndex(cur)
            cb.blockSignals(False)
            cb.setVisible(self._coin_allowed(cb))

    def _build_compact_controls(self):
        """Builds the original scrollable single-column control panel (Compact view)."""
        # Wrapping the controls in a scroll area guarantees the Exit button
        # (added outside, pinned at the bottom) stays reachable even on
        # short displays (e.g. 720p) where the full button list wouldn't fit.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        scroll_layout.setSpacing(6)
        scroll_layout.setContentsMargins(0, 0, 0, 0)

        # All rows use expanding buttons + stretch factors so the controls
        # fill the full height (no dead gap now that the Exit button is gone).
        scroll_layout.setSpacing(8)
        scroll_content.setStyleSheet(
            "QPushButton { font-size: 18px; font-weight: bold; padding: 4px; }")

        # --- Number Pad: 5 x 2 digits + tall RES / CLR column ---
        grid_num = QGridLayout()
        grid_num.setSpacing(8)
        digits = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0']
        num_style = "font-size: 28px;"
        for i, key_char in enumerate(digits):
            row, col = divmod(i, 5)
            qt_key = getattr(Qt, f"Key_{key_char}")
            btn = QPushButton(key_char)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setStyleSheet(num_style)
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            btn.setMinimumHeight(40)
            btn.clicked.connect(lambda _, k=qt_key, t=key_char: self.send_key(k, t))
            self._key_btns.setdefault(f"D{key_char}", []).append(btn)
            grid_num.addWidget(btn, row, col)

        res_btn_widget = self.create_key_btn("RES", 'RESERVE', expanding=True)
        self._colorize_btn(res_btn_widget, "#2e7d32", "#358a3a", "#3d9944")
        res_btn_widget.setStyleSheet(res_btn_widget.styleSheet() + "QPushButton { font-size: 28px; }")
        res_btn_widget.setMinimumHeight(40)
        grid_num.addWidget(res_btn_widget, 0, 5, 1, 2)
        clr_btn_widget = self.create_key_btn("CLR", 'CLEAR', expanding=True)
        self._colorize_btn(clr_btn_widget, "#c62828", "#d32f2f", "#e53935")
        clr_btn_widget.setStyleSheet(clr_btn_widget.styleSheet() + "QPushButton { font-size: 28px; }")
        clr_btn_widget.setMinimumHeight(40)
        grid_num.addWidget(clr_btn_widget, 1, 5, 1, 2)
        for col in range(5):
            grid_num.setColumnStretch(col, 1)
        grid_num.setColumnStretch(5, 1)
        grid_num.setColumnStretch(6, 1)
        grid_num.setRowStretch(0, 1)
        grid_num.setRowStretch(1, 1)
        scroll_layout.addLayout(grid_num, 3)

        # --- Audio Controls (no column labels) ---
        grid_audio = QGridLayout()
        grid_audio.setSpacing(6)
        btn_key_up = self.create_key_btn("KEY ♯", 'KEY_UP', expanding=True)
        btn_tem_up = self.create_key_btn("TEM +", 'TEMPO_UP', expanding=True)
        btn_mel = self.create_key_btn("MEL", 'MELODY', expanding=True)
        btn_vol_up = self.create_key_btn("VOL +", 'VOL_UP', expanding=True)
        btn_key_down = self.create_key_btn("KEY ♭", 'KEY_DOWN', expanding=True)
        btn_tem_down = self.create_key_btn("TEM -", 'TEMPO_DOWN', expanding=True)
        btn_mpx = self.create_key_btn("MPX", 'MPX', expanding=True)
        btn_vol_down = self.create_key_btn("VOL -", 'VOL_DOWN', expanding=True)

        for b in (btn_key_up, btn_key_down):
            self._colorize_btn(b, "#1b5e20", "#256b28", "#2e7d32")   # Key — dark green
        for b in (btn_tem_up, btn_tem_down):
            self._colorize_btn(b, "#0d3b66", "#144a7c", "#1a5a94")   # Tempo — dark blue
        self._colorize_btn(btn_mel, "#880e4f", "#9c1259", "#ad1457")  # Melody — dark pink
        self._colorize_btn(btn_mpx, "#4a148c", "#5b189e", "#6a1fb0")  # MPX — dark violet
        for b in (btn_vol_up, btn_vol_down):
            self._colorize_btn(b, "#00695c", "#00786a", "#008577")   # Volume — dark aqua

        grid_audio.addWidget(btn_key_up, 0, 0)
        grid_audio.addWidget(btn_tem_up, 0, 1)
        grid_audio.addWidget(btn_mel, 0, 2)
        grid_audio.addWidget(btn_vol_up, 0, 3)
        grid_audio.addWidget(btn_key_down, 1, 0)
        grid_audio.addWidget(btn_tem_down, 1, 1)
        grid_audio.addWidget(btn_mpx, 1, 2)
        grid_audio.addWidget(btn_vol_down, 1, 3)
        for col in range(4):
            grid_audio.setColumnStretch(col, 1)
        grid_audio.setRowStretch(0, 1)
        grid_audio.setRowStretch(1, 1)
        scroll_layout.addLayout(grid_audio, 2)

        # --- Reservation / queue navigation row ---
        res_btn = QHBoxLayout()
        res_btn.setSpacing(6)
        btn_1st = self.create_key_btn("1ST", '1RSV', expanding=True)
        self._colorize_btn(btn_1st, "#1565c0", "#1769c9", "#1976d2")
        res_btn.addWidget(btn_1st)
        res_btn.addWidget(self.create_key_btn("< Q", 'QUEUEL', expanding=True))
        res_btn.addWidget(self.create_key_btn("Q >", 'QUEUER', expanding=True))
        btn_can = self.create_key_btn("CAN", 'CAN', expanding=True)
        self._colorize_btn(btn_can, "#e65100", "#ee5a00", "#f57c00")
        res_btn.addWidget(btn_can)
        scroll_layout.addLayout(res_btn, 1)

        # --- Tools ---
        tools_layout = QHBoxLayout()
        tools_layout.setSpacing(6)
        tools_layout.addWidget(self.create_key_btn("🖼 BGV", 'BGV', expanding=True))
        tools_layout.addWidget(self.create_key_btn("↻ REPEAT MODE", 'REPEAT', expanding=True))
        tools_layout.addWidget(self.create_key_btn("🔁 REPLAY SONG", 'REPLAY', expanding=True))
        scroll_layout.addLayout(tools_layout, 1)

        # --- Playback ---
        play_layout = QHBoxLayout()
        play_layout.setSpacing(6)
        btn_play = self.create_key_btn("▶/II", 'PLAY', expanding=True)
        self._colorize_btn(btn_play, "#558b2f", "#5e9633", "#689f38")
        play_layout.addWidget(btn_play)
        btn_stop = self.create_key_btn("■ STOP", 'STOP', expanding=True)
        self._colorize_btn(btn_stop, "#c05a00", "#ce6200", "#e06600")
        play_layout.addWidget(btn_stop)
        btn_next = self.create_key_btn(">> NEXT", 'NEXT', expanding=True)
        self._colorize_btn(btn_next, "#8e24aa", "#9c27b0", "#ab47bc")
        play_layout.addWidget(btn_next)
        scroll_layout.addLayout(play_layout, 1)

        scroll.setWidget(scroll_content)
        return scroll

    def _colorize_btn(self, btn, base_color, hover_color, pressed_color, text_color="white"):
        """
        Applies a custom background color to an extended-view control button
        while keeping the same padding/radius/font look as the base style,
        plus matching hover/pressed shades so it still feels interactive.
        """
        btn.setStyleSheet(btn.styleSheet() + f"""
            QPushButton {{
                background-color: {base_color}; border: 1px solid {base_color}; color: {text_color};
            }}
            QPushButton:hover {{ background-color: {hover_color}; border-color: {hover_color}; }}
            QPushButton:pressed {{ background-color: {pressed_color}; color: black; }}
        """)
        return btn

    def _build_extended_controls(self):
        """
        Builds the fixed multi-column control grid used in Extended view —
        no scrolling; everything sized to fit the maximized window at once,
        matching the projector-remote reference layout (4 audio columns on
        top, 3-column numpad below, tools/playback rows at the bottom).
        """
        container = QWidget()
        # Buttons here sit in a narrower column (half the window) with tight
        # 3-4 column grids, so they need smaller font/padding than the global
        # _EXTENDED_STYLE default — otherwise text like "KEY ♯" or
        # "🔁 Replay Song" gets squeezed/clipped inside the button.
        container.setStyleSheet("""
            QPushButton {
                background-color: #333; border: 1px solid #444;
                border-radius: 8px; padding: 14px 6px; font-weight: bold; font-size: 15px;
            }
            QPushButton:hover { background-color: #444; border-color: #555; }
            QPushButton:pressed { background-color: #00bcd4; color: black; }
        """)
        v = QVBoxLayout(container)
        v.setSpacing(10)
        v.setContentsMargins(0, 0, 0, 0)

        # --- Audio Controls (KEY / TEMPO / MEL-MPX / VOLUME columns) ---
        grid_audio = QGridLayout()
        grid_audio.setVerticalSpacing(8)
        grid_audio.setHorizontalSpacing(10)
        col_label_style = "color: #777; font-size: 12px;"
        for col, text in enumerate(["KEY", "TEMPO", "MEL/MPX", "VOLUME"]):
            lbl = QLabel(text)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet(col_label_style)
            grid_audio.addWidget(lbl, 0, col)

        btn_key_up = self.create_key_btn("KEY ♯", 'KEY_UP', expanding=True)
        btn_tem_up = self.create_key_btn("TEM +", 'TEMPO_UP', expanding=True)
        btn_mel = self.create_key_btn("MEL", 'MELODY', expanding=True)
        btn_vol_up = self.create_key_btn("VOL +", 'VOL_UP', expanding=True)
        btn_key_down = self.create_key_btn("KEY ♭", 'KEY_DOWN', expanding=True)
        btn_tem_down = self.create_key_btn("TEM -", 'TEMPO_DOWN', expanding=True)
        btn_mpx = self.create_key_btn("MPX", 'MPX', expanding=True)
        btn_vol_down = self.create_key_btn("VOL -", 'VOL_DOWN', expanding=True)

        # Key buttons — dark green
        for b in (btn_key_up, btn_key_down):
            self._colorize_btn(b, "#1b5e20", "#256b28", "#2e7d32")
        # Tempo buttons — dark blue
        for b in (btn_tem_up, btn_tem_down):
            self._colorize_btn(b, "#0d3b66", "#144a7c", "#1a5a94")
        # Melody button — dark pink
        self._colorize_btn(btn_mel, "#880e4f", "#9c1259", "#ad1457")
        # MPX button — dark violet
        self._colorize_btn(btn_mpx, "#4a148c", "#5b189e", "#6a1fb0")
        # Volume buttons — dark aqua
        for b in (btn_vol_up, btn_vol_down):
            self._colorize_btn(b, "#00695c", "#00786a", "#008577")

        grid_audio.addWidget(btn_key_up, 1, 0)
        grid_audio.addWidget(btn_tem_up, 1, 1)
        grid_audio.addWidget(btn_mel, 1, 2)
        grid_audio.addWidget(btn_vol_up, 1, 3)
        grid_audio.addWidget(btn_key_down, 2, 0)
        grid_audio.addWidget(btn_tem_down, 2, 1)
        grid_audio.addWidget(btn_mpx, 2, 2)
        grid_audio.addWidget(btn_vol_down, 2, 3)
        for col in range(4):
            grid_audio.setColumnStretch(col, 1)
        grid_audio.setRowStretch(0, 0)   # column-label row stays compact
        grid_audio.setRowStretch(1, 1)
        grid_audio.setRowStretch(2, 1)
        v.addLayout(grid_audio, 2)

        # --- Number Pad (3 columns, RES/0/CLR row) ---
        grid_num = QGridLayout()
        grid_num.setSpacing(10)
        keys = ['1', '2', '3', '4', '5', '6', '7', '8', '9']
        positions = [(0,0), (0,1), (0,2), (1,0), (1,1), (1,2), (2,0), (2,1), (2,2)]

        for i, key_char in enumerate(keys):
            row, col = positions[i]
            qt_key = getattr(Qt, f"Key_{key_char}")
            btn = QPushButton(key_char)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setStyleSheet("font-size: 20px;")
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            btn.clicked.connect(lambda _, k=qt_key, t=key_char: self.send_key(k, t))
            self._key_btns.setdefault(f"D{key_char}", []).append(btn)
            grid_num.addWidget(btn, row, col)

        res_btn_widget = self.create_key_btn("RES", 'RESERVE', expanding=True)
        self._colorize_btn(res_btn_widget, "#2e7d32", "#358a3a", "#3d9944")
        grid_num.addWidget(res_btn_widget, 3, 0)
        qt_key_0 = getattr(Qt, "Key_0")
        btn_0 = QPushButton("0")
        btn_0.setFocusPolicy(Qt.NoFocus)
        btn_0.setStyleSheet("font-size: 20px;")
        btn_0.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        btn_0.clicked.connect(lambda _, k=qt_key_0, t='0': self.send_key(k, t))
        self._key_btns.setdefault("D0", []).append(btn_0)
        grid_num.addWidget(btn_0, 3, 1)
        clr_btn_widget = self.create_key_btn("CLR", 'CLEAR', expanding=True)
        self._colorize_btn(clr_btn_widget, "#c62828", "#d32f2f", "#e53935")
        grid_num.addWidget(clr_btn_widget, 3, 2)
        for col in range(3):
            grid_num.setColumnStretch(col, 1)
        for row in range(4):
            grid_num.setRowStretch(row, 1)
        v.addLayout(grid_num, 4)

        # --- Reservation / queue navigation row ---
        res_btn = QHBoxLayout()
        res_btn.setSpacing(10)
        btn_1st = self.create_key_btn("1st", '1RSV', expanding=True)
        self._colorize_btn(btn_1st, "#1565c0", "#1769c9", "#1976d2")
        res_btn.addWidget(btn_1st)
        res_btn.addWidget(self.create_key_btn("< Q", 'QUEUEL', expanding=True))
        res_btn.addWidget(self.create_key_btn("Q >", 'QUEUER', expanding=True))
        btn_can = self.create_key_btn("CAN", 'CAN', expanding=True)
        self._colorize_btn(btn_can, "#e65100", "#ee5a00", "#f57c00")
        res_btn.addWidget(btn_can)
        v.addLayout(res_btn, 1)

        # --- Tools ---
        tools_layout = QHBoxLayout()
        tools_layout.setSpacing(10)
        for label, key in (("🖼 BGV", 'BGV'),
                           ("↻ Repeat Mode", 'REPEAT'), ("🔁 Replay Song", 'REPLAY')):
            btn = self.create_key_btn(label, key, expanding=True)
            btn.setStyleSheet("font-size: 13px;")
            tools_layout.addWidget(btn)
        v.addLayout(tools_layout, 1)

        # --- Playback ---
        play_layout = QHBoxLayout()
        play_layout.setSpacing(10)
        btn_play = self.create_key_btn("▶/II", 'PLAY', expanding=True)
        self._colorize_btn(btn_play, "#558b2f", "#5e9633", "#689f38")
        play_layout.addWidget(btn_play)
        btn_stop = self.create_key_btn("■ Stop", 'STOP', expanding=True)
        self._colorize_btn(btn_stop, "#c05a00", "#ce6200", "#e06600")
        play_layout.addWidget(btn_stop)
        btn_next = self.create_key_btn(">> Next", 'NEXT', expanding=True)
        self._colorize_btn(btn_next, "#8e24aa", "#9c27b0", "#ab47bc")
        play_layout.addWidget(btn_next)
        v.addLayout(play_layout, 1)

        return container

    # ── Song-search side panel helpers ──────────────────────────────────
    def _panel_extra_width(self):
        return (ProjectorSearchPanel.PANEL_WIDTH + 10) if getattr(self, '_search_panel_open', False) else 0

    def _screen_avail_width(self):
        scr = QApplication.primaryScreen()
        return scr.availableGeometry().width() if scr else 1600

    def _default_width(self, extended: bool = False):
        """Default window width: 1560 px (as designed) clamped to the screen;
        without the panel it falls back to the original narrow sizes."""
        if not self._search_panel_open:
            return 905 if extended else 490
        return max(self.minimumWidth(), min(1560 if not extended else 1810,
                                            self._screen_avail_width() - 40))

    def _resize_for_panel(self, visible: bool):
        """Showing the panel doubles the width (50/50 split); hiding halves it."""
        if self.isMaximized():
            return
        if visible:
            new_w = min(self.width() * 2, self._screen_avail_width() - 20)
        else:
            new_w = self.width() // 2
        self.resize(max(new_w, self.minimumWidth()), self.height())

    def set_search_panel_visible(self, visible: bool):
        """Show/hide the side search panel, growing/shrinking the window to match
        so the controls keep their size."""
        visible = bool(visible)
        if visible == self._search_panel_open:
            return
        self._search_panel_open = visible
        base_min_w = 900 if self.view_mode == 'extended' else 460
        self.setMinimumWidth(base_min_w + self._panel_extra_width())
        self._side_container.setVisible(visible)
        self.refresh_status()
        self.refresh_tickets(force=True)
        self._resize_for_panel(visible)
        if visible:
            self.search_panel.focus_search()

    def toggle_search_panel(self):
        """Ctrl+D: show/hide the song-search side panel."""
        self.set_search_panel_visible(not self._search_panel_open)

    def toggle_view_mode(self):
        """Ctrl+E: switch between Compact and Extended view."""
        self.set_view_mode('compact' if self.view_mode == 'extended' else 'extended')

    def focus_search_panel(self):
        """Mapped to the Search control button: open the panel if hidden and
        put the cursor in the search box."""
        if not self._search_panel_open:
            self.set_search_panel_visible(True)
        else:
            self.search_panel.focus_search()

    def apply_marquee_settings(self, settings):
        """Push the Display > Marquee settings to the dot-matrix display(s)."""
        for w in (getattr(self, 'vfd_compact', None), getattr(self, 'vfd_extended', None)):
            if w is not None and hasattr(w, 'set_marquee'):
                w.set_marquee(settings)

    def _sync_dot_code(self):
        """Lightweight 10 Hz push of the typed / playing code to the display."""
        app = self.app
        typed = self._typed_code()
        code = typed or getattr(app, 'current_song_code_playing', '') or ''
        for w in (getattr(self, 'vfd_compact', None), getattr(self, 'vfd_extended', None)):
            if w is not None:
                w.set_code(code, typing=bool(typed))
        self._sync_keypad_lights(typed)

    def _typed_code(self):
        app = self.app
        return (getattr(app, 'playback_song_code_input', '') or
                getattr(app, 'current_song_code_input', '') or '')

    def refresh_status(self):
        """
        Pulls live state from the main app/painter and updates:
          - the VFD widget(s) (code, disc spin, indicators)
          - the scrolling Playing / Next Song / input-info marquee rows
        Both the Compact and Extended pages have their own VFD/marquee
        widgets (vfd_compact/vfd_extended, etc.) — this updates whichever
        ones exist so the visible page is always current.
        Safe to call at any time (e.g. before the main app has played anything).
        """
        app     = self.app
        painter = getattr(app, 'painter', None)

        # ── Coin Mode: credits strip + voucher box visibility ──────────
        coin, balance = False, 0
        try:
            coin = bool(app.coin_mode_enabled())
            balance = int(app.credits.balance)
        except Exception:
            pass
        for lbl in self._credit_labels:
            lbl.setVisible(coin and self._coin_allowed(lbl))
            if coin:
                lbl.setText(f"COIN CREDITS: {balance}")
        sp = getattr(self, 'search_panel', None)
        if sp is not None:
            sp.sync_coin_mode()
        self.refresh_tickets()

        vfds     = [w for w in (getattr(self, 'vfd_compact', None), getattr(self, 'vfd_extended', None)) if w is not None]
        now_playing_marquees = [w for w in (getattr(self, 'now_playing_marquee_compact', None), getattr(self, 'now_playing_marquee_extended', None)) if w is not None]
        next_song_marquees   = [w for w in (getattr(self, 'next_song_marquee_compact', None), getattr(self, 'next_song_marquee_extended', None)) if w is not None]
        input_info_marquees  = [w for w in (getattr(self, 'input_info_marquee_compact', None), getattr(self, 'input_info_marquee_extended', None)) if w is not None]

        # ── Playing / Next Song ──────────────────────────────────────────
        playing_text = getattr(painter, 'info_text_playing', '') if painter else ''
        next_text    = getattr(painter, 'info_text_next',    '') if painter else ''
        for w in now_playing_marquees:
            w.setText(playing_text or '—')
        for w in next_song_marquees:
            w.setText(next_text or '—')

        # ── VFD: show typed digits live, fall back to the playing song code ──
        # Priority:
        #   1. playback_song_code_input – digits being typed while a song plays
        #   2. current_song_code_input  – digits typed while idle
        #   3. current_song_code_playing – the song actually on right now
        playback_typed = getattr(app, 'playback_song_code_input', '') or ''
        idle_typed     = getattr(app, 'current_song_code_input',  '') or ''
        playing_code   = getattr(app, 'current_song_code_playing', '') or ''
        code = playback_typed or idle_typed or playing_code

        is_typing = bool(playback_typed or idle_typed)
        for w in vfds:
            w.set_code(code, typing=is_typing)

        title = artist = ""
        is_typing = bool(playback_typed or idle_typed)
        if is_typing and code:
            try:
                song = app.find_song_by_code(code)
            except Exception:
                song = None
            if song:
                if song.get('type') not in ['midi', 'mp3', 'user_mtv', 'user_mp3', 'user_midi']:
                    title = f"({song.get('type', 'N/A').upper()} not playable)"
                else:
                    title  = song.get('name', 'Unknown Title')
                    artist = song.get('artistName', '')

        info_text = f"{title} — {artist}" if (title and artist) else (title or "")
        for w in input_info_marquees:
            w.setText(info_text)

        # ── VFD indicator state ──────────────────────────────────────────
        paused      = getattr(app, 'is_paused', False)
        has_song    = bool(getattr(painter, 'show_lyrics', False))
        mel_level   = getattr(app, 'current_melody_level', 0)
        mpx_mode    = getattr(app, 'multiplex_mode', 'STEREO')
        smart_link  = bool(getattr(app, 'settings', {}).get('show_smart_link', False))
        queue_cnt   = len(getattr(app, 'song_queue', []))

        if has_song and callable(getattr(app, 'current_play_time_ms', None)):
            try:
                elapsed_sec = int(app.current_play_time_ms() / 1000)
            except Exception:
                elapsed_sec = -1
        else:
            elapsed_sec = -1

        for w in vfds:
            w.set_spinning(has_song and not paused)
            w.set_playing(has_song and not paused)
            w.set_mel_level(mel_level)
            w.set_mpx_mode(mpx_mode)
            w.set_wifi(smart_link)
            w.set_queue_count(queue_cnt)
            w.set_elapsed(elapsed_sec)

        # ── Lyric sheet view (Extended mode only — skip the work otherwise) ──
        if self.view_mode == 'extended' and not self._fs_active:
            self._update_lyric_sheet_view()

    def _update_lyric_sheet_view(self):
        """
        Renders the FULL parsed lyric sheet for the currently loaded song
        (app.lines — a list of LyricLine objects, each with .full_text()),
        highlighting whichever line is actually being sung right now.

        NOTE: top_line_index/bottom_line_index only track which two lines are
        being *displayed* in the 2-line window — they lag behind the real
        singing position (and don't apply at all in 4-Lines mode). The main
        app computes the true "current_active_line" the same way in both
        _update_ui's 4-Lines branch and _broadcast_line_flip_if_changed:
        scan for the first line whose end-time hasn't passed yet. We
        replicate that exact calculation here so the highlight always
        matches what's actually being sung, regardless of display mode.
        """
        app = self.app
        all_lines = getattr(app, 'lines', None) or []

        if not all_lines:
            if self._lyric_sheet_song_id is not None:
                self.lyric_sheet_view.setPlainText("")
                self._lyric_sheet_song_id = None
                self._lyric_sheet_last_top_idx = None
            return

        # ── Compute the true active line — same algorithm as megaoke.py's
        # update loop (find first line whose end-time hasn't passed yet). ──
        active_idx = 0
        try:
            now_ms = app.current_play_time_ms() if callable(getattr(app, 'current_play_time_ms', None)) else 0
        except Exception:
            now_ms = 0

        get_end = getattr(app, 'get_line_end_time', None)
        if callable(get_end):
            active_idx = len(all_lines) - 1
            for i in range(len(all_lines)):
                try:
                    if now_ms < get_end(i):
                        active_idx = i
                        break
                except Exception:
                    active_idx = i
                    break
        else:
            # Fallback if get_line_end_time isn't available for some reason.
            active_idx = getattr(app, 'top_line_index', 0)

        # Identify "this song" cheaply via id() + line count, so we don't
        # rebuild the whole HTML block every tick — only when something changed.
        song_id = (id(all_lines), len(all_lines))
        line_changed = (active_idx != self._lyric_sheet_last_top_idx)

        if song_id == self._lyric_sheet_song_id and not line_changed:
            return   # nothing relevant changed — skip re-render

        def _esc(s):
            return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        html_lines = []
        for i, line_obj in enumerate(all_lines):
            try:
                text = _esc(line_obj.full_text())
            except Exception:
                text = ""
            if not text:
                text = "&nbsp;"
            if i == active_idx:
                html_lines.append(
                    f'<p id="active" style="background-color:#fff3b0; '
                    f'margin:2px 0; padding:2px 6px; border-radius:4px;">{text}</p>'
                )
            else:
                html_lines.append(f'<p style="margin:2px 0; padding:2px 6px;">{text}</p>')

        # Preserve the user's manual scroll position — setHtml() resets it,
        # so we save/restore rather than auto-scrolling to the active line.
        scrollbar = self.lyric_sheet_view.verticalScrollBar()
        prev_scroll_pos = scrollbar.value() if scrollbar else None

        self.lyric_sheet_view.setHtml("".join(html_lines))
        self._lyric_sheet_song_id = song_id
        self._lyric_sheet_last_top_idx = active_idx

        if prev_scroll_pos is not None:
            scrollbar.setValue(prev_scroll_pos)

    def _on_view_toggle(self, checked: bool):
        """Switches the remote between Compact and Extended layouts."""
        self.set_view_mode('extended' if checked else 'compact')

    def set_view_mode(self, mode: str):
        """
        mode: 'compact' (default small remote window) or
              'extended' (large windowed layout, enlarged buttons, lyric
              sheet view — resized bigger but NOT maximized, so the person
              can still move/resize it freely like any normal window).
        """
        if mode not in ('compact', 'extended') or mode == self.view_mode:
            return
        self.view_mode = mode

        if mode == 'extended':
            # Remember where/how big we were so we can restore on switch-back.
            self._saved_compact_geometry = self.geometry()
            self._saved_had_panel = self._search_panel_open

            self._page_stack.setCurrentIndex(1)
            self._page_stack.currentWidget().setStyleSheet(self._EXTENDED_STYLE)

            # Relax the compact-mode size caps — but stay a normal
            # (non-maximized) window so it can still be moved/resized.
            self.setMaximumHeight(16777215)
            self.setMinimumSize(900 + self._panel_extra_width(), 600)

            # Extended view is meant to be freely resizable/maximizable, so
            # add the maximize button (compact mode doesn't offer it).
            # setWindowFlags() recreates the native window handle, so the
            # widget must be re-shown for the new title-bar button to
            # actually appear (required on Windows).
            was_visible = self.isVisible()
            self.setWindowFlags(
                Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowMinimizeButtonHint
                | Qt.WindowMaximizeButtonHint | Qt.WindowCloseButtonHint
            )
            if was_visible:
                self.show()

            # Fixed target size (matches the reference layout), centered on
            # whichever screen the window currently sits on.
            target_w, target_h = self._default_width(extended=True), 645
            self.resize(target_w, target_h)
            screen = self.screen() if hasattr(self, 'screen') else None
            if screen is not None:
                avail = screen.availableGeometry()
                frame = self.frameGeometry()
                frame.moveCenter(avail.center())
                self.move(frame.topLeft())

            # Force a full lyric-sheet rebuild (song/line cache is reset so
            # the next refresh_status() re-renders from scratch).
            self._lyric_sheet_song_id = None
            self._lyric_sheet_last_top_idx = None
            self.refresh_status()
        else:
            self._page_stack.setCurrentIndex(0)
            self._page_stack.currentWidget().setStyleSheet(self._COMPACT_STYLE)

            # Compact mode has a fixed-ish size cap, so a maximized window
            # doesn't make sense here — drop back to normal before shrinking.
            if self.isMaximized():
                self.showNormal()

            self.setMinimumSize(460 + self._panel_extra_width(), 490)
            self.setMaximumHeight(720)
            if self._saved_compact_geometry is not None:
                self.setGeometry(self._saved_compact_geometry)
                # Panel may have been toggled while in Extended view
                if self._search_panel_open != self._saved_had_panel:
                    self._resize_for_panel(self._search_panel_open)
            else:
                self.resize(self._default_width(), 720)

            # Drop the maximize button again — compact mode never had one.
            was_visible = self.isVisible()
            self.setWindowFlags(
                Qt.Window | Qt.WindowStaysOnTopHint | Qt.WindowMinimizeButtonHint
                | Qt.WindowCloseButtonHint
            )
            if was_visible:
                self.show()

    # ── Full-screen remote ───────────────────────────────────────────────
    def toggle_fullscreen(self):
        if self.isFullScreen():
            self._exit_fullscreen()
        else:
            self._enter_fullscreen()

    def leave_fullscreen(self):
        if self.isFullScreen():
            self._exit_fullscreen()

    def _enter_fullscreen(self):
        self._fs_restore = {'mode': self.view_mode, 'panel': self._search_panel_open,
                            'geom': self.geometry()}
        if not self._search_panel_open:
            self.set_search_panel_visible(True)
        if self.view_mode != 'extended':
            self.set_view_mode('extended')
        self.setMinimumSize(0, 0)
        self.setMaximumHeight(16777215)
        self._apply_fs_scale(True)
        self._fs_active = True
        scr = self.screen() if hasattr(self, 'screen') else None
        H = scr.geometry().height() if scr is not None else 1080
        self._ext_left_col.removeWidget(self._ext_info_panel)
        self._fs_top_l.addWidget(self._ext_info_panel)        # LED screen across the top
        self._fs_top.setFixedHeight(max(210, H // 4))
        self._fs_top.setVisible(True)
        self._ext_left_widget.setVisible(False)               # no lyric view / left column
        self.showFullScreen()
        self.fs_btn.setText("\U0001F5D7 Exit Full Screen")

    def _exit_fullscreen(self):
        r, self._fs_restore = self._fs_restore, None
        self._apply_fs_scale(False)
        self._fs_active = False
        self._fs_top.setVisible(False)
        self._fs_top_l.removeWidget(self._ext_info_panel)
        self._ext_left_col.insertWidget(0, self._ext_info_panel)
        self._ext_left_widget.setVisible(True)
        self.showNormal()
        self.fs_btn.setText("\u26f6 Full Screen")
        if not r:
            return
        if r['mode'] == 'compact':
            self.set_view_mode('compact')
            if r['panel'] != self._search_panel_open:
                self.set_search_panel_visible(r['panel'])
        else:
            if r['panel'] != self._search_panel_open:
                self.set_search_panel_visible(r['panel'])
            self.setMinimumSize(900 + self._panel_extra_width(), 600)
            self.setGeometry(r['geom'])

    def _apply_fs_scale(self, on):
        """Bigger buttons / lyric text while full screen (restored afterwards)."""
        for b in list(self._latched):
            self._unlatch_btn(b, animate=False)
        scr = self.screen() if hasattr(self, 'screen') else None
        H = scr.geometry().height() if scr is not None else 1080
        page = self._page_stack.widget(1)
        if on:
            px_num, px_btn = max(24, H // 34), max(16, H // 56)
            for btn in page.findChildren(QPushButton):
                self._fs_orig_styles.setdefault(btn, btn.styleSheet())
                px = px_num if (len(btn.text()) == 1 and btn.text().isdigit()) else px_btn
                btn.setStyleSheet(self._fs_orig_styles[btn]
                                  + f"QPushButton {{ font-size: {px}px; }}")
            if self._lyric_orig_style is None:
                self._lyric_orig_style = self.lyric_sheet_view.styleSheet()
            self.lyric_sheet_view.setStyleSheet(
                self._lyric_orig_style + f"QTextEdit {{ font-size: {max(24, H // 26)}px; }}")
        else:
            for btn, st in self._fs_orig_styles.items():
                try:
                    btn.setStyleSheet(st)
                except RuntimeError:
                    pass
            self._fs_orig_styles.clear()
            if self._lyric_orig_style is not None:
                self.lyric_sheet_view.setStyleSheet(self._lyric_orig_style)
                self._lyric_orig_style = None

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key_Escape:
            if self.isFullScreen():
                self._exit_fullscreen()
            elif self._search_panel_open:
                self.set_search_panel_visible(False)
                self.setFocus()
            else:
                self.close()
            event.accept()
            return
        # Voucher key (default Ctrl+V): jump to the voucher box in this window
        try:
            if self.app.coin_mode_enabled() and \
                    self.app.event_matches_key_binding(event, "key_voucher"):
                self.focus_voucher_box()
                event.accept()
                return
        except Exception:
            pass
        # Forward physical keyboard presses to main app so keyboard control still works
        QApplication.sendEvent(self.app, event)
        event.accept()

    # ── Voucher box helpers ──────────────────────────────────────────────
    def focus_voucher_box(self):
        if not self._search_panel_open:
            self.set_search_panel_visible(True)
        self.search_panel.sync_coin_mode()
        self.activateWindow()
        self.search_panel.voucher_box.focus_entry()

    def on_voucher_result(self, ok, songs, message):
        """Called by the main app after ANY voucher attempt (on-screen or from
        the voucher box): flash +N on the LED matrix and show the result."""
        if ok and songs:
            for w in (getattr(self, 'vfd_compact', None), getattr(self, 'vfd_extended', None)):
                if w is not None and hasattr(w, 'flash_text'):
                    w.flash_text(f"+{songs}", 3.0)
        try:
            self.search_panel.voucher_box.show_result(ok, songs, message)
        except Exception:
            pass
        self.refresh_status()

    # ── Keyboard -> button lighting ──────────────────────────────────────
    _LIT_CSS = ("QPushButton, QPushButton:hover, QPushButton:pressed {"
                " background-color: #00e5ff; color: #000000; border: 2px solid #ffffff; }")
    _LIT_MS = 180
    # (key-binding id in the main app, remote button id)
    _KEY_ACTION_BTNS = (
        ("key_reserve", "RESERVE"),
        ("key_playback_mode", "REPEAT"), ("key_transpose_up", "KEY_UP"),
        ("key_transpose_down", "KEY_DOWN"), ("key_volume_up", "VOL_UP"),
        ("key_volume_down", "VOL_DOWN"), ("key_tempo_up", "TEMPO_UP"),
        ("key_tempo_down", "TEMPO_DOWN"), ("key_melody", "MELODY"),
        ("key_first_res", "1RSV"), ("key_left", "QUEUEL"), ("key_right", "QUEUER"),
        ("key_cancel", "CAN"), ("key_bgv_cycle", "BGV"),
    )

    def _button_id_for_key_event(self, ev):
        k = ev.key()
        ctrl = bool(ev.modifiers() & Qt.ControlModifier)
        if Qt.Key_0 <= k <= Qt.Key_9 and not ctrl:
            return f"D{k - Qt.Key_0}"
        if k == Qt.Key_F3:
            return "MPX"
        if ctrl and k == Qt.Key_R:
            return "REPLAY"
        if k in (Qt.Key_Return, Qt.Key_Enter):
            return "RESERVE" if self._typed_code() else "PLAY"
        match = self.app.event_matches_key_binding
        for action, btn_id in self._KEY_ACTION_BTNS:
            if match(ev, action):
                return btn_id
        if k == Qt.Key_BracketRight:
            return "TEMPO_UP"
        if k == Qt.Key_BracketLeft:
            return "TEMPO_DOWN"
        return None

    def light_key_event(self, ev):
        """Called by the main app for every key press while in projector mode.
        Digits latch their on-screen keys until the number is reserved/cleared;
        RES / 1ST press in and the lit keypad retracts."""
        if not self.isVisible():
            return
        try:
            btn_id = self._button_id_for_key_event(ev)
        except Exception:
            return
        if btn_id is None:
            return
        if btn_id in ("RESERVE", "1RSV"):
            self._latch_block = self._typed_code() or None
            for btn in self._key_btns.get(btn_id, ()):
                self._light_btn(btn)
            QTimer.singleShot(0, self._retract_keypad)      # after the app handled it
            return
        if len(btn_id) == 2 and btn_id[0] == "D" and btn_id[1].isdigit():
            for btn in self._key_btns.get(btn_id, ()):
                if btn in self._latched:
                    self._blink_latched(btn)                # repeated digit
            QTimer.singleShot(0, lambda: self._sync_keypad_lights(self._typed_code()))
            return
        for btn in self._key_btns.get(btn_id, ()):
            self._light_btn(btn)

    # ── latched keypad lights (digits stay lit while typed, then retract) ──
    _LATCH_CSS = ("QPushButton, QPushButton:hover, QPushButton:pressed {"
                  " background-color: #00e5ff; color: #000000; border: 3px solid #ffffff; }")
    _BLINK_CSS = ("QPushButton, QPushButton:hover, QPushButton:pressed {"
                  " background-color: #ffffff; color: #000000; border: 3px solid #00e5ff; }")
    _RETRACT_CSS = ("QPushButton, QPushButton:hover, QPushButton:pressed {"
                    " background-color: #006978; color: #b2ebf2; border: 2px solid #00bcd4; }")

    def _latch_btn(self, btn):
        if btn in self._latched:
            return
        orig = self._retracting.pop(btn, None)
        if orig is None:
            orig = btn.styleSheet()
        self._latched[btn] = orig
        btn.setStyleSheet(orig + self._LATCH_CSS)

    def _unlatch_btn(self, btn, animate=True):
        orig = self._latched.pop(btn, None)
        if orig is None:
            return
        if animate:
            self._retracting[btn] = orig
            btn.setStyleSheet(orig + self._RETRACT_CSS)
            QTimer.singleShot(90, lambda b=btn: self._restore_btn(b))
        else:
            btn.setStyleSheet(orig)

    def _restore_btn(self, btn):
        orig = self._retracting.pop(btn, None)
        if orig is not None:
            btn.setStyleSheet(orig)

    def _blink_latched(self, btn):
        orig = self._latched.get(btn)
        if orig is None:
            return
        btn.setStyleSheet(orig + self._BLINK_CSS)
        QTimer.singleShot(80, lambda b=btn: (b.setStyleSheet(self._latched[b] + self._LATCH_CSS)
                                             if b in self._latched else None))

    def _retract_keypad(self):
        """Release every lit digit key one after another (ripple)."""
        pending = [b for b in self._latched if b not in self._retract_q]
        for i, btn in enumerate(pending):
            self._retract_q.add(btn)
            QTimer.singleShot(i * 40, lambda b=btn: self._finish_retract(b))

    def _finish_retract(self, btn):
        self._retract_q.discard(btn)
        self._unlatch_btn(btn, animate=True)

    def _sync_keypad_lights(self, typed):
        """Keep the on-screen digits lit to match the code being typed."""
        typed = typed or ""
        if not typed:
            self._latch_block = None
        elif self._latch_block is not None:
            if typed == self._latch_block:
                typed = ""                  # just reserved, code kept: stay retracted
            else:
                self._latch_block = None
        want = {ch for ch in typed if ch.isdigit()}
        for d in "0123456789":
            if d in want:
                for btn in self._key_btns.get("D" + d, ()):
                    self._latch_btn(btn)
        if not want:
            if self._latched:
                self._retract_keypad()
        else:
            for d in "0123456789":
                if d not in want:
                    for btn in self._key_btns.get("D" + d, ()):
                        self._unlatch_btn(btn)

    def _on_reserve_btn_clicked(self):
        self._latch_block = self._typed_code() or None
        self._retract_keypad()

    def _light_btn(self, btn):
        st = self._lit.get(btn)
        if st is None:
            orig = btn.styleSheet()
            btn.setStyleSheet(orig + self._LIT_CSS)
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda b=btn: self._unlight_btn(b))
            self._lit[btn] = (orig, timer)
        else:
            timer = st[1]
        timer.start(self._LIT_MS)      # key repeat keeps it lit; fades after release

    def _unlight_btn(self, btn):
        st = self._lit.pop(btn, None)
        if st is None:
            return
        orig, timer = st
        btn.setStyleSheet(orig)
        timer.deleteLater()

    def keyReleaseEvent(self, event: QKeyEvent):
        QApplication.sendEvent(self.app, event)
        event.accept()

    def create_key_btn(self, text, map_key, expanding=False):
        btn = QPushButton(text)
        btn.setFocusPolicy(Qt.NoFocus)
        if expanding:
            # QPushButton is vertically Fixed by default, which means it
            # ignores stretch space from its parent layout. Extended view
            # wants buttons to grow with the window; compact view (the
            # original scrollable single-column layout) was never designed
            # for that and looks broken/stretched if every button expands,
            # so this only applies when explicitly requested.
            btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        if map_key in self.KEY_MAP:
            mapping = self.KEY_MAP[map_key]
            # If mapping is a Qt key integer -> send key events (old behavior)
            if isinstance(mapping, int):
                key_code = mapping
                btn.clicked.connect(lambda _, k=key_code: self.send_key(k))
            # If mapping is a callable -> call it directly
            elif callable(mapping):
                btn.clicked.connect(lambda _, fn=mapping: fn())
            # If mapping is a string -> treat as method name on self, main app, or as Qt attr fallback
            elif isinstance(mapping, str):
                # Check self first (e.g. nav_queue_right/left wrappers), then main app
                if hasattr(self, mapping) and callable(getattr(self, mapping)):
                    btn.clicked.connect(lambda _, name=mapping: getattr(self, name)())
                elif hasattr(self.app, mapping) and callable(getattr(self.app, mapping)):
                    btn.clicked.connect(lambda _, name=mapping: self._call_app_method(name))
                else:
                    # try resolving it as Qt.Key_<NAME> e.g. mapping == 'Key_F7' or 'F7'
                    qt_key = getattr(Qt, mapping, None)
                    if qt_key is None:
                        # try with prefix Key_
                        qt_key = getattr(Qt, f"Key_{mapping}", None)
                    if isinstance(qt_key, int):
                        btn.clicked.connect(lambda _, k=qt_key: self.send_key(k))
                    else:
                        btn.setEnabled(False)
                        btn.setToolTip("Key/method not mapped")
            else:
                btn.setEnabled(False)
                btn.setToolTip("Unsupported mapping type")
        else:
            btn.setEnabled(False)
            btn.setToolTip("Key not mapped")
        if map_key in ('RESERVE', '1RSV'):
            btn.clicked.connect(self._on_reserve_btn_clicked)
        self._key_btns.setdefault(map_key, []).append(btn)
        return btn

    def send_key(self, key_code, text=""):
        """Simulates a key press + release on the main application window."""
        press_event = QKeyEvent(QEvent.KeyPress, key_code, Qt.NoModifier, text)
        QApplication.sendEvent(self.app, press_event)
        release_event = QKeyEvent(QEvent.KeyRelease, key_code, Qt.NoModifier, text)
        QApplication.sendEvent(self.app, release_event)

    def clear_number_input(self):
        """Clears all typed digits from both idle and playback input buffers."""
        self.app.current_song_code_input  = ""
        self.app.playback_song_code_input = ""
        # Refresh the idle display so the main screen also clears
        if hasattr(self.app, 'update_idle_display'):
            self.app.update_idle_display()
        if hasattr(self.app, 'update_playback_input_display'):
            self.app.update_playback_input_display()
        self.refresh_status()

    def nav_queue_right(self):
        self.app.navigate_queue(1)

    def nav_queue_left(self):
        self.app.navigate_queue(-1)

    def _call_app_method(self, name: str):
        """Call a method on the main app, with smart handling for methods that require a song code."""
        if not hasattr(self.app, name):
            return
        method = getattr(self.app, name)
        if not callable(method):
            return
        try:
            return method()
        except TypeError as e:
            if name == 'reserve_song':
                code = ""
                try:
                    if getattr(self.app, 'painter', None) and getattr(self.app.painter, 'show_lyrics', False):
                        code = getattr(self.app, 'playback_song_code_input', "")
                    else:
                        code = getattr(self.app, 'current_song_code_input', "")
                except Exception:
                    code = ""
                if code:
                    try:
                        return method(str(code))
                    except Exception:
                        return
                else:
                    # if no code, fallback: call reserve_song() without argument if possible
                    try:
                        return method()
                    except Exception:
                        return
            else:
                # Generic fallback: try one None arg (some methods accept optional param)
                try:
                    return method(None)
                except Exception:
                    # give up silently
                    return

    def create_separator(self):
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        line.setFixedHeight(2)
        return line

    def closeEvent(self, event):
        self.leave_fullscreen()
        if self.app.is_projector_mode:
            self.app.toggle_projector_mode()
        event.accept()

class SongMenuDialog(QDialog):
    def __init__(self, song_database: List[Dict], language_map: Dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Song List")
        self.setWindowIcon(QIcon(":/icons/playlist.ico"))
        self.setModal(False)
        self.main_window = parent
        self.song_database = song_database
        self.language_map = language_map
        self.setWindowFlags(self.windowFlags() | Qt.WindowMinimizeButtonHint | Qt.WindowCloseButtonHint)

        # --- 1. PREPARE LANGUAGE GROUPS (Unified Tabs) ---
        self.tab_groups = self.organize_languages()

        self.current_songs_list = []
        self.full_song_list_cache = self.build_full_list()

        self.resize(1000, 650)
        self.current_action_row = -1

        # Main layout
        main_layout = QVBoxLayout()
        main_layout.setSpacing(5)
        main_layout.setContentsMargins(5, 5, 5, 5)

        # --- SEARCH BAR ---
        search_layout = QHBoxLayout()
        search_label = QLabel("Search:")
        search_label.setStyleSheet("font-weight: bold;")
        search_layout.addWidget(search_label)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Filter by code, title, or artist...")
        search_layout.addWidget(self.search_box)
        main_layout.addLayout(search_layout)

        # --- TABS SETUP ---
        self.lang_tab_widget = QTabWidget()
        self.lang_tab_widget.setStyleSheet("""
            QTabBar::tab {
                background: #d0d0d0; border: 1px solid #999; padding: 8px 15px;
                border-top-left-radius: 4px; border-top-right-radius: 4px; min-width: 80px;
            }
            QTabBar::tab:selected {
                background: #87CEFA; border-bottom-color: #87CEFA; font-weight: bold;
            }
            QTabBar::scroller { width: 60px; }
            QTabBar QToolButton { background-color: #e0e0e0; border: 1px solid #999; width: 40px; height: 35px; }
            QTabBar::tab:hover { background: #b3e5fc; }
        """)

        # Create Tabs based on Groups
        self.tab_index_to_ids = {} # Map tab index -> List of allowed Language IDs

        for i, (group_name, allowed_ids) in enumerate(self.tab_groups):
            self.lang_tab_widget.addTab(QWidget(), group_name)
            self.tab_index_to_ids[i] = set(allowed_ids) if allowed_ids is not None else None

        self.lang_tab_widget.currentChanged.connect(self.on_filter_changed)
        main_layout.addWidget(self.lang_tab_widget)

        # --- CONTENT AREA ---
        content_layout = QHBoxLayout()

        # Alphabet Sorter (Left)
        self.alpha_list_widget = QListWidget()
        self.alpha_list_widget.setSpacing(4)
        alpha_items = ['@', '#', '?'] + [chr(ord('A') + i) for i in range(26)]
        for item in alpha_items:
            list_item = QListWidgetItem(item)
            list_item.setTextAlignment(Qt.AlignCenter)
            self.alpha_list_widget.addItem(list_item)

        self.alpha_list_widget.currentItemChanged.connect(self.on_filter_changed)
        content_layout.addWidget(self.alpha_list_widget)

        # Song Table (Right)
        self.song_table_widget = QTableWidget()
        self.song_table_widget.setColumnCount(5)
        self.song_table_widget.setStyleSheet("QTableWidget::item:selected { background-color: #87CEFA; color: black; }")
        self.song_table_widget.setHorizontalHeaderLabels(["", "Code", "Title", "Singer", "Actions"])
        self.song_table_widget.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.song_table_widget.setSelectionMode(QAbstractItemView.SingleSelection)
        self.song_table_widget.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.song_table_widget.itemDoubleClicked.connect(self.on_double_click)
        self.song_table_widget.setAlternatingRowColors(True)
        self.song_table_widget.setMouseTracking(True)
        self.song_table_widget.cellEntered.connect(self.on_cell_hover)
        self.song_table_widget.cellClicked.connect(self.show_action_buttons)

        header = self.song_table_widget.horizontalHeader()
        for i, width in enumerate([44, 110, 320, 270, 160]):
            header.setSectionResizeMode(i, QHeaderView.Fixed)
            self.song_table_widget.setColumnWidth(i, width)

        self.song_table_widget.verticalHeader().setVisible(False)
        self.song_table_widget.setFocusPolicy(Qt.NoFocus)

        content_layout.addWidget(self.song_table_widget)
        main_layout.addLayout(content_layout, 1)

        self.setLayout(main_layout)

        # Search Timer Setup
        self.search_timer = QTimer()
        self.search_timer.setSingleShot(True)
        self.search_timer.timeout.connect(self.filter_and_display_songs)
        self.search_box.textChanged.connect(self.on_search_text_changed)

        # FIX: setCurrentRow(0) below fires currentItemChanged -> on_filter_changed()
        # -> a synchronous filter_and_display_songs() run, BEFORE the deferred
        # singleShot call further down also runs it. On large databases (80k+
        # songs) this meant the full O(n) scan + table populate ran TWICE on
        # dialog open. Block the signal here since the singleShot below already
        # guarantees the initial population.
        self.alpha_list_widget.blockSignals(True)
        self.alpha_list_widget.setCurrentRow(0)
        self.alpha_list_widget.blockSignals(False)
        # Defer initial table population so the dialog renders before the
        # potentially-expensive row-building loop runs on the main thread.
        QTimer.singleShot(0, self.filter_and_display_songs)

    def organize_languages(self):
        """
        Groups language IDs into unified categories (Main, Media, etc.)
        Returns a list of tuples: [("ALL", None), ("MAIN", [1, 2]), ...]
        """
        groups = {
            "MAIN": [], "MEDIA": [], "CHINESE": [], "KOREAN": [],
            "JAPANESE": [], "LATIN": [], "VIETNAMESE": [], "INTERNATIONAL": []
        }

        def matches(name, keywords):
            n = name.upper()
            return any(k in n for k in keywords)

        if self.language_map:
            for lid, name in self.language_map.items():
                if matches(name, ["TAGALOG", "FILIPINO", "PHILIPPINE", "ENGLISH", "POP", "OPM", "GOSPEL", "REGIONAL", "MANILA", "NEW SONG"]):
                    groups["MAIN"].append(lid)
                
                # [FIXED] Added "USER MIDI" and "MIDI" to keywords here
                elif matches(name, ["MP3", "MTV", "USER MIDI", "MIDI"]): 
                    groups["MEDIA"].append(lid)
                    
                elif matches(name, ["CHINESE", "CHINA", "TAIWAN", "HONGKONG", "MANDARIN", "CANTONESE", "MINNAN"]):
                    groups["CHINESE"].append(lid)
                elif matches(name, ["KOREA", "KOREAN"]):
                    groups["KOREAN"].append(lid)
                elif matches(name, ["JAPAN", "JAPANESE"]):
                    groups["JAPANESE"].append(lid)
                elif matches(name, ["SPANISH", "PORTUGUES", "ESPANOL", "ITALIANO"]):
                    groups["LATIN"].append(lid)
                elif matches(name, ["VIETNAM", "VIETNAMESE", "REMIX", "CA SI"]):
                    groups["VIETNAMESE"].append(lid)
                elif matches(name, ["RUSSIA", "INDONESIA", "INDIA", "THAI", "MALAYSIA", "FRENCH"]):
                    groups["INTERNATIONAL"].append(lid)

        # Build ordered list
        result = [("ALL", None)]
        order = ["MAIN", "MEDIA", "CHINESE", "KOREAN", "JAPANESE", "LATIN", "VIETNAMESE", "INTERNATIONAL"]

        for key in order:
            if groups[key]:
                result.append((key, groups[key]))

        return result

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key_Q:
            self.reject()
        else:
            super().keyPressEvent(event)

    def set_font(self, font: QFont):
        self.search_box.setFont(font)
        self.song_table_widget.setFont(font)
        self.lang_tab_widget.setFont(font)
        alpha_font = QFont(font)
        alpha_font.setPointSize(font.pointSize())
        self.alpha_list_widget.setFont(alpha_font)
        fm = QFontMetrics(font)
        self.song_table_widget.verticalHeader().setDefaultSectionSize(fm.height() + 8)
        fm_alpha = QFontMetrics(alpha_font)
        char_width = fm_alpha.horizontalAdvance("@")
        self.alpha_list_widget.setFixedWidth(char_width + 45)

        # FIX: icon (col 0) and code (col 1) widths were hardcoded pixel
        # values that didn't scale with the font actually applied here.
        # At larger app font sizes this caused the emoji icon and the
        # 6-digit zero-padded code to get elided into "...". Recompute
        # both from real font metrics with generous padding instead.
        icon_width = fm.horizontalAdvance("🎞️") + 20
        code_width = fm.horizontalAdvance("000000") + 24
        header = self.song_table_widget.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        self.song_table_widget.setColumnWidth(0, max(44, icon_width))
        self.song_table_widget.setColumnWidth(1, max(90, code_width))

    def refresh_data(self):
        if self.main_window and hasattr(self.main_window, 'song_database'):
            self.song_database = self.main_window.song_database
            self.language_map = self.main_window.language_map # Update lang map too

            # Re-organize groups in case new languages were added (User Content)
            self.tab_groups = self.organize_languages()
            self.lang_tab_widget.clear()
            self.tab_index_to_ids.clear()
            for i, (group_name, allowed_ids) in enumerate(self.tab_groups):
                self.lang_tab_widget.addTab(QWidget(), group_name)
                self.tab_index_to_ids[i] = set(allowed_ids) if allowed_ids is not None else None

        self.full_song_list_cache = self.build_full_list()
        self.filter_and_display_songs()

    def build_full_list(self) -> List[Dict]:
        song_list = []
        for song in self.song_database:
            song_type = song.get('type')

            # [MODIFIED] Allow user_midi
            if song_type not in ('midi', 'mp3', 'mtv', 'user_mtv', 'user_mp3', 'user_midi'):
                continue

            icon = "🎵"
            if song_type in ('user_mtv', 'mtv'): icon = "🎞️"
            elif song_type in ('user_mp3', 'mp3'): icon = "💿"
            elif song_type == 'user_midi': icon = "🎹" # [NEW] Icon for User MIDI

            title = song.get("name", "N/A")
            singer = song.get("artistName", "N/A")
            from megaoke.app import _norm_search_text, _compact_search_text
            t_comp = _compact_search_text(title)
            s_comp = _compact_search_text(singer)
            song_data = {
                "code": str(song.get("code", 0)).zfill(6),
                "title": title,
                "singer": singer,
                "title_norm": _norm_search_text(title),
                "title_compact": t_comp,
                "title_spaceless": t_comp.replace(" ", ""),
                "singer_norm": _norm_search_text(singer),
                "singer_compact": s_comp,
                "singer_spaceless": s_comp.replace(" ", ""),
                "lang_id": song.get("lang_id", 0),
                "sort_char": song.get("sort_char", "?"),
                "icon": icon
            }
            song_list.append(song_data)
        return song_list

    def on_filter_changed(self):
        if self.search_box.text().strip():
            self.search_timer.start(50)
        else:
            self.filter_and_display_songs()

    def on_search_text_changed(self):
        search_text = self.search_box.text().strip()
        is_searching = bool(search_text)
        self.alpha_list_widget.setEnabled(not is_searching)
        if is_searching and self.alpha_list_widget.currentItem().text() != "@":
            self.alpha_list_widget.blockSignals(True)
            self.alpha_list_widget.setCurrentRow(0)
            self.alpha_list_widget.blockSignals(False)
        self.search_timer.start(250)

    def filter_and_display_songs(self):
        self.current_action_row = -1

        current_alpha_item = self.alpha_list_widget.currentItem()
        alpha_filter = current_alpha_item.text() if current_alpha_item else '@'

        tab_index = self.lang_tab_widget.currentIndex()
        allowed_ids = self.tab_index_to_ids.get(tab_index) # Set of IDs or None

        search_text = self.search_box.text().lower().strip()
        if search_text:
            from megaoke.app import _norm_search_text, _compact_search_text
            q_norm = _norm_search_text(search_text)
            q_comp = _compact_search_text(search_text)
            q_ns = q_comp.replace(" ", "")
        else:
            q_norm = ""
            q_comp = ""
            q_ns = ""
        filtered_list = []

        for song in self.full_song_list_cache:
            # 1. Filter by Language Group
            if allowed_ids is not None:
                if song["lang_id"] not in allowed_ids:
                    continue

            # 2. Filter by Search Text OR Alphabet
            if search_text:
                matched = (
                    search_text in song["code"] or
                    search_text in song["title"].lower() or
                    search_text in song["singer"].lower() or
                    (q_norm and (q_norm in song["title_norm"] or q_norm in song["singer_norm"])) or
                    (q_comp and (q_comp in song["title_compact"] or q_comp in song["singer_compact"])) or
                    (q_ns and (q_ns in song["title_spaceless"] or q_ns in song["singer_spaceless"]))
                )
                if not matched:
                    continue
            else:
                if alpha_filter != '@' and song["sort_char"] != alpha_filter:
                    continue

            filtered_list.append(song)

        self.song_table_widget.setSortingEnabled(False)
        # FIX: suppress repaint/relayout while inserting rows. Without this,
        # each setItem() call can trigger a viewport relayout — on weak
        # integrated GPUs (older laptops) this is the dominant cost once the
        # song database grows past ~80k entries, far more than the raw Python
        # loop time. setUpdatesEnabled(False) batches all of it into a single
        # repaint at the end.
        self.song_table_widget.setUpdatesEnabled(False)
        self.song_table_widget.setRowCount(0)

        self.current_songs_list = filtered_list
        self.song_table_widget.setRowCount(len(filtered_list))

        for row, song in enumerate(filtered_list):
            self.song_table_widget.setItem(row, 0, QTableWidgetItem(song["icon"]))
            self.song_table_widget.setItem(row, 1, QTableWidgetItem(song["code"]))
            self.song_table_widget.setItem(row, 2, QTableWidgetItem(song["title"]))
            self.song_table_widget.setItem(row, 3, QTableWidgetItem(song["singer"]))

        self.song_table_widget.setUpdatesEnabled(True)
        self.song_table_widget.setSortingEnabled(True)

    # --- ACTION BUTTONS (Hover) ---
    def on_cell_hover(self, row, col):
        if row != self.current_action_row:
            self.show_action_buttons(row)

    def show_action_buttons(self, row, col=None):
        if self.current_action_row != -1 and self.current_action_row != row:
            self.song_table_widget.removeCellWidget(self.current_action_row, 4)

        self.current_action_row = row
        if self.song_table_widget.cellWidget(row, 4): return

        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignCenter)

        btn_style = """
            QPushButton { background-color: #e0e0e0; border: 1px solid #999; border-radius: 4px; font-weight: bold; font-size: 13px; padding: 2px; }
            QPushButton:hover { background-color: #b3e5fc; border-color: #039be5; }
            QPushButton:pressed { background-color: #81d4fa; }
        """

        btn_res = QPushButton("R")
        btn_res.setFixedSize(45, 28)
        btn_res.setStyleSheet(btn_style)
        btn_res.clicked.connect(lambda: self.action_reserve(row))

        btn_1st = QPushButton("1st")
        btn_1st.setFixedSize(45, 28)
        btn_1st.setStyleSheet(btn_style)
        btn_1st.clicked.connect(lambda: self.action_priority(row))

        btn_play = QPushButton("▶️")
        btn_play.setFixedSize(45, 28)
        btn_play.setStyleSheet(btn_style)
        btn_play.clicked.connect(lambda: self.action_play(row))

        layout.addWidget(btn_res)
        layout.addWidget(btn_1st)
        layout.addWidget(btn_play)

        self.song_table_widget.setCellWidget(row, 4, container)

    def get_code_at_row(self, row):
        item = self.song_table_widget.item(row, 1)
        return item.text() if item else None

    def action_reserve(self, row):
        code = self.get_code_at_row(row)
        if code and self.main_window:
            self.main_window.reserve_song(code)

    def action_priority(self, row):
        code = self.get_code_at_row(row)
        if code and self.main_window:
            self.main_window.reserve_song_first(code)

    def action_play(self, row):
        code = self.get_code_at_row(row)
        if code and self.main_window:
            if hasattr(self.main_window, 'request_play_song'):
                if self.main_window.request_play_song(code):
                    self.close()
            else:
                self.main_window.play_song_by_code(code)
                self.close()

    def on_double_click(self, item: QTableWidgetItem):
        self.action_reserve(item.row())

    def contextMenuEvent(self, event):
        item = self.song_table_widget.itemAt(self.song_table_widget.viewport().mapFromGlobal(event.globalPos()))
        if not item: return

        row = item.row()
        code = self.get_code_at_row(row)
        if not code: return

        menu = QMenu(self)
        edit_action = menu.addAction("Edit Song")
        delete_action = menu.addAction("Delete Song")

        action = menu.exec_(event.globalPos())

        if action == edit_action:
            if hasattr(self.main_window, 'on_edit_song'):
                self.main_window.on_edit_song(code)
                self.refresh_data()
        elif action == delete_action:
            if hasattr(self.main_window, 'on_delete_song'):
                self.main_window.on_delete_song(code)
                self.refresh_data()

# --- 2. NEW EDIT SONG DIALOG ---
class EditSongDialog(QDialog):
    def __init__(self, mega_file, song_index, parent=None):
        super().__init__(parent)
        self.mega_file = mega_file
        self.song_index = song_index
        self.song = mega_file.songs[song_index]
        self.result = None

        self.setWindowTitle(f"Edit Song: {self.song.code}")
        self.setWindowIcon(QIcon(":/icons/midi.ico"))
        self.resize(500, 450)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.code_spin = QSpinBox()
        self.code_spin.setRange(1, 999999)
        self.code_spin.setButtonSymbols(QSpinBox.NoButtons)
        self.code_spin.setValue(self.song.code)
        form.addRow("Code:", self.code_spin)

        self.title_edit = QLineEdit(self.song.name)
        form.addRow("Title:", self.title_edit)

        # Get Singer Name safely
        singer_name = "Unknown"
        if self.song.singer_idx < len(mega_file.singers):
            singer_name = mega_file.singers[self.song.singer_idx].name
        self.artist_edit = QLineEdit(singer_name)
        form.addRow("Artist:", self.artist_edit)

        self.lang_combo = QComboBox()
        self.lang_combo.setEditable(True)
        self.lang_combo.addItems([l.name for l in mega_file.languages])
        if self.song.lang_id < len(mega_file.languages):
            self.lang_combo.setCurrentIndex(self.song.lang_id)
        form.addRow("Language/Encoding:", self.lang_combo)

        self.genre_combo = QComboBox()
        self.genre_combo.addItems([s.name for s in mega_file.styles])
        # Map style code to index (styles usually start at 1)
        style_idx = next((i for i, s in enumerate(mega_file.styles) if s.code == self.song.style), 0)
        self.genre_combo.setCurrentIndex(style_idx)
        form.addRow("Genre:", self.genre_combo)

        layout.addLayout(form)

        # File Replacement (Optional)
        grp_file = QGroupBox("Replace Source Files")
        grp_file.setCheckable(True)
        grp_file.setChecked(False)
        self.replace_group = grp_file

        f_layout = QFormLayout(grp_file)

        self.midi_path = QLineEdit()
        self.midi_btn = QPushButton("Browse MIDI...")
        self.midi_btn.clicked.connect(lambda: self.browse(self.midi_path, "MIDI (*.mid)"))
        f_layout.addRow("MIDI File:", self.midi_path)
        f_layout.addRow("", self.midi_btn)

        self.mp3_path = QLineEdit()
        self.mp3_btn = QPushButton("Browse MP3...")
        self.mp3_btn.clicked.connect(lambda: self.browse(self.mp3_path, "Audio (*.mp3)"))
        f_layout.addRow("MP3 File:", self.mp3_path)
        f_layout.addRow("", self.mp3_btn)

        layout.addWidget(grp_file)

        btns = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def browse(self, field, filter_str):
        p, _ = QFileDialog.getOpenFileName(self, "Select File", "", filter_str)
        if p: field.setText(p)

    def save(self):
        self.result = {
            'code': self.code_spin.value(),
            'title': self.title_edit.text(),
            'artist': self.artist_edit.text(),
            'lang': self.lang_combo.currentText(),
            'style': self.genre_combo.currentText(),
            'replace': self.replace_group.isChecked(),
            'midi_path': self.midi_path.text(),
            'mp3_path': self.mp3_path.text()
        }
        self.accept()

class AddSongDialog(QDialog):
    def __init__(self, mega_file, parent=None):
        super().__init__(parent)
        self.mega_file = mega_file
        self.result = None
        self.resize(550, 450)
        self.setWindowTitle("Add Song")
        self.setWindowIcon(QIcon(":/icons/midi.ico"))

        layout = QVBoxLayout(self)

        # Mode Selection
        mode_layout = QHBoxLayout()
        self.rb_midi = QRadioButton("Standard MIDI")
        self.rb_mp3 = QRadioButton("MP3 Song (Audio + Lyrics)")
        self.rb_midi.setChecked(True)
        self.rb_midi.toggled.connect(self.toggle_mode)
        mode_layout.addWidget(self.rb_midi)
        mode_layout.addWidget(self.rb_mp3)
        layout.addLayout(mode_layout)

        # Form
        form = QFormLayout()
        self.code_spin = QSpinBox()
        self.code_spin.setRange(1, 999999)
        self.code_spin.setButtonSymbols(QSpinBox.NoButtons)
        self.code_spin.setValue(mega_file.find_gap_code())
        form.addRow("Code:", self.code_spin)

        self.title_edit = QLineEdit()
        self.artist_edit = QLineEdit()
        form.addRow("Title:", self.title_edit)
        form.addRow("Artist:", self.artist_edit)

        self.lang_combo = QComboBox()
        self.lang_combo.setEditable(True)
        self.lang_combo.addItems([l.name for l in mega_file.languages])
        form.addRow("Language/Encoding:", self.lang_combo)

        self.genre_combo = QComboBox()
        self.genre_combo.addItems([s.name for s in mega_file.styles])
        form.addRow("Genre:", self.genre_combo)
        layout.addLayout(form)

        # File Inputs
        file_grp = QGroupBox("Source Files")
        f_layout = QFormLayout(file_grp)

        self.midi_path = QLineEdit()
        self.midi_btn = QPushButton("Browse...")
        self.midi_btn.clicked.connect(lambda: self.browse(self.midi_path, "MIDI (*.mid)"))
        f_layout.addRow("MIDI File:", self.midi_path)
        f_layout.addRow("", self.midi_btn)

        self.mp3_path = QLineEdit()
        self.mp3_btn = QPushButton("Browse...")
        self.mp3_btn.clicked.connect(lambda: self.browse(self.mp3_path, "Audio (*.mp3)"))
        self.mp3_label = QLabel("MP3 File:")
        f_layout.addRow(self.mp3_label, self.mp3_path)
        f_layout.addRow("", self.mp3_btn)

        layout.addWidget(file_grp)
        self.toggle_mode() # Set initial state

        # Buttons
        btn_box = QDialogButtonBox()
        self.batch_btn = btn_box.addButton("Batch Import...", QDialogButtonBox.ActionRole)
        self.batch_btn.clicked.connect(self.go_batch)
        btn_box.addButton(QDialogButtonBox.Ok).clicked.connect(self.save)
        btn_box.addButton(QDialogButtonBox.Cancel).clicked.connect(self.reject)
        layout.addWidget(btn_box)

    def toggle_mode(self):
        is_mp3 = self.rb_mp3.isChecked()
        self.mp3_path.setVisible(is_mp3)
        self.mp3_btn.setVisible(is_mp3)
        self.mp3_label.setVisible(is_mp3)

    def browse(self, field, filter_str):
        p, _ = QFileDialog.getOpenFileName(self, "Select File", "", filter_str)
        if p:
            field.setText(p)
            # Auto-fill info from filename
            base = os.path.basename(p)
            name = os.path.splitext(base)[0]
            if " - " in name and not self.title_edit.text():
                parts = name.split(" - ")
                if len(parts) >= 2:
                    # Check if first part is code
                    if parts[0].isdigit():
                        self.title_edit.setText(parts[1])
                        if len(parts) > 2: self.artist_edit.setText(parts[2])
                    else:
                        self.title_edit.setText(parts[0])
                        self.artist_edit.setText(parts[1])

    def go_batch(self):
        self.result = {'mode': 'batch'}
        self.accept()

    def save(self):
        if not self.title_edit.text() or not self.artist_edit.text():
            return QMessageBox.warning(self, "Error", "Title and Artist required.")
        if not self.midi_path.text():
            return QMessageBox.warning(self, "Error", "MIDI file required (even for MP3 songs to sync lyrics).")
        if self.rb_mp3.isChecked() and not self.mp3_path.text():
            return QMessageBox.warning(self, "Error", "MP3 file required.")

        self.result = {
            'mode': 'single',
            'type': 'MP3' if self.rb_mp3.isChecked() else 'MIDI',
            'code': self.code_spin.value(),
            'title': self.title_edit.text(),
            'artist': self.artist_edit.text(),
            'lang': self.lang_combo.currentText(),
            'style': self.genre_combo.currentText(),
            'midi_path': self.midi_path.text(),
            'mp3_path': self.mp3_path.text()
        }
        self.accept()

class BatchImportDialog(QDialog):
    def __init__(self, mega_file, parent=None):
        super().__init__(parent)
        self.mega_file = mega_file
        self.result = None
        self.parsed_items = []
        self.raw_files = [] # Store raw paths for recalculation

        self.resize(1000, 650)
        self.setWindowTitle("Batch Import")
        self.setWindowIcon(QIcon(":/icons/midi.ico"))

        layout = QVBoxLayout(self)

        # --- Top Controls ---
        top = QHBoxLayout()
        self.btn_load = QPushButton("📂 Select Files")
        self.btn_load.clicked.connect(self.load_files)
        top.addWidget(self.btn_load)

        # Start Code & Mode
        top.addWidget(QLabel("Start Code:"))
        self.start_code_spin = QSpinBox()
        self.start_code_spin.setRange(1, 999999)
        # Default to the next available gap in database
        self.start_code_spin.setValue(mega_file.find_gap_code())
        self.start_code_spin.valueChanged.connect(self.recalculate_codes)
        top.addWidget(self.start_code_spin)

        self.rb_midi = QRadioButton("Batch MIDI")
        self.rb_mp3 = QRadioButton("Batch MP3 (Auto-match)")
        self.rb_midi.setChecked(True)
        self.rb_midi.toggled.connect(self.recalculate_codes)
        top.addWidget(self.rb_midi)
        top.addWidget(self.rb_mp3)

        layout.addLayout(top)

        # --- Metadata Controls ---
        meta = QHBoxLayout()
        self.lang_combo = QComboBox()
        self.lang_combo.setEditable(True)
        self.lang_combo.addItems([l.name for l in mega_file.languages])
        meta.addWidget(QLabel("Language/Encoding:"))
        meta.addWidget(self.lang_combo)

        self.style_combo = QComboBox()
        self.style_combo.addItems([s.name for s in mega_file.styles])
        meta.addWidget(QLabel("Genre:"))
        meta.addWidget(self.style_combo)
        layout.addLayout(meta)

        # --- Table ---
        self.table = QTableWidget()
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(["Status", "Filename", "MP3 Found?", "Code", "Title", "Singer"])
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch) # Stretch Title
        layout.addWidget(self.table)

        # --- Footer ---
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self.save)
        btns.rejected.connect(self.reject)

        info_label = QLabel("Supported Formats: 'Code - Title - Singer' OR 'Title - Singer' (Auto-Code)")
        info_label.setStyleSheet("color: gray; font-style: italic;")
        layout.addWidget(info_label)
        layout.addWidget(btns)

    def load_files(self):
        # Allow selecting multiple MIDI files
        files, _ = QFileDialog.getOpenFileNames(self, "Select MIDI Files", "", "MIDI (*.mid *.kar)")
        if not files: return

        self.raw_files = sorted(files)
        self.recalculate_codes()

    def recalculate_codes(self):
        """
        Smart Collision Avoidance:
        1. Identifies existing codes in the Database.
        2. Scans files for 'Hardcoded' numbers (e.g., '12345 - Song').
           - If a hardcoded number exists in DB, it is IGNORED (remaps to new).
           - If it is free, it is RESERVED.
        3. Fills remaining files with Auto-Codes.
        """
        if not self.raw_files: return

        self.table.setRowCount(0)
        self.parsed_items = []
        is_mp3_mode = self.rb_mp3.isChecked()

        # 1. Gather all codes currently used in the database to avoid collision
        db_codes = {s.code for s in self.mega_file.songs}

        # 2. Track codes reserved by this batch (Hardcoded in filenames)
        reserved_batch_codes = set()

        temp_items = []

        # --- PASS 1: Parse and Reserve Valid Hardcoded Numbers ---
        for path in self.raw_files:
            base = os.path.basename(path)
            name_no_ext = os.path.splitext(base)[0]
            dir_name = os.path.dirname(path)

            item = {
                'midi_path': path,
                'mp3_path': '',
                'filename': base,
                'code': None,
                'title': '',
                'singer': '',
                'status': 'Ready'
            }

            # MP3 Auto-Match
            if is_mp3_mode:
                mp3_p = os.path.join(dir_name, name_no_ext + ".mp3")
                if os.path.exists(mp3_p):
                    item['mp3_path'] = mp3_p
                else:
                    item['status'] = "Missing MP3"

            # Parsing Logic
            remainder = name_no_ext

            # Find Code (Left side) -> "12345 - Title..."
            code_delim_idx = name_no_ext.find(' - ')
            skip_len = 3
            if code_delim_idx == -1:
                code_delim_idx = name_no_ext.find('-') # Fallback
                skip_len = 1

            potential_code = None
            if code_delim_idx != -1:
                prefix = name_no_ext[:code_delim_idx].strip()
                if prefix.isdigit():
                    potential_code = int(prefix)
                    remainder = name_no_ext[code_delim_idx+skip_len:].strip()

            # Separate Title/Singer
            last_delim_idx = remainder.rfind(' - ')
            if last_delim_idx != -1:
                item['title'] = remainder[:last_delim_idx].strip()
                item['singer'] = remainder[last_delim_idx+3:].strip()
            else:
                last_hyphen_idx = remainder.rfind('-')
                if last_hyphen_idx != -1:
                    item['title'] = remainder[:last_hyphen_idx].strip()
                    item['singer'] = remainder[last_hyphen_idx+1:].strip()
                else:
                    item['title'] = remainder

            # --- COLLISION CHECKING ---
            if potential_code is not None:
                if potential_code in db_codes:
                    # Conflict with DB -> Force Auto (Remap)
                    # FIX: Only set status if not already an Error (like Missing MP3)
                    if "Missing" not in item['status']:
                        item['status'] = "Remapped (DB Exists)"
                elif potential_code in reserved_batch_codes:
                    # Conflict with another file in this batch -> Force Auto
                    if "Missing" not in item['status']:
                        item['status'] = "Remapped (Duplicate)"
                else:
                    # Valid Hardcoded Code -> Keep it
                    item['code'] = potential_code
                    reserved_batch_codes.add(potential_code)

            temp_items.append(item)

        # --- PASS 2: Assign Auto-Codes to the rest ---
        current_auto = self.start_code_spin.value()

        for item in temp_items:
            if item['code'] is None:
                # Find next available code that is NOT in DB and NOT reserved
                while (current_auto in db_codes) or (current_auto in reserved_batch_codes):
                    current_auto += 1

                item['code'] = current_auto
                # Mark as taken for subsequent items in this loop
                reserved_batch_codes.add(current_auto)

                if "Remapped" not in item['status'] and "Missing" not in item['status']:
                    item['status'] = "Ready (Auto)"

                # Increment for next iteration
                current_auto += 1

            self.parsed_items.append(item)

            # --- UI Rendering ---
            r = self.table.rowCount()
            self.table.insertRow(r)

            status_item = QTableWidgetItem(item['status'])
            # Color coding for clarity
            if "Missing" in item['status']:
                status_item.setForeground(Qt.red)
            elif "Remapped" in item['status']:
                status_item.setForeground(Qt.darkMagenta) # Purple for remapped
            elif "Auto" in item['status']:
                status_item.setForeground(Qt.blue)
            else:
                status_item.setForeground(Qt.darkGreen)

            self.table.setItem(r, 0, status_item)
            self.table.setItem(r, 1, QTableWidgetItem(item['filename']))
            self.table.setItem(r, 2, QTableWidgetItem("YES" if item['mp3_path'] else "-"))
            self.table.setItem(r, 3, QTableWidgetItem(str(item['code'])))
            self.table.setItem(r, 4, QTableWidgetItem(item['title']))
            self.table.setItem(r, 5, QTableWidgetItem(item['singer']))

    def save(self):
        # Filter only ready items
        # FIX: Explicitly include "Remapped" items in valid list, exclude "Missing"
        valid = [i for i in self.parsed_items if ("Ready" in i['status'] or "Remapped" in i['status']) and "Missing" not in i['status']]

        if not valid:
            return QMessageBox.warning(self, "Error", "No valid songs to import.")

        self.result = {
            'mode': 'batch',
            'type': 'MP3' if self.rb_mp3.isChecked() else 'MIDI',
            'items': valid,
            'lang': self.lang_combo.currentText(),
            'style': self.style_combo.currentText()
        }
        self.accept()

class AboutDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("About MegaOke")
        self.setFixedSize(320, 280)
        self.click_count = 0

        # Try to find the actual MainWindow instance
        self.main_window = None
        curr = parent
        while curr:
            if hasattr(curr, 'play_song_by_code'): # Signature of MainWindow
                self.main_window = curr
                break
            curr = curr.parent()

        layout = QVBoxLayout(self)

        # --- Clickable Icon ---
        self.logo_label = QLabel()
        self.logo_label.setAlignment(Qt.AlignCenter)
        self.logo_label.setCursor(Qt.PointingHandCursor)

        pix = QPixmap(":/icons/logo.png")
        if pix.isNull(): pix = QPixmap(":/icons/kara.ico")

        if not pix.isNull():
            self.logo_label.setPixmap(pix.scaled(202, 64, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.logo_label.setText("MegaOke")
            self.logo_label.setStyleSheet("font-size: 24px; font-weight: bold; color: blue;")

        # Install event filter to catch clicks on the label
        self.logo_label.installEventFilter(self)
        layout.addWidget(self.logo_label)

        # --- Text ---
        from megaoke import __version__
        info_label = QLabel(
            f"MegaOke {__version__}\n"
            "Offline Karaoke MIDI Platform\n"
            " \n"
            "Built-in audio and video playback\n"
            "MIDI audio engine by BASSMIDI\n"
            " \n"
            "© 2025, 2026 - 2027 All rights reserved.\n"
            "Facebook: Songhub Karaoke      Email: megaokedev@gmail.com\n"
            "This app is FREE of use."
        )
        info_label.setAlignment(Qt.AlignCenter)
        layout.addWidget(info_label)

        btns = QDialogButtonBox(QDialogButtonBox.Ok)
        btns.accepted.connect(self.accept)
        layout.addWidget(btns)

    def eventFilter(self, obj, event):
        if obj == self.logo_label and event.type() == QEvent.MouseButtonPress:
            if event.button() == Qt.LeftButton:
                self.click_count += 1
                if self.click_count >= 5:
                    self.trigger_easter_egg()
                    self.click_count = 0
            return True
        return super().eventFilter(obj, event)

    def trigger_easter_egg(self):
        if self.main_window:
            # 1. Close the About Dialog
            self.accept()

            # 2. Close the Settings Dialog (Parent)
            # Check if parent exists and close it so the screen is clear for Diagnostics
            if self.parent():
                self.parent().close()

            # 3. Open Diagnostics
            dlg = DiagnosticDialog(self.main_window)
            dlg.exec_()
        else:
            QMessageBox.warning(self, "Error", "Diagnostics cannot start: Main Window context missing.")


class KeyCaptureEdit(QLineEdit):
    """
    A read-only QLineEdit that records the next key (or key + modifier
    combination) the user presses while it has focus, and displays it
    using the same text QKeySequence would show (e.g. "Enter", "F4",
    "Ctrl+F4"). Click into the box, then press the desired key/combo —
    perfect for remapping controls to match a remote control or an
    alternate keyboard layout.

    Modifier-only presses (just Ctrl, just Shift, etc. with no other key)
    are ignored so the box doesn't lock onto an incomplete combo.
    Escape clears the box back to "(none)" so a binding can be disabled.
    """
    MODIFIER_ONLY_KEYS = (
        Qt.Key_Control, Qt.Key_Shift, Qt.Key_Alt, Qt.Key_AltGr,
        Qt.Key_Meta, Qt.Key_unknown,
    )

    def __init__(self, initial_sequence_str="", parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setAlignment(Qt.AlignCenter)
        self.setPlaceholderText("Click, then press a key…")
        self.current_sequence = QKeySequence(initial_sequence_str) if initial_sequence_str else QKeySequence()
        self._refresh_text()

    def _refresh_text(self):
        if self.current_sequence.isEmpty():
            self.setText("(none)")
        else:
            self.setText(self.current_sequence.toString(QKeySequence.NativeText))

    def sequence_string(self):
        """Returns the portable QKeySequence string (e.g. 'Ctrl+F4') for saving."""
        return self.current_sequence.toString(QKeySequence.PortableText)

    def set_sequence(self, sequence_str):
        self.current_sequence = QKeySequence(sequence_str) if sequence_str else QKeySequence()
        self._refresh_text()

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.setText("Press a key…")
        self.setStyleSheet("background-color: #2d5d8a; color: white;")

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.setStyleSheet("")
        self._refresh_text()

    def keyPressEvent(self, event: QKeyEvent):
        key = event.key()

        if key == Qt.Key_Escape:
            self.current_sequence = QKeySequence()
            self.clearFocus()
            self._refresh_text()
            return

        if key in self.MODIFIER_ONLY_KEYS:
            # Wait for the real key to follow
            return

        mods = event.modifiers()
        # Build a combined int: base key + modifier flags, same encoding
        # QKeySequence itself uses internally.
        combined = int(key)
        if mods & Qt.ShiftModifier:
            combined |= Qt.SHIFT
        if mods & Qt.ControlModifier:
            combined |= Qt.CTRL
        if mods & Qt.AltModifier:
            combined |= Qt.ALT
        if mods & Qt.MetaModifier:
            combined |= Qt.META

        self.current_sequence = QKeySequence(combined)
        self.clearFocus()
        self._refresh_text()

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        self.setFocus()


class KeyShortcutsDialog(QDialog):
    """
    Standalone "Key Shortcuts" dialog (split out of Settings > General).
    Lets the user rebind the core gameplay controls to a single key or a
    key + modifier combination — useful for alternate keyboard layouts or
    remote controls that send Ctrl/Alt/Shift-modified codes.

    `actions` is a list of dicts: [{"id": str, "label": str, "default": str}, ...]
    matching KaraokeApp.KEY_BINDING_ACTIONS. `current_settings` is the
    live settings dict (read-only here; changes are returned via
    get_settings() and applied by the caller).
    """

    def __init__(self, parent=None, actions=None, current_settings=None):
        super().__init__(parent)
        self.actions = actions or []
        self.current_settings = current_settings or {}
        self.capture_edits = {}  # action_id -> KeyCaptureEdit

        self.setWindowTitle("Key Shortcuts")
        self.resize(520, 560)

        layout = QVBoxLayout(self)

        intro = QLabel(
            "Customize the controls below to match your keyboard layout or "
            "remote control. Click a box, then press the key (or key "
            "combination, e.g. Ctrl+F4) you want to use. Press Esc to "
            "clear a binding."
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #aaaaaa; font-size: 11px;")
        layout.addWidget(intro)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll_content = QWidget()
        scroll.setWidget(scroll_content)
        scroll_layout = QVBoxLayout(scroll_content)

        editable_group = QGroupBox("Customizable Controls")
        editable_form = QFormLayout(editable_group)
        editable_form.setSpacing(8)

        for action in self.actions:
            action_id = action["id"]
            default_str = action.get("default", "")
            saved_str = self.current_settings.get(action_id, default_str)
            edit = KeyCaptureEdit(saved_str)
            edit.setFixedWidth(140)
            self.capture_edits[action_id] = edit

            row_widget = QWidget()
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.addWidget(edit)

            reset_btn = QPushButton("↺")
            reset_btn.setFixedWidth(28)
            reset_btn.setToolTip(f"Reset to default ({default_str})")
            reset_btn.clicked.connect(lambda _, e=edit, d=default_str: e.set_sequence(d))
            row_layout.addWidget(reset_btn)
            row_layout.addStretch()

            editable_form.addRow(QLabel(action["label"] + ":"), row_widget)

        scroll_layout.addWidget(editable_group)

        # ── Fixed (non-customizable) shortcuts — quick reference only ────
        fixed_group = QGroupBox("Fixed Shortcuts (reference only)")
        fixed_form = QFormLayout(fixed_group)
        fixed_rows = [
            ("F3", "Cycle Stereo/Left/Right/Mixed"),
            ("Ctrl+B", "Background Video Change (always works, in addition to your custom key)"),
            ("F9", "Open Settings"),
            ("Ctrl+F4", "Toggle Hide/Show Progress Bar"),
            ("Ctrl+F9", "Soundfont Settings"),
            ("Ctrl+P", "Projector Mode"),
            ("Ctrl+R", "Replay Song"),
            ("Ctrl+O", "Show Ranking Screen"),
            ("0-9", "Enter Song Code"),
            ("Backspace", "Clear Song Code"),
            ("F5", "Search: Country/Language"),
            ("F6", "Search: Title/Artist Sort"),
            ("F8", "Search: Play"),
        ]
        for key_label, action_label in fixed_rows:
            fixed_form.addRow(QLabel(key_label + ":"), QLabel(action_label))
        scroll_layout.addWidget(fixed_group)
        scroll_layout.addStretch()

        layout.addWidget(scroll)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        btns.accepted.connect(self._on_accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _on_accept(self):
        # Warn (but don't block) on duplicate bindings — two actions
        # sharing a key would make one of them unreachable.
        seen = {}
        dupes = set()
        for action_id, edit in self.capture_edits.items():
            seq = edit.sequence_string()
            if not seq:
                continue
            if seq in seen:
                dupes.add(seq)
            seen[seq] = action_id

        if dupes:
            dupe_list = ", ".join(sorted(dupes))
            resp = QMessageBox.question(
                self, "Duplicate Shortcuts",
                f"The following key(s) are assigned to more than one action: {dupe_list}.\n\n"
                "Only one of the conflicting actions will respond to that key. "
                "Save anyway?",
                QMessageBox.Yes | QMessageBox.No
            )
            if resp != QMessageBox.Yes:
                return

        self.accept()

    def get_settings(self):
        """Returns {action_id: portable_key_sequence_string, ...} to merge into app settings."""
        return {action_id: edit.sequence_string() for action_id, edit in self.capture_edits.items()}


class SettingsDialog(QDialog):
    def __init__(self, parent=None, current_settings=None):
        super().__init__(parent)

        # --- LICENSE CHECK ---
        status, _ = LicenseManager.check_license_status()
        self.is_licensed = status in ['VALID', 'TRIAL']
        
        self.resize(950, 780)

        self.setWindowTitle("Settings")
        if not self.is_licensed:
            self.setWindowTitle("Settings")
            
        self.current_settings = current_settings or {}
        self.setWindowIcon(QIcon(":/icons/set.ico"))

        def to_qcolor(v, default):
            if isinstance(v, QColor):
                return v
            try:
                return QColor(v) if v is not None else default
            except:
                return default

        # Store colors locally
        self.current_base_color = to_qcolor(self.current_settings.get('base_color'), QColor("#ffffff"))
        self.current_highlight_color = to_qcolor(self.current_settings.get('highlight_color'), QColor("#0000ff"))
        self.current_bg_color = to_qcolor(self.current_settings.get('background_color'), QColor("#000000"))

        self.speaker_m_color = to_qcolor(self.current_settings.get('speaker_m_color'), QColor("#42a5f5"))
        self.speaker_w_color = to_qcolor(self.current_settings.get('speaker_w_color'), QColor("#ef5350"))
        self.speaker_c_color = to_qcolor(self.current_settings.get('speaker_c_color'), QColor("#66bb6a"))
        self.speaker_hl_outline_mode = self.current_settings.get('speaker_hl_outline_mode', 'white')
        self.speaker_hl_outline_custom_color = to_qcolor(self.current_settings.get('speaker_hl_outline_custom_color'), QColor("#ffffff"))

        # Idle/Reservation Queue colors
        self.idle_text_color = to_qcolor(self.current_settings.get('idle_text_color'), QColor("#ffffff"))
        self.idle_code_color = to_qcolor(self.current_settings.get('idle_code_color'), QColor("#ffffff"))
        self.idle_title_color = to_qcolor(self.current_settings.get('idle_title_color'), QColor("#ffffff"))
        self.queue_text_color = to_qcolor(self.current_settings.get('queue_text_color'), QColor("#ffff00"))
        self.info_playing_color = to_qcolor(self.current_settings.get('info_playing_color'), QColor("#00ff00"))
        self.info_next_color = to_qcolor(self.current_settings.get('info_next_color'), QColor("#ffff00"))

        self.current_title_color = to_qcolor(self.current_settings.get('current_title_color'), QColor("#ffa500"))

        self.playback_input_color = to_qcolor(self.current_settings.get('playback_input_color'), QColor("#ffffff"))

        self.main_glow_color = to_qcolor(self.current_settings.get('main_glow_color'), QColor("#ffffff"))

        # Idle Glow Color (New)
        self.idle_glow_color = to_qcolor(self.current_settings.get('idle_glow_color'), self.idle_text_color)

        # Static Greeting 1 / Greeting 2 Colors
        self.idle_greeting_1_color = to_qcolor(self.current_settings.get('idle_greeting_1_color'), QColor("#ffffff"))
        self.idle_greeting_2_color = to_qcolor(self.current_settings.get('idle_greeting_2_color'), QColor("#ffffff"))

        # Lyric Shadow Color
        self.lyric_shadow_color = to_qcolor(self.current_settings.get('lyric_shadow_color'), QColor(0, 0, 0, 150))

        # Metadata Colors
        self.metadata_title_color = to_qcolor(self.current_settings.get('metadata_title_color'), QColor("#ffffff"))
        self.metadata_title_outline_color = to_qcolor(self.current_settings.get('metadata_title_outline_color'), QColor("#000000"))

        self.metadata_singer_color = to_qcolor(self.current_settings.get('metadata_singer_color'), QColor("#ffff00"))
        self.metadata_singer_outline_color = to_qcolor(self.current_settings.get('metadata_singer_outline_color'), QColor("#000000"))

        self.metadata_info_color = to_qcolor(self.current_settings.get('metadata_info_color'), QColor("#ffffff"))
        self.metadata_info_outline_color = to_qcolor(self.current_settings.get('metadata_info_outline_color'), QColor("#000000"))

        self.song_outline_color = to_qcolor(self.current_settings.get('song_outline_color'), QColor("#000000"))
        self.song_code_outline_color = to_qcolor(self.current_settings.get('song_code_outline_color'), QColor("#000000"))
        self.song_title_outline_color = to_qcolor(self.current_settings.get('song_title_outline_color'), QColor("#000000"))
        self.queue_list_outline_color = to_qcolor(self.current_settings.get('queue_list_outline_color'), QColor("#000000"))
        self.current_title_outline_color = to_qcolor(self.current_settings.get('current_title_outline_color'), QColor("#000000"))
        self.current_playback_outline_color = to_qcolor(self.current_settings.get('current_playback_outline_color'), QColor("#000000"))

        # Score Colors
        self.score_num_color = to_qcolor(self.current_settings.get('score_num_color'), QColor("#ffffff"))
        self.score_num_glow_color = to_qcolor(self.current_settings.get('score_num_glow_color'), QColor("#ffffff"))
        self.score_num_outline_color = to_qcolor(self.current_settings.get('score_num_outline_color'), QColor("#000000"))
        self.score_trophy_color = to_qcolor(self.current_settings.get('score_trophy_color'), QColor("#ffd700"))
        self.score_greeting_color = to_qcolor(self.current_settings.get('score_greeting_color'), QColor("#ffffff"))
        self.score_greeting_outline_color = to_qcolor(self.current_settings.get('score_greeting_outline_color'), QColor("#0000ff"))
        self.score_greeting_glow_color = to_qcolor(self.current_settings.get('score_greeting_glow_color'), QColor("#ffffff")) # New

        # Interlude Colors (New)
        self.interlude_outline_color = to_qcolor(self.current_settings.get('interlude_outline_color'), QColor("#000000"))
        self.interlude_glow_color = to_qcolor(self.current_settings.get('interlude_glow_color'), QColor("#ffffff"))

        # Font size
        self.current_font_size = int(self.current_settings.get('font_size', 48))

        # MIDI control states
        # Load Dual Mode setting — BASSMIDI Port 0 + Port 1 auto-enables 32-channel grid
        # (same as any other dual-port pair, dual_midi_port saved as True when using BASSMIDI).
        _saved_midi_dev = self.current_settings.get('midi_device', 'Default')
        self.dual_midi_mode = bool(self.current_settings.get('dual_midi_port', False)) \
                              or (_saved_midi_dev == 'Soundfont (BASSMIDI) Port 0')
        self.transpose_value = int(self.current_settings.get('midi_transpose', 0))

        # Initialize 32-channel lists correctly
        self.channel_mute_states = self.current_settings.get('midi_mute_states', [False] * 16)
        self.channel_lock_states = self.current_settings.get('midi_lock_states', [False] * 16)
        self.channel_mute_states = list(self.channel_mute_states)
        self.channel_lock_states = list(self.channel_lock_states)
        while len(self.channel_mute_states) < 32: self.channel_mute_states.append(False)
        while len(self.channel_lock_states) < 32: self.channel_lock_states.append(False)
        self.channel_lock_states[9] = True   # Ch 10
        self.channel_lock_states[25] = True  # Ch 26

        self.startup_behavior = self.current_settings.get('startup_behavior', 'Maximized')

        self.bg_display_mode = self.current_settings.get('bg_display_mode', 'Fill')
        self.bg_video_continuous_play = bool(self.current_settings.get('bg_video_continuous_play', True))

        font_string = self.current_settings.get('song_menu_font_string')
        if font_string:
            self.menu_font = QFont()
            self.menu_font.fromString(font_string)
        else:
            menu_font_family = self.current_settings.get('song_menu_font_family', 'Arial')
            menu_font_size = int(self.current_settings.get('song_menu_font_size', 14))
            self.menu_font = QFont(menu_font_family, menu_font_size)

        # Get idle font families
        default_font_family = get_default_ui_font_family()
        self.idle_select_song_font_family = self.current_settings.get('idle_select_song_font_family', default_font_family)
        self.idle_song_code_font_family = self.current_settings.get('idle_song_code_font_family', default_font_family)
        self.idle_current_title_font_family = self.current_settings.get('idle_current_title_font_family', default_font_family)
        self.idle_queue_list_font_family = self.current_settings.get('idle_queue_list_font_family', default_font_family)
        self.idle_current_playback_font_family = self.current_settings.get('idle_current_playback_font_family', default_font_family)

        # Main Layout (Tabs)
        main_layout = QVBoxLayout()
        self.setStyleSheet("QGroupBox { font-weight: bold; }")
        self.tab_widget = QTabWidget()
        self.tab_widget.setTabPosition(QTabWidget.North)

        # Helper to create a scrollable tab page
        def create_scrollable_tab():
            tab_container = QWidget()
            scroll_area = QScrollArea()
            scroll_area.setWidgetResizable(True)
            scroll_area.setFrameShape(QFrame.NoFrame)

            content_widget = QWidget()
            scroll_area.setWidget(content_widget)

            layout = QVBoxLayout(tab_container)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.addWidget(scroll_area)

            return tab_container, content_widget

        # Helper to create a sub-tab widget that fills a main tab
        def create_sub_tab_widget():
            host = QWidget()
            host_layout = QVBoxLayout(host)
            host_layout.setContentsMargins(4, 4, 4, 4)
            sub = QTabWidget()
            host_layout.addWidget(sub)
            return host, sub

        # ── MAIN TAB 1: General ──────────────────────────────────────────
        gen_host, self.gen_sub = create_sub_tab_widget()

        # sub-tab: Paths & Database
        self.general_tab, self.general_content = create_scrollable_tab()
        self.gen_sub.addTab(self.general_tab, "📂 Paths & Database")

        # sub-tab: Music Box
        self.music_box_tab = self._build_music_box_tab()
        self.gen_sub.addTab(self.music_box_tab, "🎶 Music Box")

        # sub-tab: UI & Startup
        _disp_tab, _disp_content = create_scrollable_tab()
        self.gen_sub.addTab(_disp_tab, "🖥 UI & Startup")

        # sub-tab: Key Shortcuts (keyboard reference only — no song menu customization)
        _fkeys_tab, _fkeys_content = create_scrollable_tab()
        self.gen_sub.addTab(_fkeys_tab, "⌨ Key Shortcuts")

        self.tab_widget.addTab(gen_host, "⚙ General")

        # ── MAIN TAB 2: Lyrics ───────────────────────────────────────────
        lyr_host, self.lyr_sub = create_sub_tab_widget()

        # sub-tab: Layout, Font & Colors (merged — preview at top, two columns)
        self.lyrics_tab, self.lyrics_content = create_scrollable_tab()
        self.lyr_sub.addTab(self.lyrics_tab, "📐 Layout, Font & Colors")

        # sub-tab: Interlude & Timing (with preview at top)
        _inter_tab, _inter_content = create_scrollable_tab()
        self.lyr_sub.addTab(_inter_tab, "⏱ Interlude & Timing")

        # sub-tab: Countdown (with preview at top)
        _cd_tab, _cd_content = create_scrollable_tab()
        self.lyr_sub.addTab(_cd_tab, "🔢 Countdown")

        # sub-tab: Animation (lyric line transition + preview at bottom)
        _anim_tab, _anim_content = create_scrollable_tab()
        self.lyr_sub.addTab(_anim_tab, "✨ Animation")

        # sub-tab: Chords (chord display during playback)
        _chord_tab, _chord_content = create_scrollable_tab()
        self.lyr_sub.addTab(_chord_tab, "🎼 Chords")

        self.tab_widget.addTab(lyr_host, "🎤 Lyrics")

        # ── MAIN TAB 3: Display ──────────────────────────────────────────
        dsp_host, self.dsp_sub = create_sub_tab_widget()

        # sub-tab: Idle & Queue Display (idle screen + greetings + reservation queue, merged)
        self.idle_display_tab, self.idle_display_content = create_scrollable_tab()
        self.dsp_sub.addTab(self.idle_display_tab, "💤 Idle & Queue Display")

        # sub-tab: Title & Singer (with preview at top, double-column options)
        self.metadata_tab, self.metadata_content = create_scrollable_tab()
        self.dsp_sub.addTab(self.metadata_tab, "🎵 Title & Singer")

        # sub-tab: Song Menu (font + search font + menu customization)
        _songmenu_tab, _songmenu_content = create_scrollable_tab()
        self.dsp_sub.addTab(_songmenu_tab, "🗂 Song Menu")

        # sub-tab: Background
        self.background_tab, self.background_content = create_scrollable_tab()
        self.dsp_sub.addTab(self.background_tab, "🖼 Background")

        # sub-tab: New Song Screen
        self.newsong_tab, self.newsong_content = create_scrollable_tab()
        self.dsp_sub.addTab(self.newsong_tab, "🆕 New Song Screen")

        # sub-tab: Marquee
        self.marquee_tab, self.marquee_content = create_scrollable_tab()
        self.dsp_sub.addTab(self.marquee_tab, "📜 Marquee")

        self.tab_widget.addTab(dsp_host, "🖥 Display")

        # ── MAIN TAB 4: Scoring ──────────────────────────────────────────
        scr_host, self.scr_sub = create_sub_tab_widget()

        # sub-tab: Scoring System
        _scoring_sys_tab, _scoring_sys_content = create_scrollable_tab()
        self.scr_sub.addTab(_scoring_sys_tab, "⚙ Scoring System")

        # sub-tab: Customizations (score bg, greeting subtitle, score number, trophies/stars/overlay)
        _scoring_custom_tab, _scoring_custom_content = create_scrollable_tab()
        self.scr_sub.addTab(_scoring_custom_tab, "🎨 Customizations")

        # NEW ─ Score Mode sub-tab
        _score_mode_tab, _score_mode_content = create_scrollable_tab()
        self.scr_sub.addTab(_score_mode_tab, "🎰 Score Mode")

        # NEW ─ Ranking Screen sub-tab
        _ranking_tab, _ranking_content = create_scrollable_tab()
        self.scr_sub.addTab(_ranking_tab, "🏅 Ranking Screen")

        self.tab_widget.addTab(scr_host, "🏆 Scoring")

        # ── MAIN TAB 5: MIDI ─────────────────────────────────────────────
        self.midi_tab, self.midi_content = create_scrollable_tab()
        self.tab_widget.addTab(self.midi_tab, "🎹 MIDI")

        # ── Content widget routing ───────────────────────────────────────
        # General sub-tabs
        self._gen_display_content = _disp_content
        self._gen_fkeys_content   = _fkeys_content

        # Lyrics sub-tabs
        self._inter_content   = _inter_content
        self._cd_content      = _cd_content
        self._anim_content    = _anim_content
        self._chord_content   = _chord_content

        # Display sub-tabs (new split)
        self._songmenu_content = _songmenu_content

        # Scoring sub-tabs (promoted from Display)
        # Route score_content to scoring system sub-tab for backward compat
        self.score_tab, self.score_content = _scoring_sys_tab, _scoring_sys_content
        self._scoring_custom_content = _scoring_custom_content
        self._score_mode_content  = _score_mode_content
        self._ranking_content     = _ranking_content

        # Populate General Tab (Using self.general_content)
        general_layout = QHBoxLayout(self.general_content)
        gen_col1_layout = QVBoxLayout()

        # Auto-load folder
        idx_group = QGroupBox("Database folder path")
        idx_form = QFormLayout(idx_group)
        idx_row = QHBoxLayout()
        self.idx_folder_edit = QLineEdit(self.current_settings.get('idx_folder_path', ''))
        self.idx_folder_browse_btn = QPushButton("Browse...")
        self.idx_folder_browse_btn.clicked.connect(self.pick_idx_folder)
        idx_row.addWidget(self.idx_folder_edit)
        idx_row.addWidget(self.idx_folder_browse_btn)
        idx_form.addRow("Folder:", idx_row)
        idx_form.addRow(QLabel("Auto-loads IDXs, MEGMID, and MEGVOLs from folder on startup."))
        idx_form.addRow(QLabel("If you have No IDXs files, browse an empty folder/path then you can press f10 to"))
        idx_form.addRow(QLabel("create your own midi song database."))
        gen_col1_layout.addWidget(idx_group)

        # === Number Sound Folder ===
        ns_group = QGroupBox("Sound Folder (Intro/Digits/Score)")
        ns_form = QFormLayout(ns_group)
        ns_row = QHBoxLayout()
        self.numbersound_folder_edit = QLineEdit(self.current_settings.get('numbersound_path', ''))
        self.numbersound_browse_btn = QPushButton("Browse...")
        self.numbersound_browse_btn.clicked.connect(self.pick_numbersound_folder)
        ns_row.addWidget(self.numbersound_folder_edit)
        ns_row.addWidget(self.numbersound_browse_btn)
        ns_form.addRow("Select Folder:", ns_row)
        ns_form.addRow(QLabel("Folder containing number sounds (n0.mp3 - n9.mp3), intro.mp3, "))
        ns_form.addRow(QLabel("and fanfare (score1.mp3 - score5.mp3."))
        ns_form.addRow(QLabel("Supports MIDI file for score and intro. (score1.mid - score5.mid, intro.mid)"))

        self.startup_sound_check = QCheckBox("Enable Intro Sound on Startup")
        self.startup_sound_check.setChecked(bool(self.current_settings.get('startup_sound_enabled', True)))
        ns_form.addRow(self.startup_sound_check)

        self.intro_volume_spin = QSpinBox()
        self.intro_volume_spin.setRange(0, 100)
        self.intro_volume_spin.setSuffix(" %")
        self.intro_volume_spin.setValue(int(self.current_settings.get('intro_volume', 100)))
        self.intro_volume_spin.setMaximumWidth(90)
        ns_form.addRow("Intro Sound Volume:", self.intro_volume_spin)
        self.startup_sound_check.toggled.connect(self.intro_volume_spin.setEnabled)
        self.intro_volume_spin.setEnabled(self.startup_sound_check.isChecked())

        gen_col1_layout.addWidget(ns_group)

        # === User Content Folder (MTV/MP3) ===
        uc_group = QGroupBox("User Content Folder (MTV/MP3)")
        uc_form = QFormLayout(uc_group)
        uc_row = QHBoxLayout()
        self.user_content_edit = QLineEdit(self.current_settings.get('user_content_path', ''))
        self.user_content_browse_btn = QPushButton("Browse...")
        self.user_content_browse_btn.clicked.connect(self.pick_user_content_folder)
        uc_row.addWidget(self.user_content_edit)
        uc_row.addWidget(self.user_content_browse_btn)
        uc_form.addRow("Folder:", uc_row)
        uc_form.addRow(QLabel("Scans for files named: 'Code - Title - Singer.ext'"))
        uc_form.addRow(QLabel("Supported: MP4, AVI, MKV, MP3, etc."))
        gen_col1_layout.addWidget(uc_group)

        # Display
        display_group = QGroupBox("Display")
        display_layout = QVBoxLayout(display_group)
        self.hide_status_check = QCheckBox("Hide Bottom Status/Debug Labels")
        self.hide_status_check.setChecked(bool(self.current_settings.get('hide_status_bar', True)))
        display_layout.addWidget(self.hide_status_check)
        
        # --- NEW: Song Icon Toggle ---
        self.show_media_icon_check = QCheckBox("Show Song Type Icon (MIDI/MP3/MTV)")
        self.show_media_icon_check.setChecked(bool(self.current_settings.get('show_media_icon', True)))
        display_layout.addWidget(self.show_media_icon_check)
        
        # --- Toggle Playing/Next Info ---
        self.show_info_check = QCheckBox("Show 'Playing / Next Song' Info")
        self.show_info_check.setChecked(bool(self.current_settings.get('show_playback_info', True)))
        display_layout.addWidget(self.show_info_check)

        # --- Show Top Buttons at Startup ---
        self.show_top_buttons_startup_check = QCheckBox("Show Top Buttons at Startup")
        self.show_top_buttons_startup_check.setChecked(
            bool(self.current_settings.get('show_top_buttons_startup', False)))
        display_layout.addWidget(self.show_top_buttons_startup_check)
        display_layout.addWidget(QLabel(
            "When off, the top button bar (like pressing F4) starts hidden.\n"
            "Press F4 anytime to toggle it back on."))

        # --- Overlay Scale Control ---
        scale_row = QHBoxLayout()
        scale_row.addWidget(QLabel("UI Overlay Scale (%):"))
        self.overlay_scale_spin = QSpinBox()
        self.overlay_scale_spin.setRange(50, 150)
        self.overlay_scale_spin.setSingleStep(5)
        self.overlay_scale_spin.setValue(int(self.current_settings.get('overlay_scale_percent', 100)))
        self.overlay_scale_spin.setSuffix("%")
        scale_row.addWidget(self.overlay_scale_spin)
        scale_row.addStretch()
        display_layout.addLayout(scale_row)
        display_layout.addWidget(QLabel("Adjusts size of Search, Key/Tempo, and Score overlays.\nUseful for smaller resolution screens (e.g. 720p)."))

        # --- Overlay UI Style ---
        style_row = QHBoxLayout()
        style_row.addWidget(QLabel("Overlay UI Style:"))
        self.overlay_style_combo = QComboBox()
        self.overlay_style_combo.addItems(["Default", "Legacy"])
        self.overlay_style_combo.setCurrentText(
            self.current_settings.get('overlay_ui_style', 'Default'))
        style_row.addWidget(self.overlay_style_combo)
        style_row.addStretch()
        display_layout.addLayout(style_row)
        display_layout.addWidget(QLabel("Default = new Neon Glass style.  Legacy = original flat-pill style."))

        # display_group goes to "UI & Startup" sub-tab
        _disp_layout = QVBoxLayout(self._gen_display_content)
        _disp_layout.addWidget(display_group)

        # Startup Behavior
        startup_group = QGroupBox("Startup & Audio")
        startup_form = QFormLayout(startup_group)
        self.startup_behavior_combo = QComboBox()
        self.startup_behavior_combo.addItems(["Maximized", "Windowed", "Fullscreen"])
        self.startup_behavior_combo.setCurrentText(self.startup_behavior)
        startup_form.addRow("Window Mode:", self.startup_behavior_combo)

        # Always On Top Checkbox
        self.always_on_top_check = QCheckBox("Always on Top")
        self.always_on_top_check.setChecked(bool(self.current_settings.get('always_on_top', False)))
        startup_form.addRow(self.always_on_top_check)

        self.coin_mode_check = QCheckBox("Coin Mode (vouchers required — uncheck for Free Mode)")
        self.coin_mode_check.setChecked(bool(self.current_settings.get('coin_mode_enabled', False)))
        self.coin_mode_check.setToolTip(
            "ON: songs cost credits. Customers type a \u20b15/\u20b110/\u20b115 voucher code (Ctrl+V).\n"
            "OFF (Free Mode): no vouchers, no credit counter, unlimited songs.\n"
            "Shortcut: Ctrl+F2.")
        startup_form.addRow(self.coin_mode_check)

        self.show_top_icons_check = QCheckBox("Show Search && Setup icons (top-right)")
        self.show_top_icons_check.setChecked(bool(self.current_settings.get('show_top_icons', True)))
        self.show_top_icons_check.setToolTip(
            "Untick to hide the two icons in the top-right corner.\n"
            "Search is still F1 and Setup is still F9.")
        startup_form.addRow(self.show_top_icons_check)

        # === Multiplex Mode Combo ===
        self.multiplex_combo = QComboBox()
        self.multiplex_combo.addItems(["STEREO", "LEFT", "RIGHT", "MIXED"])
        self.multiplex_combo.setCurrentText(self.current_settings.get('multiplex_mode', 'STEREO'))
        startup_form.addRow("Default Audio Mode:", self.multiplex_combo)

        # === GPU / Rendering Backend ===
        gpu_group = QGroupBox("Graphics Rendering (requires restart)")
        gpu_form = QFormLayout(gpu_group)
        self.gpu_mode_combo = QComboBox()
        self.gpu_mode_combo.addItems([
            "Auto (Default)",
            "Dedicated / Primary GPU  (OpenGL)",
            "Secondary GPU  (e.g. AMD/NVIDIA on Intel display)",
            "Software (CPU Fallback)",
        ])
        self.gpu_mode_combo.setToolTip(
            "Auto: Qt chooses the best adapter.\n"
            "Dedicated/Primary GPU: Forces hardware OpenGL on the main/primary GPU — best quality & performance.\n"
            "Secondary GPU: Uses ANGLE/D3D11 on adapter index 1 — for systems where the display\n"
            "  is driven by Intel iGPU but rendering should run on a discrete AMD or NVIDIA GPU.\n"
            "Software: CPU-only rendering, no GPU required (slowest).\n\n"
            "Change takes effect on next application start."
        )
        saved_gpu = self.current_settings.get('gpu_render_mode', 'Auto (Default)')
        self.gpu_mode_combo.setCurrentText(saved_gpu)
        gpu_form.addRow("Render Backend:", self.gpu_mode_combo)
        _disp_layout.addWidget(gpu_group)

        _disp_layout.addWidget(startup_group)

        # === Smart Link (Remote Control) ===
        smart_link_group = QGroupBox("Smart Link Remote Control")
        smart_link_form = QFormLayout(smart_link_group)

        self.remote_server_check = QCheckBox("Enable Smart Link Remote Server")
        self.remote_server_check.setChecked(bool(self.current_settings.get('enable_remote_server', False)))
        smart_link_form.addRow(self.remote_server_check)

        self.remote_port_spin = QSpinBox()
        self.remote_port_spin.setRange(1024, 65535)
        self.remote_port_spin.setValue(int(self.current_settings.get('remote_port', 8080)))
        self.remote_port_spin.setToolTip(
            "Port used by the Smart Link remote server (default 8080).\n"
            "Change this if 8080 is already in use on this PC (e.g. by Apache/Tomcat\n"
            "or another local dev server) — a restart or Smart Link toggle is required\n"
            "for a new port to take effect."
        )
        smart_link_form.addRow("Smart Link Port:", self.remote_port_spin)

        _disp_layout.addWidget(smart_link_group)

        # About Button
        # ── Backup & Restore ─────────────────────────────────────────────
        backup_group = QGroupBox("⚙ Backup & Restore Configuration")
        backup_layout = QVBoxLayout(backup_group)
        backup_layout.setSpacing(6)

        backup_info = QLabel(
            "Backup saves your current settings, rankings, and new songs list into a single .megabak file. "
            "Restore loads a previously saved backup."
        )
        backup_info.setWordWrap(True)
        backup_info.setStyleSheet("color: #aaaaaa; font-size: 11px;")
        backup_layout.addWidget(backup_info)

        backup_btns = QHBoxLayout()
        self.btn_backup_cfg = QPushButton("💾  Backup Configuration")
        self.btn_backup_cfg.setToolTip("Save all settings to a .megabak file")
        self.btn_backup_cfg.clicked.connect(self._do_backup_config)

        self.btn_restore_cfg = QPushButton("📂  Restore Configuration")
        self.btn_restore_cfg.setToolTip("Load settings from a .megabak file")
        self.btn_restore_cfg.clicked.connect(self._do_restore_config)

        for b in (self.btn_backup_cfg, self.btn_restore_cfg):
            b.setMinimumHeight(32)
            backup_btns.addWidget(b)

        backup_layout.addLayout(backup_btns)
        _disp_layout.addWidget(backup_group)

        _disp_layout.addStretch()

        # Close out paths sub-tab col
        gen_col1_layout.addStretch()
        general_layout.addLayout(gen_col1_layout)

        # ── "Key Shortcuts" sub-tab content ─────────────────────────────
        # (Song Menu and Search fonts moved to Display > Song Menu sub-tab)
        # The editable key-binding list now lives in its own dialog
        # (KeyShortcutsDialog) so it can support remapping — see button below.
        _fkeys_layout = QVBoxLayout(self._gen_fkeys_content)

        # Pending key-binding overrides captured from KeyShortcutsDialog.
        # Merged into get_settings() output; empty until the user opens
        # the dialog and clicks OK.
        self._pending_key_bindings = {}

        keys_group = QGroupBox("Key Controls")
        keys_group_layout = QVBoxLayout(keys_group)
        keys_intro = QLabel(
            "Customize controls like Play/Reserve, Next, Stop, Transpose, and more — "
            "useful for alternate keyboard layouts or remote controls."
        )
        keys_intro.setWordWrap(True)
        keys_intro.setStyleSheet("color: #aaaaaa; font-size: 11px;")
        keys_group_layout.addWidget(keys_intro)

        self.btn_open_key_shortcuts = QPushButton("⌨  Customize Key Shortcuts…")
        self.btn_open_key_shortcuts.setMinimumHeight(32)
        self.btn_open_key_shortcuts.clicked.connect(self._open_key_shortcuts_dialog)
        keys_group_layout.addWidget(self.btn_open_key_shortcuts)
        _fkeys_layout.addWidget(keys_group)

        # Song Search controls (fixed — reference only)
        ss_group = QGroupBox("Song Search Controls")
        ss_form = QFormLayout(ss_group)
        ss_form.addRow(QLabel("F5"), QLabel("COUNTRY/LANGUAGE"))
        ss_form.addRow(QLabel("F6"), QLabel("TITLE/ARTIST SORT"))
        ss_form.addRow(QLabel("F8"), QLabel("PLAY"))
        _fkeys_layout.addWidget(ss_group)

        _fkeys_layout.addStretch()


        # ==========================================================
        # Populate Idle Display Tab (Using self.idle_display_content)
        # Idle-screen specific: colors, glow, greetings, idle fonts
        # ==========================================================
        idle_display_layout = QVBoxLayout(self.idle_display_content)
        idle_col1_layout = QVBoxLayout()
        idle_col2_layout = QVBoxLayout()

        # --- Idle Screen Style ---
        idle_style_group = QGroupBox("Idle Screen Style")
        idle_style_form = QFormLayout(idle_style_group)
        self.idle_select_style_combo = QComboBox()
        self.idle_select_style_combo.addItems(["Default", "Minimal"])
        self.idle_select_style_combo.setCurrentText(
            self.current_settings.get('idle_select_style', 'Default'))
        idle_style_form.addRow("Style:", self.idle_select_style_combo)
        idle_style_group.setToolTip(
            "Default: Shows greeting, song code, and title/artist.\n"
            "Minimal: Shows only the greeting. When typing a code, a small\n"
            "pill banner appears at the top with the typed number and title.")

        # Bottom gap for the cycling "Select a Song" / "Megaoke" brand text
        # anchored near the bottom of the idle screen (both idle styles).
        self.idle_bottom_text_gap_spin = QSpinBox()
        self.idle_bottom_text_gap_spin.setRange(0, 500)
        self.idle_bottom_text_gap_spin.setSuffix(" px")
        self.idle_bottom_text_gap_spin.setToolTip(
            "Distance from the bottom edge of the screen for the cycling\n"
            "'Select a Song' / 'Megaoke' text.")
        self.idle_bottom_text_gap_spin.setValue(
            int(self.current_settings.get('idle_bottom_text_gap', 50)))
        idle_style_form.addRow("Select-a-Song Bottom Gap:", self.idle_bottom_text_gap_spin)

        # Minimal pill size (only relevant when style is Minimal)
        self.minimal_pill_scale_label = idle_style_form.labelForField  # placeholder; set below via addRow
        self.minimal_pill_scale_spin = QSpinBox()
        self.minimal_pill_scale_spin.setRange(50, 300)
        self.minimal_pill_scale_spin.setSingleStep(5)
        self.minimal_pill_scale_spin.setSuffix(" %")
        self.minimal_pill_scale_spin.setToolTip(
            "Scales the Minimal-mode pill height and text size.\n"
            "100 % = default size.  50 % = half size.  200 % = double size.")
        self.minimal_pill_scale_spin.setValue(
            int(self.current_settings.get('minimal_pill_scale_percent', 100)))
        self._minimal_pill_row_label = QLabel("Pill Size:")
        idle_style_form.addRow(self._minimal_pill_row_label, self.minimal_pill_scale_spin)

        # Show/hide the pill-size row depending on the selected style
        def _update_pill_scale_visibility(style_text=None):
            is_minimal = self.idle_select_style_combo.currentText() == 'Minimal'
            self._minimal_pill_row_label.setVisible(is_minimal)
            self.minimal_pill_scale_spin.setVisible(is_minimal)

        _update_pill_scale_visibility()
        self.idle_select_style_combo.currentTextChanged.connect(_update_pill_scale_visibility)

        idle_col1_layout.addWidget(idle_style_group)

        # Idle Screen Colors (idle-specific only)
        # Laid out as a compact Label | Color | Outline grid (2 columns of
        # controls) instead of two separate stacked lists — this halves the
        # row count and keeps each button narrow, cutting down on scrolling.
        idle_color_group = QGroupBox("Idle Screen Colors")
        idle_color_grid = QGridLayout(idle_color_group)
        idle_color_grid.setHorizontalSpacing(8)
        idle_color_grid.setVerticalSpacing(6)
        _icg_row = 0

        _color_col_header = QLabel("Color")
        _outline_col_header = QLabel("Outline")
        _color_col_header.setAlignment(Qt.AlignCenter)
        _outline_col_header.setAlignment(Qt.AlignCenter)
        idle_color_grid.addWidget(_color_col_header, _icg_row, 1)
        idle_color_grid.addWidget(_outline_col_header, _icg_row, 2)
        _icg_row += 1

        def _icg_row_add(label_text, color_btn, outline_btn=None):
            nonlocal _icg_row
            color_btn.setMaximumWidth(110)
            idle_color_grid.addWidget(QLabel(label_text), _icg_row, 0)
            idle_color_grid.addWidget(color_btn, _icg_row, 1)
            if outline_btn is not None:
                outline_btn.setMaximumWidth(110)
                idle_color_grid.addWidget(outline_btn, _icg_row, 2)
            _icg_row += 1

        self.idle_text_color_btn = QPushButton()
        self.idle_text_color_btn.clicked.connect(lambda: self.pick_dynamic_color('idle_text_color'))
        self.update_color_button(self.idle_text_color_btn, self.idle_text_color)
        self.song_outline_color_btn = QPushButton()
        self.song_outline_color_btn.clicked.connect(lambda: self.pick_dynamic_color('song_outline_color'))
        self.update_color_button(self.song_outline_color_btn, self.song_outline_color)
        _icg_row_add("'Select a Song':", self.idle_text_color_btn, self.song_outline_color_btn)

        self.idle_code_color_btn = QPushButton()
        self.idle_code_color_btn.clicked.connect(lambda: self.pick_dynamic_color('idle_code_color'))
        self.update_color_button(self.idle_code_color_btn, self.idle_code_color)
        self.song_code_outline_color_btn = QPushButton()
        self.song_code_outline_color_btn.clicked.connect(lambda: self.pick_dynamic_color('song_code_outline_color'))
        self.update_color_button(self.song_code_outline_color_btn, self.song_code_outline_color)
        _icg_row_add("Song Code:", self.idle_code_color_btn, self.song_code_outline_color_btn)

        self.idle_title_color_btn = QPushButton()
        self.idle_title_color_btn.clicked.connect(lambda: self.pick_dynamic_color('idle_title_color'))
        self.update_color_button(self.idle_title_color_btn, self.idle_title_color)
        self.song_title_outline_color_btn = QPushButton()
        self.song_title_outline_color_btn.clicked.connect(lambda: self.pick_dynamic_color('song_title_outline_color'))
        self.update_color_button(self.song_title_outline_color_btn, self.song_title_outline_color)
        _icg_row_add("Song Title/Artist:", self.idle_title_color_btn, self.song_title_outline_color_btn)

        self.info_playing_color_btn = QPushButton()
        self.info_playing_color_btn.clicked.connect(lambda: self.pick_dynamic_color('info_playing_color'))
        self.update_color_button(self.info_playing_color_btn, self.info_playing_color)
        _icg_row_add("'Playing:' Info:", self.info_playing_color_btn)

        self.info_next_color_btn = QPushButton()
        self.info_next_color_btn.clicked.connect(lambda: self.pick_dynamic_color('info_next_color'))
        self.update_color_button(self.info_next_color_btn, self.info_next_color)
        _icg_row_add("'Next Song:' Info:", self.info_next_color_btn)

        self.current_title_color_btn = QPushButton()
        self.current_title_color_btn.clicked.connect(lambda: self.pick_dynamic_color('current_title_color'))
        self.update_color_button(self.current_title_color_btn, self.current_title_color)
        self.current_title_outline_color_btn = QPushButton()
        self.current_title_outline_color_btn.clicked.connect(lambda: self.pick_dynamic_color('current_title_outline_color'))
        self.update_color_button(self.current_title_outline_color_btn, self.current_title_outline_color)
        _icg_row_add("Idle Current Typing Title:", self.current_title_color_btn, self.current_title_outline_color_btn)

        # Note: Playback Current Typing color/outline live in the
        # "Reservation Queue Fonts" group below, next to its font control.
        self.playback_input_color_btn = QPushButton()
        self.playback_input_color_btn.clicked.connect(lambda: self.pick_dynamic_color('playback_input_color'))
        self.update_color_button(self.playback_input_color_btn, self.playback_input_color)
        self.current_playback_outline_color_btn = QPushButton()
        self.current_playback_outline_color_btn.clicked.connect(lambda: self.pick_dynamic_color('current_playback_outline_color'))
        self.update_color_button(self.current_playback_outline_color_btn, self.current_playback_outline_color)

        line2 = QFrame()
        line2.setFrameShape(QFrame.HLine)
        line2.setFrameShadow(QFrame.Sunken)
        idle_color_grid.addWidget(line2, _icg_row, 0, 1, 3)
        _icg_row += 1

        # --- Idle Glow Settings ---
        self.idle_glow_check = QCheckBox("Enable Idle Text/Greeting Glow")
        self.idle_glow_check.setChecked(bool(self.current_settings.get('idle_glow_enabled', False)))

        self.idle_glow_color_btn = QPushButton()
        self.idle_glow_color_btn.clicked.connect(lambda: self.pick_dynamic_color('idle_glow_color'))
        self.update_color_button(self.idle_glow_color_btn, self.idle_glow_color)
        self.idle_glow_color_btn.setMaximumWidth(110)
        self.idle_glow_check.toggled.connect(self.idle_glow_color_btn.setEnabled)
        self.idle_glow_color_btn.setEnabled(self.idle_glow_check.isChecked())

        idle_color_grid.addWidget(self.idle_glow_check, _icg_row, 0)
        idle_color_grid.addWidget(self.idle_glow_color_btn, _icg_row, 1)
        _icg_row += 1

        idle_color_grid.setColumnStretch(0, 1)
        idle_color_grid.setColumnStretch(1, 0)
        idle_color_grid.setColumnStretch(2, 0)
        for _c in (1, 2):
            idle_color_grid.setColumnMinimumWidth(_c, 100)

        # LICENSE RESTRICTION
        idle_color_group.setEnabled(self.is_licensed)
        idle_col1_layout.addWidget(idle_color_group)

        # --- Greetings Group ---
        # Greeting 1 / Greeting 2 are shown together, static, near the top of
        # the idle screen (hidden instantly the moment a song code is typed).
        idle_greeting_group = QGroupBox("Greetings (Static)")
        idle_greet_form = QFormLayout(idle_greeting_group)

        self.idle_greet_1 = QLineEdit(self.current_settings.get('idle_greeting_1', ''))
        self.idle_greet_1.setPlaceholderText("Greeting line 1")
        greet1_row = QHBoxLayout()
        greet1_row.addWidget(self.idle_greet_1)
        self.idle_greet_1_color_btn = QPushButton()
        self.idle_greet_1_color_btn.setFixedWidth(40)
        self.idle_greet_1_color_btn.clicked.connect(lambda: self.pick_dynamic_color('idle_greeting_1_color'))
        self.update_color_button(self.idle_greet_1_color_btn, self.idle_greeting_1_color)
        greet1_row.addWidget(self.idle_greet_1_color_btn)
        idle_greet_form.addRow("Greeting 1:", greet1_row)

        self.idle_greet_2 = QLineEdit(self.current_settings.get('idle_greeting_2', ''))
        self.idle_greet_2.setPlaceholderText("Greeting line 2")
        greet2_row = QHBoxLayout()
        greet2_row.addWidget(self.idle_greet_2)
        self.idle_greet_2_color_btn = QPushButton()
        self.idle_greet_2_color_btn.setFixedWidth(40)
        self.idle_greet_2_color_btn.clicked.connect(lambda: self.pick_dynamic_color('idle_greeting_2_color'))
        self.update_color_button(self.idle_greet_2_color_btn, self.idle_greeting_2_color)
        greet2_row.addWidget(self.idle_greet_2_color_btn)
        idle_greet_form.addRow("Greeting 2:", greet2_row)

        self.idle_greet_gap_spin = QSpinBox()
        self.idle_greet_gap_spin.setRange(0, 200)
        self.idle_greet_gap_spin.setValue(int(self.current_settings.get('idle_greeting_gap', 12)))
        self.idle_greet_gap_spin.setSuffix(" px")
        self.idle_greet_gap_spin.setToolTip("Vertical gap between Greeting 1 and Greeting 2.")
        idle_greet_form.addRow("Bottom Gap:", self.idle_greet_gap_spin)

        interval_size_row = QHBoxLayout()
        self.idle_greet_interval = QSpinBox()
        self.idle_greet_interval.setRange(2, 600)
        self.idle_greet_interval.setValue(int(self.current_settings.get('idle_greeting_interval_sec', 5)))
        self.idle_greet_interval.setSuffix(" s")
        self.idle_greet_interval.setToolTip(
            "How long each bottom idle message (\"Select a Song\" / \"Megaoke\")\n"
            "stays on screen before cutting to blank and showing the next one.")
        interval_size_row.addWidget(QLabel("Select Interval:"))
        interval_size_row.addWidget(self.idle_greet_interval)

        self.idle_greet_font_size = QSpinBox()
        self.idle_greet_font_size.setRange(8, 200)
        self.idle_greet_font_size.setValue(int(self.current_settings.get('idle_greeting_font_size', 50)))
        self.idle_greet_font_size.setSuffix(" pt")
        self.idle_greet_font_size.setToolTip("Font size for Greeting 1 / Greeting 2 text (independent of the 'Select a Song' font size).")
        interval_size_row.addWidget(QLabel("Greeting Size:"))
        interval_size_row.addWidget(self.idle_greet_font_size)
        idle_greet_form.addRow(interval_size_row)

        # LICENSE RESTRICTION
        idle_greeting_group.setEnabled(self.is_licensed)
        idle_col2_layout.addWidget(idle_greeting_group)

        # --- Greeting Image Group (Minimal mode) ---
        idle_gi_group = QGroupBox("Greeting Image (Minimal Mode)")
        idle_gi_form = QFormLayout(idle_gi_group)
        idle_gi_group.setToolTip(
            "Displays an image or animated GIF in the Minimal idle style.\n"
            "Use the Layout option to swap positions or hide the greeting text.\n"
            "Single: always shows one image/GIF.\n"
            "By Folders: cycles images with a show/hide interval.")

        self.idle_gi_enabled_check = QCheckBox("Show greeting image")
        self.idle_gi_enabled_check.setChecked(
            bool(self.current_settings.get('idle_greeting_image_enabled', False)))
        idle_gi_form.addRow(self.idle_gi_enabled_check)

        # ── Layout option (swap text/image or disable text) ──────────────
        self.idle_gi_layout_combo = QComboBox()
        self.idle_gi_layout_combo.addItems([
            "Image Bottom, Text Center",
            "Text Bottom, Image Center",
            "Text Only",
            "Image Only",
        ])
        self.idle_gi_layout_combo.setCurrentText(
            self.current_settings.get('minimal_greeting_layout', 'Image Bottom, Text Center'))
        self.idle_gi_layout_combo.setToolTip(
            "Image Bottom, Text Center — greeting text centred, image anchored to the bottom\n"
            "Text Bottom, Image Center — image centred, greeting text pinned to the bottom\n"
            "Text Only                — hides the image; only greeting text is shown\n"
            "Image Only               — hides the greeting text; only the image is shown")
        idle_gi_form.addRow("Layout:", self.idle_gi_layout_combo)

        # Show/hide image-specific rows based on the enable checkbox AND
        # the selected layout — hides both the field and its form label so
        # unchecking "Show greeting image" collapses the whole sub-section.
        def _update_gi_visibility(_=None):
            enabled = self.idle_gi_enabled_check.isChecked()
            layout_txt = self.idle_gi_layout_combo.currentText()
            image_visible = enabled and (layout_txt != 'Text Only')

            layout_lbl = idle_gi_form.labelForField(self.idle_gi_layout_combo)
            if layout_lbl: layout_lbl.setVisible(enabled)
            self.idle_gi_layout_combo.setVisible(enabled)

            for w in (self.idle_gi_mode_combo, self.idle_gi_height_spin, self.idle_gi_align_combo):
                lbl = idle_gi_form.labelForField(w)
                if lbl: lbl.setVisible(image_visible)
                w.setVisible(image_visible)

            path_lbl = idle_gi_form.labelForField(gi_path_row)
            if path_lbl: path_lbl.setVisible(image_visible)
            self.idle_gi_path_edit.setVisible(image_visible)
            idle_gi_browse_btn.setVisible(image_visible)

            is_folder = image_visible and (self.idle_gi_mode_combo.currentText() == 'By Folders')
            self._idle_gi_show_label.setVisible(is_folder)
            self.idle_gi_show_spin.setVisible(is_folder)
            self._idle_gi_hide_label.setVisible(is_folder)
            self.idle_gi_hide_spin.setVisible(is_folder)

        self.idle_gi_enabled_check.toggled.connect(_update_gi_visibility)
        self.idle_gi_layout_combo.currentTextChanged.connect(_update_gi_visibility)

        self.idle_gi_mode_combo = QComboBox()
        self.idle_gi_mode_combo.addItems(["Single", "By Folders"])
        self.idle_gi_mode_combo.setCurrentText(
            self.current_settings.get('idle_greeting_image_mode', 'Single'))
        idle_gi_form.addRow("Mode:", self.idle_gi_mode_combo)
        self.idle_gi_mode_combo.currentTextChanged.connect(_update_gi_visibility)

        # Path row
        self.idle_gi_path_edit = QLineEdit(self.current_settings.get('idle_greeting_image_path', ''))
        self.idle_gi_path_edit.setPlaceholderText("Image file or folder path")
        idle_gi_browse_btn = QPushButton("Browse…")
        def _browse_gi_path():
            mode = self.idle_gi_mode_combo.currentText()
            if mode == 'By Folders':
                p = QFileDialog.getExistingDirectory(self, "Select Image Folder")
            else:
                p, _ = QFileDialog.getOpenFileName(self, "Select Image or GIF", "",
                    "Images (*.png *.jpg *.jpeg *.bmp *.gif)")
            if p:
                self.idle_gi_path_edit.setText(p)
        idle_gi_browse_btn.clicked.connect(_browse_gi_path)
        gi_path_row = QHBoxLayout()
        gi_path_row.addWidget(self.idle_gi_path_edit)
        gi_path_row.addWidget(idle_gi_browse_btn)
        idle_gi_form.addRow("Path:", gi_path_row)

        # Height %
        self.idle_gi_height_spin = QSpinBox()
        self.idle_gi_height_spin.setRange(5, 60)
        self.idle_gi_height_spin.setSuffix(" % of screen")
        self.idle_gi_height_spin.setValue(
            int(self.current_settings.get('idle_greeting_image_height_pct', 25)))
        idle_gi_form.addRow("Image Height:", self.idle_gi_height_spin)

        # Alignment
        self.idle_gi_align_combo = QComboBox()
        self.idle_gi_align_combo.addItems(["Left", "Center", "Right"])
        self.idle_gi_align_combo.setCurrentText(
            self.current_settings.get('idle_greeting_image_align', 'Center'))
        idle_gi_form.addRow("Alignment:", self.idle_gi_align_combo)

        # By-Folders timing rows (shown/hidden based on mode)
        self._idle_gi_show_label = QLabel("Show Duration:")
        self.idle_gi_show_spin = QSpinBox()
        self.idle_gi_show_spin.setRange(1, 300)
        self.idle_gi_show_spin.setSuffix(" s")
        self.idle_gi_show_spin.setValue(
            int(self.current_settings.get('idle_greeting_image_show_sec', 5)))
        idle_gi_form.addRow(self._idle_gi_show_label, self.idle_gi_show_spin)

        self._idle_gi_hide_label = QLabel("Hide Duration:")
        self.idle_gi_hide_spin = QSpinBox()
        self.idle_gi_hide_spin.setRange(1, 300)
        self.idle_gi_hide_spin.setSuffix(" s")
        self.idle_gi_hide_spin.setValue(
            int(self.current_settings.get('idle_greeting_image_hide_sec', 5)))
        idle_gi_form.addRow(self._idle_gi_hide_label, self.idle_gi_hide_spin)

        # Apply initial visibility (must come after all image-row widgets are created)
        _update_gi_visibility()

        idle_gi_group.setEnabled(self.is_licensed)
        idle_col2_layout.addWidget(idle_gi_group)

        idle_col1_layout.addStretch(0)

        # Idle Screen Fonts (only idle-relevant: select a song, code, title fonts)
        # Font + Size share one row each (2 columns) instead of two rows,
        # matching the compact layout used elsewhere in this tab.
        idle_font_group = QGroupBox("Idle Screen Fonts")
        idle_font_grid = QGridLayout(idle_font_group)
        idle_font_grid.setHorizontalSpacing(8)
        idle_font_grid.setVerticalSpacing(6)
        _ifg_row = 0

        def _ifg_font_row(label_text, font_combo, size_spin):
            nonlocal _ifg_row
            size_spin.setMaximumWidth(90)
            idle_font_grid.addWidget(QLabel(label_text), _ifg_row, 0)
            idle_font_grid.addWidget(font_combo, _ifg_row, 1)
            idle_font_grid.addWidget(QLabel("Size:"), _ifg_row, 2)
            idle_font_grid.addWidget(size_spin, _ifg_row, 3)
            _ifg_row += 1

        # 'Select a Song' Font
        self.idle_text_font_combo = QFontComboBox()
        self.idle_text_font_combo.setCurrentFont(QFont(self.idle_select_song_font_family))
        self.idle_text_font_size = QSpinBox()
        self.idle_text_font_size.setRange(8, 200)
        self.idle_text_font_size.setValue(int(self.current_settings.get('idle_text_font_size', 72)))
        _ifg_font_row("'Select a Song/Greeting' Font:", self.idle_text_font_combo, self.idle_text_font_size)

        # 'Song Code' Font
        self.idle_code_font_combo = QFontComboBox()
        self.idle_code_font_combo.setCurrentFont(QFont(self.idle_song_code_font_family))
        self.idle_code_font_size = QSpinBox()
        self.idle_code_font_size.setRange(8, 200)
        self.idle_code_font_size.setValue(int(self.current_settings.get('idle_code_font_size', 60)))
        _ifg_font_row("'Song Number 000000' Font:", self.idle_code_font_combo, self.idle_code_font_size)

        # 'Current Typing Title' Font
        self.idle_title_font_combo = QFontComboBox()
        self.idle_title_font_combo.setCurrentFont(QFont(self.idle_current_title_font_family))
        self.idle_title_font_size = QSpinBox()
        self.idle_title_font_size.setRange(8, 200)
        self.idle_title_font_size.setValue(int(self.current_settings.get('idle_title_font_size', 40)))
        _ifg_font_row("'Current Typing Title' Font:", self.idle_title_font_combo, self.idle_title_font_size)

        idle_font_grid.setColumnStretch(1, 1)

        # LICENSE RESTRICTION
        idle_font_group.setEnabled(self.is_licensed)
        idle_col2_layout.addWidget(idle_font_group)
        idle_col2_layout.addStretch(0)

        # Idle section: 2 real columns side by side (Style/Colors on the left,
        # Greetings/Greeting Image/Fonts on the right) instead of one long
        # stacked column — cuts the scrolling roughly in half.
        _idle_two_col_row = QHBoxLayout()
        _idle_two_col_row.addLayout(idle_col1_layout, 1)
        _idle_two_col_row.addLayout(idle_col2_layout, 1)
        idle_display_layout.addLayout(_idle_two_col_row)

        # ==========================================================
        # Reservation Queue section (merged into Idle & Queue Display tab)
        # Queue-specific: show/hide toggle, limit, queue colors/fonts
        # Also laid out as 2 columns to match the Idle section above and
        # keep this combined tab from needing so much vertical scrolling.
        # ==========================================================
        queue_display_layout = idle_display_layout

        line_idle_queue_sep = QFrame()
        line_idle_queue_sep.setFrameShape(QFrame.HLine)
        line_idle_queue_sep.setFrameShadow(QFrame.Sunken)
        queue_display_layout.addWidget(line_idle_queue_sep)

        _queue_col1_layout = QVBoxLayout()
        _queue_col2_layout = QVBoxLayout()

        # Queue Visibility Controls
        queue_ctrl_group = QGroupBox("Queue Visibility")
        queue_ctrl_form = QFormLayout(queue_ctrl_group)

        self.show_queue_check = QCheckBox("Show Reservation Queue on Screen")
        self.show_queue_check.setChecked(bool(self.current_settings.get('show_reservation_queue', True)))
        queue_ctrl_form.addRow(self.show_queue_check)

        self.queue_limit_spin = QSpinBox()
        self.queue_limit_spin.setRange(6, 12)
        self.queue_limit_spin.setValue(int(self.current_settings.get('queue_display_limit', 8)))
        self.queue_limit_spin.setMaximumWidth(90)
        queue_ctrl_form.addRow("Queue Display Limit (small/big screen):", self.queue_limit_spin)

        self.overlay_auto_dismiss_spin = QSpinBox()
        self.overlay_auto_dismiss_spin.setRange(0, 60)
        self.overlay_auto_dismiss_spin.setSpecialValueText("Off")
        self.overlay_auto_dismiss_spin.setSuffix(" s")
        self.overlay_auto_dismiss_spin.setValue(int(self.current_settings.get('overlay_auto_dismiss_sec', 10)))
        self.overlay_auto_dismiss_spin.setMaximumWidth(90)
        queue_ctrl_form.addRow("Auto-Dismiss Overlays After:", self.overlay_auto_dismiss_spin)

        _queue_col1_layout.addWidget(queue_ctrl_group)

        # Queue Colors — Color & Outline paired into one row (2 columns),
        # same compact pattern as the Idle Screen Colors grid above.
        queue_color_group = QGroupBox("Reservation Queue Colors")
        queue_color_grid = QGridLayout(queue_color_group)
        queue_color_grid.setHorizontalSpacing(8)
        queue_color_grid.setVerticalSpacing(6)

        self.queue_text_color_btn = QPushButton()
        self.queue_text_color_btn.clicked.connect(lambda: self.pick_dynamic_color('queue_text_color'))
        self.update_color_button(self.queue_text_color_btn, self.queue_text_color)
        self.queue_text_color_btn.setMaximumWidth(110)

        self.queue_list_outline_color_btn = QPushButton()
        self.queue_list_outline_color_btn.clicked.connect(lambda: self.pick_dynamic_color('queue_list_outline_color'))
        self.update_color_button(self.queue_list_outline_color_btn, self.queue_list_outline_color)
        self.queue_list_outline_color_btn.setMaximumWidth(110)

        _queue_color_header = QLabel("Color")
        _queue_color_header.setAlignment(Qt.AlignCenter)
        _queue_color_label = QLabel("Reserve Queue List:")
        queue_color_grid.addWidget(_queue_color_header, 0, 1)
        queue_color_grid.addWidget(QLabel("Outline"), 0, 2, alignment=Qt.AlignCenter)
        queue_color_grid.addWidget(_queue_color_label, 1, 0)
        queue_color_grid.addWidget(self.queue_text_color_btn, 1, 1)
        queue_color_grid.addWidget(self.queue_list_outline_color_btn, 1, 2)
        queue_color_grid.setColumnStretch(0, 1)

        self.queue_random_color_check = QCheckBox("Random Colors for Rsv Queue Numbers")
        self.queue_random_color_check.setChecked(bool(self.current_settings.get('queue_random_colors', False)))
        queue_color_grid.addWidget(self.queue_random_color_check, 2, 0, 1, 3)

        # When random colors are enabled, the fixed "Color" setting is moot —
        # hide it (outline stays, since it still applies over random colors).
        def _sync_queue_random_visibility(checked):
            _queue_color_header.setVisible(not checked)
            _queue_color_label.setVisible(not checked)
            self.queue_text_color_btn.setVisible(not checked)
        self.queue_random_color_check.toggled.connect(_sync_queue_random_visibility)
        _sync_queue_random_visibility(self.queue_random_color_check.isChecked())

        queue_color_group.setEnabled(self.is_licensed)
        _queue_col1_layout.addWidget(queue_color_group)
        _queue_col1_layout.addStretch(0)

        # Queue Fonts — Font + Size paired into one row (2 columns)
        queue_font_group = QGroupBox("Reservation Queue Fonts")
        queue_font_grid = QGridLayout(queue_font_group)
        queue_font_grid.setHorizontalSpacing(8)
        queue_font_grid.setVerticalSpacing(6)

        self.queue_font_combo = QFontComboBox()
        self.queue_font_combo.setCurrentFont(QFont(self.idle_queue_list_font_family))
        self.queue_font_size = QSpinBox()
        self.queue_font_size.setRange(8, 100)
        self.queue_font_size.setValue(int(self.current_settings.get('queue_font_size', 24)))
        self.queue_font_size.setMaximumWidth(90)
        queue_font_grid.addWidget(QLabel("'Reserve Queue List' Font:"), 0, 0)
        queue_font_grid.addWidget(self.queue_font_combo, 0, 1)
        queue_font_grid.addWidget(QLabel("Size:"), 0, 2)
        queue_font_grid.addWidget(self.queue_font_size, 0, 3)

        self.queue_outline_thickness_spin = QSpinBox()
        self.queue_outline_thickness_spin.setRange(1, 20)
        self.queue_outline_thickness_spin.setValue(int(self.current_settings.get('queue_outline_thickness', 2)))
        self.queue_outline_thickness_spin.setSuffix(" px")
        self.queue_outline_thickness_spin.setMaximumWidth(90)
        queue_font_grid.addWidget(QLabel("Rsv Queue & Playback Input Outline Thickness:"), 1, 0, 1, 3)
        queue_font_grid.addWidget(self.queue_outline_thickness_spin, 1, 3)

        self.playback_input_font_combo = QFontComboBox()
        self.playback_input_font_combo.setCurrentFont(QFont(self.idle_current_playback_font_family))
        queue_font_grid.addWidget(QLabel("'Playback Current Typing' Font:"), 2, 0)
        queue_font_grid.addWidget(self.playback_input_font_combo, 2, 1, 1, 3)

        # Playback Current Typing color + outline, kept alongside its font
        self.playback_input_color_btn.setMaximumWidth(110)
        self.current_playback_outline_color_btn.setMaximumWidth(110)
        queue_font_grid.addWidget(QLabel("Color"), 3, 1, alignment=Qt.AlignCenter)
        queue_font_grid.addWidget(QLabel("Outline"), 3, 2, alignment=Qt.AlignCenter)
        queue_font_grid.addWidget(QLabel("Playback Current Typing:"), 4, 0)
        queue_font_grid.addWidget(self.playback_input_color_btn, 4, 1)
        queue_font_grid.addWidget(self.current_playback_outline_color_btn, 4, 2)

        queue_font_grid.setColumnStretch(1, 1)

        queue_font_group.setEnabled(self.is_licensed)
        _queue_col2_layout.addWidget(queue_font_group)
        _queue_col2_layout.addStretch(0)

        _queue_two_col_row = QHBoxLayout()
        _queue_two_col_row.addLayout(_queue_col1_layout, 1)
        _queue_two_col_row.addLayout(_queue_col2_layout, 1)
        queue_display_layout.addLayout(_queue_two_col_row)

        # Populate Lyrics Tab (Using self.lyrics_content)
        # Merged: Layout & Font (col1) + Colors & Effects (col2), side by side
        lyrics_layout = QVBoxLayout(self.lyrics_content)
        lyrics_layout.setContentsMargins(8, 6, 8, 6)
        lyrics_layout.setSpacing(6)
        col1_layout = QVBoxLayout()
        col2_layout = QVBoxLayout()

        # ── helper: live lyric preview update ────────────────────────
        def _apply_lyr_preview_to(panel, line1, line2, base_lbl, hl_lbl,
                                   is_4lines, fnt, alignment,
                                   base_outline_col, hl_outline_col, outline_w,
                                   hl_col, border_color, hl_alignment=None, base_col=None):
            # hl_alignment allows Left/Right Split: base=Left, hl=Right
            if hl_alignment is None:
                hl_alignment = alignment
            if base_col is None:
                base_col = self.current_base_color
            panel.setStyleSheet(
                f"QFrame#LyrPrev {{ background: #00cc00; border: 2px solid {border_color}; border-radius: 0px; }}")
            if is_4lines:
                line1.setVisible(True)
                line2.setVisible(True)
                line1.setText("Kantahan to the Max,")
                line2.setText("With Megaoke!")
                base_lbl.setText("Karaoke sa PC?")
                hl_lbl.setText("i-MEGA mo na Yan!")
                for lbl in (line1, line2, base_lbl):
                    lbl.set_preview_style(base_col, base_outline_col, outline_w, fnt, alignment)
                hl_lbl.set_preview_style(hl_col, hl_outline_col, outline_w, fnt, hl_alignment)
            else:
                line1.setVisible(False)
                line2.setVisible(False)
                base_lbl.setText("Enjoy Karaoke")
                hl_lbl.setText("with Megaoke!")
                base_lbl.set_preview_style(base_col, base_outline_col, outline_w, fnt, alignment)
                hl_lbl.set_preview_style(hl_col, hl_outline_col, outline_w, fnt, hl_alignment)

        def _update_lyr_preview():
            is_4lines = (self.lyric_mode_combo.currentText() == "4 Lines")

            fnt = self.font_combo.currentFont()
            style_map = {"Bold": (True, False), "Italic": (False, True), "Bold Italic": (True, True)}
            bold, italic = style_map.get(self.font_style_combo.currentText(), (False, False))
            fnt.setBold(bold); fnt.setItalic(italic)
            fnt.setPointSize(max(8, int(self.font_size_spin.value() * 0.45)))

            align_map = {
                "Center":           Qt.AlignCenter,
                "Left":             Qt.AlignLeft  | Qt.AlignVCenter,
                "Right":            Qt.AlignRight | Qt.AlignVCenter,
                "Left/Right Split": Qt.AlignLeft  | Qt.AlignVCenter,
            }
            alignment = align_map.get(self.h_align_combo.currentText(), Qt.AlignCenter)
            # For Left/Right Split: base line goes left, highlight line goes right
            hl_alignment = (Qt.AlignRight | Qt.AlignVCenter) \
                if self.h_align_combo.currentText() == "Left/Right Split" else alignment

            outline_w        = 0
            base_outline_col = QColor("#000000")
            hl_outline_col   = QColor("#ffffff")
            if self.outline_group.isChecked():
                outline_w        = self.outline_thick_spin.value()
                base_outline_col, hl_outline_col = self._resolve_outline_colors()

            if self.random_highlight_check.isChecked():
                import random as _r
                hl_col  = QColor.fromHsv(_r.randint(0, 359), 220, 255)
                _border = "#00e676"
            else:
                hl_col  = self.current_highlight_color
                _border = "#333"

            # Random base colour + auto-darkened outlines (preview only)
            _rand_base = self.random_base_check.isChecked()
            base_col = self._preview_random_base() if _rand_base else self.current_base_color
            if self.outline_group.isChecked():
                base_outline_col, hl_outline_col = self._darken_random_outlines(
                    base_outline_col, hl_outline_col, base_col, hl_col,
                    _rand_base, self.random_highlight_check.isChecked())

            # Update Layout & Font tab preview
            _apply_lyr_preview_to(
                _lyr_preview_panel, _lyr_line1, _lyr_line2,
                _lyr_preview_base, _lyr_preview_hl,
                is_4lines, fnt, alignment,
                base_outline_col, hl_outline_col, outline_w, hl_col, _border, hl_alignment, base_col)

            # Update Colors & Effects tab preview (defined later, accessed via nonlocal list)
            if _lyr_fx_preview_refs:
                _apply_lyr_preview_to(
                    *_lyr_fx_preview_refs,
                    is_4lines, fnt, alignment,
                    base_outline_col, hl_outline_col, outline_w, hl_col, _border, hl_alignment, base_col)

        # Placeholder list — filled once Colors panel is created below
        _lyr_fx_preview_refs = []

        # ── Lyric Preview Panel factory (reused for Layout & Colors tabs) ──
        def _make_lyr_preview_panel():
            panel = QFrame()
            panel.setObjectName("LyrPrev")
            # Not a fixed height any more: a hard pixel cap clipped the preview
            # text whenever the configured outline thickness or font size made
            # the rendered lines taller than the box (letters got cut off top/
            # bottom). A minimum height keeps the panel compact for the common
            # case but lets it grow automatically to fit whatever is actually
            # being drawn (bigger fonts, thicker outlines, 4-Lines mode).
            panel.setMinimumHeight(90)
            panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            panel.setStyleSheet(
                "QFrame#LyrPrev { background: #00cc00; border: 2px solid #333; border-radius: 0px; }")
            inner = QVBoxLayout(panel)
            inner.setContentsMargins(12, 8, 12, 8)
            inner.setSpacing(4)
            inner.setAlignment(Qt.AlignCenter)

            line1 = _OutlineLabel("Kantahan to the Max,")
            line1.setAlignment(Qt.AlignCenter)
            line1.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            line1.setVisible(False)

            line2 = _OutlineLabel("With Megaoke!")
            line2.setAlignment(Qt.AlignCenter)
            line2.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
            line2.setVisible(False)

            base_lbl = _OutlineLabel("Enjoy Karaoke")
            base_lbl.setAlignment(Qt.AlignCenter)
            base_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

            hl_lbl = _OutlineLabel("with Megaoke!")
            hl_lbl.setAlignment(Qt.AlignCenter)
            hl_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)

            inner.addWidget(line1)
            inner.addWidget(line2)
            inner.addWidget(base_lbl)
            inner.addWidget(hl_lbl)

            return panel, inner, line1, line2, base_lbl, hl_lbl

        # Layout & Font preview
        (_lyr_preview_panel, _prev_inner,
         _lyr_line1, _lyr_line2,
         _lyr_preview_base, _lyr_preview_hl) = _make_lyr_preview_panel()

        lyrics_layout.addWidget(_lyr_preview_panel)
        # ─────────────────────────────────────────────────────────────

        # Layout Group
        layout_group = QGroupBox("Lyric Layout and Alignment")
        layout_grid = QGridLayout(layout_group)
        layout_grid.setHorizontalSpacing(10)
        layout_grid.setVerticalSpacing(6)
        _lg_row = 0

        def _lg_full_row(label_widget, field_widget, span=3):
            nonlocal _lg_row
            layout_grid.addWidget(label_widget, _lg_row, 0)
            layout_grid.addWidget(field_widget, _lg_row, 1, 1, span)
            _lg_row += 1

        def _lg_spanning_widget(widget, span=4):
            nonlocal _lg_row
            layout_grid.addWidget(widget, _lg_row, 0, 1, span)
            _lg_row += 1

        def _lg_pair_row(label1, field1, label2, field2):
            nonlocal _lg_row
            layout_grid.addWidget(label1, _lg_row, 0)
            layout_grid.addWidget(field1, _lg_row, 1)
            layout_grid.addWidget(label2, _lg_row, 2)
            layout_grid.addWidget(field2, _lg_row, 3)
            _lg_row += 1

        self.lyric_mode_combo = QComboBox()
        self.lyric_mode_combo.addItems(["Default", "4 Lines"])
        self.lyric_mode_combo.setCurrentText(self.current_settings.get('lyric_display_mode', 'Default'))
        self.lyric_mode_combo.currentTextChanged.connect(self.update_4lines_ui_state) 
        _lg_full_row(QLabel("Lyric Display Mode:"), self.lyric_mode_combo)

        self.arrow_4lines_check = QCheckBox("Show Active Line Indicator (Only when the Countdown Position \n                  is in Default or Top of Lyrics)")
        self.arrow_4lines_check.setChecked(bool(self.current_settings.get('show_4lines_arrow', True)))
        _lg_spanning_widget(self.arrow_4lines_check)

        self.cd_placement_combo = QComboBox()
        self.cd_placement_combo.addItems(["Default (Left)", "In Line (Active Row)", "Top of Lyrics"])
        self.cd_placement_combo.setCurrentText(self.current_settings.get('countdown_4lines_placement', 'Default (Left)'))
        self.cd_placement_label = QLabel("Countdown Position (4-Lines):")
        _lg_full_row(self.cd_placement_label, self.cd_placement_combo)
        
        self.update_4lines_ui_state(self.lyric_mode_combo.currentText())

        self.h_align_combo = QComboBox()
        self.h_align_combo.addItems(["Center", "Left", "Right", "Left/Right Split"])
        self.h_align_combo.setCurrentText(self.current_settings.get('h_align_mode', 'Center'))
        _lg_full_row(QLabel("Horizontal Mode:"), self.h_align_combo)

        # Left / Right margin adjustment for lyric display — combined into a
        # single "Margins" row (2 columns) instead of two separate full rows,
        # and kept narrow since these are small numeric values.
        self.lyric_margin_left_spin = QSpinBox()
        self.lyric_margin_left_spin.setRange(0, 800)
        self.lyric_margin_left_spin.setValue(int(self.current_settings.get('lyric_margin_left', 60)))
        self.lyric_margin_left_spin.setSuffix(" px")
        self.lyric_margin_left_spin.setMaximumWidth(90)

        self.lyric_margin_right_spin = QSpinBox()
        self.lyric_margin_right_spin.setRange(0, 800)
        self.lyric_margin_right_spin.setValue(int(self.current_settings.get('lyric_margin_right', 60)))
        self.lyric_margin_right_spin.setSuffix(" px")
        self.lyric_margin_right_spin.setMaximumWidth(90)

        _lg_pair_row(QLabel("Left Margin:"), self.lyric_margin_left_spin,
                     QLabel("Right Margin:"), self.lyric_margin_right_spin)

        self.v_align_combo = QComboBox()
        self.v_align_combo.addItems(["Center", "Bottom"])
        v_align_setting = self.current_settings.get('v_align', 'Bottom')
        if v_align_setting == "Top": v_align_setting = "Bottom"
        self.v_align_combo.setCurrentText(v_align_setting)

        # vertical bottom offset setting
        self.lyric_offset_spin = QSpinBox()
        self.lyric_offset_spin.setRange(-500, 500)
        self.lyric_offset_spin.setValue(int(self.current_settings.get('lyric_vertical_offset', 0)))
        self.lyric_offset_spin.setSuffix(" px")
        _lg_full_row(QLabel("Bottom Adjust (+Down / -Up):"), self.lyric_offset_spin)

        self.line_gap_spin = QSpinBox()
        self.line_gap_spin.setRange(0, 100)
        self.line_gap_spin.setValue(int(self.current_settings.get('line_gap', 10)))
        self.line_gap_spin.setSuffix(" px")
        self.line_gap_spin.setMaximumWidth(90)

        # Vertical Position & Line Gap paired into one row (2 columns)
        _lg_pair_row(QLabel("Vertical Position:"), self.v_align_combo,
                     QLabel("Line Gap:"), self.line_gap_spin)

        self.font_size_spin = QSpinBox()
        self.font_size_spin.setRange(8, 300)
        self.font_size_spin.setValue(self.current_font_size)
        self.font_size_spin.setSuffix(" pt")
        self.font_size_spin.setMaximumWidth(90)
        # --- NEW CODE START: Add Font Style Selector ---
        self.font_style_combo = QComboBox()
        self.font_style_combo.addItems(["Normal", "Bold", "Italic", "Bold Italic"])
        self.font_style_combo.setCurrentText(self.current_settings.get('font_style', 'Bold'))

        # Style & Size paired into one row (2 columns)
        _lg_pair_row(QLabel("Lyric Font Style:"), self.font_style_combo,
                     QLabel("Lyric Font Size:"), self.font_size_spin)

        self.font_combo = QFontComboBox()
        current_family = self.current_settings.get('font_family') or get_default_ui_font_family()
        try:
            self.font_combo.setCurrentFont(QFont(current_family))
        except Exception:
            pass
        _lg_full_row(QLabel("Lyric Font Family:"), self.font_combo)

        layout_grid.setColumnStretch(1, 1)
        layout_grid.setColumnStretch(3, 1)

        col1_layout.addWidget(layout_group)

        # === Romanization Group ===
        roman_group = QGroupBox("Romanization & Ruby")
        # Change to False so we can put multiple checkboxes inside
        roman_group.setCheckable(False) 
        
        roman_form = QFormLayout(roman_group)

        # Romanization Toggle (Standard Pinyin/Romaji Lines)
        self.roman_enable_check = QCheckBox("Enable Romanization (Lines)")
        self.roman_enable_check.setChecked(bool(self.current_settings.get('romanization_enabled', False)))
        roman_form.addRow(self.roman_enable_check)

        # Ruby Toggle (Japanese Furigana) - Allow User to Disable Gap
        self.ruby_enable_check = QCheckBox("Enable Ruby (Small text above)")
        self.ruby_enable_check.setChecked(bool(self.current_settings.get('ruby_enabled', False)))
        self.ruby_enable_check.setToolTip("Show small characters above text (e.g. Japanese Kanji readings). Uncheck to remove gap for Non-Japanese songs.")
        roman_form.addRow(self.ruby_enable_check)

        self.roman_size_spin = QSpinBox()
        self.roman_size_spin.setRange(20, 100)
        self.roman_size_spin.setValue(int(self.current_settings.get('romanization_font_size_percent', 50)))
        self.roman_size_spin.setSuffix(" % of Lyric Size")
        roman_form.addRow("Font Scale:", self.roman_size_spin)

        self.roman_pos_combo = QComboBox()
        self.roman_pos_combo.addItems(["Top", "Bottom"])
        self.roman_pos_combo.setCurrentText(self.current_settings.get('romanization_position', 'Top'))
        roman_form.addRow("Placement:", self.roman_pos_combo)

        def _sync_roman_enabled(checked):
            self.roman_size_spin.setEnabled(checked)
            self.roman_pos_combo.setEnabled(checked)

        self.roman_enable_check.toggled.connect(_sync_roman_enabled)
        _sync_roman_enabled(self.roman_enable_check.isChecked())

        # LICENSE RESTRICTION
        roman_group.setEnabled(self.is_licensed)
        col1_layout.addWidget(roman_group)

        # Style Group (Base/Default Colors) — Colors & Effects, merged into col2
        # (shares the single preview panel at the top of this tab; no separate preview needed)
        _lyr_fx_layout = col2_layout

        style_group = QGroupBox("Default Colors")
        style_form = QFormLayout(style_group)
        self.base_color_btn = QPushButton()
        self.base_color_btn.clicked.connect(self.pick_base_color)
        self.update_color_button(self.base_color_btn, self.current_base_color)
        style_form.addRow("Base Text Color:", self.base_color_btn)
        self.highlight_color_btn = QPushButton()
        self.highlight_color_btn.clicked.connect(self.pick_highlight_color)
        self.update_color_button(self.highlight_color_btn, self.current_highlight_color)
        style_form.addRow("Default Highlight:", self.highlight_color_btn)

        # === Random Base Color Checkbox ===
        self.random_base_check = QCheckBox("Use Random Color for Base Text")
        self.random_base_check.setToolTip(
            "Picks a random (light) base text color for each song.\n"
            "Overrides the Base Text Color above.")
        self.random_base_check.setChecked(bool(self.current_settings.get('random_base_enabled', False)))
        self.base_color_btn.setEnabled(not self.random_base_check.isChecked())
        style_form.addRow(self.random_base_check)
        
        # LICENSE RESTRICTION (Lyric Default Colors)
        style_group.setEnabled(self.is_licensed)
        _lyr_fx_layout.addWidget(style_group)
        
        # Glow/Effects Group
        self.glow_group = QGroupBox("Effects")
        self.glow_group.setCheckable(True)
        self.glow_group.setChecked(bool(self.current_settings.get('glow_enabled', False)))
        _glow_outer = QVBoxLayout(self.glow_group)
        _glow_outer.setContentsMargins(9, 6, 9, 2)
        # All the actual controls live in a content widget so the whole block
        # can be hidden (not just greyed out) when Effects is unchecked —
        # this collapses the group down to just its title bar, saving space.
        self._glow_content = QWidget()
        glow_form = QFormLayout(self._glow_content)
        glow_form.setContentsMargins(0, 0, 0, 0)
        self.glow_main_check = QCheckBox("Glow for Main Lyrics")
        self.glow_main_check.setChecked(bool(self.current_settings.get('glow_main_enabled', True)))
        glow_form.addRow(self.glow_main_check)
        self.main_glow_color_btn = QPushButton()
        self.main_glow_color_btn.clicked.connect(lambda: self.pick_dynamic_color('main_glow_color'))
        self.update_color_button(self.main_glow_color_btn, self.main_glow_color)
        glow_form.addRow("Main Glow Color:", self.main_glow_color_btn)
        self.glow_speaker_check = QCheckBox("Glow for Speaker Highlights")
        self.glow_speaker_check.setChecked(bool(self.current_settings.get('glow_speaker_enabled', True)))
        glow_form.addRow(self.glow_speaker_check)
        self.glow_strength_spin = QSpinBox()
        self.glow_strength_spin.setRange(1, 20)
        self.glow_strength_spin.setValue(int(self.current_settings.get('glow_strength', 5)))
        self.glow_strength_spin.setSuffix(" px")
        self.glow_strength_spin.setMaximumWidth(100)
        glow_form.addRow("Glow Strength:", self.glow_strength_spin)
        self.font_smooth_checkbox = QCheckBox("Enable Font Edge Smoothing")
        self.font_smooth_checkbox.setChecked(bool(self.current_settings.get('font_smoothing', True)))
        glow_form.addRow(self.font_smooth_checkbox)
        _glow_outer.addWidget(self._glow_content)

        def _sync_glow_content_visibility(checked):
            self._glow_content.setVisible(checked)
        self.glow_group.toggled.connect(_sync_glow_content_visibility)
        _sync_glow_content_visibility(self.glow_group.isChecked())

        # LICENSE RESTRICTION (Lyric Effects)
        self.glow_group.setEnabled(self.is_licensed)
        _lyr_fx_layout.addWidget(self.glow_group)

        # === Interlude Settings Group === → Interlude & Timing sub-tab
        _inter_layout = QVBoxLayout(self._inter_content)
        interlude_ui_group = QGroupBox("Interlude Screen (Break)")
        interlude_form = QFormLayout(interlude_ui_group)

        self.interlude_type_combo = QComboBox()
        self.interlude_type_combo.addItems(["Text", "Image", "Image Folder"]) 
        self.interlude_type_combo.setCurrentText(self.current_settings.get('interlude_type', 'Text'))
        self.interlude_type_combo.currentTextChanged.connect(self.update_interlude_ui)
        interlude_form.addRow("Type:", self.interlude_type_combo)

        # Text Mode Widgets
        self.interlude_text_edit = QLineEdit(self.current_settings.get('interlude_text', 'Instrumental'))
        self.interlude_text_label = QLabel("Text:")

        self.interlude_font_combo = QFontComboBox()
        current_int_fam = self.current_settings.get('interlude_font_family') or get_default_ui_font_family()
        self.interlude_font_combo.setCurrentFont(QFont(current_int_fam))
        self.interlude_font_label = QLabel("Font:")

        self.interlude_size_spin = QSpinBox()
        self.interlude_size_spin.setRange(10, 200)
        self.interlude_size_spin.setValue(int(self.current_settings.get('interlude_font_size', 48)))
        self.interlude_size_spin.setSuffix(" pt")
        self.interlude_size_label = QLabel("Size:")

        self.interlude_color_btn = QPushButton()
        int_col = to_qcolor(self.current_settings.get('interlude_color'), QColor("#ffffff"))
        self.interlude_color_val = int_col # Store locally
        self.interlude_color_btn.clicked.connect(self.pick_interlude_color)
        self.update_color_button(self.interlude_color_btn, int_col)
        self.interlude_color_label = QLabel("Color:")

        # --- NEW: Interlude Outline & Glow ---
        self.interlude_outline_btn = QPushButton()
        self.interlude_outline_btn.clicked.connect(lambda: self.pick_dynamic_color('interlude_outline_color'))
        self.update_color_button(self.interlude_outline_btn, self.interlude_outline_color)
        self.interlude_outline_label = QLabel("Outline Color:")

        self.interlude_glow_check = QCheckBox("Enable Glow")
        self.interlude_glow_check.setChecked(bool(self.current_settings.get('interlude_glow_enabled', False)))

        self.interlude_glow_btn = QPushButton()
        self.interlude_glow_btn.clicked.connect(lambda: self.pick_dynamic_color('interlude_glow_color'))
        self.update_color_button(self.interlude_glow_btn, self.interlude_glow_color)

        # Image Mode Widgets
        self.interlude_img_path = QLineEdit(self.current_settings.get('interlude_image_path', ''))
        self.interlude_browse_btn = QPushButton("Browse...")
        self.interlude_browse_btn.clicked.connect(self.pick_interlude_image)
        self.interlude_img_label = QLabel("Image Path:")

        # Add to form
        interlude_form.addRow(self.interlude_text_label, self.interlude_text_edit)
        interlude_form.addRow(self.interlude_font_label, self.interlude_font_combo)
        interlude_form.addRow(self.interlude_size_label, self.interlude_size_spin)
        interlude_form.addRow(self.interlude_color_label, self.interlude_color_btn)

        interlude_form.addRow(self.interlude_outline_label, self.interlude_outline_btn)

        glow_h = QHBoxLayout()
        glow_h.addWidget(self.interlude_glow_check)
        glow_h.addWidget(QLabel("Glow Color:"))
        glow_h.addWidget(self.interlude_glow_btn)
        self.interlude_glow_layout_w = QWidget()
        self.interlude_glow_layout_w.setLayout(glow_h)
        interlude_form.addRow(self.interlude_glow_layout_w)

        img_row = QHBoxLayout()
        img_row.addWidget(self.interlude_img_path)
        img_row.addWidget(self.interlude_browse_btn)
        interlude_form.addRow(self.interlude_img_label, img_row)

        # LICENSE RESTRICTION
        interlude_ui_group.setEnabled(self.is_licensed)
        _inter_layout.addWidget(interlude_ui_group)

        # Trigger initial visibility state
        self.update_interlude_ui(self.interlude_type_combo.currentText())

        # Interlude / Lookahead Settings (Timing) → same Interlude sub-tab
        interlude_group = QGroupBox("Timing and Optimization")
        interlude_form = QFormLayout(interlude_group)

        self.interlude_hiding_check = QCheckBox("Hide lyrics for interlude (letmkara style)")
        self.interlude_hiding_check.setChecked(bool(self.current_settings.get('interlude_hiding_enabled', True)))
        interlude_form.addRow(self.interlude_hiding_check)
        interlude_form.addRow(QLabel("When hide lyrics is off, it's more like Platinum KS Style interlude."))

        self.lyric_lookahead_spin = QSpinBox()
        self.lyric_lookahead_spin.setRange(0, 60000)
        self.lyric_lookahead_spin.setSingleStep(500)
        self.lyric_lookahead_spin.setValue(int(self.current_settings.get('lyric_lookahead', 8000)))
        self.lyric_lookahead_spin.setSuffix(" ms")
        interlude_form.addRow("Reveal lyrics before start:", self.lyric_lookahead_spin)
        interlude_form.addRow(QLabel("Default: 8000ms (8s). Must be > Countdown (5s)."))
        self.interlude_hiding_check.toggled.connect(self.lyric_lookahead_spin.setEnabled)
        self.lyric_lookahead_spin.setEnabled(self.interlude_hiding_check.isChecked())

        # LICENSE RESTRICTION (Assuming this falls under Interlude Screen customizations)
        interlude_group.setEnabled(self.is_licensed)
        _inter_layout.addWidget(interlude_group)
        _inter_layout.addStretch()

        # Speaker Color Group → Colors & Effects sub-tab
        # Individual @m/@w/@c color pickers now live in a popup dialog
        # (opened via the button below) to keep this tab shorter.
        speaker_group = QGroupBox("Speaker Highlight Colors (Tags)")
        speaker_form = QFormLayout(speaker_group)
        self.speaker_m_btn = QPushButton()
        self.speaker_m_btn.clicked.connect(lambda: self.pick_speaker_color('m'))
        self.update_color_button(self.speaker_m_btn, self.speaker_m_color)
        self.speaker_w_btn = QPushButton()
        self.speaker_w_btn.clicked.connect(lambda: self.pick_speaker_color('w'))
        self.update_color_button(self.speaker_w_btn, self.speaker_w_color)
        self.speaker_c_btn = QPushButton()
        self.speaker_c_btn.clicked.connect(lambda: self.pick_speaker_color('c'))
        self.update_color_button(self.speaker_c_btn, self.speaker_c_color)

        # ── Popup dialog holding the three speaker color rows ────────────
        self._speaker_colors_dialog = QDialog(self)
        self._speaker_colors_dialog.setWindowTitle("Speaker Highlight Colors")
        self._speaker_colors_dialog.setMinimumWidth(380)
        _spk_dlg_layout = QVBoxLayout(self._speaker_colors_dialog)
        _spk_dlg_form = QFormLayout()
        _spk_dlg_form.addRow("@m (Man/Main) Highlight:", self.speaker_m_btn)
        _spk_dlg_form.addRow("@w (Woman/Second) Highlight:", self.speaker_w_btn)
        _spk_dlg_form.addRow("@c (Chorus/Third) Highlight:", self.speaker_c_btn)
        _spk_dlg_layout.addLayout(_spk_dlg_form)
        _spk_dlg_buttons = QDialogButtonBox(QDialogButtonBox.Ok)
        _spk_dlg_buttons.accepted.connect(self._speaker_colors_dialog.accept)
        _spk_dlg_layout.addWidget(_spk_dlg_buttons)

        # ── Button on the main tab that opens the popup ───────────────────
        self.speaker_colors_btn = QPushButton("Edit Speaker Highlight Colors (@m / @w / @c)…")
        self.speaker_colors_btn.setMinimumHeight(28)

        def _update_speaker_colors_btn_preview():
            c1 = self.speaker_m_color.name()
            c2 = self.speaker_w_color.name()
            c3 = self.speaker_c_color.name()
            self.speaker_colors_btn.setStyleSheet(
                "QPushButton { color: white; font-weight: bold; border: 1px solid #555; "
                "border-radius: 3px; padding: 4px; } "
                f"QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, "
                f"stop:0 {c1}, stop:0.5 {c2}, stop:1 {c3}); }}"
            )
        self._update_speaker_colors_btn_preview = _update_speaker_colors_btn_preview
        _update_speaker_colors_btn_preview()
        self.speaker_colors_btn.clicked.connect(self._speaker_colors_dialog.exec_)
        speaker_form.addRow(self.speaker_colors_btn)

        # === Random Highlight Checkbox ===
        self.random_highlight_check = QCheckBox("Use Random Colors for Highlight (Overrides tags)")
        self.random_highlight_check.setChecked(bool(self.current_settings.get('random_highlight_enabled', False)))
        speaker_form.addRow(self.random_highlight_check)

        # === Speaker Highlight Outline Color ===
        self.speaker_hl_outline_combo = QComboBox()
        self.speaker_hl_outline_combo.addItems(["Black", "White", "Same as Highlight (Super Light)", "Custom…"])
        _spk_mode_to_text = {
            'black': "Black", 'white': "White",
            'super_light': "Same as Highlight (Super Light)", 'custom': "Custom…"
        }
        self.speaker_hl_outline_combo.setCurrentText(
            _spk_mode_to_text.get(self.speaker_hl_outline_mode, "White")
        )
        self.speaker_hl_outline_custom_btn = QPushButton()
        self.update_color_button(self.speaker_hl_outline_custom_btn, self.speaker_hl_outline_custom_color)
        self.speaker_hl_outline_custom_btn.clicked.connect(self._pick_speaker_hl_outline_custom_color)
        self.speaker_hl_outline_custom_btn.setVisible(self.speaker_hl_outline_mode == 'custom')

        def _on_speaker_hl_outline_combo_changed(idx):
            is_custom = (self.speaker_hl_outline_combo.currentText() == "Custom…")
            self.speaker_hl_outline_custom_btn.setVisible(is_custom)
        self.speaker_hl_outline_combo.currentIndexChanged.connect(_on_speaker_hl_outline_combo_changed)

        _spk_outline_row = QWidget()
        _spk_outline_layout = QHBoxLayout(_spk_outline_row)
        _spk_outline_layout.setContentsMargins(0, 0, 0, 0)
        _spk_outline_layout.setSpacing(4)
        _spk_outline_layout.addWidget(self.speaker_hl_outline_combo, 1)
        _spk_outline_layout.addWidget(self.speaker_hl_outline_custom_btn)
        speaker_form.addRow("Highlight Outline (Duet):", _spk_outline_row)

        # LICENSE RESTRICTION
        speaker_group.setEnabled(self.is_licensed)
        _lyr_fx_layout.addWidget(speaker_group)

        # Outline Group
        self.outline_group = QGroupBox("Outline")
        self.outline_group.setCheckable(True)
        self.outline_group.setChecked(bool(self.current_settings.get('outline_enabled', True)))
        outline_form = QFormLayout(self.outline_group)
        self.outline_thick_spin = QSpinBox()
        self.outline_thick_spin.setRange(1, 10)
        self.outline_thick_spin.setValue(int(self.current_settings.get('outline_thickness', 2)))
        self.outline_thick_spin.setSuffix(" px")
        outline_form.addRow("Thickness:", self.outline_thick_spin)
        self.outline_color_map = {
            "Black": QColor("#000000"), "White": QColor("#ffffff"),
            "Dark Gray": QColor("#333333"), "Light Gray": QColor("#bbbbbb")
        }

        # ── Base Outline ────────────────────────────────────────────────
        _base_outline_mode = self.current_settings.get('outline_base_mode', 'preset')
        current_base_color = to_qcolor(self.current_settings.get('outline_base_color', QColor("#000000")), QColor("#000000"))
        _base_custom_saved = to_qcolor(self.current_settings.get('outline_base_custom_color'), QColor("#000000"))

        self.outline_base_combo = QComboBox()
        _base_preset_items = list(self.outline_color_map.keys()) + [
            "Same as Highlight (Darker)", "Custom…"
        ]
        self.outline_base_combo.addItems(_base_preset_items)

        if _base_outline_mode == 'darker_highlight':
            self.outline_base_combo.setCurrentText("Same as Highlight (Darker)")
        elif _base_outline_mode == 'custom':
            self.outline_base_combo.setCurrentText("Custom…")
        else:
            _base_preset_name = next(
                (name for name, color in self.outline_color_map.items()
                 if color.name() == current_base_color.name()), "Black")
            self.outline_base_combo.setCurrentText(_base_preset_name)

        self.outline_base_custom_color = _base_custom_saved if _base_outline_mode == 'custom' else QColor("#000000")
        self.outline_base_custom_btn = QPushButton()
        self.update_color_button(self.outline_base_custom_btn, self.outline_base_custom_color)
        self.outline_base_custom_btn.clicked.connect(self._pick_outline_base_custom_color)
        self.outline_base_custom_btn.setVisible(_base_outline_mode == 'custom')

        _base_row_widget = QWidget()
        _base_row_layout = QHBoxLayout(_base_row_widget)
        _base_row_layout.setContentsMargins(0, 0, 0, 0)
        _base_row_layout.setSpacing(4)
        _base_row_layout.addWidget(self.outline_base_combo, 1)
        _base_row_layout.addWidget(self.outline_base_custom_btn)
        outline_form.addRow("Base Outline:", _base_row_widget)

        # ── Highlight Outline ────────────────────────────────────────────
        _hi_outline_mode = self.current_settings.get('outline_hi_mode', 'preset')
        current_hi_color = to_qcolor(self.current_settings.get('outline_highlight_color', QColor("#ffffff")), QColor("#ffffff"))
        _hi_custom_saved = to_qcolor(self.current_settings.get('outline_hi_custom_color'), QColor("#ffffff"))

        self.outline_hi_combo = QComboBox()
        _hi_preset_items = list(self.outline_color_map.keys()) + ["Custom…"]
        self.outline_hi_combo.addItems(_hi_preset_items)

        if _hi_outline_mode == 'custom':
            self.outline_hi_combo.setCurrentText("Custom…")
        else:
            _hi_preset_name = next(
                (name for name, color in self.outline_color_map.items()
                 if color.name() == current_hi_color.name()), "White")
            self.outline_hi_combo.setCurrentText(_hi_preset_name)

        self.outline_hi_custom_color = _hi_custom_saved if _hi_outline_mode == 'custom' else QColor("#ffffff")
        self.outline_hi_custom_btn = QPushButton()
        self.update_color_button(self.outline_hi_custom_btn, self.outline_hi_custom_color)
        self.outline_hi_custom_btn.clicked.connect(self._pick_outline_hi_custom_color)
        self.outline_hi_custom_btn.setVisible(_hi_outline_mode == 'custom')

        _hi_row_widget = QWidget()
        _hi_row_layout = QHBoxLayout(_hi_row_widget)
        _hi_row_layout.setContentsMargins(0, 0, 0, 0)
        _hi_row_layout.setSpacing(4)
        _hi_row_layout.addWidget(self.outline_hi_combo, 1)
        _hi_row_layout.addWidget(self.outline_hi_custom_btn)
        outline_form.addRow("Highlight Outline:", _hi_row_widget)

        # === Darker outline derived from random colors ===
        self.random_outline_darker_check = QCheckBox("Darker Outline from Random Colors")
        self.random_outline_darker_check.setToolTip(
            "When Random Base / Random Highlight is on, the outline becomes a darker\n"
            "shade of that song's random color (overrides the outline choices above\n"
            "for the random part only).")
        self.random_outline_darker_check.setChecked(bool(self.current_settings.get('random_outline_darker', False)))
        outline_form.addRow(self.random_outline_darker_check)

        def _sync_random_outline_enabled(*_):
            self.random_outline_darker_check.setEnabled(
                self.random_base_check.isChecked() or self.random_highlight_check.isChecked())

        # ── Show/hide custom button when combo selection changes ─────────
        def _on_base_outline_combo_changed(idx):
            is_custom = (self.outline_base_combo.currentText() == "Custom…")
            self.outline_base_custom_btn.setVisible(is_custom)
        def _on_hi_outline_combo_changed(idx):
            is_custom = (self.outline_hi_combo.currentText() == "Custom…")
            self.outline_hi_custom_btn.setVisible(is_custom)
        self.outline_base_combo.currentIndexChanged.connect(_on_base_outline_combo_changed)
        self.outline_hi_combo.currentIndexChanged.connect(_on_hi_outline_combo_changed)
        
        # LICENSE RESTRICTION
        self.outline_group.setEnabled(self.is_licensed)
        _lyr_fx_layout.addWidget(self.outline_group)

        # === Lyric Shadow Group ===
        self.lyric_shadow_group = QGroupBox("Lyric Shadow Box")
        self.lyric_shadow_group.setCheckable(True)
        self.lyric_shadow_group.setChecked(bool(self.current_settings.get('lyric_shadow_enabled', False)))
        shadow_grid = QGridLayout(self.lyric_shadow_group)
        shadow_grid.setHorizontalSpacing(10)

        self.lyric_shadow_color_btn = QPushButton()
        self.lyric_shadow_color_btn.clicked.connect(lambda: self.pick_dynamic_color('lyric_shadow_color'))
        self.update_color_button(self.lyric_shadow_color_btn, self.lyric_shadow_color)

        self.lyric_shadow_radius_spin = QSpinBox()
        self.lyric_shadow_radius_spin.setRange(0, 50)
        self.lyric_shadow_radius_spin.setValue(int(self.current_settings.get('lyric_shadow_radius', 8)))
        self.lyric_shadow_radius_spin.setSuffix(" px")
        self.lyric_shadow_radius_spin.setMaximumWidth(90)

        # Shadow Color & Corner Radius paired into one row (2 columns)
        shadow_grid.addWidget(QLabel("Shadow Color:"), 0, 0)
        shadow_grid.addWidget(self.lyric_shadow_color_btn, 0, 1)
        shadow_grid.addWidget(QLabel("Corner Radius:"), 0, 2)
        shadow_grid.addWidget(self.lyric_shadow_radius_spin, 0, 3)
        shadow_grid.setColumnStretch(1, 1)
        shadow_grid.setColumnStretch(3, 1)

        # LICENSE RESTRICTION
        self.lyric_shadow_group.setEnabled(self.is_licensed)
        _lyr_fx_layout.addWidget(self.lyric_shadow_group)
        _lyr_fx_layout.addStretch()

        # ── Connect live lyric preview signals (all dependencies now defined) ──
        self._update_lyr_preview = _update_lyr_preview  # expose for color picker callbacks
        self.font_combo.currentFontChanged.connect(_update_lyr_preview)
        self.font_size_spin.valueChanged.connect(_update_lyr_preview)
        self.font_style_combo.currentIndexChanged.connect(_update_lyr_preview)
        self.h_align_combo.currentIndexChanged.connect(_update_lyr_preview)
        self.lyric_mode_combo.currentTextChanged.connect(lambda _: _update_lyr_preview())
        self.outline_group.toggled.connect(lambda _: _update_lyr_preview())
        self.outline_thick_spin.valueChanged.connect(lambda _: _update_lyr_preview())
        self.outline_base_combo.currentIndexChanged.connect(lambda _: _update_lyr_preview())
        self.outline_hi_combo.currentIndexChanged.connect(lambda _: _update_lyr_preview())
        self.random_highlight_check.toggled.connect(lambda _: _update_lyr_preview())

        def _on_random_base_toggled(checked):
            if checked:
                self._preview_random_base(reroll=True)
            self.base_color_btn.setEnabled(not checked)
            _update_lyr_preview()
        self.random_base_check.toggled.connect(_on_random_base_toggled)
        self.random_outline_darker_check.toggled.connect(lambda _: _update_lyr_preview())
        self.random_base_check.toggled.connect(_sync_random_outline_enabled)
        self.random_highlight_check.toggled.connect(_sync_random_outline_enabled)
        _sync_random_outline_enabled()
        # Trigger initial render
        _update_lyr_preview()

        # Countdown Group → Countdown sub-tab
        _cd_layout = QVBoxLayout(self._cd_content)
        self.countdown_group = QGroupBox("Countdown")
        _cd_grp_vbox = QVBoxLayout(self.countdown_group)
        _cd_grp_vbox.setContentsMargins(6, 10, 6, 6)
        _cd_grp_vbox.setSpacing(6)

        # ── Countdown Preview Panel ──────────────────────────────────
        self._cd_preview_panel = QFrame()
        self._cd_preview_panel.setObjectName("CdPrevPanel")
        self._cd_preview_panel.setFixedHeight(120)
        self._cd_preview_panel.setStyleSheet(
            "QFrame#CdPrevPanel { background: #4caf50; border: 2px solid #388e3c; border-radius: 4px; }")

        self._cd_preview_inner = QHBoxLayout(self._cd_preview_panel)
        self._cd_preview_inner.setContentsMargins(14, 10, 14, 10)
        self._cd_preview_inner.setSpacing(14)

        # Text preview labels (kept hidden — text mode has no visual preview)
        self._cd_text_labels = []
        for num in ["4", "3", "2", "1", "0"]:
            lbl = QLabel(num)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setStyleSheet(
                "color: white; font-size: 36px; font-weight: bold; background: transparent;")
            lbl.setMinimumWidth(50)
            self._cd_text_labels.append(lbl)
            self._cd_preview_inner.addWidget(lbl)

        # Individual image placeholders (shown for Sprites Individual — one at a time)
        self._cd_indiv_frames = []
        self._cd_indiv_labels = []
        _indiv_digit_order = ["4", "3", "2", "1", "Go (optional)"]
        _indiv_display_names = ["4", "3", "2", "1", "0"]
        for i, (key, display) in enumerate(zip(_indiv_digit_order, _indiv_display_names)):
            frame = QFrame()
            frame.setFixedSize(100, 100)
            frame.setStyleSheet("QFrame { background: transparent; border: none; }")
            frame_layout = QVBoxLayout(frame)
            frame_layout.setContentsMargins(0, 0, 0, 0)
            frame_layout.setAlignment(Qt.AlignCenter)
            img_lbl = QLabel()
            img_lbl.setAlignment(Qt.AlignCenter)
            img_lbl.setScaledContents(False)
            img_lbl.setText(display)
            img_lbl.setStyleSheet(
                "color: #ffeb3b; font-size: 56px; font-weight: bold;"
                " background: transparent; border: none;")
            frame_layout.addWidget(img_lbl)
            self._cd_indiv_frames.append(frame)
            self._cd_indiv_labels.append((key, img_lbl))
            self._cd_preview_inner.addWidget(frame)

        # Stacked preview: horizontal strip "0 1 2 3 4"
        self._cd_stacked_frame = QFrame()
        self._cd_stacked_frame.setStyleSheet("QFrame { background: transparent; }")
        stacked_layout = QHBoxLayout(self._cd_stacked_frame)
        stacked_layout.setContentsMargins(12, 6, 12, 6)
        stacked_layout.setSpacing(14)
        _stacked_order = ["Go (optional)", "1", "2", "3", "4"]
        _stacked_display = ["0", "1", "2", "3", "4"]
        self._cd_stacked_labels = []
        for key, display in zip(_stacked_order, _stacked_display):
            lbl = QLabel(display)
            lbl.setFixedSize(86, 86)
            lbl.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
            lbl.setStyleSheet(
                "color: white; font-size: 36px; font-weight: bold; background: transparent;")
            stacked_layout.addWidget(lbl)
            self._cd_stacked_labels.append((key, display, lbl))
        self._cd_preview_inner.addWidget(self._cd_stacked_frame)

        _cd_grp_vbox.addWidget(self._cd_preview_panel)

        # ── Countdown Form (below preview) ───────────────────────────
        _cd_form_widget = QWidget()
        countdown_form = QFormLayout(_cd_form_widget)
        countdown_form.setContentsMargins(0, 0, 0, 0)
        countdown_form.setVerticalSpacing(4)
        _cd_grp_vbox.addWidget(_cd_form_widget)

        self.countdown_type_combo = QComboBox()
        self.countdown_type_combo.addItems(["Default (Color Text)", "Sprites (Individual Images)", "Sprites (Stacked)"])
        self.countdown_type_combo.setCurrentText(self.current_settings.get('countdown_type', 'Default (Color Text)'))
        self.countdown_type_combo.currentIndexChanged.connect(self.on_countdown_type_changed)
        countdown_form.addRow("Type:", self.countdown_type_combo)
        self.text_size_widgets = []
        text_size_label = QLabel("Text Size (of Lyric):")
        self.countdown_size_spin = QSpinBox()
        self.countdown_size_spin.setRange(50, 150)
        self.countdown_size_spin.setValue(int(self.current_settings.get('countdown_size_percent', 80)))
        self.countdown_size_spin.setSuffix(" %")
        self.text_size_widgets.extend([text_size_label, self.countdown_size_spin])
        countdown_form.addRow(text_size_label, self.countdown_size_spin)
        self.image_size_widgets = []
        image_size_label = QLabel("Image Height:")
        self.image_size_spin = QSpinBox()
        self.image_size_spin.setRange(20, 300)
        self.image_size_spin.setValue(int(self.current_settings.get('countdown_image_size_px', 60)))
        self.image_size_spin.setSuffix(" px")
        self.image_size_widgets.extend([image_size_label, self.image_size_spin])
        countdown_form.addRow(image_size_label, self.image_size_spin)
        self.sprite_widgets = []
        self.sprite_path_edits = {}
        self.sprite_inline_previews = {}
        for state in ["4", "3", "2", "1", "Go (optional)"]:
            label_text = f"Image for '{state}':"
            settings_key = f'countdown_sprite_{state.lower().replace(" (optional)", "")}'
            path_edit = QLineEdit(self.current_settings.get(settings_key, ''))
            browse_btn = QPushButton("Browse...")
            browse_btn.clicked.connect(lambda _, s=state: self.pick_sprite_file(s))
            # Inline thumbnail preview label (50×50)
            thumb_lbl = QLabel()
            thumb_lbl.setFixedSize(52, 52)
            thumb_lbl.setAlignment(Qt.AlignCenter)
            thumb_lbl.setStyleSheet(
                "border: 1px solid #999; border-radius: 2px; background: #222; color: #888; font-size: 9px;")
            thumb_lbl.setText("No\nImage")
            self.sprite_inline_previews[state] = thumb_lbl
            row_layout = QHBoxLayout()
            row_layout.addWidget(thumb_lbl)
            row_layout.addWidget(path_edit)
            row_layout.addWidget(browse_btn)
            row_label = QLabel(label_text)
            countdown_form.addRow(row_label, row_layout)
            self.sprite_widgets.append((row_label, row_layout, path_edit, browse_btn, thumb_lbl))
            self.sprite_path_edits[state] = path_edit
        self.stacked_widgets = []
        stacked_spacing_label = QLabel("Sprite Spacing:")
        self.stacked_spacing_spin = QSpinBox()
        self.stacked_spacing_spin.setRange(0, 50)
        self.stacked_spacing_spin.setValue(int(self.current_settings.get('countdown_stacked_spacing', 10)))
        self.stacked_spacing_spin.setSuffix(" px")
        self.stacked_widgets.extend([stacked_spacing_label, self.stacked_spacing_spin])
        countdown_form.addRow(stacked_spacing_label, self.stacked_spacing_spin)

        # Connect countdown type to both visibility and preview
        self.countdown_type_combo.currentIndexChanged.connect(self._update_cd_preview)
        # Refresh thumbnail previews when sprite paths change
        for state, path_edit in self.sprite_path_edits.items():
            path_edit.textChanged.connect(self._refresh_cd_indiv_images)

        # ── Countdown preview animation timer ───────────────────────
        self._cd_anim_digit = 4   # current digit shown (4 → 3 → 2 → 1 → 0 → 4 ...)
        self._cd_anim_timer = QTimer(self)
        self._cd_anim_timer.setInterval(800)
        self._cd_anim_timer.timeout.connect(self._step_cd_anim)

        self._update_cd_preview()
        
        # LICENSE RESTRICTION
        self.countdown_group.setEnabled(self.is_licensed)
        _cd_layout.addWidget(self.countdown_group)
        _cd_layout.addStretch()

        # Finalise the merged Layout, Font & Colors sub-tab (col1: layout/font, col2: colors/effects)
        col1_layout.addStretch()
        col2_layout.addStretch()
        _lyr_columns_row = QHBoxLayout()
        _lyr_columns_row.addLayout(col1_layout, 1)
        _lyr_columns_row.addLayout(col2_layout, 1)
        lyrics_layout.addLayout(_lyr_columns_row)

        # ==========================================================
        # Populate Animation Sub-Tab (Lyrics > Animation)
        # Lyric Line Transition option + preview at bottom
        # ==========================================================
        _anim_layout = QVBoxLayout(self._anim_content)

        # ── Live animation preview ────────────────────────────────────
        anim_preview_lbl = QLabel("Live Preview — plays the actual transition effect:")
        anim_preview_lbl.setStyleSheet("font-weight: bold; color: #aaaaaa; font-size: 11px;")
        _anim_layout.addWidget(anim_preview_lbl)

        # Outer frame so the dark canvas has a visible border inside the dialog
        anim_preview_frame = QFrame()
        anim_preview_frame.setMinimumHeight(160)   # enough for 2-line; auto-expands for 4-line
        anim_preview_frame.setStyleSheet(
            "QFrame { background: #111; border: 1px solid #444; border-radius: 6px; }"
        )
        _apf_layout = QVBoxLayout(anim_preview_frame)
        _apf_layout.setContentsMargins(4, 4, 4, 4)

        self._anim_prev_widget = LyricAnimPreviewWidget()
        # Seed with the current lyric colors
        self._anim_prev_widget.set_colors(
            self.current_base_color,
            self.current_highlight_color,
        )
        # Build a font from the actual configured lyric settings
        _prev_font_family = self.current_settings.get('font_family') or get_default_ui_font_family()
        _prev_font_size   = int(self.current_settings.get('font_size', 48))
        _prev_font_style  = self.current_settings.get('font_style', 'Bold')
        _prev_font = QFont(_prev_font_family, _prev_font_size)
        _prev_font.setBold('Bold' in _prev_font_style)
        _prev_font.setItalic('Italic' in _prev_font_style)
        self._anim_prev_widget.set_font(_prev_font)
        # Sync line mode (2-line vs 4-line)
        _is_4lines = (self.current_settings.get('lyric_display_mode', 'Default') == '4 Lines')
        self._anim_prev_widget.set_line_mode(_is_4lines)
        # Sync outline settings
        _oc_map = {
            "Black": QColor("#000000"), "White": QColor("#ffffff"),
            "Dark Gray": QColor("#333333"), "Light Gray": QColor("#bbbbbb")
        }
        _outline_on  = bool(self.current_settings.get('outline_enabled', True))
        _outline_w   = int(self.current_settings.get('outline_thickness', 2))
        _base_oc_name = self.current_settings.get('outline_base_color', '#000000')
        _hl_oc_name   = self.current_settings.get('outline_highlight_color', '#ffffff')
        _base_oc = QColor(_base_oc_name) if isinstance(_base_oc_name, str) else _oc_map.get(_base_oc_name, QColor('#000000'))
        _hl_oc   = QColor(_hl_oc_name)   if isinstance(_hl_oc_name,   str) else _oc_map.get(_hl_oc_name,   QColor('#ffffff'))
        self._anim_prev_widget.set_outline(_outline_on, _outline_w, _base_oc, _hl_oc)
        _apf_layout.addWidget(self._anim_prev_widget)

        # Lyric Transition Group
        anim_group = QGroupBox("Lyric Line Transition")
        anim_form = QFormLayout(anim_group)

        self.lyric_transition_combo = QComboBox()
        self.lyric_transition_combo.addItems([
            "Off", "Fade In", "Crossfade", "Slide Up", "Push Up", "Wipe",
            "Left Right Slide", "Flip", "Squeeze", "Pop Bounce", "CRT TV", "Cut", "Random"
        ])
        self.lyric_transition_combo.setCurrentText(self.current_settings.get('lyric_transition_mode', 'Off'))
        self.lyric_transition_combo.setToolTip(
            "Off: Lyrics appear instantly.\n"
            "Fade In: New lyrics fade in smoothly.\n"
            "Crossfade: Old lyrics fade out as new ones fade in.\n"
            "Slide Up: New lyrics slide upward into position.\n"
            "Push Up: New lyrics push in from below with a quick snap.\n"
            "Wipe: New lyrics are revealed like a curtain pull, direction randomized "
            "(left-right, right-left, top-bottom, or bottom-top) each time.\n"
            "Left Right Slide: Lyrics alternate sliding in from left and right.\n"
            "Flip: Old lyrics cut out instantly; new lyrics flip up vertically into place.\n"
            "Squeeze: Old lyrics cut out instantly; new lyrics expand from a thin horizontal line.\n"
            "Pop Bounce: New lyrics spring in with an overshoot bounce.\n"
            "CRT TV: New lyrics scan in horizontally like a CRT power-on.\n"
            "Cut: New lyrics appear instantly, no animation — a hard cut.\n"
            "Random: Picks a different transition effect each time lyrics change."
        )
        anim_form.addRow("Line Transition:", self.lyric_transition_combo)

        # Wire combo → live preview (no static text fallback needed)
        self.lyric_transition_combo.currentTextChanged.connect(
            self._anim_prev_widget.set_mode
        )
        self._anim_prev_widget.set_mode(self.lyric_transition_combo.currentText())

        # ── Keep animation preview in sync with the other Lyrics settings ──
        def _sync_anim_preview():
            if not hasattr(self, '_anim_prev_widget'):
                return
            fnt = self.font_combo.currentFont()
            style_map = {"Bold": (True, False), "Italic": (False, True),
                         "Bold Italic": (True, True), "Normal": (False, False)}
            bold, italic = style_map.get(self.font_style_combo.currentText(), (False, False))
            fnt.setBold(bold)
            fnt.setItalic(italic)
            fnt.setPointSize(max(8, self.font_size_spin.value()))
            self._anim_prev_widget.set_font(fnt)

            is_4lines = (self.lyric_mode_combo.currentText() == '4 Lines')
            self._anim_prev_widget.set_line_mode(is_4lines)

            if self.outline_group.isChecked():
                ow  = self.outline_thick_spin.value()
                boc, hoc = self._resolve_outline_colors()
            else:
                boc = hoc = None

            _rand_base = self.random_base_check.isChecked()
            _rand_hl   = self.random_highlight_check.isChecked()
            if _rand_hl:
                import random as _r
                hl = QColor.fromHsv(_r.randint(0, 359), 220, 255)
            else:
                hl = self.current_highlight_color
            base = self._preview_random_base() if _rand_base else self.current_base_color

            if boc is not None:
                boc, hoc = self._darken_random_outlines(boc, hoc, base, hl, _rand_base, _rand_hl)
                self._anim_prev_widget.set_outline(True, ow, boc, hoc)
            else:
                self._anim_prev_widget.set_outline(False, 0, QColor('#000000'), QColor('#ffffff'))
            self._anim_prev_widget.set_colors(base, hl)

        self._sync_anim_preview = _sync_anim_preview

        self.font_combo.currentFontChanged.connect(lambda _: _sync_anim_preview())
        self.font_size_spin.valueChanged.connect(lambda _: _sync_anim_preview())
        self.font_style_combo.currentIndexChanged.connect(lambda _: _sync_anim_preview())
        self.lyric_mode_combo.currentTextChanged.connect(lambda _: _sync_anim_preview())
        self.outline_group.toggled.connect(lambda _: _sync_anim_preview())
        self.outline_thick_spin.valueChanged.connect(lambda _: _sync_anim_preview())
        self.outline_base_combo.currentIndexChanged.connect(lambda _: _sync_anim_preview())
        self.outline_hi_combo.currentIndexChanged.connect(lambda _: _sync_anim_preview())
        self.random_highlight_check.toggled.connect(lambda _: _sync_anim_preview())
        self.random_base_check.toggled.connect(lambda _: _sync_anim_preview())
        self.random_outline_darker_check.toggled.connect(lambda _: _sync_anim_preview())
        _sync_anim_preview()

        _anim_layout.addWidget(anim_group)
        _anim_layout.addStretch()
        _anim_layout.addWidget(anim_preview_frame)

        # ==========================================================
        # Populate Chords Sub-Tab (Lyrics > Chords)
        # ==========================================================
        _chord_layout = QVBoxLayout(self._chord_content)

        chord_enable_group = QGroupBox("Chord Display")
        chord_enable_form = QFormLayout(chord_enable_group)

        self.chord_enable_check = QCheckBox("Enable chord display during playback")
        self.chord_enable_check.setChecked(bool(self.current_settings.get('chord_display_enabled', False)))
        chord_enable_form.addRow(self.chord_enable_check)

        chord_enable_form.addRow(QLabel(
            "Shows the current chord at the bottom of the reservation queue while a MIDI song\n"
            "is playing. This is the master switch for the feature — turn it on first, then use\n"
            "\"Smart Chords\" below to control what happens for songs that don't have their own\n"
            "authored chord track."
        ))

        _chord_layout.addWidget(chord_enable_group)

        smart_chords_group = QGroupBox("Smart Chords (Auto-Detect) — Beta")
        smart_chords_form = QFormLayout(smart_chords_group)

        self.smart_chords_enable_check = QCheckBox("Enable Smart Chords for songs without a chord track")
        self.smart_chords_enable_check.setChecked(bool(self.current_settings.get('smart_chords_enabled', False)))
        smart_chords_form.addRow(self.smart_chords_enable_check)

        smart_chords_form.addRow(QLabel(
            "Some MIDI files already have their own authored chord names built in (e.g. a\n"
            "\"CHORD NAME\" track) — those are always shown exactly as written and are not\n"
            "affected by this setting.\n\n"
            "For songs that DON'T have an authored chord track, Smart Chords analyzes the\n"
            "notes being played in real-time and guesses the chord instead. Since this is a\n"
            "guess, results may occasionally be inaccurate — that's why it's a separate,\n"
            "optional switch. Leave this off if you only want exact, authored chord names."
        ))

        _chord_layout.addWidget(smart_chords_group)

        chord_size_group = QGroupBox("Chord Text Size")
        chord_size_form = QFormLayout(chord_size_group)

        self.chord_font_size_spin = QSpinBox()
        self.chord_font_size_spin.setRange(12, 120)
        self.chord_font_size_spin.setSuffix(" pt")
        self.chord_font_size_spin.setValue(int(self.current_settings.get('chord_font_size', 36)))
        chord_size_form.addRow("Font size:", self.chord_font_size_spin)

        chord_size_note = QLabel(
            "The chord name (e.g. Am7, C, G7sus4) is centred inside a frosted-glass\n"
            "rectangle placed below the reservation-queue overlay.  The rectangle has\n"
            "a left and right edge fade and a super-thin tri-colour accent line on\n"
            "the top and bottom edges."
        )
        chord_size_note.setStyleSheet("color: gray; font-style: italic;")
        chord_size_form.addRow(chord_size_note)

        _chord_layout.addWidget(chord_size_group)
        _chord_layout.addStretch()

        # ==========================================================
        # Populate Song Menu Sub-Tab (Display > Song Menu)
        # Song Menu font, Search font + menu key shortcuts
        # ==========================================================
        _songmenu_layout = QVBoxLayout(self._songmenu_content)

        # Song Menu Font
        menu_font_group = QGroupBox("Song Menu Window Font")
        menu_font_form = QFormLayout(menu_font_group)

        self.menu_font_combo = QFontComboBox()
        self.menu_font_combo.setCurrentFont(self.menu_font)
        menu_font_form.addRow("Font:", self.menu_font_combo)

        self.menu_font_size_spin = QSpinBox()
        self.menu_font_size_spin.setRange(6, 72)

        point_size = self.menu_font.pointSize()
        if point_size <= 0:
            pixel_size = self.menu_font.pixelSize()
            point_size = max(6, int(pixel_size * 0.75))

        self.menu_font_size_spin.setValue(point_size)
        self.menu_font_size_spin.setSuffix(" pt")
        menu_font_form.addRow("Size:", self.menu_font_size_spin)

        _songmenu_layout.addWidget(menu_font_group)

        # Search Overlay Font Settings
        search_font_group = QGroupBox("Song Search Font (F1)")
        search_font_form = QFormLayout(search_font_group)

        current_search_fam = self.current_settings.get('search_list_font_family', 'Arial')
        self.search_font_combo = QFontComboBox()
        self.search_font_combo.setCurrentFont(QFont(current_search_fam))
        search_font_form.addRow("Font:", self.search_font_combo)

        self.search_font_size_spin = QSpinBox()
        self.search_font_size_spin.setRange(8, 72)
        self.search_font_size_spin.setValue(int(self.current_settings.get('search_list_font_size', 24)))
        self.search_font_size_spin.setSuffix(" pt")
        search_font_form.addRow("Size:", self.search_font_size_spin)

        _songmenu_layout.addWidget(search_font_group)

        # Song Menu key shortcuts reference
        menu_keys_group = QGroupBox("Song Menu / Search Controls")
        menu_keys_form = QFormLayout(menu_keys_group)
        menu_keys_form.addRow(QLabel("F1:"), QLabel("Open Song Search"))
        menu_keys_form.addRow(QLabel("F5"), QLabel("COUNTRY/LANGUAGE filter"))
        menu_keys_form.addRow(QLabel("F6"), QLabel("TITLE/ARTIST SORT"))
        menu_keys_form.addRow(QLabel("F8"), QLabel("PLAY selected song"))
        menu_keys_form.addRow(QLabel("F12:"), QLabel("Open Song List (Windowed)"))
        _songmenu_layout.addWidget(menu_keys_group)
        _songmenu_layout.addStretch()

        # Populate Metadata Tab (Using self.metadata_content)
        self.setup_metadata_tab()

        # Populate Scoring System Sub-Tab (Scoring > Scoring System)
        # setup_score_tab() now writes to score_content = _scoring_sys_content
        self.setup_score_tab()

        # Populate Scoring Customizations Sub-Tab (Scoring > Customizations)
        self._setup_scoring_customizations_tab()

        # Populate Score Mode Sub-Tab (Scoring > Score Mode)
        self._setup_score_mode_tab()

        # Populate Ranking Screen Sub-Tab (Scoring > Ranking Screen)
        self._setup_ranking_screen_tab()

        # Populate New Song Screen Tab (Using self.newsong_content)
        self.setup_newsong_tab()

        # Populate Marquee Tab (Using self.marquee_content)
        self.setup_marquee_tab()

        # Populate Background Tab (Using self.background_content)
        bg_layout = QVBoxLayout(self.background_content)

        bg_display_group = QGroupBox("Display Mode")
        bg_display_form = QFormLayout(bg_display_group)
        self.bg_display_mode_combo = QComboBox()
        self.bg_display_mode_combo.addItems(["Fill", "Fit", "Stretched"])
        self.bg_display_mode_combo.setCurrentText(self.bg_display_mode)
        bg_display_form.addRow("Image/Video Mode:", self.bg_display_mode_combo)
        bg_display_form.addRow(QLabel("Fill: Zooms to fill screen (crops edges)\nFit: Shows full image (adds black bars)\nStretched: Ignores aspect ratio"))
        bg_layout.addWidget(bg_display_group)

        # === Video Resolution Setting ===
        bg_res_group = QGroupBox("Video Resolution")
        bg_res_layout = QFormLayout(bg_res_group)
        self.resolution_combo = QComboBox()
        # The user specifically asked for: Original, 1080p, 720p, 480p
        self.resolution_combo.addItems(["Original", "1080p", "720p", "480p"])
        self.resolution_combo.setCurrentText(self.current_settings.get('video_resolution', '720p'))
        bg_res_layout.addRow("Max Resolution:", self.resolution_combo)
        bg_res_layout.addRow(QLabel("Scales down large videos to improve performance.\n'Original' disables scaling."))
        bg_layout.addWidget(bg_res_group)

        bg_type_form = QFormLayout()
        self.bg_type_combo = QComboBox()
        self.bg_type_combo.addItems(["Solid Color", "Background Image", "Background Video (Mixed)", "Background Video (By Folders)", "Camera"])
        self.bg_type_combo.setCurrentText(self.current_settings.get('bg_type', 'Solid Color'))

        # Video options need *some* decoder: VLC, or the OpenCV fallback.
        from megaoke.media.capabilities import video_available

        if not video_available():
               self.bg_type_combo.model().item(2).setEnabled(False)
               self.bg_type_combo.model().item(3).setEnabled(False)
        if not _HAVE_CV2_DIALOGS:
               # Disable Camera option when OpenCV is not installed
               self.bg_type_combo.model().item(4).setEnabled(False)

        bg_type_form.addRow("Background Type:", self.bg_type_combo)
        self.bg_color_btn = QPushButton()
        self.bg_color_btn.clicked.connect(self.pick_bg_color)
        self.update_color_button(self.bg_color_btn, self.current_bg_color)
        bg_type_form.addRow("Solid BG Color:", self.bg_color_btn)
        bg_layout.addLayout(bg_type_form)

        self.bg_image_group = QGroupBox("Background Image")
        bg_vlayout = QVBoxLayout(self.bg_image_group)
        self.bg_list = QListWidget()
        for p in self.current_settings.get('background_images', []) or []:
            self.bg_list.addItem(p)
        btn_row = QHBoxLayout()
        self.bg_add_btn = QPushButton("Add...")
        self.bg_add_btn.clicked.connect(self.add_background_images)
        self.bg_remove_btn = QPushButton("Remove Selected")
        self.bg_remove_btn.clicked.connect(self.remove_selected_backgrounds)
        self.bg_clear_btn = QPushButton("Clear All")
        self.bg_clear_btn.clicked.connect(lambda: self.bg_list.clear())
        btn_row.addWidget(self.bg_add_btn)
        btn_row.addWidget(self.bg_remove_btn)
        btn_row.addWidget(self.bg_clear_btn)
        slideshow_row = QHBoxLayout()
        self.bg_slideshow_checkbox = QCheckBox("Slideshow")
        self.bg_slideshow_checkbox.setChecked(bool(self.current_settings.get('bg_slideshow', False)))
        self.bg_slideshow_interval_spin = QSpinBox()
        self.bg_slideshow_interval_spin.setRange(1, 3600)
        self.bg_slideshow_interval_spin.setValue(int(self.current_settings.get('bg_slideshow_interval', 5)))
        self.bg_slideshow_interval_spin.setSuffix(" s")
        slideshow_row.addWidget(self.bg_slideshow_checkbox)
        slideshow_row.addWidget(QLabel("Interval:"))
        slideshow_row.addWidget(self.bg_slideshow_interval_spin)
        bg_vlayout.addWidget(self.bg_list)
        bg_vlayout.addLayout(btn_row)
        bg_vlayout.addLayout(slideshow_row)
        bg_layout.addWidget(self.bg_image_group)

        self.bg_video_group = QGroupBox("Background Video")
        bg_vid_layout = QVBoxLayout(self.bg_video_group)
        self.bg_video_list = QListWidget()
        for p in self.current_settings.get('background_videos', []) or []:
            self.bg_video_list.addItem(p)
        vid_btn_row = QHBoxLayout()
        self.bg_video_add_btn = QPushButton("Add...")
        self.bg_video_add_btn.clicked.connect(self.add_background_videos)
        self.bg_video_remove_btn = QPushButton("Remove Selected")
        self.bg_video_remove_btn.clicked.connect(self.remove_selected_videos)
        self.bg_video_clear_btn = QPushButton("Clear All")
        self.bg_video_clear_btn.clicked.connect(lambda: self.bg_video_list.clear())
        vid_btn_row.addWidget(self.bg_video_add_btn)
        vid_btn_row.addWidget(self.bg_video_remove_btn)
        vid_btn_row.addWidget(self.bg_video_clear_btn)
        self.bg_video_random_check = QCheckBox("Play videos in random order")
        self.bg_video_random_check.setChecked(bool(self.current_settings.get('bg_video_random', True)))

        self.bg_video_continuous_check = QCheckBox("Change video on Play/Next/Stop")
        self.bg_video_continuous_check.setChecked(self.bg_video_continuous_play)
        # New: Loop checkbox to control whether videos loop continuously
        self.bg_video_loop_check = QCheckBox("Loop videos (play continuously)")
        self.bg_video_loop_check.setChecked(bool(self.current_settings.get('bg_video_loop', True)))

        bg_vid_layout.addWidget(self.bg_video_list)
        bg_vid_layout.addLayout(vid_btn_row)
        bg_vid_layout.addWidget(self.bg_video_random_check)
        bg_vid_layout.addWidget(self.bg_video_continuous_check)
        bg_vid_layout.addWidget(self.bg_video_loop_check)
        bg_vid_layout.addWidget(QLabel("Videos play continuously in a loop."))
        bg_layout.addWidget(self.bg_video_group)

        # === Background Video Folders ===
        self.bg_video_folder_group = QGroupBox("Background Video Folders")
        bg_vid_folder_layout = QVBoxLayout(self.bg_video_folder_group)
        self.bg_video_folder_list = QListWidget()
        for p in self.current_settings.get('background_video_folders', []) or []:
            self.bg_video_folder_list.addItem(p)
        folder_btn_row = QHBoxLayout()
        self.bg_video_folder_add_btn = QPushButton("Add Folder...")
        self.bg_video_folder_add_btn.clicked.connect(self.add_background_video_folders)
        self.bg_video_folder_remove_btn = QPushButton("Remove Selected")
        self.bg_video_folder_remove_btn.clicked.connect(self.remove_selected_video_folders)
        self.bg_video_folder_clear_btn = QPushButton("Clear All")
        self.bg_video_folder_clear_btn.clicked.connect(lambda: self.bg_video_folder_list.clear())
        folder_btn_row.addWidget(self.bg_video_folder_add_btn)
        folder_btn_row.addWidget(self.bg_video_folder_remove_btn)
        folder_btn_row.addWidget(self.bg_video_folder_clear_btn)
        bg_vid_folder_layout.addWidget(self.bg_video_folder_list)
        bg_vid_folder_layout.addLayout(folder_btn_row)
        # Folder-specific options: Random and Continuous (map to same settings keys)
        self.bg_video_folder_random_check = QCheckBox("Play videos in random order (folders)")
        self.bg_video_folder_random_check.setChecked(bool(self.current_settings.get('bg_video_random', True)))
        self.bg_video_folder_continuous_check = QCheckBox("Change video on Play/Next/Stop (folders)")
        self.bg_video_folder_continuous_check.setChecked(bool(self.current_settings.get('bg_video_continuous_play', True)))
        self.bg_video_folder_loop_check = QCheckBox("Loop videos (play continuously) (folders)")
        self.bg_video_folder_loop_check.setChecked(bool(self.current_settings.get('bg_video_loop', True)))
        bg_vid_folder_layout.addWidget(self.bg_video_folder_random_check)
        bg_vid_folder_layout.addWidget(self.bg_video_folder_continuous_check)
        bg_vid_folder_layout.addWidget(self.bg_video_folder_loop_check)
        bg_vid_folder_layout.addWidget(QLabel("Folders will be scanned for playable videos."))
        bg_vid_folder_layout.addWidget(QLabel("Press F7 to cycle background modes."))

        # --- Content Safety Filter ---
        # By default, folders whose names contain words like "sexy", "adult",
        # "macho", "porn", or "bold" (case-insensitive) are hidden from the
        # F7 folder-cycle list and from the Auto (Mixed) video pool, for the
        # safety of users (e.g. shared/public venue setups). Checking this
        # box allows those folders to be shown again.
        self.bg_video_sexy_check = QCheckBox("Enable Sexy Background Video")
        self.bg_video_sexy_check.setChecked(bool(self.current_settings.get('enable_sexy_bgv', False)))
        self.bg_video_sexy_check.setToolTip(
            "When unchecked (default), Background Video folders whose names contain\n"
            "'sexy', 'adult', 'macho', 'porn', or 'bold' (any case) are hidden from\n"
            "the F7 folder-switch cycle and from Auto (Mixed) mode.\n"
            "Check this to allow those folders to be shown."
        )
        bg_vid_folder_layout.addWidget(self.bg_video_sexy_check)
        bg_vid_folder_layout.addWidget(QLabel(
            "Filters sexy background videos, enable this if you are 18+ above."
        ))
        bg_layout.addWidget(self.bg_video_folder_group)

        # === F7 BGV Toggle Exclusion ===
        # Lets the user remove Camera / Solid Color / Background Image from
        # the F7 cycle entirely (e.g. a venue that only ever wants to cycle
        # through video folders). These checkboxes only affect what F7
        # cycles through — the modes remain fully selectable from the
        # "Background Type" dropdown above.
        self.bgv_f7_exclusion_group = QGroupBox("BGV Toggle Exclusion (F7 only)")
        bgv_f7_layout = QVBoxLayout(self.bgv_f7_exclusion_group)
        bgv_f7_layout.addWidget(QLabel(
            "Choose which modes pressing F7 is allowed to cycle into.\n"
            "Unchecked modes stay selectable from \"Background Type\" above,\n"
            "but F7 will skip over them."
        ))
        self.bgv_f7_include_camera_check = QCheckBox("Camera")
        self.bgv_f7_include_camera_check.setChecked(bool(self.current_settings.get('bgv_f7_include_camera', True)))
        self.bgv_f7_include_solid_check = QCheckBox("Solid Color")
        self.bgv_f7_include_solid_check.setChecked(bool(self.current_settings.get('bgv_f7_include_solid_color', True)))
        self.bgv_f7_include_image_check = QCheckBox("Image")
        self.bgv_f7_include_image_check.setChecked(bool(self.current_settings.get('bgv_f7_include_image', True)))
        bgv_f7_layout.addWidget(self.bgv_f7_include_camera_check)
        bgv_f7_layout.addWidget(self.bgv_f7_include_solid_check)
        bgv_f7_layout.addWidget(self.bgv_f7_include_image_check)
        bg_layout.addWidget(self.bgv_f7_exclusion_group)

        # === Camera Background ===
        self.bg_camera_group = QGroupBox("Camera / Capture Device")
        bg_cam_layout = QFormLayout(self.bg_camera_group)

        # Device selector row (populated asynchronously)
        cam_device_row = QHBoxLayout()
        self.bg_camera_combo = QComboBox()
        self.bg_camera_combo.setMinimumWidth(220)
        self.bg_camera_combo.addItem("Scanning…", userData=-1)
        self.bg_camera_combo.setEnabled(False)
        cam_device_row.addWidget(self.bg_camera_combo)

        self.bg_camera_refresh_btn = QPushButton("🔄 Refresh")
        self.bg_camera_refresh_btn.setFixedWidth(90)
        self.bg_camera_refresh_btn.clicked.connect(self._refresh_camera_combo)
        cam_device_row.addWidget(self.bg_camera_refresh_btn)
        cam_device_row.addStretch()
        bg_cam_layout.addRow("Capture Device:", cam_device_row)

        # Resolution selector
        self.bg_camera_res_combo = QComboBox()
        self.bg_camera_res_combo.addItems(["Native", "360p", "480p", "720p", "1080p"])
        saved_res = self.current_settings.get('camera_resolution', 'Native')
        self.bg_camera_res_combo.setCurrentText(saved_res)
        bg_cam_layout.addRow("Resolution:", self.bg_camera_res_combo)
        bg_cam_layout.addRow(QLabel("'Native' uses the device default. Higher values may reduce FPS."))

        if not _HAVE_CV2_DIALOGS:
            warn = QLabel("⚠  OpenCV not installed. Run: pip install opencv-python")
            warn.setStyleSheet("color: orange;")
            bg_cam_layout.addRow(warn)

        bg_layout.addWidget(self.bg_camera_group)

        # Only scan for cameras if Camera BGV is the currently selected type.
        # Scanning unconditionally opens every camera index (0-5) via cv2.VideoCapture,
        # which lights up the camera LED even when the user has nothing to do with Camera BGV.
        self._camera_scanner = None
        if self.current_settings.get('bg_type', 'Solid Color') == 'Camera':
            self._start_camera_scan()
        else:
            # Populate with a placeholder so the combo is not permanently stuck on "Scanning…"
            self.bg_camera_combo.clear()
            saved_idx = int(self.current_settings.get('camera_device_index', 0))
            self.bg_camera_combo.addItem(f"Camera {saved_idx}", userData=saved_idx)
            self.bg_camera_combo.setEnabled(False)   # will be enabled if user switches to Camera

        bg_layout.addStretch()

        # Connect signal AFTER widgets are created to avoid AttributeError
        self.bg_type_combo.currentTextChanged.connect(self.update_bg_visibility)
        # Trigger a scan the first time the user actually selects "Camera" as the BGV type
        self.bg_type_combo.currentTextChanged.connect(self._on_bg_type_changed_for_camera)

        # Populate MIDI Controls Tab (Using self.midi_content)
        midi_tab_layout = QVBoxLayout(self.midi_content)

        midi_group = QGroupBox("MIDI Output")
        midi_form = QFormLayout(midi_group)

        # Primary Device — populated asynchronously to avoid blocking the UI thread
        self.midi_device_combo = QComboBox()
        self.midi_device_combo.addItem("Default")
        self.midi_device_combo.addItem("Loading MIDI devices…")
        self.midi_device_combo.setCurrentIndex(0)
        self.midi_device_combo.setEnabled(False)
        # --- PATCH 3: Primary combo + BASSMIDI settings button side by side ---
        _primary_row = QHBoxLayout()
        _primary_row.addWidget(self.midi_device_combo, 1)
        self.bassmidi_settings_btn = QPushButton("⚙ Soundfont (BASSMIDI)…")
        self.bassmidi_settings_btn.setToolTip("Open Soundfont (BASSMIDI) soundfont & audio settings")
        self.bassmidi_settings_btn.setVisible(False)
        self.bassmidi_settings_btn.clicked.connect(self._open_bassmidi_settings)
        _primary_row.addWidget(self.bassmidi_settings_btn)
        self._primary_device_label = QLabel("Primary Device (Ch 1-16):")
        midi_form.addRow(self._primary_device_label, _primary_row)

        # Wire combo change → show/hide button + auto dual-port
        self.midi_device_combo.currentTextChanged.connect(self._on_primary_midi_changed)

        # Dual Port Checkbox
        self.dual_port_check = QCheckBox("Enable Dual MIDI Ports (32-Channel Mode)")
        self.dual_port_check.setChecked(self.dual_midi_mode)
        self.dual_port_check.toggled.connect(self.toggle_dual_midi_ui)
        midi_form.addRow(self.dual_port_check)

        # Secondary Device (Hidden by default unless dual mode is on)
        self.midi_device_sec_combo = QComboBox()
        self.midi_device_sec_combo.addItem("Default")
        self.midi_device_sec_combo.addItem("Loading MIDI devices…")
        self.midi_device_sec_combo.setCurrentIndex(0)
        self.midi_device_sec_combo.setEnabled(False)
        self.sec_dev_label = QLabel("Secondary Device (Ch 17-32):")
        midi_form.addRow(self.sec_dev_label, self.midi_device_sec_combo)

        # ── Async MIDI device discovery ──────────────────────────────────────
        self._midi_worker = _MidiNamesWorker()
        self._midi_worker.names_ready.connect(self._on_midi_names_ready)
        self._midi_worker.start()

        midi_tab_layout.addWidget(midi_group)

        # Melody Channel
        melody_group = QGroupBox("Melody Channel Assignment (F2 Volume)")
        melody_form = QFormLayout(melody_group)
        self.melody_channel_combo = QComboBox()
        self.melody_channel_combo.addItems(["Channel 1", "Channel 4"])
        current_mel = int(self.current_settings.get('melody_channel', 0))
        self.melody_channel_combo.setCurrentIndex(1 if current_mel == 3 else 0)
        melody_form.addRow("Channel:", self.melody_channel_combo)
        midi_tab_layout.addWidget(melody_group)

        # Dynamic Mute/Lock Groups
        self.mute_group_box = QGroupBox("Channel Mute")
        self.mute_layout = QGridLayout(self.mute_group_box) # Changed to Grid
        self.mute_checkboxes = []
        midi_tab_layout.addWidget(self.mute_group_box)

        self.lock_group_box = QGroupBox("Transpose Lock (Drums)")
        self.lock_layout = QGridLayout(self.lock_group_box) # Changed to Grid
        self.lock_checkboxes = []
        midi_tab_layout.addWidget(self.lock_group_box)

        # Init UI State (Calls the helper to populate grid)
        self.refresh_channel_grid()
        self.toggle_dual_midi_ui(self.dual_midi_mode)

        # --- NEW: Chorus Mode Checkbox ---
        self.chorus_mode_check = QCheckBox("Chorus/Vocal Mode (MP3 + MIDI)")
        self.chorus_mode_check.setChecked(bool(self.current_settings.get('chorus_mode', False)))
        self.chorus_mode_check.setToolTip("Plays MIDI instruments simultaneously with MP3 audio.\nNote: Key Transpose and Tempo controls are disabled in this mode.")
        midi_form.addRow(self.chorus_mode_check)

        # --- MIDI Fade-out on Stop/Next ---
        self.midi_fadeout_check = QCheckBox("Enable fade-out effect on Stop / Next (Disable it if you are using hardware midi device/port)")
        self.midi_fadeout_check.setChecked(bool(self.current_settings.get('midi_fadeout_enabled', True)))
        self.midi_fadeout_check.setToolTip(
            "Smoothly fades MIDI volume to zero before stopping.\n"
            "Disable this if you use a hardware USB MIDI interface and\n"
            "the idle screen is delayed after pressing Stop or Next."
        )
        midi_form.addRow(self.midi_fadeout_check)

        midi_tab_layout.addStretch()
        # --- FIX: Main Layout assembly must be here in __init__, NOT in refresh_channel_grid ---

        # Bottom Layout (Buttons)
        self.button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)

        self.restore_btn = self.button_box.addButton("Restore Defaults", QDialogButtonBox.ResetRole)
        self.restore_btn.clicked.connect(self.restore_defaults)
        # self.activate_btn = self.button_box.addButton("Activate License", QDialogButtonBox.ResetRole)
        # self.activate_btn.clicked.connect(self.open_activation)
        self.about_btn = self.button_box.addButton("About MegaOke", QDialogButtonBox.ResetRole)
        self.about_btn.clicked.connect(self.show_about_dialog)
        self.changelogs_btn = self.button_box.addButton("Changelogs", QDialogButtonBox.ResetRole)
        self.changelogs_btn.clicked.connect(self.show_changelog_dialog)

        # Add widgets to Main Layout (which is defined earlier in __init__)
        main_layout.addWidget(self.tab_widget)
        main_layout.addWidget(self.button_box)

        self.setLayout(main_layout)
        # Flush the Qt event queue so the OS/compositor paints the window shell
        # before the final (cheap) setup calls run.  This eliminates the
        # apparent freeze between the user clicking "Settings" and the window
        # appearing on screen.
        QApplication.processEvents()
        self.on_countdown_type_changed()
        self.update_bg_visibility()


# --- SettingsDialog Methods ---

    def pick_user_content_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Select User Content Folder", self.user_content_edit.text())
        if path:
            self.user_content_edit.setText(path)

    def toggle_dual_midi_ui(self, checked):
        # When BASSMIDI Port 0 is selected the secondary is auto-set to Port 1 —
        # don't let the checkbox collapse the grid back to 16 channels.
        is_bm = (self.midi_device_combo.currentText() == "Soundfont (BASSMIDI) Port 0")
        if not is_bm:
            self.midi_device_sec_combo.setVisible(checked)
            self.sec_dev_label.setVisible(checked)
            self.dual_midi_mode = checked
            self.refresh_channel_grid()

    def _on_midi_names_ready(self, names: list):
        """Called from _MidiNamesWorker when MIDI device names are available."""
        saved_primary = self.current_settings.get('midi_device', 'Default')
        saved_secondary = self.current_settings.get('midi_device_2', 'Default')

        # Block signals on both the primary combo AND the dual-port checkbox while
        # populating so neither currentTextChanged nor toggled fires mid-setup and
        # clobbers dual_midi_mode (already correctly loaded from saved settings).
        self.midi_device_combo.blockSignals(True)
        self.dual_port_check.blockSignals(True)
        for combo, saved in (
            (self.midi_device_combo, saved_primary),
            (self.midi_device_sec_combo, saved_secondary),
        ):
            combo.clear()
            combo.addItem("Default")
            for n in names:
                combo.addItem(n)
            idx = combo.findText(saved)
            combo.setCurrentIndex(idx if idx >= 0 else 0)
            combo.setEnabled(True)
        self.midi_device_combo.blockSignals(False)
        self.dual_port_check.blockSignals(False)

        # Fire once, cleanly, after both combos are fully populated.
        self._on_primary_midi_changed(self.midi_device_combo.currentText())

    def _on_primary_midi_changed(self, text):
        """Show BASSMIDI settings button and auto-configure Port 1 as secondary
        when BASSMIDI Port 0 is selected as the primary device.
        BASSMIDI now uses two independent 16-channel streams — one per port —
        which maps naturally onto the standard dual-port model."""
        is_bm = (text == "Soundfont (BASSMIDI) Port 0")
        self.bassmidi_settings_btn.setVisible(is_bm)
        if is_bm:
            # BASSMIDI dual-stream: primary = Port 0, secondary = Port 1.
            # Show and lock the secondary combo to "BASSMIDI Port 1".
            self._primary_device_label.setText("Primary Device (Ch 1-16):")
            self.dual_port_check.setChecked(True)
            self.dual_port_check.setVisible(False)   # managed automatically
            self.midi_device_sec_combo.setVisible(True)
            self.sec_dev_label.setVisible(True)
            # Auto-select Port 1 in the secondary combo
            idx = self.midi_device_sec_combo.findText("Soundfont (BASSMIDI) Port 1")
            if idx >= 0:
                self.midi_device_sec_combo.setCurrentIndex(idx)
            self.midi_device_sec_combo.setEnabled(False)  # locked to Port 1
            self.dual_midi_mode = True
            self.refresh_channel_grid()
        else:
            # Regular MIDI device — restore standard dual-port controls.
            # dual_midi_mode (loaded from saved settings) is the source of truth.
            # Block the checkbox signal while syncing it so toggle_dual_midi_ui
            # cannot fire and overwrite dual_midi_mode with a stale value.
            self._primary_device_label.setText("Primary Device (Ch 1-16):")
            self.dual_port_check.setVisible(True)
            self.midi_device_sec_combo.setEnabled(True)
            self.dual_port_check.blockSignals(True)
            self.dual_port_check.setChecked(self.dual_midi_mode)
            self.dual_port_check.blockSignals(False)
            self.sec_dev_label.setVisible(self.dual_midi_mode)
            self.midi_device_sec_combo.setVisible(self.dual_midi_mode)
            self.refresh_channel_grid()

    def _open_bassmidi_settings(self):
        """Open the standalone BASSMIDI settings dialog."""
        try:
            from megaoke.media.bassmidi import BassMidiSettingsDialog, bassmidi_driver
            dlg = BassMidiSettingsDialog(self, bassmidi_driver)
            dlg.exec_()
        except Exception as e:
            QMessageBox.warning(self, "Soundfont (BASSMIDI)",
                f"Could not open Soundfont (BASSMIDI) settings:\n{e}\n\n"
                "Make sure BASS.dll and BASSMIDI.dll are in the app folder.")

    def refresh_channel_grid(self):
        # Clear existing
        for cb in self.mute_checkboxes: cb.deleteLater()
        for cb in self.lock_checkboxes: cb.deleteLater()
        self.mute_checkboxes.clear()
        self.lock_checkboxes.clear()

        count = 32 if self.dual_midi_mode else 16

        # Create Checkboxes
        for i in range(count):
            # Mute
            cb_m = QCheckBox(str(i+1))
            # Safe access: use False if index out of bounds (just in case)
            is_muted = self.channel_mute_states[i] if i < len(self.channel_mute_states) else False
            cb_m.setChecked(is_muted)

            row = 0 if i < 16 else 1
            col = i if i < 16 else i - 16
            self.mute_layout.addWidget(cb_m, row, col)
            self.mute_checkboxes.append(cb_m)

            # Lock
            cb_l = QCheckBox(str(i+1))
            is_locked = self.channel_lock_states[i] if i < len(self.channel_lock_states) else False
            cb_l.setChecked(is_locked)

            self.lock_layout.addWidget(cb_l, row, col)
            self.lock_checkboxes.append(cb_l)

    # ── Palette Color Picker Helper ────────────────────────────────────────
    def _make_palette_row(self, label_text, attr_name, swatches, parent_form):
        """
        Creates a labeled row with a row of clickable color swatches plus an
        advanced '...' button that opens QColorDialog for any arbitrary color.
        Clicking a swatch sets self.<attr_name> = QColor(hex) and highlights the active one.
        Returns the container widget (also stored as self.<attr_name>_palette).
        """
        container = QWidget()
        h = QHBoxLayout(container)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)

        swatch_btns = []

        def _clear_highlights():
            for sb in swatch_btns:
                sb.setStyleSheet(sb._base_style)

        def _on_swatch_clicked(hex_color, btn_ref):
            new_color = QColor(hex_color)
            setattr(self, attr_name, new_color)
            _clear_highlights()
            btn_ref.setStyleSheet(btn_ref._base_style + " border: 2px solid white;")
            # Sync the preview swatch on the advanced button
            _update_advanced_btn_preview(new_color)

        def _update_advanced_btn_preview(color):
            """Updates the small color preview square on the advanced '…' button."""
            if adv_btn is not None:
                hex_c = color.name()
                # Choose a contrasting text color for readability
                luma = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
                fg = "#000" if luma > 140 else "#fff"
                adv_btn.setStyleSheet(
                    f"QPushButton {{ background-color:{hex_c}; color:{fg}; "
                    f"border:2px solid #aaa; border-radius:3px; "
                    f"font-size:9px; font-weight:bold; padding:0px; }}"
                    f"QPushButton:hover {{ border:2px solid white; }}"
                )
                adv_btn.setToolTip(f"Advanced color picker\nCurrent: {hex_c}")

        def _on_advanced_clicked():
            current_color = getattr(self, attr_name, QColor('#ffffff'))
            chosen = QColorDialog.getColor(
                current_color, self,
                f"Choose Color — {label_text.rstrip(':')}",
                QColorDialog.ShowAlphaChannel
            )
            if not chosen.isValid():
                return
            setattr(self, attr_name, chosen)
            _clear_highlights()            # deselect all preset swatches
            _update_advanced_btn_preview(chosen)

        current_hex = getattr(self, attr_name, QColor('#ffffff')).name().lower()

        for hex_col in swatches:
            b = QPushButton()
            b.setFixedSize(22, 22)
            b.setToolTip(hex_col)
            base_ss = f"background-color:{hex_col}; border:2px solid #555; border-radius:3px;"
            b._base_style = base_ss
            b.setStyleSheet(base_ss)
            if hex_col.lower() == current_hex:
                b.setStyleSheet(base_ss + " border: 2px solid white;")
            b.clicked.connect(lambda checked=False, hc=hex_col, br=b: _on_swatch_clicked(hc, br))
            swatch_btns.append(b)
            h.addWidget(b)

        # ── Advanced picker button ────────────────────────────────────────
        adv_btn = QPushButton("…")
        adv_btn.setFixedSize(28, 22)
        adv_btn.setCursor(Qt.PointingHandCursor)
        adv_btn.clicked.connect(_on_advanced_clicked)
        # Initialise the preview to the currently stored color
        _update_advanced_btn_preview(getattr(self, attr_name, QColor('#ffffff')))
        h.addWidget(adv_btn)
        # ─────────────────────────────────────────────────────────────────

        h.addStretch()
        setattr(self, f'{attr_name}_palette', container)
        parent_form.addRow(label_text, container)
        return container

    # ── Marquee sub-tab (LED marquee on the Projector Remote dot matrix) ──
    def setup_marquee_tab(self):
        """Builds the '📜 Marquee' sub-tab inside the Display tab."""
        from megaoke.ui.dotmatrix_marquee import (DEFAULTS as MQ, SHOW_WHEN as MQ_WHEN,
                                       MAX_LINES as MQ_MAX, MIN_LINES as MQ_MIN)
        cs = self.current_settings
        g = lambda k: cs.get(k) if cs.get(k) is not None else MQ[k]

        layout = QVBoxLayout(self.marquee_content)
        layout.setSpacing(10)

        info = QLabel("Scrolls right → left on the dot-matrix display of the "
                      "Projector Remote (projector mode).\n"
                      "Cycle: animation → line 1 → animation → line 2 → …")
        info.setWordWrap(True)
        layout.addWidget(info)

        gen = QGroupBox("Dot Matrix Marquee")
        gen_form = QFormLayout(gen)
        self.marquee_enable_check = QCheckBox("Enable Marquee")
        self.marquee_enable_check.setChecked(bool(g('marquee_enabled')))
        gen_form.addRow(self.marquee_enable_check)

        self.marquee_show_when_combo = QComboBox()
        self.marquee_show_when_combo.addItems(MQ_WHEN)
        self.marquee_show_when_combo.setCurrentText(str(g('marquee_show_when')))
        gen_form.addRow("Show When:", self.marquee_show_when_combo)

        self.marquee_speed_spin = QSpinBox()
        self.marquee_speed_spin.setRange(2, 80)
        self.marquee_speed_spin.setSuffix(" dots/sec")
        self.marquee_speed_spin.setValue(int(g('marquee_speed')))
        gen_form.addRow("Scroll Speed:", self.marquee_speed_spin)

        self.marquee_anim_sec_spin = QSpinBox()
        self.marquee_anim_sec_spin.setRange(1, 60)
        self.marquee_anim_sec_spin.setSuffix(" sec")
        self.marquee_anim_sec_spin.setValue(int(g('marquee_anim_sec')))
        gen_form.addRow("Animation Before Each Line:", self.marquee_anim_sec_spin)
        layout.addWidget(gen)

        txt = QGroupBox("Custom Text")
        txt_form = QFormLayout(txt)
        self.marquee_count_spin = QSpinBox()
        self.marquee_count_spin.setRange(MQ_MIN, MQ_MAX)
        self.marquee_count_spin.setValue(max(MQ_MIN, min(MQ_MAX, int(g('marquee_line_count')))))
        txt_form.addRow("Number of Lines:", self.marquee_count_spin)

        saved = list(g('marquee_lines') or [])
        saved += [""] * (MQ_MAX - len(saved))
        self.marquee_line_edits = []
        for i in range(MQ_MAX):
            e = QLineEdit(str(saved[i]))
            e.setPlaceholderText(f"Marquee line {i + 1}")
            self.marquee_line_edits.append(e)
            txt_form.addRow(f"Line {i + 1}:", e)
        self.marquee_count_spin.valueChanged.connect(self._marquee_sync_line_rows)
        layout.addWidget(txt)
        self._marquee_sync_line_rows()

        app = QGroupBox("LED Text Style")
        app_form = QFormLayout(app)
        self.marquee_font_combo = QFontComboBox()
        self.marquee_font_combo.setCurrentFont(QFont(str(g('marquee_font_family'))))
        app_form.addRow("Font:", self.marquee_font_combo)
        self.marquee_bold_check = QCheckBox("Bold")
        self.marquee_bold_check.setChecked(bool(g('marquee_bold')))
        app_form.addRow(self.marquee_bold_check)

        self.marquee_color = QColor(str(g('marquee_color')))
        self.marquee_color_btn = QPushButton()
        self.update_color_button(self.marquee_color_btn, self.marquee_color)

        def pick():
            c = QColorDialog.getColor(self.marquee_color, self, "Select LED Text Color")
            if c.isValid():
                self.marquee_color = c
                self.update_color_button(self.marquee_color_btn, c)
        self.marquee_color_btn.clicked.connect(pick)
        app_form.addRow("LED Color:", self.marquee_color_btn)

        self.marquee_cycle_check = QCheckBox("Use a different color for each line")
        self.marquee_cycle_check.setChecked(bool(g('marquee_cycle_colors')))
        app_form.addRow(self.marquee_cycle_check)
        layout.addWidget(app)

        reset_btn = QPushButton("Reset Marquee to Defaults")
        reset_btn.clicked.connect(self._reset_marquee_defaults)
        layout.addWidget(reset_btn)
        layout.addStretch()

    def _marquee_sync_line_rows(self):
        """Enable only the first N line editors (N = Number of Lines)."""
        n = self.marquee_count_spin.value()
        for i, e in enumerate(self.marquee_line_edits):
            e.setEnabled(i < n)

    def _marquee_settings(self):
        return {
            'marquee_enabled': self.marquee_enable_check.isChecked(),
            'marquee_line_count': self.marquee_count_spin.value(),
            'marquee_lines': [e.text() for e in self.marquee_line_edits],
            'marquee_speed': self.marquee_speed_spin.value(),
            'marquee_show_when': self.marquee_show_when_combo.currentText(),
            'marquee_anim_sec': self.marquee_anim_sec_spin.value(),
            'marquee_font_family': self.marquee_font_combo.currentFont().family(),
            'marquee_bold': self.marquee_bold_check.isChecked(),
            'marquee_color': self.marquee_color.name(),
            'marquee_cycle_colors': self.marquee_cycle_check.isChecked(),
        }

    def _reset_marquee_defaults(self):
        from megaoke.ui.dotmatrix_marquee import DEFAULTS as MQ
        self.marquee_enable_check.setChecked(MQ['marquee_enabled'])
        self.marquee_count_spin.setValue(MQ['marquee_line_count'])
        for e, t in zip(self.marquee_line_edits, MQ['marquee_lines']):
            e.setText(t)
        self.marquee_speed_spin.setValue(MQ['marquee_speed'])
        self.marquee_show_when_combo.setCurrentText(MQ['marquee_show_when'])
        self.marquee_anim_sec_spin.setValue(MQ['marquee_anim_sec'])
        self.marquee_font_combo.setCurrentFont(QFont(MQ['marquee_font_family']))
        self.marquee_bold_check.setChecked(MQ['marquee_bold'])
        self.marquee_color = QColor(MQ['marquee_color'])
        self.update_color_button(self.marquee_color_btn, self.marquee_color)
        self.marquee_cycle_check.setChecked(MQ['marquee_cycle_colors'])

    def setup_newsong_tab(self):
        """Builds the '🆕 New Song Screen' sub-tab inside the Display tab."""
        layout = QVBoxLayout(self.newsong_content)
        layout.setSpacing(10)

        # Common swatch sets
        SWATCHES_ACCENT = [
            '#00bcd4','#00e5ff','#f5a623','#ffd700','#ff6f00',
            '#ff4081','#e040fb','#7c4dff','#40c4ff','#69f0ae',
            '#ffffff','#cccccc','#888888','#444444','#000000',
        ]
        SWATCHES_TEXT = [
            '#ffffff','#f5f5f5','#ffe082','#ffd700','#ffab40',
            '#ff6e40','#ff4081','#40c4ff','#69f0ae','#b2ff59',
            '#00e5ff','#cccccc','#888888','#444444','#000000',
        ]
        SWATCHES_PANEL = [
            '#000000','#0d0d0d','#111111','#1a1a2e','#16213e',
            '#0f3460','#1b2838','#2d2d2d','#1e1e1e','#1a1a1a',
            '#0a0a0a','#050510','#0d1117','#121212','#1c1c1c',
        ]
        SWATCHES_DARK_ACCENT = [
            '#16213e','#0f3460','#1b2838','#1a2744','#2c2c54',
            '#1e3a5f','#162447','#1f4068','#1b262c','#252525',
            '#333333','#2a2a2a','#1a1a1a','#141414','#0d0d0d',
        ]

        # Initialise all color attrs from settings (must be done before building palette rows)
        def _init_color(attr, key, default):
            setattr(self, attr, QColor(self.current_settings.get(key, default)))

        _init_color('newsong_title_color',    'newsong_title_color',         '#00bcd4')
        _init_color('newsong_code_color',     'newsong_code_color',          '#f5a623')
        _init_color('newsong_name_color',     'newsong_name_color',          '#ffffff')
        _init_color('newsong_artist_color',   'newsong_artist_color',        '#aaaaaa')
        _init_color('newsong_panel_color',    'newsong_panel_color',         '#1a1a2e')
        _init_color('newsong_row_hl_color',   'newsong_row_highlight_color', '#16213e')
        _init_color('ranking_title_color',    'ranking_title_color',         '#ffd700')
        _init_color('ranking_name_color',     'ranking_name_color',          '#ffffff')
        _init_color('ranking_score_color',    'ranking_score_color',         '#00e5ff')
        _init_color('ranking_panel_color',    'ranking_panel_color',         '#1a1a2e')

        # ── 1. General ───────────────────────────────────────────────────
        enable_group = QGroupBox("General")
        enable_form = QFormLayout(enable_group)

        self.show_newsongs_check = QCheckBox("Show 'New Songs' Screen in Idle Cycle")
        self.show_newsongs_check.setChecked(bool(self.current_settings.get('show_new_songs_screen', False)))
        enable_form.addRow(self.show_newsongs_check)

        self.newsong_songs_per_page_spin = QSpinBox()
        self.newsong_songs_per_page_spin.setRange(5, 20)
        self.newsong_songs_per_page_spin.setValue(int(self.current_settings.get('newsong_songs_per_page', 10)))
        enable_form.addRow("Songs per Page:", self.newsong_songs_per_page_spin)

        self.newsong_page_interval_spin = QSpinBox()
        self.newsong_page_interval_spin.setRange(2, 60)
        self.newsong_page_interval_spin.setValue(int(self.current_settings.get('newsong_page_interval_sec', 8)))
        self.newsong_page_interval_spin.setSuffix(" sec")
        enable_form.addRow("Page Auto-Advance Interval:", self.newsong_page_interval_spin)

        layout.addWidget(enable_group)

        # ── 2. Row Animation ─────────────────────────────────────────────
        anim_group = QGroupBox("Row Entry Animation")
        anim_form = QFormLayout(anim_group)

        self.newsong_anim_combo = QComboBox()
        self.newsong_anim_combo.addItems(["None", "Fade In", "Slide In", "Zoom In", "Bounce In", "Flicker", "Flip"])
        self.newsong_anim_combo.setCurrentText(self.current_settings.get('newsong_row_animation', 'Fade In'))
        anim_form.addRow("Animation Style:", self.newsong_anim_combo)

        # Stagger delay: how many ms between each row starting its animation
        self.newsong_anim_delay_spin = QSpinBox()
        self.newsong_anim_delay_spin.setRange(20, 10000)
        self.newsong_anim_delay_spin.setValue(int(self.current_settings.get('newsong_anim_delay_ms', 1000)))
        self.newsong_anim_delay_spin.setSuffix(" ms")
        anim_form.addRow("Row Stagger Delay:", self.newsong_anim_delay_spin)

        # Duration: total time for a single row's animation to complete
        self.newsong_anim_duration_spin = QSpinBox()
        self.newsong_anim_duration_spin.setRange(50, 1200)
        self.newsong_anim_duration_spin.setValue(int(self.current_settings.get('newsong_anim_duration_ms', 320)))
        self.newsong_anim_duration_spin.setSuffix(" ms")
        anim_form.addRow("Animation Duration:", self.newsong_anim_duration_spin)

        # Flicker count: how many flicker steps (only relevant for Flicker mode)
        self.newsong_flicker_count_spin = QSpinBox()
        self.newsong_flicker_count_spin.setRange(2, 12)
        self.newsong_flicker_count_spin.setValue(int(self.current_settings.get('newsong_flicker_count', 4)))
        anim_form.addRow("Flicker Count (Flicker mode only):", self.newsong_flicker_count_spin)

        # Slide distance: pixels to slide from (Slide Left mode)
        self.newsong_slide_dist_spin = QSpinBox()
        self.newsong_slide_dist_spin.setRange(20, 300)
        self.newsong_slide_dist_spin.setValue(int(self.current_settings.get('newsong_slide_distance_px', 80)))
        self.newsong_slide_dist_spin.setSuffix(" px")
        anim_form.addRow("Slide Distance (Slide In mode only):", self.newsong_slide_dist_spin)

        layout.addWidget(anim_group)

        # ── 3. New Song List Style ────────────────────────────────────────
        style_group = QGroupBox("New Song List — Colors")
        style_form = QFormLayout(style_group)

        self.newsong_style_combo = QComboBox()
        self.newsong_style_combo.addItems(["Dark Panel", "Neon Glow", "Classic Gold", "Minimal Light", "Gradient Dark", "Custom"])
        self.newsong_style_combo.setCurrentText(self.current_settings.get('newsong_ui_style', 'Dark Panel'))
        self.newsong_style_combo.currentTextChanged.connect(self._apply_newsong_preset)
        style_form.addRow("Quick Preset:", self.newsong_style_combo)

        hint = QLabel("  Click a swatch to apply that color  |  Active swatch shows white border")
        hint.setStyleSheet("color: #888; font-size: 10px; font-style: italic;")
        self._newsong_palette_hint = hint
        style_form.addRow(hint)

        self._make_palette_row("Header Title Color:",       'newsong_title_color',  SWATCHES_ACCENT, style_form)
        self._make_palette_row("Song Code Color:",          'newsong_code_color',   SWATCHES_ACCENT, style_form)
        self._make_palette_row("Song Name Color:",          'newsong_name_color',   SWATCHES_TEXT,   style_form)
        self._make_palette_row("Artist Color:",             'newsong_artist_color', SWATCHES_TEXT,   style_form)
        self._make_palette_row("Panel Background:",         'newsong_panel_color',  SWATCHES_PANEL,  style_form)
        self._make_palette_row("Row Highlight (Alt):",      'newsong_row_hl_color', SWATCHES_DARK_ACCENT, style_form)

        # Set initial palette visibility based on saved preset
        self._apply_newsong_preset(self.newsong_style_combo.currentText())

        # Font / size controls
        self.newsong_font_size_spin = QSpinBox()
        self.newsong_font_size_spin.setRange(10, 48)
        self.newsong_font_size_spin.setValue(int(self.current_settings.get('newsong_font_size', 22)))
        self.newsong_font_size_spin.setSuffix(" pt")
        style_form.addRow("Row Font Size:", self.newsong_font_size_spin)

        self.newsong_header_font_size_spin = QSpinBox()
        self.newsong_header_font_size_spin.setRange(12, 72)
        self.newsong_header_font_size_spin.setValue(int(self.current_settings.get('newsong_header_font_size', 36)))
        self.newsong_header_font_size_spin.setSuffix(" pt")
        style_form.addRow("Header Font Size:", self.newsong_header_font_size_spin)

        self.newsong_radius_spin = QSpinBox()
        self.newsong_radius_spin.setRange(0, 30)
        self.newsong_radius_spin.setValue(int(self.current_settings.get('newsong_corner_radius', 12)))
        self.newsong_radius_spin.setSuffix(" px")
        style_form.addRow("Panel Corner Radius:", self.newsong_radius_spin)

        self.newsong_opacity_spin = QSpinBox()
        self.newsong_opacity_spin.setRange(30, 100)
        self.newsong_opacity_spin.setValue(int(self.current_settings.get('newsong_panel_opacity', 88)))
        self.newsong_opacity_spin.setSuffix(" %")
        style_form.addRow("Panel Opacity:", self.newsong_opacity_spin)

        layout.addWidget(style_group)
        layout.addStretch()

    # ── Preset appliers ───────────────────────────────────────────────────
    _NEWSONG_PRESETS = {
        "Dark Panel":     dict(title='#00bcd4', code='#f5a623', name='#ffffff', artist='#aaaaaa', panel='#1a1a2e', hl='#16213e'),
        "Neon Glow":      dict(title='#ff4081', code='#40c4ff', name='#ffffff', artist='#b2ff59', panel='#0d0d0d', hl='#111111'),
        "Classic Gold":   dict(title='#ffd700', code='#ff6f00', name='#ffe082', artist='#cccccc', panel='#1b1b00', hl='#2a2500'),
        "Minimal Light":  dict(title='#0f3460', code='#e040fb', name='#000000', artist='#444444', panel='#f5f5f5', hl='#e0e0e0'),
        "Gradient Dark":  dict(title='#7c4dff', code='#40c4ff', name='#ffffff', artist='#888888', panel='#000000', hl='#0d0d0d'),
        "Custom":         None,
    }
    _RANKING_PRESETS = {
        "Dark Panel":     dict(title='#ffd700', name='#ffffff', score='#00e5ff', panel='#1a1a2e'),
        "Neon Glow":      dict(title='#ff4081', name='#ffffff', score='#40c4ff', panel='#0d0d0d'),
        "Classic Gold":   dict(title='#ffd700', name='#ffe082', score='#ff6f00', panel='#1b1b00'),
        "Minimal Light":  dict(title='#0f3460', name='#000000', score='#e040fb', panel='#f5f5f5'),
        "Gradient Dark":  dict(title='#7c4dff', name='#ffffff', score='#40c4ff', panel='#000000'),
        "Custom":         None,
    }

    def _highlight_swatch(self, attr_name, hex_color):
        """Update swatch border highlights for the palette row of attr_name.
        Also refreshes the advanced '…' button's color preview."""
        palette_widget = getattr(self, f'{attr_name}_palette', None)
        if not palette_widget:
            return
        target = hex_color.lower()
        color = QColor(hex_color)
        luma = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
        fg = "#000" if luma > 140 else "#fff"

        for btn in palette_widget.findChildren(QPushButton):
            if hasattr(btn, '_base_style'):
                # Regular swatch button
                base = btn._base_style
                if btn.toolTip().lower() == target:
                    btn.setStyleSheet(base + " border: 2px solid white;")
                else:
                    btn.setStyleSheet(base)
            else:
                # Advanced '…' button — update its color preview
                btn.setStyleSheet(
                    f"QPushButton {{ background-color:{hex_color}; color:{fg}; "
                    f"border:2px solid #aaa; border-radius:3px; "
                    f"font-size:9px; font-weight:bold; padding:0px; }}"
                    f"QPushButton:hover {{ border:2px solid white; }}"
                )
                btn.setToolTip(f"Advanced color picker\nCurrent: {hex_color}")

    def _set_palette_color(self, attr_name, hex_color):
        setattr(self, attr_name, QColor(hex_color))
        self._highlight_swatch(attr_name, hex_color)

    def _apply_newsong_preset(self, preset_name):
        is_custom = (preset_name == "Custom")
        # Show/hide the palette rows and their hint label
        for attr in ('newsong_title_color', 'newsong_code_color', 'newsong_name_color',
                     'newsong_artist_color', 'newsong_panel_color', 'newsong_row_hl_color'):
            w = getattr(self, f'{attr}_palette', None)
            if w:
                w.setVisible(is_custom)
        if hasattr(self, '_newsong_palette_hint'):
            self._newsong_palette_hint.setVisible(is_custom)
        if is_custom:
            return
        p = self._NEWSONG_PRESETS.get(preset_name)
        if not p:
            return
        self._set_palette_color('newsong_title_color',  p['title'])
        self._set_palette_color('newsong_code_color',   p['code'])
        self._set_palette_color('newsong_name_color',   p['name'])
        self._set_palette_color('newsong_artist_color', p['artist'])
        self._set_palette_color('newsong_panel_color',  p['panel'])
        self._set_palette_color('newsong_row_hl_color', p['hl'])

    def _setup_score_mode_tab(self):
        """Score Mode sub-tab: choose display mode + per-mode customisation."""
        from PyQt5.QtWidgets import (QVBoxLayout, QHBoxLayout, QGroupBox,
                                     QFormLayout, QComboBox, QSpinBox,
                                     QPushButton, QLabel, QLineEdit,
                                     QStackedLayout, QWidget, QFontComboBox,
                                     QFileDialog)
        from PyQt5.QtGui import QFont, QColor

        # Pre-initialize color attributes so pick_dynamic_color never crashes
        cs = self.current_settings
        def _qc(k, d): 
            v = cs.get(k, d)
            c = QColor(v) if isinstance(v, str) else v
            return c if c.isValid() else QColor(d)
        self.score_new_num_color         = _qc('score_new_num_color',      '#ffffff')
        self.score_new_greeting_color    = _qc('score_new_greeting_color', '#e0e0e0')
        self.score_new_accent_color      = _qc('score_new_accent_color',   '#00d5d5')
        self.score_new_bg_color          = _qc('score_new_bg_color',       '#141428')
        self.score_lotto_ball_color      = _qc('score_lotto_ball_color',   '#e53935')
        self.score_lotto_ring_color      = _qc('score_lotto_ring_color',   '#ffee58')
        self.score_lotto_num_color       = _qc('score_lotto_num_color',    '#ffffff')
        self.score_mega_num_color        = _qc('score_mega_num_color',     '#ffffff')
        self.score_mega_num_color2       = _qc('score_mega_num_color2',    '#ffcc00')
        self.score_mega_num_outline_color= _qc('score_mega_num_outline_color', '#000000')
        self.score_mega_greeting_color   = _qc('score_mega_greeting_color','#ffee58')

        layout = QVBoxLayout(self._score_mode_content)

        # ── Mode selector ─────────────────────────────────────────────────────
        mode_group = QGroupBox("Score Display Mode")
        mf = QFormLayout(mode_group)

        self.score_display_mode_combo = QComboBox()
        self.score_display_mode_combo.addItems(["Default", "New", "Lotto", "Mega"])
        self.score_display_mode_combo.setCurrentText(
            self.current_settings.get('score_display_mode', 'Default'))
        mf.addRow("Mode:", self.score_display_mode_combo)

        hint = QLabel(
            "Default  — arcade orb bubbles (original)\n"
            "New      — glassmorphic flat card, no background image\n"
            "Lotto    — classic lotto balls per digit\n"
            "Mega     — fullscreen BG + gradient / outlined / beveled number"
        )
        hint.setStyleSheet("color:#aaa; font-size:11px;")
        mf.addRow(hint)
        layout.addWidget(mode_group)

        # ── Stacked per-mode settings ─────────────────────────────────────────
        self._score_mode_stack = QStackedLayout()
        stack_widget = QWidget()
        stack_widget.setLayout(self._score_mode_stack)

        # Index 0 — Default (nothing to configure beyond the shared customizations tab)
        default_page = QWidget()
        dp_layout = QVBoxLayout(default_page)
        dp_layout.addWidget(QLabel("No extra options — use the 🎨 Customizations tab."))
        dp_layout.addStretch()
        self._score_mode_stack.addWidget(default_page)

        # Index 1 — New
        new_page = QWidget()
        np_layout = QVBoxLayout(new_page)
        new_grp = QGroupBox("Glassmorphic Card — Colors")
        new_form = QFormLayout(new_grp)

        self.score_new_num_color_btn = QPushButton()
        self.score_new_num_color_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_new_num_color'))
        self.update_color_button(self.score_new_num_color_btn,
            self.to_qcolor_safe(self.current_settings.get('score_new_num_color', '#ffffff')))
        new_form.addRow("Score Number Color:", self.score_new_num_color_btn)

        self.score_new_greeting_color_btn = QPushButton()
        self.score_new_greeting_color_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_new_greeting_color'))
        self.update_color_button(self.score_new_greeting_color_btn,
            self.to_qcolor_safe(self.current_settings.get('score_new_greeting_color', '#e0e0e0')))
        new_form.addRow("Greeting Color:", self.score_new_greeting_color_btn)

        self.score_new_accent_color_btn = QPushButton()
        self.score_new_accent_color_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_new_accent_color'))
        self.update_color_button(self.score_new_accent_color_btn,
            self.to_qcolor_safe(self.current_settings.get('score_new_accent_color', '#00d5d5')))
        new_form.addRow("Accent / Ring Color:", self.score_new_accent_color_btn)

        self.score_new_bg_color_btn = QPushButton()
        self.score_new_bg_color_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_new_bg_color'))
        self.update_color_button(self.score_new_bg_color_btn,
            self.to_qcolor_safe(self.current_settings.get('score_new_bg_color', '#141428')))
        new_form.addRow("Card Background Color:", self.score_new_bg_color_btn)

        np_layout.addWidget(new_grp)
        np_layout.addStretch()
        self._score_mode_stack.addWidget(new_page)

        # Index 2 — Lotto
        lotto_page = QWidget()
        lp_layout = QVBoxLayout(lotto_page)
        lotto_grp = QGroupBox("Lotto Balls")
        lotto_form = QFormLayout(lotto_grp)

        self.score_lotto_ball_size_spin = QSpinBox()
        self.score_lotto_ball_size_spin.setRange(0, 400)
        self.score_lotto_ball_size_spin.setValue(
            int(self.current_settings.get('score_lotto_ball_size', 0)))
        self.score_lotto_ball_size_spin.setSuffix(" px  (0 = auto)")
        lotto_form.addRow("Ball Size:", self.score_lotto_ball_size_spin)

        self.score_lotto_ball_color_btn = QPushButton()
        self.score_lotto_ball_color_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_lotto_ball_color'))
        self.update_color_button(self.score_lotto_ball_color_btn,
            self.to_qcolor_safe(self.current_settings.get('score_lotto_ball_color', '#e53935')))
        lotto_form.addRow("Ball Color:", self.score_lotto_ball_color_btn)

        self.score_lotto_ring_color_btn = QPushButton()
        self.score_lotto_ring_color_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_lotto_ring_color'))
        self.update_color_button(self.score_lotto_ring_color_btn,
            self.to_qcolor_safe(self.current_settings.get('score_lotto_ring_color', '#ffee58')))

        # Show ring checkbox — controls both the ring and its color button
        self.score_lotto_show_ring_check = QCheckBox("Show Ring")
        self.score_lotto_show_ring_check.setChecked(
            bool(self.current_settings.get('score_lotto_show_ring', True)))

        ring_row = QHBoxLayout()
        ring_row.addWidget(self.score_lotto_show_ring_check)
        ring_row.addWidget(self.score_lotto_ring_color_btn)
        ring_row.setStretch(1, 1)
        lotto_form.addRow("Ring:", ring_row)

        def _update_ring_color_visibility(checked):
            self.score_lotto_ring_color_btn.setEnabled(checked)
        self.score_lotto_show_ring_check.toggled.connect(_update_ring_color_visibility)
        _update_ring_color_visibility(self.score_lotto_show_ring_check.isChecked())

        self.score_lotto_show_band_check = QCheckBox("Show White Band")
        self.score_lotto_show_band_check.setChecked(
            bool(self.current_settings.get('score_lotto_show_band', True)))
        lotto_form.addRow("Band:", self.score_lotto_show_band_check)

        self.score_lotto_num_color_btn = QPushButton()
        self.score_lotto_num_color_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_lotto_num_color'))
        self.update_color_button(self.score_lotto_num_color_btn,
            self.to_qcolor_safe(self.current_settings.get('score_lotto_num_color', '#ffffff')))
        lotto_form.addRow("Digit Color:", self.score_lotto_num_color_btn)

        self.score_lotto_font_combo = QFontComboBox()
        self.score_lotto_font_combo.setCurrentFont(
            QFont(self.current_settings.get('score_lotto_font_family', 'Arial Black')))
        lotto_form.addRow("Font:", self.score_lotto_font_combo)

        self.score_lotto_count_combo = QComboBox()
        self.score_lotto_count_combo.addItems(["Default", "Slot Machine", "Random", "Reveal"])
        self.score_lotto_count_combo.setCurrentText(
            self.current_settings.get('score_lotto_count_style', 'Default'))
        lotto_form.addRow("Count Style:", self.score_lotto_count_combo)

        self.score_lotto_anim_combo = QComboBox()
        self.score_lotto_anim_combo.addItems(["None", "Stamp", "Scroll", "Bounce"])
        self.score_lotto_anim_combo.setCurrentText(
            self.current_settings.get('score_lotto_animation', 'None'))
        lotto_form.addRow("In-Animation:", self.score_lotto_anim_combo)

        lp_layout.addWidget(lotto_grp)
        lp_layout.addStretch()
        self._score_mode_stack.addWidget(lotto_page)

        # Index 3 — Mega
        mega_page = QWidget()
        mp_layout = QVBoxLayout(mega_page)

        # Number style
        mega_num_grp = QGroupBox("Number Style")
        mega_num_form = QFormLayout(mega_num_grp)

        self.score_mega_style_combo = QComboBox()
        self.score_mega_style_combo.addItems(["Gradient", "Outlined", "Beveled"])
        self.score_mega_style_combo.setCurrentText(
            self.current_settings.get('score_mega_num_style', 'Gradient'))
        mega_num_form.addRow("Text Style:", self.score_mega_style_combo)

        self.score_mega_count_combo = QComboBox()
        self.score_mega_count_combo.addItems(["Default", "Slot Machine", "Random", "Reveal"])
        self.score_mega_count_combo.setCurrentText(
            self.current_settings.get('score_mega_count_style', 'Default'))
        mega_num_form.addRow("Count Style:", self.score_mega_count_combo)

        self.score_mega_anim_combo = QComboBox()
        self.score_mega_anim_combo.addItems(["None", "Stamp", "Scroll", "Bounce", "Flip"])
        self.score_mega_anim_combo.setCurrentText(
            self.current_settings.get('score_mega_num_animation', 'None'))
        mega_num_form.addRow("In-Animation:", self.score_mega_anim_combo)

        self.score_mega_font_combo = QFontComboBox()
        self.score_mega_font_combo.setCurrentFont(
            QFont(self.current_settings.get('score_mega_font_family', 'Arial Black')))
        mega_num_form.addRow("Font:", self.score_mega_font_combo)

        self.score_mega_num_size_spin = QSpinBox()
        self.score_mega_num_size_spin.setRange(10, 100)
        self.score_mega_num_size_spin.setValue(
            int(self.current_settings.get('score_mega_num_size', 22)))
        self.score_mega_num_size_spin.setSuffix("% of screen height")
        mega_num_form.addRow("Number Size:", self.score_mega_num_size_spin)

        self.score_mega_color1_btn = QPushButton()
        self.score_mega_color1_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_mega_num_color'))
        self.update_color_button(self.score_mega_color1_btn,
            self.to_qcolor_safe(self.current_settings.get('score_mega_num_color', '#ffffff')))
        mega_num_form.addRow("Primary Color:", self.score_mega_color1_btn)

        self.score_mega_color2_btn = QPushButton()
        self.score_mega_color2_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_mega_num_color2'))
        self.update_color_button(self.score_mega_color2_btn,
            self.to_qcolor_safe(self.current_settings.get('score_mega_num_color2', '#ffcc00')))
        mega_num_form.addRow("Gradient Bottom Color:", self.score_mega_color2_btn)

        self.score_mega_outline_color_btn = QPushButton()
        self.score_mega_outline_color_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_mega_num_outline_color'))
        self.update_color_button(self.score_mega_outline_color_btn,
            self.to_qcolor_safe(self.current_settings.get('score_mega_num_outline_color', '#000000')))
        mega_num_form.addRow("Outline Color:", self.score_mega_outline_color_btn)

        self.score_mega_outline_thick_spin = QSpinBox()
        self.score_mega_outline_thick_spin.setRange(0, 30)
        self.score_mega_outline_thick_spin.setValue(
            int(self.current_settings.get('score_mega_num_outline_thick', 6)))
        self.score_mega_outline_thick_spin.setSuffix(" px")
        mega_num_form.addRow("Outline Thickness:", self.score_mega_outline_thick_spin)

        mp_layout.addWidget(mega_num_grp)

        # Greeting
        mega_greet_grp = QGroupBox("Greeting")
        mega_greet_form = QFormLayout(mega_greet_grp)

        self.score_mega_greeting_color_btn = QPushButton()
        self.score_mega_greeting_color_btn.clicked.connect(
            lambda: self.pick_dynamic_color('score_mega_greeting_color'))
        self.update_color_button(self.score_mega_greeting_color_btn,
            self.to_qcolor_safe(self.current_settings.get('score_mega_greeting_color', '#ffee58')))
        mega_greet_form.addRow("Greeting Color:", self.score_mega_greeting_color_btn)
        mp_layout.addWidget(mega_greet_grp)

        # Background image
        mega_bg_grp = QGroupBox("Fullscreen Background (Image / GIF)")
        mega_bg_form = QFormLayout(mega_bg_grp)

        bg_row = QHBoxLayout()
        self.score_mega_bg_path = QLineEdit(
            self.current_settings.get('score_mega_bg_image_path', ''))
        self.score_mega_bg_browse = QPushButton("Browse…")
        self.score_mega_bg_browse.clicked.connect(self._pick_mega_bg_image)
        bg_row.addWidget(self.score_mega_bg_path)
        bg_row.addWidget(self.score_mega_bg_browse)
        mega_bg_form.addRow("Image / GIF:", bg_row)

        note = QLabel("Leave blank to use the regular score background setting.")
        note.setStyleSheet("color:#888; font-size:11px;")
        mega_bg_form.addRow(note)
        mp_layout.addWidget(mega_bg_grp)
        mp_layout.addStretch()
        self._score_mode_stack.addWidget(mega_page)

        # Wire mode combo → stack
        MODE_INDEX = {"Default": 0, "New": 1, "Lotto": 2, "Mega": 3}
        self._score_mode_stack.setCurrentIndex(
            MODE_INDEX.get(self.score_display_mode_combo.currentText(), 0))
        self.score_display_mode_combo.currentTextChanged.connect(
            lambda t: self._score_mode_stack.setCurrentIndex(MODE_INDEX.get(t, 0)))

        layout.addWidget(stack_widget)
        layout.addStretch()

    def _setup_ranking_screen_tab(self):
        """
        Ranking Screen sub-tab — migrated from _setup_scoring_customizations_tab.
        Contains all ranking overlay color / font / opacity settings.
        """
        from PyQt5.QtWidgets import QVBoxLayout, QGroupBox, QFormLayout, QComboBox, QSpinBox, QLabel

        layout = QVBoxLayout(self._ranking_content)

        SWATCHES_ACCENT = [
            '#ffd700','#00e5ff','#ff4081','#40c4ff','#7c4dff',
            '#00bcd4','#f5a623','#b2ff59','#ff6f00','#ffffff',
        ]
        SWATCHES_TEXT = [
            '#ffffff','#ffe082','#cccccc','#b2ff59','#aaaaaa',
            '#000000','#444444','#888888','#ffccbc','#e1f5fe',
        ]
        SWATCHES_PANEL = [
            '#1a1a2e','#0d0d0d','#1b1b00','#f5f5f5','#000000',
            '#16213e','#0a0a1a','#111111','#2a2500','#1c1c2e',
        ]

        rank_group = QGroupBox("Ranking Screen — Colors & Style")
        rank_form = QFormLayout(rank_group)

        self.ranking_style_combo = QComboBox()
        self.ranking_style_combo.addItems([
            "Dark Panel", "Neon Glow", "Classic Gold",
            "Minimal Light", "Gradient Dark", "Custom"
        ])
        self.ranking_style_combo.setCurrentText(
            self.current_settings.get('ranking_ui_style', 'Dark Panel'))
        self.ranking_style_combo.currentTextChanged.connect(self._apply_ranking_preset)
        rank_form.addRow("Quick Preset:", self.ranking_style_combo)

        hint2 = QLabel("  Click a swatch to apply that color  |  Active swatch shows white border")
        hint2.setStyleSheet("color: #888; font-size: 10px; font-style: italic;")
        self._ranking_palette_hint = hint2
        rank_form.addRow(hint2)

        self._make_palette_row("Header Title Color:", 'ranking_title_color',  SWATCHES_ACCENT, rank_form)
        self._make_palette_row("Song Name Color:",    'ranking_name_color',   SWATCHES_TEXT,   rank_form)
        self._make_palette_row("Score Value Color:",  'ranking_score_color',  SWATCHES_ACCENT, rank_form)
        self._make_palette_row("Panel Background:",   'ranking_panel_color',  SWATCHES_PANEL,  rank_form)

        self._apply_ranking_preset(self.ranking_style_combo.currentText())

        self.ranking_font_size_spin = QSpinBox()
        self.ranking_font_size_spin.setRange(10, 48)
        self.ranking_font_size_spin.setValue(
            int(self.current_settings.get('ranking_font_size', 22)))
        self.ranking_font_size_spin.setSuffix(" pt")
        rank_form.addRow("Row Font Size:", self.ranking_font_size_spin)

        self.ranking_opacity_spin = QSpinBox()
        self.ranking_opacity_spin.setRange(30, 100)
        self.ranking_opacity_spin.setValue(
            int(self.current_settings.get('ranking_panel_opacity', 88)))
        self.ranking_opacity_spin.setSuffix(" %")
        rank_form.addRow("Panel Opacity:", self.ranking_opacity_spin)

        layout.addWidget(rank_group)
        layout.addStretch()

    def _pick_mega_bg_image(self):
        from PyQt5.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, "Select Mega Score Background",
            "", "Images & GIFs (*.png *.jpg *.jpeg *.bmp *.gif);;All Files (*)")
        if path:
            self.score_mega_bg_path.setText(path)

    def to_qcolor_safe(self, val, default='#ffffff'):
        """Wrapper around the existing to_qcolor helper."""
        from PyQt5.QtGui import QColor
        try:
            return QColor(val) if isinstance(val, str) else (val or QColor(default))
        except Exception:
            return QColor(default)

    def _apply_ranking_preset(self, preset_name):
        is_custom = (preset_name == "Custom")
        # Show/hide the palette rows and their hint label
        for attr in ('ranking_title_color', 'ranking_name_color',
                     'ranking_score_color', 'ranking_panel_color'):
            w = getattr(self, f'{attr}_palette', None)
            if w:
                w.setVisible(is_custom)
        if hasattr(self, '_ranking_palette_hint'):
            self._ranking_palette_hint.setVisible(is_custom)
        if is_custom:
            return
        p = self._RANKING_PRESETS.get(preset_name)
        if not p:
            return
        self._set_palette_color('ranking_title_color', p['title'])
        self._set_palette_color('ranking_name_color',  p['name'])
        self._set_palette_color('ranking_score_color', p['score'])
        self._set_palette_color('ranking_panel_color', p['panel'])

    def setup_score_tab(self):
        """Scoring System sub-tab: mode, difficulty, ranking toggle only."""
        layout = QVBoxLayout(self.score_content)

        # === Scoring System Settings ===
        self.score_group = QGroupBox("Scoring System")
        score_form = QFormLayout(self.score_group)

        self.score_mode_combo = QComboBox()
        self.score_mode_combo.addItems(["OFF (scoring off)", "No MIC for random scoring", "By MIC for accurate scoring"])

        # Map current settings to index
        current_mode = self.current_settings.get('score_mode', 'No MIC for random scoring')

        # Handle backward compatibility if boolean was used
        if current_mode is True: current_mode = "No MIC for random scoring"
        elif current_mode is False: current_mode = "OFF (scoring off)"

        # Logic to set index based on string text matches
        if "OFF" in str(current_mode): self.score_mode_combo.setCurrentIndex(0)
        elif "No MIC" in str(current_mode) or "Random" in str(current_mode): self.score_mode_combo.setCurrentIndex(1)
        elif "By MIC" in str(current_mode): self.score_mode_combo.setCurrentIndex(2)
        else: self.score_mode_combo.setCurrentIndex(1) # Default to Random

        score_form.addRow("Scoring Option:", self.score_mode_combo)

        self.score_diff_combo = QComboBox()
        self.score_diff_combo.addItems(["High", "Normal", "Low"])
        self.score_diff_combo.setCurrentText(self.current_settings.get('score_difficulty', 'Normal'))
        score_form.addRow("Score Difficulty:", self.score_diff_combo)

        # --- Show Ranking Screen Toggle ---
        self.show_ranking_check = QCheckBox("Show Ranking Screen after Score")
        self.show_ranking_check.setChecked(bool(self.current_settings.get('show_ranking_screen', True)))
        score_form.addRow(self.show_ranking_check)

        # --- Score Sound Volume ---
        self.score_volume_spin = QSpinBox()
        self.score_volume_spin.setRange(0, 100)
        self.score_volume_spin.setSuffix(" %")
        self.score_volume_spin.setValue(int(self.current_settings.get('score_volume', 100)))
        self.score_volume_spin.setMaximumWidth(90)
        score_form.addRow("Score Sound Volume:", self.score_volume_spin)

        def _sync_scoring_enabled(*_):
            scoring_on = self.score_mode_combo.currentIndex() != 0
            self.score_diff_combo.setEnabled(scoring_on and self.is_licensed)
            self.show_ranking_check.setEnabled(scoring_on and self.is_licensed)
            self.score_volume_spin.setEnabled(scoring_on)
            if hasattr(self, '_scoring_custom_content'):
                self._scoring_custom_content.setEnabled(scoring_on and self.is_licensed)
            if hasattr(self, '_score_mode_stack'):
                for i in range(self._score_mode_stack.count()):
                    w = self._score_mode_stack.widget(i)
                    if w is not None:
                        w.setEnabled(scoring_on)

        self.score_mode_combo.currentIndexChanged.connect(_sync_scoring_enabled)
        self._sync_scoring_enabled = _sync_scoring_enabled
        _sync_scoring_enabled()

        layout.addWidget(self.score_group)
        layout.addStretch()

    def _setup_scoring_customizations_tab(self):
        """Scoring Customizations sub-tab: score bg, greeting subtitle, score number, trophies/stars/overlay colors."""
        layout = QHBoxLayout(self._scoring_custom_content)

        left_col = QVBoxLayout()
        right_col = QVBoxLayout()

        # --- Score Container / Background ---
        self.container_group = QGroupBox("Score Background")
        c_form = QFormLayout(self.container_group)
        self.score_container_size = QSpinBox()
        self.score_container_size.setRange(50, 200)
        self.score_container_size.setValue(int(self.current_settings.get('score_container_size', 100)))
        self.score_container_size.setSuffix(" %")
        c_form.addRow("Background Size:", self.score_container_size)

        # --- New: Score Background Mode ---
        self.score_bg_mode_combo = QComboBox()
        self.score_bg_mode_combo.addItems(["Default", "Custom Image", "None"])
        self.score_bg_mode_combo.setCurrentText(self.current_settings.get('score_bg_mode', 'Default'))
        self.score_bg_mode_combo.currentTextChanged.connect(self.update_score_bg_ui)
        c_form.addRow("Background Mode:", self.score_bg_mode_combo)

        self.score_bg_path = QLineEdit(self.current_settings.get('score_bg_image_path', ''))
        self.score_bg_browse = QPushButton("Browse...")
        self.score_bg_browse.clicked.connect(self.pick_score_bg_image)

        # We will add them but hide if not Custom Image
        self.score_bg_label = QLabel("Image:")
        bg_row = QHBoxLayout()
        bg_row.addWidget(self.score_bg_path)
        bg_row.addWidget(self.score_bg_browse)
        c_form.addRow(self.score_bg_label, bg_row)

        self.update_score_bg_ui(self.score_bg_mode_combo.currentText()) # Init State
        
        # LICENSE RESTRICTION
        self.container_group.setEnabled(self.is_licensed)
        left_col.addWidget(self.container_group)

        # --- Score Number ---
        self.num_group = QGroupBox("Score Number")
        n_form = QFormLayout(self.num_group)

        current_num_font_fam = self.current_settings.get('score_num_font_family', 'Arial')
        self.score_num_font = QFontComboBox()
        self.score_num_font.setCurrentFont(QFont(current_num_font_fam))
        n_form.addRow("Font:", self.score_num_font)

        self.score_num_size = QSpinBox()
        self.score_num_size.setRange(10, 200)
        self.score_num_size.setValue(int(self.current_settings.get('score_num_size', 72)))
        self.score_num_size.setSuffix(" pt")
        n_form.addRow("Size:", self.score_num_size)

        self.score_num_color_btn = QPushButton()
        self.score_num_color_btn.clicked.connect(lambda: self.pick_dynamic_color('score_num_color'))
        self.update_color_button(self.score_num_color_btn, self.score_num_color)
        n_form.addRow("Color:", self.score_num_color_btn)

        self.score_num_glow_check = QCheckBox("Enable Glow")
        self.score_num_glow_check.setChecked(bool(self.current_settings.get('score_num_glow_enabled', True)))
        n_form.addRow(self.score_num_glow_check)

        self.score_num_glow_color_btn = QPushButton()
        self.score_num_glow_color_btn.clicked.connect(lambda: self.pick_dynamic_color('score_num_glow_color'))
        self.update_color_button(self.score_num_glow_color_btn, self.score_num_glow_color)
        n_form.addRow("Glow Color:", self.score_num_glow_color_btn)

        self.score_num_glow_strength = QSpinBox()
        self.score_num_glow_strength.setRange(0, 50)
        self.score_num_glow_strength.setValue(int(self.current_settings.get('score_num_glow_strength', 6)))
        self.score_num_glow_strength.setSuffix(" px")
        n_form.addRow("Glow Strength:", self.score_num_glow_strength)

        self.score_num_outline_color_btn = QPushButton()
        self.score_num_outline_color_btn.clicked.connect(lambda: self.pick_dynamic_color('score_num_outline_color'))
        self.update_color_button(self.score_num_outline_color_btn, self.score_num_outline_color)
        n_form.addRow("Outline Color:", self.score_num_outline_color_btn)

        self.score_num_outline_thick = QSpinBox()
        self.score_num_outline_thick.setRange(0, 20)
        self.score_num_outline_thick.setValue(int(self.current_settings.get('score_num_outline_thickness', 4)))
        self.score_num_outline_thick.setSuffix(" px")
        n_form.addRow("Outline Thickness:", self.score_num_outline_thick)

        # LICENSE RESTRICTION
        self.num_group.setEnabled(self.is_licensed)
        left_col.addWidget(self.num_group)

        # --- Greeting / Subtitle ---
        self.greet_group = QGroupBox("Greeting / Subtitle")
        g_form = QFormLayout(self.greet_group)

        self.score_greeting_50 = QLineEdit(self.current_settings.get('score_greeting_text_50', 'Try again next time'))
        g_form.addRow("Greeting < 70:", self.score_greeting_50) # Updated Label

        self.score_greeting_75 = QLineEdit(self.current_settings.get('score_greeting_text_75', 'Improve your singing'))
        g_form.addRow("Greeting 70-79:", self.score_greeting_75) # Updated Label

        self.score_greeting_80 = QLineEdit(self.current_settings.get('score_greeting_text_80', 'Enough To listen'))
        g_form.addRow("Greeting 80-84:", self.score_greeting_80) # Updated Label

        self.score_greeting_85 = QLineEdit(self.current_settings.get('score_greeting_text_85', 'Nice singing'))
        g_form.addRow("Greeting 85-89:", self.score_greeting_85) # Updated Label

        self.score_greeting_90 = QLineEdit(self.current_settings.get('score_greeting_text_90', 'What a nice voice!'))
        g_form.addRow("Greeting 90-99:", self.score_greeting_90) # Updated Label

        self.score_greeting_100 = QLineEdit(self.current_settings.get('score_greeting_text_100', 'Excellent Singer!'))
        g_form.addRow("Greeting 100:", self.score_greeting_100) # Updated Label

        current_greet_font_fam = self.current_settings.get('score_greeting_font_family', 'Arial')
        self.score_greeting_font = QFontComboBox()
        self.score_greeting_font.setCurrentFont(QFont(current_greet_font_fam))
        g_form.addRow("Font:", self.score_greeting_font)

        self.score_greeting_size = QSpinBox()
        self.score_greeting_size.setRange(10, 200)
        self.score_greeting_size.setValue(int(self.current_settings.get('score_greeting_size', 24)))
        self.score_greeting_size.setSuffix(" pt")
        g_form.addRow("Size:", self.score_greeting_size)

        self.score_greeting_color_btn = QPushButton()
        self.score_greeting_color_btn.clicked.connect(lambda: self.pick_dynamic_color('score_greeting_color'))
        self.update_color_button(self.score_greeting_color_btn, self.score_greeting_color)
        g_form.addRow("Color:", self.score_greeting_color_btn)

        self.score_greeting_outline_color_btn = QPushButton()
        self.score_greeting_outline_color_btn.clicked.connect(lambda: self.pick_dynamic_color('score_greeting_outline_color'))
        self.update_color_button(self.score_greeting_outline_color_btn, self.score_greeting_outline_color)
        g_form.addRow("Outline Color:", self.score_greeting_outline_color_btn)

        # --- NEW: Greeting Glow ---
        self.score_greet_glow_check = QCheckBox("Enable Glow")
        self.score_greet_glow_check.setChecked(bool(self.current_settings.get('score_greeting_glow_enabled', False)))

        self.score_greet_glow_btn = QPushButton()
        self.score_greet_glow_btn.clicked.connect(lambda: self.pick_dynamic_color('score_greeting_glow_color'))
        self.update_color_button(self.score_greet_glow_btn, self.score_greeting_glow_color)

        g_row = QHBoxLayout()
        g_row.addWidget(self.score_greet_glow_check)
        g_row.addWidget(QLabel("Color:"))
        g_row.addWidget(self.score_greet_glow_btn)
        g_form.addRow(g_row)

        # LICENSE RESTRICTION
        self.greet_group.setEnabled(self.is_licensed)
        right_col.addWidget(self.greet_group)

        # --- Trophies / Stars (Right Col) ---
        self.trophy_group = QGroupBox("Trophies / Stars")
        t_form = QFormLayout(self.trophy_group)

        self.score_trophy_mode = QComboBox()
        self.score_trophy_mode.addItems(["Stars", "Trophies", "Custom Image", "None"]) # Added Custom Image
        self.score_trophy_mode.setCurrentText(self.current_settings.get('score_trophy_mode', 'Stars'))
        t_form.addRow("Mode:", self.score_trophy_mode)

        t_row = QHBoxLayout()
        self.score_trophy_path = QLineEdit(self.current_settings.get('score_trophy_image_path', ''))
        self.score_trophy_browse = QPushButton("Browse...")
        self.score_trophy_browse.clicked.connect(self.pick_trophy_image)
        t_row.addWidget(self.score_trophy_path)
        t_row.addWidget(self.score_trophy_browse)
        t_form.addRow("Image Path:", t_row)

        # --- NEW: Alignment ---
        self.score_trophy_align = QComboBox()
        self.score_trophy_align.addItems(["Top of Score", "Bottom of Score", "Bottom of Greeting"])
        self.score_trophy_align.setCurrentText(self.current_settings.get('score_trophy_align', 'Bottom of Score'))
        t_form.addRow("Alignment:", self.score_trophy_align)

        self.score_trophy_color_btn = QPushButton()
        self.score_trophy_color_btn.clicked.connect(lambda: self.pick_dynamic_color('score_trophy_color'))
        self.update_color_button(self.score_trophy_color_btn, self.score_trophy_color)
        t_form.addRow("Color:", self.score_trophy_color_btn)

        self.score_trophy_size = QSpinBox()
        self.score_trophy_size.setRange(16, 200)
        self.score_trophy_size.setValue(int(self.current_settings.get('score_trophy_size', 32)))
        self.score_trophy_size.setSuffix(" px")
        t_form.addRow("Size:", self.score_trophy_size)

        # LICENSE RESTRICTION
        self.trophy_group.setEnabled(self.is_licensed)
        right_col.addWidget(self.trophy_group)

        right_col.addStretch()

        layout.addLayout(left_col, 1) # Left takes more space if needed, or equal
        layout.addLayout(right_col, 1)
    
    def _build_music_box_tab(self):
        from PyQt5.QtWidgets import QScrollArea, QWidget, QVBoxLayout, QFormLayout, QGroupBox, QCheckBox, QComboBox
        host = QScrollArea(); host.setWidgetResizable(True)
        content = QWidget(); lay = QVBoxLayout(content)

        grp = QGroupBox("Music Box Settings")
        form = QFormLayout(grp)

        self.music_box_enable_check = QCheckBox("Enable Music Box")
        self.music_box_enable_check.setChecked(
            self.current_settings.get('music_box_enabled', False))
        form.addRow(self.music_box_enable_check)

        self.music_box_interval_combo = QComboBox()
        self.music_box_interval_combo.addItems(["1", "3", "5", "10"])
        cur_interval = str(self.current_settings.get('music_box_interval', 5))
        idx = self.music_box_interval_combo.findText(cur_interval)
        self.music_box_interval_combo.setCurrentIndex(idx if idx >= 0 else 1)
        form.addRow("Play every (minutes):", self.music_box_interval_combo)

        self.music_box_volume_combo = QComboBox()
        self.music_box_volume_combo.addItems(["10", "20", "30", "40", "50", "60"])
        cur_vol = str(self.current_settings.get('music_box_volume', 30))
        vidx = self.music_box_volume_combo.findText(cur_vol)
        self.music_box_volume_combo.setCurrentIndex(vidx if vidx >= 0 else 2)
        form.addRow("Volume:", self.music_box_volume_combo)

        self.music_box_source_combo = QComboBox()
        self.music_box_source_combo.addItems(["Both", "MIDI (in IDX)", "User Files"])
        cur_source = self.current_settings.get('music_box_source', 'Both')
        sidx = self.music_box_source_combo.findText(cur_source)
        self.music_box_source_combo.setCurrentIndex(sidx if sidx >= 0 else 0)
        form.addRow("Playback Source:", self.music_box_source_combo)

        info = QLabel(
            "• Both: picks randomly from IDX MIDI songs AND your User Files.\n"
            "• MIDI (in IDX): only plays MIDI songs from the loaded song database.\n"
            "• User Files: only plays files from your configured User Content folder.\n\n"
            "User Files folder is set in the User Content settings tab.\n"
            "Any keypress or song play will stop Music Box automatically."
        )
        info.setWordWrap(True)
        info.setStyleSheet("color: #aaaaaa; font-size: 11px;")
        form.addRow(info)

        lay.addWidget(grp)
        lay.addStretch()
        host.setWidget(content)
        return host
        
    def setup_metadata_tab(self):
        # Attach layout to the content widget (self.metadata_content), not the tab wrapper
        metadata_layout = QVBoxLayout(self.metadata_content)

        # Title Group
        self.meta_title_group = QGroupBox("Title Settings")
        meta_title_form = QFormLayout(self.meta_title_group)

        # Font / Size / Alignment share one row (compact, matches Singer/Others)
        title_font_row = QHBoxLayout()
        self.meta_title_font_combo = QFontComboBox()
        self.meta_title_font_combo.setCurrentFont(QFont(self.current_settings.get('metadata_title_font_family', get_default_ui_font_family())))
        title_font_row.addWidget(self.meta_title_font_combo, 1)
        self.meta_title_size_spin = QSpinBox()
        self.meta_title_size_spin.setRange(8, 300)
        self.meta_title_size_spin.setValue(int(self.current_settings.get('metadata_title_size', 55)))
        self.meta_title_size_spin.setSuffix(" pt")
        self.meta_title_size_spin.setMaximumWidth(90)
        title_font_row.addWidget(QLabel("Size:"))
        title_font_row.addWidget(self.meta_title_size_spin)
        self.meta_title_align_combo = QComboBox()
        self.meta_title_align_combo.addItems(["Center", "Left", "Right"])
        self.meta_title_align_combo.setCurrentText(self.current_settings.get('metadata_title_align', 'Center'))
        self.meta_title_align_combo.setMaximumWidth(110)
        title_font_row.addWidget(QLabel("Alignment:"))
        title_font_row.addWidget(self.meta_title_align_combo)
        meta_title_form.addRow("Font:", title_font_row)

        color_row = QHBoxLayout()
        self.meta_title_color_label = QLabel("Text Color:")
        self.meta_title_color_btn = QPushButton()
        self.meta_title_color_btn.clicked.connect(lambda: self.pick_dynamic_color('metadata_title_color'))
        self.update_color_button(self.meta_title_color_btn, self.metadata_title_color)
        color_row.addWidget(self.meta_title_color_label)
        color_row.addWidget(self.meta_title_color_btn)

        self.meta_title_outline_btn = QPushButton()
        self.meta_title_outline_btn.clicked.connect(lambda: self.pick_dynamic_color('metadata_title_outline_color'))
        self.update_color_button(self.meta_title_outline_btn, self.metadata_title_outline_color)
        color_row.addWidget(QLabel("Outline Color:"))
        color_row.addWidget(self.meta_title_outline_btn)

        # Added Checkbox for Random Colors
        self.meta_title_random_check = QCheckBox("Randomize Colors")
        self.meta_title_random_check.setChecked(bool(self.current_settings.get('metadata_title_random_colors', False)))
        color_row.addWidget(self.meta_title_random_check)

        meta_title_form.addRow(color_row)

        # Fixed text color is irrelevant once randomized — hide it while
        # Randomize Colors is checked (outline stays, it still applies).
        def _sync_title_random_visibility(checked):
            self.meta_title_color_label.setVisible(not checked)
            self.meta_title_color_btn.setVisible(not checked)
        self.meta_title_random_check.toggled.connect(_sync_title_random_visibility)
        _sync_title_random_visibility(self.meta_title_random_check.isChecked())

        thick_row = QHBoxLayout()
        self.meta_title_outline_thick_spin = QSpinBox()
        self.meta_title_outline_thick_spin.setRange(0, 20)
        self.meta_title_outline_thick_spin.setValue(int(self.current_settings.get('metadata_title_outline_thickness', 3)))
        self.meta_title_outline_thick_spin.setSuffix(" px")
        thick_row.addWidget(QLabel("Outline Thickness:"))
        thick_row.addWidget(self.meta_title_outline_thick_spin)

        self.meta_title_glow_check = QCheckBox("Enable Glow")
        self.meta_title_glow_check.setChecked(bool(self.current_settings.get('metadata_title_glow', False)))
        thick_row.addWidget(self.meta_title_glow_check)

        self.meta_title_glow_strength_spin = QSpinBox()  # Added
        self.meta_title_glow_strength_spin.setRange(1, 20)
        self.meta_title_glow_strength_spin.setValue(int(self.current_settings.get('metadata_title_glow_strength', 5)))
        thick_row.addWidget(QLabel("Glow Strength:"))
        thick_row.addWidget(self.meta_title_glow_strength_spin)

        meta_title_form.addRow(thick_row)

        # LICENSE RESTRICTION
        self.meta_title_group.setEnabled(self.is_licensed)

        # Singer Group
        self.meta_singer_group = QGroupBox("Singer Settings")
        meta_singer_form = QFormLayout(self.meta_singer_group)

        singer_font_row = QHBoxLayout()
        self.meta_singer_font_combo = QFontComboBox()
        self.meta_singer_font_combo.setCurrentFont(QFont(self.current_settings.get('metadata_singer_font_family', get_default_ui_font_family())))
        singer_font_row.addWidget(self.meta_singer_font_combo, 1)
        self.meta_singer_size_spin = QSpinBox()
        self.meta_singer_size_spin.setRange(8, 300)
        self.meta_singer_size_spin.setValue(int(self.current_settings.get('metadata_singer_size', 30)))
        self.meta_singer_size_spin.setSuffix(" pt")
        self.meta_singer_size_spin.setMaximumWidth(90)
        singer_font_row.addWidget(QLabel("Size:"))
        singer_font_row.addWidget(self.meta_singer_size_spin)

        self.meta_singer_align_combo = QComboBox()
        self.meta_singer_align_combo.addItems(["Center", "Left", "Right", "Bottom Center", "Bottom Left", "Bottom Right"])

        # FIX: Explicitly find and set index to ensure it sticks
        singer_align_val = self.current_settings.get('metadata_singer_align', 'Center')
        singer_align_idx = self.meta_singer_align_combo.findText(singer_align_val)
        if singer_align_idx >= 0:
            self.meta_singer_align_combo.setCurrentIndex(singer_align_idx)
        else:
             self.meta_singer_align_combo.setCurrentText("Center")
        self.meta_singer_align_combo.setMaximumWidth(130)
        singer_font_row.addWidget(QLabel("Alignment:"))
        singer_font_row.addWidget(self.meta_singer_align_combo)
        meta_singer_form.addRow("Font:", singer_font_row)

        singer_color_row = QHBoxLayout()
        self.meta_singer_color_label = QLabel("Text Color:")
        self.meta_singer_color_btn = QPushButton()
        self.meta_singer_color_btn.clicked.connect(lambda: self.pick_dynamic_color('metadata_singer_color'))
        self.update_color_button(self.meta_singer_color_btn, self.metadata_singer_color)
        singer_color_row.addWidget(self.meta_singer_color_label)
        singer_color_row.addWidget(self.meta_singer_color_btn)

        self.meta_singer_outline_btn = QPushButton()
        self.meta_singer_outline_btn.clicked.connect(lambda: self.pick_dynamic_color('metadata_singer_outline_color'))
        self.update_color_button(self.meta_singer_outline_btn, self.metadata_singer_outline_color)
        singer_color_row.addWidget(QLabel("Outline Color:"))
        singer_color_row.addWidget(self.meta_singer_outline_btn)

        # Random Colors (matches Title Settings)
        self.meta_singer_random_check = QCheckBox("Randomize Colors")
        self.meta_singer_random_check.setChecked(bool(self.current_settings.get('metadata_singer_random_colors', False)))
        singer_color_row.addWidget(self.meta_singer_random_check)

        meta_singer_form.addRow(singer_color_row)

        # Fixed text color is irrelevant once randomized — hide it (outline stays).
        def _sync_singer_random_visibility(checked):
            self.meta_singer_color_label.setVisible(not checked)
            self.meta_singer_color_btn.setVisible(not checked)
        self.meta_singer_random_check.toggled.connect(_sync_singer_random_visibility)
        _sync_singer_random_visibility(self.meta_singer_random_check.isChecked())

        singer_thick_row = QHBoxLayout()
        self.meta_singer_outline_thick_spin = QSpinBox()
        self.meta_singer_outline_thick_spin.setRange(0, 20)
        self.meta_singer_outline_thick_spin.setValue(int(self.current_settings.get('metadata_singer_outline_thickness', 2)))
        self.meta_singer_outline_thick_spin.setSuffix(" px")
        singer_thick_row.addWidget(QLabel("Outline Thickness:"))
        singer_thick_row.addWidget(self.meta_singer_outline_thick_spin)

        self.meta_singer_glow_check = QCheckBox("Enable Glow")
        self.meta_singer_glow_check.setChecked(bool(self.current_settings.get('metadata_singer_glow', False)))
        singer_thick_row.addWidget(self.meta_singer_glow_check)

        self.meta_singer_glow_strength_spin = QSpinBox()  # Added
        self.meta_singer_glow_strength_spin.setRange(1, 20)
        self.meta_singer_glow_strength_spin.setValue(int(self.current_settings.get('metadata_singer_glow_strength', 5)))
        singer_thick_row.addWidget(QLabel("Glow Strength:"))
        singer_thick_row.addWidget(self.meta_singer_glow_strength_spin)

        meta_singer_form.addRow(singer_thick_row)

        # LICENSE RESTRICTION
        self.meta_singer_group.setEnabled(self.is_licensed)

        # Title & Singer side by side (2 columns)
        _title_singer_row = QHBoxLayout()
        _title_singer_row.addWidget(self.meta_title_group, 1)
        _title_singer_row.addWidget(self.meta_singer_group, 1)
        metadata_layout.addLayout(_title_singer_row)

        # Info Group (@l / @m) — a.k.a. "Composers" / Others
        self.meta_info_group = QGroupBox("Lyrics/Writer & Music/Composer Settings (@l, @m)")
        self.meta_info_group.setCheckable(True)
        self.meta_info_group.setChecked(bool(self.current_settings.get('show_metadata_info', True)))
        self.meta_info_check = self.meta_info_group

        _meta_info_outer = QVBoxLayout(self.meta_info_group)
        _meta_info_outer.setContentsMargins(9, 6, 9, 2)
        # Controls live in a content widget so unchecking the group hides
        # them entirely (collapsing to just the title bar) instead of only
        # greying them out.
        self._meta_info_content = QWidget()
        meta_info_form = QFormLayout(self._meta_info_content)
        meta_info_form.setContentsMargins(0, 0, 0, 0)

        info_font_row = QHBoxLayout()
        self.meta_info_font_combo = QFontComboBox()
        self.meta_info_font_combo.setCurrentFont(QFont(self.current_settings.get('metadata_info_font_family', get_default_ui_font_family())))
        info_font_row.addWidget(self.meta_info_font_combo, 1)
        self.meta_info_size_spin = QSpinBox()
        self.meta_info_size_spin.setRange(8, 300)
        self.meta_info_size_spin.setValue(int(self.current_settings.get('metadata_info_size', 24)))
        self.meta_info_size_spin.setSuffix(" pt")
        self.meta_info_size_spin.setMaximumWidth(90)
        info_font_row.addWidget(QLabel("Size:"))
        info_font_row.addWidget(self.meta_info_size_spin)
        self.meta_info_align_combo = QComboBox()
        self.meta_info_align_combo.addItems(["Center", "Left", "Right", "Bottom Center", "Bottom Left", "Bottom Right"])
        self.meta_info_align_combo.setCurrentText(self.current_settings.get('metadata_info_align', 'Bottom Center'))
        self.meta_info_align_combo.setMaximumWidth(130)
        info_font_row.addWidget(QLabel("Alignment:"))
        info_font_row.addWidget(self.meta_info_align_combo)
        meta_info_form.addRow("Font:", info_font_row)

        info_color_row = QHBoxLayout()
        self.meta_info_color_label = QLabel("Text Color:")
        info_color_row.addWidget(self.meta_info_color_label)
        self.meta_info_color_btn = QPushButton()
        self.meta_info_color_btn.clicked.connect(lambda: self.pick_dynamic_color('metadata_info_color'))
        self.update_color_button(self.meta_info_color_btn, self.metadata_info_color)
        info_color_row.addWidget(self.meta_info_color_btn)

        self.meta_info_outline_btn = QPushButton()
        self.meta_info_outline_btn.clicked.connect(lambda: self.pick_dynamic_color('metadata_info_outline_color'))
        self.update_color_button(self.meta_info_outline_btn, self.metadata_info_outline_color)
        info_color_row.addWidget(QLabel("Outline Color:"))
        info_color_row.addWidget(self.meta_info_outline_btn)

        # Random Colors (matches Title/Singer Settings)
        self.meta_info_random_check = QCheckBox("Randomize Colors")
        self.meta_info_random_check.setChecked(bool(self.current_settings.get('metadata_info_random_colors', False)))
        info_color_row.addWidget(self.meta_info_random_check)

        meta_info_form.addRow(info_color_row)

        def _sync_info_random_visibility(checked):
            self.meta_info_color_label.setVisible(not checked)
            self.meta_info_color_btn.setVisible(not checked)
        self.meta_info_random_check.toggled.connect(_sync_info_random_visibility)
        _sync_info_random_visibility(self.meta_info_random_check.isChecked())

        info_thick_row = QHBoxLayout()
        self.meta_info_outline_thick_spin = QSpinBox()
        self.meta_info_outline_thick_spin.setRange(0, 20)
        self.meta_info_outline_thick_spin.setValue(int(self.current_settings.get('metadata_info_outline_thickness', 2)))
        self.meta_info_outline_thick_spin.setSuffix(" px")
        info_thick_row.addWidget(QLabel("Outline Thickness:"))
        info_thick_row.addWidget(self.meta_info_outline_thick_spin)

        self.meta_info_glow_check = QCheckBox("Enable Glow")
        self.meta_info_glow_check.setChecked(bool(self.current_settings.get('metadata_info_glow', False)))
        info_thick_row.addWidget(self.meta_info_glow_check)

        self.meta_info_glow_strength_spin = QSpinBox()  # Added
        self.meta_info_glow_strength_spin.setRange(1, 20)
        self.meta_info_glow_strength_spin.setValue(int(self.current_settings.get('metadata_info_glow_strength', 5)))
        info_thick_row.addWidget(QLabel("Glow Strength:"))
        info_thick_row.addWidget(self.meta_info_glow_strength_spin)

        meta_info_form.addRow(info_thick_row)
        _meta_info_outer.addWidget(self._meta_info_content)

        def _sync_meta_info_content_visibility(checked):
            self._meta_info_content.setVisible(checked)
        self.meta_info_group.toggled.connect(_sync_meta_info_content_visibility)
        _sync_meta_info_content_visibility(self.meta_info_group.isChecked())

        # LICENSE RESTRICTION
        self.meta_info_group.setEnabled(self.is_licensed)

        # Banner Group
        self.banner_group = QGroupBox("Custom Background (Banner)")
        banner_form = QFormLayout(self.banner_group)
        self.meta_bg_mode_combo = QComboBox()
        self.meta_bg_mode_combo.addItems(["Single Image/GIF", "Image Folder"])
        # Load setting, default to Single
        self.meta_bg_mode_combo.setCurrentText(self.current_settings.get('metadata_bg_type', 'Single Image/GIF'))
        banner_form.addRow("Source Type:", self.meta_bg_mode_combo)
        banner_row = QHBoxLayout()
        self.meta_bg_path_edit = QLineEdit(self.current_settings.get('metadata_bg_path', ''))
        self.meta_bg_browse_btn = QPushButton("Browse...")
        self.meta_bg_browse_btn.clicked.connect(self.pick_metadata_bg)
        banner_row.addWidget(self.meta_bg_path_edit)
        banner_row.addWidget(self.meta_bg_browse_btn)
        
        banner_form.addRow("Path:", banner_row)
        banner_form.addRow(QLabel("Single: Displays one image or GIF.\nFolder: Cycles through all images in folder (mimics animated style)."))

        # LICENSE RESTRICTION
        self.banner_group.setEnabled(self.is_licensed)

        # Others (Composer) & Banner side by side (2 columns)
        _info_banner_row = QHBoxLayout()
        _info_banner_row.addWidget(self.meta_info_group, 1)
        _info_banner_row.addWidget(self.banner_group, 1)
        metadata_layout.addLayout(_info_banner_row)

        metadata_layout.addStretch()
    
    # Setting helper
    def update_4lines_ui_state(self, text):
        is_4lines = (text == "4 Lines")
        self.arrow_4lines_check.setEnabled(is_4lines)
        self.cd_placement_combo.setEnabled(is_4lines)
        self.cd_placement_label.setEnabled(is_4lines)
        
    def pick_metadata_bg(self):
        mode = self.meta_bg_mode_combo.currentText()
        if mode == "Image Folder":
            path = QFileDialog.getExistingDirectory(self, "Select Banner Image Folder", self.meta_bg_path_edit.text())
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Select Banner Image/GIF", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif);;All Files (*)")
        
        if path:
            self.meta_bg_path_edit.setText(path)

    def pick_trophy_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Trophy/Star Image", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif);;All Files (*)")
        if path:
            self.score_trophy_path.setText(path)

    def pick_score_bg_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select Score Background Image", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif);;All Files (*)")
        if path:
            self.score_bg_path.setText(path)

    def _start_camera_scan(self):
        """Launch a background thread to enumerate capture devices."""
        # Clean up any previous scanner
        if self._camera_scanner and self._camera_scanner.isRunning():
            self._camera_scanner.scan_done.disconnect()
            self._camera_scanner.quit()
            self._camera_scanner.wait(1000)
        self.bg_camera_combo.clear()
        self.bg_camera_combo.addItem("Scanning…", userData=-1)
        self.bg_camera_combo.setEnabled(False)
        self.bg_camera_refresh_btn.setEnabled(False)

        self._camera_scanner = _CameraScanner(max_test=6, parent=self)
        self._camera_scanner.scan_done.connect(self._on_camera_scan_done)
        self._camera_scanner.start()

    def _on_camera_scan_done(self, devices):
        """Called on the UI thread when _CameraScanner finishes."""
        self.bg_camera_combo.clear()
        saved_idx = int(self.current_settings.get('camera_device_index', 0))
        if devices:
            for dev_idx, label in devices:
                self.bg_camera_combo.addItem(label, userData=dev_idx)
            # Restore saved selection
            for row in range(self.bg_camera_combo.count()):
                if self.bg_camera_combo.itemData(row) == saved_idx:
                    self.bg_camera_combo.setCurrentIndex(row)
                    break
        else:
            if _HAVE_CV2_DIALOGS:
                self.bg_camera_combo.addItem("No cameras detected", userData=0)
            else:
                self.bg_camera_combo.addItem(f"Camera {saved_idx}", userData=saved_idx)
        self.bg_camera_combo.setEnabled(True)
        self.bg_camera_refresh_btn.setEnabled(True)

    def _refresh_camera_combo(self):
        """Re-scan for capture devices (async)."""
        self._start_camera_scan()

    def _on_bg_type_changed_for_camera(self, new_type):
        """
        Triggered when the user changes the BGV type combo.
        Only kick off a camera scan if:
          1. The user just selected "Camera", AND
          2. We haven't scanned yet (combo still shows the placeholder or
             has 0 real entries).
        This avoids probing camera indices — and lighting up the LED — on
        every Settings open when Camera BGV is not in use.
        """
        if new_type != "Camera":
            return
        # If the combo is already populated with real devices, do nothing
        first_data = self.bg_camera_combo.itemData(0)
        already_scanned = (
            self.bg_camera_combo.count() > 0
            and first_data != -1          # -1 == "Scanning…" placeholder
        )
        if not already_scanned:
            self._start_camera_scan()

    def update_bg_visibility(self):
        bg_type = self.bg_type_combo.currentText()
        if hasattr(self, 'bg_color_btn'):
            self.bg_color_btn.setVisible(bg_type == "Solid Color")
        if hasattr(self, 'bg_image_group'):
            self.bg_image_group.setVisible(bg_type == "Background Image")
        if hasattr(self, 'bg_video_group'):
            self.bg_video_group.setVisible(bg_type == "Background Video (Mixed)")
        if hasattr(self, 'bg_video_folder_group'):
            self.bg_video_folder_group.setVisible(bg_type == "Background Video (By Folders)")
        if hasattr(self, 'bg_camera_group'):
            self.bg_camera_group.setVisible(bg_type == "Camera")

    def update_score_bg_ui(self, mode_text):
        is_custom = (mode_text == "Custom Image")
        self.score_bg_path.setVisible(is_custom)
        self.score_bg_browse.setVisible(is_custom)
        self.score_bg_label.setVisible(is_custom)

    def add_background_videos(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Select Background Videos", "", "Videos (*.mp4 *.avi *.mkv);;All Files (*)")
        for p in paths:
            if p and not any(self.bg_video_list.item(i).text() == p for i in range(self.bg_video_list.count())):
                self.bg_video_list.addItem(p)

    def remove_selected_videos(self):
        selected = list(self.bg_video_list.selectedItems())
        for it in selected:
            row = self.bg_video_list.row(it)
            self.bg_video_list.takeItem(row)

    def add_background_video_folders(self):
        path = QFileDialog.getExistingDirectory(self, "Select Background Video Folder")
        if path and not any(self.bg_video_folder_list.item(i).text() == path for i in range(self.bg_video_folder_list.count())):
            self.bg_video_folder_list.addItem(path)

    def remove_selected_video_folders(self):
        selected = list(self.bg_video_folder_list.selectedItems())
        for it in selected:
            row = self.bg_video_folder_list.row(it)
            self.bg_video_folder_list.takeItem(row)

    def pick_idx_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Select MEGIDX/MEGMID/MEGVOL Folder", self.idx_folder_edit.text())
        if path:
            self.idx_folder_edit.setText(path)

    def pick_numbersound_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Select Number Sound Folder", self.numbersound_folder_edit.text())
        if path:
            self.numbersound_folder_edit.setText(path)

    def add_background_images(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Select Background Images", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif);;All Files (*)")
        for p in paths:
            if p and not any(self.bg_list.item(i).text() == p for i in range(self.bg_list.count())):
                self.bg_list.addItem(p)

    def remove_selected_backgrounds(self):
        selected = list(self.bg_list.selectedItems())
        for it in selected:
            row = self.bg_list.row(it)
            self.bg_list.takeItem(row)

    def closeEvent(self, event):
        """Stop any running preview timers before closing."""
        if hasattr(self, '_cd_anim_timer') and self._cd_anim_timer.isActive():
            self._cd_anim_timer.stop()
        if hasattr(self, '_anim_prev_widget'):
            self._anim_prev_widget.stop()
        super().closeEvent(event)

    def on_countdown_type_changed(self):
        selected_type = self.countdown_type_combo.currentText()
        show_text_size = (selected_type == "Default (Color Text)")
        show_image_size = (selected_type == "Sprites (Individual Images)" or selected_type == "Sprites (Stacked)")
        show_sprites = show_image_size
        show_stacked = (selected_type == "Sprites (Stacked)")
        for w in self.text_size_widgets:
            if isinstance(w, QWidget):
                w.setVisible(show_text_size)
        for w in self.image_size_widgets:
            if isinstance(w, QWidget):
                w.setVisible(show_image_size)
        for entry in self.sprite_widgets:
            row_label, row_layout, path_edit, browse_btn = entry[0], entry[1], entry[2], entry[3]
            thumb_lbl = entry[4] if len(entry) > 4 else None
            row_label.setVisible(show_sprites)
            path_edit.setVisible(show_sprites)
            browse_btn.setVisible(show_sprites)
            if thumb_lbl:
                thumb_lbl.setVisible(show_sprites)
        for w in self.stacked_widgets:
            if isinstance(w, QWidget):
                w.setVisible(show_stacked)

    def pick_sprite_file(self, state):
        path, _ = QFileDialog.getOpenFileName(self, f"Select Image for '{state}'", "", "Image files (*.png *.jpg *.bmp)")
        if path:
            self.sprite_path_edits[state].setText(path)
            self._refresh_cd_indiv_images()

    def _update_cd_preview(self):
        """Show/hide countdown preview widgets based on selected type."""
        selected_type = self.countdown_type_combo.currentText()
        is_indiv = (selected_type == "Sprites (Individual Images)")
        is_stacked = (selected_type == "Sprites (Stacked)")

        # Hide the whole panel for text mode
        self._cd_preview_panel.setVisible(is_indiv or is_stacked)

        # Hide text labels (no preview for text mode)
        for lbl in self._cd_text_labels:
            lbl.setVisible(False)

        # Individual mode: hide ALL frames — only the active one is shown during animation
        for frame in self._cd_indiv_frames:
            frame.setVisible(False)

        # Show/hide stacked frame
        self._cd_stacked_frame.setVisible(is_stacked)

        if is_indiv or is_stacked:
            self._refresh_cd_indiv_images()
            # Start animation — reset to digit 4 first
            self._cd_anim_digit = 4
            self._step_cd_anim()
            if not self._cd_anim_timer.isActive():
                self._cd_anim_timer.start()
        else:
            self._cd_anim_timer.stop()

    def _step_cd_anim(self):
        """Animate the countdown preview each tick."""
        selected_type = self.countdown_type_combo.currentText()
        is_indiv = (selected_type == "Sprites (Individual Images)")
        is_stacked = (selected_type == "Sprites (Stacked)")
        if not (is_indiv or is_stacked):
            self._cd_anim_timer.stop()
            return

        digit = self._cd_anim_digit  # 4, 3, 2, 1, 0
        digit_str = str(digit)
        active_color = "#ffeb3b"
        dim_color = "#aaaaaa"

        if is_stacked:
            # Stacked: all images visible, highlight the active one
            for key, display, img_lbl in self._cd_stacked_labels:
                is_active = (display == digit_str)
                if img_lbl.pixmap() and not img_lbl.pixmap().isNull():
                    border = "2px solid #ffeb3b" if is_active else "1px solid #444"
                    img_lbl.setStyleSheet(
                        f"color: {active_color if is_active else dim_color};"
                        f" font-size: 36px; font-weight: bold; background: transparent;"
                        f" border: {border}; border-radius: 3px;")
                else:
                    img_lbl.setStyleSheet(
                        f"color: {active_color if is_active else dim_color};"
                        f" font-size: {'44' if is_active else '36'}px; font-weight: bold;"
                        f" background: transparent;")

        elif is_indiv:
            # Individual: show ONLY the active frame, hide all others
            for i, (key, img_lbl) in enumerate(self._cd_indiv_labels):
                key_digit = "0" if "Go" in key else key
                is_active = (key_digit == digit_str)
                frame = self._cd_indiv_frames[i]
                frame.setVisible(is_active)
                if is_active:
                    # Style the active label — clean, no border needed since it's alone
                    if img_lbl.pixmap() and not img_lbl.pixmap().isNull():
                        img_lbl.setStyleSheet(
                            "background: transparent; border: none;")
                    else:
                        img_lbl.setStyleSheet(
                            f"color: {active_color}; font-size: 56px; font-weight: bold;"
                            f" background: transparent; border: none;")

        # Advance digit: 4 → 3 → 2 → 1 → 0 → 4 ...
        self._cd_anim_digit = self._cd_anim_digit - 1 if self._cd_anim_digit > 0 else 4

    def _refresh_cd_indiv_images(self):
        """Load actual images from sprite path edits into both preview modes."""
        for key, img_lbl in self._cd_indiv_labels:
            self._load_sprite_into_label(key, img_lbl, 100)  # larger — shown one at a time
        for key, display, img_lbl in self._cd_stacked_labels:
            self._load_sprite_into_label(key, img_lbl, 86, fallback_text=display)
        for state, thumb_lbl in getattr(self, 'sprite_inline_previews', {}).items():
            path_edit = self.sprite_path_edits.get(state)
            path_text = path_edit.text().strip() if path_edit else ""
            if path_text and os.path.isfile(path_text):
                pix = QPixmap(path_text)
                if not pix.isNull():
                    scaled = pix.scaled(50, 50, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    thumb_lbl.setPixmap(scaled)
                    thumb_lbl.setText("")
                    thumb_lbl.setStyleSheet(
                        "border: 1px solid #666; border-radius: 2px; background: #111;")
                    continue
            thumb_lbl.setPixmap(QPixmap())
            fallback = {"4": "4", "3": "3", "2": "2", "1": "1", "Go (optional)": "0"}.get(state, "?")
            thumb_lbl.setText(fallback)
            thumb_lbl.setStyleSheet(
                "border: 1px solid #999; border-radius: 2px; background: #222;"
                " color: #888; font-size: 9px;")

    def _load_sprite_into_label(self, key, img_lbl, size, fallback_text=None):
        """Load a sprite image into a QLabel, falling back to digit text if missing."""
        path = self.sprite_path_edits.get(key, None)
        path_text = path.text().strip() if path else ""
        if path_text and os.path.isfile(path_text):
            pix = QPixmap(path_text)
            if not pix.isNull():
                scaled = pix.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                img_lbl.setPixmap(scaled)
                img_lbl.setText("")
                img_lbl.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
                img_lbl.setStyleSheet("background: transparent; border: none;")
                return
        if fallback_text is None:
            fallback_text = {"4": "4", "3": "3", "2": "2", "1": "1", "Go (optional)": "0"}.get(key, "?")
        img_lbl.setPixmap(QPixmap())
        img_lbl.setText(fallback_text)
        img_lbl.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        img_lbl.setStyleSheet(
            "color: white; font-size: 28px; font-weight: bold;"
            " background: transparent; border: none;")

    # ── Outline color helpers ────────────────────────────────────────────────
    def _darker_of(self, color: QColor, factor: int = 140) -> QColor:
        """Return a darker version of *color* using HSV value scaling."""
        h, s, v, a = color.getHsv()
        v = max(0, int(v * 100 / factor))
        return QColor.fromHsv(h, s, v, a)

    def _preview_random_base(self, reroll: bool = False) -> QColor:
        """Cached random *light* base colour used only for the live previews."""
        if reroll or getattr(self, '_prev_rand_base', None) is None:
            import random as _r
            self._prev_rand_base = QColor.fromHsv(_r.randint(0, 359), _r.randint(60, 140), 255)
        return self._prev_rand_base

    def _darken_random_outlines(self, base_oc, hl_oc, base_col, hl_col,
                                base_is_random, hl_is_random):
        """If 'Darker Outline from Random Colors' is on, replace the outline of
        each randomised part with a darker shade of its own colour."""
        if not self.random_outline_darker_check.isChecked():
            return base_oc, hl_oc
        if base_is_random:
            base_oc = self._darker_of(base_col, 200)
        if hl_is_random:
            hl_oc = self._darker_of(hl_col, 200)
        return base_oc, hl_oc

    def _resolve_outline_colors(self):
        """Return (base_outline_QColor, hi_outline_QColor) from current combo state."""
        base_text = self.outline_base_combo.currentText()
        hi_text   = self.outline_hi_combo.currentText()

        if base_text == "Custom…":
            base_col = self.outline_base_custom_color
        elif base_text == "Same as Highlight (Darker)":
            # Derive from the currently active highlight color
            if self.random_highlight_check.isChecked():
                hl = self.current_highlight_color
            else:
                hl = self.current_highlight_color
            base_col = self._darker_of(hl, 140)
        else:
            base_col = self.outline_color_map.get(base_text, QColor("#000000"))

        if hi_text == "Custom…":
            hi_col = self.outline_hi_custom_color
        else:
            hi_col = self.outline_color_map.get(hi_text, QColor("#ffffff"))

        return base_col, hi_col

    def _pick_outline_base_custom_color(self):
        color = QColorDialog.getColor(self.outline_base_custom_color, self,
                                      "Select Base Outline Color")
        if color.isValid():
            self.outline_base_custom_color = color
            self.update_color_button(self.outline_base_custom_btn, color)
            if hasattr(self, '_update_lyr_preview'):
                self._update_lyr_preview()
            if hasattr(self, '_sync_anim_preview'):
                self._sync_anim_preview()

    def _pick_outline_hi_custom_color(self):
        color = QColorDialog.getColor(self.outline_hi_custom_color, self,
                                      "Select Highlight Outline Color")
        if color.isValid():
            self.outline_hi_custom_color = color
            self.update_color_button(self.outline_hi_custom_btn, color)
            if hasattr(self, '_update_lyr_preview'):
                self._update_lyr_preview()
            if hasattr(self, '_sync_anim_preview'):
                self._sync_anim_preview()

    def update_color_button(self, button: QPushButton, color: QColor):
        button.setText(color.name())
        brightness = (color.red() * 299 + color.green() * 587 + color.blue() * 114) / 1000
        text_color = "black" if brightness > 128 else "white"
        button.setStyleSheet(f"background-color: {color.name()}; color: {text_color}; padding: 2px;")
        button.setFixedHeight(22)

    def pick_base_color(self):
        color = QColorDialog.getColor(self.current_base_color, self, "Select Base Text Color")
        if color.isValid():
            self.current_base_color = color
            self.update_color_button(self.base_color_btn, self.current_base_color)
            if hasattr(self, '_update_lyr_preview'):
                self._update_lyr_preview()
            if hasattr(self, '_sync_anim_preview'):
                self._sync_anim_preview()

    def pick_highlight_color(self):
        color = QColorDialog.getColor(self.current_highlight_color, self, "Select Default Highlight Color")
        if color.isValid():
            self.current_highlight_color = color
            self.update_color_button(self.highlight_color_btn, self.current_highlight_color)
            if hasattr(self, '_update_lyr_preview'):
                self._update_lyr_preview()
            if hasattr(self, '_sync_anim_preview'):
                self._sync_anim_preview()

    def pick_speaker_color(self, tag):
        if tag == 'm': initial_color, button = self.speaker_m_color, self.speaker_m_btn
        elif tag == 'w': initial_color, button = self.speaker_w_color, self.speaker_w_btn
        elif tag == 'c': initial_color, button = self.speaker_c_color, self.speaker_c_btn
        else: return
        color = QColorDialog.getColor(initial_color, self, f"Select @{tag} Highlight Color")
        if color.isValid():
            if tag == 'm': self.speaker_m_color = color
            elif tag == 'w': self.speaker_w_color = color
            elif tag == 'c': self.speaker_c_color = color
            self.update_color_button(button, color)
            if hasattr(self, '_update_speaker_colors_btn_preview'):
                self._update_speaker_colors_btn_preview()

    def _pick_speaker_hl_outline_custom_color(self):
        color = QColorDialog.getColor(self.speaker_hl_outline_custom_color, self,
                                      "Select Speaker Highlight Outline Color")
        if color.isValid():
            self.speaker_hl_outline_custom_color = color
            self.update_color_button(self.speaker_hl_outline_custom_btn, color)

    def pick_bg_color(self):
        color = QColorDialog.getColor(self.current_bg_color, self, "Select Background Color")
        if color.isValid():
            self.current_bg_color = color
            self.update_color_button(self.bg_color_btn, self.current_bg_color)

    def pick_dynamic_color(self, color_attr_name: str):
        """Helper for dynamic color pickers across all score modes and UI."""
        # Safe fallback so picking never crashes if attr not yet initialized
        initial_color = getattr(self, color_attr_name, QColor('#ffffff'))
        if not isinstance(initial_color, QColor):
            initial_color = QColor('#ffffff')
        title = f"Select {color_attr_name.replace('_', ' ').title()}"

        # Map attributes to buttons
        btn_map = {
            'idle_text_color': self.idle_text_color_btn,
            'idle_code_color': self.idle_code_color_btn,
            'idle_title_color': self.idle_title_color_btn,
            'queue_text_color': self.queue_text_color_btn,
            'current_title_color': self.current_title_color_btn,
            'playback_input_color': self.playback_input_color_btn,
            'main_glow_color': self.main_glow_color_btn,
            'song_outline_color': self.song_outline_color_btn,
            'song_code_outline_color': self.song_code_outline_color_btn,
            'song_title_outline_color': self.song_title_outline_color_btn,
            'queue_list_outline_color': self.queue_list_outline_color_btn,
            'current_title_outline_color': self.current_title_outline_color_btn,
            'current_playback_outline_color': self.current_playback_outline_color_btn,
            'lyric_shadow_color': self.lyric_shadow_color_btn,
            # Metadata Colors
            'metadata_title_color': self.meta_title_color_btn,
            'metadata_title_outline_color': self.meta_title_outline_btn,
            'metadata_singer_color': self.meta_singer_color_btn,
            'metadata_singer_outline_color': self.meta_singer_outline_btn,
            'metadata_info_color': self.meta_info_color_btn,
            'metadata_info_outline_color': self.meta_info_outline_btn,
            # Score Colors
            'score_num_color': self.score_num_color_btn,
            'score_num_glow_color': self.score_num_glow_color_btn,
            'score_num_outline_color': self.score_num_outline_color_btn,
            'score_trophy_color': self.score_trophy_color_btn,
            'score_greeting_color': self.score_greeting_color_btn,
            'score_greeting_outline_color': self.score_greeting_outline_color_btn,
            # Score Mode — New
            'score_new_num_color':      self.score_new_num_color_btn,
            'score_new_greeting_color': self.score_new_greeting_color_btn,
            'score_new_accent_color':   self.score_new_accent_color_btn,
            'score_new_bg_color':       self.score_new_bg_color_btn,
            # Score Mode — Lotto
            'score_lotto_ball_color':   self.score_lotto_ball_color_btn,
            'score_lotto_ring_color':   self.score_lotto_ring_color_btn,
            'score_lotto_num_color':    self.score_lotto_num_color_btn,
            # Score Mode — Mega
            'score_mega_num_color':         self.score_mega_color1_btn,
            'score_mega_num_color2':        self.score_mega_color2_btn,
            'score_mega_num_outline_color': self.score_mega_outline_color_btn,
            'score_mega_greeting_color':    self.score_mega_greeting_color_btn,
            'idle_glow_color': self.idle_glow_color_btn,
            'idle_greeting_1_color': self.idle_greet_1_color_btn,
            'idle_greeting_2_color': self.idle_greet_2_color_btn,
            'info_playing_color': self.info_playing_color_btn,
            'info_next_color': self.info_next_color_btn,
            'interlude_outline_color': self.interlude_outline_btn,
            'interlude_glow_color': self.interlude_glow_btn,
            'score_greeting_glow_color': self.score_greet_glow_btn,
        }

        btn = btn_map.get(color_attr_name)
        if not btn:
            btn = getattr(self, color_attr_name + '_btn', None)
        if not btn:
            return

        # Enable alpha channel for shadow color
        options = QColorDialog.ColorDialogOptions()
        if color_attr_name == 'lyric_shadow_color':
            options |= QColorDialog.ShowAlphaChannel

        color = QColorDialog.getColor(initial_color, self, title, options)
        if color.isValid():
            setattr(self, color_attr_name, color)
            self.update_color_button(btn, color)

    # Interlude Helpers
    def update_interlude_ui(self, type_text=None):
        if not type_text:
            type_text = self.interlude_type_combo.currentText()

        is_text = (type_text == "Text")
        # CHANGED: Check if it's either Image mode
        is_image_mode = (type_text == "Image" or type_text == "Image Folder")

        # Show/Hide Text widgets
        self.interlude_text_edit.setVisible(is_text)
        self.interlude_text_label.setVisible(is_text)
        self.interlude_font_combo.setVisible(is_text)
        self.interlude_font_label.setVisible(is_text)
        self.interlude_size_spin.setVisible(is_text)
        self.interlude_size_label.setVisible(is_text)
        self.interlude_color_btn.setVisible(is_text)
        self.interlude_color_label.setVisible(is_text)
        self.interlude_outline_label.setVisible(is_text)
        self.interlude_outline_btn.setVisible(is_text)
        self.interlude_glow_layout_w.setVisible(is_text)

        # Show/Hide Image widgets
        self.interlude_img_path.setVisible(is_image_mode)
        self.interlude_browse_btn.setVisible(is_image_mode)
        
        # CHANGED: Update Label based on type
        if type_text == "Image Folder":
            self.interlude_img_label.setText("Folder Path:")
        else:
            self.interlude_img_label.setText("Image Path:")
            
        self.interlude_img_label.setVisible(is_image_mode)

    def pick_interlude_color(self):
        color = QColorDialog.getColor(self.interlude_color_val, self, "Select Interlude Text Color")
        if color.isValid():
            self.interlude_color_val = color
            self.update_color_button(self.interlude_color_btn, color)

    def pick_interlude_image(self):
        # CHANGED: Logic to pick Folder or File
        current_type = self.interlude_type_combo.currentText()
        
        if current_type == "Image Folder":
            path = QFileDialog.getExistingDirectory(self, "Select Interlude Image Folder", self.interlude_img_path.text())
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Select Interlude Image", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif);;All Files (*)")
            
        if path:
            self.interlude_img_path.setText(path)

    def _do_backup_config(self):
        """Backup settings, rankings, newsongs, and bassmidi config into a single .megabak zip archive."""
        import zipfile, datetime as _dt

        # Paths that live in the user's home directory (writable without UAC elevation).
        # NOTE: SETTINGS_PATH points to Program Files (read-only on most systems) and is
        #       NOT used here. The app's actual runtime settings file is ~/megaoke.json,
        #       which is what save_config() / load_config() / config_path() use.
        _home = os.path.expanduser("~")
        user_settings_path  = os.path.join(_home, "megaoke.json")
        user_bassmidi_path  = os.path.join(_home, "bassmidi_config.json")

        # Ask user where to save — start in their Documents folder for convenience
        documents_dir = os.path.join(_home, "Documents")
        if not os.path.isdir(documents_dir):
            documents_dir = _home
        default_name = os.path.join(
            documents_dir,
            f"MegaOke_Backup_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.megabak"
        )
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Backup", default_name,
            "MegaOke Backup (*.megabak);;All Files (*)"
        )
        if not path:
            return

        # --- Flush the current dialog settings to disk before zipping ---
        # Writes to ~/megaoke.json — same writable path the app always uses.
        try:
            current_settings = self.get_settings()
            with open(user_settings_path, 'w', encoding='utf-8') as f:
                json.dump(current_settings, f, indent=2)
        except Exception as _e:
            QMessageBox.warning(self, "Backup Warning",
                                f"Could not pre-save current settings:\n{_e}\n\n"
                                "Backup will use the previously saved settings file (if any).")

        files_to_backup = {
            "settings.json":       user_settings_path,   # ~/megaoke.json
            "bassmidi_config.json": user_bassmidi_path,  # ~/bassmidi_config.json
            "rankings.json":       RANKING_PATH,
            "newsong.lst":         NEW_SONGS_PATH,
        }

        backed_up = []
        missing   = []

        try:
            with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
                for arcname, src in files_to_backup.items():
                    if os.path.exists(src):
                        zf.write(src, arcname)
                        backed_up.append(arcname)
                    else:
                        missing.append(arcname)

            msg = "Backup saved successfully!\n\nIncluded:\n" + "\n".join(f"  ✔ {f}" for f in backed_up)
            if missing:
                msg += "\n\nNot found (skipped):\n" + "\n".join(f"  – {f}" for f in missing)
            msg += f"\n\nSaved to:\n  {path}"
            QMessageBox.information(self, "Backup Complete", msg)

        except Exception as e:
            QMessageBox.critical(self, "Backup Failed", f"Could not write backup file:\n{e}")

    def _do_restore_config(self):
        """Restore settings from a .megabak zip archive."""
        import zipfile

        _home = os.path.expanduser("~")
        user_settings_path  = os.path.join(_home, "megaoke.json")
        user_bassmidi_path  = os.path.join(_home, "bassmidi_config.json")

        # Start the open dialog in Documents for convenience
        documents_dir = os.path.join(_home, "Documents")
        if not os.path.isdir(documents_dir):
            documents_dir = _home

        path, _ = QFileDialog.getOpenFileName(
            self, "Open Backup", documents_dir,
            "MegaOke Backup (*.megabak);;All Files (*)"
        )
        if not path:
            return

        # Confirm before overwriting
        reply = QMessageBox.warning(
            self, "Restore Configuration",
            "This will overwrite your current settings, rankings, new songs list, "
            "and BassMIDI configuration with the contents of the selected backup.\n\n"
            "The application will need to be restarted after restoring.\n\n"
            "Continue?",
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel
        )
        if reply != QMessageBox.Yes:
            return

        dest_map = {
            "settings.json":       user_settings_path,   # → ~/megaoke.json
            "bassmidi_config.json": user_bassmidi_path,  # → ~/bassmidi_config.json
            "rankings.json":       RANKING_PATH,
            "newsong.lst":         NEW_SONGS_PATH,
        }

        restored = []
        skipped  = []

        try:
            with zipfile.ZipFile(path, 'r') as zf:
                names_in_zip = zf.namelist()
                for arcname, dest in dest_map.items():
                    if arcname in names_in_zip:
                        dest_dir = os.path.dirname(dest)
                        if dest_dir:
                            os.makedirs(dest_dir, exist_ok=True)
                        with zf.open(arcname) as src_f, open(dest, 'wb') as dst_f:
                            dst_f.write(src_f.read())
                        restored.append(arcname)
                    else:
                        skipped.append(arcname)

            msg = "Restore complete!\n\nRestored:\n" + "\n".join(f"  ✔ {f}" for f in restored)
            if skipped:
                msg += "\n\nNot in backup (skipped):\n" + "\n".join(f"  – {f}" for f in skipped)
            msg += "\n\nPlease restart MegaOke for all changes to take effect."
            QMessageBox.information(self, "Restore Complete", msg)

        except zipfile.BadZipFile:
            QMessageBox.critical(self, "Restore Failed",
                                 "The selected file is not a valid MegaOke backup.")
        except Exception as e:
            QMessageBox.critical(self, "Restore Failed", f"Could not restore backup:\n{e}")

    def show_about_dialog(self):
        """Displays the application's About box with the hidden Easter Egg."""
        dlg = AboutDialog(self)
        dlg.exec_()

    def show_changelog_dialog(self):
        """Opens the read-only Changelogs viewer (renders Changelogs.md)."""
        dlg = ChangelogDialog(self)
        dlg.exec_()

    def _open_key_shortcuts_dialog(self):
        """
        Opens the standalone Key Shortcuts dialog. The action registry is
        sourced from the main window (KaraokeApp.KEY_BINDING_ACTIONS) to
        avoid a circular import between ui_dialogs.py and megaoke.py.
        Bindings the user OKs are merged into self.current_settings right
        away (so a re-open of this sub-tab reflects the change) and are
        also folded into get_settings()'s return value when this whole
        Settings dialog is saved.
        """
        main_window = self.parent()
        actions = getattr(main_window, "KEY_BINDING_ACTIONS", None)
        if not actions:
            QMessageBox.warning(self, "Unavailable",
                                 "Key shortcut definitions could not be found.")
            return

        # Merge any not-yet-saved pending bindings on top of current_settings
        # so reopening the dialog mid-session shows the latest edits.
        merged_settings = dict(self.current_settings)
        merged_settings.update(self._pending_key_bindings)

        dlg = KeyShortcutsDialog(self, actions=actions, current_settings=merged_settings)
        if dlg.exec_() == QDialog.Accepted:
            new_bindings = dlg.get_settings()
            self._pending_key_bindings.update(new_bindings)
            self.current_settings.update(new_bindings)

    def get_settings(self):
        def color_to_str(c): return c.name(QColor.HexArgb) if isinstance(c, QColor) else c

        mute_states = [cb.isChecked() for cb in self.mute_checkboxes]
        lock_states = [cb.isChecked() for cb in self.lock_checkboxes]
        transpose_val = self.transpose_value

        final_mutes = [False] * 32
        final_locks = [False] * 32

        # Read from UI (which might have 16 or 32 boxes)
        for i, cb in enumerate(self.mute_checkboxes):
            final_mutes[i] = cb.isChecked()
        for i, cb in enumerate(self.lock_checkboxes):
            final_locks[i] = cb.isChecked()

        new_menu_font = QFont(
            self.menu_font_combo.currentFont().family(),
            self.menu_font_size_spin.value()
        )

        # --- FIX START: Detect active mode to save the correct checkboxes ---
        # The 'hasattr' check fails because folder widgets exist even when hidden.
        # We must check the Combo Box text to know which tab the user is actually using.
        current_bg_type = self.bg_type_combo.currentText()

        if current_bg_type == "Background Video (By Folders)":
            # User is in Folder mode -> Read Folder checkboxes
            val_random = self.bg_video_folder_random_check.isChecked()
            val_continuous = self.bg_video_folder_continuous_check.isChecked()
            val_loop = self.bg_video_folder_loop_check.isChecked()
        else:
            # User is in Mixed/Image/Solid mode -> Read the Standard/Mixed checkboxes
            val_random = self.bg_video_random_check.isChecked()
            val_continuous = self.bg_video_continuous_check.isChecked()
            val_loop = self.bg_video_loop_check.isChecked()
        # --- FIX END ---

        settings = {
            'lyric_display_mode': self.lyric_mode_combo.currentText(),
            'lyric_transition_mode': self.lyric_transition_combo.currentText(),
            'show_4lines_arrow': self.arrow_4lines_check.isChecked(),
            'countdown_4lines_placement': self.cd_placement_combo.currentText(),
            'h_align_mode': self.h_align_combo.currentText(),
            'lyric_margin_left': self.lyric_margin_left_spin.value(),
            'lyric_margin_right': self.lyric_margin_right_spin.value(),
            'v_align': self.v_align_combo.currentText(),
            'line_gap': self.line_gap_spin.value(),
            'lyric_vertical_offset': self.lyric_offset_spin.value(),
            'font_size': self.font_size_spin.value(),
            'font_style': self.font_style_combo.currentText(),
            'font_family': self.font_combo.currentFont().family(),
            'base_color': color_to_str(self.current_base_color),
            'highlight_color': color_to_str(self.current_highlight_color),
            'background_color': color_to_str(self.current_bg_color),
            'speaker_m_color': color_to_str(self.speaker_m_color),
            'speaker_w_color': color_to_str(self.speaker_w_color),
            'speaker_c_color': color_to_str(self.speaker_c_color),
            'speaker_hl_outline_mode': (
                'black' if self.speaker_hl_outline_combo.currentText() == 'Black'
                else 'super_light' if self.speaker_hl_outline_combo.currentText() == 'Same as Highlight (Super Light)'
                else 'custom' if self.speaker_hl_outline_combo.currentText() == 'Custom…'
                else 'white'
            ),
            'speaker_hl_outline_custom_color': color_to_str(self.speaker_hl_outline_custom_color),
            'outline_enabled': self.outline_group.isChecked(),
            'outline_thickness': self.outline_thick_spin.value(),
            'outline_base_mode': (
                'darker_highlight' if self.outline_base_combo.currentText() == "Same as Highlight (Darker)"
                else 'custom' if self.outline_base_combo.currentText() == "Custom…"
                else 'preset'
            ),
            'outline_base_color': color_to_str(self._resolve_outline_colors()[0]),
            'outline_base_custom_color': color_to_str(self.outline_base_custom_color),
            'outline_hi_mode': (
                'custom' if self.outline_hi_combo.currentText() == "Custom…"
                else 'preset'
            ),
            'outline_highlight_color': color_to_str(self._resolve_outline_colors()[1]),
            'outline_hi_custom_color': color_to_str(self.outline_hi_custom_color),

            'glow_enabled': self.glow_group.isChecked(),
            'glow_main_enabled': self.glow_main_check.isChecked(),
            'main_glow_color': color_to_str(self.main_glow_color),
            'glow_speaker_enabled': self.glow_speaker_check.isChecked(),
            'glow_strength': self.glow_strength_spin.value(),
            'font_smoothing': bool(self.font_smooth_checkbox.isChecked()),
            'interlude_hiding_enabled': self.interlude_hiding_check.isChecked(),
            'lyric_lookahead': self.lyric_lookahead_spin.value(),
            'romanization_font_size_percent': self.roman_size_spin.value(),
            'romanization_enabled': self.roman_enable_check.isChecked(),
            'ruby_enabled': self.ruby_enable_check.isChecked(), # Save new setting
            'romanization_position': self.roman_pos_combo.currentText(),

            # Lyric Shadow Box
            'lyric_shadow_enabled': self.lyric_shadow_group.isChecked(),
            'lyric_shadow_color': color_to_str(self.lyric_shadow_color),
            'lyric_shadow_radius': self.lyric_shadow_radius_spin.value(),

            'countdown_size_percent': self.countdown_size_spin.value(),
            'countdown_image_size_px': self.image_size_spin.value(),
            'countdown_type': self.countdown_type_combo.currentText(),
            'countdown_stacked_spacing': self.stacked_spacing_spin.value(),
            'midi_device': self.midi_device_combo.currentText(),
            'idx_folder_path': self.idx_folder_edit.text(),
            'numbersound_path': self.numbersound_folder_edit.text(),
            'user_content_path': self.user_content_edit.text(),

            # Scoring Mode as String
            'score_mode': self.score_mode_combo.currentText(),
            'score_difficulty': self.score_diff_combo.currentText(),
            'show_ranking_screen': self.show_ranking_check.isChecked(),
            'score_volume': self.score_volume_spin.value(),
            'startup_sound_enabled': self.startup_sound_check.isChecked(),
            'intro_volume': self.intro_volume_spin.value(),

            # Video Resolution
            'video_resolution': self.resolution_combo.currentText(),

            'bg_type': self.bg_type_combo.currentText(),
            'background_images': [self.bg_list.item(i).text() for i in range(self.bg_list.count())],
            'bg_slideshow': bool(self.bg_slideshow_checkbox.isChecked()),
            'bg_slideshow_interval': int(self.bg_slideshow_interval_spin.value()),
            'background_videos': [self.bg_video_list.item(i).text() for i in range(self.bg_video_list.count())],
            'background_video_folders': [self.bg_video_folder_list.item(i).text() for i in range(self.bg_video_folder_list.count())],
            'enable_sexy_bgv': self.bg_video_sexy_check.isChecked(),
            'bgv_f7_include_camera': self.bgv_f7_include_camera_check.isChecked(),
            'bgv_f7_include_solid_color': self.bgv_f7_include_solid_check.isChecked(),
            'bgv_f7_include_image': self.bgv_f7_include_image_check.isChecked(),
            'camera_device_index': self.bg_camera_combo.currentData() if self.bg_camera_combo.currentData() is not None else 0,
            'camera_resolution': self.bg_camera_res_combo.currentText(),

            # --- USE FIXED VALUES HERE ---
            'bg_video_random': val_random,
            'bg_video_continuous_play': val_continuous,
            'bg_video_loop': val_loop,
            'show_new_songs_screen': self.show_newsongs_check.isChecked(),
            # New Song Screen Settings
            'newsong_songs_per_page': self.newsong_songs_per_page_spin.value(),
            'newsong_page_interval_sec': self.newsong_page_interval_spin.value(),
            'newsong_row_animation': self.newsong_anim_combo.currentText(),
            'newsong_anim_delay_ms': self.newsong_anim_delay_spin.value(),
            'newsong_anim_duration_ms': self.newsong_anim_duration_spin.value(),
            'newsong_flicker_count': self.newsong_flicker_count_spin.value(),
            'newsong_slide_distance_px': self.newsong_slide_dist_spin.value(),
            'newsong_ui_style': self.newsong_style_combo.currentText(),
            'newsong_title_color': color_to_str(self.newsong_title_color),
            'newsong_code_color': color_to_str(self.newsong_code_color),
            'newsong_name_color': color_to_str(self.newsong_name_color),
            'newsong_artist_color': color_to_str(self.newsong_artist_color),
            'newsong_panel_color': color_to_str(self.newsong_panel_color),
            'newsong_row_highlight_color': color_to_str(self.newsong_row_hl_color),
            'newsong_font_size': self.newsong_font_size_spin.value(),
            'newsong_header_font_size': self.newsong_header_font_size_spin.value(),
            'newsong_corner_radius': self.newsong_radius_spin.value(),
            'newsong_panel_opacity': self.newsong_opacity_spin.value(),
            # Ranking Overlay Settings
            'ranking_ui_style': self.ranking_style_combo.currentText(),
            'ranking_title_color': color_to_str(self.ranking_title_color),
            'ranking_name_color': color_to_str(self.ranking_name_color),
            'ranking_score_color': color_to_str(self.ranking_score_color),
            'ranking_panel_color': color_to_str(self.ranking_panel_color),
            'ranking_font_size': self.ranking_font_size_spin.value(),
            'ranking_panel_opacity': self.ranking_opacity_spin.value(),
            # Score Mode Settings
            'score_display_mode':           self.score_display_mode_combo.currentText(),
            'score_new_num_color':          color_to_str(getattr(self, 'score_new_num_color', '#ffffff')),
            'score_new_greeting_color':     color_to_str(getattr(self, 'score_new_greeting_color', '#e0e0e0')),
            'score_new_accent_color':       color_to_str(getattr(self, 'score_new_accent_color', '#00d5d5')),
            'score_new_bg_color':           color_to_str(getattr(self, 'score_new_bg_color', '#141428')),
            'score_lotto_ball_size':        self.score_lotto_ball_size_spin.value(),
            'score_lotto_ball_color':       color_to_str(getattr(self, 'score_lotto_ball_color', '#e53935')),
            'score_lotto_ring_color':       color_to_str(getattr(self, 'score_lotto_ring_color', '#ffee58')),
            'score_lotto_num_color':        color_to_str(getattr(self, 'score_lotto_num_color', '#ffffff')),
            'score_lotto_font_family':      self.score_lotto_font_combo.currentFont().family(),
            'score_lotto_count_style':      self.score_lotto_count_combo.currentText(),
            'score_lotto_animation':        self.score_lotto_anim_combo.currentText(),
            'score_lotto_show_ring':        self.score_lotto_show_ring_check.isChecked(),
            'score_lotto_show_band':        self.score_lotto_show_band_check.isChecked(),
            'score_mega_num_style':         self.score_mega_style_combo.currentText(),
            'score_mega_num_color':         color_to_str(getattr(self, 'score_mega_num_color', '#ffffff')),
            'score_mega_num_color2':        color_to_str(getattr(self, 'score_mega_num_color2', '#ffcc00')),
            'score_mega_num_outline_color': color_to_str(getattr(self, 'score_mega_num_outline_color', '#000000')),
            'score_mega_num_outline_thick': self.score_mega_outline_thick_spin.value(),
            'score_mega_font_family':       self.score_mega_font_combo.currentFont().family(),
            'score_mega_num_size':          self.score_mega_num_size_spin.value(),
            'score_mega_count_style':       self.score_mega_count_combo.currentText(),
            'score_mega_num_animation':     self.score_mega_anim_combo.currentText(),
            'score_mega_greeting_color':    color_to_str(getattr(self, 'score_mega_greeting_color', '#ffee58')),
            'score_mega_bg_image_path':     self.score_mega_bg_path.text(),
            'idle_text_font_size': self.idle_text_font_size.value(),
            'idle_code_font_size': self.idle_code_font_size.value(),
            'idle_title_font_size': self.idle_title_font_size.value(),
            'queue_font_size': self.queue_font_size.value(),
            'idle_text_color': color_to_str(self.idle_text_color),
            'idle_code_color': color_to_str(self.idle_code_color),
            'idle_title_color': color_to_str(self.idle_title_color),
            'queue_text_color': color_to_str(self.queue_text_color),
            'idle_glow_color': color_to_str(self.idle_glow_color),
            'show_reservation_queue': self.show_queue_check.isChecked(),
            'queue_display_limit': self.queue_limit_spin.value(),
            'overlay_auto_dismiss_sec': self.overlay_auto_dismiss_spin.value(),
            'idle_greeting_1': self.idle_greet_1.text(),
            'idle_greeting_2': self.idle_greet_2.text(),
            'idle_greeting_1_color': color_to_str(self.idle_greeting_1_color),
            'idle_greeting_2_color': color_to_str(self.idle_greeting_2_color),
            'idle_greeting_interval_sec': self.idle_greet_interval.value(),
            'idle_greeting_font_size': self.idle_greet_font_size.value(),
            'idle_greeting_gap': self.idle_greet_gap_spin.value(),
            'idle_greeting_image_enabled': self.idle_gi_enabled_check.isChecked(),
            'idle_greeting_image_mode': self.idle_gi_mode_combo.currentText(),
            'idle_greeting_image_path': self.idle_gi_path_edit.text(),
            'idle_greeting_image_height_pct': self.idle_gi_height_spin.value(),
            'idle_greeting_image_align': self.idle_gi_align_combo.currentText(),
            'idle_greeting_image_show_sec': self.idle_gi_show_spin.value(),
            'idle_greeting_image_hide_sec': self.idle_gi_hide_spin.value(),
            'minimal_greeting_layout': self.idle_gi_layout_combo.currentText(),
            'info_playing_color': color_to_str(self.info_playing_color),
            'info_next_color': color_to_str(self.info_next_color),

            'queue_random_colors': self.queue_random_color_check.isChecked(),
            'current_title_color': color_to_str(self.current_title_color),
            'hide_status_bar': self.hide_status_check.isChecked(),
            'show_playback_info': self.show_info_check.isChecked(), # <--- NEW: Save Setting
            'show_top_buttons_startup': self.show_top_buttons_startup_check.isChecked(),

            # Overlay Scale
            'overlay_scale_percent': self.overlay_scale_spin.value(),
            'overlay_ui_style': self.overlay_style_combo.currentText(),
            
            'playback_input_color': color_to_str(self.playback_input_color),
            
            # Music Box parameters
            'music_box_enabled':  self.music_box_enable_check.isChecked(),
            'music_box_interval': int(self.music_box_interval_combo.currentText()),
            'music_box_volume':   int(self.music_box_volume_combo.currentText()),
            'music_box_source':   self.music_box_source_combo.currentText(),
            
            # Metadata Settings
            'metadata_title_font_family': self.meta_title_font_combo.currentFont().family(),
            'metadata_title_size': self.meta_title_size_spin.value(),
            'metadata_title_align': self.meta_title_align_combo.currentText(),
            'metadata_title_color': color_to_str(self.metadata_title_color),
            'metadata_title_outline_color': color_to_str(self.metadata_title_outline_color),
            'metadata_title_outline_thickness': self.meta_title_outline_thick_spin.value(),
            'metadata_title_glow': self.meta_title_glow_check.isChecked(),
            'metadata_title_glow_strength': self.meta_title_glow_strength_spin.value(),
            'metadata_title_random_colors': self.meta_title_random_check.isChecked(),

            'metadata_singer_font_family': self.meta_singer_font_combo.currentFont().family(),
            'metadata_singer_size': self.meta_singer_size_spin.value(),
            'metadata_singer_align': self.meta_singer_align_combo.currentText(),
            'metadata_singer_color': color_to_str(self.metadata_singer_color),
            'metadata_singer_outline_color': color_to_str(self.metadata_singer_outline_color),
            'metadata_singer_outline_thickness': self.meta_singer_outline_thick_spin.value(),
            'metadata_singer_glow': self.meta_singer_glow_check.isChecked(),
            'metadata_singer_glow_strength': self.meta_singer_glow_strength_spin.value(),
            'metadata_singer_random_colors': self.meta_singer_random_check.isChecked(),

            'show_metadata_info': self.meta_info_check.isChecked(),
            'metadata_info_font_family': self.meta_info_font_combo.currentFont().family(),
            'metadata_info_size': self.meta_info_size_spin.value(),
            'metadata_info_align': self.meta_info_align_combo.currentText(),
            'metadata_info_color': color_to_str(self.metadata_info_color),
            'metadata_info_outline_color': color_to_str(self.metadata_info_outline_color),
            'metadata_info_outline_thickness': self.meta_info_outline_thick_spin.value(),
            'metadata_info_glow': self.meta_info_glow_check.isChecked(),
            'metadata_info_glow_strength': self.meta_info_glow_strength_spin.value(),
            'metadata_info_random_colors': self.meta_info_random_check.isChecked(),

            'metadata_bg_path': self.meta_bg_path_edit.text(),
            'metadata_bg_type': self.meta_bg_mode_combo.currentText(),
            
            'key_reserve': self.current_settings.get('key_reserve', 'Enter'),

            'midi_fadeout_enabled': self.midi_fadeout_check.isChecked(),
            'midi_transpose': transpose_val,
            'melody_channel': 3 if self.melody_channel_combo.currentIndex() == 1 else 0,
            # dual_midi_mode is the authoritative in-memory flag — always save it
            # directly. Reading dual_port_check.isChecked() here is unreliable because
            # the async MIDI worker may not have finished restoring the checkbox yet
            # when the user clicks OK quickly after opening the dialog.
            'dual_midi_port': self.dual_midi_mode,
            'midi_device_2': self.midi_device_sec_combo.currentText(),
            'midi_mute_states': final_mutes,
            'midi_lock_states': final_locks,
            'always_on_top': self.always_on_top_check.isChecked(),
            'coin_mode_enabled': self.coin_mode_check.isChecked(),
            'show_top_icons': self.show_top_icons_check.isChecked(),
            'enable_remote_server': self.remote_server_check.isChecked(),
            'remote_port': self.remote_port_spin.value(),
            'show_media_icon': self.show_media_icon_check.isChecked(),
            
            'song_menu_font_string': new_menu_font.toString(),

            'search_list_font_family': self.search_font_combo.currentFont().family(),
            'search_list_font_size': self.search_font_size_spin.value(),

            'startup_behavior': self.startup_behavior_combo.currentText(),
            'song_outline_color': color_to_str(self.song_outline_color),
            'song_code_outline_color': color_to_str(self.song_code_outline_color),
            'song_title_outline_color': color_to_str(self.song_title_outline_color),
            'queue_list_outline_color': color_to_str(self.queue_list_outline_color),
            'current_title_outline_color': color_to_str(self.current_title_outline_color),
            'current_playback_outline_color': color_to_str(self.current_playback_outline_color),
            'idle_glow_enabled': self.idle_glow_check.isChecked(),
            'idle_select_style': self.idle_select_style_combo.currentText(),
            'idle_bottom_text_gap': self.idle_bottom_text_gap_spin.value(),
            'minimal_pill_scale_percent': self.minimal_pill_scale_spin.value(),
            'bg_display_mode': self.bg_display_mode_combo.currentText(),

            'idle_select_song_font_family': self.idle_text_font_combo.currentFont().family(),
            'idle_song_code_font_family': self.idle_code_font_combo.currentFont().family(),
            'idle_current_title_font_family': self.idle_title_font_combo.currentFont().family(),
            'idle_queue_list_font_family': self.queue_font_combo.currentFont().family(),
            'idle_current_playback_font_family': self.playback_input_font_combo.currentFont().family(),

            'queue_outline_thickness': self.queue_outline_thickness_spin.value(),

            'interlude_type': self.interlude_type_combo.currentText(),
            'interlude_text': self.interlude_text_edit.text(),
            'interlude_font_family': self.interlude_font_combo.currentFont().family(),
            'interlude_font_size': self.interlude_size_spin.value(),
            'interlude_color': color_to_str(self.interlude_color_val),
            'interlude_image_path': self.interlude_img_path.text(),
            'interlude_outline_color': color_to_str(self.interlude_outline_color),
            'interlude_glow_enabled': self.interlude_glow_check.isChecked(),
            'interlude_glow_color': color_to_str(self.interlude_glow_color),

            'random_highlight_enabled': self.random_highlight_check.isChecked(),
            'random_base_enabled': self.random_base_check.isChecked(),
            'random_outline_darker': self.random_outline_darker_check.isChecked(),

            'multiplex_mode': self.multiplex_combo.currentText(),
            'gpu_render_mode': self.gpu_mode_combo.currentText(),
            'chorus_mode': self.chorus_mode_check.isChecked(),

            'score_container_size': self.score_container_size.value(),
            'score_bg_mode': self.score_bg_mode_combo.currentText(),
            'score_bg_image_path': self.score_bg_path.text(),

            'score_num_font_family': self.score_num_font.currentFont().family(),
            'score_num_size': self.score_num_size.value(),
            'score_num_color': color_to_str(self.score_num_color),
            'score_num_glow_enabled': self.score_num_glow_check.isChecked(),
            'score_num_glow_color': color_to_str(self.score_num_glow_color),
            'score_num_glow_strength': self.score_num_glow_strength.value(),
            'score_num_outline_color': color_to_str(self.score_num_outline_color),
            'score_num_outline_thickness': self.score_num_outline_thick.value(),

            'score_greeting_text_50': self.score_greeting_50.text(),
            'score_greeting_text_75': self.score_greeting_75.text(),
            'score_greeting_text_80': self.score_greeting_80.text(),
            'score_greeting_text_85': self.score_greeting_85.text(),
            'score_greeting_text_90': self.score_greeting_90.text(),
            'score_greeting_text_100': self.score_greeting_100.text(),

            'score_greeting_font_family': self.score_greeting_font.currentFont().family(),
            'score_greeting_size': self.score_greeting_size.value(),
            'score_greeting_color': color_to_str(self.score_greeting_color),
            'score_greeting_outline_color': color_to_str(self.score_greeting_outline_color),
            'score_greeting_glow_enabled': self.score_greet_glow_check.isChecked(),
            'score_greeting_glow_color': color_to_str(self.score_greeting_glow_color),

            'score_trophy_mode': self.score_trophy_mode.currentText(),
            'score_trophy_image_path': self.score_trophy_path.text(),
            'score_trophy_color': color_to_str(self.score_trophy_color),
            'score_trophy_size': self.score_trophy_size.value(),
            'score_trophy_align': self.score_trophy_align.currentText(),
            # Chord display
            'chord_display_enabled': self.chord_enable_check.isChecked(),
            'smart_chords_enabled': self.smart_chords_enable_check.isChecked(),
            'chord_font_size': self.chord_font_size_spin.value(),
         }
        for state, edit_widget in self.sprite_path_edits.items():
            settings_key = f'countdown_sprite_{state.lower().replace(" (optional)", "")}'
            settings[settings_key] = edit_widget.text()

        # Merge in any key-binding overrides made via the Key Shortcuts dialog
        settings.update(self._pending_key_bindings)

        # Marquee (Display > Marquee tab)
        settings.update(self._marquee_settings())

        return settings

    def restore_defaults(self):
        reply = QMessageBox.question(
            self, "Restore Defaults",
            "Are you sure you want to reset all settings to default?\nThis cannot be undone.",
            QMessageBox.Yes | QMessageBox.No
        )
        if reply == QMessageBox.No:
            return

        # 1. Define Defaults
        defaults = {
            'lyric_display_mode': 'Default',
            'lyric_transition_mode': 'Off',
            'show_4lines_arrow': True,
            'countdown_4lines_placement': 'Default',
            'h_align_mode': 'Center', 'v_align': 'Bottom', 'line_gap': 30,
            'lyric_margin_left': 60, 'lyric_margin_right': 60,
            'lyric_vertical_offset': -12,
            'base_color': "#ffffff", 'highlight_color': "#0000ff", 'background_color': "#f0f0f0",
            'speaker_m_color': "#42a5f5", 'speaker_w_color': "#ef5350", 'speaker_c_color': "#66bb6a",
            'speaker_hl_outline_mode': 'white', 'speaker_hl_outline_custom_color': "#ffffff",
            'outline_enabled': True, 'outline_thickness': 2,
            'outline_base_mode': 'preset', 'outline_base_color': "#000000", 'outline_base_custom_color': "#000000",
            'outline_hi_mode': 'preset', 'outline_highlight_color': "#ffffff", 'outline_hi_custom_color': "#ffffff",
            'font_size': 55, 'font_style': 'Bold',
            'glow_enabled': False, 'glow_main_enabled': True, 'main_glow_color': "#ffffff",
            'glow_speaker_enabled': True, 'glow_strength': 5,
            'font_smoothing': True,
            'lyric_shadow_enabled': False, 'lyric_shadow_color': '#96000000', 'lyric_shadow_radius': 8,
            'countdown_size_percent': 80, 'countdown_image_size_px': 60, 'countdown_type': 'Default (Color Text)',
            'countdown_stacked_spacing': 10,
            'bg_type': 'Solid Color', 'bg_slideshow': False, 'bg_slideshow_interval': 5,
            'bg_video_random': True, 'bg_video_continuous_play': True, 'bg_video_loop': True,
            'idle_text_font_size': 72, 'idle_code_font_size': 60, 'idle_title_font_size': 40,
            'queue_font_size': 24, 'idle_text_color': "#ffffff", 'idle_code_color': "#ffffff",
            'idle_title_color': "#ffffff", 'queue_text_color': "#ffff00", 'idle_glow_color': "#ffffff",
            'idle_greeting_1': '', 'idle_greeting_2': '', 'idle_greeting_interval_sec': 5,
            'idle_greeting_font_size': 50, 'idle_greeting_gap': 12,
            'idle_greeting_1_color': '#ffffff', 'idle_greeting_2_color': '#ffffff',
            'idle_select_style': 'Default',
            'idle_bottom_text_gap': 50,
            'minimal_pill_scale_percent': 100,
            'minimal_greeting_layout': 'Image Bottom, Text Center',
            'queue_random_colors': False, 'current_title_color': "#ffa500", 'info_playing_color': '#00ff00',
            'info_next_color': '#ffff00',
            'hide_status_bar': True, 'playback_input_color': "#ffffff", 'show_playback_info': False,
            'show_top_buttons_startup': False,
            'metadata_title_color': "#ffffff", 'metadata_title_size': 55,
            'metadata_title_align': 'Center', 'metadata_title_glow': False, 'metadata_title_glow_strength': 5,
            'metadata_title_outline_color': "#000000", 'metadata_title_outline_thickness': 3,
            'metadata_title_random_colors': False,
            'metadata_singer_color': "#ffff00", 'metadata_singer_size': 30,
            'metadata_singer_align': 'Center', 'metadata_singer_glow': False, 'metadata_singer_glow_strength': 5,
            'metadata_singer_outline_color': "#000000", 'metadata_singer_outline_thickness': 2,
            'show_metadata_info': False, 'metadata_info_color': "#ffffff",
            'metadata_info_size': 24, 'metadata_info_align': 'Bottom Center',
            'metadata_info_glow': False, 'metadata_info_glow_strength': 5,
            'metadata_info_outline_color': "#000000", 'metadata_info_outline_thickness': 2,
            'metadata_bg_path': '', 'metadata_bg_type': 'Single Image/GIF',
            'midi_transpose': 0, 'melody_channel': 0,
            'song_menu_font_size': 14, 'search_list_font_size': 24,
            'startup_behavior': 'Maximized',
            'song_outline_color': '#000000', 'song_code_outline_color': '#000000',
            'song_title_outline_color': '#000000', 'queue_list_outline_color': '#000000',
            'current_title_outline_color': '#000000', 'current_playback_outline_color': '#000000',
            'idle_glow_enabled': False, 'show_reservation_queue': True, 'queue_display_limit': 8, 'overlay_auto_dismiss_sec': 10, 'bg_display_mode': 'Fill',
            'queue_outline_thickness': 2, 'interlude_hiding_enabled': True, 'lyric_lookahead': 8000,
            'interlude_type': 'Text', 'interlude_text': 'Instrumental', 'interlude_image_path': '',
            'interlude_font_size': 48, 'interlude_color': '#ffffff',
            'interlude_outline_color': '#000000', 'interlude_glow_enabled': False, 'interlude_glow_color': '#ffffff',
            'random_highlight_enabled': False,
            'random_base_enabled': False,
            'random_outline_darker': False,
            'score_mode': 'No MIC for random scoring', 'score_difficulty': 'Normal', 'show_ranking_screen': True,
            'score_volume': 100, 'startup_sound_enabled': True, 'intro_volume': 100,
            'score_container_size': 100,
            'score_num_size': 72, 'score_num_color': '#ffffff', 'score_num_glow_enabled': True,
            'score_num_glow_color': '#ffffff', 'score_num_glow_strength': 6,
            'score_num_outline_color': '#000000', 'score_num_outline_thickness': 4,
            'score_bg_mode': 'Default', 'score_bg_image_path': '',
            'score_greeting_text_50': 'Try again next time',
            'score_greeting_text_75': 'Improve your singing',
            'score_greeting_text_80': 'Enough To listen',
            'score_greeting_text_85': 'Nice singing',
            'score_greeting_text_90': 'What a nice voice!',
            'score_greeting_text_100': 'Excellent Singer!',
            'score_greeting_size': 24,
            'score_greeting_color': '#ffffff', 'score_greeting_outline_color': '#0000ff',
            'score_greeting_glow_enabled': False, 'score_greeting_glow_color': '#ffffff',
            'score_trophy_mode': 'Stars', 'score_trophy_color': '#ffd700', 'score_trophy_size': 32,
            'score_trophy_align': 'Bottom of Score',
            'video_resolution': '720p', 'overlay_scale_percent': 100, 'overlay_ui_style': 'Default',
            'multiplex_mode': 'STEREO', 'always_on_top': False,
            'coin_mode_enabled': False,
            'show_top_icons': True,
            'enable_remote_server': False, 'remote_port': 8080, 'music_box_enabled': False,
            'music_box_interval': 5,
            'music_box_volume': 30,
            # New Song Screen defaults
            'show_new_songs_screen': False,
            'newsong_songs_per_page': 10, 'newsong_page_interval_sec': 8,
            'newsong_row_animation': 'Fade In', 'newsong_anim_delay_ms': 1000,
            'newsong_anim_duration_ms': 320, 'newsong_flicker_count': 4,
            'newsong_slide_distance_px': 80, 'newsong_ui_style': 'Dark Panel',
            'newsong_title_color': '#00bcd4', 'newsong_code_color': '#f5a623',
            'newsong_name_color': '#ffffff', 'newsong_artist_color': '#aaaaaa',
            'newsong_panel_color': '#1a1a2e', 'newsong_row_highlight_color': '#16213e',
            'newsong_font_size': 22, 'newsong_header_font_size': 36,
            'newsong_corner_radius': 12, 'newsong_panel_opacity': 88,
            # Ranking Overlay defaults
            'ranking_ui_style': 'Dark Panel', 'ranking_title_color': '#ffd700',
            'ranking_name_color': '#ffffff', 'ranking_score_color': '#00e5ff',
            'ranking_panel_color': '#1a1a2e', 'ranking_font_size': 22,
            'ranking_panel_opacity': 88,
            # Score Mode defaults
            'score_display_mode': 'Default',
            'score_new_num_color': '#ffffff', 'score_new_greeting_color': '#e0e0e0',
            'score_new_accent_color': '#00d5d5', 'score_new_bg_color': '#141428',
            'score_lotto_ball_size': 0, 'score_lotto_ball_color': '#e53935',
            'score_lotto_ring_color': '#ffee58', 'score_lotto_show_ring': True,
            'score_lotto_show_band': True, 'score_lotto_num_color': '#ffffff',
            'score_lotto_font_family': 'Arial Black',
            'score_lotto_count_style': 'Default',
            'score_lotto_animation': 'None',
            'score_mega_num_style': 'Gradient', 'score_mega_num_color': '#ffffff',
            'score_mega_num_color2': '#ffcc00', 'score_mega_num_outline_color': '#000000',
            'score_mega_num_outline_thick': 6, 'score_mega_font_family': 'Arial Black',
            'score_mega_num_size': 22,
            'score_mega_greeting_color': '#ffee58', 'score_mega_bg_image_path': '',
            'score_mega_count_style': 'Default',
            'score_mega_num_animation': 'None',
            # Chord display
            'chord_display_enabled': False,
            'smart_chords_enabled': False,
            'chord_font_size': 36,
        }

        # 2. Helper to handle QColor
        def qcol(v): return QColor(v)

        # 3. Update Internal State Variables & Color Buttons
        self.current_base_color = qcol(defaults['base_color'])
        self.update_color_button(self.base_color_btn, self.current_base_color)

        self.current_highlight_color = qcol(defaults['highlight_color'])
        self.update_color_button(self.highlight_color_btn, self.current_highlight_color)

        self.current_bg_color = qcol(defaults['background_color'])
        self.update_color_button(self.bg_color_btn, self.current_bg_color)

        self.speaker_m_color = qcol(defaults['speaker_m_color'])
        self.update_color_button(self.speaker_m_btn, self.speaker_m_color)
        self.speaker_w_color = qcol(defaults['speaker_w_color'])
        self.update_color_button(self.speaker_w_btn, self.speaker_w_color)
        self.speaker_c_color = qcol(defaults['speaker_c_color'])
        self.update_color_button(self.speaker_c_btn, self.speaker_c_color)
        if hasattr(self, '_update_speaker_colors_btn_preview'):
            self._update_speaker_colors_btn_preview()
        self.speaker_hl_outline_mode = defaults['speaker_hl_outline_mode']
        self.speaker_hl_outline_combo.setCurrentText("White")
        self.speaker_hl_outline_custom_color = qcol(defaults['speaker_hl_outline_custom_color'])
        self.update_color_button(self.speaker_hl_outline_custom_btn, self.speaker_hl_outline_custom_color)
        self.speaker_hl_outline_custom_btn.setVisible(False)
        
        self.lyric_mode_combo.setCurrentText(defaults['lyric_display_mode'])
        self.lyric_transition_combo.setCurrentText(defaults['lyric_transition_mode'])
        self.arrow_4lines_check.setChecked(defaults['show_4lines_arrow'])
        self.cd_placement_combo.setCurrentText("Default (Left)") # <--- ADD THIS
        self.update_4lines_ui_state(defaults['lyric_display_mode'])

        # Update Idle Colors
        colors_to_reset = [
            ('idle_text_color', self.idle_text_color_btn),
            ('idle_code_color', self.idle_code_color_btn),
            ('info_playing_color', self.info_playing_color_btn),
            ('info_next_color', self.info_next_color_btn),
            ('idle_title_color', self.idle_title_color_btn),
            ('queue_text_color', self.queue_text_color_btn),
            ('current_title_color', self.current_title_color_btn),
            ('playback_input_color', self.playback_input_color_btn),
            ('main_glow_color', self.main_glow_color_btn),
            ('idle_glow_color', self.idle_glow_color_btn),
            ('song_outline_color', self.song_outline_color_btn),
            ('song_code_outline_color', self.song_code_outline_color_btn),
            ('song_title_outline_color', self.song_title_outline_color_btn),
            ('queue_list_outline_color', self.queue_list_outline_color_btn),
            ('current_title_outline_color', self.current_title_outline_color_btn),
            ('current_playback_outline_color', self.current_playback_outline_color_btn),
            ('lyric_shadow_color', self.lyric_shadow_color_btn),
            ('interlude_color', self.interlude_color_btn),
            ('interlude_outline_color', self.interlude_outline_btn),
            ('interlude_glow_color', self.interlude_glow_btn),
            # Metadata
            ('metadata_title_color', self.meta_title_color_btn),
            ('metadata_title_outline_color', self.meta_title_outline_btn),
            ('metadata_singer_color', self.meta_singer_color_btn),
            ('metadata_singer_outline_color', self.meta_singer_outline_btn),
            ('metadata_info_color', self.meta_info_color_btn),
            ('metadata_info_outline_color', self.meta_info_outline_btn),
            # Score
            ('score_num_color', self.score_num_color_btn),
            ('score_num_glow_color', self.score_num_glow_color_btn),
            ('score_num_outline_color', self.score_num_outline_color_btn),
            ('score_trophy_color', self.score_trophy_color_btn),
            ('score_greeting_color', self.score_greeting_color_btn),
            ('score_greeting_outline_color', self.score_greeting_outline_color_btn),
            ('score_greeting_glow_color', self.score_greet_glow_btn),
        ]

        for key, btn in colors_to_reset:
            if key in defaults:
                col = qcol(defaults[key])
                if key == 'interlude_color': self.interlude_color_val = col
                else: setattr(self, key, col)
                self.update_color_button(btn, col)

        # 4. Reset UI Widgets & Fonts

        # --- Reset Fonts Families (The logic added here) ---
        default_sys_font = QFont() # System default
        default_arial = QFont("Arial")
        default_sans = QFont("Sans Serif")

        # Lyric Font
        self.font_combo.setCurrentFont(default_sans)
        self.font_size_spin.setValue(defaults['font_size'])
        self.font_style_combo.setCurrentText(defaults['font_style'])

        # Menu & Search Fonts
        self.menu_font_combo.setCurrentFont(default_arial)
        self.menu_font_size_spin.setValue(defaults['song_menu_font_size'])
        self.search_font_combo.setCurrentFont(default_arial)
        self.search_font_size_spin.setValue(defaults['search_list_font_size'])

        # Idle Fonts
        self.idle_text_font_combo.setCurrentFont(default_sys_font)
        self.idle_text_font_size.setValue(defaults['idle_text_font_size'])
        self.idle_code_font_combo.setCurrentFont(default_sys_font)
        self.idle_code_font_size.setValue(defaults['idle_code_font_size'])
        self.idle_title_font_combo.setCurrentFont(default_sys_font)
        self.idle_title_font_size.setValue(defaults['idle_title_font_size'])
        self.queue_font_combo.setCurrentFont(default_sys_font)
        self.queue_font_size.setValue(defaults['queue_font_size'])
        self.playback_input_font_combo.setCurrentFont(default_sys_font)
        self.show_newsongs_check.setChecked(defaults['show_new_songs_screen'])

        # New Song Screen Settings
        self.newsong_songs_per_page_spin.setValue(defaults['newsong_songs_per_page'])
        self.newsong_page_interval_spin.setValue(defaults['newsong_page_interval_sec'])
        self.newsong_anim_combo.setCurrentText(defaults['newsong_row_animation'])
        self.newsong_anim_delay_spin.setValue(defaults['newsong_anim_delay_ms'])
        self.newsong_anim_duration_spin.setValue(defaults['newsong_anim_duration_ms'])
        self.newsong_flicker_count_spin.setValue(defaults['newsong_flicker_count'])
        self.newsong_slide_dist_spin.setValue(defaults['newsong_slide_distance_px'])
        self.newsong_style_combo.setCurrentText(defaults['newsong_ui_style'])
        self.newsong_font_size_spin.setValue(defaults['newsong_font_size'])
        self.newsong_header_font_size_spin.setValue(defaults['newsong_header_font_size'])
        self.newsong_radius_spin.setValue(defaults['newsong_corner_radius'])
        self.newsong_opacity_spin.setValue(defaults['newsong_panel_opacity'])
        for attr, key in [
            ('newsong_title_color',  'newsong_title_color'),
            ('newsong_code_color',   'newsong_code_color'),
            ('newsong_name_color',   'newsong_name_color'),
            ('newsong_artist_color', 'newsong_artist_color'),
            ('newsong_panel_color',  'newsong_panel_color'),
            ('newsong_row_hl_color', 'newsong_row_highlight_color'),
        ]:
            hex_val = defaults[key]
            setattr(self, attr, QColor(hex_val))
            self._highlight_swatch(attr, hex_val)

        # Ranking Settings
        self.ranking_style_combo.setCurrentText(defaults['ranking_ui_style'])
        self.ranking_font_size_spin.setValue(defaults['ranking_font_size'])
        self.ranking_opacity_spin.setValue(defaults['ranking_panel_opacity'])
        for attr, key in [
            ('ranking_title_color', 'ranking_title_color'),
            ('ranking_name_color',  'ranking_name_color'),
            ('ranking_score_color', 'ranking_score_color'),
            ('ranking_panel_color', 'ranking_panel_color'),
        ]:
            hex_val = defaults[key]
            setattr(self, attr, QColor(hex_val))
            self._highlight_swatch(attr, hex_val)

        # Metadata Fonts
        self.meta_title_font_combo.setCurrentFont(default_sys_font)
        self.meta_title_size_spin.setValue(defaults['metadata_title_size'])
        self.meta_singer_font_combo.setCurrentFont(default_sys_font)
        self.meta_singer_size_spin.setValue(defaults['metadata_singer_size'])
        self.meta_info_font_combo.setCurrentFont(default_sys_font)
        self.meta_info_size_spin.setValue(defaults['metadata_info_size'])

        # Interlude & Score Fonts
        self.interlude_font_combo.setCurrentFont(default_arial)
        self.interlude_size_spin.setValue(defaults['interlude_font_size'])

        self.score_num_font.setCurrentFont(default_arial)
        self.score_num_size.setValue(defaults['score_num_size'])
        self.score_greeting_font.setCurrentFont(default_arial)
        self.score_greeting_size.setValue(defaults['score_greeting_size'])

        # --- Reset Other Widgets ---
        self.score_mode_combo.setCurrentIndex(0)
        self.score_diff_combo.setCurrentText(defaults['score_difficulty'])
        self.show_ranking_check.setChecked(defaults['show_ranking_screen'])
        self.score_volume_spin.setValue(defaults['score_volume'])
        self.startup_sound_check.setChecked(defaults['startup_sound_enabled'])
        self.intro_volume_spin.setValue(defaults['intro_volume'])
        if hasattr(self, '_sync_scoring_enabled'):
            self._sync_scoring_enabled()
        self.hide_status_check.setChecked(defaults['hide_status_bar'])
        self.show_info_check.setChecked(defaults['show_playback_info'])
        self.show_top_buttons_startup_check.setChecked(defaults['show_top_buttons_startup'])
        self.overlay_scale_spin.setValue(defaults['overlay_scale_percent'])
        self.overlay_style_combo.setCurrentText(defaults['overlay_ui_style'])
        self.startup_behavior_combo.setCurrentText(defaults['startup_behavior'])
        self.multiplex_combo.setCurrentText(defaults['multiplex_mode'])
        self.gpu_mode_combo.setCurrentText('Auto (Default)')

        self.show_queue_check.setChecked(defaults['show_reservation_queue'])
        self.queue_limit_spin.setValue(defaults['queue_display_limit'])
        self.overlay_auto_dismiss_spin.setValue(defaults['overlay_auto_dismiss_sec'])
        self.idle_glow_check.setChecked(defaults['idle_glow_enabled'])
        self.idle_select_style_combo.setCurrentText(defaults['idle_select_style'])
        self.idle_bottom_text_gap_spin.setValue(defaults['idle_bottom_text_gap'])
        self.minimal_pill_scale_spin.setValue(defaults['minimal_pill_scale_percent'])
        self.idle_gi_layout_combo.setCurrentText(defaults['minimal_greeting_layout'])
        self.idle_greet_1.setText(defaults['idle_greeting_1'])
        self.idle_greet_2.setText(defaults['idle_greeting_2'])
        self.idle_greeting_1_color = QColor(defaults['idle_greeting_1_color'])
        self.idle_greeting_2_color = QColor(defaults['idle_greeting_2_color'])
        self.update_color_button(self.idle_greet_1_color_btn, self.idle_greeting_1_color)
        self.update_color_button(self.idle_greet_2_color_btn, self.idle_greeting_2_color)
        self.idle_greet_interval.setValue(defaults['idle_greeting_interval_sec'])
        self.idle_greet_font_size.setValue(defaults['idle_greeting_font_size'])
        self.idle_greet_gap_spin.setValue(defaults['idle_greeting_gap'])
        self.queue_outline_thickness_spin.setValue(defaults['queue_outline_thickness'])
        self.queue_random_color_check.setChecked(defaults['queue_random_colors'])

        self.h_align_combo.setCurrentText(defaults['h_align_mode'])
        self.lyric_margin_left_spin.setValue(defaults['lyric_margin_left'])
        self.lyric_margin_right_spin.setValue(defaults['lyric_margin_right'])
        self.v_align_combo.setCurrentText(defaults['v_align'])
        self.lyric_offset_spin.setValue(defaults['lyric_vertical_offset'])
        self.line_gap_spin.setValue(defaults['line_gap'])

        self.glow_group.setChecked(defaults['glow_enabled'])
        self.glow_main_check.setChecked(defaults['glow_main_enabled'])
        self.glow_speaker_check.setChecked(defaults['glow_speaker_enabled'])
        self.glow_strength_spin.setValue(defaults['glow_strength'])
        self.font_smooth_checkbox.setChecked(defaults['font_smoothing'])

        self.interlude_type_combo.setCurrentText(defaults['interlude_type'])
        self.interlude_text_edit.setText(defaults['interlude_text'])
        self.interlude_img_path.setText(defaults['interlude_image_path'])
        self.interlude_glow_check.setChecked(defaults['interlude_glow_enabled'])
        self.interlude_hiding_check.setChecked(defaults['interlude_hiding_enabled'])
        self.lyric_lookahead_spin.setValue(defaults['lyric_lookahead'])
        self.random_highlight_check.setChecked(defaults['random_highlight_enabled'])
        self.random_base_check.setChecked(defaults['random_base_enabled'])
        self.random_outline_darker_check.setChecked(defaults['random_outline_darker'])

        self.outline_group.setChecked(defaults['outline_enabled'])
        self.outline_thick_spin.setValue(defaults['outline_thickness'])
        self.outline_base_combo.setCurrentText("Black")
        self.outline_base_custom_color = QColor("#000000")
        self.update_color_button(self.outline_base_custom_btn, self.outline_base_custom_color)
        self.outline_base_custom_btn.setVisible(False)
        self.outline_hi_combo.setCurrentText("White")
        self.outline_hi_custom_color = QColor("#ffffff")
        self.update_color_button(self.outline_hi_custom_btn, self.outline_hi_custom_color)
        self.outline_hi_custom_btn.setVisible(False)

        self.lyric_shadow_group.setChecked(defaults['lyric_shadow_enabled'])
        self.lyric_shadow_radius_spin.setValue(defaults['lyric_shadow_radius'])

        self.countdown_type_combo.setCurrentText(defaults['countdown_type'])
        self.countdown_size_spin.setValue(defaults['countdown_size_percent'])
        self.image_size_spin.setValue(defaults['countdown_image_size_px'])
        self.stacked_spacing_spin.setValue(defaults['countdown_stacked_spacing'])

        self.meta_title_align_combo.setCurrentText(defaults['metadata_title_align'])
        self.meta_title_random_check.setChecked(defaults['metadata_title_random_colors'])
        self.meta_title_outline_thick_spin.setValue(defaults['metadata_title_outline_thickness'])
        self.meta_title_glow_check.setChecked(defaults['metadata_title_glow'])
        self.meta_title_glow_strength_spin.setValue(defaults['metadata_title_glow_strength'])

        self.meta_singer_align_combo.setCurrentText(defaults['metadata_singer_align'])
        self.meta_singer_outline_thick_spin.setValue(defaults['metadata_singer_outline_thickness'])
        self.meta_singer_glow_check.setChecked(defaults['metadata_singer_glow'])
        self.meta_singer_glow_strength_spin.setValue(defaults['metadata_singer_glow_strength'])
        self.meta_singer_random_check.setChecked(defaults.get('metadata_singer_random_colors', False))

        self.meta_info_check.setChecked(defaults['show_metadata_info'])
        self.meta_info_align_combo.setCurrentText(defaults['metadata_info_align'])
        self.meta_info_outline_thick_spin.setValue(defaults['metadata_info_outline_thickness'])
        self.meta_info_glow_check.setChecked(defaults['metadata_info_glow'])
        self.meta_info_glow_strength_spin.setValue(defaults['metadata_info_glow_strength'])
        self.meta_info_random_check.setChecked(defaults.get('metadata_info_random_colors', False))
        self.meta_bg_path_edit.setText(defaults['metadata_bg_path'])

        self.score_container_size.setValue(defaults['score_container_size'])
        self.score_bg_mode_combo.setCurrentText(defaults['score_bg_mode'])
        self.score_bg_path.setText(defaults['score_bg_image_path'])

        self.score_num_glow_check.setChecked(defaults['score_num_glow_enabled'])
        self.score_num_glow_strength.setValue(defaults['score_num_glow_strength'])
        self.score_num_outline_thick.setValue(defaults['score_num_outline_thickness'])

        self.score_greeting_50.setText(defaults['score_greeting_text_50'])
        self.score_greeting_75.setText(defaults['score_greeting_text_75'])
        self.score_greeting_80.setText(defaults['score_greeting_text_80'])
        self.score_greeting_85.setText(defaults['score_greeting_text_85'])
        self.score_greeting_90.setText(defaults['score_greeting_text_90'])
        self.score_greeting_100.setText(defaults['score_greeting_text_100'])
        self.score_greet_glow_check.setChecked(defaults['score_greeting_glow_enabled'])

        self.score_trophy_mode.setCurrentText(defaults['score_trophy_mode'])
        self.score_trophy_path.setText("")
        self.score_trophy_align.setCurrentText(defaults['score_trophy_align'])
        self.score_trophy_size.setValue(defaults['score_trophy_size'])

        self.bg_display_mode_combo.setCurrentText(defaults['bg_display_mode'])
        self.resolution_combo.setCurrentText(defaults['video_resolution'])
        self.bg_type_combo.setCurrentText(defaults['bg_type'])
        self.bg_slideshow_checkbox.setChecked(defaults['bg_slideshow'])
        self.bg_slideshow_interval_spin.setValue(defaults['bg_slideshow_interval'])
        self.bg_video_random_check.setChecked(defaults['bg_video_random'])
        self.bg_video_continuous_check.setChecked(defaults['bg_video_continuous_play'])
        self.bg_video_loop_check.setChecked(defaults['bg_video_loop'])
        # Restore camera device index if present
        cam_idx = defaults.get('camera_device_index', 0)
        for row in range(self.bg_camera_combo.count()):
            if self.bg_camera_combo.itemData(row) == cam_idx:
                self.bg_camera_combo.setCurrentIndex(row)
                break
        # Restore camera resolution
        self.bg_camera_res_combo.setCurrentText(defaults.get('camera_resolution', 'Native'))

        # Trigger UI updates
        self.update_interlude_ui()
        self.update_score_bg_ui(defaults['score_bg_mode'])
        self.update_bg_visibility()
        self.on_countdown_type_changed()
        self.always_on_top_check.setChecked(defaults['always_on_top'])
        self.coin_mode_check.setChecked(defaults['coin_mode_enabled'])
        self.show_top_icons_check.setChecked(defaults['show_top_icons'])
        self.remote_server_check.setChecked(defaults['enable_remote_server'])
        self.remote_port_spin.setValue(defaults['remote_port'])

        # Chord display
        self.chord_enable_check.setChecked(defaults['chord_display_enabled'])
        self.smart_chords_enable_check.setChecked(defaults['smart_chords_enabled'])
        self.chord_font_size_spin.setValue(defaults['chord_font_size'])

        # Marquee
        self._reset_marquee_defaults()

        QMessageBox.information(self, "Restored", "Settings have been restored to default values.")

    def open_activation(self):
        dlg = ActivationDialog(self)
        dlg.exec_()
        
        #752956683 jhepoy dizon
        #142376088 raining tacos
