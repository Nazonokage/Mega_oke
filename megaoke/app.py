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
from megaoke.services.remote_mixin import RemoteControlMixin
from megaoke.karaoke.coin_mixin import CoinVoucherMixin
from megaoke.karaoke.scoring_mixin import ScoringRankingMixin
from megaoke.karaoke.music_box_mixin import MusicBoxMixin
from megaoke.karaoke.queue_mixin import QueueControllerMixin
from megaoke.karaoke.playback_mixin import PlaybackEngineMixin
from megaoke.core.settings_mixin import SettingsMixin
from megaoke.media.bg_media_mixin import BackgroundMediaMixin, CameraWorker
from megaoke.db.workers import (
    ENTER_OPEN_SEARCH,
    ENTER_PLAY_CODE,
    ENTER_RESERVE_CODE,
    ENTER_RESUME,
    SearchWorker,
    SongLoaderWorker,
)
from megaoke.db.library_mixin import SongLibraryMixin
from megaoke.ui.search_mixin import SearchOverlayMixin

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

class KaraokeApp(
    QWidget,
    RemoteControlMixin,
    CoinVoucherMixin,
    ScoringRankingMixin,
    BackgroundMediaMixin,
    SearchOverlayMixin,
    SongLibraryMixin,
    SettingsMixin,
    MusicBoxMixin,
    QueueControllerMixin,
    PlaybackEngineMixin,
):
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

    def _clear_typed_code_if_matches(self, code_str: str):
        if self.current_song_code_input == code_str:
            self.current_song_code_input = ""
            self.update_idle_display()
        if self.playback_song_code_input == code_str:
            self.playback_song_code_input = ""
            self.update_playback_input_display()
            if hasattr(self, 'painter'):
                self.painter.set_playback_input_display("", "", "")

    def _reserve_song_impl(self, code_str: str, priority: bool = False):
        if not code_str:
            self.log_to_status("Enter a code to First Reserve." if priority else "Enter a code to reserve.")
            return

        if not self._coin_can_reserve():
            self._notify_no_credit_reserve()
            return

        # If idle and queue is empty, play immediately instead of queuing.
        if not self.current_song_code_playing and self.song_queue.is_empty():
            KaraokeApp._clear_typed_code_if_matches(self, code_str)
            self.play_song_by_code(code_str)
            return

        code_str = code_str.zfill(6)
        song = self.find_song_by_code(code_str)
        if not song:
            self.log_to_status(f"Song {code_str} not found.")
            return

        if song.get('type') not in ['midi', 'mp3', 'user_mtv', 'user_mp3', 'user_midi']:
            self.log_to_status(f"Song {code_str} is not a playable format.")
            return

        queue_code = str(song.get('code', code_str))
        if hasattr(self, '_confirm_duplicate_queue') and not self._confirm_duplicate_queue(queue_code, song):
            return

        _before = self._queue_entry_ids()
        if priority:
            self.song_queue.add_priority(queue_code)
        else:
            self.song_queue.add(queue_code)
        self._tag_new_queue_entry(_before)
        if hasattr(self, '_persist_queue'):
            self._persist_queue()
        self.update_queue_ui()
        self.broadcast_remote_state()

        label = "First Reserved (Priority)" if priority else "Reserved"
        self.log_to_status(f"{label}: {queue_code}{self._ticket_log_suffix()}")
        self.mouse_controls.notify_song_added(song.get('name', queue_code), song.get('artistName', ''), priority=priority)
        prefix = "[PRIORITY]" if priority else f"[{len(self.song_queue)}]"
        log_queue_add(f"{prefix} {queue_code} — {song.get('name', '?')} / {song.get('artistName', '?')}")
        KaraokeApp._clear_typed_code_if_matches(self, code_str)

    def reserve_song(self, code_str: str):
        KaraokeApp._reserve_song_impl(self, code_str, priority=False)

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
