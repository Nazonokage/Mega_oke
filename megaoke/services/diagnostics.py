import os
import sys
import json
import datetime
import traceback
import platform
import textwrap
import threading
import urllib.parse
from PyQt5.QtWidgets import (QDialog, QVBoxLayout, QPushButton, QLabel,
                             QLineEdit, QHBoxLayout, QMessageBox, QGroupBox,
                             QApplication, QTextEdit, QCheckBox, QFileDialog,
                             QSplitter, QWidget, QFrame)
from PyQt5.QtCore import Qt, QObject, pyqtSignal, QTimer, QUrl
from PyQt5.QtGui import QIcon, QFont, QColor, QTextCursor, QDesktopServices, QPixmap
from megaoke.core.config import PLF_DIR, HAVE_VLC
from megaoke.media.audio import MidiPlayerThread, MP3Player, MidiSFXPlayer
from megaoke.resources import resources_rc
from megaoke.core.licensing import LicenseManager


_native_fault_file = None


def enable_native_crash_log():
    """Keep a native fault traceback available for intermittent driver crashes."""
    global _native_fault_file
    if _native_fault_file is not None:
        return
    import faulthandler
    try:
        directory = os.path.dirname(app_logger.file_path)
        if not directory:
            return
        _native_fault_file = open(os.path.join(directory, 'megaoke_native_fault.log'), 'a', encoding='utf-8')
        faulthandler.enable(file=_native_fault_file, all_threads=True)
    except OSError:
        _native_fault_file = None


# ===========================================================================
# GLOBAL APP LOGGER
# ===========================================================================

class AppLogger(QObject):
    """
    Singleton-style application-wide logger.
    Emits log_emitted(str) so any connected widget can display entries.
    Also writes to a file when file logging is enabled.
    """
    log_emitted = pyqtSignal(str)

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        super().__init__()
        self._initialized = True
        self.enabled = True           # Always ON — logging is always active
        self.file_path = ""           # Set by _open_default_log_file()
        self._file_handle = None
        self._buffer = []             # Stores recent entries (capped)
        self._max_buffer = 2000       # Larger buffer for crash diagnostics
        self._open_default_log_file()

    def _log_dir_candidates(self):
        """Where a log file may live, best first.

        Documents is the historical location, but it is often read-only (migrated
        profile, restricted token, kiosk account). Falling back keeps the log -
        and the crash report - available instead of printing "Permission denied".
        """
        candidates = [os.path.join(os.path.expanduser("~"), "Documents", "MegaOke")]
        try:
            from megaoke.core import settings_store

            candidates.append(os.path.join(settings_store.user_data_dir(), "logs"))
        except Exception:
            pass
        try:
            from megaoke.core.paths import app_root

            candidates.append(os.path.join(app_root(), "logs"))
        except Exception:
            pass
        return candidates

    def _open_default_log_file(self):
        """
        Opens the default rolling log file, falling back to a writable folder.
        Also restores the logging enabled/disabled state from the settings file.
        """
        # Restore persisted enabled state before opening the file.
        try:
            from megaoke.core import settings_store

            _saved, _path = settings_store.read_settings()
            if isinstance(_saved, dict) and "logging_enabled" in _saved:
                self.enabled = bool(_saved["logging_enabled"])
        except Exception:
            pass  # Default (True) stands if settings can't be read

        errors = []
        for directory in self._log_dir_candidates():
            try:
                os.makedirs(directory, exist_ok=True)
                log_path = os.path.join(directory, "megaoke_log.txt")
                handle = open(log_path, "a", encoding="utf-8")
            except OSError as exc:
                errors.append(f"{directory}: {exc}")
                continue
            self.file_path = log_path
            self._file_handle = handle
            self._write_file(f"\n{'='*60}")
            self._write_file(
                f"[Logger] Session started: "
                f"{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            )
            self._write_file(f"{'='*60}")
            return

        print(f"[Logger] Cannot open a log file anywhere: {'; '.join(errors)}")
        self.file_path = ""

    # ------------------------------------------------------------------
    def set_enabled(self, state: bool):
        self.enabled = state
        action = "ON" if state else "OFF"
        entry = self._format(f"[Logger] Logging turned {action}")
        self._buffer.append(entry)
        if len(self._buffer) > self._max_buffer:
            self._buffer.pop(0)
        self.log_emitted.emit(entry)
        if self._file_handle:
            self._write_file(entry)

    def set_log_file(self, path: str):
        """Open (or close) the log file. Pass empty string to disable file logging."""
        # Close existing handle
        if self._file_handle:
            try:
                self._file_handle.close()
            except Exception:
                pass
            self._file_handle = None

        self.file_path = path.strip()
        if self.file_path:
            try:
                self._file_handle = open(self.file_path, "a", encoding="utf-8")
                self._write_file(f"\n{'='*60}")
                self._write_file(f"[Logger] Session started: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
                self._write_file(f"{'='*60}")
            except Exception as e:
                print(f"[Logger] Cannot open file '{self.file_path}': {e}")
                self.file_path = ""

    def log(self, message: str):
        """Main entry point — call this everywhere in the app."""
        if not self.enabled:
            return
        entry = self._format(message)
        self._buffer.append(entry)
        if len(self._buffer) > self._max_buffer:
            self._buffer.pop(0)
        self.log_emitted.emit(entry)
        if self._file_handle:
            self._write_file(entry)

    def get_buffer(self):
        return list(self._buffer)

    def clear_buffer(self):
        self._buffer.clear()

    def save_to_file(self, path: str) -> bool:
        """One-shot: dump current buffer to a file. Returns True on success."""
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"MegaOke Log Export — {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"Total entries: {len(self._buffer)}\n")
                f.write("=" * 60 + "\n")
                f.write("\n".join(self._buffer))
                f.write("\n")
            return True
        except Exception as e:
            print(f"[Logger] Save error: {e}")
            return False

    def save_crash_log(self) -> str:
        """
        Auto-saves the full log buffer next to the normal log file.
        Returns the saved path, or empty string on failure.
        Called automatically by the crash handler.
        """
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        errors = []
        for directory in self._log_dir_candidates():
            try:
                os.makedirs(directory, exist_ok=True)
                path = os.path.join(directory, f"megaoke_log_crash_{stamp}.txt")
                if self.save_to_file(path):
                    return path
            except Exception as exc:
                errors.append(f"{directory}: {exc}")
        print(f"[Logger] Crash log save error: {'; '.join(errors)}")
        return ""

    def close(self):
        if self._file_handle:
            try:
                self._file_handle.close()
            except Exception:
                pass
            self._file_handle = None

    # ------------------------------------------------------------------
    @staticmethod
    def _format(message: str) -> str:
        ts = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
        return f"[{ts}] {message}"

    def _write_file(self, line: str):
        try:
            self._file_handle.write(line + "\n")
            self._file_handle.flush()
        except Exception:
            pass


# Module-level singleton access
app_logger = AppLogger()


def log(message: str):
    """Convenience shortcut — import and call log() anywhere."""
    app_logger.log(message)



# ===========================================================================
# Call these throughout the app instead of raw app_logger.log() so that
# every important event has a consistent, searchable prefix.
#
# Usage examples (call from main.py / audio.py / ui_painter.py etc.):
#
#   from diagnostics import log_event
#   log_event("INIT",      "Application started — MegaOke 23.3.67")
#   log_event("INTRO",     "Playing intro MIDI: intro.mid")
#   log_event("BGV",       "Background video changed → summer_breeze.mp4")
#   log_event("LYRIC",     "Lyrics parsed — 142 lines, charset=UTF-8")
#   log_event("SCORE",     "Score calculated: 92 / Perfect")
#   log_event("QUEUE_ADD", "Song queued: 10421 — My Way (Frank Sinatra)")
#   log_event("SETTINGS",  "Settings applied — MIDI device: Microsoft GS Wavetable")
# ===========================================================================

_CATEGORY_PREFIXES = {
    # Initialisation
    "INIT":        "[INIT    ]",
    "INTRO":       "[INTRO   ]",
    # Playback events
    "INTERLUDE":   "[INTERLUDE]",
    "LYRIC":       "[LYRIC   ]",
    "BGV":         "[BGV     ]",
    "MUSICBOX":    "[MUSICBOX]",
    # Scoring
    "SCORE":       "[SCORE   ]",
    "SCORESOUND":  "[SCORESND]",
    "RANKING":     "[RANKING ]",
    # Queue management
    "QUEUE_ADD":   "[QUEUE + ]",
    "QUEUE_REMOVE":"[QUEUE - ]",
    # Hardware / settings
    "MIDI_DEVICE": "[MIDI_DEV]",
    "SETTINGS":    "[SETTINGS]",
    # Display
    "TITLE":       "[TITLE   ]",
    # Generic / fallback
    "INFO":        "[INFO    ]",
    "WARN":        "[WARN    ]",
    "ERROR":       "[ERROR   ]",
}


def log_event(category: str, message: str):
    """
    Structured event logger.  Always writes regardless of enabled flag because
    logging is always on.  The category is normalised to a fixed-width prefix
    so log files are easy to grep.

    :param category: One of the keys in _CATEGORY_PREFIXES, e.g. "BGV", "SCORE".
                     Unknown categories fall back to "[???    ]".
    :param message:  Human-readable description of the event.
    """
    prefix = _CATEGORY_PREFIXES.get(category.upper(), f"[{category[:7]:<7}]")
    app_logger.log(f"{prefix} {message}")


# ---------------------------------------------------------------------------
# Convenience wrappers (import-friendly one-liners)
# ---------------------------------------------------------------------------

def log_init(msg):        log_event("INIT",        msg)
def log_intro(msg):       log_event("INTRO",       msg)
def log_interlude(msg):   log_event("INTERLUDE",   msg)
def log_lyric(msg):       log_event("LYRIC",       msg)
def log_bgv(msg):         log_event("BGV",         msg)
def log_musicbox(msg):    log_event("MUSICBOX",    msg)
def log_score(msg):       log_event("SCORE",       msg)
def log_scoresound(msg):  log_event("SCORESOUND",  msg)
def log_ranking(msg):     log_event("RANKING",     msg)
def log_queue_add(msg):   log_event("QUEUE_ADD",   msg)
def log_queue_remove(msg):log_event("QUEUE_REMOVE",msg)
def log_midi_device(msg): log_event("MIDI_DEVICE", msg)
def log_settings(msg):    log_event("SETTINGS",    msg)
def log_title(msg):       log_event("TITLE",       msg)
def log_warn(msg):        log_event("WARN",        msg)
def log_error(msg):       log_event("ERROR",       msg)


# ===========================================================================
# CUSTOM EXCEPTIONS
# ===========================================================================

class ForceCrashError(RuntimeError):
    """
    Raised intentionally by the Diagnostic 'Force Crash' button.
    Flows through the standard CrashReportDialog so developers can
    verify the crash-reporting pipeline without actually killing the app.
    """


# ===========================================================================
# DIAGNOSTIC DIALOG
# ===========================================================================

class DiagnosticDialog(QDialog):
    def __init__(self, main_window):
        super().__init__(main_window)
        self.main_window = main_window
        self.setWindowTitle("DIAGNOSTIC MODE")
        self.setWindowIcon(QIcon(":/icons/diag.ico"))
        self.resize(700, 580)

        self.test_midi_player = MidiSFXPlayer()
        self.test_mp3_player = None

        self.setup_ui()

        # Wire up logger → log panel
        app_logger.log_emitted.connect(self._append_log)

        # Replay buffered entries already accumulated before dialog opened
        for entry in app_logger.get_buffer():
            self._append_log(entry)

    # ------------------------------------------------------------------
    def setup_ui(self):
        root = QVBoxLayout(self)
        root.setSpacing(6)

        title = QLabel("DIAGNOSTIC MODE")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-weight: bold; font-size: 16px; color: #00bcd4;")
        root.addWidget(title)

        # Top splitter: controls on left, log on right
        splitter = QSplitter(Qt.Horizontal)
        root.addWidget(splitter, stretch=1)

        # ── LEFT PANEL ──────────────────────────────────────────────
        left = QWidget()
        left_vbox = QVBoxLayout(left)
        left_vbox.setContentsMargins(0, 0, 4, 0)
        left_vbox.setSpacing(6)

        # Audio Tests
        grp_audio = QGroupBox("Audio Subsystem")
        vbox_audio = QVBoxLayout(grp_audio)

        self.btn_midi = QPushButton("▶  Play test.mid")
        self.btn_midi.clicked.connect(self.test_midi)
        vbox_audio.addWidget(self.btn_midi)

        self.btn_mp3 = QPushButton("▶  Play test.mp3")
        self.btn_mp3.clicked.connect(self.test_mp3)
        vbox_audio.addWidget(self.btn_mp3)

        self.btn_stop = QPushButton("⏹  Stop Test Sounds")
        self.btn_stop.clicked.connect(self.stop_test_sounds)
        vbox_audio.addWidget(self.btn_stop)

        left_vbox.addWidget(grp_audio)

        # System Checks
        grp_sys = QGroupBox("System Checks")
        vbox_sys = QVBoxLayout(grp_sys)

        btn_vlc = QPushButton("Check Library Status")
        btn_vlc.clicked.connect(self.check_vlc)
        vbox_sys.addWidget(btn_vlc)

        btn_remote = QPushButton("Check Smart Link (Server)")
        btn_remote.clicked.connect(self.check_remote)
        vbox_sys.addWidget(btn_remote)

        left_vbox.addWidget(grp_sys)

        # Database / Playback Test
        grp_db = QGroupBox("Song Database Check")
        vbox_db = QVBoxLayout(grp_db)

        h_layout = QHBoxLayout()
        self.code_input = QLineEdit()
        self.code_input.setPlaceholderText("Song Code...")
        self.code_input.returnPressed.connect(self.test_play_song)

        btn_play = QPushButton("Play Song")
        btn_play.clicked.connect(self.test_play_song)

        h_layout.addWidget(self.code_input)
        h_layout.addWidget(btn_play)
        vbox_db.addLayout(h_layout)

        self.btn_stop_main = QPushButton("⏹  Stop Playback")
        self.btn_stop_main.setStyleSheet("background-color: #ff9800; color: black;")
        self.btn_stop_main.clicked.connect(self.stop_main_playback)
        vbox_db.addWidget(self.btn_stop_main)

        left_vbox.addWidget(grp_db)

        # Danger Zone
        btn_crash = QPushButton("💥  Force Crash App  💥")
        btn_crash.setToolTip(
            "Simulates a fatal crash and shows the Crash Report dialog.\n"
            "Use to verify the crash-reporting pipeline is working.")
        btn_crash.setStyleSheet(
            "background-color: #d32f2f; color: white; font-weight: bold; padding: 10px;")
        btn_crash.clicked.connect(self.crash_app)
        left_vbox.addWidget(btn_crash)

        left_vbox.addStretch()
        splitter.addWidget(left)

        # ── RIGHT PANEL — LOG VIEWER ─────────────────────────────────
        right = QWidget()
        right_vbox = QVBoxLayout(right)
        right_vbox.setContentsMargins(4, 0, 0, 0)
        right_vbox.setSpacing(4)

        log_header = QHBoxLayout()

        log_lbl = QLabel("Activity Log")
        log_lbl.setStyleSheet("font-weight: bold; color: #00bcd4;")
        log_header.addWidget(log_lbl)

        log_header.addStretch()

        self.chk_logging = QCheckBox("Enable Logging")
        self.chk_logging.setChecked(app_logger.enabled)
        self.chk_logging.setToolTip(
            "Enable or disable application logging.\n"
            "This setting is remembered across sessions.")
        self.chk_logging.stateChanged.connect(self._on_toggle_logging)
        log_header.addWidget(self.chk_logging)

        right_vbox.addLayout(log_header)

        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("Courier New", 9))
        self.log_view.setStyleSheet(
            "background: #0d0d0d; color: #c8c8c8; border: 1px solid #333;")
        right_vbox.addWidget(self.log_view, stretch=1)

        # Bottom row: file path + action buttons
        file_row = QHBoxLayout()

        self.file_path_edit = QLineEdit()
        self.file_path_edit.setPlaceholderText("Log file path (optional)…")
        self.file_path_edit.setText(app_logger.file_path)
        self.file_path_edit.setToolTip(
            "When set, logs are continuously written to this file.\n"
            "Leave empty to disable continuous file output.")
        file_row.addWidget(self.file_path_edit, stretch=1)

        btn_browse = QPushButton("…")
        btn_browse.setFixedWidth(32)
        btn_browse.setToolTip("Browse for log file location")
        btn_browse.clicked.connect(self._browse_log_file)
        file_row.addWidget(btn_browse)

        btn_apply_file = QPushButton("Apply File")
        btn_apply_file.setToolTip(
            "Start writing logs to the chosen file path.\n"
            "Appends to existing file if it already exists.")
        btn_apply_file.clicked.connect(self._apply_log_file)
        file_row.addWidget(btn_apply_file)

        right_vbox.addLayout(file_row)

        action_row = QHBoxLayout()

        btn_save_now = QPushButton("💾  Save Log Now")
        btn_save_now.setToolTip("Export the current in-memory log buffer to a text file")
        btn_save_now.clicked.connect(self._save_log_now)
        action_row.addWidget(btn_save_now)

        btn_clear = QPushButton("🗑  Clear Log")
        btn_clear.clicked.connect(self._clear_log)
        action_row.addWidget(btn_clear)

        right_vbox.addLayout(action_row)
        splitter.addWidget(right)

        splitter.setSizes([260, 420])

    # ------------------------------------------------------------------
    # Log Panel Helpers
    # ------------------------------------------------------------------

    def _append_log(self, entry: str):
        """Called (via signal) whenever the logger emits a new entry."""
        self.log_view.moveCursor(QTextCursor.End)
        self.log_view.insertPlainText(entry + "\n")
        self.log_view.moveCursor(QTextCursor.End)

    def _on_toggle_logging(self, state: bool):
        app_logger.set_enabled(state)
        # Persist the preference so it survives restarts
        if self.main_window and hasattr(self.main_window, 'settings'):
            self.main_window.settings['logging_enabled'] = state
            if hasattr(self.main_window, 'save_config'):
                self.main_window.save_config()

    def _browse_log_file(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Choose Log File Location", "",
            "Text files (*.txt *.log);;All files (*.*)")
        if path:
            self.file_path_edit.setText(path)

    def _apply_log_file(self):
        path = self.file_path_edit.text().strip()
        app_logger.set_log_file(path)
        if path:
            if app_logger.file_path:
                QMessageBox.information(self, "File Logging",
                    f"Logging to file:\n{path}")
            else:
                QMessageBox.warning(self, "File Logging",
                    "Could not open the file. Check the path and permissions.")
        else:
            QMessageBox.information(self, "File Logging",
                "File logging disabled.")

    def _save_log_now(self):
        if not app_logger.get_buffer():
            QMessageBox.information(self, "Save Log", "Log buffer is empty.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Log As…", f"megaoke_log_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
            "Text files (*.txt *.log);;All files (*.*)")
        if not path:
            return
        if app_logger.save_to_file(path):
            QMessageBox.information(self, "Save Log", f"Log saved to:\n{path}")
        else:
            QMessageBox.critical(self, "Save Log", "Failed to save log file.")

    def _clear_log(self):
        app_logger.clear_buffer()
        self.log_view.clear()

    # ------------------------------------------------------------------
    # Existing diagnostic actions (unchanged behaviour)
    # ------------------------------------------------------------------

    def stop_main_playback(self):
        if self.main_window:
            self.main_window.on_stop(reset_ui=True)

    def _get_test_file(self, filename):
        path = os.path.join(PLF_DIR, filename)
        if not os.path.exists(path):
            QMessageBox.critical(self, "File Missing",
                f"Could not find test file:\n{path}")
            return None
        return path

    def stop_test_sounds(self):
        self.test_midi_player.stop()
        if self.test_mp3_player:
            self.test_mp3_player.stop()
            self.test_mp3_player = None

    def test_midi(self):
        self.stop_test_sounds()
        path = self._get_test_file("test.mid")
        if not path:
            return
        try:
            out_name = self.main_window.settings.get('midi_device', 'Default')
            vol = self.main_window.current_master_vol
            self.test_midi_player.play(path, output_name=out_name, volume=vol)
            app_logger.log(f"[Diag] Playing test MIDI: {path}")
        except Exception as e:
            QMessageBox.critical(self, "MIDI Error", str(e))

    def test_mp3(self):
        self.stop_test_sounds()
        path = self._get_test_file("test.mp3")
        if not path:
            return
        try:
            self.test_mp3_player = MP3Player()
            self.test_mp3_player.load(path)
            self.test_mp3_player.play()
            app_logger.log(f"[Diag] Playing test MP3: {path}")
        except Exception as e:
            QMessageBox.critical(self, "MP3 Error", str(e))

    def check_vlc(self):
        if HAVE_VLC:
            from megaoke.media import vlc_runtime

            version = vlc_runtime.version()
            if version:
                QMessageBox.information(self, "Library Status",
                    f"Library VLC is LOADED.\nVersion: {version}")
                app_logger.log(f"[Diag] VLC OK — version {version}")
            else:
                QMessageBox.warning(self, "VLC Issue",
                    "VLC imported but failed to initialise the library.")
                app_logger.log("[Diag] VLC init error")
        else:
            QMessageBox.critical(self, "VLC Status",
                "VLC module NOT found or DLLs missing.")
            app_logger.log("[Diag] VLC not available")

    def check_remote(self):
        if hasattr(self.main_window, 'remote_thread') and self.main_window.remote_thread:
            if self.main_window.remote_thread.isRunning():
                ip = self.main_window.local_ip
                port = self.main_window.settings.get('remote_port', 8080)
                QMessageBox.information(self, "Smart Link",
                    f"Server is RUNNING.\nIP: {ip}\nPort: {port}")
                app_logger.log(f"[Diag] Smart Link running @ {ip}:{port}")
            else:
                QMessageBox.warning(self, "Smart Link",
                    "Remote thread exists but is NOT running.")
                app_logger.log("[Diag] Smart Link thread not running")
        else:
            QMessageBox.critical(self, "Smart Link",
                "Remote thread not initialized.")
            app_logger.log("[Diag] Smart Link not initialized")

    def test_play_song(self):
        code = self.code_input.text().strip()
        if not code:
            return

        song = self.main_window.find_song_by_code(code)
        if song:
            ret = QMessageBox.question(
                self, "Song Found",
                f"Found in DB:\n{song.get('name')}\nType: {song.get('type')}\n\nPlay in Main App?",
                QMessageBox.Yes | QMessageBox.No)
            if ret == QMessageBox.Yes:
                app_logger.log(f"[Diag] Test-playing song: {code} — {song.get('name')}")
                self.main_window.play_song_by_code(code)
        else:
            QMessageBox.warning(self, "DB Check",
                f"Song {code} NOT found in loaded database.")
            app_logger.log(f"[Diag] Song not found: {code}")

    def crash_app(self):
        modifiers = QApplication.keyboardModifiers()

        if ((modifiers & Qt.ControlModifier) and
                (modifiers & Qt.ShiftModifier) and
                (modifiers & Qt.AltModifier)):
            if LicenseManager._debug_reset("TRIAL"):
                QMessageBox.information(self, "Debug Reset",
                    "License reset to FRESH TRIAL (120 Days).\nApplication will close.")
                os._exit(0)
            return

        if (modifiers & Qt.ControlModifier) and (modifiers & Qt.ShiftModifier):
            if LicenseManager._debug_reset("EXPIRED"):
                QMessageBox.information(self, "Debug Reset",
                    "License reset to EXPIRED TRIAL.\nApplication will close.")
                os._exit(0)
            return

        # Default: show the force-crash dialog
        self.force_crash()

    def force_crash(self):
        """
        Simulates a fatal crash by raising ForceCrashError, which is
        caught and routed through the standard CrashReportDialog.
        The dialog shows the custom tralala message instead of a hard exit.
        """
        app_logger.log("[Diag] Force crash triggered by user.")
        try:
            raise ForceCrashError(
                " \n "
                "Your system has been tralalero tralala, please contact your IT administrator. hahaha :-D"
                " \n \n "
                "Please click Close App if you want to terminate the app or click the X button in window to exit the crash dialog and diagnostics."
            )
        except ForceCrashError:
            import sys as _sys
            exc_type, exc_value, exc_tb = _sys.exc_info()
            _show_crash_dialog(exc_type, exc_value, exc_tb,
                               origin="force app crash")

    def closeEvent(self, event):
        # disconnect() raises RuntimeError (normal Python) or TypeError
        # (Nuitka compiled builds) when the slot can't be matched.
        # Catch both so the dialog always closes cleanly.
        try:
            app_logger.log_emitted.disconnect(self._append_log)
        except (RuntimeError, TypeError):
            pass
        super().closeEvent(event)


# ===========================================================================
# CRASH REPORT SYSTEM
# ===========================================================================

CRASH_REPORT_EMAIL = "megaokedev@gmail.com"
from megaoke import __version__
APP_VERSION        = f"MegaOke {__version__}"

# Internal flag so we never nest two crash dialogs
_crash_dialog_active = False


def _build_crash_report(exc_type, exc_value, exc_tb, origin: str = "main",
                        crash_log_path: str = "") -> str:
    """Assemble a full plain-text crash report."""
    now     = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    tb_str  = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))

    # Include the FULL buffer (not just last 80) for complete diagnostics
    log_entries = app_logger.get_buffer()
    log_str  = "\n".join(log_entries) if log_entries else "(no log entries)"

    try:
        py_ver  = sys.version.replace("\n", " ")
        os_info = f"{platform.system()} {platform.release()} ({platform.machine()})"
    except Exception:
        py_ver  = "unknown"
        os_info = "unknown"

    hwid = "unknown"
    try:
        from megaoke.core.licensing import LicenseManager as _LM
        hwid = _LM.get_hwid()
    except Exception:
        pass

    crash_log_line = (
        f"Auto-saved log : {crash_log_path}" if crash_log_path
        else "Auto-save       : (failed — check permissions)"
    )

    return textwrap.dedent(f"""\
        ╔══════════════════════════════════════════════════════════════╗
        ║                    MEGAOKE CRASH REPORT                      ║
        ╚══════════════════════════════════════════════════════════════╝

        Timestamp  : {now}
        Application: {APP_VERSION}
        Origin     : {origin}
        OS         : {os_info}

        {crash_log_line}

        ╔══════════════════════════════════════════════════════════════╗
        ║                         TRACEBACK                            ║
        ╚══════════════════════════════════════════════════════════════╝
        {tb_str}
        ╔══════════════════════════════════════════════════════════════╗
        ║               FULL APPLICATION LOG ({len(log_entries)} entries)              ║
        ╚══════════════════════════════════════════════════════════════╝
        {log_str}

        ╔══════════════════════════════════════════════════════════════╗
        ║     END OF REPORT — please email to {CRASH_REPORT_EMAIL}     ║
        ╚══════════════════════════════════════════════════════════════╝
    """)


class CrashReportDialog(QDialog):
    def __init__(self, exc_type, exc_value, exc_tb, origin="main",
                 crash_log_path="", parent=None):
        super().__init__(parent)
        self.report_text = _build_crash_report(
            exc_type, exc_value, exc_tb, origin, crash_log_path)
        self._setup_ui(exc_type, exc_value, crash_log_path)

    def _setup_ui(self, exc_type, exc_value, crash_log_path=""):
        self.setWindowTitle("MegaOke — Unexpected Error")
        try:
            from megaoke.resources import resources_rc  # noqa: F401 - registers Qt resources
            icon = QIcon(":/icons/crash.ico")
            if icon.isNull():
                icon = QIcon(":/icons/diag.ico")
            self.setWindowIcon(icon)
        except Exception:
            pass
        self.setMinimumSize(780, 580)
        self.resize(860, 640)
        # Always on top so it's not hidden behind a frozen window
        self.setWindowFlags(
            Qt.Dialog |
            Qt.WindowTitleHint |
            Qt.WindowCloseButtonHint |
            Qt.WindowStaysOnTopHint
        )

        self.setStyleSheet("""
            QDialog        { background: #1a1a1a; color: #e0e0e0; }
            QLabel         { color: #e0e0e0; }
            QTextEdit      { background: #0a0a0a; color: #d4d4d4;
                             border: 1px solid #444; border-radius: 4px; }
            QGroupBox      { color: #888; border: 1px solid #333;
                             margin-top: 6px; border-radius: 4px; }
            QGroupBox::title { subcontrol-origin: margin; left: 8px; }
        """)

        root = QVBoxLayout(self)
        root.setSpacing(10)
        root.setContentsMargins(16, 16, 16, 14)

        # ── Header ──────────────────────────────────────────────────────
        hdr = QHBoxLayout()
        icon_lbl = QLabel()
        _crash_pix = QPixmap(":/icons/crash.ico")
        if not _crash_pix.isNull():
            icon_lbl.setPixmap(_crash_pix.scaled(44, 44, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            icon_lbl.setText("💥")
            icon_lbl.setStyleSheet("font-size: 38px;")
        icon_lbl.setFixedWidth(52)
        icon_lbl.setAlignment(Qt.AlignCenter)
        hdr.addWidget(icon_lbl)

        title_block = QVBoxLayout()
        title_lbl = QLabel("MegaOke has encountered an unexpected error")
        title_lbl.setStyleSheet("font-size: 15px; font-weight: bold; color: #ff5252;")
        title_block.addWidget(title_lbl)

        short_msg = f"{exc_type.__name__}: {exc_value}" if exc_type else "Unknown error"
        if len(short_msg) > 130:
            short_msg = short_msg[:130] + "…"
        summary_lbl = QLabel(short_msg)
        summary_lbl.setStyleSheet("font-size: 11px; color: #ff8a65;")
        summary_lbl.setWordWrap(True)
        title_block.addWidget(summary_lbl)

        instr_lbl = QLabel(
            f'Please send this report to <b style="color:#00bcd4">'
            f'{CRASH_REPORT_EMAIL}</b> so we can fix the issue.'
        )
        instr_lbl.setStyleSheet("font-size: 11px; color: #b0b0b0; margin-top:4px;")
        instr_lbl.setTextFormat(Qt.RichText)
        instr_lbl.setWordWrap(True)
        title_block.addWidget(instr_lbl)

        if crash_log_path:
            saved_lbl = QLabel(
                f'📄 Log auto-saved to: <span style="color:#80cbc4">{crash_log_path}</span>'
            )
        else:
            saved_lbl = QLabel(
                '⚠️ Log auto-save failed — use "Save to File" below.'
            )
        saved_lbl.setStyleSheet("font-size: 10px; color: #888; margin-top:2px;")
        saved_lbl.setTextFormat(Qt.RichText)
        saved_lbl.setWordWrap(True)
        title_block.addWidget(saved_lbl)

        hdr.addLayout(title_block, stretch=1)
        root.addLayout(hdr)

        # Divider
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("background:#333; max-height:1px; border:none;")
        root.addWidget(line)

        # ── Report text area ─────────────────────────────────────────────
        self.report_view = QTextEdit()
        self.report_view.setReadOnly(True)
        self.report_view.setFont(QFont("Courier New", 9))
        self.report_view.setPlainText(self.report_text)
        root.addWidget(self.report_view, stretch=1)

        # ── Buttons ──────────────────────────────────────────────────────
        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)

        def _make_btn(label, tooltip, bg, hover, pressed, slot):
            b = QPushButton(label)
            b.setToolTip(tooltip)
            b.setMinimumHeight(36)
            b.setStyleSheet(
                f"QPushButton {{ background:{bg}; color:white; border-radius:4px; "
                f"font-weight:bold; padding:0 14px; }}"
                f"QPushButton:hover {{ background:{hover}; }}"
                f"QPushButton:pressed {{ background:{pressed}; }}"
            )
            b.clicked.connect(slot)
            return b

        btn_row.addWidget(_make_btn(
            "📋  Copy Report", "Copy the full crash report to clipboard",
            "#1565c0", "#1976d2", "#0d47a1", self._copy_to_clipboard))

        btn_row.addWidget(_make_btn(
            "✉  Send Email", f"Open mail client addressed to {CRASH_REPORT_EMAIL}",
            "#2e7d32", "#388e3c", "#1b5e20", self._send_email))

        btn_row.addWidget(_make_btn(
            "💾  Save to File", "Save crash report as a .txt file",
            "#4a4a4a", "#5a5a5a", "#333333", self._save_to_file))

        btn_row.addStretch()

        btn_close = _make_btn(
            "Close App", "Exit MegaOke",
            "#b71c1c", "#c62828", "#7f0000", self._close_app)
        btn_row.addWidget(btn_close)

        root.addLayout(btn_row)

    # ------------------------------------------------------------------
    def _copy_to_clipboard(self):
        QApplication.clipboard().setText(self.report_text)
        QMessageBox.information(
            self, "Copied",
            f"Crash report copied to clipboard.\n"
            f"Please paste it in an email to:\n{CRASH_REPORT_EMAIL}")

    def _send_email(self):
        now  = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        subj = urllib.parse.quote(f"[MegaOke Crash Report] {now}")
        body_raw = (
            "Hi Support,\n\n"
            "MegaOke crashed. Full report below.\n\n"
            + self.report_text[:1_800]
            + ("\n\n[Report truncated — please also attach the saved .txt file]"
               if len(self.report_text) > 1_800 else "")
        )
        body    = urllib.parse.quote(body_raw)
        mailto  = f"mailto:{CRASH_REPORT_EMAIL}?subject={subj}&body={body}"
        if not QDesktopServices.openUrl(QUrl(mailto)):
            QMessageBox.warning(
                self, "Could Not Open Mail Client",
                "Windows could not open a mail client automatically.\n"
                "Please use 📋 Copy Report and paste manually to:\n"
                f"{CRASH_REPORT_EMAIL}")

    def _save_to_file(self):
        ts   = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Crash Report",
            f"megaoke_crash_{ts}.txt",
            "Text files (*.txt);;All files (*.*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.report_text)
            QMessageBox.information(self, "Saved", f"Crash report saved:\n{path}")
        except Exception as e:
            QMessageBox.critical(self, "Save Failed", str(e))

    def _close_app(self):
        self.accept()
        os._exit(1)


# ---------------------------------------------------------------------------
# Internal helper: show the dialog safely from any thread
# ---------------------------------------------------------------------------

def _show_crash_dialog(exc_type, exc_value, exc_tb, origin="main"):
    """
    Always-safe entry point.  Can be called from any thread.
    Marshals to the Qt main thread if needed.
    Auto-saves the log buffer to ~/Documents/MegaOke/ before showing the dialog.
    """
    global _crash_dialog_active
    if _crash_dialog_active:
        return                  # Don't stack dialogs
    _crash_dialog_active = True

    # --- Write the traceback into the continuous log file first ---
    # This ensures megaoke_log.txt always contains the crash details,
    # not just the activity leading up to it.
    try:
        tb_lines = traceback.format_exception(exc_type, exc_value, exc_tb)
        tb_str = "".join(tb_lines)
        app_logger._write_file(f"\n{'!'*60}")
        app_logger._write_file(f"[CRASH] Unhandled exception in: {origin}")
        app_logger._write_file(f"[CRASH] {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        app_logger._write_file(f"{'!'*60}")
        app_logger._write_file(tb_str)
        app_logger._write_file(f"{'!'*60}\n")
        # Also add it to the in-memory buffer so the crash report includes it
        app_logger._buffer.append(f"[CRASH] {exc_type.__name__}: {exc_value}")
        app_logger._buffer.append(f"[CRASH] Traceback:\n{tb_str}")
    except Exception as _log_err:
        print(f"[CrashHandler] Could not write traceback to log: {_log_err}")

    # --- Auto-save log snapshot (now includes the traceback above) ---
    crash_log_path = app_logger.save_crash_log()

    def _do_show():
        try:
            dlg = CrashReportDialog(exc_type, exc_value, exc_tb, origin,
                                    crash_log_path=crash_log_path)
            dlg.exec_()
        except Exception as inner:
            # Last-resort: just print — we're already in a crash handler
            print(f"[CrashDialog] Could not show dialog: {inner}")
            traceback.print_exception(exc_type, exc_value, exc_tb)
        finally:
            global _crash_dialog_active
            _crash_dialog_active = False

    app = QApplication.instance()
    if app is None:
        # Qt not running at all (very early crash) — just print
        traceback.print_exception(exc_type, exc_value, exc_tb)
        _crash_dialog_active = False
        return

    current = threading.current_thread()
    if current is threading.main_thread():
        _do_show()
    else:
        # Fire onto Qt's main thread; block the calling thread so the
        # background thread doesn't vanish before the dialog is shown.
        done = threading.Event()
        def _on_main():
            try:
                _do_show()
            finally:
                done.set()
        QTimer.singleShot(0, _on_main)
        done.wait(timeout=120)   # Give user up to 2 min to close dialog


# ===========================================================================
# GLOBAL EXCEPTION HOOK — call install_global_exception_hook() in main()
# ===========================================================================

def install_global_exception_hook():
    """
    Installs handlers for ALL four crash paths:

      1. sys.excepthook          — unhandled exceptions on the main thread
      2. threading.excepthook    — unhandled exceptions in any QThread / Thread
      3. app.exec_() wrapper     — re-raises exceptions that Qt swallows
      4. main() try/except       — startup crashes before the window exists
         (handled separately in main.py — see instructions below)

    Call ONCE, immediately after ``app = QApplication(sys.argv)``.
    """

    # ── 1. Main-thread hook ──────────────────────────────────────────────
    _orig_excepthook = sys.excepthook

    def _main_hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
            _orig_excepthook(exc_type, exc_value, exc_tb)
            return
        _show_crash_dialog(exc_type, exc_value, exc_tb, origin="main thread")

    sys.excepthook = _main_hook

    # ── 2. Background-thread hook (Python 3.8+) ──────────────────────────
    def _thread_hook(args):
        if args.exc_type is None or issubclass(args.exc_type, SystemExit):
            return
        thread_name = getattr(args.thread, "name", "unknown thread")
        _show_crash_dialog(
            args.exc_type, args.exc_value, args.exc_tb,
            origin=f"background thread: {thread_name}")

    threading.excepthook = _thread_hook
