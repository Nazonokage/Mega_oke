"""Central paths, file-type constants and optional-dependency flags.

Deliberately free of Qt imports: this module is imported by the database,
media and service layers, all of which must stay importable without a display
(that is what lets the test suite run headless).

Qt widgets belong to megaoke.ui; Qt classes must be imported from PyQt5 there.
"""
import os
import sys

# ==========================================================
# --- APP ROOT ---
# ==========================================================
# Resolution rules live in megaoke.core.paths (one implementation, shared by
# config, media and the entry point).
from megaoke.core.paths import app_root  # noqa: E402  (path resolution first)

APP_ROOT = app_root()

USER_VIDEO_EXTENSIONS = (
    ".mp4", ".avi", ".mkv", ".mpg", ".mpeg", ".wmv", ".mov", ".flv",
    ".webm", ".dat", ".vob", ".divx",
)
USER_AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg", ".m4a", ".wma", ".flac")
USER_MIDI_EXTENSIONS = (".mid", ".midi", ".kar")

# Supported video extensions for BGV and MTV
VIDEO_EXTENSIONS = (
    ".mp4", ".avi", ".mkv", ".plf", ".mpeg", ".mpg", ".mpeg2",
    ".wmv", ".mov", ".flv", ".webm", ".vob", ".dat",
)

# ==========================================================
# --- CENTRALIZED ASSET TREE ---
# ==========================================================
KRK_ROOT = os.path.join(APP_ROOT, "assets")
FONT_DIR = os.path.join(KRK_ROOT, "icons")
IDX_DIR = os.path.join(KRK_ROOT, "index")
BGV_DIR = os.path.join(KRK_ROOT, "BGV")
MTV_DIR = os.path.join(KRK_ROOT, "mtv")
PLF_DIR = os.path.join(KRK_ROOT, "sounds")  # sound effects

# Specific file paths
SETTINGS_PATH = os.path.join(FONT_DIR, "settings.json")
DEFAULTS_PATH = os.path.join(KRK_ROOT, "defaults.json")
NEW_SONGS_PATH = os.path.join(KRK_ROOT, "newsong.lst")
RANKING_PATH = os.path.join(KRK_ROOT, "rankings.json")

# Intro files
INTRO_MIDI = os.path.join(FONT_DIR, "intro.mid")
INTRO_MP3 = os.path.join(FONT_DIR, "intro.mp3")


# ==========================================================
# --- BACKGROUND VIDEO CONTENT FILTER ---
# ==========================================================
# Folder-name keywords used to identify "adult" background-video folders.
ADULT_BGV_KEYWORDS = ("sexy", "adult", "macho", "porn", "bold")


def is_adult_bg_folder(folder_path):
    """True if the folder's basename matches one of ADULT_BGV_KEYWORDS."""
    if not folder_path:
        return False
    name = os.path.basename(os.path.normpath(str(folder_path))).lower()
    return any(keyword in name for keyword in ADULT_BGV_KEYWORDS)


def filter_adult_bg_folders(folders, settings):
    """Drop adult BGV folders unless settings['enable_sexy_bgv'] is truthy."""
    folders = folders or []
    if settings is not None and settings.get("enable_sexy_bgv", False):
        return list(folders)
    return [f for f in folders if not is_adult_bg_folder(f)]


def ensure_krk_structure():
    """Create the assets folder structure if it does not exist."""
    dirs = [KRK_ROOT, FONT_DIR, IDX_DIR, BGV_DIR, MTV_DIR, PLF_DIR]
    for directory in dirs:
        if not os.path.exists(directory):
            try:
                os.makedirs(directory)
            except OSError as exc:
                print(f"[Config] Could not create {directory}: {exc}")


# ==========================================================
# --- PRESETS & CONSTANTS ---
# ==========================================================
def get_default_ui_font_family():
    """UI font for first-run users (never 'MS Shell Dlg').

    Windows / macOS -> Arial (or a metric-compatible substitute).
    Linux           -> DejaVu Sans (Arial is usually absent there).
    """
    if sys.platform.startswith("linux"):
        return "DejaVu Sans"
    return "Arial"


# Video resolution presets (target height); 0 means "original / no resize"
RESOLUTION_PRESETS = {
    "Original": 0,
    "4K (2160p)": 2160,
    "1080p": 1080,
    "720p": 720,
    "480p": 480,
}

RANDOM_HIGHLIGHT_COLORS = [
    "#00d5d5", "#ff0000", "#ef9f00", "#00d300", "#0000ff",
    "#aa00ff", "#ff00ff", "#00aaff", "#aaaa00", "#bf7702",
    "#bf1f72", "#616161",
]

SECTOR_SIZE = 2048  # 0x800

# Graphics / performance
TARGET_FPS = 60
REFRESH_INTERVAL = int(1000 / TARGET_FPS)  # ~16 ms per frame


# ==========================================================
# --- OPTIONAL DEPENDENCIES ---
# ==========================================================
# mido is required for MIDI playback. The monkey-patch below lets 8-bit data
# bytes through (older California/Hotdog .kar files rely on it) - it is applied
# separately so a missing/renamed mido submodule can never disable MIDI itself.
try:
    import mido

    HAVE_MIDO = True
except ImportError:
    mido = None
    HAVE_MIDO = False
    print("[Config] mido not found - MIDI playback disabled (pip install mido)")

if HAVE_MIDO:
    # Old karaoke MIDI files store 8-bit values where the spec says 7-bit.
    # mido validates data bytes; relax that check globally (this is what the
    # original code intended - it silently failed on mido>=1.3 because the
    # module moved from mido.checks to mido.messages.checks).
    try:
        from mido.messages import checks as _mido_checks

        def _no_check(byte):
            return None

        _mido_checks.check_data_byte = _no_check
        import mido.messages as _mido_messages

        if hasattr(_mido_messages, "check_data_byte"):
            _mido_messages.check_data_byte = _no_check
    except Exception as exc:  # never let the patch break MIDI availability
        print(f"[Config] MIDI data-byte patch not applied: {exc}")

# python-vlc is the binding only; the libvlc runtime is located by
# megaoke.media.audio before 'import vlc'.
try:
    import vlc  # noqa: F401  (imported for HAVE_VLC / availability probe)

    HAVE_VLC = True
except ImportError:
    vlc = None
    HAVE_VLC = False
    print("[Config] python-vlc not found - video/MP3 playback disabled")
