# MegaOke Configuration

import sys
import os
import time
import math
import json
import zlib
import io
import struct
import re
import tempfile
import random
import threading
from typing import List, Tuple, Optional, Dict

# PyQt5 Imports (Exported to other modules)
from PyQt5.QtWidgets import (
    QApplication, QWidget, QPushButton, QLabel, QVBoxLayout, QHBoxLayout,
    QFileDialog, QStyle, QFrame, QCheckBox, QSizePolicy, QDialog,
    QFormLayout, QComboBox, QDialogButtonBox, QSpinBox, QGroupBox,
    QColorDialog, QFontComboBox, QLineEdit, QListWidget, QListWidgetItem,
    QTabWidget, QAbstractItemView, QMessageBox, QStackedLayout, QFontDialog,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractScrollArea, QScrollArea,
)
from PyQt5.QtCore import (
    Qt, QTimer, QRectF, QPointF, QEvent, QUrl, QThread,
    pyqtSignal, QObject, QSize
)
from PyQt5.QtGui import (
    QFont, QColor, QPainter, QPen, QBrush, QFontMetrics,
    QPainterPath, QPixmap, QIcon, QKeyEvent, QResizeEvent,
    QImage, QFontDatabase
)
from PyQt5.QtMultimedia import QMediaPlayer, QMediaContent

def get_default_ui_font_family():
    """
    Cross-platform default UI font used whenever a setting has no saved
    font family yet (i.e. brand new users / first run).

    QFont().family() is NOT safe to use for this: on Windows, when no
    application-wide font has been set yet, Qt resolves the "default"
    QFont to the legacy dialog font, which reports its family name as
    'MS Shell Dlg' / 'MS Shell Dlg 2' instead of a normal-looking font.
    That's why new users saw MS Shell Dlg in idle/queue/lyric/title/
    singer/search fonts until they manually picked a font once (which
    then got saved to settings and never hit this fallback again).

    Windows / macOS -> "Arial" (both ship Arial or a metric-compatible
                        substitute, e.g. Liberation Sans via font
                        substitution, so this always renders sensibly).
    Linux           -> "DejaVu Sans" (near-universally installed on
                        Linux distros; Arial is usually NOT present
                        there, so forcing "Arial" on Linux would just
                        trigger Qt's own — less predictable — fallback
                        substitution instead).
    """
    if sys.platform.startswith("linux"):
        return "DejaVu Sans"
    return "Arial"

def resource_path(relative_path):
    """
    Resolves paths to bundled read-only resources embedded inside a
    PyInstaller bundle.  Do NOT use this for the 'assets' data folder —
    that always lives next to the exe so users can edit it freely.
    """
    if hasattr(sys, '_MEIPASS'):   # PyInstaller one-file extracted temp dir
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(os.path.abspath("."), relative_path)

# ==========================================================
# --- PATHS & CONSTANTS ---
# ==========================================================

# Determine the application root directory.
#
# Rule: APP_ROOT must ALWAYS point to the folder that contains the
# 'assets' directory, i.e. the folder next to the .exe / .py.
#
#   PyInstaller one-file   -> sys._MEIPASS set  -> sys.executable = real .exe ✓
#   PyInstaller one-folder -> sys._MEIPASS set  -> sys.executable = real .exe ✓
#   Nuitka onefile         -> __compiled__.containing_dir = folder of real .exe ✓
#   Nuitka standalone      -> __compiled__.containing_dir = folder of real .exe ✓
#   Plain Python script    -> none of the above -> anchor to __file__           ✓
#
# Detection notes:
#   - PyInstaller sets sys._MEIPASS AND sys.frozen.
#   - Nuitka injects __compiled__ as a built-in constant in every compiled
#     module. __compiled__.containing_dir always points to the directory that
#     holds the real .exe on disk (even in onefile mode where __file__ and
#     sys.executable point to the temp extraction directory instead).
#   - We use try/except NameError so the same code runs unmodified under
#     plain Python and PyInstaller without any 'globals()' hacks.

def _get_app_root():
    # 1. Nuitka (onefile or standalone):
    #    __compiled__.containing_dir is the officially documented API for the
    #    directory that holds the real .exe on disk.
    #    IMPORTANT: In Nuitka onefile mode, __compiled__.spec may say "onefile"
    #    but containing_dir can still return a temp/build path in some versions.
    #    We validate that the resolved path actually contains an 'assets' folder;
    #    if not, we fall back to sys.executable's directory (the real .exe location).
    try:
        candidate = __compiled__.containing_dir  # type: ignore[name-defined]
        if os.path.isdir(os.path.join(candidate, "assets")):
            return candidate
        # containing_dir didn't have assets — try sys.executable's directory
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        if os.path.isdir(os.path.join(exe_dir, "assets")):
            return exe_dir
        # Neither has assets yet (first run / assets not deployed) — use exe dir
        return exe_dir
    except NameError:
        pass

    # 2. PyInstaller (onefile or onefolder):
    #    sys._MEIPASS is set; sys.executable is the real .exe next to 'assets'.
    if getattr(sys, '_MEIPASS', None) is not None or getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))

    # 3. Plain Python (dev / source run):
    #    __file__ lives at <repo>/megaoke/core/config.py, so the app root (the
    #    folder that holds 'assets') is two levels up.
    return os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir)
    )

APP_ROOT = _get_app_root()
# Debug: logs APP_ROOT at startup — safe to leave on, costs nothing
print(f"[Config] APP_ROOT resolved to: {APP_ROOT}")

USER_VIDEO_EXTENSIONS = ('.mp4', '.avi', '.mkv', '.mpg', '.mpeg', '.wmv', '.mov', '.flv', '.webm', '.dat', '.vob', '.divx')
USER_AUDIO_EXTENSIONS = ('.mp3', '.wav', '.ogg', '.m4a', '.wma', '.flac')
USER_MIDI_EXTENSIONS = ('.mid', '.midi', '.kar')

# Define the Centralized KRK File Structure
KRK_ROOT = os.path.join(APP_ROOT, "assets")
FONT_DIR = os.path.join(KRK_ROOT, "icons")
IDX_DIR = os.path.join(KRK_ROOT, "index")
BGV_DIR = os.path.join(KRK_ROOT, "BGV")
MTV_DIR = os.path.join(KRK_ROOT, "mtv")
PLF_DIR = os.path.join(KRK_ROOT, "sounds") # Sound Effects

# Specific File Paths
SETTINGS_PATH = os.path.join(FONT_DIR, "settings.json")
DEFAULTS_PATH = os.path.join(KRK_ROOT, "defaults.json")
NEW_SONGS_PATH = os.path.join(KRK_ROOT, "newsong.lst")
RANKING_PATH = os.path.join(KRK_ROOT, "rankings.json")

# Intro Files
INTRO_MIDI = os.path.join(FONT_DIR, "intro.mid")
INTRO_MP3 = os.path.join(FONT_DIR, "intro.mp3")

# Supported Video Extensions for BGV and MTV
VIDEO_EXTENSIONS = (
    '.mp4', '.avi', '.mkv', '.plf', '.mpeg',
    '.mpg', '.mpeg2', '.wmv', '.mov', '.flv',
    '.webm', '.vob', '.dat'
)

# ==========================================================
# --- BACKGROUND VIDEO CONTENT FILTER ---
# ==========================================================
# Folder-name keywords used to identify "adult" Background Video folders.
# Matching is a case-insensitive substring check against the folder's
# basename (e.g. "Sexy Clips", "ADULT_videos", "macho-pack" all match).
# When the user's 'enable_sexy_bgv' setting is False (the default), any
# folder whose name contains one of these keywords is hidden from:
#   - the F7 "Background Video (By Folders)" cycle list
#   - the "Background Video (Mixed/Auto)" combined video pool
ADULT_BGV_KEYWORDS = ("sexy", "adult", "macho", "porn", "bold")

def is_adult_bg_folder(folder_path):
    """
    Returns True if the folder's basename matches one of the
    ADULT_BGV_KEYWORDS (case-insensitive substring match).
    """
    if not folder_path:
        return False
    name = os.path.basename(os.path.normpath(str(folder_path))).lower()
    return any(keyword in name for keyword in ADULT_BGV_KEYWORDS)

def filter_adult_bg_folders(folders, settings):
    """
    Given a list of Background Video folder paths and the app's settings
    dict, returns the list with "adult" folders (see is_adult_bg_folder)
    removed unless settings['enable_sexy_bgv'] is truthy.
    """
    folders = folders or []
    if settings is not None and settings.get('enable_sexy_bgv', False):
        return list(folders)
    return [f for f in folders if not is_adult_bg_folder(f)]

def ensure_krk_structure():
    """Creates the krkfiles folder structure if it doesn't exist."""
    dirs = [KRK_ROOT, FONT_DIR, IDX_DIR, BGV_DIR, MTV_DIR, PLF_DIR]
    for d in dirs:
        if not os.path.exists(d):
            try:
                os.makedirs(d)
                print(f"Created directory: {d}")
            except Exception as e:
                print(f"Error creating directory {d}: {e}")

# Video Resolution Presets (Target Height)
# 0 means "Original/No resizing"
RESOLUTION_PRESETS = {
    "Original": 0,
    "4K (2160p)": 2160,
    "1080p": 1080,
    "720p": 720,
    "480p": 480
}

# Random Highlight Colors
RANDOM_HIGHLIGHT_COLORS = [
    "#00d5d5", "#ff0000", "#ef9f00", "#00d300", "#0000ff",
    "#aa00ff", "#ff00ff", "#00aaff", "#aaaa00", "#bf7702",
    "#bf1f72", "#616161"
]

# Required MIDI output (mido)
# Required MIDI output (mido)
try:
    from mido import Message, MidiFile, open_output, get_output_names, merge_tracks
    import mido

    # --- FIX: Monkey Patch mido globally to allow 8-bit data (California/Hotdog files) ---
    try:
        import mido.checks
        def no_check(byte): pass
        mido.checks.check_data_byte = no_check
        if hasattr(mido, 'messages'):
            if hasattr(mido.messages, 'checks'):
                mido.messages.checks.check_data_byte = no_check
    except: pass
    HAVE_MIDO = True
except ImportError:
    print("mido library not found. MIDI playback will be disabled.")
    print("Please install it: pip install mido python-rtmidi")
    HAVE_MIDO = False
    # Mock functions if mido is missing
    def open_output(name=None): return None
    def get_output_names(): return ["mido not installed"]
    class MidiFile:
        def __init__(self, path): pass
        tracks = []
        ticks_per_beat = 480
    class Message:
        def __init__(self, *args, **kwargs):
            self.type = 'unknown'
            self.velocity = 0
            self.note = 0
            self.channel = 0
        def copy(self, **kwargs): return self

# Required python-vlc for video backgrounds
try:
    import vlc
    HAVE_VLC = True
except ImportError:
    print("python-vlc library not found. Video backgrounds will be disabled.")
    print("Please install it: pip install python-vlc")
    HAVE_VLC = False

# ==========================================================
# --- CONSTANTS & CONFIG ---
# ==========================================================
SECTOR_SIZE = 2048  # This is 0x800

# --- GRAPHICS & PERFORMANCE ---
TARGET_FPS = 60
# Calculate millisecond interval (1000ms / 60fps ≈ 16ms)
REFRESH_INTERVAL = int(1000 / TARGET_FPS)