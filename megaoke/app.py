import shutil
import sys
import os

import time
import random
import tempfile
import json
import ctypes
from megaoke.core import romanizer
import re
import unicodedata
import mido
from megaoke.ui import scoring as _scoring_module
from megaoke.karaoke.chord_detector import ChordDetector
from megaoke.core import credits
from megaoke.core import settings_store
from megaoke.core.console import safe_print

if sys.platform == 'win32':
    try:
        # This line prevents Windows from "stretching" the app pixels
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        ctypes.windll.user32.SetProcessDPIAware()

MP3_LYRIC_OFFSET_MS = -200

if sys.platform.startswith("linux") and os.environ.get("WSL_DISTRO_NAME"):
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")

import glob
import threading
from megaoke.resources import resources_rc

# Locate the libvlc runtime BEFORE any module imports the vlc binding.
# (Single implementation: megaoke.media.vlc_runtime.)
from megaoke.media.vlc_runtime import prepare as prepare_vlc_runtime

prepare_vlc_runtime()

try:
    import cv2 as _cv2
    HAVE_CV2 = True
except ImportError:
    _cv2 = None
    HAVE_CV2 = False

if sys.platform == "win32":
    os.environ.setdefault("QT_MULTIMEDIA_PREFERRED_PLUGINS", "windowsmediafoundation")

from PyQt5.QtMultimedia import QMediaContent, QMediaPlayer
import io
from megaoke.core.config import (
    APP_ROOT, HAVE_MIDO, HAVE_VLC, IDX_DIR, NEW_SONGS_PATH, PLF_DIR, RANKING_PATH, RESOLUTION_PRESETS,
    SECTOR_SIZE, SETTINGS_PATH, USER_AUDIO_EXTENSIONS, USER_MIDI_EXTENSIONS,
    USER_VIDEO_EXTENSIONS, filter_adult_bg_folders, get_default_ui_font_family,
)
from megaoke.core.paths import asset_path
from megaoke.db.parsers import (
    CryptoError, LyricLine, MegDataImporter, MegidxFile, SingerName, Song, SongLanguage,
    build_lines_from_fragments, decode_midi_chunk, decrypt_mgd_payload,
    get_encoding_for_language, is_mgd_path, load_and_parse_megidx, parse_midi_file,
)
from megaoke.media.video import create_video_worker
from megaoke.media.capabilities import video_available
from megaoke.media.audio import MP3Player, MidiPlayerThread, MidiSFXPlayer, SFXPlayer
from megaoke.ui.dialogs import (
    AddSongDialog, BatchImportDialog, DuplicateQueueDialog, EditSongDialog,
    RemoteControlWindow, SettingsDialog, SkipSongDialog, SongMenuDialog,
)
from megaoke.ui.overlay_manager import SecondaryWindowManager
from megaoke.ui.painter import VanbascoPainter
from typing import Dict, List, Optional
from megaoke.ui.setup_screen import install_setup_screen
from megaoke.ui.playback_controls import PlaybackControls
from megaoke.core.session_cache import create_session_cache
from PyQt5.QtCore import QCoreApplication, QThread
from megaoke.core.licensing import LicenseManager
from megaoke.ui.dialogs import ActivationDialog

from megaoke.services.remote.server import RemoteThread

# --- NEW IMPORTS FOR REMOTE UPGRADE ---
from megaoke.karaoke.queue import QueueManager, QueueEntry, load_queue_safe, save_queue_atomic
from megaoke.services.remote.actions import default_registry as remote_action_registry
from megaoke.services.remote import actions as remote_actions
from megaoke.karaoke.lyrics_sync import LyricsSyncManager
# --------------------------------------

from megaoke.services.cli_args import handle_cli, start_ipc_server, apply_args_to_window
from megaoke.services.diagnostics import (
    app_logger, log as app_log,
    log_init, log_intro, log_interlude, log_lyric, log_bgv,
    log_musicbox, log_score, log_scoresound, log_ranking,
    log_queue_add, log_queue_remove, log_midi_device,
    log_settings, log_title, log_warn, log_error,
)
# --- Hide the black console/log window (e.g. megaoke.py.exe built with a console) ---
# Only hides a console that belongs to THIS process alone, so launching from your own
# terminal/IDE never hides that terminal. Permanent fix: build with --noconsole.
if sys.platform == "win32":
    try:
        _k32 = ctypes.windll.kernel32
        _con = _k32.GetConsoleWindow()
        if _con:
            _plist = (ctypes.c_uint * 4)()
            if _k32.GetConsoleProcessList(_plist, 4) <= 1:
                ctypes.windll.user32.ShowWindow(_con, 0)   # SW_HIDE
    except Exception:
        pass

from PyQt5.QtCore import QThread, pyqtSignal, QMutex, QWaitCondition, Qt, QUrl, QTimer, QEvent, QRect
from PyQt5.QtGui import QImage, QPixmap, QPainter, QFont, QFontMetrics, QColor, QIcon, QKeyEvent, QResizeEvent, QKeySequence, QPalette
from PyQt5.QtWidgets import QApplication, QSplashScreen, QStyle, QWidget, QStackedLayout, QSizePolicy, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QFileDialog, QDialog, QProgressDialog, QMessageBox, QInputDialog, QShortcut, QComboBox, QLineEdit

class ProgressSplashScreen(QSplashScreen):
    def __init__(self, pixmap):
        super().__init__(pixmap)
        self.progress = 0
        self.message = "Initializing..."
        # Font settings for the loading text
        self.text_font = QFont("Arial", 10, QFont.Bold)
        self.setWindowFlag(Qt.WindowStaysOnTopHint)

    def update_progress(self, value, message):
        self.progress = value
        self.message = message
        self.repaint() # Force a redraw immediately
        QApplication.processEvents() # Keep UI responsive

    def drawContents(self, painter):
        # Draw the original pixmap
        super().drawContents(painter)

        # Dimensions
        w = self.width()
        h = self.height()
        bar_height = 20
        margin = 30

        # Position at the bottom
        bar_x = margin
        bar_y = h - bar_height - margin
        bar_w = w - (margin * 2)

        # Draw Context Text (Above bar)
        painter.setFont(self.text_font)
        painter.setPen(QColor("white"))
        # Draw text shadow
        painter.setPen(QColor("black"))
        painter.drawText(bar_x + 1, bar_y - 8 + 1, self.message)
        # Draw text foreground
        painter.setPen(QColor("white"))
        painter.drawText(bar_x, bar_y - 8, self.message)

        # Draw Progress Bar Background
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(50, 50, 50, 200)) # Semi-transparent dark grey
        painter.drawRoundedRect(bar_x, bar_y, bar_w, bar_height, 4, 4)

        # Draw Progress Bar Fill
        if self.progress > 0:
            fill_width = int(bar_w * (self.progress / 100.0))

            painter.setBrush(QColor("#00bcd4")) # Cyan color
            painter.drawRoundedRect(bar_x, bar_y, fill_width, bar_height, 4, 4)

# ---------------------------------------------------------------------------
# Camera background worker — captures frames from a webcam/capture device
# and emits them as QImage signals so the painter can display them.
# ---------------------------------------------------------------------------
class CameraWorker(QThread):
    frame_ready = pyqtSignal(QImage)
    # Emitted once the device is confirmed open (or failed).
    # payload: (success: bool, actual_w: int, actual_h: int)
    opened = pyqtSignal(bool, int, int)

    # Resolution presets: label -> (width, height).  (0, 0) = native / don't set.
    RESOLUTIONS = {
        "Native":  (0,    0),
        "360p":    (640,  360),
        "480p":    (854,  480),
        "720p":    (1280, 720),
        "1080p":   (1920, 1080),
    }

    def __init__(self, device_index=0, cap_width=0, cap_height=0):
        super().__init__()
        self.device_index = device_index
        self.cap_width  = cap_width
        self.cap_height = cap_height
        self.active = False
        self._cap = None
        # Target inter-frame delay; ~30 fps is plenty for a background feed
        self._frame_delay_ms = 33

    def run(self):
        if not HAVE_CV2:
            print("[Camera] OpenCV (cv2) not available.  pip install opencv-python")
            self.opened.emit(False, 0, 0)
            return

        self.active = True
        try:
            # Use CAP_DSHOW on Windows for much faster open times
            backend = _cv2.CAP_DSHOW if hasattr(_cv2, 'CAP_DSHOW') else _cv2.CAP_ANY
            self._cap = _cv2.VideoCapture(self.device_index, backend)

            if not self._cap.isOpened():
                print(f"[Camera] Could not open device {self.device_index}")
                self.opened.emit(False, 0, 0)
                self.active = False
                return

            # Request resolution before the first read so the driver configures
            # the mode upfront — avoids a mid-stream format change stall.
            if self.cap_width > 0 and self.cap_height > 0:
                self._cap.set(_cv2.CAP_PROP_FRAME_WIDTH,  self.cap_width)
                self._cap.set(_cv2.CAP_PROP_FRAME_HEIGHT, self.cap_height)

            actual_w = int(self._cap.get(_cv2.CAP_PROP_FRAME_WIDTH))
            actual_h = int(self._cap.get(_cv2.CAP_PROP_FRAME_HEIGHT))
            self.opened.emit(True, actual_w, actual_h)

            while self.active:
                ret, frame = self._cap.read()
                if not ret:
                    self.msleep(30)
                    continue
                # BGR -> RGB for Qt
                rgb = _cv2.cvtColor(frame, _cv2.COLOR_BGR2RGB)
                h, w, ch = rgb.shape
                bytes_per_line = w * ch
                img = QImage(rgb.data, w, h, bytes_per_line, QImage.Format_RGB888).copy()
                self.frame_ready.emit(img)
                self.msleep(self._frame_delay_ms)

        except Exception as e:
            print(f"[Camera] Error: {e}")
            self.opened.emit(False, 0, 0)
        finally:
            if self._cap:
                self._cap.release()
                self._cap = None
            self.active = False

    def stop(self):
        """Signal the run loop to exit; release happens in the finally block."""
        self.active = False

_SEARCH_SPLIT_RE = re.compile(r"[\W_]+", re.UNICODE)
_SEARCH_COMPACT_RE = re.compile(r"[^\w\s]+|_", re.UNICODE)

def _fold_search_text(text):
    """Uppercase and strip combining diacritics (preserving CJK/Hangul)."""
    if not text:
        return ""
    nfd = unicodedata.normalize("NFD", text.upper())
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return unicodedata.normalize("NFC", stripped)

def _norm_search_text(text):
    """Uppercase, fold accents, replace punctuation with single spaces, strip.
    "Don't Stop (Live)" -> "DON T STOP LIVE"."""
    return _SEARCH_SPLIT_RE.sub(" ", _fold_search_text(text)).strip()

def _compact_search_text(text):
    """Uppercase, fold accents, drop intra-word symbols without adding spaces.
    "Don't Stop (Live)" -> "DONT STOP LIVE", "Ne-Yo" -> "NEYO"."""
    return " ".join(_SEARCH_COMPACT_RE.sub("", _fold_search_text(text)).split())

def _spaceless_word_match(padded_text, q_ns):
    """True if q_ns matches padded_text (space-padded) starting at any word boundary
    with spaces ignored (e.g. "childomine" in " SWEET CHILD O MINE ")."""
    pos = padded_text.find(" ")
    while pos != -1:
        start = pos + 1
        if start < len(padded_text) and padded_text[start:].replace(" ", "").startswith(q_ns):
            return True
        pos = padded_text.find(" ", start)
    return False

# Search worker thread for song search screen
class SearchWorker(QThread):
    results_ready = pyqtSignal(list, int) # results, total_count

    def __init__(self, search_index):
        super().__init__()
        # search_index is a precomputed list of tuples:
        # (s_code_str, title_upper, artist_upper, lang_id, code, name, artist, song_type,
        #  title_words, artist_words, title_initials, artist_initials,
        #  title_compact, artist_compact, title_c_initials, artist_c_initials,
        #  title_spaceless, artist_spaceless)
        # Built once by initialize_search_engine() so .upper() is never called
        # inside the per-keystroke hot loop.
        #
        # PERF: We keep TWO pre-sorted copies (by title, by artist) so the hot
        # loop never has to sort. On weak/old CPUs (Pentium/Celeron era),
        # sorting the full 25k+ index on every keystroke -- including the very
        # first F1 press, which searches an empty query that matches everything
        # -- was the single biggest cost. Filtering an already-sorted list
        # preserves order for free, turning an O(n log n) per-keystroke cost
        # into O(n).
        self._index_by_title = sorted(search_index, key=lambda x: (x[1], x[2]))
        self._index_by_artist = sorted(search_index, key=lambda x: (x[2], x[1]))

        self.query = ""
        self.search_type = "TITLE"
        self.lang_filter_ids = None
        self.mutex = QMutex()
        self.condition = QWaitCondition()
        self.abort = False
        self.pending_request = False
        # Lower priority so the search thread never steals cycles from
        # audio/UI rendering on single/dual-core low-end machines.
        self.setPriority(QThread.LowPriority)

    def update_database(self, new_index):
        """Replace the precomputed index (called when database reloads)."""
        by_title = sorted(new_index, key=lambda x: (x[1], x[2]))
        by_artist = sorted(new_index, key=lambda x: (x[2], x[1]))
        self.mutex.lock()
        self._index_by_title = by_title
        self._index_by_artist = by_artist
        self.mutex.unlock()

    def request_search(self, query, search_type, lang_filter_ids):
        self.mutex.lock()
        self.query = query
        self.search_type = search_type
        self.lang_filter_ids = lang_filter_ids
        self.pending_request = True
        self.condition.wakeOne()
        self.mutex.unlock()

    def run(self):
        while not self.abort:
            self.mutex.lock()
            if not self.pending_request:
                self.condition.wait(self.mutex)

            if self.abort:
                self.mutex.unlock()
                break

            # Snapshot params — release lock before the hot loop
            query    = self.query.upper().strip()
            sType    = self.search_type
            allowed_ids = set(self.lang_filter_ids) if self.lang_filter_ids else None
            self.pending_request = False
            # PERF: pick the index that's ALREADY sorted in the order this
            # search needs, so we only ever filter -- never sort -- on the
            # hot path. This is what makes opening search on a 25k+ song
            # database (empty query = every row matches) fast even on
            # weak/old CPUs: it's a single linear pass with zero sort cost.
            current_index = self._index_by_artist if sType == "ARTIST" else self._index_by_title
            self.mutex.unlock()

            # --- Hot loop: ALL .upper() costs already paid at index-build time,
            # and the index is already in final display order, so no sort here.
            # Each tuple: (s_code, title_up, artist_up, lang_id, code, name, artist, song_type)
            results = []
            append  = results.append  # local binding is measurably faster in CPython

            # PERF: Cap how many matches we actually collect. The UI only ever
            # displays a handful of rows at a time (rows_visible), so once we
            # have far more matches than anyone will scroll through there's no
            # point continuing to build (and later copy/marshal across the
            # thread boundary) a giant Python list. This is what was causing
            # the freeze on "open search" (empty query = every song matches)
            # and on short/common queries once the database grew past roughly
            # 15k songs: without a cap, EVERY keystroke built a full
            # 15k-35k+ element list from scratch, even though only 5-10 rows
            # were ever drawn on screen.
            MAX_COLLECTED = 2000
            truncated = False
            superseded = False

            # ── Ranked matching ──────────────────────────────────────────
            # Each song is checked against BOTH title and artist and dropped
            # into a rank bucket (lower = better). Inside a bucket the order
            # of the pre-sorted index is kept, so no sorting on the hot path.
            #   tier 0: text STARTS with the query        ("LOV" -> "Love Me")
            #   tier 1: a WORD starts with the query      ("ME"  -> "Love Me")
            #   tier 2: word INITIALS start with query    ("LM"  -> "Love Me")
            #   (no 'anywhere inside a word' tier: "IVE" must NOT match "RIVERA")
            # rank = tier*2, +1 if the match came from the non-selected field
            # (TITLE mode ranks title hits first, ARTIST mode the reverse).
            # Numeric query that prefixes the song code ranks first (code jump).
            q_norm = _norm_search_text(query)          # "LOVE  ME!" -> "LOVE ME"
            q_comp = _compact_search_text(query)       # "DON'T" -> "DONT"
            q_sp   = " " + q_norm                      # word-boundary probe
            q_csp  = " " + q_comp                      # symbol-stripped word-boundary probe
            q_ini  = q_norm.replace(" ", "")           # initials probe
            q_cini = q_comp.replace(" ", "")           # compact initials / spaceless probe
            is_num = bool(query) and query.isdigit()
            title_first = (sType != "ARTIST")
            t_pen = 0 if title_first else 1
            a_pen = 1 if title_first else 0
            buckets = [[] for _ in range(9)]           # 0..7 text ranks, 8 = code contains
            b0 = buckets[0]
            has_query = bool(q_norm or q_comp)

            for i, row in enumerate(current_index):
                if (i & 511) == 0 and (self.abort or self.pending_request):
                    superseded = True
                    break

                lang_id = row[3]
                if allowed_ids is not None and lang_id not in allowed_ids:
                    continue

                entry = (row[4], row[5], row[6], row[7])

                if not has_query and not is_num:
                    b0.append(entry)                   # empty query: everything, in order
                    if len(b0) >= MAX_COLLECTED:
                        truncated = True
                        break
                    continue

                rank = 99
                if is_num:
                    s_code = row[0]
                    if s_code.startswith(query):
                        rank = 0
                    elif query in s_code:
                        rank = 8

                if has_query and rank > 1:
                    t_w, a_w, t_i, a_i = row[8], row[9], row[10], row[11]
                    t_c, a_c, t_ci, a_ci = row[12], row[13], row[14], row[15]
                    t_ns, a_ns = row[16], row[17]
                    # --- title ---
                    if (q_norm and t_w.startswith(q_sp)) or (q_comp and t_c.startswith(q_csp)) or (q_cini and t_ns.startswith(q_cini)):
                        r = 0 + t_pen
                    elif (q_norm and q_sp in t_w) or (q_comp and q_csp in t_c) or (q_cini and q_cini in t_ns and _spaceless_word_match(t_c, q_cini)):
                        r = 2 + t_pen
                    elif (q_ini and t_i.startswith(q_ini)) or (q_cini and t_ci.startswith(q_cini)):
                        r = 4 + t_pen
                    else:
                        r = 99
                    if r < rank: rank = r
                    # --- artist ---
                    if (q_norm and a_w.startswith(q_sp)) or (q_comp and a_c.startswith(q_csp)) or (q_cini and a_ns.startswith(q_cini)):
                        r = 0 + a_pen
                    elif (q_norm and q_sp in a_w) or (q_comp and q_csp in a_c) or (q_cini and q_cini in a_ns and _spaceless_word_match(a_c, q_cini)):
                        r = 2 + a_pen
                    elif (q_ini and a_i.startswith(q_ini)) or (q_cini and a_ci.startswith(q_cini)):
                        r = 4 + a_pen
                    else:
                        r = 99
                    if r < rank: rank = r

                if rank < 99:
                    buckets[rank].append(entry)
                    # Best bucket is full -> nothing later can outrank it.
                    if len(b0) >= MAX_COLLECTED:
                        truncated = True
                        break

            if not superseded:
                results = []
                for bk in buckets:
                    results.extend(bk)
                if len(results) > MAX_COLLECTED:
                    results = results[:MAX_COLLECTED]
                    truncated = True

            if not superseded:
                # -1 total means "MAX_COLLECTED+", handled by the UI as a
                # capped/approximate count instead of an exact one.
                total = -1 if truncated else len(results)
                self.results_ready.emit(results, total)
                continue

            # We broke out early because a newer request is pending (or we're
            # aborting); skip emitting stale/partial results and loop back to
            # pick up the newest request right away.

    def stop(self):
        self.abort = True
        self.mutex.lock()
        self.condition.wakeOne()
        self.mutex.unlock()
        self.wait()

# 
# WORKER: Async Song Loader
# 

class SongLoaderWorker(QThread):
    """
    Decompresses and parses a song's MIDI/MP3 data off the UI thread.
    Emits load_done(result_dict) on success or load_error(msg) on failure.
    """
    load_done = pyqtSignal(dict)
    load_error = pyqtSignal(str)

    def __init__(self, task: dict):
        super().__init__()
        self.task = task

    def run(self):
        task = self.task
        song = task['song']
        s_type = task['type']

        try:
            result = {'type': s_type, 'song': song, 'code_str': task['code_str']}

            if s_type == 'midi':
                start_byte = song['midi_pos'] * SECTOR_SIZE
                length_byte = song['midi_size'] * SECTOR_SIZE

                with task['megmid_lock']:
                    task['megmid_handle'].seek(start_byte)
                    compressed = task['megmid_handle'].read(length_byte)

                midi_bytes = decode_midi_chunk(compressed)
                result['midi_bytes'] = midi_bytes

                # Duration
                duration_ms = 0
                if HAVE_MIDO:
                    try:
                        temp_mid = mido.MidiFile(file=io.BytesIO(midi_bytes), clip=True)
                        duration_ms = temp_mid.length * 1000
                    except Exception:
                        pass
                result['duration_ms'] = duration_ms

                # Parse lyrics
                lang_name = song.get('langName', 'OTHER')
                result['parsed'] = parse_midi_file(midi_bytes, lang_name)
                result['lang_name'] = lang_name

            elif s_type == 'mp3':
                vol_index = song['mp3_vol_index']
                mp3_filepath = task['megvol_files'][vol_index]

                mp3_pos_bytes = song['mp3_pos'] * SECTOR_SIZE
                mp3_size_bytes = song['mp3_size'] * SECTOR_SIZE

                with open(mp3_filepath, 'rb') as f:
                    f.seek(mp3_pos_bytes)
                    mp3_data = f.read(mp3_size_bytes)
                result['mp3_data'] = mp3_data

                # Guide MIDI (for chorus / lyric sync)
                guide_bytes = None
                guide_parsed = None
                if song.get('midi_size', 0) > 0 and task.get('megmid_handle'):
                    guide_start = song['midi_pos'] * SECTOR_SIZE
                    guide_length = song['midi_size'] * SECTOR_SIZE
                    with task['megmid_lock']:
                        task['megmid_handle'].seek(guide_start)
                        compressed_guide = task['megmid_handle'].read(guide_length)
                    decompressed = decode_midi_chunk(compressed_guide)
                    if decompressed[:4] == b'MThd':
                        guide_bytes = decompressed
                        lang_name = song.get('langName', 'OTHER')
                        guide_parsed = parse_midi_file(guide_bytes, lang_name)
                        result['lang_name'] = lang_name

                result['guide_bytes'] = guide_bytes
                result['guide_parsed'] = guide_parsed

            self.load_done.emit(result)

        except Exception as e:
            import traceback
            traceback.print_exc()
            self.load_error.emit(str(e))


ENTER_OPEN_SEARCH = 'search'
ENTER_PLAY_CODE = 'play'
ENTER_RESERVE_CODE = 'reserve'
ENTER_RESUME = 'resume'

def enter_action(has_code, search_active, paused, playing):
    if search_active:
        return ''
    if paused and playing and not has_code:
        return ENTER_RESUME
    if has_code:
        return ENTER_RESERVE_CODE if playing else ENTER_PLAY_CODE
    return ENTER_OPEN_SEARCH

class SoundBank:
    def __init__(self, numbersound_path=""):
        # Changed from pool to single player to prevent overlap
        self.player = None
        self.release_pending = False

        self.media_cache = {}

        base_path = numbersound_path if numbersound_path and os.path.exists(numbersound_path) else PLF_DIR

        if os.path.exists(base_path):
            for i in range(10):
                p1 = os.path.join(base_path, f"N{i}.mp3")
                p2 = os.path.join(base_path, f"{i}.mp3")

                final_p = None
                if os.path.exists(p1):
                    final_p = p1
                elif os.path.exists(p2):
                    final_p = p2

                if final_p:
                    self.media_cache[str(i)] = QMediaContent(QUrl.fromLocalFile(final_p))

    def play_digit(self, digit):
        if digit in self.media_cache and not getattr(self, '_release_requested', False):
            if self.player is None:
                self.player = QMediaPlayer(QCoreApplication.instance())
            # Stop any currently playing sound immediately
            self.player.stop()

            self.player.setMedia(self.media_cache[digit])
            self.player.play()

    def stop(self):
        if self.player is not None and not getattr(self, '_release_requested', False):
            self.player.stop()

    def release(self):
        if self.player is None or getattr(self, '_release_requested', False):
            return
        self._release_requested = True
        self.release_pending = True
        self.player.destroyed.connect(self._released)
        self.player.blockSignals(True)
        self.player.stop()
        self.player.deleteLater()

    def _released(self):
        self.release_pending = False
        self.player = None

class KaraokeApp(QWidget):
    # ----------------------------------------------------------------------
    # Customizable Key Shortcuts Registry
    # ----------------------------------------------------------------------
    # Each entry defines one rebindable action: the settings key used to
    # persist it, a human-readable label (shown in the Key Shortcuts
    # dialog), and the factory-default key sequence string (anything
    # QKeySequence can parse — e.g. "Enter", "F2", "Ctrl+F4", "Num+5").
    #
    # This list intentionally covers the *gameplay* actions a remote
    # control / alternate keyboard layout user would want to remap.
    # A handful of menu/admin shortcuts (F9 settings, F11 fullscreen,
    # Ctrl+P projector mode, etc.) remain fixed — see the "Fixed
    # Shortcuts" reference table in the Key Shortcuts dialog.
    KEY_BINDING_ACTIONS = [
        {"id": "key_reserve", "label": "Play / Pause / Reserve Song", "default": "Enter"},
        {"id": "key_playback_mode", "label": "Toggle Playback Mode", "default": "R"},
        {"id": "key_transpose_up", "label": "Transpose Key Up", "default": "I"},
        {"id": "key_transpose_down", "label": "Transpose Key Down", "default": "K"},
        {"id": "key_volume_up", "label": "Volume Up", "default": "="},
        {"id": "key_volume_down", "label": "Volume Down", "default": "-"},
        {"id": "key_tempo_up", "label": "Tempo Up", "default": "]"},
        {"id": "key_tempo_down", "label": "Tempo Down", "default": "["},
        {"id": "key_melody", "label": "Melody Control Volume", "default": "F2"},
        {"id": "key_voucher", "label": "Enter Voucher (Coin Mode)", "default": "Ctrl+V"},
        {"id": "key_ticket_next", "label": "Next Voucher Ticket (Coin Mode)", "default": "Ctrl+T"},
        {"id": "key_hide_buttons", "label": "Toggle Hide/Show Top Buttons", "default": "F4"},
        {"id": "key_cancel", "label": "Cancel Selected Reservation", "default": "C"},
        {"id": "key_left", "label": "Navigate Queue Left", "default": "Left"},
        {"id": "key_right", "label": "Navigate Queue Right", "default": "Right"},
        {"id": "key_open_menu", "label": "Open Song Search", "default": "Ctrl+F"},
        {"id": "key_add_midi", "label": "Add MIDI Database", "default": "F10"},
        {"id": "key_song_menu", "label": "Open Song List (Legacy/Windowed)", "default": "F12"},
        {"id": "key_bgv_cycle", "label": "Background Video Change", "default": "F7"},
        {"id": "key_smart_link", "label": "Toggle Smart Link / Remote Server", "default": "Ctrl+I"},
        {"id": "key_mute", "label": "Mute / Unmute Audio Volume", "default": "M"},
        {"id": "key_next", "label": "Next / Play Queued Song", "default": "N"},
        {"id": "key_first_res", "label": "1st Reservation (Priority)", "default": "Shift+Return"},
        {"id": "key_queue", "label": "Toggle Queue (Up next)", "default": "Tab"},
        {"id": "key_fullscreen", "label": "Toggle Fullscreen", "default": "F11"},
    ]

    def load_key_bindings(self):
        """
        (Re)loads all customizable key bindings from self.settings into
        self.key_bindings (a dict of action id -> QKeySequence) and into
        the legacy self.key_<action> attributes (int Qt.Key_* code) used
        by the simple, no-modifier comparisons already in keyPressEvent.

        Safe to call repeatedly — called once at startup and again any
        time Settings is closed with changes, so rebinds take effect
        immediately without restarting the app.
        """
        if self.settings.get('key_open_menu') == 'F1':
            self.settings['key_open_menu'] = 'Ctrl+F'
        self.key_bindings = {}
        for action in self.KEY_BINDING_ACTIONS:
            action_id = action["id"]
            seq_str = self.settings.get(action_id, action["default"]) or action["default"]
            seq = QKeySequence(seq_str)
            if seq.isEmpty():
                # Guard against a corrupted/unparsable saved value
                seq = QKeySequence(action["default"])
            self.key_bindings[action_id] = seq

            # Legacy plain-Qt.Key_* attribute (modifier-less actions only).
            # Used directly by the simpler `if key == self.key_xxx:` checks
            # in keyPressEvent. For sequences that include modifiers, this
            # falls back to just the base key — the modifier-aware match
            # (event_matches_key_binding) is what actually enforces the
            # modifier requirement for those.
            base_key = seq[0] & ~Qt.KeyboardModifierMask if len(seq) else 0
            if not base_key:
                base_key = getattr(Qt, f"Key_{action['default'].upper()}", 0)
            setattr(self, action_id, base_key)

    def event_matches_key_binding(self, event, action_id):
        """
        Returns True if the given QKeyEvent matches the current binding
        for `action_id`, taking modifiers into account. Use this instead
        of the bare `key == self.key_xxx` check whenever a binding might
        include a modifier combination (e.g. a remote-control button that
        sends Ctrl+something).
        """
        seq = self.key_bindings.get(action_id)
        if not seq or seq.isEmpty():
            return False
        target = seq[0]
        target_key = target & ~Qt.KeyboardModifierMask
        target_mods = Qt.KeyboardModifiers(target & Qt.KeyboardModifierMask)
        return event.key() == target_key and event.modifiers() == target_mods

    def __init__(self):
        super().__init__()
        from megaoke import __version__
        self.setWindowTitle(f"MegaOke {__version__}")
        self.setWindowIcon(QIcon(":/icons/kara.ico"))
        self.resize(1200, 690)

        # Black behind everything, from the first frame onwards. The default
        # widget background is near-white, which shows as a white flash before
        # the painter draws - and as a plain "white screen" when something in a
        # draw path fails, which reads as a crash on a TV/projector.
        self.setAutoFillBackground(True)
        _palette = self.palette()
        _palette.setColor(QPalette.Window, QColor("#000000"))
        self.setPalette(_palette)

        self.midi_path = None
        self.session_temp_dir = create_session_cache()
        if sys.platform == 'win32':
            try:
                # 0x02 is the attribute for 'Hidden'
                ctypes.windll.kernel32.SetFileAttributesW(self.session_temp_dir, 0x00)
            except:
                pass

        # 3. Use obfuscated filenames to further hide the content
        self.temp_midi_path = os.path.join(self.session_temp_dir, "mgoka.dat")
        self.temp_mp3_path = os.path.join(self.session_temp_dir, "mgokb.dat")
        self.temp_guide_path = os.path.join(self.session_temp_dir, "mgokc.dat")

        self.parsed = None
        self.lines: List[LyricLine] = []
        self.top_line_index = 0
        self.bottom_line_index = 1
        self.play_start_time = None
        self.paused_offset_ms = 0.0
        self.timer = QTimer()
        self.timer.setInterval(16)
        self.timer.timeout.connect(self.update_ui)

        # Chord detector — reused across songs, zero overhead when disabled
        # decay_ms=500: released notes stay alive in the harmonic buffer for
        # 500 ms so short staccato notes (median ~40 ms in karaoke MIDIs)
        # still contribute to chord detection — this is the primary stability fix.
        # min_channels=2: require 2 non-drum channels (decay already handles noise).
        self._chord_detector = ChordDetector(min_notes=3, min_channels=2, exclude_drums=True,
                                             decay_ms=500)
        self._chord_update_counter = 0  # throttle: detect every N frames (~10 fps)
        # Display-side stability gate: still kept as a secondary filter,
        # but threshold is low (2) since the decay buffer does the real work.
        self._chord_stable_name = ""
        self._chord_stable_count = 0
        self._CHORD_STABLE_THRESHOLD = 2  # frames before the chord is shown/cleared

        # Authored chord track (from MIDI "CHORD NAME"/"Chords" track, if any).
        # Populated per-song in _load_midi_common(); used by
        # _update_chord_display() in preference to real-time note detection.
        self._authored_chord_events = []
        self._authored_chord_idx = 0
        # Smart Chords: whether real-time chord auto-detection is allowed as
        # a fallback for songs with no authored chord track. Set for real
        # from settings in apply_settings(); default False until then.
        self.smart_chords_enabled = False

        # Players
        self.player_thread: Optional[MidiPlayerThread] = None
        self.mp3_player: Optional[MP3Player] = None
        self.sfx_player = SFXPlayer()
        self.intro_player: Optional[MP3Player] = None
        self.midi_sfx = MidiSFXPlayer()  # Dedicated one-shot MIDI SFX player (boot/score)

        self.use_synth = True
        self.song_is_ending = False
        self.lyrics_end_cleared = False
        self.is_paused = False

        self.song_database: List[Dict] = []
        # First-run UX: whether we already asked the operator for a database.
        self._db_prompt_shown = False
        self.language_map: Dict = {}
        # True whenever the currently-loaded song database came from an
        # encrypted (.mgd) file. Encrypted databases are read-only for now:
        # adding, editing, or deleting songs must be blocked (see
        # _refuse_if_encrypted_db) while playback works normally.
        self.db_is_encrypted: bool = False
        self.megmid_buffer: Optional[bytes] = None
        self._megmid_lock = threading.Lock()  # protects megmid_handle seek/read
        self._song_loader: Optional[SongLoaderWorker] = None
        self.megvol_files: List[str] = []
        self.current_song_code_input: str = ""
        self.playback_song_code_input: str = ""
        self.current_song_code_playing: str = ""

        # --- REMOTE UPGRADE: NEW QUEUE MANAGER & SYNC STATE ---
        self.song_queue = QueueManager()
        self.lyrics_sync = LyricsSyncManager()
        self.tempo_map = []
        # ------------------------------------------------------

        self.playback_mode_index = 0
        self.playback_modes = ["OFF", "REPEAT ONE", "REPEAT ALL", "SHUFFLE"]

        # Music Box
        self.music_box_timer = QTimer(self)
        self.music_box_timer.setSingleShot(True)
        self.music_box_timer.timeout.connect(self.trigger_music_box)
        self.music_box_player = None  # dedicated MP3Player instance (audio files)
        self.music_box_midi_thread = None  # dedicated MidiPlayerThread (MIDI files)
        self.music_box_active = False

        # Queue Selection
        self.queue_selection_index = -1
        self.queue_selection_timer = QTimer()
        self.queue_selection_timer.setSingleShot(True)
        self.queue_selection_timer.timeout.connect(self.clear_queue_selection)

        # Input Inactivity Timer
        self.input_clear_timer = QTimer()
        self.input_clear_timer.setSingleShot(True)
        self.input_clear_timer.timeout.connect(self.clear_pending_input)

        # Ranking
        self._settings_file = ""            # set by load_config()
        self._settings_fallback_logged = False
        self.settings = self.load_config()
        self.rankings = []
        self.load_rankings()

        # Threads / Workers
        self.video_thread: Optional[VideoWorker] = None
        self._video_frame_seen = False
        # MTV BGV: per-song synced background video (mtvbgv/<code>.<ext>)
        self.mtv_bgv_thread: Optional[VideoWorker] = None

        self.next_song_timer = QTimer()
        self.next_song_timer.setSingleShot(True)
        self.next_song_timer.timeout.connect(self._play_next_from_queue)

        self.loading_timer = QTimer()
        self.loading_timer.setSingleShot(True)

        self.ranking_timer = QTimer()
        self.ranking_timer.setSingleShot(True)
        self.ranking_timer.timeout.connect(self.on_ranking_finished)

        self.current_song_duration_ms = 0

        # Settings
        self.settings = self.load_config()
        self.show_mini_timer = bool(self.settings.get('show_mini_timer', False))

        # Coin/credit system (see credits.py)
        self.credits = credits.CreditStore()
        self.voucher_entry_active = False
        self._voucher_bgv_hold = False
        self.voucher_input_buffer = ""

        # --- PATCH 6: BASSMIDI pre-warm ---
        _midi_dev = self.settings.get('midi_device', 'Default')
        if _midi_dev == 'BASSMIDI':
            try:
                from megaoke.media.bassmidi import bassmidi_driver
                bassmidi_driver.open_stream()
                print("[Startup] BASSMIDI stream pre-warmed.")
            except Exception as _e:
                print(f"[Startup] BASSMIDI pre-warm failed: {_e}")
        self.current_transpose = int(self.settings.get('midi_transpose', 0))
        self.current_tempo_idx = 0
        self.current_melody_level = int(self.settings.get('melody_level', 8))
        self.bg_video_continuous_play = bool(self.settings.get('bg_video_continuous_play', True))
        self.bg_video_loop = bool(self.settings.get('bg_video_loop', True))
        # Camera background
        self.camera_thread: Optional[CameraWorker] = None
        self._bg_cycle_index = 0  # used by F7 background-mode cycling
        self.current_master_vol = int(self.settings.get('master_volume', 100))
        self.chorus_mp3_level = int(self.settings.get('chorus_mp3_level', 10))
        self.sfx_player.setVolume(self.current_master_vol)
        self.multiplex_mode = self.settings.get('multiplex_mode', 'STEREO')
        self.sound_bank = SoundBank(self.settings.get('numbersound_path', ''))

        # Search Overlay Variables
        self.search_active = False
        self.search_mode = 'IDLE_LARGE'
        self.search_input_buffer = ""
        self.search_input_type = "123"
        self.search_search_type = "TITLE"
        self.search_country_index = 0
        self.search_genre_index = 0
        self.search_selection_index = 0
        self.search_filtered_results = []
        self.search_worker = None
        self.projector_search_worker = None   # 2nd SearchWorker for the projector remote's side search
        self.search_genre_options = ["Full Song"]
        self.search_country_list = []

        # T9 State
        self.t9_last_key = -1
        self.t9_key_index = 0
        self.t9_last_time = 0.0
        self.t9_map = {
            1: ".,-?!@_1", 2: "ABC2", 3: "DEF3",
            4: "GHI4", 5: "JKL5", 6: "MNO6",
            7: "PQRS7", 8: "TUV8", 9: "WXYZ9", 0: " 0"
        }

        font_string = self.settings.get('song_menu_font_string')
        if font_string:
            self.song_menu_font = QFont()
            self.song_menu_font.fromString(font_string)
        else:
            self.song_menu_font = QFont("Arial", 14)

        self.load_key_bindings()

        self.build_ui()
        self.apply_settings()

        # Top button bar starting visibility:
        # - 'show_top_buttons_startup' (default False) controls whether the
        #   bar is shown when the app first launches.
        # - 'hide_top_buttons' tracks the live F4-toggled state during the
        #   session (also respected here so a mid-session preference isn't
        #   silently overridden if this code path runs again).
        show_at_startup = bool(self.settings.get('show_top_buttons_startup', False))
        self.settings['hide_top_buttons'] = not show_at_startup
        if not show_at_startup:
            self.top_widget.setVisible(False)

        # Remote Server Setup
        self.remote_thread = None
        # Start server slightly after UI loads
        QTimer.singleShot(1000, self.init_remote_server)
        # Store Countdown State For Remote
        self.current_countdown_state = ""
        # Store Interlude State For Remote
        self.current_countdown_state = ""
        self.current_interlude_state = False

        # --- REMOTE UPGRADE: Dedicated Heartbeat Timer ---
        # (Replaces the spammy broadcast_timer that sent full state 5x a second)
        self.remote_heartbeat_timer = QTimer()
        self.remote_heartbeat_timer.setInterval(1000)  # 1Hz for time/tick sync ONLY
        self.remote_heartbeat_timer.timeout.connect(self._remote_heartbeat_tick)
        # We DO NOT start it here. It only starts when a song plays.
        # -------------------------------------------------

        # Projector Mode State
        self.is_projector_mode = False
        self.remote_window = None
        self.normal_geometry = None  # To remember position before projecting

        # Shortcut
        self.proj_shortcut = QShortcut(QKeySequence("Ctrl+P"), self)
        self.proj_shortcut.activated.connect(self.toggle_projector_mode)

        self.painter.set_idle_state(True)
        self.update_idle_display()

        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()

        # Delay arming the music box until after the DB has been loaded and UI is shown
        QTimer.singleShot(5000, self.apply_music_box_settings)

        self.idle_cycle_timer = QTimer(self)
        self.idle_cycle_timer.setInterval(20000)  # Switch every 8 seconds
        self.idle_cycle_timer.timeout.connect(self.cycle_idle_mode)
        self.idle_cycle_timer.start()

        QApplication.instance().installEventFilter(self)

        # Enable drag-and-drop for MIDI files
        self.setAcceptDrops(True)

        # Setup Screen (Ctrl+S) — must come last so self.painter is fully built
        self.setup_screen = install_setup_screen(self.painter, self)
        self.painter.setup_requested.disconnect()
        self.painter.setup_requested.connect(self._mouse_open_settings)

        self._init_overlay_manager()
        self._restore_persisted_queue()

        # --- REMOTE UPGRADE: ACTION REGISTRY WIRING ---
        remote_action_registry.register_handler(remote_actions.ACTION_VOL_UP, lambda app, p: app.on_volume_up())
        remote_action_registry.register_handler(remote_actions.ACTION_VOL_DOWN, lambda app, p: app.on_volume_down())
        remote_action_registry.register_handler(remote_actions.ACTION_PLAY, lambda app, p: app._remote_handle_play(p))
        remote_action_registry.register_handler(remote_actions.ACTION_PAUSE, lambda app, p: app.on_play_pause())
        remote_action_registry.register_handler(remote_actions.ACTION_STOP, lambda app, p: app.trigger_stop())
        remote_action_registry.register_handler(remote_actions.ACTION_NEXT, lambda app, p: app._on_next_with_fadeout())
        remote_action_registry.register_handler(remote_actions.ACTION_TOGGLE_MODE,
                                                lambda app, p: app.toggle_playback_mode())
        remote_action_registry.register_handler(remote_actions.ACTION_REPLAY, lambda app, p: app.replay_song())
        remote_action_registry.register_handler(remote_actions.ACTION_MPX, lambda app, p: app.toggle_multiplex())
        remote_action_registry.register_handler(remote_actions.ACTION_PROJECTOR,
                                                lambda app, p: app.toggle_projector_mode())
        remote_action_registry.register_handler(remote_actions.ACTION_RESERVE,
                                                lambda app, p: app.reserve_song(str(p)) if p else None)
        remote_action_registry.register_handler(remote_actions.ACTION_PRIORITY,
                                                lambda app, p: app.reserve_song_first(str(p)) if p else None)
        remote_action_registry.register_handler(remote_actions.ACTION_BGV_NEXT_FOLDER,
                                                lambda app, p: app.switch_video_folder())
        remote_action_registry.register_handler(remote_actions.ACTION_REMOVE,
                                                lambda app, p: app._remote_handle_remove(p))
        remote_action_registry.register_handler(remote_actions.ACTION_KEY, lambda app, p: app._remote_handle_key(p))
        remote_action_registry.register_handler(remote_actions.ACTION_TEMPO, lambda app, p: app._remote_handle_tempo(p))
        remote_action_registry.register_handler(remote_actions.ACTION_MELODY, lambda app, p: app.on_melody_cycle())

        # --- HTML WEB DIRECT BINDINGS & BINARY OPCODES ---
        remote_action_registry.register_handler(0, lambda app, p: app.on_play_pause())  # Opcode 0: Play/Pause
        remote_action_registry.register_handler(3, lambda app, p: app.on_volume_up() if int(
            p or 0) > 0 else app.on_volume_down())  # Opcode 3: Vol
        remote_action_registry.register_handler(4, lambda app, p: app.on_transpose_up() if int(
            p or 0) > 0 else app.on_transpose_down())  # Opcode 4: Key
        remote_action_registry.register_handler(5, lambda app, p: app.on_tempo_up() if int(
            p or 0) > 0 else app.on_tempo_down())  # Opcode 5: Tempo

        remote_action_registry.register_handler("skip", lambda app, p: app._on_next_with_fadeout())
        remote_action_registry.register_handler("next", lambda app, p: app._on_next_with_fadeout())
        remote_action_registry.register_handler("restart", lambda app, p: app.replay_song())
        remote_action_registry.register_handler("stop", lambda app, p: app.trigger_stop())
        remote_action_registry.register_handler("play", lambda app, p: app._remote_handle_play(p))
        remote_action_registry.register_handler("pause", lambda app, p: app.on_play_pause())
        remote_action_registry.register_handler("play_pause", lambda app, p: app.on_play_pause())
        remote_action_registry.register_handler("mute", lambda app, p: app.on_toggle_mute())
        remote_action_registry.register_handler("melody", lambda app, p: app.on_melody_cycle())
        remote_action_registry.register_handler("bgv", lambda app, p: app.cycle_background_mode())
        remote_action_registry.register_handler("insert", lambda app, p: app.reserve_song_first(
            str(p.get('code', p)) if isinstance(p, dict) else str(p)))
        remote_action_registry.register_handler("cancel", lambda app, p: app._remote_handle_remove(
            p.get('code', p) if isinstance(p, dict) else p))

        def _clear_queue(app):
            while not app.song_queue.is_empty(): app.song_queue.pop_next()
            app._persist_queue()
            app.update_queue_ui()
            app.broadcast_remote_state()

        remote_action_registry.register_handler("clear_queue", lambda app, p: _clear_queue(app))
        remote_action_registry.register_handler("get_database", lambda app, p: app._remote_send_song_dict())
        remote_action_registry.register_handler("get_state", lambda app, p: app.broadcast_remote_state())
        remote_action_registry.register_handler("client_connected", lambda app, p: app._on_client_connected())
        # ----------------------------------------------

    def toggle_projector_mode(self):
        screens = QApplication.screens()

        if not self.is_projector_mode:
            # === ACTIVATE PROJECTOR MODE ===
            if len(screens) < 2:
                target_screen = screens[0]
            else:
                target_screen = screens[1]  # Project to 2nd monitor

            # 1. Save current position to restore later
            self.normal_geometry = self.geometry()

            # 2. Open Remote Control on Primary Screen
            if not self.remote_window:
                self.remote_window = RemoteControlWindow(self)
                self.remote_window.apply_marquee_settings(self.settings)

            # Position remote on primary screen, sized to fit the available screen
            # (so the Exit button is always reachable even on smaller displays e.g. 720p)
            primary_geo = screens[0].availableGeometry()
            max_h = max(self.remote_window.minimumHeight(), primary_geo.height() - 20)
            target_h = min(self.remote_window.height(), max_h)
            self.remote_window.resize(self.remote_window.width(), target_h)
            self.remote_window.move(
                primary_geo.x() + 20,
                primary_geo.y() + 10
            )
            self.remote_window.refresh_status()
            self.remote_window.show()

            # 3. Move Main Window to Target Screen and Fullscreen
            geo = target_screen.geometry()
            self.setGeometry(geo)
            self.showFullScreen()

            # 4. Hide mouse cursor on projector (optional)
            self.setCursor(Qt.BlankCursor)

            self.is_projector_mode = True
            self._update_credit_counter()             # pill on, dropdown moves into the Remote
            self._refresh_ticket_picker(force=True)

        else:
            # === DEACTIVATE PROJECTOR MODE ===

            # 1. Restore Main Window
            self.showNormal()
            if self.normal_geometry:
                self.setGeometry(self.normal_geometry)

            # 2. Close Remote
            if self.remote_window:
                try:
                    self.remote_window.leave_fullscreen()
                except Exception:
                    pass
                self.remote_window.hide()

            # 3. Restore cursor
            self.setCursor(Qt.ArrowCursor)

            self.is_projector_mode = False
            self._update_credit_counter()             # pill off again on the main screen
            self._refresh_ticket_picker(force=True)

            # Bring main window to front
            self.activateWindow()

    def replay_song(self):
        """Stops the current song and restarts it immediately."""
        if self.current_song_code_playing:
            # Stop the current playback without clearing background or UI
            self.on_stop(reset_ui=False)

            # Restart the song using its unique code
            self.play_song_by_code(self.current_song_code_playing, _spend_credit=False)

            # Log the action for the user
            self.log_to_status(f"Replaying Song: {self.current_song_code_playing}")
        else:
            self.log_to_status("No song is currently playing to replay.")

    def clear_input(self):
        # Clear the song number input buffer
        pass

    def reserve_song(self, code_str: str):
        if not code_str:
            self.log_to_status("Enter a code to reserve.")
            return

        if not self._coin_can_reserve():
            self._notify_no_credit_reserve()
            return

        # [SMART AUTO-PLAY LOGIC]
        # If the machine is idle and queue is empty, play immediately instead of queuing!
        if not self.current_song_code_playing and self.song_queue.is_empty():
            if self.current_song_code_input == code_str:
                self.current_song_code_input = ""
                self.update_idle_display()
            if self.playback_song_code_input == code_str:
                self.playback_song_code_input = ""
                self.update_playback_input_display()
                if hasattr(self, 'painter'):
                    self.painter.set_playback_input_display("", "", "")
            self.play_song_by_code(code_str)
            return

        code_str = code_str.zfill(6)
        song = self.find_song_by_code(code_str)
        if not song:
            self.log_to_status(f"Song {code_str} not found.")
            return

        if song.get('type') not in ['midi', 'mp3', 'user_mtv', 'user_mp3',
                                    'user_midi']:
            self.log_to_status(f"Song {code_str} is not a playable format.")
            return

        queue_code = str(song.get('code', code_str))

        if hasattr(self, '_confirm_duplicate_queue') and not self._confirm_duplicate_queue(queue_code, song):
            return

        _before = self._queue_entry_ids()
        self.song_queue.add(queue_code)
        self._tag_new_queue_entry(_before)
        if hasattr(self, '_persist_queue'):
            self._persist_queue()
        self.update_queue_ui()
        self.broadcast_remote_state()

        self.log_to_status(f"Reserved: {queue_code}{self._ticket_log_suffix()}")
        self.mouse_controls.notify_song_added(song.get('name', queue_code), song.get('artistName', ''))
        log_queue_add(
            f"[{len(self.song_queue)}] {queue_code} — {song.get('name', '?')} / {song.get('artistName', '?')}")

        if self.current_song_code_input == code_str:
            self.current_song_code_input = ""
            self.update_idle_display()
        if self.playback_song_code_input == code_str:
            self.playback_song_code_input = ""
            self.update_playback_input_display()
            self.painter.set_playback_input_display("", "", "")

    def _idle_prompt_text(self):
        """Single source of truth for the idle-screen headline: 'Enter
        Voucher' while locked out (0 credits) in Coin Mode, 'Select a Song'
        otherwise (Free Mode, or Coin Mode with credits available). Every
        place that resets the idle screen should go through this instead of
        hardcoding 'Select a Song', so the states can never get out of sync
        with the actual coin-mode/credit state."""
        if not self.coin_mode_enabled():
            return "Select a Song"
        return "Select a Song" if self.credits.has_credit() else "Enter Voucher"

    def coin_mode_enabled(self) -> bool:
        # Free Mode is the shipped default: vouchers are opt-in.
        return bool(self.settings.get('coin_mode_enabled', False))

    def _fkeys_locked(self) -> bool:
        """Coin Mode with no credits and no song playing: F1-F12 are
        disabled until a voucher is accepted."""
        return (self.coin_mode_enabled()
                and not self.credits.has_credit()
                and not self.painter.show_lyrics)

    def _voucher_tiers_text(self) -> str:
        """'₱5/₱10/₱15' built from credits.TIERS, so prices never go stale."""
        return "/".join(f"\u20b1{t['peso']}" for t in credits.TIERS.values())

    def _voucher_key_name(self) -> str:
        seq = self.key_bindings.get("key_voucher")
        return seq.toString() if seq and not seq.isEmpty() else "Ctrl+V"

    # ── Voucher tickets ──────────────────────────────────────────────────
    # Every redeemed code is its own ticket (#1, #2 ...). Reservations are
    # tagged with the ticket that pays for them, so a customer who only sings
    # 1 of 3 songs leaves the other 2 on their own ticket while the next
    # customer's ticket is picked in the dropdown (or Ctrl+T) and filled
    # separately. "Auto" = the usual behaviour: oldest ticket with a free song.
    def _ticket_holds(self) -> dict:
        """{ticket_id: songs already waiting in the queue for that ticket}.
        Derived from the live queue, so removals/reorders can never drift."""
        open_tickets = self.credits.tickets()
        valid = {t['id'] for t in open_tickets}
        holds, untagged = {}, 0
        try:
            entries = list(self.song_queue.entries())
        except Exception:
            entries = []
        for e in entries:
            tid = getattr(e, 'ticket_id', None)
            if tid in valid:
                holds[tid] = holds.get(tid, 0) + 1
            else:
                untagged += 1
        # Entries that carry no tag (older/ untaggable) fill the oldest tickets.
        for t in open_tickets:
            if not untagged:
                break
            free = max(t['remaining'] - holds.get(t['id'], 0), 0)
            take = min(free, untagged)
            if take:
                holds[t['id']] = holds.get(t['id'], 0) + take
                untagged -= take
        return holds

    def _resolve_reserve_ticket(self):
        """-> (ticket_id | None, reason). Dropdown pick first; Auto otherwise."""
        holds = self._ticket_holds()
        sel = self.credits.selected_id
        if sel is not None:
            t = self.credits.get_ticket(sel)
            if t is not None:
                if t['remaining'] - holds.get(sel, 0) > 0:
                    return sel, ""
                return None, "selected_full"
        tid = self.credits.default_ticket_id(holds)
        return (tid, "") if tid is not None else (None, "none")

    def _coin_can_reserve(self) -> bool:
        """Free Mode: always. Coin Mode: every queued song costs one credit
        from a specific ticket, so a reservation is only accepted while the
        chosen ticket (or, on Auto, any ticket) still has an unreserved song.
        Remembers the ticket in self._reserve_ticket for the caller."""
        self._reserve_ticket = None
        self._reserve_block = ""
        if not self.coin_mode_enabled():
            return True
        tid, reason = self._resolve_reserve_ticket()
        self._reserve_ticket, self._reserve_block = tid, reason
        return tid is not None

    def _notify_no_credit_reserve(self):
        if self._reserve_block == "selected_full":
            self.log_to_status(
                f"Ticket #{self.credits.selected_id} has no unreserved songs left. "
                f"Pick another ticket ({self._ticket_key_name()}) or insert a voucher "
                f"({self._voucher_key_name()}).")
        elif self.credits.balance <= 0:
            self.log_to_status("No credits left — can't reserve. Insert a voucher "
                               f"when the current song ends ({self._voucher_key_name()}).")
        else:
            self.log_to_status("All remaining credits are already reserved. "
                               f"Insert a voucher to add more songs ({self._voucher_key_name()}).")

    def _ticket_key_name(self) -> str:
        seq = self.key_bindings.get("key_ticket_next")
        return seq.toString() if seq and not seq.isEmpty() else "Ctrl+T"

    def _queue_entry_ids(self) -> set:
        try:
            return {id(e) for e in self.song_queue.entries()}
        except Exception:
            return set()

    def _tag_new_queue_entry(self, before_ids: set):
        """Stamp the entry that was just queued with the ticket paying for it."""
        tid = getattr(self, '_reserve_ticket', None)
        if tid is None:
            return
        try:
            new = [e for e in self.song_queue.entries() if id(e) not in before_ids]
            if len(new) == 1:
                new[0].ticket_id = tid
        except Exception:
            pass          # untagged entries fall back to oldest-ticket billing
        self._refresh_ticket_picker(force=True)

    def _ticket_log_suffix(self) -> str:
        tid = getattr(self, '_reserve_ticket', None)
        if tid is None or not self.coin_mode_enabled():
            return ""
        t = self.credits.get_ticket(tid)
        if not t:
            return ""
        free = t['remaining'] - self._ticket_holds().get(tid, 0)
        return f" (Ticket #{tid}, {max(free, 0)} left to reserve)"

    # ── Ticket dropdown (overlay, right edge) ────────────────────────────
    def _build_ticket_picker(self):
        self._ticket_sig = None
        self.ticket_picker = QComboBox(self)
        self.ticket_picker.setFocusPolicy(Qt.NoFocus)
        self.ticket_picker.setMinimumWidth(250)
        self.ticket_picker.setStyleSheet(
            "QComboBox{background: rgba(0,0,0,190); color:#FFD24C;"
            "border:2px solid #FFD24C; border-radius:8px; padding:4px 10px;"
            "font-family:'Courier New',monospace; font-weight:bold; font-size:15px;}"
            "QComboBox::drop-down{border:0; width:22px;}"
            "QComboBox QAbstractItemView{background:#111; color:#FFD24C;"
            "selection-background-color:#FFD24C; selection-color:#000;"
            "font-family:'Courier New',monospace; font-size:15px;}")
        self.ticket_picker.activated[int].connect(self._on_ticket_picked)
        self.ticket_picker.hide()
        self._ticket_picker_timer = QTimer(self)
        self._ticket_picker_timer.setInterval(600)
        self._ticket_picker_timer.timeout.connect(self._refresh_ticket_picker)
        self._ticket_picker_timer.start()

    def _reposition_ticket_picker(self):
        pk = getattr(self, 'ticket_picker', None)
        if pk is None:
            return
        pk.adjustSize()
        # Just below the middle of the right edge (under the credit pill).
        x = max(0, self.width() - pk.width() - 16)
        y = min(self.height() - pk.height() - 8, self.height() // 2 + 40)
        pk.move(x, max(0, y))
        pk.raise_()

    def ticket_picker_model(self):
        """What the ticket dropdown should show: ([(text, ticket_id|None), ...],
        current_index). An empty list means 'no tickets - hide it'. Used by both
        the on-screen overlay and the Projector Remote's own dropdown."""
        tickets = self.credits.tickets() if self.coin_mode_enabled() else []
        if not tickets:
            return [], 0
        holds = self._ticket_holds()
        sel = self.credits.selected_id
        auto_id = self.credits.default_ticket_id(holds)
        auto_txt = "Auto"
        if auto_id is not None:
            at = self.credits.get_ticket(auto_id)
            auto_txt = f"Auto > #{auto_id} ({at['remaining'] - holds.get(auto_id, 0)} free)"
        items = [(auto_txt, None)]
        cur = 0
        for t in tickets:
            held = holds.get(t['id'], 0)
            txt = f"#{t['id']}  {t['code']}  {t['remaining']}/{t['total']} left"
            if held:
                txt += f"  ({held} queued)"
            items.append((txt, t['id']))
            if t['id'] == sel:
                cur = len(items) - 1
        return items, cur

    def select_ticket(self, tid):
        """Operator picked a ticket (None = Auto)."""
        self.credits.selected_id = tid
        self.log_to_status("Ticket: Auto (oldest first)" if tid is None
                           else f"Reserving on Ticket #{tid}")
        self._refresh_ticket_picker(force=True)

    def _remote_hosts_tickets(self):
        win = getattr(self, 'remote_window', None)
        return win if (getattr(self, 'is_projector_mode', False)
                       and win is not None and win.isVisible()) else None

    def _refresh_ticket_picker(self, force=False):
        pk = getattr(self, 'ticket_picker', None)
        if pk is None:
            return
        # Projector Mode: the dropdown lives in the Projector Remote, never on
        # the projected screen.
        remote = self._remote_hosts_tickets()
        if remote is not None:
            if pk.isVisible():
                pk.hide()
            try:
                remote.refresh_tickets(force=force)
            except Exception:
                pass
            return
        # Not in Projector Mode: the orange ticket dropdown never appears on
        # the main screen (Ctrl+T still cycles tickets from the keyboard).
        if pk.isVisible():
            pk.hide()
        self._ticket_sig = None
        return

    def _on_ticket_picked(self, idx):
        self.select_ticket(self.ticket_picker.itemData(idx))
        self.setFocus()                    # hand the keyboard back to the player

    def cycle_ticket(self):
        """Keyboard version of the dropdown: Auto -> #1 -> #2 ... -> Auto."""
        if not self.coin_mode_enabled():
            self.log_to_status("Coin Mode is off (Free Mode) — no tickets.")
            return
        ids = [None] + [t['id'] for t in self.credits.tickets()]
        if len(ids) == 1:
            self.log_to_status("No open tickets — insert a voucher first.")
            return
        cur = self.credits.selected_id
        nxt = ids[(ids.index(cur) + 1) % len(ids)] if cur in ids else None
        self.credits.selected_id = nxt
        self.log_to_status("Ticket: Auto (oldest first)" if nxt is None
                           else f"Reserving on Ticket #{nxt}")
        self._refresh_ticket_picker(force=True)

    # ── Setup password (voucher screen only) ─────────────────────────────
    def _on_voucher_screen(self) -> bool:
        """True while the 'Enter Voucher' screen is up in Coin Mode, either
        locked out (0 credits, idle) or with Ctrl+V entry open."""
        if not self.coin_mode_enabled():
            return False
        return self.voucher_entry_active or self._fkeys_locked()

    def _ask_setup_password(self) -> bool:
        expected = str(self.settings.get('setup_password', '0000') or '0000')
        text, ok = QInputDialog.getText(
            self, "Setup", "Enter setup password:", QLineEdit.Password)
        if not ok:
            return False
        if text == expected:
            return True
        self.log_to_status("Wrong password.")
        QMessageBox.warning(self, "Setup", "Wrong password.")
        return False

    def refresh_coin_mode_ui(self):
        """Re-sync every coin-dependent bit of UI with the current setting.
        Called after the Setup dialog is accepted (it writes the setting
        directly, so set_coin_mode()'s change-detection would skip it)."""
        if not self.coin_mode_enabled():
            if self.voucher_entry_active:
                self.voucher_entry_active = False
                self.voucher_input_buffer = ""
                self._set_voucher_bgv_hold(False)
            self.current_song_code_input = ""
        self._update_credit_counter()
        if not self.painter.show_lyrics and not self.voucher_entry_active \
                and not self.search_active \
                and self.painter.idle_text not in ("Loading", "Next Song"):
            self.painter.idle_text = self._idle_prompt_text()
            self.painter.idle_mode = 'SELECT'
            self.painter.set_idle_state(True)
            if self.coin_mode_enabled() and not self.credits.has_credit():
                self.painter.set_voucher_display("", "Type your code, press ENTER")
            else:
                self.update_idle_display()

    def set_coin_mode(self, enabled: bool):
        """
        Switch between Coin Mode (vouchers required) and Free Mode (no
        credits needed — normal unrestricted operation). Meant to be called
        from the Setup screen's Coin Mode switch once wired up there; also
        reachable now via Ctrl+F2 as a stand-in until that UI exists.
        """
        enabled = bool(enabled)
        if enabled == self.coin_mode_enabled():
            return
        self.settings['coin_mode_enabled'] = enabled
        self.save_config()
        self.log_to_status(f"Coin Mode {'ENABLED' if enabled else 'DISABLED (Free Mode)'}.")
        self.refresh_coin_mode_ui()

    def toggle_coin_mode(self):
        self.set_coin_mode(not self.coin_mode_enabled())

    def _update_credit_counter(self):
        """Push the balance to the painter's 'C 00' credit pill (hidden in
        Free Mode). The old yellow QLabel badge is no longer shown."""
        lbl = getattr(self, 'credit_counter_label', None)
        if lbl is not None:
            lbl.hide()
        # The orange coin/credit pill is a Projector-Mode element only; the
        # normal main screen stays clean (balance is in the Remote's strip).
        self.painter.set_credit_display(
            bool(self.coin_mode_enabled() and getattr(self, 'is_projector_mode', False)),
            self.credits.balance)
        self._refresh_remote_window()      # Projector Remote 'COIN CREDITS' strip
        self._refresh_ticket_picker(force=True)

    def _reposition_credit_counter(self):
        """Keep the credit badge pinned to the middle of the right edge."""
        lbl = getattr(self, 'credit_counter_label', None)
        if lbl is None:
            return
        margin = 16
        x = max(0, self.width() - lbl.width() - margin)
        y = max(0, (self.height() - lbl.height()) // 2)
        lbl.move(x, y)
        lbl.raise_()

    def _show_insert_code_idle(self):
        """
        Force the screen back to idle with the big idle text reading
        'Enter Voucher' instead of 'Select a Song'. Called whenever
        playback can't continue because the credit balance is 0, so the
        machine doesn't just sit idle silently — it's visibly locked
        until a new tier voucher is typed in.
        """
        self.current_song_code_input = ""     # no leftover song digits
        self.voucher_input_buffer = ""        # nor leftover voucher characters
        self.painter.idle_text = "Enter Voucher"
        self.painter.idle_mode = 'SELECT'
        self.painter.set_idle_state(True)
        self.painter.set_voucher_display("", "Type your code, press ENTER")
        self._resume_bg_video()
        self._update_credit_counter()

    # ── Voucher entry (Ctrl+V) — typed directly on the idle screen using the
    # same large stylized idle-text/idle-display look as the rest of the
    # idle screen, instead of a popup dialog. ────────────────────────────
    def toggle_voucher_entry(self):
        # Guard here too, not only in the key handler: in Free Mode there is
        # nothing to redeem, and a stray call must not open the voucher screen.
        if not self.coin_mode_enabled():
            self.log_to_status("Coin Mode is off (Free Mode) — no voucher needed.")
            return
        if self.voucher_entry_active:
            self._cancel_voucher_entry()
        else:
            self._start_voucher_entry()

    def _voucher_entry_allowed(self) -> bool:
        """True only on the plain idle screen — never while a song is
        playing, Loading, on 'Next Song', or showing score/ranking.
        (Typing at 0 credits during Loading used to open voucher entry and
        then swallow the Stop key once the song started.)"""
        if self.painter.show_lyrics or self.painter.ui_state != 'IDLE':
            return False
        if self.painter.idle_text in ("Loading", "Next Song"):
            return False
        if self.loading_timer.isActive() or self.next_song_timer.isActive():
            return False
        return True

    def _abort_voucher_entry(self):
        """Drop any in-progress voucher entry WITHOUT touching the idle
        screen (the caller is about to draw its own state)."""
        if self.voucher_entry_active or getattr(self, '_voucher_bgv_hold', False):
            self.voucher_entry_active = False
            self.voucher_input_buffer = ""
            self._set_voucher_bgv_hold(False)

    def _start_voucher_entry(self):
        if self.voucher_entry_active:
            return
        if not self._voucher_entry_allowed():
            if self.painter.show_lyrics:
                self.log_to_status("Stop or finish the current song to insert a voucher.")
            return
        self.voucher_entry_active = True
        self.voucher_input_buffer = ""
        self.painter.idle_mode = 'SELECT'   # drop any New Songs slide
        self._refresh_voucher_display()

    def _cancel_voucher_entry(self):
        self.voucher_entry_active = False
        self.voucher_input_buffer = ""
        self._set_voucher_bgv_hold(False)
        if self.credits.has_credit():
            self.painter.idle_text = "Select a Song"
            self.painter.set_idle_state(True)
            self.update_idle_display()
        else:
            self._show_insert_code_idle()

    def _refresh_voucher_display(self):
        self.painter.idle_text = "Enter Voucher"
        self.painter.set_idle_state(True)
        self.painter.set_voucher_display(
            self.voucher_input_buffer, "Type code, press ENTER")

    def handle_voucher_input(self, key, text):
        if key == Qt.Key_Escape:
            self._cancel_voucher_entry()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter):
            self._submit_voucher_entry()
            return
        if key == Qt.Key_Backspace:
            self.voucher_input_buffer = self.voucher_input_buffer[:-1]
            self._refresh_voucher_display()
            return
        if text and len(text) == 1 and text.isprintable():
            ch = text.upper()
            if ch.isalnum() and len(self.voucher_input_buffer) < credits.CODE_LEN:
                self.voucher_input_buffer += ch
                self._refresh_voucher_display()

    def _submit_voucher_entry(self):
        code = self.voucher_input_buffer
        self.voucher_entry_active = False
        self.voucher_input_buffer = ""

        if not code:
            self._cancel_voucher_entry()
            return

        ok, message = self.credits.redeem(code)
        self.log_to_status(message)
        if ok:
            self._notify_remote_voucher(True, credits.validate_code(code)[2], message)
        self.painter.set_voucher_display("", "")   # clear the typed code
        self._update_credit_counter()
        self._set_voucher_bgv_hold(False)

        if ok:
            # Success -> straight back to the normal 'Select a Song' idle,
            # and move on to a fresh background video.
            self.painter.idle_text = "Select a Song"
            self.painter.set_idle_state(True)
            self.update_idle_display()
            res_key = self.settings.get('video_resolution', '720p')
            self.start_video_playback(
                force_restart=True,
                max_height=RESOLUTION_PRESETS.get(res_key, 720),
                show_overlay=False)
        else:
            # Show the rejection briefly, then fall back to whichever
            # idle prompt is correct for the current balance.
            self.painter.idle_text = "Enter Voucher"
            self.painter.set_voucher_display("", message, error=True)
            QTimer.singleShot(2000, self._return_to_idle_prompt)

    def _notify_remote_voucher(self, ok, songs, message):
        """Tell the Projector Remote about a voucher attempt (LED '+N' flash +
        result text in its voucher box). Safe no-op outside projector mode."""
        win = getattr(self, 'remote_window', None)
        if win is not None:
            try:
                win.on_voucher_result(bool(ok), int(songs or 0), message)
            except Exception:
                pass

    def redeem_voucher_code(self, raw_code):
        """Redeem a code typed in the Projector Remote's voucher box.
        Returns (ok, message). Works while a song plays too (it only adds
        credits); the idle screen is only touched when it is actually idle."""
        if not self.coin_mode_enabled():
            msg = "Coin Mode is off (Free Mode) - no voucher needed."
            self._notify_remote_voucher(False, 0, msg)
            return False, msg
        code = "".join(ch for ch in (raw_code or "").upper() if ch.isalnum())
        was_locked = not self.credits.has_credit()
        songs = credits.validate_code(code)[2] or 0
        ok, message = self.credits.redeem(code)
        self.log_to_status(message)
        self._update_credit_counter()
        if ok and self._voucher_entry_allowed():
            self._abort_voucher_entry()          # drop any half-typed on-screen entry
            self.painter.set_voucher_display("", "")
            self.painter.idle_text = "Select a Song"
            self.painter.set_idle_state(True)
            self.update_idle_display()
            if was_locked:                       # same fresh-video touch as on-screen entry
                res_key = self.settings.get('video_resolution', '720p')
                self.start_video_playback(
                    force_restart=True,
                    max_height=RESOLUTION_PRESETS.get(res_key, 720),
                    show_overlay=False)
        self._notify_remote_voucher(ok, songs if ok else 0, message)
        return ok, message

    def _return_to_idle_prompt(self):
        if self.voucher_entry_active:
            return  # a new entry attempt started in the meantime
        if self.credits.has_credit():
            self.painter.idle_text = "Select a Song"
            self.painter.set_idle_state(True)
            self.update_idle_display()
        else:
            self._show_insert_code_idle()

    def handle_number_input(self, number_str):
        # Add number to input buffer
        print(f"Input: {number_str}")

    def _terminate_midi_thread(self):
        """
        Fades out then stops the MIDI thread entirely off the UI thread.
        Returns immediately; a daemon reaper thread handles the fade -> stop -> join
        sequence so the main thread is never blocked.
        Sets self._midi_fade_active = True while the reaper is running so that
        callers waiting for the fade can be notified via _after_midi_fade().
        """
        if not self.player_thread:
            return

        thread_to_kill = self.player_thread
        self.player_thread = None  # Detach immediately so new playback can start
        self._midi_fade_active = True  # Mark fade in progress

        fadeout_enabled = bool(self.settings.get('midi_fadeout_enabled', True))

        def _reaper():
            # Fade FIRST while the synth still knows the correct channel volumes,
            # then reset.  Doing reset first caused CC121 to briefly restore all
            # channels to their hardware defaults — causing the volume spike on
            # Stop/Next before the fade could silence them.
            #
            # When fade-out is DISABLED (e.g. hardware USB MIDI interface where the
            # ~650 ms reaper delay prevents the idle screen from appearing promptly),
            # skip the fade entirely and hard-reset the port immediately.
            if fadeout_enabled and thread_to_kill.is_alive() and not thread_to_kill._stop_event.is_set():
                thread_to_kill.fade_out(duration_ms=600, steps=12)
                # Wait for the fade to complete before hard-stopping
                time.sleep(0.65)
            # Now silence/reset the port cleanly.
            # skip_volume_restore=True after a fade (channels already at 0).
            # skip_volume_restore=False when fade was skipped — reset to live volumes
            # so the next song starts at the correct level without a blast.
            try:
                thread_to_kill.reset_midi_output(skip_volume_restore=fadeout_enabled)
            except Exception:
                pass
            thread_to_kill.stop()
            thread_to_kill.join(timeout=3.0)
            if thread_to_kill.is_alive():
                print(
                    "[WARNING] Old MIDI thread did not exit cleanly. Port might be locked.")
            self._midi_fade_active = False
            # Fire any queued post-fade callbacks on the main thread
            try:
                pending, self._midi_fade_done_callbacks = self._midi_fade_done_callbacks, []
                for cb in pending:
                    try:
                        cb()
                    except Exception:
                        pass
            except Exception:
                pass

        if not hasattr(self, '_midi_fade_done_callbacks'):
            self._midi_fade_done_callbacks = []
        reaper = threading.Thread(target=_reaper, daemon=True, name="MidiReaper")
        self._midi_reapers = [t for t in getattr(self, '_midi_reapers', []) if t.is_alive()]
        self._midi_reapers.append(reaper)
        self._retired_midi = [t for t in getattr(self, '_retired_midi', []) if t.is_alive()]
        self._retired_midi.append(thread_to_kill)
        reaper.start()

    def _after_midi_fade(self, callback, fallback_ms=700):
        """
        Calls `callback` exactly once, on the main Qt thread, after the MIDI
        fade/reaper has finished.

        This polls a main-thread QTimer instead of asking the reaper thread
        to schedule the callback: the reaper is a plain Python thread with no
        Qt event loop, so a QTimer.singleShot() created there never fires.
        That was why Stop only reached the idle screen on the SECOND press
        (by then the fade flag had cleared and the fallback timer worked).
        """
        if not getattr(self, '_midi_fade_active', False):
            QTimer.singleShot(0, callback)
            return

        poll = QTimer(self)
        poll.setInterval(20)
        deadline = time.perf_counter() + 5.0   # never wait forever

        def _poll():
            if (not getattr(self, '_midi_fade_active', False)
                    or time.perf_counter() > deadline):
                poll.stop()
                poll.deleteLater()
                callback()

        poll.timeout.connect(_poll)
        poll.start()

    def is_chorus_active(self):
        """Checks if Chorus Mode is enabled AND an MP3 is currently playing."""
        return self.settings.get('chorus_mode', False) and self.mp3_player is not None

    def config_path(self) -> str:
        """Where settings were last read from / written to."""
        if self._settings_file:
            return self._settings_file
        return settings_store.candidate_paths()[0]

    def _bgv_search_roots(self) -> list:
        """Folders to look in when a saved background-video folder has moved."""
        roots = []
        idx_folder = self.settings.get('idx_folder_path', '')
        if idx_folder:
            parent = os.path.dirname(os.path.normpath(idx_folder))
            roots.extend([parent, os.path.dirname(parent)])
        from megaoke.core.paths import app_root

        roots.append(app_root())
        return [root for root in roots if root]

    def _repair_bgv_folders(self):
        """Re-point background-video folders the operator has moved.

        A stale list reads as "the MV won't load": every entry is a path that no
        longer exists, so the BGV playlist comes out empty.
        """
        from megaoke.media.bgv_folders import repair

        folders = self.settings.get('background_video_folders') or []
        if not folders:
            return

        repaired, changed, unresolved = repair(folders, self._bgv_search_roots())
        if not changed and not unresolved:
            return

        self.settings['background_video_folders'] = repaired
        if changed:
            detail = ", ".join(
                f"{os.path.basename(old)} -> {new}" for old, new in changed.items())
            self.log_to_status(f"Background video folders moved: {detail}")
            self.save_config()
        if unresolved:
            names = ", ".join(os.path.basename(path) for path in unresolved)
            self.log_to_status(f"Background video folders not found: {names}")

    def load_config(self) -> dict:
        defaults = {
            'h_align_mode': 'Center', 'v_align': 'Bottom', 'line_gap': 30,
            'lyric_margin_left': 60, 'lyric_margin_right': 60,
            'lyric_vertical_offset': -12,
            'base_color': "#ffffff", 'highlight_color': "#0000ff",
            'background_color': "#000000",
            'speaker_m_color': "#0000ff", 'speaker_w_color': "#ff0000",
            'speaker_c_color': "#00ff00",
            'outline_enabled': True, 'outline_thickness': 4,
            'outline_base_color': "#000000",
            'romanization_font_size_percent': 50, 'romanization_enabled': False,
            'romanization_position': 'Top', 'ruby_enabled': False,
            'outline_highlight_color': "#ffffff", 'font_size': 70, 'font_style': 'Bold',
            'lyric_display_mode': 'Default',
            'glow_enabled': False, 'glow_main_enabled': True, 'main_glow_color': "#ffffff",
            'glow_speaker_enabled': True, 'glow_strength': 4,
            'font_smoothing': True,
            'lyric_shadow_enabled': False, 'lyric_shadow_color': '#96000000',
            'lyric_shadow_radius': 8,
            'countdown_size_percent': 80, 'countdown_image_size_px': 65,
            'countdown_type': 'Sprites (Individual Images)',
            'countdown_individual_step_ms': 500, 'countdown_stacked_step_ms': 500,
            'countdown_4lines_placement': 'Default',
            'countdown_sprite_4': asset_path('signal', 'signal_11.png'),
            'countdown_sprite_3': asset_path('signal', 'signal_12.png'),
            'countdown_sprite_2': asset_path('signal', 'signal_13.png'),
            'countdown_sprite_1': asset_path('signal', 'signal_14.png'),
            'countdown_sprite_go': asset_path('signal', 'signal_15.png'), 'countdown_stacked_spacing': 10,
            'midi_device': 'Soundfont (BASSMIDI) Port 0',
            'midi_device_2': 'Soundfont (BASSMIDI) Port 1',
            'dual_midi_port': True,
            'bg_type': 'Background Image',
            'background_images': [
                "C:/Program Files/Megaoke/assets/bg1.jpg",
                "C:/Program Files/Megaoke/assets/bg2.jpg",
                "C:/Program Files/Megaoke/assets/bg3.jpg"
            ],
            'bg_slideshow': True, 'bg_slideshow_interval': 15,
            'background_videos': [], 'bg_video_random': True,
            'enable_sexy_bgv': False,
            # F7 BGV Toggle Exclusion (Settings > Display > Background):
            # controls which non-folder modes pressing F7 is allowed to
            # cycle into. All default to True (included) so existing
            # behavior is unchanged unless the user opts out.
            'bgv_f7_include_camera': False,
            'bgv_f7_include_solid_color': False,
            'bgv_f7_include_image': True,
            'camera_device_index': 0,
            'camera_resolution': 'Native',
            'idle_text_font_size': 72, 'idle_code_font_size': 72,
            'idle_title_font_size': 60,
            'queue_font_size': 24, 'idle_text_color': "#ffffff",
            'idle_code_color': "#ffffff",
            'idle_title_color': "#ffffff", 'queue_text_color': "#ffff00",
            'idle_glow_color': "#ffffff",
            'idle_greeting_1': '', 'idle_greeting_2': '', 'idle_greeting_interval_sec': 5,
            'idle_greeting_1_color': '#ffffff', 'idle_greeting_2_color': '#ffffff',
            'queue_random_colors': False, 'current_title_color': "#ffa500",
            'hide_status_bar': True, 'playback_input_color': "#ffffff",
            'show_playback_info': False,
            'metadata_title_color': "#ffffff", 'metadata_title_size': 79,
            'metadata_title_align': 'Center', 'metadata_title_glow': True,
            'metadata_title_glow_strength': 4,
            'metadata_title_outline_color': "#FFFFFF",
            'metadata_title_outline_thickness': 4,
            'metadata_title_random_colors': True,
            'metadata_singer_color': "#ffffff", 'metadata_singer_size': 32,
            'metadata_singer_align': 'Bottom Center', 'metadata_singer_glow': False,
            'metadata_singer_glow_strength': 4,
            'metadata_singer_outline_color': "#000000",
            'metadata_singer_outline_thickness': 4,
            'show_metadata_info': False, 'metadata_info_color': "#ffffff",
            'metadata_info_size': 32, 'metadata_info_align': 'Bottom Center',
            'metadata_info_glow': False, 'metadata_info_glow_strength': 4,
            'metadata_info_outline_color': "#000000", 'metadata_info_outline_thickness': 4,
            'metadata_bg_path': '',
            'key_reserve': 'Enter',
            'key_playback_mode': 'R', 'key_transpose_up': 'I', 'key_transpose_down': 'K',
            'key_melody': 'F2', 'key_voucher': 'Ctrl+V', 'key_ticket_next': 'Ctrl+T', 'key_hide_buttons': 'F4', 'key_cancel': 'C',
            'key_left': 'Left', 'key_right': 'Right', 'key_open_menu': 'Ctrl+F',
            'key_add_midi': 'F10',
            'key_song_menu': 'F12', 'key_volume_up': '=', 'key_volume_down': '-',
            'key_tempo_up': ']', 'key_tempo_down': '[',
            'key_bgv_cycle': 'F7', 'key_smart_link': 'Ctrl+I',
            'idx_folder_path': (
                os.path.join(APP_ROOT, 'Platinum 6.2026')
                if os.path.isdir(os.path.join(APP_ROOT, 'Platinum 6.2026'))
                else 'C:/songfilepack'
            ),
            'numbersound_path': PLF_DIR,
            'midi_transpose': 0, 'midi_mute_states': [False] * 16,
            'midi_lock_states': [False] * 9 + [True] + [False] * 6,
            'melody_channel': 0, 'melody_level': 5,
            'song_menu_font_string': "Arial,14,-1,5,50,0,0,0,0,0",
            'startup_behavior': 'Maximized',
            'startup_sound_enabled': True,
            'intro_volume': 100,
            'score_volume': 100,
            'key_queue': 'Tab',
            'key_next': 'N',
            'key_first_res': 'Shift+Return',
            'song_outline_color': '#000000', 'song_code_outline_color': '#000000',
            'song_title_outline_color': '#000000', 'queue_list_outline_color': '#000000',
            'current_title_outline_color': '#000000',
            'current_playback_outline_color': '#000000', 'queue_display_limit': 8,
            'overlay_auto_dismiss_sec': 10,
            'idle_glow_enabled': False, 'show_reservation_queue': True,
            'bg_display_mode': 'Fill', 'bg_video_continuous_play': True,
            'idle_select_style': 'Default',
            'idle_select_song_font_family': get_default_ui_font_family(),
            'idle_song_code_font_family': get_default_ui_font_family(),
            'idle_current_title_font_family': get_default_ui_font_family(),
            'idle_queue_list_font_family': get_default_ui_font_family(),
            'idle_current_playback_font_family': get_default_ui_font_family(),
            'font_family': get_default_ui_font_family(),
            'minimal_greeting_layout': 'Image Bottom, Text Center',
            'queue_outline_thickness': 2, 'interlude_hiding_enabled': False,
            'lyric_lookahead': 8000,
            'interlude_type': 'Text', 'interlude_text': 'Instrumental',
            'interlude_image_path': '',
            'interlude_font_size': 60, 'interlude_color': '#ffffff',
            'interlude_outline_color': '#000000', 'interlude_glow_enabled': False,
            'interlude_glow_color': '#ffffff',
            'random_highlight_enabled': False,
            'random_base_enabled': False,
            'random_outline_darker': False,
            'score_mode': 'No MIC for random scoring', 'score_difficulty': 'Normal',
            'show_ranking_screen': True,
            'score_container_size': 100,
            'score_num_font_family': 'Arial', 'score_num_size': 72,
            'score_num_color': '#ffffff', 'score_num_glow_enabled': True,
            'score_num_glow_color': '#ffffff', 'score_num_glow_strength': 6,
            'score_num_outline_color': '#000000', 'score_num_outline_thickness': 4,
            'score_bg_mode': 'Default', 'score_bg_image_path': '',
            'score_greeting_text_50': 'Try again next time',
            'score_greeting_text_75': 'Improve your singing',
            'score_greeting_text_80': 'You are a Good Singer',
            'score_greeting_text_85': 'Nice singing',
            'score_greeting_text_90': 'What a nice voice!',
            'score_greeting_text_100': 'Excellent Singer!',
            'score_greeting_font_family': 'Arial', 'score_greeting_size': 36,
            'score_greeting_color': '#ffffff', 'score_greeting_outline_color': '#0000ff',
            'score_greeting_glow_enabled': False, 'score_greeting_glow_color': '#ffffff',
            'score_trophy_mode': 'Stars', 'score_trophy_color': '#ffd700',
            'score_trophy_size': 99,
            'score_trophy_align': 'Bottom of Score',
            'video_resolution': '480p', 'aspect_ratio': '16:9', 'master_volume': 100,
            'hide_top_buttons': False, 'overlay_scale_percent': 100,
            'multiplex_mode': 'STEREO', 'show_mini_timer': False, 'always_on_top': False,
            'show_smart_link': True, 'enable_remote_server': False, 'chorus_mode': False,
            'chorus_mp3_level': 10, 'show_new_songs_screen': False, 'user_content_path': '',
            'coin_mode_enabled': False,
        }
        data, path = settings_store.read_settings()
        self._settings_file = path
        if data:
            merged = defaults.copy()
            merged.update(data)
            return merged
        return defaults

    def save_config(self):
        self.settings['midi_transpose'] = self.current_transpose
        self.settings['master_volume'] = self.current_master_vol
        self.settings['melody_level'] = self.current_melody_level
        self.settings['multiplex_mode'] = self.multiplex_mode
        self.settings['show_mini_timer'] = self.show_mini_timer
        self.settings['chorus_mp3_level'] = self.chorus_mp3_level

        cfg = dict(self.settings)

        def to_hex(v):
            return v.name() if isinstance(v, QColor) else v

        for k in list(cfg.keys()): cfg[k] = to_hex(cfg[k])

        saved_path, error = settings_store.write_settings(cfg)
        if saved_path is None:
            # Never fail silently: a read-only profile used to swallow the error,
            # so a picked database folder looked like it had not been remembered.
            safe_print(f"[Settings] could not save settings: {error}")
            self.log_to_status(
                "WARNING: settings could not be saved (profile folder is read-only).")
            return False

        self._settings_file = saved_path
        primary = settings_store.candidate_paths()[0]
        if os.path.normcase(saved_path) != os.path.normcase(primary) \
                and not self._settings_fallback_logged:
            self._settings_fallback_logged = True
            safe_print(f"[Settings] profile is read-only; saving to {saved_path}")
            self.log_to_status(
                f"Settings are being saved to {saved_path} (profile folder is read-only).")
        return True

    def on_video_finished(self):
        """Handle end of MTV playback with scoring check."""
        # Prevent double triggers
        if self.song_is_ending: return
        self.song_is_ending = True

        song = self.find_song_by_code(self.current_song_code_playing)
        if song and song.get('type') in ('user_mtv', 'user_mp3', 'user_midi'):
            QTimer.singleShot(100, self.on_next_song)
            return

        # Check scoring settings
        val = self.settings.get('score_mode', 'No MIC for random scoring')
        is_off = (val is False) or ("OFF" in str(val).upper())

        if is_off:
            self.log_to_status("MTV finished. Next in 100ms...")
            QTimer.singleShot(100, self.on_next_song)
        else:
            self.start_scoring()

    def scan_user_content(self):
        """Scans configured folder for User MTV/MP3/MIDI files and adds to database."""
        folder = self.settings.get('user_content_path', '')
        if not folder or not os.path.exists(folder):
            return

        self.log_to_status(f"Scanning User Content: {folder}...")

        # [MODIFIED] Include user_midi in cleanup
        self.song_database = [s for s in self.song_database if
                              s.get('type') not in ('user_mtv', 'user_mp3', 'user_midi')]

        count = 0
        pattern = re.compile(r'^(\d+)\s*-\s*(.+?)\s*-\s*(.+?)\.(.+)$')

        try:
            for fname in os.listdir(folder):
                match = pattern.match(fname)
                if match:
                    code_str, title, artist, ext = match.groups()
                    ext = '.' + ext.lower()
                    full_path = os.path.join(folder, fname)

                    s_type = 'unknown'
                    if ext in USER_VIDEO_EXTENSIONS:
                        s_type = 'user_mtv'
                    elif ext in USER_AUDIO_EXTENSIONS:
                        s_type = 'user_mp3'
                    # [NEW] Detect User MIDI
                    elif ext in USER_MIDI_EXTENSIONS:
                        s_type = 'user_midi'
                    else:
                        continue

                    # [MODIFIED] Determine target language name
                    if s_type == 'user_mtv':
                        target_lang = "MTV"
                    elif s_type == 'user_mp3':
                        target_lang = "MP3"
                    elif s_type == 'user_midi':
                        target_lang = "User MIDI"  # This triggers UTF-8 in parsers.py

                    found_id = None
                    # Search for existing ID
                    for lid, name in self.language_map.items():
                        if name == target_lang:
                            found_id = lid
                            break

                    # Create new ID if missing
                    if found_id is None:
                        new_id = max(
                            self.language_map.keys()) + 1 if self.language_map else 1
                        self.language_map[new_id] = target_lang
                        found_id = new_id

                    lang_id = found_id

                    song_entry = {
                        "code": int(code_str),
                        "name": title.strip(),
                        "artistName": artist.strip(),
                        "lang_id": lang_id,
                        "langName": target_lang,
                        "type": s_type,
                        "file_path": full_path,
                        "sort_char": title.strip()[0].upper() if title else '?'
                    }

                    self.song_database.append(song_entry)
                    count += 1

            self.log_to_status(f"Added {count} user files to database.")
            self.initialize_search_engine()

        except Exception as e:
            print(f"User Content Scan Error: {e}")

    def _ranking_candidates(self):
        """Where rankings.json may live, best first.

        The song folder is the natural home, but it is often read-only (network
        share, write-protected drive, or a restricted token). Scores must not be
        lost because of that, so fall back to the per-user data folder and then
        the bundled assets folder.
        """
        from megaoke.core import settings_store

        candidates = []
        folder = self.settings.get('idx_folder_path', '')
        if folder and os.path.isdir(folder):
            candidates.append(os.path.join(folder, "rankings.json"))
        candidates.append(os.path.join(settings_store.user_data_dir(), "rankings.json"))
        candidates.append(RANKING_PATH)

        unique, seen = [], set()
        for path in candidates:
            key = os.path.normcase(os.path.normpath(path))
            if key not in seen:
                seen.add(key)
                unique.append(path)
        return unique

    def _get_ranking_path(self):
        """Preferred rankings.json path (first writable-looking candidate)."""
        return self._ranking_candidates()[0]

    def load_rankings(self):
        self.rankings = []

        for path in self._ranking_candidates():
            if not os.path.exists(path):
                continue
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            except json.JSONDecodeError:
                print(f"Error: Rankings file at {path} is corrupt. Starting fresh.")
                return
            except Exception as e:
                print(f"Error loading rankings from {path}: {e}")
                continue
            if isinstance(data, list):
                self.rankings = data
                print(f"Loaded {len(self.rankings)} rankings from {path}")
                return
            print("Warning: Rankings file format invalid (not a list). Resetting.")
            return

        print(f"No rankings file found at {self._get_ranking_path()}. Starting fresh.")

    def save_rankings(self):
        if not self.rankings: return  # Don't save empty if not needed

        errors = []
        for path in self._ranking_candidates():
            try:
                folder = os.path.dirname(path)
                if folder and not os.path.exists(folder):
                    os.makedirs(folder, exist_ok=True)
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(self.rankings, f, indent=2)
                return True
            except Exception as e:
                errors.append(f"{path}: {e}")

        print("Error saving rankings (every location failed): " + "; ".join(errors))
        return False

    # --- Add helper for New Songs Path ---
    def _get_newsongs_path(self):
        folder = self.settings.get('idx_folder_path', '')
        if folder and os.path.isdir(folder):
            return os.path.join(folder, "newsong.lst")
        return NEW_SONGS_PATH

    def load_new_songs(self):
        path = self._get_newsongs_path()
        self.painter.new_songs_list = []
        loaded_from_file = False

        # 1. Try file
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                    for line in f:
                        if not line.strip(): continue
                        parts = line.strip().split('|')
                        if len(parts) >= 3:
                            self.painter.new_songs_list.append(
                                (parts[0].strip(), parts[1].strip(), parts[2].strip()))
                        elif len(parts) == 2:
                            self.painter.new_songs_list.append(
                                ("", parts[0].strip(), parts[1].strip()))
                if self.painter.new_songs_list:
                    loaded_from_file = True
            except Exception:
                pass

        # 2. Auto-generate from Database (Top 50 highest codes)
        if not loaded_from_file and self.song_database:
            try:
                # Sort by Code Descending
                sorted_songs = sorted(self.song_database,
                                      key=lambda x: int(x.get('code', 0)), reverse=True)
                for s in sorted_songs[:50]:
                    code = str(s.get('code', '')).zfill(6)
                    title = s.get('name', 'Unknown')
                    artist = s.get('artistName', 'Unknown')
                    self.painter.new_songs_list.append((code, title, artist))
                self.log_to_status(
                    f"Generated New Songs list ({len(self.painter.new_songs_list)} items).")
            except Exception as e:
                print(f"Error generating new songs: {e}")

        # Reset paging
        self.painter.new_songs_page = 0
        self.painter.update()

    def cycle_idle_mode(self):
        """Cycles idle screens. Forces New Songs if setting is enabled OR default."""
        # Coin Mode: the New Songs slide must never interrupt voucher entry,
        # and the 'Enter Voucher' lockout screen stays put until a code is in.
        if self.voucher_entry_active or (
                self.coin_mode_enabled() and not self.credits.has_credit()
                and not self.painter.show_lyrics):
            self.painter.idle_mode = 'SELECT'
            return
        # Do not cycle idle mode while a song is loading or scoring is active
        if self.painter.idle_text in ("Loading", "Next Song") or self.painter.ui_state in (
                'SCORING', 'RANKING'):
            self.painter.idle_mode = 'SELECT'
            return
        if self.current_song_code_input or self.painter.ui_state != 'IDLE':
            self.painter.idle_mode = 'SELECT'
            return

        # FORCE ENABLE if not explicitly disabled in config
        enabled = self.settings.get('show_new_songs_screen', True)
        has_data = len(self.painter.new_songs_list) > 0

        if self.painter.idle_mode == 'SELECT':
            if enabled and has_data:
                self.painter.idle_mode = 'NEW_SONGS'
                self.painter.new_songs_page = 0
                self.painter.start_newsong_animation()
        elif self.painter.idle_mode == 'NEW_SONGS':
            # Handle paging
            page_size = 10
            total_pages = (len(self.painter.new_songs_list) + page_size - 1) // page_size
            if self.painter.new_songs_page < total_pages - 1:
                self.painter.new_songs_page += 1
                self.painter.start_newsong_animation()
            else:
                self.painter.idle_mode = 'SELECT'
        else:
            self.painter.idle_mode = 'SELECT'

        self.painter.update()

    def apply_music_box_settings(self):
        """Read settings and arm/disarm the Music Box timer."""
        self.music_box_timer.stop()
        if self.music_box_active:
            self.stop_music_box()

        enabled = self.settings.get('music_box_enabled', False)
        if not enabled:
            return

        interval_min = int(self.settings.get('music_box_interval', 5))
        self.music_box_timer.setInterval(interval_min * 60 * 1000)
        self.music_box_timer.start()

    def trigger_music_box(self):
        if getattr(self, '_closing', False):
            return
        """Fire only when the app is truly idle (no song playing)."""
        if self.painter.ui_state != 'IDLE':
            # A real song is playing — restore the full configured interval and wait
            interval_min = int(self.settings.get('music_box_interval', 5))
            self.music_box_timer.setInterval(interval_min * 60 * 1000)
            self.music_box_timer.start()
            return

        source = self.settings.get('music_box_source', 'Both')
        vol = int(self.settings.get('music_box_volume', 30))

        # --- Build candidate pools ---
        # Pool A: IDX MIDI songs (extracted from megmid blob)
        idx_candidates = []
        if source in ('Both', 'MIDI (in IDX)'):
            if hasattr(self, 'megmid_handle') and self.megmid_handle:
                idx_candidates = [s for s in self.song_database
                                  if s.get('type') == 'midi' and s.get('midi_size', 0) > 0]

        # Pool B: User file songs (already scanned into song_database via scan_user_content)
        file_candidates = []
        if source in ('Both', 'User Files'):
            file_candidates = [s for s in self.song_database
                               if s.get('type') in ('user_mp3', 'user_midi', 'user_mtv')
                               and s.get('file_path')
                               and os.path.exists(s.get('file_path', ''))]

        if not idx_candidates and not file_candidates:
            self.log_to_status("♪ Music Box: No playable songs found.")
            self.music_box_timer.start()
            return

        # --- Pick a random song from the combined pool ---
        all_candidates = [('idx', s) for s in idx_candidates] + \
                         [('file', s) for s in file_candidates]
        pick_type, song = random.choice(all_candidates)

        self.music_box_active = True
        log_musicbox(
            f"Music Box triggered — picked: [{pick_type}] {song.get('name', '?')} / {song.get('artistName', '?')}")

        # Ensure any SFX/intro MIDI has fully released the port before music box opens it.
        # stop() internally calls stop_and_join(), so the port is guaranteed closed here.
        self.midi_sfx.stop()

        try:
            if pick_type == 'idx':
                # Extract MIDI data from the megmid blob into a temp file
                start_byte = song['midi_pos'] * SECTOR_SIZE
                length_byte = song['midi_size'] * SECTOR_SIZE
                self.megmid_handle.seek(start_byte)
                compressed = self.megmid_handle.read(length_byte)
                midi_data = decode_midi_chunk(compressed)
                mb_midi_path = os.path.join(self.session_temp_dir, "mb_midi.dat")
                with open(mb_midi_path, 'wb') as f:
                    f.write(midi_data)

                out_name = self.settings.get('midi_device', 'Default')
                out_name_2 = self.settings.get('midi_device_2', 'Default')
                dual_mode = bool(self.settings.get('dual_midi_port', False))
                mel_ch = int(self.settings.get('melody_channel', 0))
                self.music_box_midi_thread = MidiPlayerThread(
                    mb_midi_path, use_mido=self.use_synth,
                    output_name=out_name, output_name_sec=out_name_2,
                    dual_mode=dual_mode, melody_channel_idx=mel_ch
                )
                self.music_box_midi_thread.start()
                self.music_box_midi_thread.resume()
                self.music_box_midi_thread.set_volume(vol)

                self._music_box_poll_timer = QTimer(self)
                self._music_box_poll_timer.setInterval(2000)
                self._music_box_poll_timer.timeout.connect(self._check_music_box_midi_done)
                self._music_box_poll_timer.start()
                self.log_to_status(f"♪ Music Box [IDX]: {song.get('name', '?')}")
                log_musicbox(f"IDX MIDI playing: {song.get('name', '?')} | vol={vol}")

            else:  # 'file'
                fp = song.get('file_path', '')
                stype = song.get('type', '')

                if stype == 'user_midi':
                    # Use MidiPlayerThread from audio.py
                    out_name = self.settings.get('midi_device', 'Default')
                    out_name_2 = self.settings.get('midi_device_2', 'Default')
                    dual_mode = bool(self.settings.get('dual_midi_port', False))
                    mel_ch = int(self.settings.get('melody_channel', 0))
                    self.music_box_midi_thread = MidiPlayerThread(
                        fp, use_mido=self.use_synth,
                        output_name=out_name, output_name_sec=out_name_2,
                        dual_mode=dual_mode, melody_channel_idx=mel_ch
                    )
                    self.music_box_midi_thread.start()
                    self.music_box_midi_thread.resume()
                    self.music_box_midi_thread.set_volume(vol)

                    self._music_box_poll_timer = QTimer(self)
                    self._music_box_poll_timer.setInterval(2000)
                    self._music_box_poll_timer.timeout.connect(
                        self._check_music_box_midi_done)
                    self._music_box_poll_timer.start()
                else:
                    # Use MP3Player (VLC) from audio.py for user_mp3 / user_mtv
                    self.music_box_player = MP3Player()
                    self.music_box_player.load(fp)
                    self.music_box_player.setVolume(vol)

                    self._music_box_poll_timer = QTimer(self)
                    self._music_box_poll_timer.setInterval(2000)
                    self._music_box_poll_timer.timeout.connect(
                        self._check_music_box_audio_done)
                    self._music_box_poll_timer.start()
                    self.music_box_player.play()

                self.log_to_status(f"♪ Music Box [File]: {song.get('name', '?')}")
                log_musicbox(
                    f"File playing: {song.get('name', '?')} | type={song.get('type', '?')} | vol={vol}")

        except Exception as e:
            print(f"[MusicBox] Error starting playback: {e}")
            self.music_box_active = False
            self.stop_music_box()

    def _check_music_box_midi_done(self):
        """Poll to check if the music box MIDI thread has finished."""
        if self.music_box_midi_thread and not self.music_box_midi_thread.is_alive():
            if hasattr(self, '_music_box_poll_timer'):
                self._music_box_poll_timer.stop()
            self.stop_music_box()

    def _check_music_box_audio_done(self):
        """Poll to check if the music box audio player has finished."""
        if self.music_box_player:
            try:
                if self.music_box_player.is_finished():
                    if hasattr(self, '_music_box_poll_timer'):
                        self._music_box_poll_timer.stop()
                    self.stop_music_box()
            except Exception:
                self.stop_music_box()

    def stop_music_box(self):
        """Stop Music Box playback and rearm if still enabled."""
        self.music_box_active = False
        log_musicbox("Music Box stopped.")
        # Stop poll timer
        if hasattr(self, '_music_box_poll_timer') and self._music_box_poll_timer:
            self._music_box_poll_timer.stop()
            self._music_box_poll_timer = None
        # Stop MIDI thread — reset output FIRST so notes don't hang, then stop thread
        if self.music_box_midi_thread:
            try:
                # Send all-notes-off and controller reset before killing thread
                self.music_box_midi_thread.reset_midi_output()
                self.music_box_midi_thread.stop()
                # Give the thread a moment to close its port cleanly
                self.music_box_midi_thread.join(timeout=1.5)
            except:
                pass
            self.music_box_midi_thread = None
            # Brief pause so the MIDI port is fully released before the next song opens it
            QTimer.singleShot(300, self._rearm_music_box)
            return  # _rearm_music_box will handle the rest
        # Stop audio player
        if self.music_box_player:
            try:
                self.music_box_player.stop()
            except:
                pass
            self.music_box_player = None
        # Rearm immediately for audio (no port contention)
        self._rearm_music_box()

    def _rearm_music_box(self):
        if getattr(self, '_closing', False):
            return
        """Rearm the music box after a song finishes.

        After a song completes naturally, we play the next one after a short
        3-second breath, NOT after the full configured interval again.
        The full interval only applies to the very first trigger (idle → first song).
        """
        if not self.settings.get('music_box_enabled', False):
            return
        # Use a short 3-second gap between songs instead of the full interval.
        # We bypass apply_music_box_settings() to avoid resetting to the full countdown.
        self.music_box_timer.stop()
        self.music_box_timer.setInterval(3000)  # 3-second gap between songs
        self.music_box_timer.start()

    def _interrupt_music_box(self):
        """Stop Music Box because the user pressed a key, then rearm using the
        full configured interval (not the 3-second between-song gap).

        This is different from _rearm_music_box(), which is called when a song
        finishes naturally and only waits 3 seconds before the next one.
        Here we respect the user's intent: they pressed a key, so we wait the
        full idle-timeout they configured before trying again.
        """
        if not self.music_box_active:
            return

        log_musicbox("Music Box interrupted by user key-press.")

        # Temporarily override _rearm_music_box so that the stop_music_box()
        # call below does NOT schedule the normal 3-second gap.  We restore it
        # immediately after and schedule the full interval ourselves.
        _orig_rearm = self._rearm_music_box

        def _no_rearm():
            pass  # swallow the automatic rearm

        self._rearm_music_box = _no_rearm
        try:
            self.stop_music_box()
        finally:
            self._rearm_music_box = _orig_rearm

        # Now rearm with the full configured interval.
        if self.settings.get('music_box_enabled', False):
            interval_min = int(self.settings.get('music_box_interval', 5))
            interval_ms = interval_min * 60 * 1000
            self.music_box_timer.stop()
            self.music_box_timer.setInterval(interval_ms)
            self.music_box_timer.start()
            self.log_to_status(
                f"♪ Music Box paused — resumes in {interval_min} min."
            )
            log_musicbox(
                f"Music Box rearmed after user interrupt — next trigger in {interval_min} min."
            )



    def _retain_worker(self, worker):
        retained = []
        for old in getattr(self, '_retired_workers', []):
            try:
                if old.isRunning():
                    retained.append(old)
            except RuntimeError:
                pass
        if worker not in retained:
            retained.append(worker)
        self._retired_workers = retained

    def _begin_shutdown(self):
        if getattr(self, '_closing', False):
            return
        self._closing = True
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.shutdown()
        if hasattr(self, '_persist_queue'):
            self._persist_queue()
        self._keyboard_hold = None
        self.painter.skip_hold_remaining = 0
        self.setEnabled(False)
        self._ipc_running = False
        self._shutdown_workers = []
        self._shutdown_midi = []
        self._shutdown_players = []
        for timer in self.findChildren(QTimer):
            timer.stop()
        for name in ('timer', 'idle_cycle_timer', 'music_box_timer', '_music_box_poll_timer',
                     'score_animation_timer', 'mouse_controls_timer'):
            timer = getattr(self, name, None)
            if timer is not None:
                timer.stop()
        for host, name in ((self.painter, 'bg_timer'), (getattr(self, 'setup_screen', None), '_blink_timer')):
            timer = getattr(host, name, None)
            if timer is not None:
                timer.stop()
        controls = getattr(self, 'mouse_controls', None)
        if controls is not None:
            controls.panel.hide()
        workers = list(getattr(self, '_retired_workers', []))
        for name in ('video_thread', 'mtv_bgv_thread', 'camera_thread', 'search_worker',
                     'projector_search_worker', 'remote_thread', '_song_loader'):
            worker = getattr(self, name, None)
            if worker is not None and worker not in workers:
                workers.append(worker)
        for worker in workers:
            try:
                if hasattr(worker, 'request_stop'):
                    worker.request_stop()
                elif hasattr(worker, 'stop'):
                    worker.stop()
                else:
                    worker.requestInterruption()
                    worker.quit()
                if hasattr(worker, 'release'):
                    worker.release()
                self._shutdown_workers.append(worker)
            except RuntimeError:
                pass
        midi = list(getattr(self, '_retired_midi', []))
        midi.extend(getattr(self, '_midi_reapers', []))
        for name in ('player_thread', 'music_box_midi_thread'):
            worker = getattr(self, name, None)
            if worker is not None and worker not in midi:
                worker.stop()
                midi.append(worker)
        sfx = getattr(self, 'midi_sfx', None)
        if sfx is not None:
            worker = getattr(sfx, '_thread', None)
            if worker is not None and worker not in midi:
                midi.append(worker)
            watchers = getattr(sfx, '_watchers', [])
            if isinstance(watchers, list):
                midi.extend(watchers)
            sfx.stop()
        self._shutdown_midi = midi
        for name in ('intro_player', 'mp3_player', 'music_box_player', 'sound_bank', 'sfx_player'):
            player = getattr(self, name, None)
            if player is not None:
                player.stop()
                if hasattr(player, 'release'):
                    player.release()
                self._shutdown_players.append(player)
        self.save_config()
        self.save_rankings()

    def _shutdown_pending(self):
        from PyQt5 import sip
        from PyQt5.QtCore import QObject
        for worker in self._shutdown_workers:
            try:
                if worker.isRunning():
                    return True
            except RuntimeError:
                pass
        for worker in self._shutdown_midi:
            if worker.is_alive():
                return True
        players = list(getattr(self, '_shutdown_players', []))
        players.extend(self._shutdown_workers)
        for name in ('sound_bank', 'sfx_player', 'intro_player', 'mp3_player'):
            player = getattr(self, name, None)
            if player is not None and player not in players:
                players.append(player)
        for player in players:
            if isinstance(player, QObject) and sip.isdeleted(player):
                continue
            if getattr(player, 'release_pending', False) is True:
                native = getattr(player, 'player', None)
                if native is None:
                    native = getattr(player, '_player', None)
                if native is not None and sip.isdeleted(native):
                    player._released()
                else:
                    return True
        ipc = getattr(self, '_ipc_thread', None)
        return bool(ipc is not None and ipc.is_alive())

    def _finish_shutdown(self):
        if getattr(self, '_shutdown_complete', False):
            return
        # No MIDI thread or SFX watcher can access the synth after this point.
        from megaoke.media import bassmidi
        driver = getattr(bassmidi, 'bassmidi_driver', None)
        if driver is not None:
            driver.close_stream()
        directory = getattr(self, 'session_temp_dir', None)
        if directory and os.path.isdir(directory):
            shutil.rmtree(directory, ignore_errors=True)
        self._shutdown_complete = True

    def _poll_shutdown(self):
        if self._shutdown_pending():
            QTimer.singleShot(25, self._poll_shutdown)
            return
        self._finish_shutdown()
        self.close()

    def closeEvent(self, event):
        if getattr(self, '_shutdown_complete', False):
            event.accept()
            return
        event.ignore()
        self._begin_shutdown()
        QTimer.singleShot(0, self._poll_shutdown)

    def shutdown(self):
        self._begin_shutdown()
        for worker in self._shutdown_workers:
            try:
                worker.wait()
            except RuntimeError:
                pass
        for worker in self._shutdown_midi:
            if worker is not threading.current_thread():
                worker.join()
        ipc = getattr(self, '_ipc_thread', None)
        if ipc is not None and ipc is not threading.current_thread():
            ipc.join()
        # Deferred native deletion must finish before QApplication destruction.
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self._finish_shutdown()

    def build_ui(self):
        stack_layout = QStackedLayout()
        stack_layout.setStackingMode(QStackedLayout.StackAll)

        self.painter = VanbascoPainter()
        self.painter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.painter.setFocusPolicy(Qt.NoFocus)
        self.painter.song_action_requested.connect(self._on_touch_song_action)
        self.painter.search_row_selected.connect(self._on_search_row_selected)
        self.painter.clear_ranking_requested.connect(self._on_clear_ranking)
        # NOTE: setup_requested (gear icon) is wired to k_setup's SetupScreen
        # toggle inside install_setup_screen() (see k_setup.py). Do NOT also
        # connect it to on_open_settings here — that made the gear icon open
        # BOTH the SettingsDialog and the k_setup screen at the same time.
        self.painter.search_requested.connect(self._mouse_open_search)
        stack_layout.addWidget(self.painter)

        # Coin/credit counter — always visible, independent of the dev
        # toolbar (top_widget), so it still shows in fullscreen/kiosk mode.
        self.credit_counter_label = QLabel(self)
        self.credit_counter_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.credit_counter_label.setFocusPolicy(Qt.NoFocus)
        self.credit_counter_label.setAlignment(Qt.AlignCenter)
        self.credit_counter_label.setStyleSheet(
            "background: rgba(0,0,0,170);"
            "color: #FFD24C;"
            "border: 2px solid #FFD24C;"
            "border-radius: 8px;"
            "font-family: 'Courier New', monospace;"
            "font-weight: bold;"
            "font-size: 18px;"
            "padding: 4px 10px;"
        )
        self._update_credit_counter()
        self.credit_counter_label.adjustSize()
        self._reposition_credit_counter()
        self.credit_counter_label.raise_()
        self._build_ticket_picker()
        self._refresh_ticket_picker(force=True)

        # If the app is starting with no credits (fresh install / previous
        # session spent them all), the idle screen should say so immediately
        # instead of defaulting to "Select a Song" until the next event.
        if self.coin_mode_enabled() and not self.credits.has_credit():
            self._show_insert_code_idle()

        self.overlay_container = QWidget()
        self.overlay_container.setAttribute(Qt.WA_TranslucentBackground)
        self.overlay_container.setFocusPolicy(Qt.NoFocus)
        overlay_vbox = QVBoxLayout(self.overlay_container)
        overlay_vbox.setContentsMargins(0, 0, 0, 0)
        overlay_vbox.setSpacing(0)

        # Top Widget
        self.top_widget = QWidget()
        self.top_widget.setAttribute(Qt.WA_TranslucentBackground)
        self.top_widget.setFocusPolicy(Qt.NoFocus)
        toprow = QHBoxLayout(self.top_widget)
        toprow.setContentsMargins(8, 8, 8, 8)
        toprow.setSpacing(8)

        self.song_menu_btn = QPushButton("🔍 Search")
        self.song_menu_btn.clicked.connect(self.toggle_search)
        toprow.addWidget(self.song_menu_btn)

        self.addmidi_btn = QPushButton("🎹 Add MIDI")
        self.addmidi_btn.clicked.connect(self.on_add_midi)
        toprow.addWidget(self.addmidi_btn)

        toprow.addStretch()

        self.reserve_btn = QPushButton(
            self.style().standardIcon(QStyle.SP_DialogApplyButton), "Reserve")
        self.reserve_btn.clicked.connect(self.on_reserve_button_press)
        toprow.addWidget(self.reserve_btn)

        self.next_btn = QPushButton(self.style().standardIcon(QStyle.SP_MediaSkipForward),
                                    "Next")
        self.next_btn.clicked.connect(self._on_next_with_fadeout)
        toprow.addWidget(self.next_btn)

        self.play_btn = QPushButton(self.style().standardIcon(QStyle.SP_MediaPlay), "Play")
        self.play_btn.clicked.connect(self.on_play_pause)
        self.play_btn.setEnabled(False)
        toprow.addWidget(self.play_btn)

        self.stop_btn = QPushButton(self.style().standardIcon(QStyle.SP_MediaStop), "Stop")
        self.stop_btn.clicked.connect(self.trigger_stop)
        self.stop_btn.setEnabled(False)
        toprow.addWidget(self.stop_btn)

        self.transpose_down_btn = QPushButton("Key ↓")
        self.transpose_down_btn.clicked.connect(self.on_transpose_down)
        toprow.addWidget(self.transpose_down_btn)

        self.transpose_label = QLabel("Key: 0")
        self.transpose_label.setStyleSheet(
            "background: rgba(0,0,0,100); color: white; padding: 5px; border-radius: 3px; font-weight: bold;")
        self.transpose_label.setAlignment(Qt.AlignCenter)
        self.update_transpose_display()
        toprow.addWidget(self.transpose_label)

        self.transpose_up_btn = QPushButton("Key ↑")
        self.transpose_up_btn.clicked.connect(self.on_transpose_up)
        toprow.addWidget(self.transpose_up_btn)

        toprow.addStretch()

        self.settings_btn = QPushButton(
            self.style().standardIcon(QStyle.SP_FileDialogDetailedView), "Settings")
        self.settings_btn.clicked.connect(self._mouse_open_settings)
        toprow.addWidget(self.settings_btn)

        self.about_btn = QPushButton(
            self.style().standardIcon(QStyle.SP_MessageBoxInformation), "About")
        self.about_btn.setToolTip("About MegaOke")
        self.about_btn.clicked.connect(self._show_about_dialog)
        toprow.addWidget(self.about_btn)

        # self.activate_btn = QPushButton(self.style().standardIcon(QStyle.SP_DialogApplyButton), "Activate")
        # self.activate_btn.setToolTip("Activate License")
        # self.activate_btn.clicked.connect(self._show_activate_dialog)
        # toprow.addWidget(self.activate_btn)

        self.fullscreen_btn = QPushButton(
            self.style().standardIcon(QStyle.SP_TitleBarMaxButton), "Fullscreen")
        self.fullscreen_btn.setCheckable(True)
        self.fullscreen_btn.clicked.connect(self.toggle_fullscreen)
        toprow.addWidget(self.fullscreen_btn)

        # Style buttons
        btn_style = """
                QPushButton { background-color: #E1E1E1; color: black; border: 1px solid #ADADAD; padding: 5px; border-radius: 3px; }
                QPushButton:hover { background-color: #E5F1FB; border: 1px solid #0078D7; }
                QPushButton:pressed { background-color: #CCE4F7; border: 1px solid #005A9E; }
            """
        for btn in [self.song_menu_btn, self.reserve_btn, self.next_btn, self.play_btn,
                    self.stop_btn,
                    self.settings_btn, self.about_btn, self.fullscreen_btn,
                    # self.activate_btn,
                    self.transpose_down_btn, self.transpose_up_btn, self.addmidi_btn]:
            btn.setStyleSheet(btn_style)
            btn.setFocusPolicy(Qt.NoFocus)

        # Status Bar
        self.status_bar_widget = QWidget()
        self.status_bar_widget.setAttribute(Qt.WA_TranslucentBackground)
        self.status_bar_widget.setFocusPolicy(Qt.NoFocus)
        status_row = QHBoxLayout(self.status_bar_widget)
        status_row.setContentsMargins(4, 4, 4, 4)

        self.status_label = QLabel("Load MEGIDX and MEGMID files to start.")
        status_row.addWidget(self.status_label)

        self.playback_input_label = QLabel("")
        self.playback_input_label.setFont(QFont("Courier", 14, QFont.Bold))
        self.playback_input_label.setStyleSheet(
            "color: #ffff00; background: rgba(0,0,0,100); padding: 4px; border-radius: 4px; min-width: 100px;")
        self.playback_input_label.setAlignment(Qt.AlignCenter)
        self.playback_input_label.setVisible(False)
        status_row.addWidget(self.playback_input_label)

        self.debug_label = QLabel("")
        self.debug_label.setFont(QFont("Courier", 10))
        self.debug_label.setStyleSheet(
            "background: rgba(0,0,0,120); color: white; padding:4px; border-radius:4px;")
        status_row.addWidget(self.debug_label)
        status_row.addStretch()

        overlay_vbox.addWidget(self.top_widget)
        overlay_vbox.addStretch(1)
        overlay_vbox.addWidget(self.status_bar_widget)

        stack_layout.addWidget(self.overlay_container)
        self.setLayout(stack_layout)

        self.mouse_controls = PlaybackControls(self.overlay_container)
        self.painter.external_navigation = True
        self.mouse_controls.search_requested.connect(self._mouse_open_search)
        self.mouse_controls.settings_requested.connect(self._mouse_open_settings)
        self.mouse_controls.queue_opening.connect(self._mouse_open_queue)
        self.mouse_controls.pause_requested.connect(self.on_play_pause)
        self.mouse_controls.next_requested.connect(self._on_next_with_fadeout)
        self.mouse_controls.queue_reordered.connect(self._reorder_upcoming_songs)
        self.mouse_controls.remove_requested.connect(self._remove_upcoming_song)
        self.mouse_controls.position()
        self.mouse_controls.show()
        self.mouse_controls_timer = QTimer(self)
        self.mouse_controls_timer.timeout.connect(self._refresh_mouse_playback)
        self.mouse_controls_timer.start(200)

        # Forward mouse clicks from the overlay_container to the painter
        # when search is active (overlay_container sits on top in StackAll mode)
        self.overlay_container.installEventFilter(self)

    def eventFilter(self, obj, event):
        # ── Forward mouse clicks to painter during search / popup ────────────
        if obj is self.overlay_container and event.type() == QEvent.MouseButtonPress:
            if self.painter.search_active:
                # Convert the click position from overlay_container coords to painter coords
                pos = self.painter.mapFromGlobal(
                    self.overlay_container.mapToGlobal(event.pos()))
                self.painter.handle_search_click(float(pos.x()), float(pos.y()))
                return True  # consumed — don't propagate to overlay_container children
            if self.painter.ui_state == 'RANKING':
                pos = self.painter.mapFromGlobal(
                    self.overlay_container.mapToGlobal(event.pos()))
                self.painter.handle_ranking_click(float(pos.x()), float(pos.y()))
                return True
            if self.painter.ui_state == 'IDLE' and self.painter.idle_mode in ('SELECT',
                                                                              'NEW_SONGS'):
                pos = self.painter.mapFromGlobal(
                    self.overlay_container.mapToGlobal(event.pos()))
                if self.painter.handle_idle_select_click(float(pos.x()), float(pos.y())):
                    return True
            if self.painter.ui_state == 'PLAYING':
                pos = self.painter.mapFromGlobal(
                    self.overlay_container.mapToGlobal(event.pos()))
                if self.painter.handle_playing_click(float(pos.x()), float(pos.y())):
                    return True

        # ── Mouse wheel scroll in search list ────────────────────────────────
        if event.type() == QEvent.Wheel and self.painter.search_active:
            delta = event.angleDelta().y()
            if delta != 0:
                # Negative delta = scroll down (more results); positive = scroll up
                direction = -1 if delta > 0 else 1
                self.painter.handle_search_scroll(direction)
                return True

        # ── Touch scroll in search list ───────────────────────────────────────
        if event.type() == QEvent.TouchUpdate and self.painter.search_active:
            try:
                points = event.touchPoints()
                if points:
                    pt = points[0]
                    dy = pt.lastPos().y() - pt.pos().y()
                    if abs(dy) > 8:
                        direction = 1 if dy > 0 else -1
                        self.painter.handle_search_scroll(direction)
            except Exception:
                pass
            return True

        try:
            if event.type() == QEvent.KeyPress and (
                    event.key() == Qt.Key_F11
                    or self.event_matches_key_binding(event, "key_fullscreen")
            ):
                # Check if obj is valid before accessing properties
                if obj and (
                        obj is self or (isinstance(obj, QWidget) and obj.window() is self)):
                    self.fullscreen_btn.toggle()
                    self.toggle_fullscreen(self.fullscreen_btn.isChecked())
                    return True
        except RuntimeError:
            # Ignore errors accessing deleted objects during event checks
            pass

        try:
            return super().eventFilter(obj, event)
        except RuntimeError:
            # If the C++ object is already deleted, just return False (ignore event)
            return False

    def toggle_fullscreen(self, checked):
        if checked:
            self.showFullScreen()
            self.fullscreen_btn.setIcon(
                self.style().standardIcon(QStyle.SP_TitleBarMinButton))
            self.fullscreen_btn.setText("Windowed")
            self.top_widget.setVisible(False)
            self.status_bar_widget.setVisible(False)
        else:
            behavior = self.settings.get('startup_behavior', 'Maximized')
            if behavior == 'Windowed':
                self.showNormal()
            else:
                self.showMaximized()

            self.fullscreen_btn.setIcon(
                self.style().standardIcon(QStyle.SP_TitleBarMaxButton))
            self.fullscreen_btn.setText("Fullscreen")
            hide_buttons = self.settings.get('hide_top_buttons', False)
            self.top_widget.setVisible(not hide_buttons)
            self.status_bar_widget.setVisible(
                not self.settings.get('hide_status_bar', False))

    # ── Drag-and-Drop: drop a MIDI file to play it instantly ─────────────────
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            for url in urls:
                path = url.toLocalFile()
                if path.lower().endswith(('.mid', '.midi', '.kar')):
                    event.acceptProposedAction()
                    # Show a visual hint on the painter
                    if hasattr(self.painter, 'set_drag_hint'):
                        self.painter.set_drag_hint(True)
                    return
        event.ignore()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            urls = event.mimeData().urls()
            for url in urls:
                if url.toLocalFile().lower().endswith(('.mid', '.midi', '.kar')):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dragLeaveEvent(self, event):
        if hasattr(self.painter, 'set_drag_hint'):
            self.painter.set_drag_hint(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        if hasattr(self.painter, 'set_drag_hint'):
            self.painter.set_drag_hint(False)

        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                path = url.toLocalFile()
                if path.lower().endswith(('.mid', '.midi', '.kar')):
                    event.acceptProposedAction()
                    self._play_dropped_midi(path)
                    return
        event.ignore()

    def _play_dropped_midi(self, path: str):
        """Play a MIDI file dropped onto the window directly (no DB lookup)."""
        try:
            self.on_stop(reset_ui=True)

            def _do_play():
                try:
                    title = os.path.splitext(os.path.basename(path))[0]
                    self.log_to_status(f"Playing: {title}")

                    # Read raw bytes from disk
                    with open(path, 'rb') as f:
                        raw_bytes = f.read()

                    # Use the standard loader so lines, metadata, painter are all set up correctly
                    self._current_midi_bytes = raw_bytes
                    self.midi_path = None
                    self.current_song_code_playing = ""
                    self.current_song_duration_ms = 0

                    # Detect duration for mini-timer
                    if HAVE_MIDO:
                        try:
                            import io as _io
                            temp_mid = mido.MidiFile(file=_io.BytesIO(raw_bytes), clip=True)
                            self.current_song_duration_ms = temp_mid.length * 1000
                        except Exception:
                            pass

                    # Load MIDI — parses lyrics, builds Line objects, sets painter metadata
                    self.load_midi_bytes(raw_bytes, "ENGLISH")

                    # Inject title from filename if MIDI has no embedded title
                    if self.parsed:
                        meta = self.parsed.get('metadata', {})
                        if not meta.get('t'):
                            meta['t'] = title
                        self.painter.set_metadata(meta)

                    # Start video background
                    res_key = self.settings.get('video_resolution', '720p')
                    max_height = RESOLUTION_PRESETS.get(res_key, 720)
                    self.start_video_playback(
                        force_restart=self.bg_video_continuous_play,
                        max_height=max_height, show_overlay=False)

                    # Set painter playing state
                    self.painter.set_idle_state(False)
                    self.painter.randomize_song_color()
                    self.painter.set_media_icon_state("midi")
                    self.painter.set_paused(False)
                    self.is_paused = False
                    self.paused_offset_ms = 0.0

                    # Start MIDI thread via the standard path (uses _current_midi_bytes)
                    self.start_playback()

                    # Apply current transpose / tempo
                    if self.player_thread:
                        mute_states = self.settings.get('midi_mute_states', [False] * 32)
                        lock_states = self.settings.get('midi_lock_states', [False] * 32)
                        self.player_thread.update_safe_state(mute_states, lock_states)
                        self.player_thread.update_safe_transpose(self.current_transpose,
                                                                 send_notes_off=False)
                        self.player_thread.set_tempo_ratio(
                            1.0 + (self.current_tempo_idx * 0.05))
                        self.player_thread.set_melody_level(self.current_melody_level)

                    self.play_btn.setText("Pause")
                    self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
                    self.play_btn.setEnabled(True)
                    self.stop_btn.setEnabled(True)
                    self.timer.start()
                    self.update_queue_ui()
                    self.song_is_ending = False

                except Exception as e:
                    import traceback
                    self.log_to_status(f"Drop play error: {e}")
                    traceback.print_exc()

            QTimer.singleShot(300, _do_play)

        except Exception as e:
            self.log_to_status(f"Drop play error: {e}")

    def resizeEvent(self, event: QResizeEvent):
        if hasattr(self, 'mouse_controls'):
            self.mouse_controls.position()
        if self.fullscreen_btn:
            is_full = self.isFullScreen()
            if self.fullscreen_btn.isChecked() != is_full:
                self.fullscreen_btn.setChecked(is_full)
                self.toggle_fullscreen(is_full)
        if hasattr(self, 'credit_counter_label'):
            self._reposition_credit_counter()
        self._reposition_ticket_picker()
        super().resizeEvent(event)

    def _show_about_dialog(self):
        """Show the About MegaOke dialog."""
        from megaoke.ui.dialogs import AboutDialog
        dlg = AboutDialog(self)
        dlg.exec_()

    def _show_activate_dialog(self):
        """Show the License Activation dialog."""
        from megaoke.ui.dialogs import ActivationDialog
        dlg = ActivationDialog(self)
        dlg.exec_()

    def on_open_bassmidi_settings(self):
        """Open the BassMIDI / Soundfont settings dialog (Ctrl+F9)."""
        try:
            from megaoke.media.bassmidi import BassMidiSettingsDialog, bassmidi_driver
            dlg = BassMidiSettingsDialog(self, bassmidi_driver)
            dlg.exec_()
        except Exception as e:
            QMessageBox.warning(
                self, "Soundfont (BASSMIDI)",
                f"Could not open Soundfont (BASSMIDI) settings:\n{e}\n\n"
                "Make sure BASS.dll and BASSMIDI.dll are in the app folder."
            )

    def on_open_diagnostics(self):
        """Open the Diagnostic Mode dialog (Ctrl+Alt+D)."""
        try:
            from megaoke.services.diagnostics import DiagnosticDialog
            dlg = DiagnosticDialog(self)
            dlg.exec_()
        except Exception as e:
            QMessageBox.warning(self, "Diagnostics",
                                f"Could not open Diagnostics dialog:\n{e}")

    def show_shortcut_guide(self):
        from megaoke.ui.help_dialog import ShortcutGuideDialog
        existing = getattr(self, '_shortcut_guide', None)
        if existing is not None and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return existing
        dialog = ShortcutGuideDialog.show_guide(self, self.KEY_BINDING_ACTIONS, self.key_bindings)
        self._shortcut_guide = dialog
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.register(
                "help",
                is_open=lambda d=dialog: bool(d is not None and d.isVisible()),
                close_fn=lambda d=dialog: d.reject(),
                widget=dialog,
                auto_dismiss=True,
                close_on_transition=True,
                click_outside_dismiss=True,
            )
            self.overlay_manager.notify_opened("help", animated=True)
        def dismissed(_result):
            if hasattr(self, 'overlay_manager'):
                self.overlay_manager.unregister("help")
                self.overlay_manager.restore_main_focus()
            if not self.settings.get('welcome_guide_seen', False):
                self.settings['welcome_guide_seen'] = True
                self.save_config()
            if hasattr(self, 'maybe_prompt_for_database'):
                QTimer.singleShot(100, self.maybe_prompt_for_database)
        dialog.finished.connect(dismissed)
        return dialog

    def _maybe_show_welcome_guide(self):
        if self.isVisible() and not self.settings.get('welcome_guide_seen', False):
            self.show_shortcut_guide()

    def on_open_settings(self):
        old_midi_device = self.settings.get('midi_device', 'Default')
        old_remote_state = self.settings.get('enable_remote_server', False)

        self.settings['midi_transpose'] = self.current_transpose
        dialog = SettingsDialog(self, self.settings)
        self._active_settings_dialog = dialog
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.register(
                "settings_dialog",
                is_open=lambda d=dialog: bool(d is not None and d.isVisible()),
                close_fn=lambda d=dialog: d.reject(),
                widget=dialog,
                auto_dismiss=True,
                close_on_transition=True,
                click_outside_dismiss=True,
            )
            self.overlay_manager.notify_opened("settings_dialog", animated=True)

        accepted = (dialog.exec_() == QDialog.Accepted)
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.unregister("settings_dialog")
            self.overlay_manager.restore_main_focus()
        self._active_settings_dialog = None
        if accepted:
            new_settings = dialog.get_settings()
            for k, v in new_settings.items(): self.settings[k] = v

            self.current_transpose = int(self.settings.get('midi_transpose', 0))
            self.update_transpose_display()

            ns_path = self.settings.get('numbersound_path', '')
            self.sound_bank.release()
            self.sound_bank = SoundBank(ns_path)
            self.apply_settings()
            self.save_config()
            self.refresh_coin_mode_ui()
            self.try_auto_load_idx_folder()
            self.load_rankings()
            self.load_new_songs()
            self.scan_user_content()
            new_remote_state = self.settings.get('enable_remote_server', False)

            if old_remote_state != new_remote_state:
                if new_remote_state:
                    self.init_remote_server()
                else:
                    self.stop_remote_server()

            new_midi_device = self.settings.get('midi_device', 'Default')

            if old_midi_device != new_midi_device:
                if self.player_thread and self.player_thread.is_alive():
                    self.log_to_status(f"Switching MIDI Output to: {new_midi_device}...")
                    log_midi_device(
                        f"Device changed: '{old_midi_device}' → '{new_midi_device}' (live switch)")
                    threading.Thread(target=self.player_thread.switch_output_port,
                                     args=(new_midi_device,), daemon=True).start()

    BACKGROUND_SETTING_KEYS = (
        'bg_type', 'background_images', 'bg_slideshow', 'bg_slideshow_interval',
        'bg_display_mode', 'background_videos', 'bg_video_random',
        'background_video_folders', 'bg_video_continuous_play', 'video_resolution',
        'aspect_ratio', 'camera_device_index', 'camera_resolution',
        'enable_sexy_bgv', 'bgv_auto_switch_done', 'background_color',
    )

    def _apply_background_settings(self):
        import copy
        state = {k: copy.deepcopy(self.settings.get(k)) for k in self.BACKGROUND_SETTING_KEYS}
        if state == getattr(self, '_background_settings_snapshot', None):
            return
        # If BGV folders are configured but "Background Type" is still the inert
        # default, turn video on once and record it (see capabilities docstring).
        from megaoke.media.capabilities import should_auto_enable_video

        if should_auto_enable_video(
                self.settings.get('bg_type', 'Solid Color'),
                self.settings.get('background_video_folders'),
                self.settings.get('bgv_auto_switch_done', False),
                video_available()):
            self.settings['bg_type'] = 'Background Video (Mixed)'
            self.settings['bgv_auto_switch_done'] = True
            self.save_config()
            self.log_to_status(
                "Background Type was 'Solid Color'; switched to 'Background Video (Mixed)' "
                "because video folders are configured.")

        self.painter.bg_type = self.settings.get('bg_type', 'Solid Color')
        if self.painter.bg_type in ("Background Video (Mixed)",
                                    "Background Video (By Folders)") and not video_available():
            self.painter.bg_type = "Solid Color"
            # No decoder: keep the fallback black (a light background reads as
            # "the app is broken / white screen" on a TV).
            self.painter.background_color = QColor("#000000")
        if self.painter.bg_type == "Camera" and not HAVE_CV2:
            self.painter.bg_type = "Solid Color"
            self.painter.background_color = QColor("#000000")

        bg_paths = self.settings.get('background_images', []) or []
        bg_slideshow = bool(self.settings.get('bg_slideshow', False))
        bg_interval = int(self.settings.get('bg_slideshow_interval', 5))
        bg_display_mode = self.settings.get('bg_display_mode', 'Fill')
        self.painter.set_background_images(bg_paths, bg_slideshow, bg_interval,
                                           bg_display_mode)

        bg_video_paths = self.settings.get('background_videos', []) or []
        bg_video_random = bool(self.settings.get('bg_video_random', True))
        bg_video_folders = self.settings.get('background_video_folders', []) or []
        # Safety filter: hide folders whose names indicate adult/explicit
        # content (sexy, adult, macho, porn, bold) unless the user has
        # explicitly enabled "Sexy Background Video" in Settings.
        bg_video_folders = filter_adult_bg_folders(bg_video_folders, self.settings)
        self.painter.bg_video_folders = bg_video_folders
        if not hasattr(self.painter, 'bg_video_current_folder_index'):
            self.painter.bg_video_current_folder_index = 0

        # AUTO (Mixed) mode: merge individually-added files + all files from every
        # configured folder into one flat pool so random pick works across all clips.
        _video_exts = ('.mp4', '.mkv', '.avi', '.mov', '.mpg', '.vob', '.webm', '.plf',
                       '.mpeg')
        combined_paths = list(bg_video_paths)
        for folder in bg_video_folders:
            if folder and os.path.isdir(folder):
                try:
                    for f in os.listdir(folder):
                        if os.path.splitext(f)[1].lower() in _video_exts:
                            full = os.path.join(folder, f)
                            if full not in combined_paths:
                                combined_paths.append(full)
                except Exception:
                    pass
        self.painter.set_background_videos(combined_paths, bg_video_random, bg_display_mode)

        self.bg_video_continuous_play = bool(
            self.settings.get('bg_video_continuous_play', True))

        res_key = self.settings.get('video_resolution', '720p')
        max_height = RESOLUTION_PRESETS.get(res_key, 720)
        self.painter.aspect_ratio_mode = self.settings.get('aspect_ratio', '16:9')

        # Say it out loud when MV folders exist but the background type ignores
        # them (this is the "the MV won't load" case: nothing is ever started).
        from megaoke.media.capabilities import bgv_hint

        hint = bgv_hint(self.painter.bg_type,
                        self.settings.get('background_video_folders'))
        if hint:
            self.log_to_status(hint)

        self.start_video_playback(force_restart=True, max_height=max_height,
                                  show_overlay=False)

        # Start camera capture if Camera mode was saved in settings.
        # IMPORTANT: Do NOT stop+restart an already-running camera worker unless
        # the device or resolution actually changed.  Unconditionally restarting
        # tears down the live feed every time Settings is closed with OK, which
        # blacks out the Camera BGV and can crash the worker thread.
        if self.painter.bg_type == "Camera":
            new_device_idx = int(self.settings.get('camera_device_index', 0))
            new_res_label = self.settings.get('camera_resolution', 'Native')
            cam_already_running = (
                    self.camera_thread is not None
                    and self.camera_thread.isRunning()
            )
            cam_settings_changed = (
                    not cam_already_running
                    or self.camera_thread.device_index != new_device_idx
                    or getattr(self.camera_thread, '_res_label', None) != new_res_label
            )
            if cam_settings_changed:
                self.start_camera_background()
            # else: camera is already live with the same settings — leave it alone
        else:
            self.stop_camera_background()

        self._background_settings_snapshot = {
            k: copy.deepcopy(self.settings.get(k)) for k in self.BACKGROUND_SETTING_KEYS}

    def apply_settings(self):
        # Saved background-video folders can point at a path the operator has
        # since moved (C: -> E:, or into the karaoke data folder). Re-point what
        # we can before anything builds the BGV playlist from them.
        self._repair_bgv_folders()

        # Re-derive key bindings every time settings are applied, so a
        # rebind made in the Key Shortcuts dialog takes effect immediately
        # — no restart required.
        self.load_key_bindings()
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.set_auto_dismiss_seconds(
                self.settings.get('overlay_auto_dismiss_sec', 10)
            )

        # Dot-matrix marquee (Projector Remote) — Display > Marquee settings
        if getattr(self, 'remote_window', None):
            self.remote_window.apply_marquee_settings(self.settings)

        def qcol(v, default):
            if isinstance(v, QColor): return v
            try:
                return QColor(v) if v is not None else default
            except:
                return QColor(default)

        should_be_on_top = bool(self.settings.get('always_on_top', False))
        current_flags = self.windowFlags()
        is_on_top = bool(current_flags & Qt.WindowStaysOnTopHint)

        if should_be_on_top != is_on_top:
            was_visible = self.isVisible()
            if should_be_on_top:
                self.setWindowFlags(current_flags | Qt.WindowStaysOnTopHint)
            else:
                self.setWindowFlags(current_flags & ~Qt.WindowStaysOnTopHint)
            if was_visible:
                # setWindowFlags forces a hide/show cycle on Windows; disable
                # updates briefly so the re-show doesn't produce a visible flash.
                self.setUpdatesEnabled(False)
                self.show()
                self.setUpdatesEnabled(True)

        self.painter.h_align_mode = self.settings.get('h_align_mode', 'Center')
        self.painter.lyric_margin_left = int(self.settings.get('lyric_margin_left', 60))
        self.painter.lyric_margin_right = int(self.settings.get('lyric_margin_right', 60))
        v_align = self.settings.get('v_align', 'Bottom')
        if v_align == "Top": v_align = "Bottom"
        self.painter.v_align = v_align
        self.painter.line_gap = float(self.settings.get('line_gap', 30))
        self.painter.lyric_vertical_offset = int(
            self.settings.get('lyric_vertical_offset', -12))
        self.painter.base_color = qcol(self.settings.get('base_color'), QColor("#ffffff"))
        self.painter.highlight_color = qcol(self.settings.get('highlight_color'),
                                            QColor("#0000ff"))
        self.painter.background_color = qcol(
            self.settings.get('background_color', "#000000"), QColor("#000000"))
        self.painter.speaker_m_color = qcol(self.settings.get('speaker_m_color', "#42a5f5"),
                                            QColor("#42a5f5"))
        self.painter.speaker_w_color = qcol(self.settings.get('speaker_w_color', "#ef5350"),
                                            QColor("#ef5350"))
        self.painter.speaker_c_color = qcol(self.settings.get('speaker_c_color', "#66bb6a"),
                                            QColor("#66bb6a"))
        self.painter.speaker_hl_outline_mode = self.settings.get('speaker_hl_outline_mode',
                                                                 'white')
        self.painter.speaker_hl_outline_custom_color = qcol(
            self.settings.get('speaker_hl_outline_custom_color', "#ffffff"),
            QColor("#ffffff"))
        self.painter.outline_enabled = bool(self.settings.get('outline_enabled', True))
        self.painter.outline_thickness = int(self.settings.get('outline_thickness', 2))
        self.painter.outline_base_color = qcol(
            self.settings.get('outline_base_color', "#000000"), QColor("#000000"))
        self.painter.outline_highlight_color = qcol(
            self.settings.get('outline_highlight_color', "#ffffff"), QColor("#ffffff"))
        self.painter.set_romanization_settings(
            bool(self.settings.get('romanization_enabled', False)),
            int(self.settings.get('romanization_font_size_percent', 50)),
            self.settings.get('romanization_position', 'Top')
        )

        ruby_enabled = bool(self.settings.get('ruby_enabled', False))
        self.painter.set_ruby_enabled(ruby_enabled)

        self.painter.lyric_mode = self.settings.get('lyric_display_mode', 'Default')
        font_size = int(self.settings.get('font_size', 48))
        font_family = self.settings.get('font_family') or get_default_ui_font_family()
        font_style_str = self.settings.get('font_style', 'Bold')
        weight = QFont.Bold if "Bold" in font_style_str else QFont.Normal
        is_italic = "Italic" in font_style_str
        f = QFont(font_family, font_size, weight)
        f.setItalic(is_italic)
        self.painter.font = f

        self.painter.glow_enabled = bool(self.settings.get('glow_enabled', False))
        self.painter.glow_main_enabled = bool(self.settings.get('glow_main_enabled', True))
        self.painter.main_glow_color = qcol(self.settings.get('main_glow_color', "#ffffff"),
                                            QColor("#ffffff"))
        self.painter.glow_speaker_enabled = bool(
            self.settings.get('glow_speaker_enabled', True))
        self.painter.glow_strength = int(self.settings.get('glow_strength', 5))
        self.painter.font_smoothing_enabled = bool(
            self.settings.get('font_smoothing', True))

        cd_size_percent = int(self.settings.get('countdown_size_percent', 80))
        cd_size_ratio = cd_size_percent / 100.0
        cd_font_size = max(10, int(font_size * cd_size_ratio))
        self.painter.countdown_font = QFont(font_family, cd_font_size, QFont.Bold)
        cd_type = self.settings.get('countdown_type', 'Default (Color Text)')
        target_cd_height = float(self.settings.get('countdown_image_size_px', 60))
        if cd_type == 'Default (Color Text)':
            cd_metrics = QFontMetrics(self.painter.countdown_font)
            target_cd_height = float(cd_metrics.height())
        self.painter.set_countdown_settings(self.settings, target_cd_height)
        self.painter.countdown_4lines_placement = self.settings.get(
            'countdown_4lines_placement', 'Default')

        self.painter.metadata_title_color = qcol(
            self.settings.get('metadata_title_color', "#ffffff"), QColor("#ffffff"))
        self.painter.metadata_title_outline_color = qcol(
            self.settings.get('metadata_title_outline_color', "#000000"), QColor("#000000"))
        self.painter.metadata_title_outline_thickness = int(
            self.settings.get('metadata_title_outline_thickness', 3))
        self.painter.metadata_title_glow = bool(
            self.settings.get('metadata_title_glow', False))
        self.painter.metadata_title_glow_strength = int(
            self.settings.get('metadata_title_glow_strength', 5))
        self.painter.metadata_title_align = self.settings.get('metadata_title_align',
                                                              'Center')

        self.painter.metadata_singer_color = qcol(
            self.settings.get('metadata_singer_color', "#ffff00"), QColor("#ffff00"))
        self.painter.metadata_singer_outline_color = qcol(
            self.settings.get('metadata_singer_outline_color', "#000000"),
            QColor("#000000"))
        self.painter.metadata_singer_outline_thickness = int(
            self.settings.get('metadata_singer_outline_thickness', 2))
        self.painter.metadata_singer_glow = bool(
            self.settings.get('metadata_singer_glow', False))
        self.painter.metadata_singer_glow_strength = int(
            self.settings.get('metadata_singer_glow_strength', 5))
        self.painter.metadata_singer_align = self.settings.get('metadata_singer_align',
                                                               'Center')

        self.painter.show_metadata_info = bool(
            self.settings.get('show_metadata_info', True))
        self.painter.metadata_info_color = qcol(
            self.settings.get('metadata_info_color', "#ffffff"), QColor("#ffffff"))
        self.painter.metadata_info_outline_color = qcol(
            self.settings.get('metadata_info_outline_color', "#000000"), QColor("#000000"))
        self.painter.metadata_info_outline_thickness = int(
            self.settings.get('metadata_info_outline_thickness', 2))
        self.painter.metadata_info_glow = bool(
            self.settings.get('metadata_info_glow', False))
        self.painter.metadata_info_glow_strength = int(
            self.settings.get('metadata_info_glow_strength', 5))
        self.painter.metadata_info_align = self.settings.get('metadata_info_align',
                                                             'Bottom Center')

        self.painter.idle_glow_color = qcol(self.settings.get('idle_glow_color'),
                                            self.painter.idle_text_color)

        self.painter.set_idle_fonts_and_colors(self.settings)

        self._apply_background_settings()

        hide_status = bool(self.settings.get('hide_status_bar', False))
        if not self.isFullScreen():
            self.status_bar_widget.setVisible(not hide_status)

        self.current_transpose = int(self.settings.get('midi_transpose', 0))
        self.update_transpose_display()

        # Chord display settings
        self.painter.chord_display_enabled = bool(
            self.settings.get('chord_display_enabled', False))
        # Smart Chords: real-time auto-detected chords, used only as a fallback
        # for songs that have NO authored chord track in their MIDI. Songs that
        # DO have an authored chord track always show those exact names
        # regardless of this setting — see _update_chord_display().
        self.smart_chords_enabled = bool(
            self.settings.get('smart_chords_enabled', False))
        self.painter.chord_font_size = int(
            self.settings.get('chord_font_size', 36))
        # Clear stale chord when settings change, and reset the decay buffer
        self.painter.set_chord("")
        self._chord_detector.reset()
        self._chord_stable_name = ""
        self._chord_stable_count = 0

        self.apply_music_box_settings()

        if self.player_thread:
            # Update States (Supports 32 channels now)
            mute_states = self.settings.get('midi_mute_states', [False] * 32)
            lock_states = self.settings.get('midi_lock_states', [False] * 32)

            # Ensure safe length logic in audio.py handles list expansion
            self.player_thread.update_safe_state(mute_states, lock_states)
            for i in range(16):
                if mute_states[i] and not self.player_thread._safe_muted[i]:
                    self.player_thread.send_channel_notes_off(i)
            self.player_thread.update_safe_state(mute_states, lock_states)
            self.player_thread.update_safe_transpose(self.current_transpose,
                                                     send_notes_off=False)
            new_mel_ch = int(self.settings.get('melody_channel', 0))
            self.player_thread.melody_channel_idx = new_mel_ch
            self.player_thread.set_melody_level(self.current_melody_level)

        self.painter.score_container_scale = float(
            self.settings.get('score_container_size', 100)) / 100.0

        s_num_fam = self.settings.get('score_num_font_family', 'Arial')
        s_num_size = int(self.settings.get('score_num_size', 72))
        self.painter.score_num_font = QFont(s_num_fam, s_num_size, QFont.Bold)

        self.painter.score_num_color = qcol(self.settings.get('score_num_color', "#ffffff"),
                                            QColor("#ffffff"))
        self.painter.score_num_glow_enabled = bool(
            self.settings.get('score_num_glow_enabled', True))
        self.painter.score_num_glow_color = qcol(
            self.settings.get('score_num_glow_color', "#ffffff"), QColor("#ffffff"))
        self.painter.score_num_glow_strength = int(
            self.settings.get('score_num_glow_strength', 6))
        self.painter.score_num_outline_color = qcol(
            self.settings.get('score_num_outline_color', "#000000"), QColor("#000000"))
        self.painter.score_num_outline_thickness = int(
            self.settings.get('score_num_outline_thickness', 4))

        s_greet_fam = self.settings.get('score_greeting_font_family', 'Arial')
        s_greet_size = int(self.settings.get('score_greeting_size', 24))
        self.painter.score_greeting_font = QFont(s_greet_fam, s_greet_size)

        self.painter.score_greeting_color = qcol(
            self.settings.get('score_greeting_color', "#ffffff"), QColor("#ffffff"))
        self.painter.score_greeting_outline_color = qcol(
            self.settings.get('score_greeting_outline_color', "#0000ff"), QColor("#0000ff"))

        self.painter.score_greeting_glow_enabled = bool(
            self.settings.get('score_greeting_glow_enabled', False))
        self.painter.score_greeting_glow_color = qcol(
            self.settings.get('score_greeting_glow_color'), QColor("#ffffff"))

        self.painter.score_trophy_mode = self.settings.get('score_trophy_mode', 'Stars')
        self.painter.score_trophy_color = qcol(
            self.settings.get('score_trophy_color', "#ffd700"), QColor("#ffd700"))
        self.painter.score_trophy_size = int(self.settings.get('score_trophy_size', 32))

        self.painter.score_trophy_align = self.settings.get('score_trophy_align',
                                                            'Bottom of Score')

        self.painter.score_bg_mode = self.settings.get('score_bg_mode', 'Default')

        self.painter.score_trophy_image_path = self.settings.get('score_trophy_image_path',
                                                                 '')
        if self.painter.score_trophy_image_path and os.path.exists(
                self.painter.score_trophy_image_path):
            self.painter.score_trophy_pixmap = QPixmap(self.painter.score_trophy_image_path)
        else:
            self.painter.score_trophy_pixmap = None

        self.painter.score_bg_image_path = self.settings.get('score_bg_image_path', '')
        if self.painter.score_bg_image_path and os.path.exists(
                self.painter.score_bg_image_path):
            self.painter.score_bg_pixmap = QPixmap(self.painter.score_bg_image_path)
        else:
            self.painter.score_bg_pixmap = None
        self.painter.set_show_smart_link(bool(self.settings.get('show_smart_link', True)))
        self.painter.show_4lines_arrow = bool(self.settings.get('show_4lines_arrow', True))
        self.painter.show_media_icon = bool(self.settings.get('show_media_icon', True))

        # Pre-cache the interlude image so draw_interlude never hits disk during playback
        interlude_img_path = self.settings.get('interlude_image_path', '')
        if hasattr(self.painter, 'preload_interlude_image'):
            self.painter.preload_interlude_image(interlude_img_path, self.size())

        # ── New Song Screen settings ──────────────────────────────────────────
        self.painter.newsong_title_color = qcol(
            self.settings.get('newsong_title_color', '#00bcd4'), QColor('#00bcd4'))
        self.painter.newsong_code_color = qcol(
            self.settings.get('newsong_code_color', '#f5a623'), QColor('#f5a623'))
        self.painter.newsong_name_color = qcol(
            self.settings.get('newsong_name_color', '#ffffff'), QColor('#ffffff'))
        self.painter.newsong_artist_color = qcol(
            self.settings.get('newsong_artist_color', '#aaaaaa'), QColor('#aaaaaa'))
        self.painter.newsong_panel_color = qcol(
            self.settings.get('newsong_panel_color', '#1a1a2e'), QColor('#1a1a2e'))
        self.painter.newsong_row_hl_color = qcol(
            self.settings.get('newsong_row_highlight_color', '#16213e'), QColor('#16213e'))
        self.painter.newsong_font_size = int(self.settings.get('newsong_font_size', 20))
        self.painter.newsong_header_font_size = int(
            self.settings.get('newsong_header_font_size', 28))
        self.painter.newsong_corner_radius = int(
            self.settings.get('newsong_corner_radius', 12))
        self.painter.newsong_panel_opacity = int(
            self.settings.get('newsong_panel_opacity', 88))
        self.painter.newsong_songs_per_page = int(
            self.settings.get('newsong_songs_per_page', 10))
        self.painter.newsong_row_animation = self.settings.get('newsong_row_animation',
                                                               'Fade In')
        self.painter.newsong_anim_delay_ms = int(
            self.settings.get('newsong_anim_delay_ms', 80))
        self.painter.newsong_anim_duration_ms = int(
            self.settings.get('newsong_anim_duration_ms', 320))
        self.painter.newsong_flicker_count = int(
            self.settings.get('newsong_flicker_count', 4))

        # ── Ranking Overlay settings ──────────────────────────────────────────
        self.painter.ranking_title_color = qcol(
            self.settings.get('ranking_title_color', '#ffd700'), QColor('#ffd700'))
        self.painter.ranking_name_color = qcol(
            self.settings.get('ranking_name_color', '#ffffff'), QColor('#ffffff'))
        self.painter.ranking_score_color = qcol(
            self.settings.get('ranking_score_color', '#00e5ff'), QColor('#00e5ff'))
        self.painter.ranking_panel_color = qcol(
            self.settings.get('ranking_panel_color', '#1a1a2e'), QColor('#1a1a2e'))
        self.painter.ranking_font_size = int(self.settings.get('ranking_font_size', 22))
        self.painter.ranking_panel_opacity = int(
            self.settings.get('ranking_panel_opacity', 88))

        # ── Score Mode (New / Lotto / Mega) settings ─────────────────────────
        _scoring_module.apply_score_settings(self.painter, self.settings)

        log_settings(
            f"Settings applied — MIDI: {self.settings.get('midi_device', 'Default')} | "
            f"Font: {self.settings.get('font_family', '?')} {self.settings.get('font_size', '?')}px | "
            f"BGType: {self.settings.get('bg_type', '?')} | "
            f"Score: {self.settings.get('score_mode', '?')} | "
            f"Vol: {self.current_master_vol}"
        )

    def log_to_status(self, message: str):
        # safe_print: voucher messages contain "₱10/₱15", which a legacy Windows
        # console codepage cannot encode. A plain print() raised after the credit
        # had already been saved, leaving the screen un-updated + a crash dialog.
        safe_print(message)
        self.status_label.setText(message)
        QApplication.processEvents()
        app_logger.log(message)  # ← forward to global logger

    def _find_song_index_path(self, folder_path):
        """Return the database file this app should edit/load for a song folder."""
        from megaoke.db.locate import find_index_file

        return find_index_file(folder_path)

    def maybe_prompt_for_database(self):
        if getattr(self, '_closing', False):
            return
        """First-run only: offer to locate or import a database.

        Called from _main_inner *after* the window is shown, and deliberately
        non-blocking: an earlier version ran a modal exec_() from a timer that
        fired during splash.finish(), i.e. before showMaximized(), which left the
        dialog parented to a hidden window and the app apparently frozen.
        """
        if getattr(self, '_db_prompt_shown', False) or self.song_database:
            return
        if QApplication.activeModalWidget() is not None:
            return
        self._db_prompt_shown = True

        from megaoke.ui.database_prompt import open_non_modal

        current = self.settings.get('idx_folder_path', '')
        if not current:
            reason = "No song folder has been chosen yet."
        elif not os.path.isdir(current):
            reason = f"The saved folder is gone:\n{current}"
        else:
            from megaoke.db.locate import inspect_database_folder

            info = inspect_database_folder(current)
            reason = ("That folder has no megidx.idx / megmid yet."
                      if info.needs_import else "The database could not be loaded.")

        self.log_to_status(f"No song database loaded - {reason}")
        self._db_prompt = open_non_modal(
            self, current, self._on_database_prompt_closed, reason,
        )

    def _on_database_prompt_closed(self, action):
        """Handle the operator's choice from the first-run database prompt."""
        from megaoke.db.locate import inspect_database_folder
        from megaoke.ui.database_prompt import ACTION_BROWSE, ACTION_IMPORT, ACTION_SKIP

        if action == ACTION_SKIP:
            self.log_to_status(
                "No song database loaded. Press F10 to import songs, or F9 to set the folder.")
            return

        current = self.settings.get('idx_folder_path', '')
        folder = current if os.path.isdir(current) else ""
        if action == ACTION_BROWSE or not folder:
            # Start the picker near the last known location when possible (sites
            # often move the database to another drive, leaving a stale path).
            start_dir = folder
            if not start_dir and current:
                parent = os.path.dirname(os.path.normpath(current))
                if os.path.isdir(parent):
                    start_dir = parent
            folder = QFileDialog.getExistingDirectory(
                self, "Select the folder that contains megidx.idx and megmid", start_dir)
            if not folder:
                self.log_to_status("No folder selected - song database still not set.")
                return

        info = inspect_database_folder(folder)
        self.settings['idx_folder_path'] = folder
        self.save_config()
        self.log_to_status(f"Song database folder set to: {folder} ({info.describe()})")

        if action == ACTION_IMPORT:
            # Operator asked to import; on_add_midi() creates the index if missing.
            self.on_add_midi()
            return

        if info.is_usable:
            self.try_auto_load_idx_folder()
            return

        # Nothing to load yet: create the index by importing MIDI files first.
        reply = QMessageBox.question(
            self, "No database in this folder",
            f"No song index was found in:\n{folder}\n\n"
            "Create one now and import your MIDI files?\n\n"
            "(Or copy an existing megidx.idx + megmid into this folder, then "
            "reopen this dialog.)",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.Yes)
        if reply == QMessageBox.Yes:
            self.on_add_midi()

    def _refuse_if_encrypted_db(self, mega, idx_path=None):
        """Encrypted (.mgd) databases are read-only for now, for safety.
        Call this right after loading a MegidxFile for an add/edit/delete
        flow; returns True (and shows a warning) if the action must be
        blocked, False if it's safe to proceed."""
        is_enc = getattr(mega, 'is_encrypted', False) or is_mgd_path(idx_path)
        if is_enc:
            QMessageBox.warning(
                self, "Encrypted Database",
                "This song database is encrypted (.mgd).\n\n"
                "Adding, editing, and deleting songs is disabled for encrypted "
                "databases for safety, for now. You can still browse and play "
                "songs normally."
            )
            return True
        return False

    def _save_megidx_safely(self, mega, idx_path):
        temp_idx = idx_path + ".tmp"
        if os.path.exists(temp_idx):
            os.remove(temp_idx)
        mega.save(temp_idx)
        os.replace(temp_idx, idx_path)

    def try_auto_load_idx_folder(self):
        folder_path = self.settings.get('idx_folder_path', '')
        if not folder_path or not os.path.isdir(folder_path):
            self.log_to_status("No valid IDX folder set in settings.")
            return

        idx_path = self._find_song_index_path(folder_path)
        mid_path = ""
        vol_map = {}

        self.log_to_status(f"Scanning folder: {folder_path}...")
        try:
            files = os.listdir(folder_path)
            for f in files:
                lower_f = f.lower()
                full_path = os.path.join(folder_path, f)

                if lower_f.startswith('megidx') or lower_f.endswith(
                        '.idx') or lower_f.startswith('songindex') or lower_f.endswith(
                        '.mgd'):
                    pass

                # --- FIX: Smarter MIDI file detection ---
                elif lower_f.startswith('megmid') or lower_f.endswith(
                        '.dat') or lower_f.startswith('songdata'):
                    # If we haven't found a midi file yet, take this one
                    if not mid_path:
                        mid_path = full_path
                    else:
                        # If we already have a file, but this new one is 'megmid',
                        # PREFER 'megmid' over 'songdata.dat' to fix legacy conflicts.
                        if 'megmid' in lower_f and 'megmid' not in os.path.basename(
                                mid_path).lower():
                            mid_path = full_path
                # ----------------------------------------

                elif lower_f.startswith('megvol') or lower_f.startswith('songmp3'):
                    # (MP3 volume logic remains the same)
                    if lower_f.startswith('megvol'):
                        suffix = lower_f.replace('megvol', '', 1)
                    else:
                        suffix = lower_f.replace('songmp3', '', 1)

                    if '.' in suffix:
                        suffix = suffix.split('.')[0]

                    if suffix == '':
                        vol_map[0] = full_path
                    elif suffix.isdigit():
                        vol_map[int(suffix)] = full_path

            if idx_path:
                self.log_to_status(
                    f"Loading Song Song Index: {os.path.basename(idx_path)}...")
                with open(idx_path, 'rb') as f:
                    buffer = f.read()

                self.db_is_encrypted = is_mgd_path(idx_path)
                if self.db_is_encrypted:
                    try:
                        buffer = decrypt_mgd_payload(buffer)
                        self.log_to_status(
                            "Encrypted database (.mgd) decrypted. Adding/editing songs is disabled for this database.")
                    except CryptoError as e:
                        self.log_to_status(f"Failed to decrypt encrypted database: {e}")
                        self.song_database = []
                        self.language_map = {}
                        return

                db_result = load_and_parse_megidx(buffer, self.log_to_status)
                self.song_database = db_result.get("songs", [])
                self.language_map = db_result.get("languages", {})
                self.log_to_status(f"Index Loaded: {len(self.song_database)} songs.")
                self.initialize_search_engine()
            else:
                self.db_is_encrypted = False
                self.log_to_status("No Song Index file found in folder.")

            if mid_path:
                self.log_to_status(
                    f"Loading MIDI pack: {os.path.basename(mid_path)}...")

                if hasattr(self, 'megmid_handle') and self.megmid_handle:
                    self.megmid_handle.close()
                self.megmid_handle = open(mid_path, 'rb')
                self.megmid_buffer = True  # Just a flag to say it exists
            else:
                self.log_to_status("No midi pack binary file found in folder.")

            if vol_map:
                max_index = max(vol_map.keys())
                self.megvol_files = [None] * (max_index + 1)
                found_count = 0
                for idx, path in vol_map.items():
                    self.megvol_files[idx] = path
                    found_count += 1
                self.log_to_status(
                    f"Loaded {found_count} MP3 pack files (Max Index: {max_index}).")
            else:
                self.megvol_files = []
                self.log_to_status("No MP3 pack files found (MP3s might not play).")

            self.load_new_songs()
            self.scan_user_content()
            self.check_files_loaded()
        except Exception as e:
            self.log_to_status(f"Auto-load failed: {e}")
            import traceback
            traceback.print_exc()

    def on_load_megidx(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Song Index File", "",
                                              "Song index files (*.megidx *megidx *.idx *.mgd);;Encrypted database (*.mgd);;All files (*.*)")
        if not path: return
        self.on_stop()
        try:
            with open(path, 'rb') as f:
                buffer = f.read()

            self.db_is_encrypted = is_mgd_path(path)
            if self.db_is_encrypted:
                try:
                    buffer = decrypt_mgd_payload(buffer)
                except CryptoError as e:
                    QMessageBox.critical(self, "Decryption Failed",
                                         f"Could not open encrypted database:\n{e}")
                    self.log_to_status(f"Encrypted database decrypt failed: {e}")
                    return
                self.log_to_status(
                    "Encrypted database (.mgd) decrypted. Adding/editing songs is disabled for this database.")

            db_result = load_and_parse_megidx(buffer, self.log_to_status)
            self.song_database = db_result.get("songs", [])
            self.language_map = db_result.get("languages", {})
            self.log_to_status(
                f"Song index loaded. {len(self.song_database)} songs found.")
            self.initialize_search_engine()
            self.check_files_loaded()
        except Exception as e:
            self.log_to_status(f"Song index Parse Error: {e}")

    def check_files_loaded(self):
        has_songs = bool(self.song_database)
        has_midi = bool(self.megmid_buffer)
        has_vols = bool(self.megvol_files)

        # --- REMOTE UPGRADE: SYNC RAM DB ---
        # Forces the remote server to grab the newest database reference
        if self.remote_thread:
            self.remote_thread.worker.set_song_database(self.song_database)
        # -----------------------------------

        if has_songs and (has_midi or has_vols):
            self.log_to_status("Ready. Enter a song code.")
            self.play_btn.setEnabled(True)
        elif has_songs:
            self.log_to_status("MEGIDX loaded. Now load MEGMID or MEGVOL files.")
        elif has_midi or has_vols:
            self.log_to_status("MEGMID/MEGVOL loaded. Now load MEGIDX.")
        else:
            self.log_to_status("Load MEGIDX and MEGMID/MEGVOL files to start.")

        if has_songs and not self.song_queue.is_empty():
            self.update_queue_ui()

    def on_open_song_menu(self):
        if not self.song_database:
            self.log_to_status("Song database empty. Load MEGIDX first.")
            return

        if self.search_active:
            self.toggle_search()

        # 1. Store as self.song_menu_dialog to prevent garbage collection
        # 2. Check if it already exists so we don't open multiple copies
        if hasattr(self, 'song_menu_dialog') and self.song_menu_dialog.isVisible():
            self.song_menu_dialog.raise_()
            self.song_menu_dialog.activateWindow()
            return

        # Use 'self' as parent instead of 'None' to keep it linked to the main window
        self.song_menu_dialog = SongMenuDialog(self.song_database, self.language_map,
                                               parent=self)
        self.song_menu_dialog.main_window = self
        self.song_menu_dialog.set_font(self.song_menu_font)

        # ⭐ Force dialog to keep its large size
        self.song_menu_dialog.setMinimumSize(1000, 650)
        self.song_menu_dialog.resize(1000, 650)

        if self.is_projector_mode:
            screens = QApplication.screens()
            primary_screen = screens[0] if screens else QApplication.primaryScreen()

            if primary_screen:
                geo = primary_screen.availableGeometry()
                dlg_w = self.song_menu_dialog.width()
                dlg_h = self.song_menu_dialog.height()

                x = geo.x() + (geo.width() - dlg_w) // 2
                y = geo.y() + (geo.height() - dlg_h) // 2
                self.song_menu_dialog.move(x, y)

                # CHANGE: Use NonModal instead of ApplicationModal
                self.song_menu_dialog.setWindowModality(Qt.NonModal)
                self.song_menu_dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        else:
            # Ensure it is NonModal even in normal mode
            self.song_menu_dialog.setWindowModality(Qt.NonModal)

        # CHANGE: Use .show() instead of .exec_()
        self.song_menu_dialog.show()

    def on_add_midi(self):
        # LICENSE CHECK
        status, _ = LicenseManager.check_license_status()
        if status not in ['VALID', 'TRIAL']:
            QMessageBox.warning(self, "Limited Mode",
                                "Adding new songs is disabled in Limited Mode.\nPlease activate your license to unlock this feature.")
            return
        """
        Handler for F10: Add MIDI to Database
        Restores ability to create a new database if one doesn't exist.
        """
        folder_path = self.settings.get('idx_folder_path', '')
        if not folder_path or not os.path.isdir(folder_path):
            QMessageBox.critical(self, "Error",
                                 "IDX folder path not set or invalid.\nPlease set it in Settings (F9).")
            return

        idx_path = self._find_song_index_path(folder_path)
        idx_files = [idx_path] if idx_path else []
        mega = None

        if idx_path and self._refuse_if_encrypted_db(None, idx_path):
            return

        # --- RESTORED LOGIC: Create Database if missing ---
        if not idx_files:
            reply = QMessageBox.question(self, "No Database Found",
                                         "No .idx file found in the selected folder.\nDo you want to create a NEW database here?",
                                         QMessageBox.Yes | QMessageBox.No)
            if reply == QMessageBox.Yes:
                # Create Name
                new_name, ok = QInputDialog.getText(self, "New Database",
                                                    "Enter database name (e.g. Songlist):",
                                                    text="Songlist")
                if ok and new_name:
                    if not new_name.lower().endswith(".idx"):
                        new_name += ".idx"
                    idx_path = os.path.join(folder_path, new_name)

                    # Initialize Empty DB
                    mega = MegidxFile()
                    mega.initialize_defaults()
                    try:
                        # Save initial file
                        mega.save(idx_path)
                        self.log_to_status(f"Created new database: {new_name}")
                        # Important: Update idx_files list so logic proceeds
                        idx_files = [idx_path]
                    except Exception as e:
                        QMessageBox.critical(self, "Error",
                                             f"Failed to create database:\n{e}")
                        return
                else:
                    return  # User cancelled name input
            else:
                return  # User cancelled creation
        # --------------------------------------------------

        # Load the database (either existing or just created)
        if not mega:
            idx_path = idx_files[0]
            mega = MegidxFile()
            try:
                mega.load(idx_path)
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to load database:\n{e}")
                return

        if self._refuse_if_encrypted_db(mega, idx_path):
            return

        # 1. Open Add Song Dialog
        dialog = AddSongDialog(mega, self)
        if dialog.exec_() != QDialog.Accepted or not dialog.result: return

        data = dialog.result

        # 2. Check if user selected "Batch Import..." inside the dialog
        if data.get('mode') == 'batch' and 'items' not in data:
            # Open the actual Batch Import Dialog now
            batch_dialog = BatchImportDialog(mega, self)
            if batch_dialog.exec_() != QDialog.Accepted or not batch_dialog.result:
                return  # User cancelled batch import

            # Update 'data' with the result from BatchImportDialog
            data = batch_dialog.result

        # 3. Process the data
        self._process_import_logic(mega, idx_path, folder_path, data)

    def _process_import_logic(self, mega, idx_path, folder_path, data):
        # 1. Permission Check
        if not os.access(folder_path, os.W_OK):
            QMessageBox.critical(self, "Permission Error",
                                 f"Cannot write to folder:\n{folder_path}\n\nPlease run the app as Administrator or move your song folder to Documents.")
            return

        # 1. Gather all candidates
        all_mid_candidates = sorted(glob.glob(os.path.join(folder_path, "megmid*")) +
                                    glob.glob(os.path.join(folder_path, "songdata*")) +
                                    glob.glob(os.path.join(folder_path, "*.dat")))

        # 2. Prefer 'megmid' if present, otherwise fallback to whatever exists
        megmid_only = [f for f in all_mid_candidates if
                       "megmid" in os.path.basename(f).lower()]

        if megmid_only:
            mid_files = megmid_only
        else:
            # Remove duplicates and use whatever is there (e.g. songdata.dat)
            mid_files = sorted(list(set(all_mid_candidates)))

        vol_files = sorted(glob.glob(os.path.join(folder_path, "megvol*")))

        importer = MegDataImporter(mid_files, vol_files, folder_path)

        items_to_process = []
        # Normalize Input Data
        if data['mode'] == 'single':
            items_to_process.append({
                'code': data['code'], 'title': data['title'], 'singer': data['artist'],
                'midi_path': data['midi_path'], 'mp3_path': data.get('mp3_path'),
                'type': data['type']
            })
            lang_name = data['lang']
            style_name = data['style']
        else:  # Batch
            items_to_process = data['items']
            lang_name = data['lang']
            style_name = data['style']
            batch_type = data['type']
            for it in items_to_process: it['type'] = batch_type

        # Resolve IDs
        lang_obj = next(
            (l for l in mega.languages if l.name.lower() == lang_name.lower()), None)

        if lang_obj:
            # Language exists (e.g., English), use its ID
            lang_id = mega.languages.index(lang_obj)
        else:
            # Language does not exist (e.g., Bisaya), create it!
            new_lang = SongLanguage()  # This class comes from parsers.py
            new_lang.name = lang_name  # Set name (e.g., "Bisaya")

            # Append to database
            mega.languages.append(new_lang)

            # The ID is the index of the newly added item
            lang_id = len(mega.languages) - 1

            self.log_to_status(f"Created new Language category: {lang_name}")

        style_obj = next((s for s in mega.styles if s.name == style_name), None)
        style_id = style_obj.code if style_obj else 1
        enc = get_encoding_for_language(lang_name)

        # Setup Progress
        progress = QProgressDialog("Importing Songs...", "Cancel", 0,
                                   len(items_to_process), self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        progress.show()

        QApplication.processEvents()

        success_count = 0

        try:
            for i, item in enumerate(items_to_process):
                progress.setValue(i)
                if progress.wasCanceled(): break

                try:
                    # 1. Import MIDI Data
                    if not os.path.exists(item['midi_path']):
                        print(f"Skipping {item['title']}: MIDI file not found.")
                        continue

                    midi_pos, midi_size, created_mid = importer.import_midi(
                        item['midi_path'])

                    if created_mid:
                        # Refresh list immediately if a new volume was created
                        mid_files = sorted(
                            glob.glob(os.path.join(folder_path, "megmid*")) + glob.glob(
                                os.path.join(folder_path, "songdata*")))
                        importer.megmid_files = mid_files

                    # 2. Import MP3 Data
                    mp3_pos, mp3_size, mp3_vol = 0, 0, 0
                    is_mp3 = (item['type'] == 'MP3')

                    if is_mp3 and item['mp3_path'] and os.path.exists(item['mp3_path']):
                        mp3_pos, mp3_size, created_vol, mp3_vol = importer.import_mp3(
                            item['mp3_path'])
                        if created_vol:
                            vol_files = sorted(
                                glob.glob(os.path.join(folder_path, "megvol*")))
                            importer.megvol_files = vol_files

                    # 3. Create Song Object
                    song = Song()
                    song.code = int(item['code'])
                    song.set_encoding_from_lang(lang_name)
                    song.name = item['title']
                    song.lang_id = lang_id
                    song.style = style_id

                    # File Pointers
                    song.midi_pos = midi_pos
                    song.midi_size = midi_size
                    if is_mp3:
                        song.lang_type = 2  # MP3
                        song.mp3_pos = mp3_pos
                        song.mp3_size = mp3_size
                        song.mp3_vol = mp3_vol
                    else:
                        song.lang_type = 1  # MIDI

                    # Singer Handling
                    artist = item['singer']
                    singer = next(
                        (s for s in mega.singers if s.name.lower() == artist.lower()),
                        None)
                    if not singer:
                        singer = SingerName()
                        singer.preferred_encoding = enc
                        singer.name = artist
                        mega.singers.append(singer)
                    song.singer_idx = mega.singers.index(singer)

                    # Add to DB
                    mega.songs.append(song)
                    success_count += 1

                except Exception as e:
                    print(f"Error importing {item.get('title')}: {e}")

            try:
                self._save_megidx_safely(mega, idx_path)
            except Exception as e:
                QMessageBox.critical(self, "Save Error",
                                     f"Failed to save database index:\n{e}")
                return

            # --- UPDATE newsong.lst ---
            # Single add → append new entries to existing list.
            # Batch import → replace the entire list with the new batch.
            is_batch = (data['mode'] == 'batch')
            self._save_newsong_lst(items_to_process, replace=is_batch)

            self.try_auto_load_idx_folder()
            QMessageBox.information(self, "Import Complete",
                                    f"Successfully registered {success_count} songs.")

        except Exception as global_e:
            QMessageBox.critical(self, "Critical Error",
                                 f"Import process failed:\n{global_e}")
        finally:
            progress.close()

    def _save_newsong_lst(self, items, replace=False):
        """
        Write imported songs to newsong.lst.

        replace=False (single add)  → read existing entries, prepend the new
                                       one(s), then write back.  Keeps the
                                       previously added songs intact.
        replace=True  (batch import) → overwrite the file with only the batch
                                        entries so the list reflects exactly
                                        what was just imported.

        Each line is written as:  CODE|TITLE|ARTIST
        """
        path = self._get_newsongs_path()
        try:
            new_lines = []
            for item in items:
                code = str(item.get('code', '')).zfill(6)
                title = str(item.get('title', item.get('name', 'Unknown')))
                artist = str(item.get('singer', item.get('artist', 'Unknown')))
                new_lines.append(f"{code}|{title}|{artist}\n")

            if replace:
                # Batch import: replace the whole file
                with open(path, 'w', encoding='utf-8') as f:
                    f.writelines(new_lines)
            else:
                # Single add: prepend to whatever is already there
                existing_lines = []
                if os.path.exists(path):
                    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                        existing_lines = f.readlines()
                with open(path, 'w', encoding='utf-8') as f:
                    f.writelines(new_lines + existing_lines)

            self.load_new_songs()
        except Exception as e:
            print(f"[newsong.lst] Failed to save: {e}")

    def on_edit_song(self, code_str):
        # LICENSE CHECK
        status, _ = LicenseManager.check_license_status()
        if status not in ['VALID', 'TRIAL']:
            QMessageBox.warning(self, "Limited Mode",
                                "Editing songs is disabled in Limited Mode.\nPlease activate your license to unlock this feature.")
            return
        # 1. Load Database
        folder_path = self.settings.get('idx_folder_path', '')
        idx_path = self._find_song_index_path(folder_path)
        if not idx_path:
            QMessageBox.warning(self, "Database Not Found",
                                "No song database file was found in the selected IDX folder.")
            return
        mega = MegidxFile()
        try:
            mega.load(idx_path)
        except Exception as e:
            QMessageBox.critical(self, "Load Error", f"Failed to load database:\n{e}")
            return

        if self._refuse_if_encrypted_db(mega, idx_path):
            return

        # 2. Find Song Index
        code = int(code_str)
        song_idx = next((i for i, s in enumerate(mega.songs) if s.code == code), -1)
        if song_idx == -1:
            QMessageBox.warning(self, "Song Not Found",
                                f"Song code {code_str} was not found in the active database.")
            return

        # 3. Show Dialog
        dlg = EditSongDialog(mega, song_idx, self)
        if dlg.exec_() == QDialog.Accepted and dlg.result:
            data = dlg.result
            song = mega.songs[song_idx]

            # Update Meta
            song.code = data['code']
            song.set_encoding_from_lang(data['lang'])  # Update encoding
            song.name = data['title']
            style_obj = next(
                (s for s in mega.styles if s.name.lower() == data['style'].lower()),
                None)
            if style_obj:
                song.style = style_obj.code

            # --- FIX START: Resolve Language (Create if new) ---
            lang_name = data['lang'].strip()
            # Try to find existing language (case-insensitive)
            lang_obj = next(
                (l for l in mega.languages if l.name.lower() == lang_name.lower()),
                None)

            if lang_obj:
                song.lang_id = mega.languages.index(lang_obj)
            else:
                # Language doesn't exist? Create it!
                new_lang = SongLanguage()
                new_lang.name = lang_name
                mega.languages.append(new_lang)
                song.lang_id = len(mega.languages) - 1
                self.log_to_status(f"Created new Language category: {lang_name}")
            # --- FIX END ---

            # Resolve Singer
            singer = next(
                (s for s in mega.singers if s.name.lower() == data['artist'].lower()),
                None)
            if not singer:
                singer = SingerName()
                singer.preferred_encoding = song.current_encoding
                singer.name = data['artist']
                mega.singers.append(singer)
            song.singer_idx = mega.singers.index(singer)

            # Update Files?
            if data['replace']:
                mid_files = sorted(glob.glob(os.path.join(folder_path, "megmid*")))
                vol_files = sorted(glob.glob(os.path.join(folder_path, "megvol*")))
                importer = MegDataImporter(mid_files, vol_files, folder_path)

                if data['midi_path']:
                    pos, size, _ = importer.import_midi(data['midi_path'])
                    song.midi_pos = pos
                    song.midi_size = size

                if data['mp3_path']:
                    pos, size, _, vol = importer.import_mp3(data['mp3_path'])
                    song.mp3_pos = pos
                    song.mp3_size = size
                    song.mp3_vol = vol
                    song.lang_type = 2  # Ensure marked as MP3

            try:
                self._save_megidx_safely(mega, idx_path)
                self.try_auto_load_idx_folder()
                QMessageBox.information(self, "Success", "Song updated.")
            except Exception as e:
                QMessageBox.critical(self, "Save Error",
                                     f"Failed to save song changes:\n{e}")

    def on_delete_song(self, code_str):
        # LICENSE CHECK
        status, _ = LicenseManager.check_license_status()
        if status not in ['VALID', 'TRIAL']:
            QMessageBox.warning(self, "Limited Mode",
                                "Deleting songs is disabled in Limited Mode.")
            return

        if QMessageBox.question(self, "Confirm",
                                f"Delete song {code_str}?") != QMessageBox.Yes:
            return

        folder_path = self.settings.get('idx_folder_path', '')
        idx_path = self._find_song_index_path(folder_path)
        if not idx_path:
            QMessageBox.warning(self, "Database Not Found",
                                "No song database file was found in the selected IDX folder.")
            return

        mega = MegidxFile()
        try:
            mega.load(idx_path)
        except Exception as e:
            QMessageBox.critical(self, "Load Error", f"Failed to load database:\n{e}")
            return

        if self._refuse_if_encrypted_db(mega, idx_path):
            return

        code = int(code_str)
        # Filter out the song
        initial_len = len(mega.songs)
        mega.songs = [s for s in mega.songs if s.code != code]

        if len(mega.songs) < initial_len:
            try:
                self._save_megidx_safely(mega, idx_path)
                self.try_auto_load_idx_folder()
                QMessageBox.information(self, "Success", "Song deleted.")
            except Exception as e:
                QMessageBox.critical(self, "Save Error", f"Failed to delete song:\n{e}")

    def find_song_by_code(self, code_str: str) -> Optional[Dict]:
        if not code_str: return None
        try:
            code_int = int(code_str)
        except ValueError:
            return None
        return next(
            (song for song in self.song_database if song.get("code") == code_int), None)

    # --- SEARCH OVERLAY INTEGRATION ---
    def initialize_search_engine(self):
        # --- UPDATED: Grouping Logic ---
        self.search_country_list = []

        # 1. Define your groups and keywords
        groups = {
            "MAIN": [],
            "MEDIA": [],
            "CHINESE": [],
            "KOREAN": [],
            "JAPANESE": [],
            "LATIN": [],
            "VIETNAMESE": [],
            "INTERNATIONAL": []
        }

        def matches(name, keywords):
            n = name.upper()
            return any(k in n for k in keywords)

        # 2. Sort IDs into groups based on Language Name
        if self.language_map:
            for lid, name in self.language_map.items():
                if matches(name, ["TAGALOG", "FILIPINO", "PHILIPPINE", "ENGLISH", "POP", "OPM", "GOSPEL", "REGIONAL", "MANILA", "NEW SONG"]):
                    groups["MAIN"].append(lid)
                elif matches(name, ["MP3", "MTV", "USER MIDI", "MIDI"]):
                    groups["MEDIA"].append(lid)
                elif matches(name, ["CHINESE", "CHINA U", "CHINA G", "CHINA", "TAIWAN U", "TAIWAN B", "TAIWAN", "HONGKONG", "MANDARIN", "CANTONESE", "MINNAN"]):
                    groups["CHINESE"].append(lid)
                elif matches(name, ["KOREA", "KOREAN", "KOREAN E", "KOREAN U"]):
                    groups["KOREAN"].append(lid)
                elif matches(name, ["JAPAN", "JAPAN U", "JAPAN S", "JAPANESE"]):
                    groups["JAPANESE"].append(lid)
                elif matches(name, ["SPANISH", "PORTUGUES", "ESPANOL", "ESPANA", "PORTUGUESE", "ITALIANO", "ITALY"]):
                    groups["LATIN"].append(lid)
                elif matches(name, ["VIETNAM", "VIETNAM U", "VIETNAM V", "VIETNAM C", "REMIX", "CA SI", "VIETNAMESE", "CALIFORNIA", "HOTDOG", "ARIRANG"]):
                    groups["VIETNAMESE"].append(lid)
                elif matches(name, ["RUSSIA", "INDONESIA", "INDIA", "THAI", "UZBEK", "MALAYSIA", "FRENCH", "ARAB", "AFRICA", "AUSTRALIAN"]):
                    groups["INTERNATIONAL"].append(lid)

        # 3. Build the final list: (List_of_IDs, Display_Name)
        # Always add "ALL" first (IDs = None)
        self.search_country_list.append((None, "ALL"))

        # Add groups in your specific order if they have content
        order = ["MAIN", "MEDIA", "CHINESE", "KOREAN", "JAPANESE", "LATIN", "VIETNAMESE", "INTERNATIONAL"]
        for key in order:
            if groups[key]:
                self.search_country_list.append((groups[key], key))

        # --- Build precomputed search index ---
        # .upper() is called ONCE per song here at database-load time.
        # The SearchWorker hot loop then does zero .upper() calls per keystroke,
        # making search latency flat regardless of database size.
        # Tuple layout: (s_code, title_upper, artist_upper, lang_id,
        #                code, name, artist, song_type)
        self.search_index = []
        for s_ in self.song_database:
            name_ = s_.get('name') or ''
            art_  = s_.get('artistName') or ''
            t_n = _norm_search_text(name_)
            a_n = _norm_search_text(art_)
            t_c = _compact_search_text(name_)
            a_c = _compact_search_text(art_)
            t_w = " " + t_n
            a_w = " " + a_n
            t_cw = t_w if t_c == t_n else (" " + t_c)
            a_cw = a_w if a_c == a_n else (" " + a_c)
            t_i = "".join(w[0] for w in t_n.split())
            a_i = "".join(w[0] for w in a_n.split())
            t_ci = t_i if t_c == t_n else "".join(w[0] for w in t_c.split())
            a_ci = a_i if a_c == a_n else "".join(w[0] for w in a_c.split())
            self.search_index.append((
                str(s_.get('code', '')),
                name_.upper(),
                art_.upper(),
                s_.get('lang_id'),
                s_.get('code'),
                s_.get('name'),
                s_.get('artistName'),
                s_.get('type', 'midi'),
                t_w,                                         # title_words (space-padded)
                a_w,                                         # artist_words
                t_i,                                         # title initials
                a_i,                                         # artist initials
                t_cw,                                        # title_compact (space-padded)
                a_cw,                                        # artist_compact
                t_ci,                                        # title compact initials
                a_ci,                                        # artist compact initials
                t_c.replace(" ", ""),                        # title_spaceless
                a_c.replace(" ", ""),                        # artist_spaceless
            ))

        # Keep the projector-remote search worker's index in sync too
        if self.projector_search_worker:
            self.projector_search_worker.update_database(self.search_index)

        # If worker exists, just swap the index (no restart needed)
        if self.search_worker:
            self.search_worker.update_database(self.search_index)
            if self.search_active:
                self.update_search_results()
            return

        if not self.song_database: return
        self.search_worker = SearchWorker(self.search_index)
        self.search_worker.results_ready.connect(self.on_search_results_ready)
        self.search_worker.start()

    def get_projector_search_worker(self):
        """Dedicated SearchWorker (same class + same index as F1) for the
        Projector Remote's side search panel. Separate instance so its results
        never touch the F1 on-screen search state. Created lazily."""
        if self.projector_search_worker is None:
            index = getattr(self, 'search_index', None)
            if not index:
                return None
            self.projector_search_worker = SearchWorker(index)
            self.projector_search_worker.start()
        return self.projector_search_worker

    def on_search_results_ready(self, results, count):
        self.search_filtered_results = results
        # count == -1 means the worker stopped early because it already
        # collected more matches (MAX_COLLECTED) than anyone would scroll
        # through — the true total wasn't computed to avoid scanning the
        # whole database. Remember that so sync_search_ui can show "N+".
        self.search_results_truncated = (count == -1)
        if self.search_selection_index >= len(results):
            self.search_selection_index = 0
        self.sync_search_ui()

    def _mouse_open_search(self):
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.dismiss("queue", animated=False, restore_focus=False)
            if self.setup_screen.is_visible():
                self.overlay_manager.dismiss("setup", animated=False, restore_focus=False)
                self._setup_navigation_pending = True
        else:
            self.mouse_controls.panel.hide()
            if self.setup_screen.is_visible():
                self.setup_screen.hide()
                self._setup_navigation_pending = True
        self.toggle_search()
        self.setFocus()

    def _mouse_open_settings(self):
        if self.setup_screen.is_visible():
            self.setup_screen._do_exit()
            if hasattr(self, 'overlay_manager'):
                self.overlay_manager.unregister("setup")
                self.overlay_manager.restore_main_focus()
            return
        if self._fkeys_locked() or self._on_voucher_screen():
            if not self._ask_setup_password():
                return
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.dismiss("queue", animated=False, restore_focus=False)
            if self.search_active:
                self.overlay_manager.dismiss("search", animated=False, restore_focus=False)
        else:
            self.mouse_controls.panel.hide()
            if self.search_active:
                self.toggle_search()
        # Moving between panels keeps the draft; switching never applies it.
        if not getattr(self, '_setup_navigation_pending', False):
            self.setup_screen.load_settings(self.settings)
        self._setup_navigation_pending = False
        self.setup_screen.set_opacity(0.0)
        self.setup_screen.show()
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.notify_opened("setup", animated=True)
        self.setFocus()

    def _mouse_open_queue(self):
        if hasattr(self, 'overlay_manager'):
            if self.setup_screen.is_visible():
                self.overlay_manager.dismiss("setup", animated=False, restore_focus=False)
                self._setup_navigation_pending = True
            if self.search_active:
                self.overlay_manager.dismiss("search", animated=False, restore_focus=False)
        else:
            if self.setup_screen.is_visible():
                self.setup_screen.hide()
                self._setup_navigation_pending = True
            if self.search_active:
                self.toggle_search()

    def _refresh_mouse_playback(self):
        self.mouse_controls.set_playback(
            bool(self.current_song_code_playing), self.is_paused,
            self.play_btn.isEnabled() and self.next_btn.isEnabled(),
            skip_allowed=not self._manual_skip_blocked(),
            has_queue=not self.song_queue.is_empty())

    def _manual_skip_blocked(self):
        """Let the last ten seconds and natural queue handoff finish once."""
        if not getattr(self, 'current_song_code_playing', ''):
            return False
        if getattr(self, 'song_is_ending', False) or getattr(self, '_advancing_next', False):
            return True
        duration = getattr(self, 'current_song_duration_ms', 0) or 0
        position = self.current_play_time_ms() if duration > 0 else 0
        audio = getattr(self, 'mp3_player', None)
        if audio is not None:
            media_duration = audio.media_player.duration()
            if media_duration > 0:
                duration, position = media_duration, self.current_play_time_ms()
        # A video's own timeline is authoritative; background video is unrelated.
        if getattr(self, 'video_thread', None) is not None:
            song = self.find_song_by_code(self.current_song_code_playing) or {}
            if song.get('type') == 'user_mtv':
                player = getattr(self.video_thread, 'player', None)
                if player is not None:
                    if hasattr(player, 'get_length'):
                        duration, position = player.get_length(), player.get_time()
                    elif hasattr(player, 'duration'):
                        duration, position = player.duration(), player.position()
        return bool(duration > 0 and duration-position <= 10000)

    def toggle_search(self):
        self.painter.overlay_renderer.hide_touch_popup()
        if self.search_active:
            self._close_search_immediate()
            if hasattr(self, 'overlay_manager'):
                self.overlay_manager.restore_main_focus()
        else:
            self.search_active = True
            # Dismiss new song screen immediately when search opens
            if self.painter.idle_mode == 'NEW_SONGS':
                self.painter.idle_mode = 'SELECT'
            self.idle_cycle_timer.stop()
            if self.painter.show_lyrics: self.search_mode = 'PLAYING_SMALL'
            else: self.search_mode = 'IDLE_LARGE'
            self.search_input_buffer = ""
            self.search_selection_index = 0
            self.update_search_results()
            self.sync_search_ui()
            if hasattr(self, 'overlay_manager'):
                self.overlay_manager.notify_opened("search", animated=True)
            return

        self.sync_search_ui()

    def update_search_results(self):
        if not self.search_worker: return

        query = self.search_input_buffer
        s_type = self.search_search_type

        # --- UPDATED: Extract List of IDs (or None) ---
        target_ids = None
        if 0 <= self.search_country_index < len(self.search_country_list):
            target_ids = self.search_country_list[self.search_country_index][0]

        # Pass the list (target_ids) to the worker
        self.search_worker.request_search(query, s_type, target_ids)

    def sync_search_ui(self):
        if 0 <= self.search_country_index < len(self.search_country_list):
            c_name = self.search_country_list[self.search_country_index][1]
        else: c_name = "ALL"

        g_name = "Full Song"

        if getattr(self, 'search_results_truncated', False):
            total_display = f"{len(self.search_filtered_results)}+"
        else:
            total_display = str(len(self.search_filtered_results))

        self.painter.set_search_state(
            self.search_active, self.search_mode,
            self.search_input_buffer, self.search_input_type,
            c_name, self.search_filtered_results,
            self.search_selection_index, total_display,
            self.search_search_type, g_name
        )

    def _on_search_row_selected(self, index):
        if 0 <= index < len(self.search_filtered_results):
            self.search_selection_index = index
            self.sync_search_ui()

    def handle_search_input(self, key, text):
        if key == Qt.Key_Escape:
            if self.painter.overlay_renderer.touch_popup_active:
                self.painter.overlay_renderer.hide_touch_popup()
            else:
                self.toggle_search()
            return
        if self.painter.overlay_renderer.touch_popup_active:
            self.painter.overlay_renderer.hide_touch_popup()
        if key == Qt.Key_F1:
            self.on_open_song_menu()
            return

        if key == Qt.Key_F7:
            self.search_input_type = 'abc' if self.search_input_type == '123' else '123'
            self.sync_search_ui()
            return

        if key == Qt.Key_F6:
            self.search_search_type = "ARTIST" if self.search_search_type == "TITLE" else "TITLE"
            self.update_search_results()
            self.sync_search_ui()
            return

        if key == Qt.Key_F5:
            if self.search_country_list:
                self.search_country_index = (self.search_country_index + 1) % len(self.search_country_list)
                self.update_search_results()
                self.sync_search_ui()
            return

        if key == Qt.Key_F8:
            if 0 <= self.search_selection_index < len(self.search_filtered_results):
                code = self.search_filtered_results[self.search_selection_index][0]
                if self._confirm_play_song(code):
                    self.toggle_search()
                    self.play_song_by_code(str(code))
                else:
                    self.log_to_status('Kept the current song.')
            return

        if key == Qt.Key_Return or key == Qt.Key_Enter:
            if 0 <= self.search_selection_index < len(self.search_filtered_results):
                code = self.search_filtered_results[self.search_selection_index][0]

                # Check if a song is currently playing
                if not self.current_song_code_playing:
                    # CASE A: No song playing -> PLAY Immediately
                    self.toggle_search() # Close overlay
                    self.play_song_by_code(str(code))
                else:
                    # CASE B: Song playing -> RESERVE and KEEP the keyword/results
                    # (user clears the search text manually when they want to)
                    self.reserve_song(str(code))
            return

        if key == Qt.Key_Up:
            self.search_selection_index = max(0, self.search_selection_index - 1)
            self.sync_search_ui()
            return
        elif key == Qt.Key_Down:
            if self.search_filtered_results:
                self.search_selection_index = min(len(self.search_filtered_results) - 1, self.search_selection_index + 1)
            self.sync_search_ui()
            return
        elif key == Qt.Key_PageUp:
            self.search_selection_index = max(0, self.search_selection_index - 10)
            self.sync_search_ui()
            return
        elif key == Qt.Key_PageDown:
            if self.search_filtered_results:
                self.search_selection_index = min(len(self.search_filtered_results) - 1, self.search_selection_index + 10)
            self.sync_search_ui()
            return

        processed = False

        if key == Qt.Key_Backspace:
            if self.search_input_buffer:
                self.search_input_buffer = self.search_input_buffer[:-1]
                self.update_search_results()
                processed = True

        elif key == Qt.Key_Space:
            self.search_input_buffer += " "
            self.update_search_results()
            processed = True

        elif text and len(text) == 1 and text.isprintable():
            if text.isdigit() and self.search_input_type == 'abc':
                digit = int(text)
                now = time.time()
                chars = self.t9_map.get(digit, str(digit))

                if digit == self.t9_last_key and (now - self.t9_last_time < 1.2):
                    self.t9_key_index = (self.t9_key_index + 1) % len(chars)
                    if self.search_input_buffer:
                        self.search_input_buffer = self.search_input_buffer[:-1] + chars[self.t9_key_index]
                else:
                    self.t9_key_index = 0
                    self.search_input_buffer += chars[0]

                self.t9_last_key = digit
                self.t9_last_time = now
                self.update_search_results()
                processed = True

            else:
                if text.isdigit() and self.search_input_type == '123':
                    self.search_input_buffer += text
                    self.update_search_results()
                    processed = True
                elif not text.isdigit():
                    self.search_input_buffer += text.upper()
                    self.update_search_results()
                    processed = True

        if processed:
            self.sync_search_ui()

    def toggle_playback_mode(self):
        """Cycles through playback modes: Off -> Repeat One -> Repeat All -> Shuffle."""
        self.playback_mode_index = (self.playback_mode_index + 1) % len(
            self.playback_modes)
        mode_name = self.playback_modes[self.playback_mode_index]

        if hasattr(self, 'painter'):
            self.painter.trigger_overlay("MODE", mode_name, 0, 0)

        if mode_name == "SHUFFLE" and len(self.song_queue) > 1:
            self.song_queue.shuffle()
            self._persist_queue()
            self.update_queue_ui()
            self.log_to_status("Queue Shuffled.")
        else:
            self.log_to_status(f"Playback Mode: {mode_name}")

    def _on_touch_song_action(self, action: str, code: str):
        """Slot for painter.song_action_requested — dispatches touch popup actions."""
        if action == "RES":
            self.reserve_song(code)
        elif action == "PLAY":
            if self._confirm_play_song(code):
                if self.search_active:
                    self.toggle_search()
                self.play_song_by_code(code)
            else:
                self.log_to_status('Kept the current song.')
        elif action == "FIRST":
            self.reserve_song_first(code)
        elif action == "PILL_CYCLE":
            # `code` is actually the pill key: 'genre', 'search_type', 'sub_genre'
            self._cycle_search_pill(code)
        elif action == "EXIT_SEARCH":
            # Just close the search overlay — do NOT call on_open_song_menu()
            # here, since that also launches the Song Menu dialog on top.
            # The "Exit" hint only ever meant "close this search screen".
            if self.search_active:
                self.toggle_search()

    def _cycle_search_pill(self, pill_key: str):
        """Cycles the search filter pill identified by pill_key."""
        if pill_key == 'search_type':
            # Toggle TITLE / ARTIST / ALL
            opts = ["TITLE", "ARTIST"]
            cur = self.painter.search_data.get('search_type', 'TITLE')
            nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0]
            self.painter.search_data['search_type'] = nxt
            self.search_search_type = nxt
            self.update_search_results()

        elif pill_key == 'sub_genre':
            # Cycle through available sub-genres
            opts = self.search_genre_options if self.search_genre_options else [
                "Full Song"]
            cur = self.painter.search_data.get('sub_genre', 'Full Song')
            nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0]
            self.painter.search_data['sub_genre'] = nxt
            self.update_search_results()

        elif pill_key == 'genre':
            # Cycle through language/country categories
            cur_idx = self.search_country_index
            opts = self.search_country_list
            if not opts:
                return
            new_idx = (cur_idx + 1) % len(opts)
            self.search_country_index = new_idx
            # opts entries are (list_of_ids, display_name) tuples
            entry = opts[new_idx]
            genre_label = entry[1] if isinstance(entry, (tuple, list)) and len(
                entry) > 1 else str(entry)
            self.painter.search_data['genre'] = genre_label
            self.update_search_results()

        self.painter.update()

    def reserve_song_first(self, code_str: str):
        if not code_str:
            self.log_to_status("Enter a code to First Reserve.")
            return

        if not self._coin_can_reserve():
            self._notify_no_credit_reserve()
            return

        # [SMART AUTO-PLAY LOGIC]
        # If the machine is idle and queue is empty, play immediately instead of queuing!
        if not self.current_song_code_playing and self.song_queue.is_empty():
            if self.current_song_code_input == code_str:
                self.current_song_code_input = ""
                self.update_idle_display()
            if self.playback_song_code_input == code_str:
                self.playback_song_code_input = ""
                self.update_playback_input_display()
                if hasattr(self, 'painter'):
                    self.painter.set_playback_input_display("", "", "")
            self.play_song_by_code(code_str)
            return

        code_str = code_str.zfill(6)
        song = self.find_song_by_code(code_str)

        if not song:
            self.log_to_status(f"Song {code_str} not found.")
            return

        # --- FIX: Add user_mtv and user_mp3 here too ---
        if song.get('type') not in ['midi', 'mp3', 'user_mtv', 'user_mp3',
                                    'user_midi']:
            self.log_to_status(f"Song {code_str} is not a playable format.")
            return

        # See note in reserve_song(): keep the queue normalized (unpadded),
        # not the padded display string, so BGV lookup and ranking stay clean.
        queue_code = str(song.get('code', code_str))

        if hasattr(self, '_confirm_duplicate_queue') and not self._confirm_duplicate_queue(queue_code, song):
            return

        # --- REMOTE UPGRADE: USE QUEUE MANAGER ---
        _before = self._queue_entry_ids()
        self.song_queue.add_priority(queue_code)
        self._tag_new_queue_entry(_before)
        if hasattr(self, '_persist_queue'):
            self._persist_queue()
        self.update_queue_ui()
        self.broadcast_remote_state()
        # -----------------------------------------

        self.log_to_status(f"First Reserved (Priority): {queue_code}{self._ticket_log_suffix()}")
        self.mouse_controls.notify_song_added(song.get('name', queue_code), song.get('artistName', ''), priority=True)
        log_queue_add(
            f"[PRIORITY] {queue_code} — {song.get('name', '?')} / {song.get('artistName', '?')}")

        if self.current_song_code_input == code_str:
            self.current_song_code_input = ""
            self.update_idle_display()
        if self.playback_song_code_input == code_str:
            self.playback_song_code_input = ""
            self.update_playback_input_display()
            self.painter.set_playback_input_display("", "", "")

    def _refresh_remote_window(self):
        """Push the latest now-playing/next/input info to the Projector Remote
        Control window, if it exists. Safe no-op if not in projector mode."""
        win = getattr(self, 'remote_window', None)
        if win is not None:
            try:
                win.refresh_status()
            except Exception:
                pass

    def update_idle_display(self):
        if self.current_song_code_input or self.painter.idle_text in ["Loading",
                                                                      "Next Song"]:
            if not self.next_song_timer.isActive():
                self.painter.idle_text = self._idle_prompt_text()

        song = self.find_song_by_code(self.current_song_code_input)
        title = ""
        artist = ""
        if song:
            # --- Check all allowed types ---
            if song.get('type') not in ['midi', 'mp3', 'user_mtv', 'user_mp3',
                                        'user_midi']:
                title = f"({song.get('type', 'N/A').upper()} not playable)"
            else:
                title = song.get('name', 'Unknown Title')
                artist = song.get('artistName', '')
        elif self.current_song_code_input:
            # No match for whatever has been typed so far — flag it
            # immediately regardless of how many digits are in, rather than
            # waiting for a full 6-digit code. Rendered in red by the painter.
            title = "NO SONG"

        self.painter.set_idle_display(self.current_song_code_input, title, artist)
        self._refresh_remote_window()
        self.broadcast_remote_state()  # Tell remote we are idle/typing

    def update_playback_input_display(self):
        code = self.playback_song_code_input
        song = self.find_song_by_code(code)
        title = ""
        artist = ""
        if song:
            # --- Check all allowed types ---
            if song.get('type') not in ['midi', 'mp3', 'user_mtv', 'user_mp3',
                                        'user_midi']:
                title = f"({song.get('type', 'N/A').upper()} not playable)"
                artist = ""
            else:
                title = song.get('name', 'Unknown Title')
                artist = song.get('artistName', 'Unknown Artist')
        elif code:
            # No match for whatever has been typed so far — flag it
            # immediately regardless of how many digits are in, rather than
            # waiting for a full 6-digit code. Rendered in red by the painter.
            title = "NO SONG"
            artist = ""

        self.painter.set_playback_input_display(code.zfill(6) if code else "",
                                                title, artist)
        self._refresh_remote_window()

    def clear_pending_input(self):
        changed = False
        if self.current_song_code_input:
            self.current_song_code_input = ""
            self.update_idle_display()
            changed = True

        if self.playback_song_code_input:
            self.playback_song_code_input = ""
            self.update_playback_input_display()
            if hasattr(self, 'painter'):
                self.painter.set_playback_input_display("", "", "")
            changed = True

        if changed:
            self.log_to_status("Input cleared due to inactivity.")

    def play_song_by_code(self, code_str: str, _spend_credit: bool = True, _ticket_id=None):
        if getattr(self, '_closing', False):
            return
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.dismiss_all_on_transition()
        self._abort_voucher_entry()
        if self.music_box_active:
            self.stop_music_box()

        self.current_song_code_playing = code_str
        song = self.find_song_by_code(code_str)

        if not song:
            self.log_to_status(f"Song code {code_str} not found.")
            if self.painter.idle_text in ["Next Song", "Loading"]:
                self.painter.idle_text = self._idle_prompt_text()
                self.painter.set_idle_state(True)
                self.update_idle_display()
                self._resume_bg_video()  # leaving Loading/Next Song, unfreeze BGV
            return

        if song.get('type') not in ['midi', 'mp3', 'user_mtv', 'user_mp3',
                                    'user_midi']:
            self.log_to_status(
                f"Cannot play song {code_str} (Type: {song.get('type')}).")
            if self.painter.idle_text in ["Next Song", "Loading"]:
                self.painter.idle_text = self._idle_prompt_text()
                self.painter.set_idle_state(True)
                self.update_idle_display()
                self._resume_bg_video()  # leaving Loading/Next Song, unfreeze BGV
            return

        # Coin/credit system: a replay (_spend_credit=False) doesn't cost a
        # second credit; every other playback spends exactly one.
        if _spend_credit and self.coin_mode_enabled():
            if _ticket_id is None:
                _ticket_id = self._resolve_reserve_ticket()[0]
            if not self.credits.spend(_ticket_id):
                self.log_to_status(
                    f"No credits left. Insert a {self._voucher_tiers_text()} code to continue ({self._voucher_key_name()}).")
                self.current_song_code_playing = ""
                self._show_insert_code_idle()
                return
            self.log_to_status(f"1 credit used (Ticket #{self.credits.last_spent_id}). "
                               f"{self.credits.balance} left.")
            self._update_credit_counter()

        self.on_stop(reset_ui=False)
        self.painter.idle_text = "Loading"
        # Title left blank: the top rectangle already shows "Please wait..."
        self.painter.set_idle_display("      ", "", "")
        self.painter.set_idle_state(True)
        self._pause_bg_video()  # BGV stays paused/frozen during the Loading screen

        self.play_btn.setEnabled(False)
        self.stop_btn.setEnabled(False)
        self.next_btn.setEnabled(False)

        # Suppress Music Box and New Songs display during loading
        if self.music_box_active:
            self.stop_music_box()
        self.music_box_timer.stop()
        if hasattr(self, 'painter'):
            self.painter.idle_mode = 'SELECT'

        try:
            self.loading_timer.timeout.disconnect()
        except:
            pass
        self.loading_timer.timeout.connect(
            lambda: self._start_song_delayed(song, code_str))
        self.loading_timer.start(1500)

    def _countdown_step_ms(self) -> float:
        """Per-number countdown duration (ms); separate for Stacked vs Individual."""
        cd_type = self.settings.get('countdown_type', '')
        key = 'countdown_stacked_step_ms' if cd_type == 'Sprites (Stacked)' else 'countdown_individual_step_ms'
        try:
            return max(100.0, float(self.settings.get(key, 500)))
        except (TypeError, ValueError):
            return 500.0

    def _start_song_delayed(self, song, code_str):
        # Loading screen is done — unfreeze BGV (it will be stopped/restarted
        # below by the type-specific play functions if a new video is needed)
        self._resume_bg_video()
        # Re-enable next button now that loading is done
        self.next_btn.setEnabled(True)
        # Re-arm music box if it was running before
        self.apply_music_box_settings()
        self.current_transpose = 0
        self.current_tempo_idx = 0
        self.update_transpose_display()
        self.is_paused = False
        self.painter.set_paused(False)

        # Clear the glow/text-render cache at each song start.
        # Over a long session, lyric pixmaps from previous songs accumulate
        # (each unique line = unique cache key) and cause progressive lag.
        if hasattr(self.painter, '_glow_cache'):
            self.painter._glow_cache.clear()

        try:
            s_type = song.get('type')

            if s_type == 'midi':
                self._play_midi_song(song, code_str)
            elif s_type == 'mp3':
                self._play_mp3_song(song, code_str)

            # [FIX] Added 'user_midi' to this list so it calls the player function
            elif s_type in ('user_mtv', 'user_mp3', 'user_midi'):
                self._play_user_content(song, code_str)

        except Exception as e:
            self.log_to_status(f"Playback Error: {e}")
            self.on_stop()

    def _play_user_content(self, song, code_str):
        self.on_stop(reset_ui=False)
        file_path = song.get('file_path')

        if not file_path or not os.path.exists(file_path):
            self.log_to_status(f"File not found: {file_path}")
            self.on_stop()
            return

        self.painter.set_idle_state(False)

        # Reset lines logic specifically for non-midi user types (MTV/MP3),
        # MIDI will populate it via load_midi_file
        if song['type'] != 'user_midi':
            self.painter.set_lines("", 0, "", "", None, "", 1, "", "", None)
            if hasattr(self.painter, 'set_4lines_data'):
                self.painter.set_4lines_data([], -1)

        self.current_song_duration_ms = 0

        # 1. Stop existing background video
        self.stop_bg_video()

        # Determine Channel Value for MTV
        channel_val = 1  # Stereo
        if self.multiplex_mode == "LEFT":
            channel_val = 3
        elif self.multiplex_mode == "RIGHT":
            channel_val = 4
        elif self.multiplex_mode == "MIXED":
            channel_val = 2

        if song['type'] == 'user_mtv':
            self.painter.set_show_metadata(False)
            self.video_thread = create_video_worker(file_path, loop=False, max_height=0,
                                            mute=False, audio_channel=channel_val,
                                            volume=self.current_master_vol)
            self.video_thread.frame_ready.connect(self.on_video_frame_ready)
            self.video_thread.finished.connect(self.on_video_finished)
            self.video_thread.start()
            self.log_to_status(f"Playing MTV: {song['name']}")
            self.painter.set_media_icon_state("user_mtv")

        elif song['type'] == 'user_mp3':
            self.painter.set_show_metadata(True)
            meta = {'t': song.get('name', 'Unknown Title'),
                    's': song.get('artistName', 'Unknown Artist'), 'l': '', 'm': ''}
            self._apply_title_romanization(meta)
            self.painter.set_metadata(meta)

            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            if not self._start_mtv_bgv(code_str):
                self.start_video_playback(
                    force_restart=self.bg_video_continuous_play,
                    max_height=max_height)

            self.mp3_player = MP3Player()
            self.mp3_player.load(file_path)
            self.mp3_player.setVolume(self.current_master_vol)
            self.mp3_player.set_channel_mode(self.multiplex_mode)
            self.mp3_player.play()
            self.timer.start()
            self.log_to_status(f"Playing User MP3: {song['name']}")
            self.painter.set_media_icon_state("user_mp3")

        # User MIDI Logic Block
        elif song['type'] == 'user_midi':
            # 1. Load MIDI File (Use "User MIDI" as language to force UTF-8 parsing)
            self.load_midi_file(file_path, "User MIDI")

            # 2. Metadata Setup
            if self.parsed and 'metadata' in self.parsed:
                meta = self.parsed['metadata']
                if not meta.get('t'): meta['t'] = song.get('name', '')
                if not meta.get('s'): meta['s'] = song.get('artistName', '')
                self._apply_title_romanization(meta)
                self.painter.set_metadata(meta)

            # 3. Calculate Duration
            try:
                if HAVE_MIDO:
                    temp_mid = mido.MidiFile(file_path, clip=True)
                    self.current_song_duration_ms = temp_mid.length * 1000
            except:
                self.current_song_duration_ms = 0

            # 4. Start BGV (or synced MTV BGV if a matching video exists)
            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            if not self._start_mtv_bgv(code_str):
                self.start_video_playback(
                    force_restart=self.bg_video_continuous_play,
                    max_height=max_height, show_overlay=False)

            self.painter.randomize_song_color()

            # 5. Start Playback
            self.midi_path = file_path  # Set for player thread
            self.start_playback()

            if self.player_thread:
                mute_states = self.settings.get('midi_mute_states', [False] * 32)
                lock_states = self.settings.get('midi_lock_states', [False] * 32)
                self.player_thread.update_safe_state(mute_states, lock_states)
                self.player_thread.update_safe_transpose(self.current_transpose,
                                                         send_notes_off=False)
                self.player_thread.set_tempo_ratio(1.0)
                self.player_thread.set_melody_level(self.current_melody_level)
                self.player_thread.set_volume(self.current_master_vol)

            # [IMPORTANT] Start the timer to update UI (Fixes "Stuck" screen)
            self.timer.start()
            self.log_to_status(f"Playing User MIDI: {song['name']}")
            self.painter.set_media_icon_state("midi")

        self.play_btn.setText("Pause")
        self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
        self.play_btn.setEnabled(True)
        self.stop_btn.setEnabled(True)
        self.update_now_playing_info()

    def set_global_volume(self, volume):
        new_vol = max(0, min(100, volume))
        if new_vol == self.current_master_vol:
            self.painter.trigger_overlay("VOLUME", self.current_master_vol, 0, 100)
            return

        self.current_master_vol = new_vol
        self.settings['master_volume'] = self.current_master_vol

        if self.player_thread: self.player_thread.set_volume(
            self.current_master_vol)

        mp3_target_vol = self.current_master_vol
        if self.is_chorus_active():
            if self.current_transpose != 0:
                mp3_target_vol = 0  # Keep muted if transposed
            else:
                mp3_target_vol = int(
                    self.current_master_vol * (self.chorus_mp3_level / 10.0))

        if self.mp3_player: self.mp3_player.setVolume(mp3_target_vol)

        self.sfx_player.setVolume(self.current_master_vol)
        if self.intro_player: self.intro_player.setVolume(self.current_master_vol)

        # Music Box MP3/MTV player
        if hasattr(self, 'music_box_player') and self.music_box_player:
            mb_vol = int(self.settings.get('music_box_volume', 30))
            # Scale music box volume by master so the relative level is kept
            scaled_mb_vol = int(mb_vol * (self.current_master_vol / 100.0))
            self.music_box_player.setVolume(scaled_mb_vol)

        # User MTV VideoWorker (video_thread with audio)
        if self.video_thread and hasattr(self.video_thread, 'set_volume'):
            self.video_thread.set_volume(self.current_master_vol)

        self.painter.trigger_overlay("VOLUME", self.current_master_vol, 0, 100)
        self.broadcast_remote_state()  # Tell remote volume changed

    def update_now_playing_info(self):
        # 1. Current Song
        playing_text = "Unknown"
        if self.current_song_code_playing:
            song = self.find_song_by_code(self.current_song_code_playing)
            if song:
                playing_text = f"{song.get('name', '')} - {song.get('artistName', '')}"

        # 2. Next Song (UPDATED FOR QUEUE MANAGER)
        next_text = "None"
        if not self.song_queue.is_empty():
            next_code = self.song_queue.peek_next().code
            next_song = self.find_song_by_code(next_code)
            if next_song:
                next_text = f"{next_song.get('name', '')} - {next_song.get('artistName', '')}"
            else:
                next_text = f"Code {next_code}"

        self.painter.set_info_status(playing_text, next_text)
        self._refresh_remote_window()

    def _play_midi_song(self, song, code_str):
        self.on_stop(reset_ui=False)
        if not hasattr(self, 'megmid_handle') or not self.megmid_handle:
            return
        # Kick off background load; UI stays responsive
        self._start_async_song_load('midi', song, code_str)

    def _start_async_song_load(self, s_type, song, code_str):
        """Launch SongLoaderWorker and connect result signals."""
        # Cancel any previous loader still running
        if self._song_loader and self._song_loader.isRunning():
            self._retain_worker(self._song_loader)
            self._song_loader.load_done.disconnect()
            self._song_loader.load_error.disconnect()
            self._song_loader.quit()

        task = {
            'type': s_type,
            'song': song,
            'code_str': code_str,
            'megmid_handle': getattr(self, 'megmid_handle', None),
            'megmid_lock': self._megmid_lock,
            'megvol_files': self.megvol_files,
            'settings': dict(self.settings),  # snapshot — safe to read off-thread
            'session_temp_dir': self.session_temp_dir,
        }
        self._song_loader = SongLoaderWorker(task)
        self._song_loader.load_done.connect(self._on_song_loaded)
        self._song_loader.load_error.connect(self._on_song_load_error)
        self._song_loader.start()

    def _on_song_load_error(self, msg: str):
        if getattr(self, '_closing', False):
            return
        self.log_to_status(f"Playback Error: {msg}")
        self.on_stop()

    def _on_song_loaded(self, result: dict):
        if getattr(self, '_closing', False):
            return
        """Called on the UI thread once background decompression/parse is done."""
        song = result['song']
        code_str = result['code_str']
        s_type = result['type']

        if s_type == 'midi':
            midi_bytes = result['midi_bytes']
            lang_name = result.get('lang_name', 'OTHER')
            parsed = result.get('parsed')
            duration_ms = result.get('duration_ms', 0)

            self._current_midi_bytes = midi_bytes
            self.current_song_duration_ms = duration_ms
            self.midi_path = None

            # Apply parsed result directly (skips re-parsing on the UI thread)
            self._load_midi_common(parsed, lang_name)

            if self.parsed and 'metadata' in self.parsed:
                meta = self.parsed['metadata']
                if not meta.get('t'): meta['t'] = song.get('name', '')
                if not meta.get('s'): meta['s'] = song.get('artistName', '')
                self._apply_title_romanization(meta)
                self.painter.set_metadata(meta)
                log_title(
                    f"Now displaying: {meta.get('t', '')} / {meta.get('s', '')}")

            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            if not self._start_mtv_bgv(code_str):
                self.start_video_playback(
                    force_restart=self.bg_video_continuous_play,
                    max_height=max_height, show_overlay=False)

            self.painter.set_idle_state(False)
            self.painter.randomize_song_color()
            self.painter.set_media_icon_state("midi")
            self.start_playback()

            if self.player_thread:
                mute_states = self.settings.get('midi_mute_states', [False] * 16)
                lock_states = self.settings.get('midi_lock_states', [False] * 16)
                self.player_thread.update_safe_state(mute_states, lock_states)
                self.player_thread.update_safe_transpose(
                    self.current_transpose, send_notes_off=False)
                self.player_thread.set_tempo_ratio(1.0)
                self.player_thread.set_melody_level(self.current_melody_level)
                self.player_thread.set_volume(self.current_master_vol)

            self.timer.start()
            self.play_btn.setText("Pause")
            self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
            self.play_btn.setEnabled(True)
            self.stop_btn.setEnabled(True)
            self.log_to_status(f"Playing MIDI: [{code_str}] {song.get('name')}")
            self.update_now_playing_info()

        elif s_type == 'mp3':
            self._finish_mp3_song_load(result, song, code_str)

    def _finish_mp3_song_load(self, result: dict, song, code_str: str):
        """
        Continuation of _play_mp3_song — runs on UI thread after background I/O.
        Writes the MP3 temp file (small, fast) and starts playback.
        """
        mp3_data = result['mp3_data']
        guide_bytes = result.get('guide_bytes')
        guide_parsed = result.get('guide_parsed')
        lang_name = result.get('lang_name', 'OTHER')

        # FIX: token to detect + drop stale deferred playback callbacks.
        # In chorus mode, _start_mp3_playback (below) is deferred until the
        # previous MIDI thread's port is confirmed closed. If the user
        # switches songs again before that fires, the OLD callback must not
        # be allowed to load its (now stale) MP3/MIDI on top of the newer
        # song — that mismatch is a plausible source of desync that only
        # shows up after many quick song changes.
        self._song_load_token = getattr(self, '_song_load_token', 0) + 1
        my_token = self._song_load_token

        # Write temp file (just a file copy now, not inside a blocking call)
        default_temp = os.path.join(self.session_temp_dir, "megaoke_temp.mp3")
        try:
            if os.path.exists(default_temp):
                os.remove(default_temp)
            self.temp_mp3_path = default_temp
        except OSError:
            unique_name = f"megaoke_temp_{int(time.time() * 1000)}.mp3"
            self.temp_mp3_path = os.path.join(self.session_temp_dir, unique_name)

        # Snapshot the path now so a deferred callback can never pick up a
        # LATER song's temp file if self.temp_mp3_path gets overwritten
        # again before this callback fires.
        my_temp_mp3_path = self.temp_mp3_path

        try:
            with open(my_temp_mp3_path, "wb") as f:
                f.write(mp3_data)
        except Exception as e:
            self.log_to_status(f"Write Error: {e}")
            return

        res_key = self.settings.get('video_resolution', '720p')
        max_height = RESOLUTION_PRESETS.get(res_key, 720)
        if not self._start_mtv_bgv(code_str):
            self.start_video_playback(
                force_restart=self.bg_video_continuous_play,
                max_height=max_height, show_overlay=False)

        db_metadata = {
            't': song.get('name', ''), 's': song.get('artistName', ''),
            'l': '', 'm': '', 'lag': song.get('langName', ''), 'sty': ''
        }
        self._apply_title_romanization(db_metadata)

        if guide_bytes and guide_parsed:
            self._current_midi_bytes = guide_bytes
            self.temp_guide_path = None
            self._load_midi_common(guide_parsed, lang_name)

            def _start_mp3_playback():
                """
                Actually creates the chorus-mode MIDI thread (if any) and starts
                MP3 playback. In chorus mode this only runs once the PREVIOUS
                MIDI thread has fully released its output port (see below) —
                otherwise the new MidiPlayerThread can hit a "port busy" retry
                (1s sleep, audio.py run()) that desyncs its start_time_anchor
                from the MP3, which only showed up intermittently depending on
                how quickly the next song was loaded.
                """
                if getattr(self, '_song_load_token', 0) != my_token:
                    # A newer song was requested while we were waiting for the
                    # old MIDI port to close. Drop this stale attempt instead
                    # of loading it (possibly mismatched with the newer song).
                    return
                if self.settings.get('chorus_mode', False):
                    self.log_to_status("Chorus Mode: Syncing MIDI guide with MP3...")
                    output_name = self.settings.get('midi_device', 'Default')
                    output_name_2 = self.settings.get('midi_device_2', 'Default')
                    dual_mode = bool(self.settings.get('dual_midi_port', False))
                    mel_ch = int(self.settings.get('melody_channel', 0))
                    self.player_thread = MidiPlayerThread(
                        None,
                        parsed=self.parsed,
                        use_mido=self.use_synth,
                        output_name=output_name,
                        output_name_sec=output_name_2,
                        dual_mode=dual_mode,
                        melody_channel_idx=mel_ch,
                        midi_bytes=guide_bytes,
                    )
                    self.player_thread.start()
                    mute_states = self.settings.get('midi_mute_states', [False] * 32)
                    lock_states = self.settings.get('midi_lock_states', [False] * 32)
                    self.player_thread.update_safe_state(mute_states, lock_states)
                    self.player_thread.set_volume(self.current_master_vol)
                    self.player_thread.set_melody_level(self.current_melody_level)
                    self.current_transpose = 0
                    self.update_transpose_display()
                    self.player_thread.update_safe_transpose(0, send_notes_off=False)
                    self.player_thread.set_tempo_ratio(1.0)
                    self.player_thread.resume()

                if self.parsed and 'metadata' in self.parsed:
                    meta = self.parsed['metadata']
                    if not meta.get('t'): meta['t'] = db_metadata['t']
                    if not meta.get('s'): meta['s'] = db_metadata['s']
                    self._apply_title_romanization(meta)
                    self.painter.set_metadata(meta)
                else:
                    self.lines = []
                    self.parsed = None
                    self.painter.set_metadata(db_metadata)

                self.painter.set_idle_state(False)
                if self.painter.metadata_title_lines:
                    self.painter.set_show_metadata(True)
                self.painter.randomize_song_color()

                self.current_song_duration_ms = 0
                self.mp3_player = MP3Player()
                self.mp3_player.load(my_temp_mp3_path)

                start_vol = self.current_master_vol
                if self.settings.get('chorus_mode', False):
                    start_vol = int(
                        self.current_master_vol * (self.chorus_mp3_level / 10.0))
                self.mp3_player.setVolume(start_vol)

                if self.is_chorus_active():
                    self.multiplex_mode = "STEREO"
                    self.mp3_player.set_channel_mode("STEREO")
                else:
                    self.apply_multiplex_mode()

                self.mp3_player.play()

                if self.settings.get('chorus_mode', False):
                    self.painter.set_media_icon_state("chorus")
                    _vol = start_vol
                    QTimer.singleShot(50, lambda v=_vol: self.mp3_player.setVolume(
                        v) if self.mp3_player else None)
                    QTimer.singleShot(250, lambda v=_vol: self.mp3_player.setVolume(
                        v) if self.mp3_player else None)
                else:
                    self.painter.set_media_icon_state("mpx")

                self.timer.start()
                self.play_btn.setText("Pause")
                self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
                self.stop_btn.setEnabled(True)
                self.log_to_status(
                    f"Playing MP3: [{code_str}] {song.get('name')} (Vol: {start_vol})")
                self.update_now_playing_info()

            if self.settings.get('chorus_mode', False):
                # FIX: don't open the new MIDI port until the previous MIDI
                # thread's reaper has actually closed it. _terminate_midi_thread()
                # detaches self.player_thread immediately but closes the port
                # asynchronously (fade + reset + stop + join, ~650ms-3s later).
                # Racing a new MidiPlayerThread.start() against that close was
                # the source of the intermittent chorus-mode desync: whenever
                # the new thread's _open_port_by_name() hit the still-open old
                # port, it fell into a 1-second sleep-and-retry (audio.py
                # run()) before setting start_time_anchor, so the MIDI guide
                # could start audibly ~1s+ late relative to the MP3 — but only
                # when songs were loaded back-to-back quickly enough for the
                # two threads' lifetimes to overlap.
                self._terminate_midi_thread()
                self._after_midi_fade(_start_mp3_playback)
            else:
                _start_mp3_playback()

    def _play_mp3_song(self, song, code_str):
        self.on_stop(reset_ui=False)
        vol_index = song["mp3_vol_index"]
        if not (0 <= vol_index < len(self.megvol_files)):
            self.log_to_status(
                f"Error: Song requires Volume {vol_index}, but it is not loaded.")
            return
        if self.megvol_files[vol_index] is None:
            self.log_to_status(
                f"Error: MEGVOL{vol_index} is missing from the folder.")
            return
        self._start_async_song_load('mp3', song, code_str)

    def load_midi_file(self, path: str, lang_name: str = "OTHER"):
        self.midi_path = path
        self._current_midi_bytes = None  # disk-based load — clear RAM cache
        self._load_midi_common(parse_midi_file(path, lang_name), lang_name)

    def load_midi_bytes(self, raw_bytes: bytes, lang_name: str = "OTHER",
                        _preparsed=None):
        """Load MIDI directly from RAM bytes — no disk temp file involved. Pass _preparsed to skip re-parsing."""
        self.midi_path = None
        self._current_midi_bytes = raw_bytes
        parsed = _preparsed if _preparsed is not None else parse_midi_file(
            raw_bytes, lang_name)
        self._load_midi_common(parsed, lang_name)

    def _load_midi_common(self, parsed_result, lang_name: str):
        self.song_is_ending = False
        self.lyrics_end_cleared = False
        try:
            self.parsed = parsed_result
            # --- REMOTE UPGRADE: HOOK TEMPO MAP ---
            if self.parsed:
                self.tempo_map = self.parsed.get('tempo_map', [])
            # --------------------------------------
            lyric_tuples = self.parsed['lyric_events_ticks']
            self.lines = build_lines_from_fragments(lyric_tuples)
            log_lyric(f"Parsed {len(self.lines)} lyric lines — lang={lang_name}")

            # --- Authored chord-name track (e.g. "CHORD NAME"/"Chords") ---
            # parse_midi_file() already excludes these from lyric_events_ticks
            # entirely (see parsers.py: _is_chord_track_name). If present,
            # they drive the Chords Display directly via time-lookup instead
            # of relying on real-time note detection — see
            # _update_chord_display().
            self._authored_chord_events = list(self.parsed.get('chord_events_ticks', []))
            self._authored_chord_idx = 0
            self._chord_stable_name = ""
            self._chord_stable_count = 0
            if self._authored_chord_events:
                log_lyric(f"Found {len(self._authored_chord_events)} authored chord "
                           f"events — Chords Display will use the MIDI chord track")

            if self.settings.get('romanization_enabled', False):
                lang_key = lang_name.upper()
                # List of keywords that imply Romanization is valid
                target_langs = ['CHINA', 'CHINESE', 'KOREA', 'JAPAN', 'MAN', 'CAN',
                                'TAI', 'MINNAN', 'VIETNAM']
                is_target_lang = any(k in lang_key for k in target_langs)

                for line in self.lines:
                    txt = line.full_text()
                    # Only apply if Language is CJK-related OR text strictly contains CJK characters
                    # AND ensure we don't romanize empty lines
                    if txt.strip() and (is_target_lang or romanizer.is_cjk(txt)):
                        line.romanized = romanizer.get_romanization(txt, lang_name)
                    else:
                        line.romanized = ""

        except Exception as e:
            print(f"Load Error: {e}")
            self.lines = []
            self.parsed = None
            self._authored_chord_events = []
            self._authored_chord_idx = 0

        fm = QFontMetrics(self.painter.font)
        for ln in self.lines:
            total = 0.0
            for frag in ln.fragments:
                w = fm.horizontalAdvance(frag.text)
                frag.width_px = float(w)
                total += frag.width_px
            ln.total_width_px = float(total)

        self.top_line_index = 0
        self.bottom_line_index = 1 if len(self.lines) > 1 else 0
        self._update_painter_lines()
        self.painter.set_highlights(0.0, 0.0)
        metadata = self.parsed.get('metadata', {}) if self.parsed else {}
        self.painter.set_metadata(metadata)
        self.painter.set_countdown_state("")

        # --- Auto Ruby Toggle ---
        # Ruby (furigana) is only meaningful for Japanese songs.
        # If the user has ruby_enabled ON in settings, activate it only when
        # the current song is Japanese; suppress it for all other languages.
        if self.settings.get('ruby_enabled', False):
            lang_key = lang_name.upper()
            is_japanese = any(k in lang_key for k in ['JAPAN', 'JAP', 'JP'])
            self.painter.set_ruby_enabled(is_japanese)
            if is_japanese:
                log_lyric(f"Ruby ON for Japanese song (lang={lang_name})")
            else:
                log_lyric(
                    f"Ruby suppressed for non-Japanese song (lang={lang_name})")

        ## --- REMOTE UPGRADE: BROADCAST SONG DICTIONARY ---
        if self.remote_thread and self.remote_thread.isRunning() and self.lines:
            try:
                ppqn = self.parsed.get('ticks_per_beat', 480)
                tempo_map = self.parsed.get('tempo_map', [])

                # Extract Tempo Map safely
                js_tempo_map = []
                for t in tempo_map:
                    if isinstance(t, dict):
                        js_tempo_map.append(t)
                    elif isinstance(t, (list, tuple)) and len(t) >= 2:
                        js_tempo_map.append({"tick": t[0], "mpqn": t[1]})

                # 1. Flatten all fragments to easily calculate gaps (JS Logic)
                all_frags = []
                for line in self.lines:
                    for frag in line.fragments:
                        all_frags.append(frag)

                # 2. Calculate endTick for each fragment
                for i in range(len(all_frags)):
                    curr = all_frags[i]
                    if i + 1 < len(all_frags):
                        nxt = all_frags[i + 1]
                        gap = nxt.abs_tick - curr.abs_tick
                        # Hard cap the lyric fill duration! (JS gap > currentPPQN * 4)
                        duration = (ppqn * 2) if gap > (ppqn * 4) else gap
                    else:
                        # Last syllable fallback
                        duration = ppqn * 2

                    # Inject calculated endTick temporarily
                    curr._endTick = curr.abs_tick + duration

                # 3. Build the exact "lines > syllables" array JS expects
                js_lines = []
                for line in self.lines:
                    syllables = []
                    for frag in line.fragments:
                        syllables.append({
                            "text": frag.text,
                            "startTick": frag.abs_tick,
                            "endTick": getattr(frag, '_endTick', frag.abs_tick + (ppqn * 2))
                        })

                    speaker_tag = line.speaker_tag.replace("@", "").lower() if line.speaker_tag else ""
                    js_lines.append({
                        "speaker": speaker_tag,
                        "syllables": syllables
                    })

                    # 4. Final Payload Assembly (MOVED OUTSIDE THE LOOP)
                dict_data = {
                    "type": "SONG_LOADED",
                    "ppqn": ppqn,
                    "tempoMap": js_tempo_map,
                    "lines": js_lines
                }

                self.current_song_dict = dict_data
                # broadcast_state automatically converts the dict to a JSON string
                self.remote_thread.worker.broadcast_state(dict_data)
            except Exception as e:
                print(f"[Remote] Failed to build/send song dictionary: {e}")
        # -------------------------------------------------

    def _apply_title_romanization(self, meta):
        # Check muna kung naka-ON ang setting
        if not self.settings.get('romanization_enabled', False):
            return

        title = meta.get('t', '')
        # If title already has a slash, assume it is already processed or has a subtitle.
        # This stops "Title / Rom / Rom" from happening.
        if " / " in title:
            return

        # Try to get language from metadata 'lag' (Language) tag if available
        lang_hint = meta.get('lag', '')

        # If not in meta, try to infer from loaded song database if we are playing one
        if not lang_hint and self.current_song_code_playing:
            song = self.find_song_by_code(self.current_song_code_playing)
            if song:
                lang_hint = song.get('langName', '')

        if title and romanizer.is_cjk(title):
            try:
                # Pass lang_hint to ensure correct JAP/CHI handling
                rom = romanizer.get_romanization(title, lang_hint)

                if rom and rom.strip() != title.strip():
                    meta['t'] = f"{title} / {rom}"
            except Exception as e:
                print(f"Title Romanization Error: {e}")

    def _update_painter_lines(self):
        top_line = self.lines[self.top_line_index] if self.top_line_index < len(
            self.lines) else None
        bottom_line = self.lines[
            self.bottom_line_index] if self.bottom_line_index < len(
            self.lines) else None

        # Extract data safely
        t_text = top_line.full_text() if top_line else ""
        t_tag = top_line.speaker_tag if top_line else ""
        t_rom = top_line.romanized if top_line else ""

        b_text = bottom_line.full_text() if bottom_line else ""
        b_tag = bottom_line.speaker_tag if bottom_line else ""
        b_rom = bottom_line.romanized if bottom_line else ""

        # Pass objects (top_line, bottom_line) at indices 4 and 9
        self.painter.set_lines(
            t_text, self.top_line_index, t_tag, t_rom, top_line,
            b_text, self.bottom_line_index, b_tag, b_rom, bottom_line
        )

    def cycle_chorus_mp3_volume(self):
        """Cycles MP3 volume in Chorus Mode (0-10 steps) independently of MIDI."""
        # Cycle 0 -> 10 (Step up, loop back to 0)
        self.chorus_mp3_level = (self.chorus_mp3_level + 1) % 11

        # Calculate effective volume: Master * (Level / 10)
        mp3_vol = int(self.current_master_vol * (self.chorus_mp3_level / 10.0))

        if self.current_transpose != 0:
            mp3_vol = 0  # Keep muted if transposed
        #

        if self.mp3_player:
            self.mp3_player.setVolume(mp3_vol)

            # Show Overlay (Generic Bar)
        self.painter.trigger_overlay("MP3 VOL", self.chorus_mp3_level, 0, 10)
        self.broadcast_remote_state()

    def on_transpose_up(self):
        if self.current_transpose < 8:
            self.current_transpose += 1
            self.update_transpose_display()
            self.apply_live_transpose()
            self.painter.trigger_overlay("KEY", self.current_transpose, -8, 8)
            self.broadcast_remote_state()

    def on_transpose_down(self):
        if self.current_transpose > -8:
            self.current_transpose -= 1
            self.update_transpose_display()
            self.apply_live_transpose()
            self.painter.trigger_overlay("KEY", self.current_transpose, -8, 8)
            self.broadcast_remote_state()

    def on_melody_cycle(self):
        if self.current_melody_level >= 8:
            self.current_melody_level = 0
        else:
            self.current_melody_level += 1
        if self.player_thread:
            self.player_thread.set_melody_level(self.current_melody_level)
        self.painter.trigger_overlay("MELODY", self.current_melody_level, 0, 8)
        self.broadcast_remote_state()

    def on_volume_up(self):
        self.set_global_volume(self.current_master_vol + 5)

    def on_volume_down(self):
        self.set_global_volume(self.current_master_vol - 5)

    def on_toggle_mute(self):
        """Toggle audio mute. Saves/restores the pre-mute volume so un-muting
        returns to the original level rather than setting to 0."""
        if not hasattr(self, '_pre_mute_vol'):
            self._pre_mute_vol = 0
        if self.current_master_vol > 0:
            # Currently audible — mute
            self._pre_mute_vol = self.current_master_vol
            self.set_global_volume(0)
            self.painter.trigger_overlay("VOLUME", "MUTED", 0, 100)
            self.log_to_status("Audio Muted.")
        else:
            # Currently muted — restore
            restore_vol = self._pre_mute_vol if self._pre_mute_vol > 0 else 80
            self.set_global_volume(restore_vol)
            self.log_to_status(f"Audio Unmuted ({restore_vol}%).")

    def on_tempo_up(self, from_bracket_key=False):
        if from_bracket_key and self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            if s and s.get('type') == 'user_mtv' and self.video_thread:
                self.video_thread.seek_relative_ms(5000)
                self.log_to_status("Forward 5s >>")
                self.painter.trigger_overlay("MODE", ">> 5s", 0, 0)
                return
        if self.current_tempo_idx < 8:
            self.current_tempo_idx += 1
            ratio = 1.0 + (self.current_tempo_idx * 0.05)
            if ratio <= 0.05: ratio = 0.05
            if self.player_thread:
                self.player_thread.set_tempo_ratio(ratio)
            if self.mp3_player:
                self.mp3_player.set_rate(ratio)
            self.painter.trigger_overlay("TEMPO", self.current_tempo_idx, -8, 8)
            self._remote_heartbeat_tick()
            self.broadcast_remote_state()

    def on_tempo_down(self, from_bracket_key=False):
        if from_bracket_key and self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            if s and s.get('type') == 'user_mtv' and self.video_thread:
                self.video_thread.seek_relative_ms(-5000)
                self.log_to_status("<< Backward 5s")
                self.painter.trigger_overlay("MODE", "<< 5s", 0, 0)
                return
        if self.current_tempo_idx > -8:
            self.current_tempo_idx -= 1
            ratio = 1.0 + (self.current_tempo_idx * 0.05)
            if ratio <= 0.05: ratio = 0.05
            if self.player_thread:
                self.player_thread.set_tempo_ratio(ratio)
            if self.mp3_player:
                self.mp3_player.set_rate(ratio)
            self.painter.trigger_overlay("TEMPO", self.current_tempo_idx, -8, 8)
            self._remote_heartbeat_tick()
            self.broadcast_remote_state()

    def on_mpx(self):
        is_user_mp3 = False
        if self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            if s and s.get('type') == 'user_mp3':
                is_user_mp3 = True
        if self.is_chorus_active() and not is_user_mp3:
            self.cycle_chorus_mp3_volume()
        else:
            self.toggle_multiplex()

    def update_transpose_display(self):
        self.transpose_label.setText(f"Key: {self.current_transpose:+d}")

    def apply_live_transpose(self):
        # Calculate the rate change caused by transposition
        # Formula: 2 ^ (semitones / 12)
        if self.current_transpose == 0:
            transpose_rate = 1.0
        else:
            transpose_rate = 2.0 ** (self.current_transpose / 12.0)

        # 1. Apply to MIDI
        if self.player_thread:
            # Apply Pitch Shift to MIDI (This works perfectly without spee
            self.player_thread.update_safe_transpose(self.current_transpose,
                                                     send_notes_off=True)

            base_ratio = 1.0 + (self.current_tempo_idx * 0.05)
            if base_ratio <= 0.05: base_ratio = 0.05
            self.player_thread.set_tempo_ratio(base_ratio)

        # 2. Apply to MP3
        if self.mp3_player:
            # This keeps MP3 rate at 1.0 so it doesn't desync
            self.mp3_player.set_transpose(self.current_transpose)

        if self.is_chorus_active() and self.mp3_player:
            if self.current_transpose != 0:
                # Transposed: Mute MP3 so only MIDI (pitch-shifted) is heard
                self.mp3_player.setVolume(0)
                self.log_to_status(
                    f"Key {self.current_transpose:+d}: MP3 Muted (MIDI Only)")
            else:
                # Normal Key (0): Restore MP3 Volume based on current settings
                target_vol = int(
                    self.current_master_vol * (self.chorus_mp3_level / 10.0))
                self.mp3_player.setVolume(target_vol)
                self.log_to_status("Key Normal: MP3 Audio Restored")
        #

        self.settings['midi_transpose'] = self.current_transpose

    def toggle_multiplex(self):
        # if self.is_chorus_active():
        # self
        # return

        modes = ["STEREO", "LEFT", "RIGHT", "MIXED"]
        try:
            current_idx = modes.index(self.multiplex_mode)
        except ValueError:
            current_idx = 0

        new_idx = (current_idx + 1) % len(modes)
        self.multiplex_mode = modes[new_idx]

        self.painter.trigger_overlay("MPX", self.multiplex_mode, 0, 0)
        self.apply_multiplex_mode()
        self._refresh_remote_window()

    def apply_multiplex_mode(self):
        # 1. Convert mode string to VLC integer constant
        val = 1  # Default Stereo

        # VLC Constants:
        # 1 = Stereo
        # 3 = Left
        # 4 = Right
        # 2 = ReverseStereo (Ginagamit natin ito as Mixed/Mono)

        if self.multiplex_mode == "LEFT":
            val = 3
        elif self.multiplex_mode == "RIGHT":
            val = 4
        elif self.multiplex_mode == "MIXED":
            val = 2

        # 2. Apply to MP3 Player (if active)
        if self.mp3_player:
            if hasattr(self.mp3_player, 'set_channel_mode'):
                self.mp3_player.set_channel_mode(self.multiplex_mode)

        if self.video_thread and hasattr(self.video_thread, 'set_channel'):
            try:
                # Direct integer value ang ipapasa natin sa VideoWorker
                self.video_thread.set_channel(val)
                print(f"Applied MTV Channel Mode: {self.multiplex_mode} -> {val}")
            except Exception as e:
                print(f"Failed to set MTV multiplex: {e}")

    def _space_playback_allowed(self):
        setup = getattr(self, 'setup_screen', None)
        if setup is not None and setup.is_visible():
            return False
        return bool(self.current_song_code_playing and not self.voucher_entry_active
                    and self.painter.ui_state == 'PLAYING')

    def _update_space_hold(self, hold):
        if getattr(self, '_keyboard_hold', None) is not hold:
            return
        if not self._space_playback_allowed() or KaraokeApp._manual_skip_blocked(self):
            self._keyboard_hold = None
            self._space_consumed = True
            self.painter.skip_hold_remaining = 0
            self.painter.update()
            return
        elapsed = time.monotonic() - hold[1]
        if self.search_active:
            self.toggle_search()
            self._keyboard_hold = hold
            self.painter.overlay_renderer.hide_touch_popup()
        self.painter.skip_hold_remaining = max(0, 3.0-elapsed)
        self.painter.update()
        if elapsed >= 3:
            self._finish_space_hold(hold)
        else:
            QTimer.singleShot(50, lambda: self._update_space_hold(hold))

    def _finish_space_hold(self, hold):
        if getattr(self, '_keyboard_hold', None) is not hold:
            return
        self._keyboard_hold = None
        self._space_consumed = True
        self.painter.skip_hold_remaining = 0
        self.painter.update()
        if self._space_playback_allowed() and not KaraokeApp._manual_skip_blocked(self):
            if self.search_active:
                self.toggle_search()
            self._on_next_with_fadeout()

    def keyReleaseEvent(self, event):
        if event.key() != Qt.Key_Space or event.isAutoRepeat():
            return
        hold = getattr(self, '_keyboard_hold', None)
        if hold is None:
            self._space_consumed = False
            return
        elapsed = time.monotonic()-hold[1]
        self.painter.skip_hold_remaining = 0
        self.painter.update()
        if elapsed >= 3:
            self._finish_space_hold(hold)
        elif elapsed < .4:
            self._keyboard_hold = None
            if len(hold)>2 and hold[2] and self.search_active:
                self.handle_search_input(Qt.Key_Space, ' ')
            elif self._space_playback_allowed():
                self.on_play_pause()
        else:
            self._keyboard_hold = None
        self._space_consumed = False

    def focusNextPrevChild(self, next_child: bool) -> bool:
        # Keep Tab available for toggling the Queue overlay instead of focus-cycling.
        return False

    def keyPressEvent(self, event: QKeyEvent):
        key = event.key()
        text = event.text()

        if getattr(self, '_closing', False):
            return
        if key == Qt.Key_Space and not self.voucher_entry_active:
            if not event.isAutoRepeat() and not getattr(self, '_keyboard_hold', None) and not getattr(self, '_space_consumed', False):
                hold = (key, time.monotonic(), self.search_active)
                self._keyboard_hold = hold
                QTimer.singleShot(400, lambda: self._update_space_hold(hold))
            return
        if self.search_active and key != Qt.Key_F1:
            self.handle_search_input(key, text)
            return

        # Projector Mode: light the matching button on the Remote Control
        if self.is_projector_mode and self.remote_window is not None:
            try:
                self.remote_window.light_key_event(event)
            except Exception:
                pass

        # If the Music Box is playing, any key press stops it and rearms
        # using the full configured interval (not the short 3-second gap).
        if self.music_box_active:
            self._interrupt_music_box()
            # Fall through — still process the key normally below.

        # ── Projector Mode: the Remote Control window has its own search, so
        # the search shortcut is ignored here. F1 (help) still works. ──
        if self.is_projector_mode and self.event_matches_key_binding(event, "key_open_menu"):
            return

        # F1 = shortcut guide, available even in coin mode (it exposes nothing
        # an operator would not want a customer to see).
        if key == Qt.Key_F1:
            self.show_shortcut_guide()
            return

        # ── Coin Mode: function keys are dead until a voucher is accepted ──
        # (locked = Coin Mode, no credits, no song playing). Operator escape
        # hatch so Setup is never unreachable: Ctrl+Alt+F9.
        if Qt.Key_F1 <= key <= Qt.Key_F12:
            _mods = event.modifiers()
            _on_voucher = self._on_voucher_screen()
            if key == Qt.Key_F9 and (_mods & Qt.ControlModifier) and (_mods & Qt.AltModifier):
                if not _on_voucher or self._ask_setup_password():
                    self.on_open_settings()
                return
            # F9 on the Enter Voucher screen: password first (default 0000).
            if key == Qt.Key_F9 and _on_voucher and not (_mods & Qt.ControlModifier):
                if self._ask_setup_password():
                    self.on_open_settings()
                return
            if self._fkeys_locked():
                self.log_to_status(
                    f"Function keys are locked — insert a voucher first "
                    f"({self._voucher_key_name()} or just type the code).")
                return

        if (
                event.modifiers() & Qt.ControlModifier and key == Qt.Key_B) or self.event_matches_key_binding(
            event, "key_bgv_cycle"):
            try:
                self.cycle_background_mode()
            except Exception:
                pass
            return

        if self.event_matches_key_binding(event, "key_song_menu"):
            self.on_open_song_menu()
            return

        # Esc = Settings (operator request). Search, voucher entry and the setup
        # screen consume Esc earlier, so it still means "cancel" there.
        if key == Qt.Key_Escape and not (self.search_active or self.voucher_entry_active):
            self._mouse_open_settings()
            return

        # Ctrl+F2 = quick Coin Mode / Free Mode switch (also in Setup).
        # Plain F2 belongs to the Melody binding and is left alone here.
        if key == Qt.Key_F2 and (event.modifiers() & Qt.ControlModifier):
            self.toggle_coin_mode()
            return

        # Voucher entry key (rebindable in Key Shortcuts, default Ctrl+V).
        # A Ctrl combo, so it never clashes with typing letters into a code.
        if self.event_matches_key_binding(event, "key_voucher") \
                and not self.search_active:
            if self.coin_mode_enabled():
                if self.is_projector_mode and self.remote_window is not None:
                    self.remote_window.focus_voucher_box()
                else:
                    self.toggle_voucher_entry()
            else:
                self.log_to_status("Coin Mode is off (Free Mode) — no voucher needed.")
            return

        # Cycle the voucher ticket used for new reservations (Auto -> #1 -> #2 ...).
        if self.event_matches_key_binding(event, "key_ticket_next") \
                and not self.search_active and not self.voucher_entry_active:
            self.cycle_ticket()
            return

        if key == Qt.Key_F3:
            self.on_mpx();
            return

        if key == Qt.Key_F4 and (event.modifiers() & Qt.ControlModifier):
            self.show_mini_timer = not self.show_mini_timer
            state_text = "ON" if self.show_mini_timer else "OFF"
            self.log_to_status(f"Progress Bar: {state_text}")
            return

        if self.search_active:
            self.handle_search_input(key, text)
            return

        if self.voucher_entry_active:
            self.handle_voucher_input(key, text)
            return

        # Space = play / pause (universal for media players). Search and voucher
        # entry consume Space above (they use it as a typed character).
        if key == Qt.Key_Space:
            self.on_play_pause()
            return

        # Coin/credit system: while locked out (0 credits) and idle, typing
        # straight away (no shortcut needed) starts/continues voucher entry — so
        # the idle screen never falls back into normal song-code entry
        # (and its "song found" preview) while it's showing "Enter Voucher".
        if (self.coin_mode_enabled() and not self.credits.has_credit()
                and self._voucher_entry_allowed()
                and (int(event.modifiers()) & ~int(Qt.KeypadModifier))
                in (int(Qt.NoModifier), int(Qt.ShiftModifier))):
            if (Qt.Key_0 <= key <= Qt.Key_9) or (Qt.Key_A <= key <= Qt.Key_Z) \
                    or key == Qt.Key_Backspace:
                self._start_voucher_entry()
                self.handle_voucher_input(key, text)
                return

        is_playback = self.painter.show_lyrics

        if key == Qt.Key_F11 or self.event_matches_key_binding(event,
                                                               "key_fullscreen"):
            self.fullscreen_btn.toggle()
            self.toggle_fullscreen(self.fullscreen_btn.isChecked())
            return

        if key == Qt.Key_F9 and (event.modifiers() & Qt.ControlModifier):
            self.on_open_bassmidi_settings()
            return

        if key == Qt.Key_F9:
            self._mouse_open_settings()
            return

        if key == Qt.Key_D and (
                event.modifiers() & (Qt.ControlModifier | Qt.AltModifier)) == (
                Qt.ControlModifier | Qt.AltModifier):
            self.on_open_diagnostics()
            return

        if self.event_matches_key_binding(event, "key_add_midi"):
            self.on_add_midi()
            return

        if self.event_matches_key_binding(event, "key_hide_buttons"):
            if not self.isFullScreen():
                current_visible = self.top_widget.isVisible()
                new_state = not current_visible
                self.top_widget.setVisible(new_state)
                self.settings['hide_top_buttons'] = not new_state
            return

        if self.event_matches_key_binding(event, "key_smart_link"):
            # Check current state based on thread existence
            is_server_running = (
                    self.remote_thread is not None and self.remote_thread.isRunning())

            if is_server_running:
                # Turn OFF
                self.stop_remote_server()
                self.settings['enable_remote_server'] = False
                self.settings['show_smart_link'] = False
                self.painter.set_show_smart_link(False)
                self.painter.trigger_overlay("LINK", "SMART LINK OFF", 0, 0)
                self.log_to_status("Remote Server & Smart Link Disabled.")
            else:
                # Turn ON
                self.settings['enable_remote_server'] = True
                self.settings['show_smart_link'] = True
                self.init_remote_server()
                # Wait briefly for IP to generate (init_remote_server updates painter async)
                self.painter.set_show_smart_link(True)
                self.painter.trigger_overlay("LINK", "SMART LINK ON", 0, 0)
                self.log_to_status("Remote Server & Smart Link Enabled.")

            # Save the state so it persists next restart
            self.save_config()
            return

        if self.event_matches_key_binding(event, "key_melody"):
            self.on_melody_cycle();
            return

        if key == Qt.Key_VolumeUp or self.event_matches_key_binding(event,
                                                                    "key_volume_up"):
            self.on_volume_up();
            return
        elif key == Qt.Key_VolumeDown or self.event_matches_key_binding(event,
                                                                        "key_volume_down"):
            self.on_volume_down();
            return

        if key == Qt.Key_VolumeMute or self.event_matches_key_binding(event,
                                                                      "key_mute"):
            self.on_toggle_mute();
            return

        if self.event_matches_key_binding(event, "key_left"):
            self.navigate_queue(-1);
            return
        elif self.event_matches_key_binding(event, "key_right"):
            self.navigate_queue(1);
            return
        elif self.event_matches_key_binding(event, "key_cancel"):
            self.cancel_selected_reservation();
            return

        if key == Qt.Key_Enter or key == Qt.Key_Return:
            self.on_enter_key();
            return

        if (event.modifiers() & Qt.ControlModifier) and key == Qt.Key_R:
            self.replay_song()
            return

        if (event.modifiers() & Qt.ControlModifier) and key == Qt.Key_O:
            self.toggle_ranking_screen()
            return

        if self.event_matches_key_binding(event, "key_playback_mode"):
            self.toggle_playback_mode()
            return

        if self.event_matches_key_binding(event, "key_queue") or (
            key == Qt.Key_Tab and event.modifiers() == Qt.NoModifier
        ):
            if hasattr(self, 'mouse_controls'):
                self.mouse_controls._toggle_queue()
            return

        if self.event_matches_key_binding(event, "key_next"):
            self.request_manual_next()
            return

        if self.event_matches_key_binding(event, "key_first_res"):
            if is_playback:
                self.reserve_song_first(self.playback_song_code_input)
                self.playback_song_code_input = ""
                self.update_playback_input_display()
            else:
                self.reserve_song_first(self.current_song_code_input)
            return

        if self.event_matches_key_binding(event, "key_open_menu"):
            self.toggle_search();
            return

        if self.event_matches_key_binding(event, "key_transpose_up"):
            self.on_transpose_up();
            return
        elif self.event_matches_key_binding(event, "key_transpose_down"):
            self.on_transpose_down();
            return

        if key == Qt.Key_BracketRight or self.event_matches_key_binding(event,
                                                                        "key_tempo_up"):
            self.on_tempo_up(from_bracket_key=(key == Qt.Key_BracketRight));
            return

        elif key == Qt.Key_BracketLeft or self.event_matches_key_binding(event,
                                                                         "key_tempo_down"):
            self.on_tempo_down(from_bracket_key=(key == Qt.Key_BracketLeft));
            return

        if self.event_matches_key_binding(event, "key_reserve"):
            self.on_enter_key()
            return

        if Qt.Key_0 <= key <= Qt.Key_9:
            if is_playback and not self._coin_can_reserve():
                self._notify_no_credit_reserve()
                return
            if not is_playback:
                if self.intro_player:
                    self.intro_player.stop()
                    self.intro_player = None
                # Stop MIDI intro/SFX when a number is pressed
                self.midi_sfx.stop()
                if self.player_thread and self.player_thread.is_alive():
                    self.player_thread.stop()
                    self.player_thread = None
                self.sound_bank.play_digit(text)

            if is_playback:
                self.playback_song_code_input += text
                if len(self.playback_song_code_input) > 6:
                    self.playback_song_code_input = self.playback_song_code_input[
                        -6:]
                self.update_playback_input_display()
            else:
                if self.painter.idle_mode != 'SELECT':
                    self.painter.idle_mode = 'SELECT'
                    self.painter.update()

                self.current_song_code_input += text
                if len(self.current_song_code_input) > 6:
                    self.current_song_code_input = self.current_song_code_input[-6:]
                self.update_idle_display()

            self.input_clear_timer.start(10000)  # 10 Seconds
            return

        elif key == Qt.Key_Backspace:
            if is_playback:
                if self.playback_song_code_input:
                    self.playback_song_code_input = self.playback_song_code_input[
                        :-1]
                    self.update_playback_input_display()
            else:
                if self.current_song_code_input:
                    self.current_song_code_input = self.current_song_code_input[:-1]
                    self.update_idle_display()
            self.input_clear_timer.start(10000)
            return

        super().keyPressEvent(event)

    def on_enter_key(self):
        if getattr(self, '_closing', False) or self.painter.ui_state in ('SCORING', 'RANKING', 'LOADING'):
            return
        playing = bool(self.current_song_code_playing)
        code = self.playback_song_code_input if self.painter.show_lyrics else self.current_song_code_input
        action = enter_action(bool(code), self.search_active, self.is_paused, playing)
        if action == ENTER_RESUME:
            self.on_play_pause()
        elif action == ENTER_OPEN_SEARCH:
            self._mouse_open_search()
        elif action == ENTER_RESERVE_CODE:
            self.reserve_song(code)
            self.playback_song_code_input = ''
            self.update_playback_input_display()
        elif action == ENTER_PLAY_CODE:
            self.current_song_code_input = ''
            self.update_idle_display()
            self.play_song_by_code(code)

    def on_reserve_button_press(self):
        if self.painter.show_lyrics:
            self.reserve_song(self.playback_song_code_input)
        else:
            self.reserve_song(self.current_song_code_input)

        # --- REMOTE UPGRADE: QUEUE UI FIX ---

    @staticmethod
    def _resolve_midi_output_names(output_name: str, output_name_2: str, dual_mode: bool):
        """Fall back to an OS MIDI port (e.g. Microsoft GS Wavetable Synth) when
        BASSMIDI is selected but no valid SoundFont (.sf2/.sf3) is loaded."""
        if not (isinstance(output_name, str) and "BASSMIDI" in output_name):
            return output_name, output_name_2, dual_mode
        try:
            from megaoke.media.bassmidi import bassmidi_driver
            from megaoke.media.audio import get_output_names
            sf_path = ""
            if hasattr(bassmidi_driver, "get_config"):
                sf_path = str(bassmidi_driver.get_config().get("soundfont", "") or "")
            sf_ready = bool(getattr(bassmidi_driver, "_sfhandle", 0)) or (
                bool(sf_path) and os.path.isfile(sf_path)
            )
            if not sf_ready:
                for port in get_output_names():
                    if "BASSMIDI" not in port:
                        return port, port, False
        except Exception:
            pass
        return output_name, output_name_2, dual_mode

    def _init_overlay_manager(self):
        self.overlay_manager = SecondaryWindowManager(
            self, auto_dismiss_sec=self.settings.get('overlay_auto_dismiss_sec', 10)
        )
        self.overlay_manager.install()
        self.overlay_manager.register(
            "queue",
            is_open=lambda: bool(self.mouse_controls.panel.isVisible()),
            close_fn=lambda: self.mouse_controls.panel.hide(),
            widget=self.mouse_controls.panel,
            toggle_rect_fn=lambda: self._widget_global_rect(self.mouse_controls),
            auto_dismiss=True,
            close_on_transition=True,
            click_outside_dismiss=True,
        )
        self.overlay_manager.register(
            "search",
            is_open=lambda: bool(self.search_active),
            close_fn=self._close_search_immediate,
            rect_fn=self.painter.search_panel_global_rect,
            toggle_rect_fn=lambda: self._widget_global_rect(self.mouse_controls),
            set_opacity_fn=self.painter.set_search_opacity,
            auto_dismiss=True,
            close_on_transition=True,
            click_outside_dismiss=True,
        )
        self.overlay_manager.register(
            "setup",
            is_open=lambda: bool(self.setup_screen.is_visible()),
            close_fn=self._close_setup_immediate,
            rect_fn=self.setup_screen.panel_global_rect,
            toggle_rect_fn=lambda: self._widget_global_rect(self.mouse_controls),
            set_opacity_fn=self.setup_screen.set_opacity,
            auto_dismiss=True,
            close_on_transition=True,
            click_outside_dismiss=True,
        )
        self.mouse_controls.queue_opened.connect(
            lambda: self.overlay_manager.notify_opened("queue", animated=True)
        )
        self.mouse_controls.queue_closing.connect(
            lambda: self.overlay_manager.dismiss("queue", animated=True, restore_focus=True)
        )

    @staticmethod
    def _widget_global_rect(widget):
        if widget is None or not widget.isVisible():
            return None
        r = widget.rect()
        return QRect(widget.mapToGlobal(r.topLeft()), r.size())

    def _close_search_immediate(self):
        self.painter.overlay_renderer.hide_touch_popup()
        if self.search_active:
            self.search_active = False
            self.search_input_buffer = ""
            self.search_selection_index = 0
            self.painter.idle_mode = 'SELECT'
            self.idle_cycle_timer.stop()
            self.idle_cycle_timer.start()
            self.sync_search_ui()
        self.painter.set_search_opacity(1.0)

    def _close_setup_immediate(self):
        if self.setup_screen.is_visible():
            self.setup_screen.hide()
        self.setup_screen.set_opacity(1.0)

    def _persist_queue(self):
        if getattr(self, '_queue_persistence_disabled', False):
            return
        save_queue_atomic(
            self.song_queue,
            current_song_code=getattr(self, 'current_song_code_playing', ''),
        )

    def _restore_persisted_queue(self):
        if getattr(self, '_queue_persistence_disabled', False):
            return
        load_queue_safe(self.song_queue)
        if not self.song_queue.is_empty():
            self.update_queue_ui()

    def _find_duplicate_in_queue(self, queue_code: str, song: Optional[dict]):
        norm_code = str(queue_code or "").lstrip("0") or str(queue_code or "")
        norm_title = str((song or {}).get('name', '') or '').strip().lower()
        norm_artist = str((song or {}).get('artistName', '') or '').strip().lower()
        for idx, entry in enumerate(self.song_queue.entries(), 1):
            e_code = str(entry.code or "").lstrip("0") or str(entry.code or "")
            if e_code == norm_code:
                return idx, entry
            if norm_title and norm_artist:
                existing = self.find_song_by_code(entry.code)
                if existing:
                    ex_title = str(existing.get('name', '') or '').strip().lower()
                    ex_artist = str(existing.get('artistName', '') or '').strip().lower()
                    if ex_title == norm_title and ex_artist == norm_artist:
                        return idx, entry
        return None

    def _confirm_duplicate_queue(self, queue_code: str, song: Optional[dict]) -> bool:
        dup = self._find_duplicate_in_queue(queue_code, song)
        if dup is None:
            return True
        pos, _entry = dup
        title = (song or {}).get('name', '') or queue_code
        artist = (song or {}).get('artistName', '') or ''
        label = f"{title} - {artist}" if artist else title
        dlg = DuplicateQueueDialog(
            label,
            code_str=str(queue_code).zfill(6),
            position_text=f"Position #{pos}",
            parent=self._skip_confirm_parent(),
        )
        return self._exec_modal_with_fade(dlg)

    def _exec_modal_with_fade(self, dialog: QDialog) -> bool:
        from PyQt5.QtCore import QPropertyAnimation, QEasingCurve
        dialog.setWindowOpacity(0.0)
        anim = QPropertyAnimation(dialog, b"windowOpacity", dialog)
        anim.setDuration(150)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        QTimer.singleShot(0, anim.start)
        accepted = (dialog.exec_() == QDialog.Accepted)
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.restore_main_focus()
        return accepted

    def update_queue_ui(self):
        total = len(self.song_queue)
        display_limit = int(self.settings.get('queue_display_limit', 8))

        start_index = 0
        if self.queue_selection_index != -1:
            if self.queue_selection_index >= display_limit:
                start_index = self.queue_selection_index - (display_limit - 1)
            start_index = max(0, min(start_index, total - display_limit))
            if start_index < 0: start_index = 0

        end_index = min(start_index + max(display_limit, 24), total)
        all_entries = self.song_queue.entries()
        display_queue_entries = all_entries[start_index: end_index]
        # Painter expects strings, so extract .code (and titles for swap-fade)
        display_queue = [entry.code for entry in display_queue_entries]
        display_titles = []
        for entry in display_queue_entries:
            s = self.find_song_by_code(entry.code)
            display_titles.append(s.get('name', '') if s else '')

        visual_selected_index = -1
        if self.queue_selection_index != -1:
            visual_selected_index = self.queue_selection_index - start_index
            if not (0 <= visual_selected_index < len(
                    display_queue)): visual_selected_index = -1

        info_text = ""
        if self.queue_selection_index != -1 and 0 <= self.queue_selection_index < total:
            code = all_entries[self.queue_selection_index].code
            song = self.find_song_by_code(code)
            if song:
                info_text = f"[{self.queue_selection_index + 1}/{total}] {song.get('name', 'Unknown')} - {song.get('artistName', 'Unknown')}"
            else:
                info_text = f"[{self.queue_selection_index + 1}/{total}] Unknown Song"

        self.painter.set_queue(display_queue, total, visual_selected_index,
                               info_text, next_index=0 if start_index == 0 and total else -1,
                               titles=display_titles)
        if hasattr(self, 'mouse_controls'):
            songs = []
            for entry in all_entries:
                song = self.find_song_by_code(entry.code) or {}
                songs.append((entry.code, song.get('name', entry.code), song.get('artistName', '')))
            self.mouse_controls.set_queue(songs, [entry.slot_id for entry in all_entries])
        self.update_now_playing_info()

    def _reorder_upcoming_songs(self, slot_ids):
        if getattr(self, '_closing', False):
            return
        entries = self.song_queue.entries()
        selected = entries[self.queue_selection_index].slot_id if 0 <= self.queue_selection_index < len(entries) else None
        if self.song_queue.reorder(slot_ids):
            self.queue_selection_index = next((i for i, entry in enumerate(self.song_queue.entries())
                                               if entry.slot_id == selected), -1)
            if hasattr(self, '_persist_queue'):
                self._persist_queue()
            self.broadcast_remote_state()
        # A stale drop can race a naturally advancing song; redraw the real queue.
        self.update_queue_ui()

    def _remove_upcoming_song(self, slot_id):
        if getattr(self, '_closing', False):
            return
        for index, entry in enumerate(self.song_queue.entries()):
            if entry.slot_id == slot_id:
                self.queue_selection_index = index
                self.cancel_selected_reservation()
                return
        self.update_queue_ui()

    def clear_queue_selection(self):
        self.queue_selection_index = -1
        self.update_queue_ui()

    def navigate_queue(self, direction):
        total = len(self.song_queue)
        if total == 0: return
        if self.queue_selection_index == -1:
            if direction > 0:
                self.queue_selection_index = 0
            else:
                self.queue_selection_index = total - 1
        else:
            self.queue_selection_index += direction
            if self.queue_selection_index < 0:
                self.queue_selection_index = total - 1
            elif self.queue_selection_index >= total:
                self.queue_selection_index = 0
        self.queue_selection_timer.start(7000)
        self.update_queue_ui()

    def cancel_selected_reservation(self):
        if self.song_queue.is_empty() or self.queue_selection_index == -1: return
        real_index = self.queue_selection_index
        if 0 <= real_index < len(self.song_queue):
            removed_entry = self.song_queue.remove_by_index(real_index)
            if removed_entry:
                removed_code = removed_entry.code
                self.log_to_status(f"Cancelled reservation: {removed_code}")
                removed_song = self.find_song_by_code(removed_code)
                log_queue_remove(
                    f"{removed_code} — {removed_song.get('name', '?') if removed_song else '?'} (slot {real_index + 1})")

            if self.queue_selection_index >= len(self.song_queue):
                self.queue_selection_index = max(0, len(self.song_queue) - 1)

            if self.song_queue.is_empty():
                self.queue_selection_index = -1
                self.queue_selection_timer.stop()
            else:
                self.queue_selection_timer.start(7000)

            if hasattr(self, '_persist_queue'):
                self._persist_queue()
            self.update_queue_ui()
            self.broadcast_remote_state()

        # ----------------------------------------

    def request_manual_next(self):
        """Button Next. Score and ranking screens still advance immediately.
        Skipping a song that is actually playing goes through the confirm."""
        if self.painter.ui_state in ('SCORING', 'RANKING'):
            self.on_next_song()
            return
        self._on_next_with_fadeout()

    def _skip_confirm_parent(self):
        """In projector mode the song is on the TV, so the question stays on the laptop."""
        remote = getattr(self, 'remote_window', None)
        if getattr(self, 'is_projector_mode', False) and remote is not None and remote.isVisible():
            return remote
        return self

    def _confirm_skip_current_song(self):
        """Ask before a manual Next cuts off the song that is on right now."""
        if not self.current_song_code_playing or self.painter.ui_state != 'PLAYING':
            return True
        playing = getattr(self.painter, 'info_text_playing', '') or self.current_song_code_playing
        upcoming = getattr(self.painter, 'info_text_next', '') or ''
        if not upcoming or upcoming == 'None':
            upcoming = 'Nothing queued'
        dialog = SkipSongDialog(playing, upcoming, self._skip_confirm_parent())
        if hasattr(self, '_exec_modal_with_fade'):
            return self._exec_modal_with_fade(dialog)
        return dialog.exec_() == QDialog.Accepted

    def _confirm_play_song(self, code_str):
        """Ask before playing a chosen song immediately if another song is on."""
        if not self.current_song_code_playing or self.painter.ui_state != 'PLAYING':
            return True
        playing = getattr(self.painter, 'info_text_playing', '') or self.current_song_code_playing
        code = str(code_str).zfill(6)
        song = self.find_song_by_code(code) if hasattr(self, 'find_song_by_code') else None
        if song:
            name = song.get('name') or code
            artist = song.get('artistName') or ''
            chosen = f"{name} - {artist}" if artist else name
        else:
            chosen = code
        dialog = SkipSongDialog(playing, chosen, self._skip_confirm_parent())
        if hasattr(self, '_exec_modal_with_fade'):
            return self._exec_modal_with_fade(dialog)
        return dialog.exec_() == QDialog.Accepted

    def request_play_song(self, code_str):
        """Play a song immediately, confirming first if one is already playing."""
        if not self._confirm_play_song(code_str):
            self.log_to_status('Kept the current song.')
            return False
        self.play_song_by_code(str(code_str))
        return True

    def _on_next_with_fadeout(self):
        """Next-button handler: fade out graphics first, then advance the queue."""
        if self._manual_skip_blocked():
            self.log_to_status('Song finishing — waiting for the next queued song.')
            return
        if self.painter.ui_state in ('SCORING', 'RANKING'):
            return
        if not self._confirm_skip_current_song():
            self.log_to_status('Kept the current song.')
            return
        if hasattr(self, 'painter') and self.painter.ui_state == 'PLAYING':
            self.painter.start_graphics_fadeout(callback=self.on_next_song)
        else:
            self.on_next_song()

    def on_next_song(self):
        if getattr(self, '_closing', False):
            return
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.dismiss_all_on_transition()
        # Guard against re-entrant advances. There's a window — up to ~1.5s
        # with MIDI fadeout on — between a Next press and the next song
        # actually starting, during which the Next button is still
        # clickable and a song can also auto-advance on its own (song end,
        # ranking finished, etc). If a second on_next_song() call landed in
        # that window it used to kick off a fully independent second advance
        # sequence in parallel with the first; whichever one settled last
        # would win, which is why "Select a Song" sometimes flashed in over
        # "Next Song". Ignore duplicate calls until the current advance
        # finishes (cleared in _play_next_from_queue / the empty-queue path
        # below).
        if getattr(self, '_advancing_next', False):
            return
        self._advancing_next = True
        # Safety net so a stuck flag (e.g. from an unexpected exception
        # somewhere in the chain) can't permanently disable Next.
        QTimer.singleShot(6000, lambda: setattr(self, '_advancing_next', False))

        # Pass _skip_bgv_change=True so on_stop does NOT restart the video
        # (BGV should only change on explicit Play or Stop, not on queue advance)
        self.on_stop(reset_ui=True, _skip_bgv_change=True)

        mode = self.playback_modes[self.playback_mode_index]
        has_songs = not self.song_queue.is_empty()
        will_repeat = (mode in ["REPEAT ONE",
                                "REPEAT ALL"] and self.current_song_code_playing)

        if has_songs or will_repeat:
            next_code = self.song_queue.peek_next().code if has_songs else self.current_song_code_playing

            song = self.find_song_by_code(next_code)
            title = song.get('name', '') if song else ""
            s_type = song.get('type') if song else ""

            if s_type in ('user_mtv', 'user_mp3', 'user_midi'):
                # Wait for MIDI fade before triggering next song so audio does not overlap
                self.log_to_status(f"Next (User Content): {title}")
                self._after_midi_fade(lambda: self.next_song_timer.start(100))
            else:
                # Standard delay for MIDI/Standard MP3 — defer idle display until fade done
                def _start_next_countdown():
                    self.painter.idle_text = "Next Song"
                    self.painter.set_idle_display("      ", "", "")
                    self._pause_bg_video()  # BGV stays paused/frozen during the Next Song screen
                    self.log_to_status("Next song starting in 1.5 seconds...")
                    self.next_song_timer.start(1500)

                self._after_midi_fade(_start_next_countdown)
            #
        else:
            self.log_to_status("Queue is empty.")
            self._advancing_next = False  # nothing left to advance to — settled

            # Queue is empty after song/scoring/ranking — restart BGV so the idle
            # screen doesn't stay black. on_stop() was called above with
            # _skip_bgv_change=True (correct for queue advances), so we must
            # explicitly kick the video back here in the empty-queue branch.
            def _restart_bgv_on_empty():
                res_key = self.settings.get('video_resolution', '720p')
                max_height = RESOLUTION_PRESETS.get(res_key, 720)
                self.start_video_playback(
                    force_restart=self.bg_video_continuous_play,
                    max_height=max_height,
                    show_overlay=False,
                )
                # Coin/credit system: queue just emptied out — if that's
                # because the balance hit 0, make the lockout visible on
                # screen rather than leaving a plain idle prompt.
                if self.coin_mode_enabled() and not self.credits.has_credit():
                    self._show_insert_code_idle()

            self._after_midi_fade(_restart_bgv_on_empty)

        # --- REMOTE UPGRADE: PLAY NEXT QUEUE POP FIX ---

    def _play_next_from_queue(self):
        # The advance we were guarding against duplicates for is now
        # committing to a real outcome (playing a song, or empty queue) —
        # safe to allow a fresh Next press again from here on.
        self._advancing_next = False
        mode_name = self.playback_modes[self.playback_mode_index]

        if self.current_song_code_playing:
            if mode_name == "REPEAT ONE":
                # Create a dummy entry for repeat one to reinsert front safely
                dummy = QueueEntry(0, self.current_song_code_playing)
                self.song_queue.reinsert_front(dummy)
                self.log_to_status(
                    f"Repeat One: Re-playing {self.current_song_code_playing}")
            elif mode_name == "REPEAT ALL":
                dummy = QueueEntry(0, self.current_song_code_playing)
                self.song_queue.reinsert_back(dummy)
                self.log_to_status(
                    f"Repeat All: Cycling {self.current_song_code_playing}")

        if not self.song_queue.is_empty():
            entry = self.song_queue.pop_next()
            code = entry.code
            self._persist_queue()
            self.update_queue_ui()
            self.broadcast_remote_state()
            self.log_to_status(f"Playing next: {code}")
            self.play_song_by_code(code, _ticket_id=getattr(entry, 'ticket_id', None))
        else:
            self.log_to_status("Queue is empty.")
            if self.painter.idle_text == "Next Song":
                self.painter.idle_text = self._idle_prompt_text()
                self.painter.set_idle_state(True)
                self.update_idle_display()
                self.painter.idle_mode = 'SELECT'
                self.idle_cycle_timer.stop()
                self.idle_cycle_timer.start()
            # BGV was skipped by on_next_song (_skip_bgv_change=True). Now that
            # the queue is confirmed empty, restart it so idle doesn't go black.
            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            self.start_video_playback(
                force_restart=self.bg_video_continuous_play,
                max_height=max_height,
                show_overlay=False,
            )
            # In case start_video_playback kept the existing (paused) thread
            # instead of creating a fresh one, make sure it's unfrozen.
            self._resume_bg_video()

        # ---------------------------------------------

    def on_play_pause(self):
        if self.painter.ui_state in ('SCORING', 'RANKING'):
            return
        has_active_player = (
                (self.player_thread is not None) or
                (self.mp3_player is not None) or
                (self.video_thread is not None) or
                (self.mtv_bgv_thread is not None)
            # synced BGV counts as an active player
        )

        # Helper Check If Current Song
        is_mtv = False
        if self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            if s and s.get('type') == 'user_mtv':
                is_mtv = True
        #

        if not has_active_player:
            if not self.current_song_code_playing:
                self.log_to_status("Load files and enter a song code.")
                return
            else:
                self.on_enter_key()
                return

        if self.is_paused:
            # === UNPAUSE ===
            self.is_paused = False
            self.play_start_time = time.perf_counter()
            if self.player_thread: self.player_thread.resume()
            if self.mp3_player: self.mp3_player.play()

            if is_mtv and self.video_thread:
                self.video_thread.set_paused(False)

            # Resume synced MTV BGV (MIDI/MP3 songs with a matching mtvbgv/ video)
            if self.mtv_bgv_thread:
                try:
                    self.mtv_bgv_thread.set_paused(False)
                except Exception as e:
                    print(f"[MTV BGV] Resume error: {e}")

            self.timer.start()
            self.play_btn.setText("Pause")
            self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
            self.status_label.setText("Playing")
            self.painter.set_paused(False, manual_trigger=True)
            if hasattr(self, 'remote_heartbeat_timer'):
                self.remote_heartbeat_timer.start(1000)
            self.broadcast_remote_state()
        else:
            # === PAUSE ===
            self.paused_offset_ms = self.current_play_time_ms()
            self.is_paused = True
            if self.player_thread: self.player_thread.pause()
            if self.mp3_player: self.mp3_player.pause()

            if is_mtv and self.video_thread:
                self.video_thread.set_paused(True)

            # Pause synced MTV BGV (MIDI/MP3 songs with a matching mtvbgv/ video)
            if self.mtv_bgv_thread:
                try:
                    self.mtv_bgv_thread.set_paused(True)
                except Exception as e:
                    print(f"[MTV BGV] Pause error: {e}")

            self.play_btn.setText("Play")
            self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
            self.status_label.setText("Paused")
            self.painter.set_paused(True)
            if hasattr(self, 'remote_heartbeat_timer'):
                self.remote_heartbeat_timer.stop()
            self.broadcast_remote_state()
        self.stop_btn.setEnabled(True)

    def trigger_stop(self):
        # Stop while typing a voucher = back out to the idle screen.
        if self.voucher_entry_active:
            self._cancel_voucher_entry()
            return
        if self._manual_skip_blocked():
            self.log_to_status('Song finishing — waiting for the next queued song.')
            return
        if self.painter.ui_state in ('SCORING', 'RANKING', 'LOADING'):
            return
        # Fade the lyrics out, let the MIDI notes fade, then land on the idle
        # screen automatically once the fades are done (see on_stop).
        self.on_stop(reset_ui=True, with_fadeout=True)

    def start_playback(self):
        self._terminate_midi_thread()
        self.play_start_time = None
        self.paused_offset_ms = 0.0

        # --- REMOTE UPGRADE: RESET LYRICS SYNC STATE ---
        self.lyrics_sync.reset()
        # -----------------------------------------------

        # --- PORT SAFETY: Ensure all other MIDI threads have released the port
        # before opening a new one. midi_sfx.stop() calls stop_and_join() internally,
        # guaranteeing the port is physically closed before MidiPlayerThread starts.
        self.midi_sfx.stop()
        if self.music_box_midi_thread:
            try:
                self.music_box_midi_thread.reset_midi_output()
                self.music_box_midi_thread.stop_and_join(timeout=2.0)
            except Exception:
                pass
            self.music_box_midi_thread = None
        # -------------------------------------------------------------------------

        # Read Settings
        output_name = self.settings.get('midi_device', 'Default')
        output_name_2 = self.settings.get('midi_device_2', 'Default')
        dual_mode = bool(self.settings.get('dual_midi_port', False))
        output_name, output_name_2, dual_mode = self._resolve_midi_output_names(
            output_name, output_name_2, dual_mode
        )
        mel_ch = int(self.settings.get('melody_channel', 0))
        log_midi_device(f"Using MIDI device: '{output_name}'" + (
            f" + '{output_name_2}' (dual)" if dual_mode else ""))

        # Pass to Thread — prefer RAM bytes over disk path to avoid temp files
        _midi_bytes = getattr(self, '_current_midi_bytes', None)
        self.player_thread = MidiPlayerThread(
            self.midi_path,
            parsed=self.parsed,
            use_mido=self.use_synth,
            output_name=output_name,
            output_name_sec=output_name_2,
            dual_mode=dual_mode,
            melody_channel_idx=mel_ch,
            midi_bytes=_midi_bytes,
        )

        self.player_thread.start()
        self.player_thread.set_volume(self.current_master_vol)
        metadata = self.parsed.get('metadata', {}) if self.parsed else {}
        self.painter.set_show_metadata(bool(metadata and metadata.get('t')))
        self.player_thread.resume()
        if not (self.player_thread and self.player_thread.use_mido):
            self.play_start_time = time.perf_counter()

        if hasattr(self, 'remote_heartbeat_timer'):
            self.remote_heartbeat_timer.start(1000)
        self.broadcast_remote_state()

    def on_stop(self, reset_ui: bool = True, _skip_bgv_change: bool = False,
                with_fadeout: bool = False):
        self._abort_voucher_entry()  # a stale voucher entry must never outlive a stop
        self.current_song_dict = None
        if hasattr(self, 'remote_heartbeat_timer'):
            self.remote_heartbeat_timer.stop()
        self.broadcast_remote_state()
        # Block stop during score/ranking screen — user must wait for it to finish
        if self.painter.ui_state in ('SCORING', 'RANKING'):
            return
        # If a graphics fade-out was requested AND we are currently playing,
        # run the animation first, then re-call on_stop without the flag.
        if with_fadeout and hasattr(self,
                                    'painter') and self.painter.ui_state == 'PLAYING':
            # Start the MIDI fade-out + reset NOW, in step with the lyric
            # fade (the reaper fades the notes, resets the port, then stops
            # the thread). The idle screen waits for both to finish.
            # Freeze the lyric clock first, otherwise detaching the player
            # thread would snap the lyrics back to 0:00 mid-fade.
            if not self.is_paused:
                self.paused_offset_ms = self.current_play_time_ms()
                self.is_paused = True
            self._terminate_midi_thread()
            self.painter.start_graphics_fadeout(
                callback=lambda: self.on_stop(reset_ui=reset_ui,
                                              _skip_bgv_change=_skip_bgv_change,
                                              with_fadeout=False)
            )
            return

        if getattr(self, 'painter', None) and getattr(self.painter,
                                                      '_mega_score_timer',
                                                      None):
            self.painter._mega_score_timer.stop()
        if self.music_box_active:
            self._interrupt_music_box()
        self.next_song_timer.stop()
        self.ranking_timer.stop()
        if hasattr(self, 'loading_timer'):
            self.loading_timer.stop()
        # Stop dedicated MIDI SFX (intro / score sounds)
        self.midi_sfx.stop()
        if self.player_thread:
            # NOTE: reset_midi_output + fade + join all happen inside the reaper
            # thread in _terminate_midi_thread — never on the UI thread.
            self._terminate_midi_thread()
        if self.mp3_player:
            self.mp3_player.stop()
            self.mp3_player = None

        # Stop synced MTV background video (mtvbgv), if active.
        self.stop_mtv_bgv()
        # BGV is managed by start_video_playback/stop_bg_video; the MTV thread is
        # a dedicated VideoWorker started in _play_user_content with loop=False and
        # mute=False. It must be explicitly stopped here so pressing Stop (or Next)
        # while an MTV is playing actually halts playback.
        is_mtv = False
        if self.current_song_code_playing:
            _s = self.find_song_by_code(self.current_song_code_playing)
            if _s and _s.get('type') == 'user_mtv':
                is_mtv = True
        if is_mtv and self.video_thread:
            try:
                self.video_thread.frame_ready.disconnect()
                self.video_thread.finished.disconnect()
            except Exception:
                pass
            # Non-blocking teardown: don't stall the UI thread waiting for
            # libVLC to release — let it clean up on its own thread and
            # reap itself via deleteLater once it actually finishes.
            self.video_thread.finished.connect(self.video_thread.deleteLater)
            self._retain_worker(self.video_thread)
            self.video_thread.request_stop()
            self.video_thread = None
            self.painter.current_video_frame = None

        if self.temp_guide_path and os.path.exists(self.temp_guide_path):
            try:
                os.remove(self.temp_guide_path)
            except Exception as e:
                print(
                    f"Cleanup warning: Could not delete {self.temp_guide_path}: {e}")
            self.temp_guide_path = None
        self.timer.stop()
        self.is_paused = False
        self.painter.set_paused(False)
        self.painter.set_interlude_state(False)

        self.play_btn.setText("Play")
        self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.stop_btn.setEnabled(False)
        self.paused_offset_ms = 0.0
        self.play_start_time = None
        self.song_is_ending = False
        self.lyrics_end_cleared = False

        self.playback_song_code_input = ""
        if hasattr(self, 'painter'):
            self.painter.set_playback_input_display("", "", "")

        if reset_ui:
            self.current_song_code_playing = ""
            self.painter.set_media_icon_state(None)
            self.painter.idle_text = self._idle_prompt_text()
            self.status_label.setText("Stopped. Enter a song code.")
            self.lines = []
            self.parsed = None
            self.midi_path = None
            self.painter.set_lines("", 0, "", "", None, "", 1, "", "", None)
            self.painter.set_highlights(0, 0)
            self.painter.set_countdown_state("")
            self.painter.set_show_metadata(False)
            self.debug_label.setText("")
            self.update_queue_ui()
            if self.search_active: self.toggle_search()
            # Clear 4-lines display immediately so stale lyrics do not linger
            if hasattr(self.painter, 'set_4lines_data'):
                self.painter.set_4lines_data([], -1)

            # --- Wait for MIDI fade before switching to idle screen and BGV ---
            # Prevents the idle/next-song state from appearing while old MIDI
            # notes are still fading out (~650 ms).
            _skip = _skip_bgv_change  # capture for closure

            def _do_idle_transition():
                # Coin Mode, credits just ran out: land on a BLANK voucher
                # entry — no leftover song digits or previously typed voucher.
                _locked = (self.coin_mode_enabled()
                           and not self.credits.has_credit()
                           and not self.voucher_entry_active)
                if _locked:
                    self.current_song_code_input = ""
                    self.voucher_input_buffer = ""
                self.painter.set_idle_state(True)
                self.update_idle_display()
                if _locked:
                    self.painter.idle_text = "Enter Voucher"
                    self.painter.set_voucher_display("", "Type your code, press ENTER")
                self.painter.idle_mode = 'SELECT'
                self.idle_cycle_timer.stop()
                self.idle_cycle_timer.start()

                # Free all playback-only RAM (interlude images, score BG, caches)
                self.painter.release_playback_cache()

                res_key = self.settings.get('video_resolution', '720p')
                max_height = RESOLUTION_PRESETS.get(res_key, 720)
                # Only change BGV on explicit Stop or Play — not when advancing via Next button
                if not _skip:
                    self.start_video_playback(
                        force_restart=self.bg_video_continuous_play,
                        max_height=max_height, show_overlay=False)

            self._after_midi_fade(_do_idle_transition)

    _BGV_VIDEO_EXTS = ('.mp4', '.mkv', '.avi', '.mov', '.mpg', '.divx',
                       '.vob', '.webm', '.plf', '.mpeg')

    def _build_mixed_video_pool(self):
        """
        Auto (Mixed) pool = individually-added clips + EVERY clip from EVERY
        configured folder (adult-filtered the same way as F7 cycling).
        Rebuilt each time Auto mode (re)starts so it can never be left holding
        the single-folder list that 'By Folders' mode / folder switching puts
        into painter.bg_video_paths.
        """
        pool = []
        seen = set()
        for p in (self.settings.get('background_videos', []) or []):
            if p and p not in seen and os.path.exists(p):
                seen.add(p)
                pool.append(p)
        folders = filter_adult_bg_folders(
            self.settings.get('background_video_folders', []) or [],
            self.settings)
        for folder in folders:
            if not (folder and os.path.isdir(folder)):
                continue
            try:
                for f in sorted(os.listdir(folder)):
                    if os.path.splitext(f)[1].lower() in self._BGV_VIDEO_EXTS:
                        full = os.path.join(folder, f)
                        if full not in seen:
                            seen.add(full)
                            pool.append(full)
            except Exception:
                pass
        return pool

    def start_video_playback(self, force_restart: bool = False,
                             max_height: int = 0, show_overlay: bool = False):
        if getattr(self, '_closing', False):
            return
        if not force_restart and self.video_thread and self.video_thread.isRunning():
            if self.painter.bg_type in ("Background Video (Mixed)",
                                        "Background Video (By Folders)"):
                return

        if self.video_thread:
            try:
                self.video_thread.frame_ready.disconnect()
                self.video_thread.finished.disconnect()
            except:
                pass

            # Non-blocking teardown: this runs on (almost) every song start
            # because bg_video_continuous_play defaults to True. Blocking the
            # UI thread here (old .stop()/.wait(2000) + a synchronous
            # gc.collect()) was exactly what caused the stutter right at the
            # start of each song. The old worker cleans up libVLC itself on
            # its own thread and reaps itself via deleteLater() once done.
            self.video_thread.finished.connect(self.video_thread.deleteLater)
            self._retain_worker(self.video_thread)
            self.video_thread.request_stop()
            self.video_thread = None

        self.painter.bg_timer.stop()
        self.painter.current_video_frame = None

        if (self.painter.bg_type in ("Background Video (Mixed)",
                                     "Background Video (By Folders)")) and video_available():
            if self.painter.bg_type == "Background Video (By Folders)":
                folder_list = getattr(self.painter, 'bg_video_folders',
                                      []) or []
                if folder_list:
                    folder_idx = getattr(self.painter,
                                         'bg_video_current_folder_index',
                                         0) or 0
                    folder_idx = max(0, min(folder_idx, len(folder_list) - 1))
                    sel_folder = folder_list[folder_idx]
                    try:
                        files = [os.path.join(sel_folder, f) for f in
                                 os.listdir(sel_folder) if
                                 os.path.splitext(f)[1].lower() in ('.mp4',
                                                                    '.mkv',
                                                                    '.avi',
                                                                    '.mov',
                                                                    '.mpg',
                                                                    '.vob',
                                                                    '.webm',
                                                                    '.plf',
                                                                    '.mpeg')]
                    except Exception:
                        files = []
                    self.painter.bg_video_paths = files
                    self.painter.bg_video_current_folder_name = os.path.basename(
                        sel_folder) or sel_folder
                else:
                    self.painter.bg_video_paths = []
                    try:
                        if show_overlay: self.painter.trigger_overlay("BGV",
                                                                      "No videos",
                                                                      0, 0)
                    except:
                        pass
                    self.log_to_status(
                        "No videos found in configured video folder.")

            elif self.painter.bg_type == "Background Video (Mixed)":
                # AUTO: always draw from ALL folders (+ individual clips), never
                # from whichever single folder was last selected.
                self.painter.bg_video_paths = self._build_mixed_video_pool()
                self.painter.bg_video_current_folder_name = ''

            if self.painter.bg_video_paths:
                next_index = 0
                _n = len(self.painter.bg_video_paths)
                _cur = getattr(self.painter, 'bg_video_current_index', 0) or 0
                if self.painter.bg_video_random and _n > 0:
                    next_index = random.randint(0, _n - 1)
                    # avoid replaying the same clip back-to-back
                    if _n > 1 and next_index == _cur:
                        next_index = (next_index + 1 + random.randint(0, _n - 2)) % _n
                else:
                    next_index = _cur if 0 <= _cur < _n else 0
                path = self.painter.bg_video_paths[next_index]
                self.painter.bg_video_current_index = next_index
                log_bgv(f"BGV started: {os.path.basename(path)}")
                try:
                    if show_overlay:
                        folder_name = getattr(self.painter,
                                              'bg_video_current_folder_name',
                                              '') if self.painter.bg_type == "Background Video (By Folders)" else os.path.basename(
                            path) or path
                        self.painter.trigger_overlay("BGV", folder_name, 0, 0)
                except:
                    pass

                self._bg_video_max_height = max_height
                # Only use VLC's native loop (input-repeat) when there is exactly
                # 1 clip in the playlist. With multiple clips we always set loop=False
                # so VLC fires the 'finished' signal at the end of each clip and
                # on_bg_video_finished() can advance to the next one.
                _has_multiple = len(self.painter.bg_video_paths) > 1
                _vlc_loop = False if _has_multiple else bool(self.bg_video_loop)
                self.video_thread = create_video_worker(path, loop=_vlc_loop,
                                                max_height=max_height)
                self.video_thread.frame_ready.connect(self.on_video_frame_ready)
                self.video_thread.finished.connect(self.on_bg_video_finished)
                self.video_thread.hold_paused = getattr(self, '_voucher_bgv_hold', False)
                self.video_thread.start()
        else:
            if self.painter.bg_type in ("Background Video (Mixed)",
                                        "Background Video (By Folders)") and not video_available():
                try:
                    if show_overlay: self.painter.trigger_overlay("BGV",
                                                                  "No video decoder",
                                                                  0, 0)
                except:
                    pass
                self.log_to_status(
                    "Background video disabled: no video decoder available.")
            elif self.painter.bg_type == "Background Image" and self.painter.bg_slideshow \
                    and not getattr(self, '_voucher_bgv_hold', False):
                self.painter.bg_timer.start(
                    self.painter.bg_slideshow_interval_ms)

    def _pause_bg_video(self):
        """Freeze the idle-screen background video (used for Loading / Next Song)."""
        if self.video_thread:
            try:
                self.video_thread.set_paused(True)
            except Exception as e:
                print(f"[BGV] Pause error: {e}")

    def _set_voucher_bgv_hold(self, hold: bool):
        """Freeze / unfreeze the idle background (video AND image slideshow)
        for the whole time a voucher is being typed. Survives the video
        worker being restarted meanwhile (start_video_playback re-applies it)."""
        self._voucher_bgv_hold = bool(hold)
        t = self.video_thread
        if t is not None:
            try:
                t.set_paused(self._voucher_bgv_hold)
            except Exception as e:
                print(f"[BGV] voucher hold error: {e}")
        if hold:
            self.painter.bg_timer.stop()
        elif self.painter.bg_type == "Background Image" and self.painter.bg_slideshow:
            self.painter.bg_timer.start(self.painter.bg_slideshow_interval_ms)

    def _resume_bg_video(self):
        """Unfreeze the idle-screen background video after leaving Loading / Next Song."""
        if getattr(self, '_voucher_bgv_hold', False):
            return  # still typing a voucher — stay frozen
        if self.video_thread:
            try:
                self.video_thread.set_paused(False)
            except Exception as e:
                print(f"[BGV] Resume error: {e}")

    def stop_bg_video(self):
        """Helper to safely stop the background video thread."""
        if self.video_thread:
            try:
                self.video_thread.frame_ready.disconnect()
                self.video_thread.finished.disconnect()
            except:
                pass

            # Non-blocking teardown — see request_stop() docstring. This is
            # called at the start of every song (via _start_mtv_bgv /
            # _play_user_content), so a blocking wait here was a direct
            # source of the start-of-song stutter.
            self.video_thread.finished.connect(self.video_thread.deleteLater)
            self._retain_worker(self.video_thread)
            self.video_thread.request_stop()
            self.video_thread = None

        # Clear the last frame from painter so it doesn't freeze
        self.painter.current_video_frame = None

        # ------------------------------------------------------------------
        # MTV BGV — per-song synced background video
        # ------------------------------------------------------------------

    MTV_BGV_EXTENSIONS = ('.mp4', '.avi', '.mkv', '.mov', '.mpg', '.mpeg',
                          '.wmv',
                          '.webm', '.vob', '.flv', '.dat')

    def _find_mtv_bgv(self, code_str: str) -> str:
        idx_folder = self.settings.get('idx_folder_path', '') or IDX_DIR
        bgv_dir = os.path.join(idx_folder, "mtvbgv")
        if not os.path.isdir(bgv_dir):
            return ""
        # Try both zero-padded (e.g. 001234) and stripped (e.g. 1234) filenames.
        # str(code_str) when code_str is already "008527" would still be "008527",
        # so we must explicitly lstrip zeros for the unpadded variant.
        padded = str(code_str).zfill(6)
        stripped = str(int(code_str)) if str(code_str).isdigit() else str(
            code_str)
        names_to_try = [padded, stripped] if padded != stripped else [padded]
        for name in names_to_try:
            for ext in self.MTV_BGV_EXTENSIONS:
                candidate = os.path.join(bgv_dir, f"{name}{ext}")
                if os.path.exists(candidate):
                    return candidate
        return ""

    def _start_mtv_bgv(self, code_str: str) -> bool:
        path = self._find_mtv_bgv(code_str)
        if not path:
            return False

        # Stop any normal BGV that may be running.
        self.stop_bg_video()

        res_key = self.settings.get('video_resolution', '720p')
        max_height = RESOLUTION_PRESETS.get(res_key, 720)

        self.mtv_bgv_thread = create_video_worker(
            path,
            loop=False,
            max_height=max_height,
            mute=True,
        )
        # *** FIX: Use dedicated slot so frame_pending is reset on the correct thread ***
        self.mtv_bgv_thread.frame_ready.connect(self.on_mtv_bgv_frame_ready)
        self.mtv_bgv_thread.start()

        self.log_to_status(f"MTV BGV: {os.path.basename(path)}")
        return True

    def on_mtv_bgv_frame_ready(self, q_image):
        """Handles frames from the synced MTV background video (mtvbgv/)."""
        try:
            if q_image is None or q_image.isNull():
                if self.mtv_bgv_thread:
                    self.mtv_bgv_thread.frame_pending = False
                return
            img = q_image
            try:
                if img.format() != QImage.Format_ARGB32:
                    img = img.convertToFormat(QImage.Format_ARGB32)
            except:
                pass
            self.painter.on_video_frame_ready(img)
        except Exception as e:
            self.log_to_status(f"MTV BGV frame error: {e}")
        finally:
            # *** CRITICAL: reset frame_pending on the correct worker ***
            if self.mtv_bgv_thread:
                self.mtv_bgv_thread.frame_pending = False

    def stop_mtv_bgv(self):
        if self.mtv_bgv_thread:
            try:
                self.mtv_bgv_thread.frame_ready.disconnect()  # disconnects all slots
            except Exception:
                pass
            try:
                self.mtv_bgv_thread.finished.disconnect()
            except Exception:
                pass
            # Non-blocking teardown — this runs on EVERY song start (called
            # from on_stop()), so blocking here was a direct source of the
            # start-of-song stutter whenever the previous song had a synced
            # MTV BGV playing.
            self.mtv_bgv_thread.finished.connect(self.mtv_bgv_thread.deleteLater)
            self._retain_worker(self.mtv_bgv_thread)
            self.mtv_bgv_thread.request_stop()
            self.mtv_bgv_thread = None

    # ------------------------------------------------------------------
    # Camera background helpers
    # ------------------------------------------------------------------

    def start_camera_background(self):
        """Start the camera capture worker and wire its frames to the painter."""
        self.stop_camera_background(_restarting=True)
        if not HAVE_CV2:
            self.log_to_status(
                "Camera background requires OpenCV (pip install opencv-python).")
            self.painter.trigger_overlay("BGV", "Camera: cv2 not found", 0, 0)
            return
        device_idx = int(self.settings.get('camera_device_index', 0))
        res_label = self.settings.get('camera_resolution', 'Native')
        cap_w, cap_h = CameraWorker.RESOLUTIONS.get(res_label, (0, 0))
        self.camera_thread = CameraWorker(device_index=device_idx,
                                          cap_width=cap_w, cap_height=cap_h)
        # Store the resolution label so apply_settings can detect changes
        # without needing to stop/restart the worker unnecessarily.
        self.camera_thread._res_label = res_label
        self.camera_thread.frame_ready.connect(self._on_camera_frame_ready)
        self.camera_thread.opened.connect(self._on_camera_opened)
        self.camera_thread.start()
        self.painter.trigger_overlay("BGV", f"Camera {device_idx}…", 0, 0)

    def stop_camera_background(self, _restarting=False):
        """
        Safely stop the camera worker.
        _restarting=True  → called from start_camera_background() before it
                            creates a new worker; keep the last frame visible
                            during the brief gap so the display doesn't flash black.
        _restarting=False → genuine stop (user switched away from Camera BGV);
                            clear the stale frame so the painter falls back to
                            the configured background.
        """
        if self.camera_thread:
            try:
                self.camera_thread.frame_ready.disconnect()
            except Exception:
                pass
            try:
                self.camera_thread.opened.disconnect()
            except Exception:
                pass
            self.camera_thread.stop()
            self.camera_thread.wait(1500)  # let run() exit its loop
            self.camera_thread.deleteLater()
            self.camera_thread = None
        # Only wipe the cached frame on a genuine stop, not during a restart.
        # On restart start_camera_background() will supply fresh frames shortly.
        if not _restarting:
            self.painter.bg_camera_frame = None

    def _on_camera_frame_ready(self, q_image: QImage):
        """Receive a camera frame and push it to the painter."""
        try:
            if q_image and not q_image.isNull():
                self.painter.bg_camera_frame = QPixmap.fromImage(q_image)
                self.painter.update()
        except Exception as e:
            print(f"[Camera] Frame error: {e}")

    def _on_camera_opened(self, success: bool, actual_w: int, actual_h: int):
        """Called once the camera device is confirmed open (or failed)."""
        if success:
            self.log_to_status(f"Camera open: {actual_w}×{actual_h}")
        else:
            device_idx = int(self.settings.get('camera_device_index', 0))
            self.log_to_status(f"Camera {device_idx}: could not open device.")
            self.painter.trigger_overlay("BGV", "Camera: open failed", 0, 0)

    # ------------------------------------------------------------------
    # F7 background-mode cycling
    # ------------------------------------------------------------------

    def _build_bg_cycle_list(self):
        """
        Build the ordered list of background modes that F7 cycles through:
          Auto (Mixed) → <each folder name> → Camera → Solid Color → Background Image → (repeat)

        Camera / Solid Color / Background Image can each be individually
        excluded from this cycle via Settings > Display > Background >
        "BGV Toggle Exclusion (F7 only)" (settings keys: bgv_f7_include_camera,
        bgv_f7_include_solid_color, bgv_f7_include_image). Excluding a mode
        here only removes it from F7 cycling — it remains selectable from
        the "Background Type" dropdown in Settings.
        Returns list of (bg_type_string, optional_folder_index).
        """
        modes = [("Background Video (Mixed)", None)]
        # Safety filter: hide folders whose names indicate adult/explicit
        # content (sexy, adult, macho, porn, bold) unless the user has
        # explicitly enabled "Sexy Background Video" in Settings.
        # NOTE: this must match the same filtering applied to
        # self.painter.bg_video_folders (see apply_settings) so that the
        # folder indices line up between F7 cycling and folder switching.
        folders = self.settings.get('background_video_folders', []) or []
        folders = filter_adult_bg_folders(folders, self.settings)
        for i, folder in enumerate(folders):
            label = os.path.basename(folder) or folder
            modes.append(("Background Video (By Folders)", i, label))
        if HAVE_CV2 and self.settings.get('bgv_f7_include_camera', True):
            modes.append(("Camera", None))
        if self.settings.get('bgv_f7_include_solid_color', True):
            modes.append(("Solid Color", None))
        if self.settings.get('bgv_f7_include_image',
                             True) and self.settings.get('background_images'):
            modes.append(("Background Image", None))
        return modes

    def cycle_background_mode(self):
        """
        Called by F7 (when not in search mode).
        Steps through: Auto → Folder(s) → Camera → Solid Color → Image → Auto…
        """
        modes = self._build_bg_cycle_list()
        if not modes:
            return

        self._bg_cycle_index = (self._bg_cycle_index + 1) % len(modes)
        entry = modes[self._bg_cycle_index]
        new_type = entry[0]

        # --- tear down whichever background is currently active ---
        self.stop_bg_video()
        self.stop_camera_background()
        self.painter.bg_camera_frame = None
        self.painter.current_video_frame = None

        # --- apply new mode ---
        self.painter.bg_type = new_type
        self.settings['bg_type'] = new_type

        if new_type == "Background Video (Mixed)":
            self.painter.trigger_overlay("BGV", "AUTO", 0, 0)
            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            self.start_video_playback(force_restart=True, max_height=max_height)

        elif new_type == "Background Video (By Folders)":
            folder_idx = entry[1]
            folder_label = entry[2] if len(entry) > 2 else ""
            self.painter.bg_video_current_folder_index = folder_idx
            self.painter.trigger_overlay("BGV", folder_label, 0, 0)
            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            self.start_video_playback(force_restart=True, max_height=max_height)

        elif new_type == "Camera":
            self.painter.trigger_overlay("BGV", "Camera", 0, 0)
            self.start_camera_background()

        elif new_type == "Solid Color":
            self.painter.trigger_overlay("BGV", "Solid Color", 0, 0)

        elif new_type == "Background Image":
            self.painter.trigger_overlay("BGV", "Image", 0, 0)
            if self.painter.bg_slideshow:
                self.painter.bg_timer.start(
                    self.painter.bg_slideshow_interval_ms)

    def on_video_frame_ready(self, q_image):
        try:
            if q_image is None or q_image.isNull():
                if not self._video_frame_seen:
                    self.log_to_status("No video frames received (null image).")
                if self.video_thread: self.video_thread.frame_pending = False
                return

            img = q_image
            try:
                if img.format() != QImage.Format_ARGB32:
                    img = img.convertToFormat(QImage.Format_ARGB32)
            except:
                pass

            self.painter.on_video_frame_ready(img)
            if not self._video_frame_seen:
                self._video_frame_seen = True
                try:
                    self.log_to_status(
                        f"Video frame received: {img.width()}x{img.height()}")
                except:
                    pass

        except Exception as e:
            self.log_to_status(f"Video frame processing error: {e}")
        finally:
            if self.video_thread:
                self.video_thread.frame_pending = False

    def on_bg_video_finished(self):
        try:
            paths = getattr(self.painter, 'bg_video_paths', []) or []
            if not paths: return

            # If there is only 1 clip AND looping is on, VLC already handles
            # the repeat internally (input-repeat=65535) — nothing to do here.
            if len(paths) == 1 and bool(self.bg_video_loop):
                return

            if getattr(self.painter, 'bg_video_random', False) and len(
                    paths) > 0:
                next_index = random.randint(0, len(paths) - 1)
                _cur = getattr(self.painter, 'bg_video_current_index', 0)
                if len(paths) > 1 and next_index == _cur:
                    next_index = (next_index + 1 + random.randint(0, len(paths) - 2)) % len(paths)
            else:
                next_index = (getattr(self.painter, 'bg_video_current_index',
                                      0) + 1) % len(paths)

            self.painter.bg_video_current_index = next_index
            next_path = paths[next_index]
            max_h = getattr(self, '_bg_video_max_height', 0)

            if self.video_thread:
                try:
                    self.video_thread.frame_ready.disconnect()
                    self.video_thread.finished.disconnect()
                except:
                    pass
                self.video_thread.stop()
                self.video_thread.wait()
                self.video_thread.deleteLater()

            # Same logic: single clip -> let VLC loop natively; multiple -> advance manually
            _has_multiple = len(paths) > 1
            _vlc_loop = False if _has_multiple else bool(self.bg_video_loop)
            self.video_thread = create_video_worker(next_path, loop=_vlc_loop,
                                            max_height=max_h)
            self.video_thread.frame_ready.connect(self.on_video_frame_ready)
            self.video_thread.finished.connect(self.on_bg_video_finished)
            self.video_thread.start()
        except Exception as e:
            try:
                self.log_to_status(f"Error advancing BGV: {e}")
            except:
                pass

    def _get_videos_in_folder(self, folder_path: str):
        try:
            files = [os.path.join(folder_path, f) for f in
                     os.listdir(folder_path)
                     if
                     os.path.splitext(f)[1].lower() in ('.mp4', '.mkv', '.avi',
                                                        '.mov', '.mpg', '.divx',
                                                        '.vob', '.webm', '.plf',
                                                        '.mpeg')]
            files.sort()
            return files
        except Exception:
            return []

    def switch_video_folder(self):
        folder_list = getattr(self.painter, 'bg_video_folders', []) or []
        if not folder_list:
            self.log_to_status("No video folders configured.")
            return
        idx = getattr(self.painter, 'bg_video_current_folder_index', 0) or 0
        idx = (idx + 1) % len(folder_list)
        self.painter.bg_video_current_folder_index = idx
        # Explicitly leave Auto (Mixed) — otherwise Auto would keep playing this
        # one folder's clips instead of the whole library.
        self.painter.bg_type = "Background Video (By Folders)"
        self.settings['bg_type'] = "Background Video (By Folders)"
        sel_folder = folder_list[idx]
        videos = self._get_videos_in_folder(sel_folder)
        self.painter.bg_video_paths = videos
        self.painter.bg_video_current_folder_name = os.path.basename(
            sel_folder) or sel_folder
        log_bgv(
            f"BGV folder switched to: {self.painter.bg_video_current_folder_name} ({len(videos)} videos)")
        try:
            folder_name = self.painter.bg_video_current_folder_name
            self.painter.trigger_overlay("BGV", folder_name, 0, 0)
        except:
            pass
        res_key = self.settings.get('video_resolution', '720p')
        max_height = RESOLUTION_PRESETS.get(res_key, 720)
        self.start_video_playback(force_restart=True, max_height=max_height,
                                  show_overlay=False)

    def current_play_time_ms(self):
        # 1. Handle Paused State
        if self.is_paused:
            if self.player_thread and self.player_thread.use_mido:
                with self.player_thread._playback_lock:
                    return self.player_thread.playback_time_ms
            elif self.mp3_player:
                # Return static time if paused
                with self.mp3_player._playback_lock:
                    return self.mp3_player.playback_time_ms
            return self.paused_offset_ms

        # 2. Handle MP3 (Active)
        if self.mp3_player:
            if self.mp3_player.mediaStatus() != QMediaPlayer.EndOfMedia:
                # --- FIX: Use interpolated time for smoothness ---
                return self.mp3_player.get_interpolated_ms()

        # 3. Handle MIDI (Active or Fallback)
        if self.player_thread and getattr(self.player_thread, 'use_mido',
                                          False):
            with self.player_thread._playback_lock: return getattr(
                self.player_thread, 'playback_time_ms', 0.0)

        # 4. Fallback to System Timer
        if self.play_start_time is None: return self.paused_offset_ms
        return ((
                        time.perf_counter() - self.play_start_time) * 1000.0) + self.paused_offset_ms

    def get_line_end_time(self, line_index):
        if line_index >= len(self.lines): return 999999999.0
        next_line_idx = line_index + 1

        # If there is a next line, use its start time
        if next_line_idx < len(self.lines):
            return self.lines[next_line_idx].start_ms
        else:
            # === THE JS FIX: Scale by Tempo, not hardcoded 2000ms ===
            last_line = self.lines[line_index]

            # Safe inline BPM calculation to prevent AttributeError crashes
            from megaoke.karaoke.tempo_utils import get_current_bpm
            rate = 1.0 + (self.current_tempo_idx * 0.05)
            if rate <= 0.05: rate = 0.05
            current_tick = getattr(self.player_thread, 'current_tick', 0) if self.player_thread else 0

            current_bpm = get_current_bpm(self.tempo_map, current_tick, rate)

            # Calculate how many MS half a beat is at the current tempo
            ms_per_half_beat = (60000.0 / current_bpm) / 2.0 if current_bpm > 0 else 1000.0

            if last_line.fragments:
                return last_line.fragments[-1].abs_ms + ms_per_half_beat
            else:
                return last_line.start_ms + ms_per_half_beat

    def calculate_highlight_for_line(self, line_index, now_ms):
        if line_index >= len(self.lines): return 0.0
        line = self.lines[line_index]
        if not line.fragments: return 0.0
        line_end_ms = self.get_line_end_time(line_index)
        if now_ms < line.start_ms: return 0.0
        if now_ms >= line_end_ms: return getattr(line, 'total_width_px', 0.0)
        frag_idx = 0
        while frag_idx + 1 < len(line.fragments) and now_ms >= line.fragments[
            frag_idx + 1].abs_ms: frag_idx += 1
        frag = line.fragments[frag_idx]
        frag_start = frag.abs_ms
        if frag_idx + 1 < len(line.fragments):
            frag_end = line.fragments[frag_idx + 1].abs_ms
        else:
            time_to_next = line_end_ms - frag_start
            frag_end = frag_start + min(time_to_next, 1800.0)
        if frag_end <= frag_start:
            progress = 1.0
        else:
            progress = (now_ms - frag_start) / (frag_end - frag_start)
            progress = max(0.0, min(1.0, progress))
        completed_width = 0.0
        for i in range(frag_idx): completed_width += getattr(line.fragments[i],
                                                             'width_px', 0.0)
        current_frag_width = getattr(frag, 'width_px', 0.0)
        highlight_width = completed_width + (current_frag_width * progress)
        return min(highlight_width, getattr(line, 'total_width_px', 0.0))

    def update_debug_label(self, now_ms):
        self.debug_label.setText(f"Time: {now_ms / 1000.0:.1f}s")

    # line transitioning (1 pag feeling generic, 2 pag feeling reyna)
    def get_first_word_end_ms(self, line_index):
        if 0 <= line_index < len(self.lines):
            line = self.lines[line_index]
            if line.fragments:
                if len(line.fragments) > 1:
                    # Multi-word line: trigger lookahead at start of 2nd word
                    return line.fragments[1].abs_ms
                else:
                    # Single-word line: trigger lookahead at the START of the
                    # word (fragments[0].abs_ms) so the next line appears
                    # BEFORE this word begins highlighting, not after it ends.
                    return line.fragments[0].abs_ms
            return line.start_ms + 500
        return 0.0

    def update_ui(self):
        if not self.timer.isActive(): return

        # Calculate 'now' unconditionally at the very top
        now = self.current_play_time_ms()

        # --- 1. Audio Status Check (For Stop/Next) ---
        should_stop = False

        if not self.is_paused:
            has_midi = (self.player_thread is not None)
            has_mp3 = (self.mp3_player is not None)

            midi_alive = has_midi and self.player_thread.is_alive()
            mp3_ended = False
            if has_mp3:
                try:
                    mp3_ended = (self.mp3_player.mediaStatus() == QMediaPlayer.EndOfMedia)
                except:
                    mp3_ended = True

            if has_midi and has_mp3:
                if (not midi_alive) and mp3_ended: should_stop = True
            elif has_midi:
                if not midi_alive: should_stop = True
            elif has_mp3:
                if mp3_ended: should_stop = True

        if should_stop and not self.song_is_ending and self.painter.show_lyrics:
            self.song_is_ending = True
            song = self.find_song_by_code(self.current_song_code_playing)
            if song and song.get('type') in ('user_mtv', 'user_mp3', 'user_midi'):
                QTimer.singleShot(100, self.on_next_song)
                return
            if not self.current_song_code_playing:
                QTimer.singleShot(100, lambda: self.on_stop(reset_ui=True))
                return
            val = self.settings.get('score_mode', 'No MIC for random scoring')
            is_off = (val is False) or ("OFF" in str(val).upper())
            if is_off:
                self.log_to_status("Song finished. Next in 100ms...")
                QTimer.singleShot(100, lambda: self.on_next_song())
            else:
                self.start_scoring()
            return

            # Guard local graphic rendering
            if not self.lines or not self.painter.show_lyrics: return

        # --- 2. Sync Logic ---
        if self.is_chorus_active() and self.player_thread and self.mp3_player and not self.is_paused:
            if self.mp3_player.mediaStatus() != QMediaPlayer.EndOfMedia:
                drift = now - self.player_thread.playback_time_ms
                if abs(drift) > 150:
                    self.player_thread.sync_to_time(now)

        self.update_debug_label(now)

        # --- 4. Timer & Metadata ---
        total_ms = self.current_song_duration_ms
        if self.mp3_player:
            dur = self.mp3_player.media_player.duration()
            if dur > 0: total_ms = dur
        self.painter.set_mini_timer(now, total_ms, self.show_mini_timer)

        if self.painter.show_metadata and self.lines:
            first_line_start_ms = self.lines[0].start_ms
            time_until_first_line = first_line_start_ms - now

            # The exact moment the "4" countdown sprite appears is 2250ms
            # This seamlessly hands off the UI to the countdown
            if time_until_first_line <= (self._countdown_step_ms() * 4.5) or now >= first_line_start_ms:
                self.painter.set_show_metadata(False)
                self.current_countdown_state = ""  # Force immediate UI refresh

        # --- 5. Interlude Calculation (Common for both modes) ---
        countdown_state = ""
        interlude_active = False

        next_start_ms = None
        gap_duration = 0
        found_idx = -1
        prev_line_end_ms = 0

        # Calculate unconditionally for the remote
        for i, line in enumerate(self.lines):
            # Look ahead slightly to find the "next playable line"
            if line.start_ms > (now - 1000):
                next_start_ms = line.start_ms
                found_idx = i
                if i > 0:
                    prev_line = self.lines[i - 1]
                    start_of_last_frag = prev_line.fragments[
                        -1].abs_ms if prev_line.fragments else prev_line.start_ms
                    prev_line_end_ms = start_of_last_frag + 2000
                    gap_duration = line.start_ms - start_of_last_frag
                else:
                    gap_duration = 999999
                break

        if next_start_ms is not None:
            time_until = next_start_ms - now
            if gap_duration > 10000:
                is_gap_safe = (now > prev_line_end_ms)
                # Trigger interlude screen if gap is large
                if time_until > 4000 and found_idx > 0 and is_gap_safe: interlude_active = True

                # Countdown logic — step length depends on countdown type
                # (Stacked and Individual have separate timings).
                step = self._countdown_step_ms()
                if time_until > step * 5:
                    countdown_state = ""
                elif time_until > step * 4:
                    countdown_state = "4"
                elif time_until > step * 3:
                    countdown_state = "3"
                elif time_until > step * 2:
                    countdown_state = "2"
                elif time_until > step:
                    countdown_state = "1"
                elif time_until > 0:
                    countdown_state = "Go"

        if interlude_active and not self.current_interlude_state:
            self.painter.cycle_interlude_image()
            log_interlude(
                f"Interlude started — gap before line {found_idx}, next lyrics in {int(next_start_ms - now) if next_start_ms else '?'}ms")

            # Keep background state tracking clean
        self.current_countdown_state = countdown_state
        self.current_interlude_state = interlude_active

        # --- LINKED UI GUARD ---
        # Only push to Host UI AND Remote UI if the song title (metadata) has cleared
        if not self.painter.show_metadata:

            # 1. Update Host UI (Host handles Images or Text internally)
            self.painter.set_countdown_state(countdown_state)
            self.painter.set_interlude_state(interlude_active)

            # 2. Update Remote UI (Remote expects raw text strings)
            remote_display_text = ""
            if interlude_active:
                if not self.song_queue.is_empty():
                    next_code = self.song_queue.peek_next().code
                    next_song = self.find_song_by_code(next_code)
                    remote_display_text = f"Next: {next_song.get('name', 'Unknown')}" if next_song else "Next: ..."
                else:
                    import random
                    # Prevent flickering by locking the random message while interlude is active
                    if not getattr(self, '_stable_remote_msg', None) or not getattr(self, '_was_interlude', False):
                        self._stable_remote_msg = random.choice(
                            ["Enjoy Singing!", "MegaOke", "Relax & Sing", "Queue is Empty"])
                    remote_display_text = self._stable_remote_msg
                self._was_interlude = True
            else:
                self._was_interlude = False
                remote_display_text = countdown_state  # "4", "3", "2", "1", "Go", or ""

            # Transmit to Remote
            self._remote_send_countdown(remote_display_text)
        else:
            # If metadata/title is still showing, keep the remote cleared
            self._remote_send_countdown("")

        # --- 6. Lyric Display Logic (Branching) ---
        # Check Mode
        if self.lyrics_end_cleared:
            pass  # Song already ended and screen cleared — do not overwrite with stale data
        elif self.painter.lyric_mode == '4 Lines':
            # --- 4 LINE SLOT REPLACEMENT LOGIC (FIXED) ---

            # 1. Identify where we are in the song (Absolute Index)
            current_active_line = 0
            for i, line in enumerate(self.lines):
                if now < self.get_line_end_time(i):
                    current_active_line = i
                    break
            else:
                current_active_line = len(self.lines) - 1

            # Handle Lookahead/Interlude Jumps
            if found_idx != -1 and next_start_ms is not None:
                # If we are in an active interlude OR within 8 seconds of the next line
                if interlude_active or (next_start_ms - now < 8000):
                    # Only jump forward if found_idx is actually ahead of current
                    if found_idx > current_active_line:
                        current_active_line = found_idx

            # 2. Determine which "Pair" is active (0=Lines 0-1, 1=Lines 2-3, etc.)
            active_pair_idx = current_active_line // 2

            # 3. Determine Block State
            is_top_active = (active_pair_idx % 2 == 0)

            # 4. Calculate Lookahead Trigger for Swapping
            should_lookahead = False
            if (current_active_line % 2 == 1):
                # We are on the 2nd line of the pair -> Swap immediately
                should_lookahead = True
            else:
                # We are on the 1st line -> Check time trigger
                trigger_ms = self.get_first_word_end_ms(current_active_line)
                if now >= trigger_ms:
                    should_lookahead = True

            top_pair_display = -1
            bot_pair_display = -1

            if is_top_active:
                # We are singing the Top Block
                top_pair_display = active_pair_idx
                if should_lookahead:
                    bot_pair_display = active_pair_idx + 1  # Show Next
                else:
                    prev = active_pair_idx - 1
                    bot_pair_display = prev if prev >= 0 else active_pair_idx + 1
            else:
                # We are singing the Bottom Block
                bot_pair_display = active_pair_idx
                if should_lookahead:
                    top_pair_display = active_pair_idx + 1  # Show Next
                else:
                    prev = active_pair_idx - 1
                    top_pair_display = prev if prev >= 0 else active_pair_idx + 1

            # 5. Fetch Data and Calculate Visual Index
            four_lines_data = []
            visual_indices_map = []

            def get_line_data_safe(idx):
                if 0 <= idx < len(self.lines):
                    line_obj = self.lines[idx]
                    hl = self.calculate_highlight_for_line(idx, now)
                    # [MODIFIED] Return Romanization (4th element)
                    return (line_obj.full_text(), hl, line_obj.speaker_tag,
                            line_obj.romanized)
                return ("", 0, "",
                        "")  # [MODIFIED] Return 4 elements for empty slots

            # Slot 0 (Top A)
            idx_0 = top_pair_display * 2
            four_lines_data.append(get_line_data_safe(idx_0))
            visual_indices_map.append(idx_0)

            # Slot 1 (Top B)
            idx_1 = top_pair_display * 2 + 1
            four_lines_data.append(get_line_data_safe(idx_1))
            visual_indices_map.append(idx_1)

            # Slot 2 (Bottom A)
            idx_2 = bot_pair_display * 2
            four_lines_data.append(get_line_data_safe(idx_2))
            visual_indices_map.append(idx_2)

            # Slot 3 (Bottom B)
            idx_3 = bot_pair_display * 2 + 1
            four_lines_data.append(get_line_data_safe(idx_3))
            visual_indices_map.append(idx_3)
            self.current_4lines_indices = visual_indices_map

            # 6. Find which visual slot corresponds to the Active Line
            # This ensures the arrow points to the line currently being sung (or about to be sung)
            visual_target_index = -1
            if current_active_line in visual_indices_map:
                visual_target_index = visual_indices_map.index(
                    current_active_line)

            # Pass both the data AND the calculated target index
            self.painter.set_4lines_data(four_lines_data, visual_target_index)

        else:
            # --- DEFAULT 2 LINE LOGIC ---
            did_lines_change = False

            if interlude_active and found_idx != -1:
                # INTERLUDE MODE: Update lyrics secretly behind the curtain
                if self.top_line_index != found_idx:
                    self.top_line_index = found_idx
                    # FIX: Only pre-load the bottom line if it immediately follows
                    # found_idx with no interlude gap in between. If lines[found_idx+1]
                    # is itself separated by a large gap (another interlude), set
                    # bottom_line_index out-of-range so it resolves to None → blank.
                    next_bot_idx = found_idx + 1
                    if next_bot_idx < len(self.lines):
                        cur_line_obj = self.lines[found_idx]
                        last_frag_ms = cur_line_obj.fragments[
                            -1].abs_ms if cur_line_obj.fragments else cur_line_obj.start_ms
                        gap_to_next = self.lines[
                                          next_bot_idx].start_ms - last_frag_ms
                        if gap_to_next > 10000:
                            # Another big gap ahead — leave bottom blank (out-of-range sentinel)
                            self.bottom_line_index = len(self.lines)
                        else:
                            self.bottom_line_index = next_bot_idx
                    else:
                        self.bottom_line_index = len(self.lines)
                    did_lines_change = True
            else:
                curr_top = self.top_line_index
                curr_bot = self.bottom_line_index

                # Check TOP Line Switch
                if curr_top < len(self.lines):
                    trigger_ms = self.get_first_word_end_ms(curr_top)
                    if now >= trigger_ms:
                        target = curr_top + 1
                        if target < len(self.lines):
                            dist_to_next = self.lines[target].start_ms - now
                            if dist_to_next < 8000:
                                if self.bottom_line_index != target:
                                    self.bottom_line_index = target
                                    did_lines_change = True

                # Check BOTTOM Line Switch
                if curr_bot < len(self.lines):
                    trigger_ms = self.get_first_word_end_ms(curr_bot)
                    if now >= trigger_ms:
                        target = curr_bot + 1
                        if target < len(self.lines):
                            dist_to_next = self.lines[target].start_ms - now
                            if dist_to_next < 8000:
                                if self.top_line_index != target:
                                    self.top_line_index = target
                                    did_lines_change = True

            # Data Preparation for 2-Lines
            hide_enabled = self.settings.get('interlude_hiding_enabled', False)
            lookahead_ms = float(self.settings.get('lyric_lookahead', 8000.0))

            def get_lyric_text(line_obj, now_ms):
                if not line_obj: return "", "", ""
                if hide_enabled:
                    if line_obj.start_ms - now_ms > lookahead_ms: return "", "", ""
                return line_obj.full_text(), line_obj.speaker_tag, line_obj.romanized

            if did_lines_change or (
                    not self.lyrics_end_cleared and
                    (
                            self.painter.top_line == "" or self.painter.bottom_line == "")
            ):
                top_line = self.lines[
                    self.top_line_index] if self.top_line_index < len(
                    self.lines) else None
                bottom_line = self.lines[
                    self.bottom_line_index] if self.bottom_line_index < len(
                    self.lines) else None

                t_text, t_tag, t_rom = get_lyric_text(top_line, now)
                b_text, b_tag, b_rom = get_lyric_text(bottom_line, now)

                self.painter.set_lines(
                    t_text, self.top_line_index, t_tag, t_rom, top_line,
                    b_text, self.bottom_line_index, b_tag, b_rom, bottom_line
                )

            top_highlight = self.calculate_highlight_for_line(
                self.top_line_index, now)
            bottom_highlight = self.calculate_highlight_for_line(
                self.bottom_line_index, now)
            self.painter.set_highlights(top_highlight, bottom_highlight)

        # -------------------------------------------------------------------------
        # [NEW] Clean Ending Logic (Clear screen after last lyric)
        # Place this AT THE END of update_ui, usually after the lyric update logic
        # -------------------------------------------------------------------------
        if self.lines:
            last_line = self.lines[-1]

            # Determine the exact time the last word finishes
            if last_line.fragments:
                last_finish_ms = last_line.fragments[-1].abs_ms
            else:
                last_finish_ms = last_line.end_ms

            # Add a 1.5 second buffer + 0.5s extra delay before clearing
            if now > (last_finish_ms + 2000.0):
                if not self.lyrics_end_cleared:  # Only clear ONCE, then lock it
                    self.lyrics_end_cleared = True

                    # Clear Default 2-Line Mode
                    self.painter.set_lines("", 0, "", "", None, "", 1, "", "",
                                           None)
                    self.painter.set_highlights(0.0, 0.0)

                # Clear 4-Line Mode
                if hasattr(self.painter, 'set_4lines_data'):
                    self.painter.set_4lines_data([], -1)

                self.painter.update()

            # --- REMOTE UPGRADE: 60FPS Instant Line Flip Broadcast ---
            self._broadcast_line_flip_if_changed(now)

            # ── Chord detection (throttled to ~10 fps) ────────────────────────
            self._chord_update_counter = (self._chord_update_counter + 1) % 6
            if self._chord_update_counter == 0:
                self._update_chord_display()
            # ─────────────────────────────────────────────────────────────────
            # ─────────────────────────────────────────────────────────────────

    def _update_chord_display(self):
        """
        Push the current chord name to the painter. Respects the
        chord_display_enabled setting and the current transpose value so
        chord names always track the key.

        Two sources, in priority order:
          1. Authored chord track — if the loaded MIDI had a dedicated
             "CHORD NAME"/"Chords"/"Chord" track (parsed separately from
             lyrics, see parsers.py), its time-stamped chord names are
             looked up directly. This is exact, so it's always shown when
             available, regardless of the Smart Chords setting.
          2. Smart Chords (real-time detection) — only used as a fallback
             for songs with NO authored chord track, and only when the
             separate "smart_chords_enabled" setting is turned on. This
             keeps the two features clearly distinct: exact authored chords
             always show if present; auto-guessed chords are opt-in.
        """
        if not getattr(self.painter, 'chord_display_enabled', False):
            self.painter.set_chord("")
            return

        if self.painter.ui_state != 'PLAYING':
            self.painter.set_chord("")
            return

        # --- Source 1: authored chord track (exact, from the MIDI file) ---
        if self._authored_chord_events:
            now = self.current_play_time_ms()
            events = self._authored_chord_events
            idx = self._authored_chord_idx
            # Advance forward while the next event is due
            while idx + 1 < len(events) and events[idx + 1][1] <= now:
                idx += 1
            # Handle seeking backward (e.g. song restarted / rewound)
            while idx > 0 and events[idx][1] > now:
                idx -= 1
            self._authored_chord_idx = idx

            chord = events[idx][2] if events and events[idx][1] <= now else ""
            self.painter.set_chord(chord)
            return

        # --- Source 2: Smart Chords real-time detection ---
        # No authored chord track for this song — only proceed if the user
        # has explicitly opted into Smart Chords (auto-detect) in settings.
        if not getattr(self, 'smart_chords_enabled', False):
            self.painter.set_chord("")
            return

        if not self.player_thread or not self.player_thread.is_alive():
            self.painter.set_chord("")
            return

        # Snapshot active notes safely (MidiPlayerThread._playback_lock)
        try:
            with self.player_thread._playback_lock:
                active_notes = {ch: set(notes)
                                for ch, notes in
                                self.player_thread.active_notes.items()
                                if notes}
                is_drum = list(self.player_thread._safe_is_drum)
        except Exception:
            self.painter.set_chord("")
            return

        # NOTE: active_notes stores already-transposed pitches (msg_to_send.note),
        # so we must NOT apply transpose a second time here.
        chord = self._chord_detector.detect(
            active_notes, is_drum,
            transpose=0
        )

        # Temporal smoothing: both chord names AND blank results must persist
        # for _CHORD_STABLE_THRESHOLD consecutive frames before being pushed to
        # the display.  This prevents the chord from flashing off during brief
        # rests or note transitions where the detector momentarily returns "".
        if chord == self._chord_stable_name:
            self._chord_stable_count += 1
            if self._chord_stable_count >= self._CHORD_STABLE_THRESHOLD:
                self.painter.set_chord(chord)
        else:
            self._chord_stable_name = chord
            self._chord_stable_count = 1
            # Don't push yet — wait for it to stabilise

    def play_intro(self):
        if getattr(self, '_closing', False):
            return
        if not self.settings.get('startup_sound_enabled', True):
            return
        target = None
        base_path = self.settings.get('numbersound_path', '')
        if not base_path: base_path = PLF_DIR

        # Simplified Check List (Using set to avoid duplicates)
        paths_to_check = []
        if base_path:
            paths_to_check.append(os.path.join(base_path, "intro.mid"))
            paths_to_check.append(os.path.join(base_path, "intro.mp3"))

        # FIX: fallback must be PLF_DIR (assets/sounds), not FONT_DIR
        # (assets/icons) — FONT_DIR never contains sound files, so this
        # fallback was previously a no-op whenever numbersound_path was
        # pointed somewhere that didn't have intro.mid/.mp3.
        if PLF_DIR != base_path:
            paths_to_check.append(os.path.join(PLF_DIR, "intro.mid"))
            paths_to_check.append(os.path.join(PLF_DIR, "intro.mp3"))

        for p in paths_to_check:
            if os.path.exists(p):
                target = p
                break

        if not target:
            log_intro(
                f"No intro.mid/.mp3 found in '{base_path}' or fallback '{PLF_DIR}'.")

        if target:
            self.log_to_status(f"Playing Intro: {target}")
            log_intro(f"Playing intro: {target}")
            intro_pct = max(0, min(100, int(self.settings.get('intro_volume', 100))))
            intro_vol = int(round(self.current_master_vol * (intro_pct / 100.0)))
            if target.lower().endswith(('.mid', '.midi')):
                # Use dedicated MidiSFXPlayer — does NOT touch self.player_thread
                output_name = self.settings.get('midi_device', 'Default')
                self.midi_sfx.play(target, output_name=output_name,
                                   volume=intro_vol)
            else:
                self.intro_player = MP3Player()
                self.intro_player.load(target)
                self.intro_player.setVolume(intro_vol)
                if hasattr(self.intro_player, 'set_channel_mode'):
                    self.intro_player.set_channel_mode("STEREO")
                self.intro_player.play()

    def start_scoring(self):
        self._terminate_midi_thread()
        if self.mp3_player:
            self.mp3_player.stop()
            self.mp3_player = None
        self.timer.stop()
        self.painter.set_interlude_state(False)
        self.painter.ui_state = 'SCORING'

        # Disable transport buttons during score screen
        self.play_btn.setEnabled(False)
        self.stop_btn.setEnabled(False)
        self.next_btn.setEnabled(False)

        # Interlude is no longer visible — free its GIF/image memory immediately
        if self.painter.interlude_movie:
            self.painter.interlude_movie.stop()
            self.painter.interlude_movie = None
        self.painter.interlude_pixmap = None
        self.painter._cached_interlude_pixmap = None
        self.painter._interlude_gif_frame_cache = (None, None, -1)

        if getattr(self.painter, '_mega_score_timer', None):
            self.painter._mega_score_timer.start()

        diff = self.settings.get('score_difficulty', 'Normal')
        if diff == 'High':
            base, ceil = 65, 100
        elif diff == 'Low':
            base, ceil = 85, 100
        else:
            base, ceil = 75, 100

        score = random.randint(base, ceil)

        g_low = self.settings.get('score_greeting_text_50',
                                  "Try again next time")
        g_improve = self.settings.get('score_greeting_text_75',
                                      "Improve your singing")
        g_enough = self.settings.get('score_greeting_text_80',
                                     "You Are a Good Singer")
        g_nice = self.settings.get('score_greeting_text_85', "Nice singing")
        g_voice = self.settings.get('score_greeting_text_90',
                                    "What a nice voice!")
        g_excellent = self.settings.get('score_greeting_text_100',
                                        "Excellent Singer!")

        if score < 70:
            t, g = 1, g_low
        elif 70 <= score <= 79:
            t, g = 2, g_improve
        elif 80 <= score <= 84:
            t, g = 3, g_enough
        elif 85 <= score <= 89:
            t, g = 3, g_nice
        elif 90 <= score <= 99:
            t, g = 4, g_voice
        else:
            t, g = 5, g_excellent

        log_score(
            f"Score calculated: {score} — difficulty={diff}, trophies={t}")

        # 'score' = current animated display value (starts at 0, counts up)
        # 'target_score' = the final score (fixed, used by count-style animations)
        self.painter.score_data = {'score': 0, 'target_score': score,
                                   'trophies': t, 'greeting': g}
        log_score(f"Score: {score} | Trophies: {t} | Greeting: {g}")

        self.score_animation_timer = QTimer()
        self.score_animation_timer.setInterval(16)
        self.score_start_time = time.time()
        self.score_target = score
        self.score_animation_timer.timeout.connect(self.update_score_animation)
        self.score_animation_timer.start()

        has_sound = False
        if t > 0:
            base_path = self.settings.get('numbersound_path', '')
            if not base_path: base_path = PLF_DIR

            # Build candidate list same way play_intro() does: check the
            # configured numbersound_path first, then fall back to the
            # bundled PLF_DIR (assets/sounds) so score SFX still plays even
            # if the user's custom sound folder doesn't contain
            # score1..5.mid/.mp3.
            sfx_candidates = []
            if base_path:
                sfx_candidates.append(os.path.join(base_path, f"score{t}.mid"))
                sfx_candidates.append(os.path.join(base_path, f"score{t}.mp3"))
            # FIX: fallback is PLF_DIR (assets/sounds), not FONT_DIR
            # (assets/icons) — icons folder never contains score sounds.
            if PLF_DIR != base_path:
                sfx_candidates.append(os.path.join(PLF_DIR, f"score{t}.mid"))
                sfx_candidates.append(os.path.join(PLF_DIR, f"score{t}.mp3"))

            sfx_mid = next((p for p in sfx_candidates if p.lower().endswith(
                ('.mid', '.midi')) and os.path.exists(p)), None)
            sfx_mp3 = next((p for p in sfx_candidates if
                            p.lower().endswith('.mp3') and os.path.exists(p)),
                           None)

            score_pct = max(0, min(100, int(self.settings.get('score_volume', 100))))
            score_vol = int(round(self.current_master_vol * (score_pct / 100.0)))

            if sfx_mid:
                output_name = self.settings.get('midi_device', 'Default')
                log_scoresound(
                    f"Playing score sound (MIDI): {sfx_mid} via {output_name}")
                # Use dedicated MidiSFXPlayer — does NOT clobber self.player_thread
                # gs_reset_after=True: once the fanfare ends (or is cut short),
                # the GS is reset automatically so the synth is clean again.
                self.midi_sfx.play(
                    sfx_mid,
                    output_name=output_name,
                    volume=score_vol,
                    on_finished=self.finish_scoring,
                    gs_reset_after=True,
                )
                has_sound = True
            elif sfx_mp3:
                log_scoresound(f"Playing score sound (MP3): {sfx_mp3}")
                try:
                    self.sfx_player.player.mediaStatusChanged.disconnect()
                except:
                    pass
                self.sfx_player.player.mediaStatusChanged.connect(
                    self.on_score_sound_finished)
                self.sfx_player.setVolume(score_vol)
                if hasattr(self.sfx_player, 'set_channel_mode'):
                    self.sfx_player.set_channel_mode("STEREO")
                self.sfx_player.play(sfx_mp3)
                has_sound = True
            else:
                log_scoresound(
                    f"No score{t} sound file found in '{base_path}' or fallback '{PLF_DIR}' — silent 5s timeout will be used.")

        # ✅ FIX: Fallback — no sound file, still advance after animation completes
        if not has_sound:
            QTimer.singleShot(5000, self.finish_scoring)

    def on_score_sound_finished(self, status):
        if status == QMediaPlayer.EndOfMedia:
            if hasattr(self,
                       'score_animation_timer') and self.score_animation_timer.isActive():
                self.score_animation_timer.stop()
                self.painter.score_data['score'] = self.score_target
                self.painter.update()
            QTimer.singleShot(500, self.finish_scoring)
            try:
                self.sfx_player.player.mediaStatusChanged.disconnect()
            except:
                pass

    def update_score_animation(self):
        elapsed = time.time() - self.score_start_time
        duration = 2.0
        if elapsed < duration:
            self.painter.score_data['score'] = (
                                                       elapsed / duration) * self.score_target
        else:
            self.painter.score_data['score'] = self.score_target
            self.score_animation_timer.stop()
        # Do NOT call painter.update() here — the 60 fps timer already drives repaints
        # when ui_state == 'SCORING'.  Only schedule one if the main timer is stopped.
        if not self.timer.isActive():
            self.painter.update()

    def finish_scoring(self):
        if getattr(self.painter, '_mega_score_timer', None):
            self.painter._mega_score_timer.stop()
        final_score = self.painter.score_data.get('score', 0)
        song = self.find_song_by_code(self.current_song_code_playing)
        title = song.get('name', 'Unknown') if song else "Unknown"
        # Strip leading zeros so the stored code matches filenames (e.g. 8527, not 008527)
        raw_code = str(
            int(self.current_song_code_playing)) if self.current_song_code_playing.isdigit() else self.current_song_code_playing
        new_entry = {'score': int(final_score), 'code': raw_code,
                     'title': title}
        self.rankings.append(new_entry)
        self.rankings.sort(key=lambda x: x['score'], reverse=True)
        self.rankings = self.rankings[:10]
        self.save_rankings()
        log_ranking(
            f"New entry: {title} — Score: {int(final_score)} | Top {len(self.rankings)} saved")

        # --- REMOTE UPGRADE: Send Score to Remote App ---
        self._remote_send_score(int(final_score))

        show_ranking = self.settings.get('show_ranking_screen', True)
        if show_ranking:
            self.painter.ranking_list = self.rankings
            self.painter.ui_state = 'RANKING'
            self.painter.update()
            self.log_to_status("Ranking Display... Press Next to skip.")
            log_ranking("Ranking screen displayed.")
            self.ranking_timer.start(6000)
        else:
            self.play_btn.setEnabled(True)
            self.next_btn.setEnabled(True)
            # FIX: Reset ui_state so on_stop() doesn't bail out on the SCORING guard
            self.painter.ui_state = 'IDLE'
            self.on_next_song()

    def _is_song_playing(self):
        """Returns True if a song is currently active (MIDI thread or mp3 player running)."""
        if self.player_thread and self.player_thread.is_alive():
            return True
        if self.mp3_player and self.mp3_player.is_playing():
            return True
        return False

    def toggle_ranking_screen(self):
        """
        Ctrl+O — Manually show or hide the Ranking screen.
        • If the ranking screen is currently visible, dismiss it and restore
          the previous ui_state (without advancing to the next song).
        • Otherwise, show the ranking table immediately using the current
          rankings list — but only if no song is currently playing.
        """
        if self.painter.ui_state == 'RANKING':
            # Dismiss: stop any auto-dismiss timer and restore state
            self.ranking_timer.stop()
            # Return to PLAYING if a song is active, otherwise IDLE
            if self._is_song_playing():
                self.painter.ui_state = 'PLAYING'
            else:
                self.painter.ui_state = 'IDLE'
            self.painter.update()
            self.log_to_status("Ranking dismissed.")
        else:
            # Block opening the Ranking screen while a song is playing.
            if self._is_song_playing():
                self.log_to_status(
                    "Can't open Ranking screen while a song is playing.")
                return
            # Show: load rankings and display without starting the auto-dismiss timer
            self.load_rankings()
            self.painter.ranking_list = self.rankings
            self.painter.ui_state = 'RANKING'
            self.painter.update()
            self.log_to_status("Ranking screen — press Ctrl+O again to close.")

    def on_ranking_finished(self):
        self.ranking_timer.stop()
        self.play_btn.setEnabled(True)
        self.next_btn.setEnabled(True)
        # FIX: Reset ui_state so on_stop() doesn't bail out on the RANKING guard
        self.painter.ui_state = 'IDLE'
        self.on_next_song()

    def _on_clear_ranking(self):
        """Clears all rankings, saves the empty list, and exits the ranking screen."""
        self.ranking_timer.stop()
        self.rankings = []
        # Overwrite the JSON with an empty list
        path = self._get_ranking_path()
        try:
            import os, json as _json
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                _json.dump([], f, indent=2)
        except Exception as e:
            print(f"[Ranking] Error clearing rankings file: {e}")
        self.painter.ranking_list = []
        self.painter.ui_state = 'IDLE'  # FIX: Clear RANKING guard before transitioning
        self.painter.update()
        # Return to normal flow
        self.on_next_song()

# ---------------------------------------------------------
# ---------------------------------------------------------
    # REMOTE CONTROL LOGIC
    # ---------------------------------------------------------
    def stop_remote_server(self):
        """Stops the remote server thread if running."""
        if self.remote_thread:
            self.log_to_status("Stopping Remote Server...")
            self.remote_thread.stop()
            self.remote_thread.wait()
            self.remote_thread = None
            self.painter.set_remote_ip("", 0)  # Clear overlay
            self.log_to_status("Remote Server Stopped.")

    def init_remote_server(self):
        if not self.settings.get('enable_remote_server', False):
            return

        if self.remote_thread:
            return

        self.log_to_status(f"Starting Remote Server on port 48080...")

        # Pass the parsed RAM song_database directly into the RemoteThread
        self.remote_thread = RemoteThread(song_database_ref=self.song_database)

        self.remote_thread.worker.log_msg.connect(self.log_to_status)
        self.remote_thread.worker.direct_command.connect(self.handle_remote_command)
        self.remote_thread.start()

        # --- NEW CODE: Get IP Address and update Painter ---
        self.local_ip = self.remote_thread.worker.get_local_ip()

        # Pass IP and Hardcoded Port to Painter so it can draw the overlay
        self.painter.set_remote_ip(self.local_ip, 48080)
        self.log_to_status(f"Remote access ready: ws://{self.local_ip}:48080")

    # --- REMOTE UPGRADE: NEW COMMAND DISPATCHER ---
    def handle_remote_command(self, action, payload):
        remote_action_registry.dispatch(action, payload, app=self)

    # ------------------------------------------------------------------
    # REMOTE ACTION HELPER METHODS
    # ------------------------------------------------------------------
    def _remote_handle_play(self, payload):
        # Extract code if the JS remote sends a nested dictionary payload
        if isinstance(payload, dict):
            payload = payload.get('code', payload)

        if payload and str(payload).strip():
            self.play_song_by_code(str(payload).strip())
        else:
            self.on_play_pause()

    def _remote_handle_remove(self, payload):
        try:
            # Try by numeric slot_id first
            slot_id = int(payload)
            removed_entry = self.song_queue.remove_by_slot_id(slot_id)
            if removed_entry:
                self._persist_queue()
                self.update_queue_ui()
                self.broadcast_remote_state()
                self.log_to_status(f"Remote removed reservation: {removed_entry.code}")
                return
        except (ValueError, TypeError):
            pass

        # Fallback: Remove by string song code
        code_str = str(payload).strip()
        entries = self.song_queue.entries()
        for i, entry in enumerate(entries):
            if str(entry.code) == code_str:
                if self.song_queue.remove_by_index(i):
                    self._persist_queue()
                    self.update_queue_ui()
                    self.broadcast_remote_state()
                    self.log_to_status(f"Remote removed reservation by code: {code_str}")
                    return

    def _remote_handle_key(self, payload):
        try:
            val = int(payload)
            if val > 0:
                self.on_transpose_up()
            elif val < 0:
                self.on_transpose_down()
        except Exception:
            pass

    def _remote_handle_tempo(self, payload):
        try:
            val = int(payload)
            if val > 0:
                self.on_tempo_up()
            elif val < 0:
                self.on_tempo_down()
        except Exception:
            pass

    def _remote_handle_melody(self, payload):
        self.on_melody_cycle()

    def _remote_send_song_dict(self):
        # Used if JS explicitly asks for it via action="get_database"
        if hasattr(self, 'current_song_dict') and self.current_song_dict:
            if self.remote_thread and self.remote_thread.isRunning():
                self.remote_thread.worker.broadcast_state(self.current_song_dict)

    def _on_client_connected(self):
        """Fired automatically when a remote connects to Python Host."""
        self.broadcast_remote_state()
        if self.current_song_code_playing and getattr(self, 'remote_thread', None) and self.remote_thread.isRunning():
            # 1. Resend the Song Dictionary (Lyrics list) to the new client
            if hasattr(self, 'current_song_dict') and self.current_song_dict:
                self.remote_thread.worker.broadcast_state(self.current_song_dict)

            # 2. Force the Heartbeat to send a fresh Line Flip (Opcode 7) immediately
            self.last_broadcast_lines_hash = ""

            # 3. Fire the heartbeat immediately to sync time/tick and lyrics (Opcode 6 & 7)
            self._remote_heartbeat_tick()

            # 4. Resend current countdown/interlude state (Opcode 8)
            remote_display_text = ""
            if getattr(self, 'current_interlude_state', False):
                remote_display_text = getattr(self, '_stable_remote_msg', "Enjoy Singing!")
            else:
                remote_display_text = getattr(self, 'current_countdown_state', "")

            # Force send by clearing the cache first
            self._last_broadcast_countdown = None
            self._remote_send_countdown(remote_display_text)

    def broadcast_remote_state(self):
        """Sends JSON update to the Remote App"""
        if not self.remote_thread or not self.remote_thread.isRunning():
            return
        queue_data = [str(entry.code) for entry in self.song_queue.entries()]
        now_playing_title = "Unknown"
        now_playing_artist = ""
        if self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            now_playing_title = s.get('name', 'Unknown') if s else "Unknown"
            now_playing_artist = s.get('artistName', '') if s else ""
        current_time_sec = int(self.current_play_time_ms() / 1000)
        state = {
            "type": "state_update",
            "status": "paused" if getattr(self, 'is_paused', False) else getattr(self.painter, 'ui_state', 'IDLE'),
            "volume": getattr(self, 'current_master_vol', 100),
            "is_muted": getattr(self, 'current_master_vol', 100) == 0,
            "transpose": getattr(self, 'current_transpose', 0),
            "tempo": getattr(self, 'current_tempo_idx', 0),
            "melody": getattr(self, 'current_melody_level', 5),
            "mpx_mode": getattr(self, 'multiplex_mode', 'STEREO'),
            "current_song_code": self.current_song_code_playing or "",
            "countdown": getattr(self, 'current_countdown_state', ""),
            "interlude": getattr(self, 'current_interlude_state', False),
            "queue": queue_data,
            "now_playing": {
                "code": self.current_song_code_playing or None,
                "title": now_playing_title if self.current_song_code_playing else "Unknown",
                "artist": now_playing_artist if self.current_song_code_playing else "",
                "time": current_time_sec if self.current_song_code_playing else 0
            },
            "idle_mode": getattr(self.painter, 'idle_mode', 'SELECT')
        }
        self.remote_thread.worker.broadcast_state(state)

    # ------------------------------------------------------------------
    # REMOTE DEDICATED SYNC & HELPERS (Zero-Spam Architecture)
    # ------------------------------------------------------------------

    def _send_binary_to_remote(self, payload_bytes):
        """Safely bypasses JSON encoders to send raw 16-bit binary data to the remote."""
        if not getattr(self, 'remote_thread', None) or not self.remote_thread.isRunning():
            return
        worker = self.remote_thread.worker
        if hasattr(worker, 'broadcast_binary'):
            worker.broadcast_binary(payload_bytes)
        elif hasattr(worker, 'clients') and hasattr(worker, 'loop'):
            import asyncio
            for client in worker.clients:
                try:
                    asyncio.run_coroutine_threadsafe(client.send(payload_bytes), worker.loop)
                except Exception:
                    pass
        else:
            try:
                worker.broadcast_state(payload_bytes)
            except Exception:
                pass

    def _remote_heartbeat_tick(self):
        """Called by remote_heartbeat_timer every 1000ms when playing. Handles Time and Tick Sync ONLY."""
        if not getattr(self, 'remote_thread', None) or not self.remote_thread.isRunning():
            return
        if not self.current_song_code_playing or getattr(self, 'is_paused', False):
            return

        now = self.current_play_time_ms()

        # 1. Send Time & Tick Sync (Opcode 6)
        import struct
        tick = self._get_current_tick(now)
        live_bpm = self.get_current_bpm(tick)
        payload = struct.pack('<Bidf', 6, int(tick), float(now), float(live_bpm))
        self._send_binary_to_remote(payload)

    def _broadcast_line_flip_if_changed(self, now):
        """Called inside update_ui (60FPS) to send instantaneous 16-bit Line Flips (Opcode 7)."""
        if not getattr(self, 'remote_thread', None) or not self.remote_thread.isRunning():
            return
        if not self.current_song_code_playing or getattr(self, 'is_paused', False):
            return

        if getattr(self, 'lines', None):
            current_active_line = 0
            for i, line in enumerate(self.lines):
                if now < self.get_line_end_time(i):
                    current_active_line = i
                    break
            else:
                current_active_line = len(self.lines) - 1

            t_idx = self.top_line_index
            b_idx = self.bottom_line_index

            # FIX: Included current_active_line in the hash so it triggers when the active line moves!
            current_hash = f"{t_idx}_{b_idx}_{current_active_line}_{self.current_song_code_playing}"

            if current_hash != getattr(self, 'last_broadcast_lines_hash', ''):
                self.last_broadcast_lines_hash = current_hash

                safe_t = int(t_idx)
                safe_b = int(b_idx)
                safe_a = int(current_active_line)

                import struct
                tick = self._get_current_tick(now)
                live_bpm = self.get_current_bpm(tick)

                # 16-bit Binary format: 'H' (up to 65,535 lines)
                flip_payload = struct.pack('<BHHHif', 7, safe_t, safe_b, safe_a, int(tick), float(live_bpm))
                self._send_binary_to_remote(flip_payload)

    def _remote_send_countdown(self, countdown_state):
        """Safely sends countdown string to remote only when it changes."""
        if getattr(self, '_last_broadcast_countdown', None) != countdown_state:
            self._last_broadcast_countdown = countdown_state
            if getattr(self, 'remote_thread', None) and self.remote_thread.isRunning():
                import struct
                text_bytes = countdown_state.encode('utf-8')
                # <B packs Opcode 8, followed by the actual text bytes
                payload = struct.pack('<B', 8) + text_bytes
                self._send_binary_to_remote(payload)



    def _remote_send_score(self, final_score):
        """Sends the final calculated score to the remote."""
        if getattr(self, 'remote_thread', None) and self.remote_thread.isRunning():
            self.remote_thread.worker.broadcast_state({
                "type": "score_update",
                "score": int(final_score)
            })

    def _get_current_tick(self, current_ms):
        """Accurately calculates the current MIDI tick, fixing the 0-tick bug for MP3/MTV playback."""
        if self.player_thread and getattr(self.player_thread, 'current_tick', 0) > 0:
            return self.player_thread.current_tick
        if not hasattr(self, 'tempo_map') or not self.tempo_map:
            return int(current_ms * (480.0 / 500.0))
        rate = 1.0 + (self.current_tempo_idx * 0.05)
        if rate <= 0.05: rate = 0.05
        tpq = self.parsed.get('ticks_per_beat', 480) if hasattr(self, 'parsed') and self.parsed else 480
        c_tick = 0
        c_time = 0.0
        c_bpm = 120.0
        for tm in getattr(self, 'tempo_map', []):
            tm_tick = tm.get('tick', 0) if isinstance(tm, dict) else tm[0]
            tm_bpm = tm.get('bpm', tm.get('tempo', 120)) if isinstance(tm, dict) else tm[1]
            ticks_in_seg = tm_tick - c_tick
            seg_ms = ticks_in_seg * (60000.0 / (c_bpm * tpq * rate))
            if c_time + seg_ms > current_ms:
                break
            c_time += seg_ms
            c_tick = tm_tick
            c_bpm = tm_bpm
        rem_ms = current_ms - c_time
        if rem_ms > 0:
            c_tick += rem_ms * ((c_bpm * tpq * rate) / 60000.0)
        return int(c_tick)

    def get_current_bpm(self, tick: int) -> float:
        from megaoke.karaoke import tempo_utils
        rate = 1.0 + (self.current_tempo_idx * 0.05)
        if rate <= 0.05: rate = 0.05
        return tempo_utils.get_current_bpm(getattr(self, 'tempo_map', []), tick, rate)


def _set_windows_gpu_preference(mode: str):
    """
    Writes (or removes) the Windows GPU preference registry entry for this
    executable. This is the exact mechanism used by Windows Settings ->
    System -> Display -> Graphics preferences ("High performance" toggle).

    mode:
        'high_performance' -> GpuPreference=2  (discrete/secondary GPU)
        'power_saving'     -> GpuPreference=1  (integrated/Intel GPU)
        'unset'            -> deletes the entry so Windows decides automatically

    The key is per-user (HKCU) so no admin rights are needed.
    Takes effect immediately for the NEXT process launch — the OS GPU
    scheduler reads it when the process starts.
    """
    if sys.platform != 'win32':
        return
    try:
        import winreg
        REG_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
        exe_path = os.path.abspath(sys.executable)

        if mode == 'unset':
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, exe_path)
            except FileNotFoundError:
                pass
        else:
            pref_value = "GpuPreference=2;" if mode == 'high_performance' else "GpuPreference=1;"
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, REG_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, exe_path, 0, winreg.REG_SZ, pref_value)
        print(f"[GPU] Windows GPU preference set to '{mode}' for {os.path.basename(exe_path)}")
    except Exception as e:
        print(f"[GPU] Could not set Windows GPU preference: {e}")

def _main_inner():
    # ── Anti-Emulator Check ────────────────────────────────────────────
    from megaoke.core.anti_emulator import is_android_emulated
    _emu_detected, _emu_reasons = is_android_emulated()
    if _emu_detected:
        sys.exit(0)

    # ── CLI / IPC ───────────────────────────────────────────────────────
    _startup_args = handle_cli()

    # --- Apply GPU / OpenGL rendering backend BEFORE QApplication ---
    _gpu_mode = 'Auto (Default)'
    try:
        if os.path.exists(SETTINGS_PATH):
            with open(SETTINGS_PATH, 'r', encoding='utf-8') as _f:
                _gpu_mode = json.load(_f).get('gpu_render_mode', 'Auto (Default)')
    except Exception:
        pass

    if 'Dedicated' in _gpu_mode or 'Primary' in _gpu_mode:
        os.environ['QT_OPENGL'] = 'desktop'
        if sys.platform == 'win32':
            _set_windows_gpu_preference('high_performance')
    elif 'Secondary' in _gpu_mode:
        os.environ['QT_OPENGL'] = 'desktop'
        if sys.platform == 'win32':
            _set_windows_gpu_preference('high_performance')
    elif 'Software' in _gpu_mode:
        os.environ['QT_OPENGL'] = 'software'
        if sys.platform == 'win32':
            _set_windows_gpu_preference('unset')
    else:
        if sys.platform == 'win32':
            _set_windows_gpu_preference('unset')

    if hasattr(Qt, 'AA_EnableHighDpiScaling'):
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    if hasattr(Qt, 'AA_UseHighDpiPixmaps'):
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)

    from megaoke.services.diagnostics import install_global_exception_hook
    install_global_exception_hook()

    status, msg = LicenseManager.check_license_status()

    if status == 'VALID':
        print(f"[License] {msg}")
        log_init(f"License: VALID — {msg}")
    elif status == 'TRIAL':
        print(f"[License] {msg}")
        log_init(f"License: TRIAL — {msg}")
    elif status in ['EXPIRED', 'TRIAL_EXPIRED', 'INVALID']:
        mb = QMessageBox()
        mb.setWindowTitle("Activation Required")
        mb.setText(f"License Status: {status}")
        mb.setInformativeText("Your trial or license has expired.\n\nThe application will run in LIMITED MODE.\nCertain features like adding songs and customization are disabled.")
        mb.setIcon(QMessageBox.Warning)
        btn_activate = mb.addButton("Activate Now", QMessageBox.ActionRole)
        btn_continue = mb.addButton("Continue (Limited)", QMessageBox.ActionRole)
        mb.exec_()
        if mb.clickedButton() == btn_activate:
            dialog = ActivationDialog(parent=None)
            if dialog.exec_() == QDialog.Accepted:
                status, msg = LicenseManager.check_license_status()
                if status in ['VALID', 'TRIAL']:
                    QMessageBox.information(None, "Success", "Full features unlocked. Please restart the app.")
                    sys.exit(0)

    try:
        if HAVE_MIDO:
            print("[Init] Warming up MIDI subsystem...")
            from megaoke.media.audio import get_output_names
            get_output_names()
    except Exception as e:
        print(f"[Init] MIDI Warmup warning: {e}")

    splash_pix = None
    pix = QPixmap(":/icons/splash.png")
    if pix.isNull():
        pix = QPixmap(":/icons/splash.jpg")

    if not pix.isNull():
        splash_pix = pix
    else:
        splash_pix = QPixmap(600, 400)
        splash_pix.fill(QColor("#1a1a1a"))

    if splash_pix.width() > 1000:
        splash_pix = splash_pix.scaledToWidth(1000, Qt.SmoothTransformation)

    painter = QPainter(splash_pix)
    painter.setRenderHint(QPainter.TextAntialiasing)
    font = QFont("Arial", 24, QFont.Bold)
    painter.setFont(font)
    from megaoke import __version__
    painter.setPen(QColor("black"))
    painter.drawText(22, 52, f"Version {__version__}")
    painter.setPen(QColor("white"))
    painter.drawText(20, 50, f"Version {__version__}")
    font_small = QFont("Arial", 10)
    painter.setFont(font_small)
    painter.setPen(QColor("#cccccc"))
    painter.drawText(20, 80, "©2025,2026 - 2027 MegaOke")
    painter.drawText(20, 100, "Note: If you find some bugs, email us.")
    painter.end()

    splash = ProgressSplashScreen(splash_pix)
    splash.show()
    splash.update_progress(10, "Initializing Core UI...")
    app.setWindowIcon(QIcon(":/icons/kara.ico"))

    win = KaraokeApp()
    app.aboutToQuit.connect(win.shutdown)
    # Report which media backends are live (VLC may be missing/broken; video
    # can still work through the OpenCV fallback, silently).
    try:
        from megaoke.media import capabilities

        message = "Media: " + capabilities.describe()
        win.log_to_status(message)
        print(f"[Media] {message}")
    except Exception:
        pass
    splash.update_progress(30, "UI Loaded.")
    log_init("KaraokeApp window created.")
    time.sleep(0.1)

    splash.update_progress(40, "Loading Assets & Sound Bank...")
    time.sleep(0.2)

    splash.update_progress(50, "Loading IDX Database & Song List...")
    log_init("Loading IDX folder / song database...")
    win.try_auto_load_idx_folder()

    splash.update_progress(80, "Database Loaded.")
    log_init(f"Database loaded — {len(win.song_database)} songs.")

    splash.update_progress(90, "Initializing Audio & Intro...")
    log_init("Starting intro sequence...")
    win.play_intro()

    splash.update_progress(100, "Ready!")
    time.sleep(0.5)

    splash.finish(win)
    start_ipc_server(win)

    if _startup_args:
        # QTimer comes from the module-level PyQt5.QtCore import; a local
        # "from ... import QTimer" here would shadow it for the whole function.
        QTimer.singleShot(500, lambda: apply_args_to_window(win, _startup_args))

    startup_behavior = win.settings.get('startup_behavior', 'Maximized')
    if startup_behavior == "Fullscreen":
        win.showFullScreen()
    elif startup_behavior == "Windowed":
        win.show()
    else:
        win.showMaximized()

    win.activateWindow()
    win.setFocus()

    # First-run UX: only after the window is actually on screen. Scheduled (not
    # called) so it runs inside the main event loop, never during splash.finish().
    QTimer.singleShot(600, win._maybe_show_welcome_guide)
    QTimer.singleShot(800, win.maybe_prompt_for_database)

    try:
        sys.exit(app.exec_())
    except SystemExit:
        raise
    except Exception:
        pass

def main():
    from megaoke.services.diagnostics import enable_native_crash_log
    enable_native_crash_log()
    try:
        _main_inner()
    except SystemExit:
        raise
    except Exception:
        exc_type, exc_value, exc_tb = sys.exc_info()
        try:
            from megaoke.services.diagnostics import _show_crash_dialog
            _show_crash_dialog(exc_type, exc_value, exc_tb, origin="startup / pre-window")
        except Exception:
            import traceback as _tb
            _tb.print_exception(exc_type, exc_value, exc_tb)
        sys.exit(1)

if __name__ == "__main__":
    main()
