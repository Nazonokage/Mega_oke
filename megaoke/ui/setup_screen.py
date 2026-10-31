"""
k_setup.py — MegaOke In-Painter Setup Screen
=============================================
Renders a Neon-Glass setup overlay matching the ui_overlays.py design language.
Activated by Ctrl+S; navigated entirely via keyboard (Up/Down/Left/Right) or
mouse clicks.  All settings keys are verified against megaoke.py load_config().

Public API
----------
SetupScreen(host_widget, parent)
    .show()              — make visible
    .hide()              — hide
    .is_visible()        — bool
    .handle_key(event)   — route QKeyEvent here (returns True if consumed)
    .handle_click(pos)   — route QMouseEvent.pos() here (QPointF)
    .draw(painter, rect) — call inside paintEvent of the host painter widget
    .apply_changes(win)  — write back to win.settings and hot-patch live state
    .load_settings(d)    — seed draft from settings dict before show()
    .set_midi_names(lst) — supply available MIDI output port names
    .set_main_window(win)— link to KaraokeApp for idle/BGV suppression

Signals (QObject)
-----------------
    settings_applied  — emitted when Apply is pressed
    dismissed         — emitted when Discard/Exit/Esc is pressed
"""

from PyQt5.QtCore import QObject, QPointF, QRectF, QTimer, Qt, pyqtSignal
from PyQt5.QtGui import (
    QBrush, QColor, QFont, QFontDatabase, QFontMetrics, QKeyEvent, QPainter, QPainterPath, QPen,
)
from PyQt5.QtGui import QLinearGradient   # not exported by config's wildcard
import math

# ---------------------------------------------------------------------------
# Palette — "Neon Glass" (mirrors _C dict in ui_overlays.py)
# ---------------------------------------------------------------------------

_GLASS_FILL    = QColor(12,  14,  22, 220)
_GLASS_BORDER  = QColor(255, 255, 255, 28)
_GLASS_SHINE   = QColor(255, 255, 255, 18)
_ACCENT_A      = QColor(  0, 212, 210, 255)   # cyan
_ACCENT_B      = QColor(139,  92, 246, 255)   # violet
_SEL_BG        = QColor( 30,  35,  60, 230)   # selected row bg
_SEL_BG_FOCUS  = QColor( 45,  50,  90, 245)   # selected + has keyboard focus
_TXT_PRIMARY   = QColor(240, 240, 255, 255)
_TXT_SECONDARY = QColor(160, 165, 200, 255)
_TXT_DIM       = QColor(100, 105, 140, 200)
_BTN_APPLY     = QColor( 22, 163, 120, 255)   # emerald
_BTN_DISC      = QColor(180,  55,  55, 255)   # red
_BTN_EXIT      = QColor( 70,  60, 130, 240)   # indigo

_FONT_UI   = "Arial"
_FONT_MONO = "Consolas"

# ---------------------------------------------------------------------------
# Cycler helpers
# ---------------------------------------------------------------------------

def _bool_cycle(val, _step):
    return not bool(val)

def _list_cycle(options):
    def _cycle(val, step):
        try:    idx = options.index(val)
        except ValueError: idx = 0
        return options[(idx + step) % len(options)]
    return _cycle

def _number_cycle(lo, hi, increment):
    """Stepped, clamped numeric cycle — does NOT wrap (clamps at lo/hi)."""
    def _cycle(val, step):
        try:    cur = int(val)
        except (TypeError, ValueError): cur = lo
        return max(lo, min(hi, cur + step * increment))
    return _cycle

def _color_cycle(presets):
    """presets = list of (hex_str, label)"""
    hexes = [p[0] for p in presets]
    def _cycle(val, step):
        try:    idx = hexes.index(val)
        except ValueError: idx = 0
        return hexes[(idx + step) % len(hexes)]
    return _cycle

# ---------------------------------------------------------------------------
# Lyric font family list — same source QFontComboBox uses in ui_dialogs.py
# (QFontDatabase), cached at module level so we only query it once.
# ---------------------------------------------------------------------------

_SYSTEM_FONT_FAMILIES: list = []

def _get_system_font_families() -> list:
    """Returns a sorted list of installed font family names (cached)."""
    global _SYSTEM_FONT_FAMILIES
    if not _SYSTEM_FONT_FAMILIES:
        try:
            families = list(QFontDatabase().families())
            # Drop Qt's "[xxx]" foundry/style-suffix duplicates if present and
            # keep only unique, non-empty names, sorted for predictable cycling.
            seen = set()
            clean = []
            for f in families:
                name = f.split('[')[0].strip()
                if name and name not in seen:
                    seen.add(name)
                    clean.append(name)
            clean.sort(key=str.lower)
            _SYSTEM_FONT_FAMILIES = clean or ["Arial"]
        except Exception:
            _SYSTEM_FONT_FAMILIES = ["Arial"]
    return _SYSTEM_FONT_FAMILIES

# ---------------------------------------------------------------------------
# Outline color presets  (label → resolved hex, used for display + cycling)
# ---------------------------------------------------------------------------

# Sentinel hex used for "Same as Highlight (Darker)" — never a real color.
_OUTLINE_DARKER_HL = "__darker_highlight__"

# Base outline options: preset colors + the "same as highlight (darker)" special
OUTLINE_BASE_OPTIONS = [
    ("White",                    "#ffffff"),
    ("Black",                    "#000000"),
    ("Dark Gray",                "#333333"),
    ("Light Gray",               "#bbbbbb"),
    ("Same as Highlight (Darker)", _OUTLINE_DARKER_HL),
]

# Highlight outline options: preset colors only (no "darker" option)
OUTLINE_HL_OPTIONS = [
    ("White",      "#ffffff"),
    ("Black",      "#000000"),
    ("Dark Gray",  "#333333"),
    ("Light Gray", "#bbbbbb"),
]

# Map option label → mode string written to settings
def _outline_base_mode(hex_val: str) -> str:
    return 'darker_highlight' if hex_val == _OUTLINE_DARKER_HL else 'preset'

def _outline_base_display(val) -> str:
    """val is the raw hex stored in draft (or the sentinel)."""
    for label, hx in OUTLINE_BASE_OPTIONS:
        if hx == val:
            return label
    return str(val) if val else "Black"

def _outline_hl_display(val) -> str:
    for label, hx in OUTLINE_HL_OPTIONS:
        if hx == val:
            return label
    return str(val) if val else "White"

def _outline_base_cycle(val, step):
    hexes = [hx for _, hx in OUTLINE_BASE_OPTIONS]
    try:    idx = hexes.index(val)
    except ValueError: idx = 0
    return hexes[(idx + step) % len(hexes)]

def _outline_hl_cycle(val, step):
    hexes = [hx for _, hx in OUTLINE_HL_OPTIONS]
    try:    idx = hexes.index(val)
    except ValueError: idx = 0
    return hexes[(idx + step) % len(hexes)]


# ---------------------------------------------------------------------------
# Color swatch presets
# ---------------------------------------------------------------------------

BASE_COLOR_PRESETS = [
    ("#FFFFFF", "White"), ("#FFFF00", "Yellow"), ("#00FFFF", "Cyan"),
    ("#FF69B4", "Pink"),  ("#90EE90", "Lt Green"), ("#ff7293", "Orange"),
    ("#87CEEB", "Sky"),   ("#FF5555", "Red"), ("#aaff00", "Lime"), 
    ("#d69dff", "Light purple"), ("#adadad", "Gray"),
]

HIGHLIGHT_COLOR_PRESETS = [
    ("#0000FF", "Blue"), ("#FF0000", "Red"), ("#00FF00", "Green"),
    ("#00e7e7", "Cyan"),  ("#ff007f", "Fuschia"), ("#ffaa00", "Gold"),
    ("#00aaff", "Light Blue"),  ("#AA44FF", "Purple"), ("#ff5500", "Orange"),
    ("#567e00", "Olive"), ("#ad5700", "Brown"),
]

# ---------------------------------------------------------------------------
# SECTIONS — settings key names verified against megaoke.py load_config()
# ---------------------------------------------------------------------------

SECTIONS = [
    ("General", [
        {"label": "Music Box",        "key": "music_box_enabled",    "type": "bool",
         "cycle_fn": _bool_cycle,     "display_fn": lambda v: "On" if v else "Off"},
        {"label": "Smart Link",       "key": "enable_remote_server", "type": "bool",
         "cycle_fn": _bool_cycle,     "display_fn": lambda v: "On" if v else "Off"},
        {"label": "Ranking Screen",   "key": "show_ranking_screen",  "type": "bool",
         "cycle_fn": _bool_cycle,     "display_fn": lambda v: "On" if v else "Off"},
        {"label": "New Songs Screen", "key": "show_new_songs_screen","type": "bool",
         "cycle_fn": _bool_cycle,     "display_fn": lambda v: "On" if v else "Off"},
        {"label": "Always on Top",    "key": "always_on_top",        "type": "bool",
         "cycle_fn": _bool_cycle,     "display_fn": lambda v: "On" if v else "Off"},
        {"label": "Startup",          "key": "startup_behavior",     "type": "choice",
         "options": ["Maximized", "Windowed", "Fullscreen"],
         "cycle_fn": _list_cycle(["Maximized", "Windowed", "Fullscreen"]),
         "display_fn": lambda v: str(v)},
        {"label": "Overlay UI Style", "key": "overlay_ui_style",    "type": "choice",
         "options": ["Default", "Legacy"],
         "cycle_fn": _list_cycle(["Default", "Legacy"]),
         "display_fn": lambda v: str(v) if v else "Default"},
        {"label": "Playing/Next Info","key": "show_playback_info",  "type": "bool",
         "cycle_fn": _bool_cycle,     "display_fn": lambda v: "On" if v else "Off"},
    ]),
    ("Lyrics", [
        {"label": "Display Mode",   "key": "lyric_display_mode", "type": "choice",
         "options": ["Default", "4 Lines"],
         "cycle_fn": _list_cycle(["Default", "4 Lines"]),
         "display_fn": lambda v: str(v)},
        {"label": "Font Style",     "key": "font_style",         "type": "choice",
         "options": ["Normal", "Bold", "Italic", "Bold Italic"],
         "cycle_fn": _list_cycle(["Normal", "Bold", "Italic", "Bold Italic"]),
         "display_fn": lambda v: str(v) if v else "Bold"},
        {"label": "Font Family",    "key": "font_family",        "type": "font_select",
         "cycle_fn": None,   # dynamic list — handled by _cycle_font in _cycle_option
         "display_fn": lambda v: str(v) if v else "Arial"},
        {"label": "Font Size",      "key": "font_size",          "type": "number",
         "cycle_fn": _number_cycle(8, 300, 2),
         "display_fn": lambda v: f"{int(v)} pt" if v is not None else "48 pt"},
        {"label": "Layout",         "key": "h_align_mode",       "type": "choice",
         "options": ["Center", "Left", "Right", "Left/Right Split"],
         "cycle_fn": _list_cycle(["Center", "Left", "Right", "Left/Right Split"]),
         "display_fn": lambda v: str(v)},
        {"label": "Position",       "key": "v_align",            "type": "choice",
         "options": ["Center", "Bottom"],
         "cycle_fn": _list_cycle(["Center", "Bottom"]),
         "display_fn": lambda v: str(v)},
        {"label": "Base Color",     "key": "base_color",         "type": "color",
         "presets": BASE_COLOR_PRESETS,
         "cycle_fn": _color_cycle(BASE_COLOR_PRESETS),
         "display_fn": lambda v: str(v)},
        {"label": "Highlight Color","key": "highlight_color",    "type": "color",
         "presets": HIGHLIGHT_COLOR_PRESETS,
         "cycle_fn": _color_cycle(HIGHLIGHT_COLOR_PRESETS),
         "display_fn": lambda v: str(v)},
        {"label": "Outline Base",   "key": "outline_base_color",  "type": "outline_preset",
         "options": OUTLINE_BASE_OPTIONS,
         "cycle_fn": _outline_base_cycle,
         "display_fn": _outline_base_display},
        {"label": "Outline Highlight", "key": "outline_highlight_color", "type": "outline_preset",
         "options": OUTLINE_HL_OPTIONS,
         "cycle_fn": _outline_hl_cycle,
         "display_fn": _outline_hl_display},
        {"label": "Glow",           "key": "glow_enabled",       "type": "bool",
         "cycle_fn": _bool_cycle,    "display_fn": lambda v: "On" if v else "Off"},
        {"label": "Romanization",   "key": "romanization_enabled","type": "bool",
         "cycle_fn": _bool_cycle,    "display_fn": lambda v: "On" if v else "Off"},
        {"label": "Ruby Text",      "key": "ruby_enabled",       "type": "bool",
         "cycle_fn": _bool_cycle,    "display_fn": lambda v: "On" if v else "Off"},
        {"label": "Shadow Box",     "key": "lyric_shadow_enabled","type": "bool",
         "cycle_fn": _bool_cycle,    "display_fn": lambda v: "On" if v else "Off"},
        {"label": "Line Transition","key": "lyric_transition_mode","type": "choice",
         "options": ["Off", "Fade In", "Crossfade", "Slide Up", "Push Up", "Wipe",
                     "Left Right Slide", "Flip", "Squeeze", "Pop Bounce", "CRT TV", "Random"],
         "cycle_fn": _list_cycle(["Off", "Fade In", "Crossfade", "Slide Up", "Push Up", "Wipe",
                                   "Left Right Slide", "Flip", "Squeeze", "Pop Bounce", "CRT TV", "Random"]),
         "display_fn": lambda v: str(v) if v else "Off"},
    ]),
    ("Video", [
        {"label": "Background Type","key": "bg_type",            "type": "choice",
         "options": ["Solid Color", "Background Image", "Background Video (Mixed)",
                     "Background Video (By Folders)", "Camera"],
         "cycle_fn": _list_cycle(["Solid Color", "Background Image",
                                   "Background Video (Mixed)",
                                   "Background Video (By Folders)", "Camera"]),
         "display_fn": lambda v: str(v)},
        {"label": "Adult BGV",      "key": "enable_sexy_bgv",   "type": "bool",
         "cycle_fn": _bool_cycle,   "display_fn": lambda v: "On" if v else "Off"},
        {"label": "BGV Random",     "key": "bg_video_random",   "type": "bool",
         "cycle_fn": _bool_cycle,   "display_fn": lambda v: "On" if v else "Off"},
        {"label": "BGV Loop",       "key": "bg_video_loop",     "type": "bool",
         "cycle_fn": _bool_cycle,   "display_fn": lambda v: "On" if v else "Off"},
    ]),
    ("Scoring", [
        {"label": "Score Mode",     "key": "score_mode",         "type": "choice",
         "options": ["OFF (scoring off)", "No MIC for random scoring",
                     "By MIC for accurate scoring"],
         "cycle_fn": _list_cycle(["OFF (scoring off)",
                                   "No MIC for random scoring",
                                   "By MIC for accurate scoring"]),
         "display_fn": lambda v: str(v)},
        {"label": "Difficulty",     "key": "score_difficulty",   "type": "choice",
         "options": ["High", "Normal", "Low"],
         "cycle_fn": _list_cycle(["High", "Normal", "Low"]),
         "display_fn": lambda v: str(v)},
        {"label": "Score Theme",    "key": "score_display_mode", "type": "choice",
         "options": ["Default", "New", "Lotto", "Mega"],
         "cycle_fn": _list_cycle(["Default", "New", "Lotto", "Mega"]),
         "display_fn": lambda v: str(v) if v else "Default"},
    ]),
    ("MIDI", [
        {"label": "Output (Primary)", "key": "midi_device",      "type": "midi_select",
         "cycle_fn": None,
         "display_fn": lambda v: (v[:28] + "…") if v and len(v) > 29 else (v or "Default")},
        {"label": "Dual Port",        "key": "dual_midi_port",   "type": "bool",
         "cycle_fn": _bool_cycle,     "display_fn": lambda v: "On" if v else "Off"},
        {"label": "Output (Secondary)","key": "midi_device_2",   "type": "midi_select",
         "cycle_fn": None,
         "display_fn": lambda v: (v[:28] + "…") if v and len(v) > 29 else (v or "Default"),
         "depends_on": ("dual_midi_port", True)},
        {"label": "Melody Channel",   "key": "melody_channel",   "type": "choice",
         "options": [0, 3],   # 0 = CH 1, 3 = CH 4 (zero-indexed)
         "cycle_fn": _list_cycle([0, 3]),
         "display_fn": lambda v: f"CH {int(v)+1}" if v is not None else "CH 1"},
        {"label": "Soundfont…",       "key": None,               "type": "action",
         "action": "_open_bassmidi",
         "display_fn": lambda v: "Configure"},
    ]),
    ("Config", [
        {"label": "Apply Changes",    "key": None,  "type": "action",
         "action": "_do_apply",
         "display_fn": lambda v: "Apply"},
        {"label": "Discard Changes",  "key": None,  "type": "action",
         "action": "_do_discard",
         "display_fn": lambda v: "Discard"},
        {"label": "Exit Setup",       "key": None,  "type": "action",
         "action": "_do_exit",
         "display_fn": lambda v: "Exit"},
    ]),
]

SECTION_NAMES = [s[0] for s in SECTIONS]


# ---------------------------------------------------------------------------
# SetupScreen
# ---------------------------------------------------------------------------

class SetupScreen(QObject):
    """
    Neon-Glass setup overlay, rendered entirely inside the host painter widget.
    """

    settings_applied = pyqtSignal()
    dismissed        = pyqtSignal()

    # ── geometry constants (base values; scaled at draw-time) ──────────────
    _RADIUS      = 18.0
    _PAD         = 18.0        # overridden in draw() from screen size
    _LEFT_W_FRAC = 0.22        # fraction of box width
    _ROW_H       = 42.0        # overridden in draw() from screen size
    _BTN_W       = 130.0       # overridden in draw() from screen size
    _BTN_H       = 38.0        # overridden in draw() from screen size

    # ── responsive scaling helpers ───────────────────────────────────────────
    @staticmethod
    def _scale(W: float, H: float) -> float:
        """Compute a UI scale factor from screen dimensions (1.0 at 1080p)."""
        base_diag = (1920.0**2 + 1080.0**2) ** 0.5
        diag = (W**2 + H**2) ** 0.5
        return max(0.60, min(2.5, diag / base_diag))

    # ── init ─────────────────────────────────────────────────────────────────

    def __init__(self, host_widget, parent=None):
        super().__init__(parent)

        self._host        = host_widget
        self._visible     = False
        self._main_window = None

        self._draft    : dict = {}
        self._original : dict = {}
        self._midi_names : list = []

        # Navigation
        self._sec_idx  = 0
        self._row_idx  = 0
        self._focus    = "LEFT"    # "LEFT" | "RIGHT"
        self._editing  = False     # True = Enter was pressed, red edit-mode active
        self._color_grid_mode = False   # True = color swatch grid is keyboard-navigable
        self._color_sel_idx   = 0       # index of highlighted swatch in grid

        # Scroll offset for right panel (first visible row index)
        self._scroll   = 0

        # Cached hit-rects (rebuilt each draw)
        self._left_rows  : list = []
        self._right_rows : list = []
        self._row_click_zones : dict = {}   # abs_row_idx -> {'left_arrow':QRectF,'right_arrow':QRectF,'swatches':[(QRectF,hex),...]}
        self._btn_apply   = QRectF()
        self._btn_discard = QRectF()
        self._btn_exit    = QRectF()
        self._scroll_up_r = QRectF()
        self._scroll_dn_r = QRectF()
        self._right_panel_rect = QRectF()
        self._footer_exit_r    = QRectF()
        self._footer_adv_r     = QRectF()
        self._footer_apply_r   = QRectF()
        self._footer_discard_r = QRectF()

        # Blink for focused row
        self._blink_on    = True
        self._blink_timer = QTimer(self)
        self._blink_timer.setInterval(530)
        self._blink_timer.timeout.connect(self._on_blink)

    # ── public API ───────────────────────────────────────────────────────────

    def set_main_window(self, win):
        self._main_window = win

    def set_midi_names(self, names: list):
        self._midi_names = list(names)

    def load_settings(self, settings: dict):
        import copy
        self._original = copy.deepcopy(settings)
        self._draft    = copy.deepcopy(settings)
        # ── Remap outline_base_color to sentinel when mode is darker_highlight ──
        # The advanced dialog stores the resolved hex in outline_base_color, but
        # k_setup uses the sentinel _OUTLINE_DARKER_HL to represent that option.
        if self._draft.get('outline_base_mode') == 'darker_highlight':
            self._draft['outline_base_color'] = _OUTLINE_DARKER_HL

    def show(self):
        if self._visible:
            return
        self._visible  = True
        self._sec_idx  = 0
        self._row_idx  = 0
        self._focus    = "LEFT"
        self._scroll   = 0
        self._editing  = False
        self._color_grid_mode = False
        self._color_sel_idx   = 0
        self._blink_on = True
        self._blink_timer.start()
        self._suppress_app_ui(True)
        self._host.update()

    def hide(self):
        self._visible = False
        self._blink_timer.stop()
        self._suppress_app_ui(False)
        self._host.update()

    def is_visible(self) -> bool:
        return self._visible

    # ── idle / BGV suppression ───────────────────────────────────────────────

    def _suppress_app_ui(self, suppress: bool):
        win = self._main_window
        if win is None:
            return
        painter = getattr(win, 'painter', None)
        if suppress:
            self._saved_ui_state = getattr(painter, 'ui_state', None) if painter else None
            if painter and painter.ui_state == 'IDLE':
                painter.ui_state = 'SETUP_HIDDEN_IDLE'
            for attr in ('video_thread', 'mtv_bgv_thread'):
                t = getattr(win, attr, None)
                if t and getattr(t, 'player', None):
                    try: t.player.set_pause(1)
                    except Exception: pass
        else:
            saved = getattr(self, '_saved_ui_state', None)
            if painter and painter.ui_state == 'SETUP_HIDDEN_IDLE':
                painter.ui_state = saved if saved else 'IDLE'
            for attr in ('video_thread', 'mtv_bgv_thread'):
                t = getattr(win, attr, None)
                if t and getattr(t, 'player', None):
                    try: t.player.set_pause(0)
                    except Exception: pass

    # ── key handler ──────────────────────────────────────────────────────────

    def handle_key(self, event: QKeyEvent) -> bool:
        if not self._visible:
            return False

        key  = event.key()
        mods = event.modifiers()

        # ── Color grid mode (Enter on a color row) ───────────────────────────
        if self._color_grid_mode:
            _, options = SECTIONS[self._sec_idx]
            opt = options[self._row_idx] if options else None
            presets = opt.get("presets", []) if opt else []
            n = len(presets)
            if key == Qt.Key_Escape:
                self._color_grid_mode = False
                self._host.update(); return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                # Commit current swatch
                if opt and presets and 0 <= self._color_sel_idx < n:
                    hex_col = presets[self._color_sel_idx][0]
                    self._draft[opt["key"]] = hex_col
                self._color_grid_mode = False
                self._host.update(); return True
            if key == Qt.Key_Left:
                self._color_sel_idx = (self._color_sel_idx - 1) % n
                self._host.update(); return True
            if key == Qt.Key_Right:
                self._color_sel_idx = (self._color_sel_idx + 1) % n
                self._host.update(); return True
            # Up/Down navigate rows but leave grid mode
            if key == Qt.Key_Up and options:
                self._color_grid_mode = False
                self._row_idx = (self._row_idx - 1) % len(options)
                self._clamp_scroll(options)
                self._host.update(); return True
            if key == Qt.Key_Down and options:
                self._color_grid_mode = False
                self._row_idx = (self._row_idx + 1) % len(options)
                self._clamp_scroll(options)
                self._host.update(); return True
            return True  # swallow everything else

        # ── Edit mode (Enter was pressed on a row — row glows red) ───────────
        if self._editing:
            if key == Qt.Key_Escape:
                # Exit edit mode without dismissing the overlay
                self._editing = False
                self._host.update(); return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                # Second Enter — exit edit mode
                self._editing = False
                self._host.update(); return True
            if key == Qt.Key_Left:
                self._cycle_option(-1); return True
            if key == Qt.Key_Right:
                self._cycle_option(+1); return True
            # Up/Down — move to adjacent row, stay in edit mode
            _, options = SECTIONS[self._sec_idx]
            if key == Qt.Key_Up and options:
                self._row_idx = (self._row_idx - 1) % len(options)
                self._clamp_scroll(options)
                self._color_grid_mode = False
                self._host.update(); return True
            if key == Qt.Key_Down and options:
                self._row_idx = (self._row_idx + 1) % len(options)
                self._clamp_scroll(options)
                self._color_grid_mode = False
                self._host.update(); return True
            return True   # swallow everything else while editing

        # ── Global dismiss (only when NOT in edit mode) ───────────────────────
        if (key == Qt.Key_S and (mods & Qt.ControlModifier)) or key == Qt.Key_Escape:
            self._do_exit()
            return True

        _, options = SECTIONS[self._sec_idx]

        if self._focus == "LEFT":
            if key == Qt.Key_Up:
                self._sec_idx = (self._sec_idx - 1) % len(SECTIONS)
                self._row_idx = 0; self._scroll = 0
                self._color_grid_mode = False
                self._host.update(); return True
            if key == Qt.Key_Down:
                self._sec_idx = (self._sec_idx + 1) % len(SECTIONS)
                self._row_idx = 0; self._scroll = 0
                self._color_grid_mode = False
                self._host.update(); return True
            if key in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter):
                self._focus = "RIGHT"; self._row_idx = 0; self._scroll = 0
                self._color_grid_mode = False
                self._host.update(); return True
        else:
            if key == Qt.Key_Left:
                self._focus = "LEFT"; self._color_grid_mode = False; self._host.update(); return True
            if key == Qt.Key_Up:
                if options:
                    self._row_idx = (self._row_idx - 1) % len(options)
                    self._clamp_scroll(options)
                    self._color_grid_mode = False
                    self._host.update()
                return True
            if key == Qt.Key_Down:
                if options:
                    self._row_idx = (self._row_idx + 1) % len(options)
                    self._clamp_scroll(options)
                    self._color_grid_mode = False
                    self._host.update()
                return True
            if key in (Qt.Key_Return, Qt.Key_Enter):
                opt = options[self._row_idx] if options else None
                if opt:
                    if opt["type"] == "action":
                        self._run_action(opt)
                    elif opt["type"] == "color":
                        # Enter → color grid navigation mode
                        presets = opt.get("presets", [])
                        current = self._draft.get(opt["key"])
                        hexes = [p[0] for p in presets]
                        try:    self._color_sel_idx = hexes.index(current)
                        except ValueError: self._color_sel_idx = 0
                        self._color_grid_mode = True
                        self._host.update()
                    else:
                        # Enter → enter red edit mode for this row
                        self._editing = True
                        self._host.update()
                return True

        return False

    # ── click handler ────────────────────────────────────────────────────────

    def handle_click(self, pos: QPointF):
        if not self._visible:
            return

        # Scroll arrows
        if self._scroll_up_r.contains(pos):
            self._scroll = max(0, self._scroll - 1)
            self._host.update(); return
        if self._scroll_dn_r.contains(pos):
            _, options = SECTIONS[self._sec_idx]
            max_scroll = self._max_scroll(options)
            self._scroll = min(max_scroll, self._scroll + 1)
            self._host.update(); return

        # Left panel
        for i, r in enumerate(self._left_rows):
            if r.contains(pos):
                self._sec_idx = i
                self._focus   = "RIGHT"
                self._row_idx = 0
                self._scroll  = 0
                self._editing = False
                self._host.update(); return

        # Right panel — direct-click zones (‹ › arrows, color swatches).
        # These act immediately on a single click, without needing the
        # row to already be selected first.
        _, options = SECTIONS[self._sec_idx]
        for abs_i, zones in self._row_click_zones.items():
            if abs_i >= len(options):
                continue
            opt = options[abs_i]
            if self._is_disabled(opt):
                continue

            left_arr  = zones.get('left_arrow')
            right_arr = zones.get('right_arrow')
            if left_arr is not None and left_arr.contains(pos):
                self._focus   = "RIGHT"
                self._row_idx = abs_i
                self._editing = False
                self._color_grid_mode = False
                self._cycle_option(-1)
                self._host.update(); return
            if right_arr is not None and right_arr.contains(pos):
                self._focus   = "RIGHT"
                self._row_idx = abs_i
                self._editing = False
                self._color_grid_mode = False
                self._cycle_option(+1)
                self._host.update(); return

            for sw_rect, hex_col in zones.get('swatches', []):
                if sw_rect.contains(pos):
                    self._focus   = "RIGHT"
                    self._row_idx = abs_i
                    self._editing = False
                    self._color_grid_mode = False
                    if opt.get("key"):
                        self._draft[opt["key"]] = hex_col
                    self._host.update(); return

        # Right panel rows
        for i, r in enumerate(self._right_rows):
            abs_i = i + self._scroll
            if abs_i >= len(options):
                break
            if r.contains(pos):
                if self._focus != "RIGHT" or abs_i != self._row_idx:
                    self._focus   = "RIGHT"
                    self._row_idx = abs_i
                    self._editing = False
                    self._color_grid_mode = False
                    self._host.update()
                else:
                    opt = options[abs_i]
                    if opt["type"] == "action":
                        self._run_action(opt)
                    elif opt["type"] == "color":
                        # Click same color row → enter grid mode
                        presets = opt.get("presets", [])
                        current = self._draft.get(opt["key"])
                        hexes = [p[0] for p in presets]
                        try:    self._color_sel_idx = hexes.index(current)
                        except ValueError: self._color_sel_idx = 0
                        self._color_grid_mode = True
                        self._host.update()
                    else:
                        # Click same row again → toggle edit mode
                        self._editing = not self._editing
                        self._cycle_option(+1) if not self._editing else None
                        self._host.update()
                return

        # Footer buttons
        if self._footer_apply_r.contains(pos):
            self._do_apply()
            return
        if self._footer_discard_r.contains(pos):
            self._do_discard()
            return
        if self._footer_exit_r.contains(pos):
            self._do_exit()
            return

        # Footer Advanced Setup button
        if self._footer_adv_r.contains(pos):
            self._open_advanced()
            return

        # (Apply/Discard/Exit are now action rows in the Config section)

    def handle_wheel(self, delta: int):
        """Handle mouse wheel scroll in the right panel. delta > 0 = scroll up."""
        if not self._visible:
            return
        _, options = SECTIONS[self._sec_idx]
        if not options:
            return
        if delta < 0:
            max_scroll = self._max_scroll(options)
            self._scroll = min(max_scroll, self._scroll + 1)
        else:
            self._scroll = max(0, self._scroll - 1)
        self._host.update()

    # ── draw ─────────────────────────────────────────────────────────────────

    def draw(self, painter: QPainter, widget_rect: QRectF):
        if not self._visible:
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.TextAntialiasing)

        W = widget_rect.width()
        H = widget_rect.height()
        sc = self._scale(W, H)

        # ── Responsive geometry ───────────────────────────────────────────────
        # Row height — taller for comfortable touch/click targets
        row_h    = max(50.0, min(90.0, 64.0 * sc))
        pad      = max(14.0, min(28.0, 20.0 * sc))
        title_h  = max(90.0, min(140.0, H * 0.14))   # taller title bar   # tall title bar for big heading
        btn_h    = max(36.0, min(58.0, 46.0 * sc))
        btn_w    = max(130.0, min(210.0, 160.0 * sc))

        # Store for scroll helpers (they use _ROW_H / _right_panel_rect)
        self._ROW_H_eff  = row_h
        self._BTN_H_eff  = btn_h
        self._BTN_W_eff  = btn_w
        self._PAD_eff    = pad
        self._SC_eff     = sc

        # Scrim
        painter.fillRect(widget_rect, QColor(0, 0, 0, 170))

        # Outer box — slightly more compact than before
        box_w = max(500.0, W * 0.80)
        box_h = max(380.0, H * 0.82)
        box_x = (W - box_w) / 2
        box_y = (H - box_h) / 2
        outer = QRectF(box_x, box_y, box_w, box_h)

        self._draw_glass_panel(painter, outer)

        # Title bar
        self._draw_title_bar(painter, QRectF(outer.x(), outer.y(), outer.width(), title_h), sc)

        # Layout
        left_w    = max(140.0, box_w * 0.22)
        footer_h  = max(32.0, min(46.0, 38.0 * sc))
        footer_pad = max(6.0, 8.0 * sc)
        content_y = outer.y() + title_h + pad
        content_h = outer.height() - title_h - pad - footer_h - footer_pad * 2

        left_rect  = QRectF(outer.x() + pad, content_y, left_w, content_h)
        right_rect = QRectF(outer.x() + pad + left_w + pad,
                            content_y,
                            outer.width() - left_w - pad * 3,
                            content_h)
        self._right_panel_rect = right_rect

        self._draw_left_panel(painter, left_rect, sc)
        self._draw_right_panel(painter, right_rect, sc)

        # Footer navigation hints — inside the glass box
        footer_y = outer.bottom() - footer_h - footer_pad
        footer_rect = QRectF(outer.x() + pad, footer_y,
                             outer.width() - pad * 2, footer_h)
        self._draw_footer(painter, footer_rect, sc)

        # Buttons are now part of the Config section in the right panel
        # Clear old button rects so old click targets don't fire
        self._btn_apply   = QRectF()
        self._btn_discard = QRectF()
        self._btn_exit    = QRectF()

        painter.restore()

    # ── footer nav hints ─────────────────────────────────────────────────────

    def _draw_footer(self, painter: QPainter, rect: QRectF, sc: float = 1.0):
        # Subtle top separator line
        sep_grad = QLinearGradient(rect.x(), rect.y(), rect.right(), rect.y())
        sep_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        sep_grad.setColorAt(0.15, QColor(255, 255, 255, 30))
        sep_grad.setColorAt(0.85, QColor(255, 255, 255, 30))
        sep_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(QPen(QBrush(sep_grad), 1.0))
        painter.drawLine(QPointF(rect.x(), rect.y()), QPointF(rect.right(), rect.y()))

        fnt_sz  = max(9, int(10.0 * sc))
        lbl_sz  = max(8, int(9.5 * sc))
        badge_h = max(18.0, min(26.0, rect.height() * 0.62))
        pad_x   = max(6.0, 8.0 * sc)
        cy      = rect.y() + rect.height() / 2

        def _draw_badge(cx_start, text, color=None):
            """Draw a key-cap badge pill. Returns right edge x."""
            fm = QFontMetrics(QFont(_FONT_UI, fnt_sz, QFont.Bold))
            tw = fm.horizontalAdvance(text)
            bw = tw + pad_x * 2
            bx = cx_start
            by = cy - badge_h / 2
            br = QRectF(bx, by, bw, badge_h)
            bp = QPainterPath(); bp.addRoundedRect(br, 5, 5)
            # Badge fill — dark glass with subtle shine
            bg = QLinearGradient(bx, by, bx, by + badge_h)
            bg.setColorAt(0.0, QColor(80, 85, 110, 220))
            bg.setColorAt(0.45, QColor(55, 58, 85, 230))
            bg.setColorAt(1.0, QColor(35, 38, 60, 240))
            painter.fillPath(bp, QBrush(bg))
            # Shine strip
            painter.save()
            painter.setClipPath(bp)
            sh = QLinearGradient(bx, by, bx, by + badge_h * 0.4)
            sh.setColorAt(0.0, QColor(255, 255, 255, 45))
            sh.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(QRectF(bx, by, bw, badge_h * 0.4), QBrush(sh))
            painter.restore()
            # Border
            col = color or _ACCENT_A
            painter.setPen(QPen(QColor(col.red(), col.green(), col.blue(), 140), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(bp)
            # Text
            painter.setFont(QFont(_FONT_UI, fnt_sz, QFont.Bold))
            painter.setPen(col)
            painter.drawText(br, Qt.AlignCenter, text)
            return bx + bw

        def _draw_label(x, text):
            painter.setFont(QFont(_FONT_UI, lbl_sz))
            painter.setPen(_TXT_DIM)
            fm = QFontMetrics(painter.font())
            tw = fm.horizontalAdvance(text)
            r  = QRectF(x, rect.y(), tw + 4, rect.height())
            painter.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, text)
            return x + tw + max(14.0, 18.0 * sc)  # gap after label

        gap = max(10.0, 14.0 * sc)   # gap between badge and its label
        grp = max(22.0, 30.0 * sc)   # gap between groups

        x = rect.x()

        # ── Advanced Setup button — left-aligned, amber glass ─────────────────
        adv_lbl  = "⚙  Advanced Setup"
        _BTN_ADV = QColor(180, 110, 20, 255)   # amber
        fm_adv   = QFontMetrics(QFont(_FONT_UI, fnt_sz, QFont.Bold))
        adv_w    = fm_adv.horizontalAdvance(adv_lbl) + pad_x * 3
        adv_w    = max(adv_w, 120.0 * sc)
        adv_h    = badge_h + 4
        adv_y    = cy - adv_h / 2
        adv_r    = QRectF(x, adv_y, adv_w, adv_h)
        self._footer_adv_r = adv_r

        ap = QPainterPath(); ap.addRoundedRect(adv_r, 7, 7)
        ag = QLinearGradient(x, adv_y, x, adv_y + adv_h)
        ag.setColorAt(0.0, _BTN_ADV.lighter(135))
        ag.setColorAt(0.5, _BTN_ADV)
        ag.setColorAt(1.0, _BTN_ADV.darker(115))
        painter.fillPath(ap, QBrush(ag))
        painter.save()
        painter.setClipPath(ap)
        ash = QLinearGradient(x, adv_y, x, adv_y + adv_h * 0.4)
        ash.setColorAt(0.0, QColor(255, 255, 255, 55))
        ash.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillRect(QRectF(x, adv_y, adv_w, adv_h * 0.4), QBrush(ash))
        painter.restore()
        painter.setPen(QPen(QColor(255, 255, 255, 80), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(ap)
        painter.setFont(QFont(_FONT_UI, fnt_sz, QFont.Bold))
        painter.setPen(QColor(255, 255, 255, 235))
        painter.drawText(adv_r, Qt.AlignCenter, adv_lbl)

        x = adv_r.right() + grp   # nav hints start after the button

        # Group 1: ↑↓  ←→  Navigate
        x2 = _draw_badge(x, "↑↓")
        x2 += max(3.0, 4.0 * sc)
        x2 = _draw_badge(x2, "←→")
        x2 += gap
        x2 = _draw_label(x2, "Navigate")

        # Group 2: Enter  Select/Edit
        x2 = _draw_badge(x2, "↵ Enter")
        x2 += gap
        x2 = _draw_label(x2, "Select / Edit")

        # Group 3: Click  Touch/Click
        x2 = _draw_badge(x2, "Click")
        x2 += gap
        x2 = _draw_label(x2, "Touch / Click")

        # ── Right-side action buttons: Apply | Discard | Exit ─────────────────
        # Draw right-to-left so we can chain positions cleanly.
        btn_gap  = max(6.0, 8.0 * sc)
        btn_h    = badge_h + 4
        btn_y    = cy - btn_h / 2

        def _draw_action_btn(right_edge, label, base_col):
            """Draw a glass action button flush to right_edge. Returns left edge x."""
            fm_b = QFontMetrics(QFont(_FONT_UI, fnt_sz, QFont.Bold))
            bw   = fm_b.horizontalAdvance(label) + pad_x * 3
            bw   = max(bw, 80.0 * sc)
            bx   = right_edge - bw
            br   = QRectF(bx, btn_y, bw, btn_h)
            bp   = QPainterPath(); bp.addRoundedRect(br, 7, 7)
            # Gradient fill
            bg = QLinearGradient(bx, btn_y, bx, btn_y + btn_h)
            bg.setColorAt(0.0, base_col.lighter(130))
            bg.setColorAt(0.5, base_col)
            bg.setColorAt(1.0, base_col.darker(115))
            painter.fillPath(bp, QBrush(bg))
            # Shine
            painter.save()
            painter.setClipPath(bp)
            sh = QLinearGradient(bx, btn_y, bx, btn_y + btn_h * 0.4)
            sh.setColorAt(0.0, QColor(255, 255, 255, 55))
            sh.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(QRectF(bx, btn_y, bw, btn_h * 0.4), QBrush(sh))
            painter.restore()
            # Border
            painter.setPen(QPen(QColor(255, 255, 255, 80), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(bp)
            # Label
            painter.setFont(QFont(_FONT_UI, fnt_sz, QFont.Bold))
            painter.setPen(QColor(255, 255, 255, 235))
            painter.drawText(br, Qt.AlignCenter, label)
            return br

        # Exit — rightmost
        exit_r = _draw_action_btn(rect.right(), "✕  Exit", _BTN_EXIT)
        self._footer_exit_r = exit_r

        # Discard — left of Exit
        discard_r = _draw_action_btn(exit_r.left() - btn_gap, "↩  Discard", _BTN_DISC)
        self._footer_discard_r = discard_r

        # Apply — left of Discard
        apply_r = _draw_action_btn(discard_r.left() - btn_gap, "✔  Apply", _BTN_APPLY)
        self._footer_apply_r = apply_r

    # ── glass panel ──────────────────────────────────────────────────────────

    def _draw_glass_panel(self, painter: QPainter, rect: QRectF):
        r = self._RADIUS
        path = QPainterPath()
        path.addRoundedRect(rect, r, r)

        # Fill
        painter.setBrush(QBrush(_GLASS_FILL))
        painter.setPen(Qt.NoPen)
        painter.drawPath(path)

        # Shine strip
        shine_h = rect.height() * 0.28
        grad = QLinearGradient(rect.x(), rect.y(), rect.x(), rect.y() + shine_h)
        grad.setColorAt(0.0, _GLASS_SHINE)
        grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.save()
        painter.setClipPath(path)
        painter.setBrush(QBrush(grad))
        painter.drawRect(QRectF(rect.x(), rect.y(), rect.width(), shine_h))
        painter.restore()

        # Border — cyan→violet gradient
        border_grad = QLinearGradient(rect.x(), rect.y(), rect.right(), rect.y())
        border_grad.setColorAt(0.0,  QColor(_ACCENT_A.red(), _ACCENT_A.green(), _ACCENT_A.blue(), 160))
        border_grad.setColorAt(0.5,  QColor(255, 255, 255, 40))
        border_grad.setColorAt(1.0,  QColor(_ACCENT_B.red(), _ACCENT_B.green(), _ACCENT_B.blue(), 160))
        painter.setPen(QPen(QBrush(border_grad), 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)

    # ── title bar ────────────────────────────────────────────────────────────

    def _draw_title_bar(self, painter: QPainter, rect: QRectF, sc: float = 1.0):
        # Dark tinted top strip (matches search panel header style)
        top_path = QPainterPath()
        top_path.addRoundedRect(rect, self._RADIUS, self._RADIUS)
        clip_fill = QPainterPath()
        clip_fill.addRect(rect.x(), rect.y() + rect.height() / 2,
                          rect.width(), rect.height() / 2)
        top_path = top_path.united(clip_fill)
        painter.fillPath(top_path, QBrush(QColor(10, 8, 25, 200)))

        # Cyan→violet top stripe (3px, same as search panel)
        stripe_h = 3.0
        stripe_grad = QLinearGradient(rect.x(), rect.y(), rect.right(), rect.y())
        stripe_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        stripe_grad.setColorAt(0.2, _ACCENT_B)
        stripe_grad.setColorAt(0.5, _ACCENT_A)
        stripe_grad.setColorAt(0.8, _ACCENT_B)
        stripe_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        top_clip = QPainterPath()
        top_clip.addRoundedRect(rect, self._RADIUS, self._RADIUS)
        painter.save()
        painter.setClipPath(top_clip)
        painter.fillRect(QRectF(rect.x(), rect.y(), rect.width(), stripe_h),
                         QBrush(stripe_grad))
        painter.restore()

        # Accent underline separator
        sep_y = rect.bottom() - 1.0
        line_grad = QLinearGradient(rect.x(), sep_y, rect.right(), sep_y)
        line_grad.setColorAt(0.0, QColor(_ACCENT_A.red(), _ACCENT_A.green(), _ACCENT_A.blue(), 0))
        line_grad.setColorAt(0.3, _ACCENT_A)
        line_grad.setColorAt(0.7, _ACCENT_B)
        line_grad.setColorAt(1.0, QColor(_ACCENT_B.red(), _ACCENT_B.green(), _ACCENT_B.blue(), 0))
        painter.setPen(QPen(QBrush(line_grad), 1.5))
        painter.drawLine(QPointF(rect.x() + 16, sep_y), QPointF(rect.right() - 16, sep_y))

        # Gear icon — sized relative to title bar height for proper proportions
        icon_sz  = max(30.0, min(52.0, rect.height() * 0.55))
        icon_pad = max(16.0, 20.0 * sc)
        icon_rect = QRectF(rect.x() + icon_pad,
                           rect.y() + (rect.height() - icon_sz) / 2,
                           icon_sz, icon_sz)
        # Draw a simple settings gear circle as accent dot
        gear_col = _ACCENT_A
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QBrush(QColor(gear_col.red(), gear_col.green(), gear_col.blue(), 30)))
        painter.setPen(QPen(gear_col, 1.5))
        painter.drawRoundedRect(icon_rect, 6, 6)
        # "⚙" glyph centered in it
        painter.setFont(QFont(_FONT_UI, max(10, int(icon_sz * 0.60)), QFont.Bold))
        painter.setPen(gear_col)
        painter.drawText(icon_rect, Qt.AlignCenter, "⚙")
        painter.restore()

        # Title text — sized to fill about 38% of the title bar height
        title_font_sz = max(18, int(rect.height() * 0.38))
        painter.setFont(QFont(_FONT_UI, title_font_sz, QFont.Bold))
        painter.setPen(_TXT_PRIMARY)
        title_x = icon_rect.right() + max(10.0, 14.0 * sc)
        painter.drawText(
            QRectF(title_x, rect.y(), rect.width() * 0.55, rect.height()),
            Qt.AlignVCenter | Qt.AlignLeft, "Setup"
        )

        # Hint — right-aligned, small fixed size independent of title
        hint_sz = max(9, int(rect.height() * 0.17))
        painter.setFont(QFont(_FONT_UI, hint_sz))
        painter.setPen(_TXT_DIM)
        painter.drawText(
            QRectF(rect.x(), rect.y(), rect.width() - 18, rect.height()),
            Qt.AlignVCenter | Qt.AlignRight, "System Configuration"
        )

    # ── left panel ───────────────────────────────────────────────────────────

    def _draw_left_panel(self, painter: QPainter, rect: QRectF, sc: float = 1.0):
        self._left_rows = []
        n       = len(SECTIONS)

        # Label font size — prominent, readable at any screen size
        lbl_sz  = max(15, int(19.0 * sc))
        arr_sz  = max(17, int(21.0 * sc))
        bar_w   = max(4.0, 5.0 * sc)

        # Row height: fixed per row, not stretched across the whole panel height
        row_h   = max(44.0, min(64.0, lbl_sz * 3.2))

        for i, (name, _) in enumerate(SECTIONS):
            r = QRectF(rect.x(), rect.y() + i * row_h, rect.width(), row_h)
            self._left_rows.append(r)
            is_sel = (i == self._sec_idx)

            if is_sel:
                sel_path = QPainterPath()
                sel_path.addRoundedRect(r.adjusted(3, 2, -3, -2), 8, 8)
                if self._focus == "LEFT" and self._blink_on:
                    col = QColor(50, 45, 110, 240)
                else:
                    col = QColor(35, 30, 85, 220)
                painter.fillPath(sel_path, QBrush(col))
                # Left accent bar — cyan glow strip
                accent_bar = QRectF(r.x() + 3, r.y() + 6, bar_w, r.height() - 12)
                painter.fillRect(accent_bar, _ACCENT_A)

                # Subtle glow behind accent bar
                glow_rect = QRectF(r.x() + 3, r.y() + 4, bar_w + 6, r.height() - 8)
                glow_grad = QLinearGradient(glow_rect.x(), glow_rect.y(),
                                            glow_rect.right(), glow_rect.y())
                glow_grad.setColorAt(0.0, QColor(_ACCENT_A.red(), _ACCENT_A.green(),
                                                  _ACCENT_A.blue(), 60))
                glow_grad.setColorAt(1.0, QColor(_ACCENT_A.red(), _ACCENT_A.green(),
                                                  _ACCENT_A.blue(), 0))
                painter.save()
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(glow_grad))
                painter.drawRect(glow_rect)
                painter.restore()

            weight = QFont.Bold if is_sel else QFont.Normal
            painter.setFont(QFont(_FONT_UI, lbl_sz, weight))
            painter.setPen(_ACCENT_A if is_sel else _TXT_SECONDARY)
            text_x = r.x() + bar_w + max(10, 12.0 * sc)
            painter.drawText(QRectF(text_x, r.y(), r.right() - text_x - arr_sz - 4, r.height()),
                             Qt.AlignVCenter | Qt.AlignLeft, name)

            if is_sel:
                painter.setPen(_ACCENT_A)
                painter.setFont(QFont(_FONT_UI, arr_sz, QFont.Bold))
                painter.drawText(r.adjusted(0, 0, -6, 0), Qt.AlignVCenter | Qt.AlignRight, "›")

    # ── right panel ──────────────────────────────────────────────────────────

    def _draw_right_panel(self, painter: QPainter, rect: QRectF, sc: float = 1.0):
        self._right_rows = []
        self._row_click_zones = {}
        self._scroll_up_r = QRectF()
        self._scroll_dn_r = QRectF()

        sec_name, options = SECTIONS[self._sec_idx]
        sc_eff = getattr(self, '_SC_eff', sc)

        # Panel background — matches search panel glass
        panel_path = QPainterPath()
        panel_path.addRoundedRect(rect, 12, 12)
        painter.fillPath(panel_path, QBrush(QColor(10, 12, 22, 218)))
        # Gradient border (cyan→violet, like search panel)
        border_grad = QLinearGradient(rect.x(), rect.y(), rect.right(), rect.y())
        border_grad.setColorAt(0.0, QColor(139, 92, 246, 0))
        border_grad.setColorAt(0.3, QColor(139, 92, 246, 90))
        border_grad.setColorAt(0.7, QColor(0, 212, 210, 80))
        border_grad.setColorAt(1.0, QColor(0, 212, 210, 0))
        painter.setPen(QPen(QBrush(border_grad), 1.5))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(panel_path)

        # Section header — larger font, taller bar
        hdr_sz  = max(20, int(26.0 * sc_eff))
        hdr_h   = max(54.0, min(80.0, 64.0 * sc_eff))
        painter.setFont(QFont(_FONT_UI, hdr_sz, QFont.Bold))
        painter.setPen(_ACCENT_A)
        painter.drawText(
            QRectF(rect.x() + 14, rect.y() + 2, rect.width() - 28, hdr_h),
            Qt.AlignVCenter | Qt.AlignLeft, sec_name
        )
        # Divider — cyan→violet like search panel
        dv_y = rect.y() + hdr_h
        dv_grad = QLinearGradient(rect.x(), dv_y, rect.right(), dv_y)
        dv_grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        dv_grad.setColorAt(0.2, _ACCENT_B)
        dv_grad.setColorAt(0.5, _ACCENT_A)
        dv_grad.setColorAt(0.8, _ACCENT_B)
        dv_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(QPen(QBrush(dv_grad), 1.5))
        painter.drawLine(QPointF(rect.x() + 10, dv_y), QPointF(rect.right() - 10, dv_y))

        if not options:
            return

        # ── Scrolling list ────────────────────────────────────────────────────
        row_h_eff = getattr(self, '_ROW_H_eff', self._ROW_H)
        list_y    = rect.y() + hdr_h + 6
        list_h    = rect.height() - hdr_h - 6
        vis_rows  = max(1, int(list_h / row_h_eff))

        # Clamp scroll so selected row is always visible
        self._clamp_scroll_eff(options, vis_rows)
        scroll      = self._scroll
        max_sc      = max(0, len(options) - vis_rows)
        need_scroll = len(options) > vis_rows

        # Scroll arrows — bigger at large scales
        arr_sz = max(20.0, min(34.0, 26.0 * sc_eff))
        arr_fnt = max(11, int(14.0 * sc_eff))
        if need_scroll:
            arr_x = rect.right() - arr_sz - 6
            if scroll > 0:
                self._scroll_up_r = QRectF(arr_x, list_y, arr_sz, arr_sz)
                painter.setFont(QFont(_FONT_UI, arr_fnt, QFont.Bold))
                painter.setPen(_ACCENT_A if self._focus == "RIGHT" else _TXT_DIM)
                painter.drawText(self._scroll_up_r, Qt.AlignCenter, "▲")
            if scroll < max_sc:
                self._scroll_dn_r = QRectF(arr_x, rect.bottom() - arr_sz - 4, arr_sz, arr_sz)
                painter.setFont(QFont(_FONT_UI, arr_fnt, QFont.Bold))
                painter.setPen(_ACCENT_A if self._focus == "RIGHT" else _TXT_DIM)
                painter.drawText(self._scroll_dn_r, Qt.AlignCenter, "▼")

        content_w = rect.width() - (arr_sz + 8 if need_scroll else 0)

        for vis_i in range(vis_rows):
            abs_i = vis_i + scroll
            if abs_i >= len(options):
                break
            opt = options[abs_i]

            row_rect = QRectF(rect.x() + 6, list_y + vis_i * row_h_eff,
                              content_w - 6, row_h_eff - 2)
            self._right_rows.append(row_rect)

            is_sel   = (abs_i == self._row_idx and self._focus == "RIGHT")
            disabled = self._is_disabled(opt)

            if is_sel and not disabled:
                sel_path = QPainterPath()
                sel_path.addRoundedRect(row_rect.adjusted(1, 1, -1, -1), 7, 7)

                # Glassmorphic selection — blue-tinted (matches search row style)
                painter.save()
                painter.setClipPath(sel_path)

                # Base fill
                if self._blink_on:
                    base_col = QColor(45, 55, 115, 230)
                else:
                    base_col = QColor(35, 42, 90, 215)
                painter.setBrush(QBrush(base_col))
                painter.setPen(Qt.NoPen)
                painter.drawPath(sel_path)

                # Top shine strip
                shine = QLinearGradient(0, row_rect.top(), 0,
                                        row_rect.top() + row_rect.height() * 0.45)
                shine.setColorAt(0.0, QColor(255, 255, 255, 55))
                shine.setColorAt(1.0, QColor(255, 255, 255, 0))
                painter.setBrush(QBrush(shine))
                painter.drawRect(QRectF(row_rect.left(), row_rect.top(),
                                        row_rect.width(), row_rect.height() * 0.45))
                painter.restore()

                # Border
                painter.setPen(QPen(QColor(_ACCENT_A.red(), _ACCENT_A.green(),
                                          _ACCENT_A.blue(), 130), 1.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(sel_path)

            elif not is_sel and abs_i % 2 == 0:
                # Subtle alternating row tint
                alt_path = QPainterPath()
                alt_path.addRoundedRect(row_rect.adjusted(1, 1, -1, -1), 6, 6)
                painter.fillPath(alt_path, QBrush(QColor(255, 255, 255, 6)))

            self._draw_row(painter, row_rect, opt, is_sel, disabled, sc_eff, abs_i)

    def _value_font(self, otype: str, val, size: int, bold: bool = True) -> QFont:
        """
        Resolves the QFont used to render a row's value text.
        For 'font_select' rows, the value text is rendered IN the font it
        names, with weight/italic taken from the draft's 'font_style' (if
        present) — giving a live preview as the user cycles families, just
        like the preview in ui_dialogs.py.
        """
        if otype == "font_select":
            family = val or QFont().family()
            f = QFont(family, size)
            style_str = self._draft.get('font_style', 'Bold')
            f.setBold(bold or ('Bold' in style_str))
            f.setItalic('Italic' in style_str)
            return f
        font_fam = _FONT_MONO if otype == "midi_select" else _FONT_UI
        f = QFont(font_fam, size)
        f.setBold(bold)
        return f

    def _draw_row(self, painter: QPainter, r: QRectF, opt: dict,
                  is_sel: bool, disabled: bool, sc: float = 1.0, abs_i: int = None):
        otype    = opt["type"]
        label    = opt["label"]
        key      = opt.get("key")
        val      = self._draft.get(key) if key else None
        disp_fn  = opt.get("display_fn", str)

        label_col = _TXT_DIM if disabled else (_ACCENT_A if is_sel else _TXT_SECONDARY)
        val_col   = _TXT_DIM if disabled else (_TXT_PRIMARY if is_sel else _TXT_SECONDARY)

        # Responsive font sizes
        lbl_sz   = max(14, int(17.0 * sc))
        val_sz   = max(14, int(16.5 * sc))
        arr_sz   = max(16, int(19.0 * sc))
        act_sz   = max(14, int(15.5 * sc))

        # Label (left side) — bigger, bolder on selection
        painter.setFont(QFont(_FONT_UI, lbl_sz, QFont.Bold if is_sel else QFont.Normal))
        painter.setPen(label_col)
        painter.drawText(r.adjusted(10, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, label)

        if otype == "color":
            self._draw_color_row(painter, r, val, opt["presets"], is_sel and not disabled, sc, abs_i)
            return

        if otype == "action":
            btn_w = max(90.0, min(160.0, 130.0 * sc))
            btn_h = max(26.0, min(42.0, r.height() - 8))
            btn_r = QRectF(r.right() - btn_w - 6,
                           r.y() + (r.height() - btn_h) / 2,
                           btn_w, btn_h)
            btn_path = QPainterPath()
            btn_path.addRoundedRect(btn_r, 7, 7)
            # Color-code by action
            action_type = opt.get("action", "")
            if action_type == "_do_apply":
                btn_col = _BTN_APPLY if is_sel else QColor(22, 100, 75, 180)
            elif action_type in ("_do_discard",):
                btn_col = _BTN_DISC if is_sel else QColor(120, 35, 35, 180)
            elif action_type in ("_do_exit",):
                btn_col = _BTN_EXIT if is_sel else QColor(50, 40, 100, 180)
            else:
                btn_col = _ACCENT_B if is_sel else QColor(50, 40, 100, 180)
            bg = QLinearGradient(btn_r.x(), btn_r.y(), btn_r.x(), btn_r.bottom())
            bg.setColorAt(0.0, btn_col.lighter(120))
            bg.setColorAt(0.5, btn_col)
            bg.setColorAt(1.0, btn_col.darker(110))
            painter.fillPath(btn_path, QBrush(bg))
            # Shine strip
            shine_h = btn_h * 0.38
            shine = QLinearGradient(btn_r.x(), btn_r.y(), btn_r.x(), btn_r.y() + shine_h)
            shine.setColorAt(0.0, QColor(255, 255, 255, 55))
            shine.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.save()
            painter.setClipPath(btn_path)
            painter.fillRect(QRectF(btn_r.x(), btn_r.y(), btn_r.width(), shine_h), QBrush(shine))
            painter.restore()
            if is_sel:
                painter.setPen(QPen(QColor(255, 255, 255, 100), 1))
            else:
                painter.setPen(QPen(_GLASS_BORDER, 0.8))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(btn_path)
            painter.setFont(QFont(_FONT_UI, act_sz, QFont.Bold if is_sel else QFont.Normal))
            painter.setPen(QColor(255, 255, 255, 235) if is_sel else _TXT_SECONDARY)
            painter.drawText(btn_r, Qt.AlignCenter, disp_fn(val))
            return

        # Bool / choice / midi_select — value on right with ‹ › arrows when selected
        display  = disp_fn(val)
        is_edit  = is_sel and getattr(self, '_editing', False)

        # Accent colors: cyan when just selected, red when in edit mode
        pill_accent = QColor(220, 40, 40) if is_edit else _ACCENT_A

        if is_sel and not disabled and otype != "action":
            # Value pill spanning 65% of the row — wide and prominent
            pill_frac  = 0.65
            arr_zone   = max(22.0, 28.0 * sc)
            pill_h     = max(28.0, min(42.0, r.height() - 6))
            val_pill_w = max(180.0, r.width() * pill_frac)
            pill_x     = r.right() - val_pill_w - 4
            pill_y     = r.y() + (r.height() - pill_h) / 2

            # Outer pill zone (includes arrows on both sides)
            outer_pill = QRectF(pill_x, pill_y, val_pill_w, pill_h)

            # Inner text rect (between the two arrows)
            text_rect  = QRectF(pill_x + arr_zone, pill_y,
                                val_pill_w - arr_zone * 2, pill_h)

            # Pill background
            pill_path  = QPainterPath()
            pill_path.addRoundedRect(outer_pill, 9, 9)

            if is_edit:
                # Edit mode — deep red fill with shine
                bg_grad = QLinearGradient(outer_pill.x(), outer_pill.y(),
                                          outer_pill.x(), outer_pill.bottom())
                bg_grad.setColorAt(0.0, QColor(180, 30, 30, 210))
                bg_grad.setColorAt(0.5, QColor(140, 20, 20, 220))
                bg_grad.setColorAt(1.0, QColor(100, 10, 10, 200))
                painter.fillPath(pill_path, QBrush(bg_grad))
                # Top shine
                painter.save()
                painter.setClipPath(pill_path)
                shine = QLinearGradient(outer_pill.x(), outer_pill.y(),
                                        outer_pill.x(), outer_pill.y() + pill_h * 0.4)
                shine.setColorAt(0.0, QColor(255, 255, 255, 60))
                shine.setColorAt(1.0, QColor(255, 255, 255, 0))
                painter.fillRect(QRectF(outer_pill.x(), outer_pill.y(),
                                        outer_pill.width(), pill_h * 0.4), QBrush(shine))
                painter.restore()
            else:
                # Normal selected — subtle cyan-tinted glass
                painter.fillPath(pill_path, QBrush(QColor(
                    pill_accent.red(), pill_accent.green(), pill_accent.blue(), 30)))

            # Pill border
            painter.setPen(QPen(QColor(pill_accent.red(), pill_accent.green(),
                                       pill_accent.blue(), 160 if is_edit else 100), 1.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(pill_path)

            # Separator lines between arrows and text
            sep_col = QColor(pill_accent.red(), pill_accent.green(),
                             pill_accent.blue(), 80)
            painter.setPen(QPen(sep_col, 1.0))
            painter.drawLine(QPointF(pill_x + arr_zone, pill_y + 4),
                             QPointF(pill_x + arr_zone, pill_y + pill_h - 4))
            painter.drawLine(QPointF(text_rect.right(), pill_y + 4),
                             QPointF(text_rect.right(), pill_y + pill_h - 4))

            # Arrows
            painter.setFont(QFont(_FONT_UI, arr_sz, QFont.Bold))
            painter.setPen(QColor(255, 255, 255, 220) if is_edit else pill_accent)
            left_arr  = QRectF(pill_x, pill_y, arr_zone, pill_h)
            right_arr = QRectF(text_rect.right(), pill_y, arr_zone, pill_h)
            painter.drawText(left_arr,  Qt.AlignVCenter | Qt.AlignCenter, "‹")
            painter.drawText(right_arr, Qt.AlignVCenter | Qt.AlignCenter, "›")

            # Register arrow hit-zones so they're directly clickable
            if abs_i is not None:
                zones = self._row_click_zones.setdefault(abs_i, {})
                zones['left_arrow']  = QRectF(left_arr)
                zones['right_arrow'] = QRectF(right_arr)

            # Value text inside pill
            painter.setFont(self._value_font(otype, val, val_sz, bold=True))
            painter.setPen(QColor(255, 255, 255, 230) if is_edit else _TXT_PRIMARY)
            fm = QFontMetrics(painter.font())
            disp_clipped = fm.elidedText(display, Qt.ElideRight,
                                          int(text_rect.width() - 10))
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignCenter, disp_clipped)
        else:
            painter.setFont(self._value_font(otype, val, val_sz, bold=False))
            painter.setPen(val_col)
            fm = QFontMetrics(painter.font())
            disp_clipped = fm.elidedText(display, Qt.ElideRight,
                                          int(r.width() * 0.50 - 14))
            painter.drawText(r.adjusted(0, 0, -10, 0),
                             Qt.AlignVCenter | Qt.AlignRight, disp_clipped)

    def _draw_color_row(self, painter: QPainter, row: QRectF, current_hex,
                        presets, is_sel: bool, sc: float = 1.0, abs_i: int = None):
        sw = max(20.0, min(34.0, 26.0 * sc)); gap = max(4.0, 6.0 * sc)
        n  = len(presets)
        total_w = n * (sw + gap) - gap
        sx = row.right() - total_w - 10
        sy = row.y() + (row.height() - sw) / 2

        grid_mode = is_sel and getattr(self, '_color_grid_mode', False)
        nav_idx   = getattr(self, '_color_sel_idx', 0)

        swatch_zones = []
        for i, (hex_col, _) in enumerate(presets):
            sr = QRectF(sx + i * (sw + gap), sy, sw, sw)
            swatch_zones.append((QRectF(sr), hex_col))
            sp = QPainterPath(); sp.addRoundedRect(sr, 5, 5)
            painter.fillPath(sp, QBrush(QColor(hex_col)))

            if grid_mode and i == nav_idx:
                # Bright animated selector ring — white outer + accent inner
                painter.setPen(QPen(QColor(0, 0, 0, 180), 3.5))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(sp)
                painter.setPen(QPen(QColor(255, 255, 255, 255), 2.0))
                painter.drawPath(sp)
                # Extra glow halo
                halo = QPainterPath()
                halo.addRoundedRect(sr.adjusted(-3, -3, 3, 3), 8, 8)
                painter.setPen(QPen(QColor(255, 255, 255, 80), 2.5))
                painter.drawPath(halo)
            elif hex_col == current_hex:
                pen_col = _ACCENT_A if is_sel else QColor(255, 255, 255, 180)
                painter.setPen(QPen(pen_col, 2.0))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(sp)
            else:
                painter.setPen(QPen(QColor(0, 0, 0, 60), 0.8))
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(sp)

        if abs_i is not None:
            self._row_click_zones.setdefault(abs_i, {})['swatches'] = swatch_zones

        # Show hint when in grid mode — draw it between label and swatches, not over the label
        if grid_mode:
            hint_sz = max(8, int(9.5 * sc))
            painter.setFont(QFont(_FONT_UI, hint_sz))
            painter.setPen(QColor(255, 220, 60, 210))
            # Place hint in the middle zone between label (left ~35%) and swatches (right)
            label_end_x = row.x() + row.width() * 0.35
            hint_r = QRectF(label_end_x, row.y(), sx - label_end_x - 8, row.height())
            painter.drawText(hint_r, Qt.AlignVCenter | Qt.AlignCenter,
                             "‹ › select  ↵ confirm  Esc cancel")

    def _draw_buttons(self, painter: QPainter, outer: QRectF, btn_y: float,
                      btn_w: float = 130.0, btn_h: float = 38.0,
                      pad: float = 10.0, sc: float = 1.0):
        btn_gap = max(8.0, 12.0 * sc)
        total   = btn_w * 3 + btn_gap * 2
        bx      = outer.x() + (outer.width() - total) / 2
        fnt_sz  = max(12, int(14.0 * sc))

        for idx, (label, col, attr) in enumerate([
            ("✔  Apply",   _BTN_APPLY, "_btn_apply"),
            ("✕  Discard", _BTN_DISC,  "_btn_discard"),
            ("✕  Exit",    _BTN_EXIT,  "_btn_exit"),
        ]):
            r = QRectF(bx + idx * (btn_w + btn_gap), btn_y, btn_w, btn_h)
            setattr(self, attr, r)

            bp = QPainterPath(); bp.addRoundedRect(r, 10, 10)

            # Gradient fill — same glass-button style as search popup buttons
            bg = QLinearGradient(r.x(), r.y(), r.x(), r.bottom())
            bg.setColorAt(0.0, col.lighter(120))
            bg.setColorAt(0.5, col)
            bg.setColorAt(1.0, col.darker(110))
            painter.fillPath(bp, QBrush(bg))

            # Top shine strip inside button
            shine_h = btn_h * 0.38
            shine = QLinearGradient(r.x(), r.y(), r.x(), r.y() + shine_h)
            shine.setColorAt(0.0, QColor(255, 255, 255, 55))
            shine.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.save()
            painter.setClipPath(bp)
            painter.fillRect(QRectF(r.x(), r.y(), r.width(), shine_h), QBrush(shine))
            painter.restore()

            # Border
            painter.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(bp)

            painter.setFont(QFont(_FONT_UI, fnt_sz, QFont.Bold))
            painter.setPen(QColor(255, 255, 255, 235))
            painter.drawText(r, Qt.AlignCenter, label)

    # ── scroll helpers ───────────────────────────────────────────────────────

    def _vis_rows_from_cache(self) -> int:
        """Compute visible row count using the same geometry as _draw_right_panel."""
        rect   = self._right_panel_rect
        sc_eff = getattr(self, '_SC_eff', 1.0)
        # Must match _draw_right_panel exactly: hdr_h = max(54, min(80, 64*sc))
        hdr_h  = max(54.0, min(80.0, 64.0 * sc_eff))
        row_h  = getattr(self, '_ROW_H_eff', self._ROW_H)
        list_h = rect.height() - hdr_h - 6
        return max(1, int(list_h / row_h))

    def _max_scroll(self, options) -> int:
        return max(0, len(options) - self._vis_rows_from_cache())

    def _clamp_scroll(self, options):
        self._clamp_scroll_eff(options, self._vis_rows_from_cache())

    def _clamp_scroll_eff(self, options, vis_rows: int):
        """Clamp scroll & keep selected row visible (uses pre-computed vis_rows)."""
        max_sc = max(0, len(options) - vis_rows)
        self._scroll = max(0, min(max_sc, self._scroll))
        if self._row_idx < self._scroll:
            self._scroll = self._row_idx
        elif self._row_idx >= self._scroll + vis_rows:
            self._scroll = self._row_idx - vis_rows + 1
        self._scroll = max(0, min(max_sc, self._scroll))

    # ── option cycling ───────────────────────────────────────────────────────

    def _is_disabled(self, opt: dict) -> bool:
        dep = opt.get("depends_on")
        if dep:
            dep_key, dep_val = dep
            return self._draft.get(dep_key) != dep_val
        return False

    def _cycle_option(self, step: int):
        _, options = SECTIONS[self._sec_idx]
        if not options or self._row_idx >= len(options):
            return
        opt = options[self._row_idx]
        if self._is_disabled(opt):
            return
        if opt["type"] == "midi_select":
            self._cycle_midi(opt, step)
            return
        if opt["type"] == "font_select":
            self._cycle_font(opt, step)
            return
        key = opt.get("key")
        if key is None:
            return
        current = self._draft.get(key)
        new_val = opt["cycle_fn"](current, step)
        self._draft[key] = new_val
        # ── outline_preset: also write the companion mode key ──────────────
        if opt["type"] == "outline_preset":
            if key == "outline_base_color":
                self._draft["outline_base_mode"] = _outline_base_mode(new_val)
            elif key == "outline_highlight_color":
                self._draft["outline_hi_mode"] = "preset"
        self._host.update()

    def _cycle_midi(self, opt: dict, step: int):
        """Cycle through MIDI output names, including BASSMIDI virtual ports."""
        names = self._midi_names
        if not names:
            try:
                from megaoke.media.audio import get_output_names as _get_output_names
                names = _get_output_names()
            except Exception:
                pass
            if not names:
                try:
                    import mido
                    names = list(mido.get_output_names())
                    try:
                        from megaoke.media.bassmidi import inject_bassmidi_into_device_list
                        names = inject_bassmidi_into_device_list(names)
                    except Exception:
                        pass
                except Exception:
                    names = []
            self._midi_names = names
        if not names:
            return
        key = opt.get("key")
        if not key:
            return
        current = self._draft.get(key, "")
        try:    idx = names.index(current)
        except ValueError: idx = -1
        idx = (idx + step) % len(names)
        self._draft[key] = names[idx]
        self._host.update()

    def _cycle_font(self, opt: dict, step: int):
        """Cycle through installed system font families (used for Lyric Font Family)."""
        key = opt.get("key")
        if not key:
            return
        families = _get_system_font_families()
        if not families:
            return
        current = self._draft.get(key) or QFont().family()
        try:    idx = families.index(current)
        except ValueError: idx = 0
        idx = (idx + step) % len(families)
        self._draft[key] = families[idx]
        self._host.update()

    # ── actions ──────────────────────────────────────────────────────────────

    def _run_action(self, opt: dict):
        action = opt.get("action")
        if action == "_do_apply":
            self._do_apply()
        elif action == "_do_discard":
            self._do_discard()
        elif action == "_do_exit":
            self._do_exit()
        elif action == "_open_bassmidi":
            self._open_bassmidi()

    def _do_apply(self):
        """Save current draft but keep the setup screen open."""
        self.settings_applied.emit()
        # Update _original so a subsequent Discard reverts to this saved point
        import copy
        self._original = copy.deepcopy(self._draft)

    def _do_discard(self):
        """Revert all changes to the last saved state and close."""
        import copy
        self._draft = copy.deepcopy(self._original)
        self.dismissed.emit()
        self.hide()

    def _do_exit(self):
        """Save current draft and close the setup screen."""
        self.settings_applied.emit()
        self.hide()

    def _open_advanced(self):
        """Apply current draft, close setup, then open the advanced settings dialog."""
        self.settings_applied.emit()
        self.hide()
        if hasattr(self._host, 'parent') and callable(self._host.parent):
            win = self._host.parent()
            if win:
                for method in ('on_open_settings', 'show_advanced_dialog',
                               'show_settings_dialog', 'open_advanced_settings',
                               'show_config_dialog'):
                    if hasattr(win, method):
                        QTimer.singleShot(150, getattr(win, method))
                        return

    def _open_bassmidi(self):
        # Apply current draft so settings are saved before opening the dialog
        self.settings_applied.emit()
        self.hide()
        if hasattr(self._host, 'parent') and callable(self._host.parent):
            win = self._host.parent()
            if win:
                for method in ('on_open_bassmidi_settings', 'show_bassmidi_dialog',
                               'open_bassmidi_settings'):
                    if hasattr(win, method):
                        QTimer.singleShot(150, getattr(win, method))
                        return

    # ── apply helper ─────────────────────────────────────────────────────────

    def apply_changes(self, win):
        """Write draft back to win.settings, then hot-patch live state."""
        import copy
        draft = copy.deepcopy(self._draft)

        # ── Resolve outline_base_color sentinel before saving ───────────────
        # _OUTLINE_DARKER_HL is an internal sentinel; replace it with the
        # actual darker color derived from the current highlight color.
        if draft.get('outline_base_color') == _OUTLINE_DARKER_HL:
            draft['outline_base_mode'] = 'darker_highlight'
            # Derive the darker color from the current highlight color
            hl_hex = draft.get('highlight_color', '#0000ff')
            try:
                hl = QColor(hl_hex)
                h, s, v, a = hl.getHsv()
                v2 = max(0, int(v * 100 / 140))     # darken by factor 140
                darker = QColor.fromHsv(h, s, v2, a)
                draft['outline_base_color'] = darker.name()
            except Exception:
                draft['outline_base_color'] = '#000000'
        else:
            draft.setdefault('outline_base_mode', 'preset')

        for k, v in draft.items():
            win.settings[k] = v
        win.apply_settings()
        win.save_config()

    @property
    def draft(self) -> dict:
        return dict(self._draft)

    # ── blink ────────────────────────────────────────────────────────────────

    def _on_blink(self):
        self._blink_on = not self._blink_on
        self._host.update()


# ---------------------------------------------------------------------------
# Integration helper
# ---------------------------------------------------------------------------

def install_setup_screen(painter_widget, main_window) -> "SetupScreen":
    """
    Factory: creates SetupScreen, wires Ctrl+S shortcut, connects signals,
    and patches painter/main-window events.

    Usage in KaraokeApp.__init__:
        from megaoke.ui.setup_screen import install_setup_screen
        self.setup_screen = install_setup_screen(self.painter, self)
    """
    from PyQt5.QtWidgets import QShortcut
    from PyQt5.QtGui import QKeySequence

    screen = SetupScreen(painter_widget, parent=main_window)
    screen.set_main_window(main_window)

    # Ensure the painter widget receives wheel events
    from PyQt5.QtCore import Qt as _Qt
    painter_widget.setFocusPolicy(_Qt.WheelFocus)

    # Ctrl+S toggle
    sc = QShortcut(QKeySequence("Ctrl+S"), main_window)

    def _toggle():
        if screen.is_visible():
            screen._do_exit()
        else:
            # Block opening setup while a song is playing
            try:
                ui_state = getattr(getattr(main_window, 'painter', None), 'ui_state', 'IDLE')
                if ui_state == 'PLAYING':
                    return
            except Exception:
                pass
            screen.load_settings(main_window.settings)
            # Fetch fresh MIDI names (including BASSMIDI virtual ports) every time we open
            try:
                from megaoke.media.audio import get_output_names as _get_out
                screen.set_midi_names(_get_out())
            except Exception:
                try:
                    import mido
                    names = list(mido.get_output_names())
                    try:
                        from megaoke.media.bassmidi import inject_bassmidi_into_device_list
                        names = inject_bassmidi_into_device_list(names)
                    except Exception:
                        pass
                    screen.set_midi_names(names)
                except Exception:
                    if hasattr(main_window, '_midi_out_names'):
                        screen.set_midi_names(main_window._midi_out_names)
            screen.show()

    sc.activated.connect(_toggle)

    # Gear icon on the Idle (Select Song) screen — same open/close logic as Ctrl+S
    painter_widget.setup_requested.connect(_toggle)

    # Apply signal
    screen.settings_applied.connect(lambda: screen.apply_changes(main_window))

    # Patch events
    _patch_painter_events(painter_widget, screen, main_window)

    return screen


def _patch_painter_events(widget, screen: "SetupScreen", main_window=None):
    """
    Patches paintEvent on the painter widget and keyPressEvent/eventFilter
    on the main window so SetupScreen gets first crack at all input.
    """
    # ── Paint ────────────────────────────────────────────────────────────────
    _orig_paint = widget.paintEvent

    def new_paint(event):
        _orig_paint(event)
        if screen.is_visible():
            p = QPainter(widget)
            p.setRenderHint(QPainter.Antialiasing)
            screen.draw(p, QRectF(widget.rect()))
            p.end()

    widget.paintEvent = new_paint

    # ── Wheel — patch directly on the painter widget ──────────────────────────
    _orig_wheel = getattr(widget, 'wheelEvent', None)

    def new_wheel(event):
        if screen.is_visible():
            try:
                delta = event.angleDelta().y()
                screen.handle_wheel(delta)
                event.accept()
                return
            except Exception:
                pass
        if _orig_wheel:
            _orig_wheel(event)

    widget.wheelEvent = new_wheel

    if main_window is None:
        return

    # ── Mouse ────────────────────────────────────────────────────────────────
    _orig_ef = main_window.eventFilter

    def new_event_filter(obj, event):
        from PyQt5.QtCore import QEvent
        if screen.is_visible():
            if event.type() == QEvent.MouseButtonPress:
                try:
                    gp = obj.mapToGlobal(event.pos())
                    pp = widget.mapFromGlobal(gp)
                    screen.handle_click(QPointF(pp))
                except Exception:
                    pass
                return True
            if event.type() == QEvent.Wheel:
                try:
                    delta = event.angleDelta().y()
                    screen.handle_wheel(delta)
                except Exception:
                    pass
                return True
        return _orig_ef(obj, event)

    main_window.eventFilter = new_event_filter

    # ── Keys ─────────────────────────────────────────────────────────────────
    _orig_key = main_window.keyPressEvent

    # Keys that must not fire while the setup screen is open.
    # Covers: F1 (search), Ctrl+B / key_bgv_cycle (BGV toggle), F9 (settings),
    # Ctrl+F9 (BASSMIDI settings).  We match by Qt key + modifier so we don't
    # need to know the user's custom key-binding strings.
    def _setup_blocks_key(event) -> bool:
        k    = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.ControlModifier)
        # F1 → song search
        if k == Qt.Key_F1:
            return True
        # F9 → settings dialog  |  Ctrl+F9 → BASSMIDI settings
        if k == Qt.Key_F9:
            return True
        # Ctrl+B → BGV cycle (default binding)
        if ctrl and k == Qt.Key_B:
            return True
        # F7 → BGV cycle (legacy / common binding)
        if k == Qt.Key_F7:
            return True
        return False

    def new_key(event):
        if screen.is_visible():
            if _setup_blocks_key(event):
                return          # swallow — setup is open
            if screen.handle_key(event):
                return
        _orig_key(event)

    main_window.keyPressEvent = new_key