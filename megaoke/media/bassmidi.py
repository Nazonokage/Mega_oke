from __future__ import annotations

"""
bassmidi.py — BASS + BASSMIDI wrapper for MegaOke
==================================================
Provides a zero-install software MIDI synthesizer using the BASS audio
library and the BASSMIDI plugin.  No external MIDI ports or virtual devices
are required — the user just drops a soundfont (.sf2/.sf3/.dls) in the
settings dialog and MIDI plays through their speakers immediately.

Dual-Stream Design (v2)
-----------------------
BASSMIDI now uses TWO separate 16-channel streams to mirror the standard
dual-port MIDI model used by all other devices:

  * Stream 1  → Port 0 tracks → channels 0-15   (MIDI channels 1-16)
  * Stream 2  → Port 1 tracks → channels 0-15   (MIDI channels 17-32)

This is identical to how MidiPlayerThread routes events when a real secondary
MIDI port is connected.  audio.py sends Port-0 events to outport (BassMidi
port 0) and Port-1 events to outport_sec (BassMidi port 1), exactly like any
other dual-port device.  No ch-offset remapping in audio.py is needed.

Key design decisions
--------------------
* Two BASS_MIDI_StreamCreate calls, each with 16 channels.
* Both streams share one BASS_Init (same audio device / sample rate).
* The same soundfont handle is assigned to both streams.
* BassMidiOutputPort wraps a single stream (identified by port_index 0 or 1).
* open_bassmidi_port(port_index=0|1) opens the requested stream.
* BassMidiDriver.open_stream() initialises both streams together.
* BASS_Init / BASS_Free lifecycle tied to open_stream / close_stream.
"""

import ctypes
import ctypes.util
import json
import os
import sys
import threading
import time
from typing import Optional, List

# ---------------------------------------------------------------------------
# Config path  (same convention as config.py / SETTINGS_PATH)
# ---------------------------------------------------------------------------
from megaoke.core.paths import app_root

_APP_ROOT = app_root()

# Store bassmidi config in the user's home directory (C:/Users/<username>)
# so it survives app reinstalls and is writable regardless of install location.
_CONFIG_PATH = os.path.join(os.path.expanduser("~"), "bassmidi_config.json")

# Ensure the home directory exists (it always should, but be safe)
os.makedirs(os.path.dirname(_CONFIG_PATH), exist_ok=True)

def _default_soundfont() -> str:
    """Pick a sensible default SoundFont for the current platform."""
    bundled = os.path.join(_APP_ROOT, "assets", "sf2", "mega.sf2")
    if os.path.exists(bundled):
        return bundled
    if sys.platform == "win32":
        return "C:/Program Files/MegaOke/assets/sf2/mega.sf2"
    for candidate in (
        "/usr/share/sounds/sf2/default-GM.sf2",
        "/usr/share/sounds/sf2/TimGM6mb.sf2",
        "/usr/share/soundfonts/default.sf2",
        "/usr/share/soundfonts/FluidR3_GM.sf2",
    ):
        if os.path.exists(candidate):
            return candidate
    return ""


# ---------------------------------------------------------------------------
# Default config
# ---------------------------------------------------------------------------
_DEFAULTS: dict = {
    "soundfont":         _default_soundfont(),
    "soundfonts":        [],   # legacy — migrated on load
    "audio_output":      "directsound" if sys.platform == "win32" else "pulseaudio",
    "wasapi_exclusive":  False,
    "audio_device_index": -1,
    "sample_rate":       44100,
    "polyphony":         124,
    "async_mode":        False,
    "buffer_ms":         20 if sys.platform == "win32" else 150,
    "allow_unsafe_buffer": sys.platform == "win32",  # user opt-in to bypass the 150ms safety floor
    "master_volume":     100,
    "sf_load_mode":      0,
    "reverb_enabled":    True,
    "reverb_room":       0.6,
    "reverb_damp":       0.5,
    "reverb_width":      1.0,
    "reverb_level":      0.50,
    "chorus_enabled":    False,
    "chorus_depth":      3.0,    # ms — was 8.0, which caused audible warble
    "chorus_rate":       0.5,    # Hz — stays the same
    "chorus_level":      0.3,
    "bass_gain":         0.0,    # dB, range -15 .. +15
    "mid_gain":          0.0,    # dB, range -15 .. +15  (1 kHz band)
    "treble_gain":       0.0,    # dB, range -15 .. +15
    "balance":           0.0,    # -1.0 (full left) .. 0.0 (centre) .. +1.0 (full right)
    "compressor_enabled": False,
    "comp_gain":         0.0,    # dB make-up gain  0 .. 60
    "comp_attack":       0.01,   # seconds  0.001 .. 0.5
    "comp_release":      0.2,    # seconds  0.0   .. 5.0
    "comp_threshold":    -20.0,  # dBFS  -60 .. 0
    "comp_ratio":        4.0,    # 1 .. 100
    "distortion_enabled": False,
    "dist_gain":         0.0,    # dB  -60 .. 0
    "dist_edge":         0.5,    # 0 .. 1
    "dist_post_eq_cf":   4000.0, # post-EQ centre Hz  100 .. 8000
    "dist_post_eq_bw":   4000.0, # post-EQ bandwidth Hz  100 .. 8000
    "dist_pre_lo_cf":    8000.0, # pre-lowpass Hz  100 .. 8000
    "flanger_enabled":   False,
    "fl_wetdrymix":      50.0,   # %  0 .. 100
    "fl_depth":          100.0,  # %  0 .. 100
    "fl_feedback":       0.0,    # %  -99 .. 99
    "fl_frequency":      0.25,   # Hz  0 .. 10
    "fl_delay":          2.0,    # ms  0 .. 4
    "echo_enabled":      False,
    "echo_wetdrymix":    50.0,   # %  0 .. 100
    "echo_feedback":     25.0,   # %  0 .. 100
    "echo_left_delay":   333.0,  # ms  1 .. 2000
    "echo_right_delay":  333.0,  # ms  1 .. 2000
    "echo_pan_delay":    False,
}

# ---------------------------------------------------------------------------
# BASS / BASSMIDI constants
# ---------------------------------------------------------------------------

BASS_OK              = 0
BASS_ERROR_ALREADY   = 8
BASS_ERROR_NOTAVAIL  = 37

BASS_DEVICE_8BITS    = 0x1
BASS_DEVICE_MONO     = 0x2
BASS_DEVICE_3D       = 0x8
BASS_DEVICE_LATENCY  = 0x100
BASS_DEVICE_SPEAKERS = 0x800
BASS_DEVICE_NOSPEAKER= 0x1000
BASS_DEVICE_FREQ     = 0x4000

BASS_DEFAULT_DEVICE  = -1

BASS_SAMPLE_FLOAT    = 0x100
BASS_MIDI_ASYNC      = 0x400000

# Each BASSMIDI stream carries 16 channels — matching one MIDI port.
BASSMIDI_CHANNELS_PER_STREAM = 16

BASS_ATTRIB_MIDI_CHANS  = 0x12002
BASS_CONFIG_BUFFER      = 0
BASS_CONFIG_UPDATEPERIOD = 1

BASS_ATTRIB_VOL         = 2
BASS_ATTRIB_MIDI_VOL    = 0x1200a
BASS_ATTRIB_MIDI_VOICES = 0x12003

# Soundfont load flags
BASS_MIDI_FONT_MMAP     = 0x20000
BASS_MIDI_FONT_NOFX     = 0x80000

# sf_load_mode UI index -> meaning
#   0 = Dynamic                -> stream from disk, samples loaded on first use
#                                  (lowest RAM, but first hit of each instrument
#                                  can stall the mixer thread on slow disks/CPUs)
#   1 = Referenced Instruments -> Dynamic, plus BASS_MIDI_StreamLoadSamples()
#                                  preloads only the samples the current song's
#                                  events actually touch. Requires an explicit
#                                  call to preload_referenced_samples() once the
#                                  song's initial Program Change/Bank events have
#                                  been sent — see that method's docstring.
#   2 = Entire Soundfont       -> BASS_MIDI_FontLoad(-1, -1) preloads every preset
#                                  into RAM up front — zero runtime disk I/O
#   3 = Memory-Map             -> BASS_MIDI_FONT_MMAP, OS page-caches the file lazily

# MIDI event types (verified against bassmidi.h 2.4)
MIDI_EVENT_NOTE        = 1
MIDI_EVENT_PROGRAM     = 2
MIDI_EVENT_CHANPRES    = 3
MIDI_EVENT_PITCH       = 4
MIDI_EVENT_PITCHRANGE  = 5
MIDI_EVENT_DRUMS       = 6
MIDI_EVENT_FINETUNE    = 7
MIDI_EVENT_COARSETUNE  = 8
MIDI_EVENT_MASTERVOL   = 9
MIDI_EVENT_BANK        = 10
MIDI_EVENT_MODULATION  = 11
MIDI_EVENT_VOLUME      = 12
MIDI_EVENT_PAN         = 13
MIDI_EVENT_EXPRESSION  = 14
MIDI_EVENT_SUSTAIN     = 15
MIDI_EVENT_SOUNDOFF    = 16
MIDI_EVENT_RESET       = 17
MIDI_EVENT_NOTESOFF    = 18
MIDI_EVENT_PORTAMENTO  = 19
MIDI_EVENT_PORTATIME   = 20
MIDI_EVENT_PORTANOTE   = 21
MIDI_EVENT_REVERB      = 23
MIDI_EVENT_CHORUS      = 24
MIDI_EVENT_CUTOFF      = 25
MIDI_EVENT_RESONANCE   = 26
MIDI_EVENT_RELEASE     = 27
MIDI_EVENT_ATTACK      = 28
MIDI_EVENT_DECAY       = 29
MIDI_EVENT_SOFT        = 60
MIDI_EVENT_SYSTEM      = 61
MIDI_EVENT_TEMPO       = 62
MIDI_EVENT_CONTROL     = 64
MIDI_EVENT_BANK_LSB    = 70
MIDI_EVENT_KEYPRES     = 71
MIDI_EVENT_MIXLEVEL    = 0x10000
MIDI_EVENT_DEFDRUMS    = 0x10006

# MIDI_SYSTEM_* sub-values
MIDI_SYSTEM_DEFAULT = 0
MIDI_SYSTEM_GM1     = 1
MIDI_SYSTEM_GM2     = 2
MIDI_SYSTEM_XG      = 3
MIDI_SYSTEM_GS      = 4

# DX8 FX
BASS_FX_DX8_REVERB      = 0x02
BASS_FX_DX8_CHORUS      = 0x03
BASS_FX_DX8_COMPRESSOR  = 0x04
BASS_FX_DX8_DISTORTION  = 0x05
BASS_FX_DX8_ECHO        = 0x06
BASS_FX_DX8_PARAMEQ     = 0x07   # Parametric EQ (3-band: bass, mid, treble)
BASS_FX_DX8_FLANGER     = 0x08

# BASS channel attribute for stereo balance (-1 = full left, 0 = centre, +1 = full right)
BASS_ATTRIB_PAN         = 3

# ---------------------------------------------------------------------------
# ctypes structs
# ---------------------------------------------------------------------------

class BASS_DEVICEINFO(ctypes.Structure):
    _fields_ = [
        ("name",   ctypes.c_char_p),
        ("driver", ctypes.c_char_p),
        ("flags",  ctypes.c_uint),
    ]

BASS_DEVICE_ENABLED      = 0x1
BASS_DEVICE_DEFAULT_FLAG = 0x2


class BASS_DX8_REVERB(ctypes.Structure):
    _fields_ = [
        ("fInGain",          ctypes.c_float),
        ("fReverbMix",       ctypes.c_float),
        ("fReverbTime",      ctypes.c_float),
        ("fHighFreqRTRatio", ctypes.c_float),
    ]


class BASS_DX8_CHORUS(ctypes.Structure):
    _fields_ = [
        ("fWetDryMix", ctypes.c_float),
        ("fDepth",     ctypes.c_float),
        ("fFeedback",  ctypes.c_float),
        ("fFrequency", ctypes.c_float),
        ("lWaveform",  ctypes.c_uint32),
        ("fDelay",     ctypes.c_float),
        ("lPhase",     ctypes.c_uint32),
    ]


class BASS_DX8_PARAMEQ(ctypes.Structure):
    """DX8 Parametric EQ parameters (one band per FX handle)."""
    _fields_ = [
        ("fCenter",    ctypes.c_float),   # Centre frequency in Hz
        ("fBandwidth", ctypes.c_float),   # Bandwidth in semitones (0.5 – 36)
        ("fGain",      ctypes.c_float),   # Gain in dB  (-15 .. +15)
    ]


class BASS_DX8_COMPRESSOR(ctypes.Structure):
    """DX8 Compressor parameters."""
    _fields_ = [
        ("fGain",      ctypes.c_float),   # Output gain (dB)  0 .. 60
        ("fAttack",    ctypes.c_float),   # Attack time (ms)  0.01 .. 500
        ("fRelease",   ctypes.c_float),   # Release time (ms) 50  .. 3000
        ("fThreshold", ctypes.c_float),   # Threshold (dBFS)  -60 .. 0
        ("fRatio",     ctypes.c_float),   # Compression ratio  1  .. 100
        ("fPredelay",  ctypes.c_float),   # Pre-delay (ms)     0  .. 4
    ]


class BASS_DX8_DISTORTION(ctypes.Structure):
    """DX8 Distortion parameters."""
    _fields_ = [
        ("fGain",       ctypes.c_float),  # Output gain (dB)         -60 .. 0
        ("fEdge",       ctypes.c_float),  # Distortion edge            0 .. 1
        ("fPostEQCenterFrequency", ctypes.c_float),  # Post-EQ centre Hz  100..8000
        ("fPostEQBandwidth",       ctypes.c_float),  # Post-EQ bandwidth Hz 100..8000
        ("fPreLowpassCutoff",      ctypes.c_float),  # Pre-lowpass Hz       100..8000
    ]


class BASS_DX8_ECHO(ctypes.Structure):
    """DX8 Echo parameters."""
    _fields_ = [
        ("fWetDryMix",   ctypes.c_float),  # Wet/dry %    0 .. 100
        ("fFeedback",    ctypes.c_float),  # Feedback %   0 .. 100
        ("fLeftDelay",   ctypes.c_float),  # Left delay ms  1 .. 2000
        ("fRightDelay",  ctypes.c_float),  # Right delay ms 1 .. 2000
        ("lPanDelay",    ctypes.c_uint32),   # Pan delay flag (0 or 1)
    ]


class BASS_DX8_FLANGER(ctypes.Structure):
    """DX8 Flanger parameters."""
    _fields_ = [
        ("fWetDryMix", ctypes.c_float),  # Wet/dry %      0 .. 100
        ("fDepth",     ctypes.c_float),  # Depth %        0 .. 100
        ("fFeedback",  ctypes.c_float),  # Feedback %   -99 .. 99
        ("fFrequency", ctypes.c_float),  # LFO rate Hz    0 .. 10
        ("lWaveform",  ctypes.c_uint32),   # 0=triangle, 1=sine
        ("fDelay",     ctypes.c_float),  # Delay ms       0 .. 4
        ("lPhase",     ctypes.c_uint32),   # Phase offset   0-4
    ]


class BASS_MIDI_FONT(ctypes.Structure):
    _fields_ = [
        ("font",   ctypes.c_uint),   # HSOUNDFONT
        ("preset", ctypes.c_int),    # -1 = all presets
        ("bank",   ctypes.c_int),    # 0  = default bank
    ]

# ---------------------------------------------------------------------------
# Library loader
# ---------------------------------------------------------------------------

def _is_64bit() -> bool:
    return sys.maxsize > 2**32


def _find_lib(base_names: List[str]) -> Optional[str]:
    # Priority-ordered search directories:
    # 1. Beside the .exe (_APP_ROOT) — where DLLs ship in production
    # 2. PyInstaller temp extraction dir (_MEIPASS) — for bundled DLLs
    # 3. System PATH via ctypes.util.find_library — fallback for dev machines
    search_dirs = [path for path in (os.environ.get('MEGAOKE_BASS_LIBRARY_DIR'), _APP_ROOT) if path]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and meipass not in search_dirs:
        search_dirs.append(meipass)

    candidates = []
    for name in base_names:
        for d in search_dirs:
            candidates.append(os.path.join(d, name))

    for c in candidates:
        if os.path.exists(c):
            return c
    for name in base_names:
        stem = name.split('.')[0]
        if sys.platform != 'win32' and stem.startswith('lib'):
            stem = stem[3:]
        found = ctypes.util.find_library(stem)
        if found:
            return found  # A loader-resolved soname need not be an absolute path.
    return None


def _load_bass_libs():
    if sys.platform == "win32":
        bass_names     = ["bass.dll",     "BASS.dll"]
        bassmidi_names = ["bassmidi.dll", "BASSMIDI.dll"]
        loader = ctypes.WinDLL
    else:
        bass_names     = ["libbass.so",     "libbass.so.1"]
        bassmidi_names = ["libbassmidi.so", "libbassmidi.so.1"]
        loader = ctypes.CDLL

    bass_path     = _find_lib(bass_names)
    bassmidi_path = _find_lib(bassmidi_names)

    if not bass_path or not bassmidi_path:
        return None, None

    try:
        bass_lib     = loader(bass_path)
        bassmidi_lib = loader(bassmidi_path)
        return bass_lib, bassmidi_lib
    except OSError as e:
        print(f"[BASSMIDI] Failed to load libraries: {e}")
        return None, None


# ---------------------------------------------------------------------------
# BassMidiDriver — dual-stream implementation
# ---------------------------------------------------------------------------

class BassMidiDriver:
    """
    Wraps BASS + BASSMIDI into a dual-stream, thread-safe software synthesizer.

    Stream topology
    ---------------
    _stream[0]  → Port 0 (channels 0-15  / MIDI ch 1-16)
    _stream[1]  → Port 1 (channels 0-15  / MIDI ch 17-32)

    Both streams run on the same audio device and share the same soundfont.
    This mirrors the standard dual-port MIDI model: audio.py treats them
    exactly like two independent real MIDI output ports.
    """

    DEVICE_NAME   = "Soundfont (BASSMIDI)"
    PORT_0_NAME   = "Soundfont (BASSMIDI) Port 0"
    PORT_1_NAME   = "Soundfont (BASSMIDI) Port 1"

    def __init__(self):
        self._lock        = threading.Lock()
        self._bass        = None
        self._bassmidi    = None

        # Two streams: index 0 = port 0, index 1 = port 1
        self._stream: List[int]    = [0, 0]
        self._sfhandle: int        = 0       # single shared soundfont handle
        self._reverb_fx: List[int] = [0, 0]
        self._chorus_fx: List[int] = [0, 0]
        # Two EQ bands × two streams: [bass_port0, bass_port1], [treble_port0, treble_port1]
        self._eq_bass_fx:   List[int] = [0, 0]
        self._eq_mid_fx:    List[int] = [0, 0]
        self._eq_treble_fx: List[int] = [0, 0]
        self._comp_fx:      List[int] = [0, 0]
        self._dist_fx:      List[int] = [0, 0]
        self._echo_fx:      List[int] = [0, 0]
        self._flanger_fx:   List[int] = [0, 0]
        self._initialized : bool   = False
        self._bass_inited : bool   = False

        self._stats_lock          = threading.Lock()
        self.stats_notes_sent     : int = 0
        self.stats_notes_off      : int = 0
        self.stats_events_total   : int = 0
        self.stats_errors         : int = 0

        # Per-channel activity for status LEDs.
        # Channels 0-15 → stream 0; channels 16-31 → stream 1 (local 0-15).
        # Index 32 = overflow bucket (should never fire with dual-stream).
        self._ch_activity: list = [0.0] * 33

        self._load_config()

        bass, bm = _load_bass_libs()
        if bass is None:
            print("[BASSMIDI] DLLs not found — BASSMIDI device unavailable.")
            return

        self._bass     = bass
        self._bassmidi = bm
        self._bind_functions()
        self._initialized = True
        print("[BASSMIDI] Libraries loaded successfully.")

    # ------------------------------------------------------------------
    # Config
    # ------------------------------------------------------------------

    def _load_config(self):
        try:
            with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
                stored = json.load(f)
            self._config = {**_DEFAULTS, **stored}
        except FileNotFoundError:
            self._config = dict(_DEFAULTS)
        except Exception as e:
            print(f"[BASSMIDI] Config load warning ({e}), using defaults.")
            self._config = dict(_DEFAULTS)

        # Migrate legacy "soundfonts" list → "soundfont" string
        if not self._config.get("soundfont") and self._config.get("soundfonts"):
            first = self._config["soundfonts"][0]
            if isinstance(first, dict):
                self._config["soundfont"] = first.get("path", "")
            elif isinstance(first, str):
                self._config["soundfont"] = first
        self._config["soundfonts"] = []

    def save_config(self):
        cfg_to_save = {k: v for k, v in self._config.items() if k != "soundfonts"}
        try:
            with open(_CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump(cfg_to_save, f, indent=2)
        except Exception as e:
            print(f"[BASSMIDI] Could not save config: {e}")

    def get_config(self) -> dict:
        return dict(self._config)

    def set_config(self, key: str, value):
        self._config[key] = value

    # ------------------------------------------------------------------
    # ctypes function binding
    # ------------------------------------------------------------------

    def _bind_functions(self):
        b  = self._bass
        bm = self._bassmidi

        b.BASS_SetConfig.restype  = ctypes.c_bool
        b.BASS_SetConfig.argtypes = [ctypes.c_uint, ctypes.c_uint]

        b.BASS_Init.restype  = ctypes.c_bool
        b.BASS_Init.argtypes = [ctypes.c_int, ctypes.c_uint, ctypes.c_uint,
                                ctypes.c_void_p, ctypes.c_void_p]

        b.BASS_Free.restype  = ctypes.c_bool
        b.BASS_Free.argtypes = []

        b.BASS_ErrorGetCode.restype  = ctypes.c_int
        b.BASS_ErrorGetCode.argtypes = []

        b.BASS_ChannelSetAttribute.restype  = ctypes.c_bool
        b.BASS_ChannelSetAttribute.argtypes = [ctypes.c_uint, ctypes.c_uint,
                                               ctypes.c_float]

        b.BASS_ChannelSetFX.restype  = ctypes.c_uint
        b.BASS_ChannelSetFX.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_int]

        b.BASS_ChannelRemoveFX.restype  = ctypes.c_bool
        b.BASS_ChannelRemoveFX.argtypes = [ctypes.c_uint, ctypes.c_uint]

        b.BASS_FXSetParameters.restype  = ctypes.c_bool
        b.BASS_FXSetParameters.argtypes = [ctypes.c_uint, ctypes.c_void_p]

        b.BASS_ChannelPlay.restype  = ctypes.c_bool
        b.BASS_ChannelPlay.argtypes = [ctypes.c_uint, ctypes.c_bool]

        b.BASS_StreamFree.restype  = ctypes.c_bool
        b.BASS_StreamFree.argtypes = [ctypes.c_uint]

        b.BASS_GetDeviceInfo.restype  = ctypes.c_bool
        b.BASS_GetDeviceInfo.argtypes = [ctypes.c_uint,
                                         ctypes.POINTER(BASS_DEVICEINFO)]

        bm.BASS_MIDI_StreamCreate.restype  = ctypes.c_uint
        bm.BASS_MIDI_StreamCreate.argtypes = [ctypes.c_uint, ctypes.c_uint,
                                              ctypes.c_uint]

        bm.BASS_MIDI_StreamEvent.restype  = ctypes.c_bool
        bm.BASS_MIDI_StreamEvent.argtypes = [ctypes.c_uint, ctypes.c_uint,
                                             ctypes.c_uint, ctypes.c_uint]

        bm.BASS_MIDI_FontInit.restype  = ctypes.c_uint
        bm.BASS_MIDI_FontInit.argtypes = [ctypes.c_char_p, ctypes.c_uint]

        bm.BASS_MIDI_FontFree.restype  = ctypes.c_bool
        bm.BASS_MIDI_FontFree.argtypes = [ctypes.c_uint]

        bm.BASS_MIDI_StreamSetFonts.restype  = ctypes.c_bool
        bm.BASS_MIDI_StreamSetFonts.argtypes = [ctypes.c_uint, ctypes.c_void_p,
                                                ctypes.c_uint]

        bm.BASS_MIDI_StreamEvents.restype  = ctypes.c_uint
        bm.BASS_MIDI_StreamEvents.argtypes = [ctypes.c_uint, ctypes.c_uint,
                                              ctypes.c_void_p, ctypes.c_uint]

        # preset/bank preloader — used by sf_load_mode 1 (referenced-only)
        # and sf_load_mode 2 (entire soundfont) to force sample data into
        # RAM ahead of playback instead of streaming it from disk on first
        # use inside the mixer callback (the cause of low-end stutters).
        bm.BASS_MIDI_FontLoad.restype  = ctypes.c_bool
        bm.BASS_MIDI_FontLoad.argtypes = [ctypes.c_uint, ctypes.c_int,
                                          ctypes.c_int]

        # Preloads exactly the samples a given MIDI *stream* actually
        # references (its own Program Change/Bank events), which the
        # BASSMIDI docs recommend over manually calling FontLoad per preset
        # when preloading for one particular stream. Used by sf_load_mode 1.
        bm.BASS_MIDI_StreamLoadSamples.restype  = ctypes.c_bool
        bm.BASS_MIDI_StreamLoadSamples.argtypes = [ctypes.c_uint]

    # ------------------------------------------------------------------
    # Device enumeration
    # ------------------------------------------------------------------

    def enumerate_devices(self) -> list:
        devices = [{"index": -1, "name": "System Default", "is_default": True}]
        if not self._initialized:
            return devices

        info = BASS_DEVICEINFO()
        for idx in range(1, 65):
            ok = self._bass.BASS_GetDeviceInfo(idx, ctypes.byref(info))
            if not ok:
                break
            if info.flags & BASS_DEVICE_ENABLED:
                name = (info.name.decode("utf-8", errors="replace")
                        if info.name else f"Device {idx}")
                is_default = bool(info.flags & BASS_DEVICE_DEFAULT_FLAG)
                devices.append({"index": idx, "name": name,
                                 "is_default": is_default})
        return devices

    # ------------------------------------------------------------------
    # Internal: create one 16-channel MIDI stream
    # ------------------------------------------------------------------

    def _create_stream_locked(self, freq: int, stream_flags: int,
                               port_index: int) -> int:
        """
        Creates one 16-channel BASSMIDI stream and configures it.
        Returns the stream handle, or 0 on failure.
        Must be called with self._lock held.
        """
        stream = self._bassmidi.BASS_MIDI_StreamCreate(
            BASSMIDI_CHANNELS_PER_STREAM, stream_flags, freq)

        if not stream:
            err = self._bass.BASS_ErrorGetCode()
            print(f"[BASSMIDI] BASS_MIDI_StreamCreate failed for port {port_index} "
                  f"(error {err})")
            return 0

        print(f"[BASSMIDI] Stream {port_index} created "
              f"(handle={stream:#010x}, channels={BASSMIDI_CHANNELS_PER_STREAM})")

        # Polyphony — divide total polyphony evenly between the two streams
        poly = max(16, int(self._config.get("polyphony", 64)) // 2)
        self._bass.BASS_ChannelSetAttribute(
            stream, BASS_ATTRIB_MIDI_VOICES, ctypes.c_float(float(poly)))

        return stream

    # ------------------------------------------------------------------
    # Stream open / close
    # ------------------------------------------------------------------

    def open_stream(self) -> bool:
        """
        Initialize BASS and create both MIDI streams (Port 0 and Port 1).

        Sequence:
            1. BASS_SetConfig
            2. BASS_Init
            3. Create stream 0 (port 0, ch 0-15)
            4. Create stream 1 (port 1, ch 0-15)
            5. Set volume on both streams
            6. Load soundfont → assign to both streams
            7. Apply reverb / chorus FX to both streams
            8. BASS_ChannelPlay on both streams
        """
        if not self._initialized:
            print("[BASSMIDI] open_stream: DLLs not loaded.")
            return False

        with self._lock:
            if self._stream[0] and self._stream[1]:
                return True  # already open

            cfg    = self._config
            freq   = int(cfg.get("sample_rate", 44100))
            dev    = int(cfg.get("audio_device_index", BASS_DEFAULT_DEVICE))
            # NOTE: was `cfg.get("buffer_ms", 10)` here, which disagreed with
            # _DEFAULTS["buffer_ms"] = 150 used everywhere else (incl. the
            # settings UI's _load_values). 10ms is far too tight a buffer for
            # slower 4th-6th gen CPUs — any scheduler hiccup on the mixer
            # thread turns into an audible underrun/freeze. Default to the
            # same 150ms the rest of the app assumes.
            buf_ms = int(cfg.get("buffer_ms", 150))
            allow_unsafe = bool(cfg.get("allow_unsafe_buffer", False))

            if dev == 0:
                dev = BASS_DEFAULT_DEVICE

            # Step 1: Configure buffer
            # Floors were 100ms / 10ms, which is fine on modern CPUs but too
            # thin on 4th-6th gen / 4GB-RAM machines: any scheduler delay on
            # the mixer thread longer than the update period causes an
            # underrun (a click or brief freeze) instead of being silently
            # absorbed by the buffer. Raise the floors so low-end users who
            # haven't touched the buffer_ms slider still get headroom.
            #
            # If the user has explicitly opted in via "allow_unsafe_buffer",
            # skip the 150ms safety floor and allow buffers down to 1ms.
            # This is a deliberate low-latency / high-underrun-risk tradeoff
            # (see BASS_CONFIG_BUFFER docs: buffer length should stay above
            # the device's reported minbuf, or dropouts become likely) —
            # it's the user's call once they've checked the box, not ours.
            if allow_unsafe:
                safe_buf_ms = max(1, buf_ms)
                # UPDATEPERIOD must stay below BUFFER or BASS_SetConfig can
                # reject/clamp it; at very small buffers just mirror the
                # buffer length itself (BASS treats 0 as "no periodic
                # update", so floor at 1ms rather than buf_ms // 8 → 0).
                safe_update_ms = max(1, min(safe_buf_ms, buf_ms // 8 or 1))
                print(f"[BASSMIDI] ⚠ allow_unsafe_buffer is ON — using "
                      f"buffer={safe_buf_ms}ms / update={safe_update_ms}ms. "
                      f"Underruns (clicks/freezes) are likely on slower PCs.")
            else:
                safe_buf_ms    = max(150, buf_ms)
                safe_update_ms = max(20, buf_ms // 8)

            try:
                self._bass.BASS_SetConfig(BASS_CONFIG_BUFFER, safe_buf_ms)
                self._bass.BASS_SetConfig(BASS_CONFIG_UPDATEPERIOD,
                                          safe_update_ms)
            except Exception as e:
                print(f"[BASSMIDI] BASS_SetConfig warning: {e}")

            # Step 2: Init audio device (once for both streams)
            if not self._bass_inited:
                ok = self._bass.BASS_Init(dev, freq, 0, None, None)
                err = self._bass.BASS_ErrorGetCode()

                if not ok:
                    if err == BASS_ERROR_ALREADY:
                        print("[BASSMIDI] BASS already initialised — continuing.")
                    else:
                        print(f"[BASSMIDI] BASS_Init failed "
                              f"(error {err}, dev={dev}, freq={freq} Hz)")
                        return False
                else:
                    self._bass_inited = True
                    print(f"[BASSMIDI] BASS_Init OK (dev={dev}, freq={freq} Hz)")

            # Step 3 & 4: Create both streams
            stream_flags = BASS_SAMPLE_FLOAT
            if cfg.get("async_mode", True):
                stream_flags |= BASS_MIDI_ASYNC

            for port_idx in range(2):
                if self._stream[port_idx]:
                    continue   # this stream already open (partial recovery)
                s = self._create_stream_locked(freq, stream_flags, port_idx)
                if not s:
                    # Clean up any stream that was successfully created
                    self._close_streams_locked()
                    return False
                self._stream[port_idx] = s

            # Step 5: Volume on both streams
            self._apply_volume_locked()

            # Step 6: Soundfont (loads once, assigns to both)
            self._load_soundfont_locked()

            # Step 7: FX on both streams
            self._apply_reverb_locked()
            self._apply_chorus_locked()
            self._apply_eq_locked()
            self._apply_compressor_locked()
            self._apply_distortion_locked()
            self._apply_echo_locked()
            self._apply_flanger_locked()
            self._apply_balance_locked()

            # Step 8: Start playback on both streams
            for port_idx in range(2):
                s = self._stream[port_idx]
                ok = self._bass.BASS_ChannelPlay(s, True)
                if not ok:
                    err = self._bass.BASS_ErrorGetCode()
                    print(f"[BASSMIDI] BASS_ChannelPlay failed for port {port_idx} "
                          f"(error {err})")
                else:
                    print(f"[BASSMIDI] Stream {port_idx} playing — audio active.")

            poly = int(cfg.get("polyphony", 64))
            print(f"[BASSMIDI] Both streams ready "
                  f"(freq={freq} Hz, buf={buf_ms} ms, "
                  f"async={cfg.get('async_mode', True)}, poly={poly})")
            return True

    def _remove_all_fx_locked(self, port_idx: int):
        """
        Call BASS_ChannelRemoveFX for every active FX handle on one stream,
        then zero the tracking slots.  Must be called with self._lock held.
        Freeing the stream via BASS_StreamFree also removes its FX, but we
        call this explicitly in apply_fx() where the stream stays alive.
        """
        s = self._stream[port_idx]
        b = self._bass
        _fx_lists = [
            self._reverb_fx, self._chorus_fx,
            self._eq_bass_fx, self._eq_mid_fx, self._eq_treble_fx,
            self._comp_fx, self._dist_fx, self._echo_fx, self._flanger_fx,
        ]
        for fx_list in _fx_lists:
            hfx = fx_list[port_idx]
            if hfx:
                try:
                    if s:
                        b.BASS_ChannelRemoveFX(s, hfx)
                except Exception:
                    pass
                fx_list[port_idx] = 0

    def _close_streams_locked(self):
        """Free both MIDI streams.  Must be called with self._lock held."""
        for port_idx in range(2):
            if self._stream[port_idx]:
                # FX handles are freed by BASS_StreamFree, but zero our lists.
                self._remove_all_fx_locked(port_idx)
                try:
                    self._bass.BASS_StreamFree(self._stream[port_idx])
                except Exception:
                    pass
                self._stream[port_idx] = 0

    def close_stream(self):
        """Stop and release both BASS streams + soundfont."""
        with self._lock:
            self._close_streams_locked()
            self._free_soundfont_locked()
            if self._bass_inited:
                try:
                    self._bass.BASS_Free()
                except Exception:
                    pass
                self._bass_inited = False
        print("[BASSMIDI] Both streams closed.")

    # ------------------------------------------------------------------
    # MIDI send — port-indexed
    # ------------------------------------------------------------------

    def send_raw(self, status: int, data1: int = 0, data2: int = 0,
                 channel: int = -1, port: int = 0):
        """
        Send a raw MIDI message to the specified BASSMIDI stream (port 0 or 1).

        `channel`  : the 0-based channel index within the stream (0-15).
        `port`     : which stream to target (0 = port 0, 1 = port 1).

        The caller (BassMidiOutputPort) always passes the local channel (0-15)
        because the port selection is already encoded by which output port
        object is being used — there is no ch-offset needed here.

        Supported messages
        ------------------
        Note On / Note Off, Program Change, Control Change (full CC set
        including RPN/NRPN), Channel Pressure, Polyphonic Key Pressure,
        and Pitch Bend.

        RPN / NRPN state machine
        ------------------------
        CC 101/100 select an RPN; CC 99/98 select an NRPN.
        CC 6 (Data Entry MSB) / CC 38 (Data Entry LSB) commit the value.
        CC 96/97 (Data Increment/Decrement) adjust in real time.
        BASSMIDI understands MIDI_EVENT_PITCHRANGE (RPN 0) natively; all
        other RPN/NRPN values are forwarded via MIDI_EVENT_CONTROL.
        """
        stream = self._stream[port] if 0 <= port <= 1 else 0
        if not stream:
            return

        msg_type = status & 0xF0
        channel  = channel if channel >= 0 else (status & 0x0F)

        # LED activity: global index = port * 16 + local_channel
        _act_idx = port * 16 + channel
        if _act_idx > 31:
            _act_idx = 32   # overflow bucket
        with self._stats_lock:
            self._ch_activity[_act_idx] = time.monotonic()

        bm = self._bassmidi
        s  = stream

        # Per-channel RPN/NRPN state — keyed by (port, channel)
        # Each entry: {"rpn_msb", "rpn_lsb", "nrpn_msb", "nrpn_lsb", "is_nrpn"}
        _pn_key = (port, channel)
        if not hasattr(self, "_pn_state"):
            self._pn_state: dict = {}
        pn = self._pn_state.setdefault(_pn_key, {
            "rpn_msb": 0x7F, "rpn_lsb": 0x7F,
            "nrpn_msb": 0x7F, "nrpn_lsb": 0x7F,
            "is_nrpn": False,
            "data_msb": 0,
        })

        try:
            if msg_type == 0x90:        # Note On
                if data2 == 0:
                    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_NOTE,
                                             data1 | (0 << 8))
                    with self._stats_lock:
                        self.stats_notes_off    += 1
                        self.stats_events_total += 1
                else:
                    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_NOTE,
                                             data1 | (data2 << 8))
                    with self._stats_lock:
                        self.stats_notes_sent   += 1
                        self.stats_events_total += 1

            elif msg_type == 0x80:      # Note Off
                bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_NOTE,
                                         data1 | (0 << 8))
                with self._stats_lock:
                    self.stats_notes_off    += 1
                    self.stats_events_total += 1

            elif msg_type == 0xC0:      # Program Change
                bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_PROGRAM, data1)
                with self._stats_lock:
                    self.stats_events_total += 1

            elif msg_type == 0xB0:      # Control Change — full CC map + RPN/NRPN
                cc  = data1
                val = data2

                # --- RPN / NRPN parameter selectors ---
                if cc == 101:   # RPN MSB
                    pn["rpn_msb"] = val
                    pn["is_nrpn"] = False
                elif cc == 100:  # RPN LSB
                    pn["rpn_lsb"] = val
                    pn["is_nrpn"] = False
                elif cc == 99:   # NRPN MSB
                    pn["nrpn_msb"] = val
                    pn["is_nrpn"] = True
                elif cc == 98:   # NRPN LSB
                    pn["nrpn_lsb"] = val
                    pn["is_nrpn"] = True

                # --- Data Entry (commits RPN/NRPN value) ---
                elif cc == 6:    # Data Entry MSB
                    pn["data_msb"] = val
                    if not pn["is_nrpn"]:
                        rpn = (pn["rpn_msb"] << 7) | pn["rpn_lsb"]
                        # RPN 0 = Pitch Bend Sensitivity — natively supported
                        if rpn == 0x0000:
                            # val = semitones; combine with previous LSB (data_lsb)
                            bm.BASS_MIDI_StreamEvent(
                                s, channel, MIDI_EVENT_PITCHRANGE, val)
                        # RPN 1 = Fine Tuning (cents via 14-bit)
                        elif rpn == 0x0001:
                            bm.BASS_MIDI_StreamEvent(
                                s, channel, MIDI_EVENT_FINETUNE,
                                (val << 7) | pn.get("data_lsb", 0))
                        # RPN 2 = Coarse Tuning (semitones)
                        elif rpn == 0x0002:
                            bm.BASS_MIDI_StreamEvent(
                                s, channel, MIDI_EVENT_COARSETUNE, val)
                        else:
                            # Forward unknown RPNs via raw CC (cc=6, value)
                            bm.BASS_MIDI_StreamEvent(
                                s, channel, MIDI_EVENT_CONTROL,
                                6 | (val << 8))
                    else:
                        # NRPN — forward raw; BASSMIDI uses MIDI_EVENT_CONTROL
                        bm.BASS_MIDI_StreamEvent(
                            s, channel, MIDI_EVENT_CONTROL,
                            6 | (val << 8))

                elif cc == 38:   # Data Entry LSB
                    pn["data_lsb"] = val
                    if not pn["is_nrpn"]:
                        rpn = (pn["rpn_msb"] << 7) | pn["rpn_lsb"]
                        if rpn == 0x0001:  # Fine Tuning LSB
                            bm.BASS_MIDI_StreamEvent(
                                s, channel, MIDI_EVENT_FINETUNE,
                                (pn["data_msb"] << 7) | val)
                        else:
                            bm.BASS_MIDI_StreamEvent(
                                s, channel, MIDI_EVENT_CONTROL,
                                38 | (val << 8))
                    else:
                        bm.BASS_MIDI_StreamEvent(
                            s, channel, MIDI_EVENT_CONTROL,
                            38 | (val << 8))

                elif cc == 96:   # Data Increment (RPN)
                    if not pn["is_nrpn"]:
                        rpn = (pn["rpn_msb"] << 7) | pn["rpn_lsb"]
                        if rpn == 0x0000:
                            cur = pn.get("pitch_range", 2)
                            cur = min(127, cur + 1)
                            pn["pitch_range"] = cur
                            bm.BASS_MIDI_StreamEvent(
                                s, channel, MIDI_EVENT_PITCHRANGE, cur)
                    bm.BASS_MIDI_StreamEvent(
                        s, channel, MIDI_EVENT_CONTROL, 96 | (val << 8))

                elif cc == 97:   # Data Decrement (RPN)
                    if not pn["is_nrpn"]:
                        rpn = (pn["rpn_msb"] << 7) | pn["rpn_lsb"]
                        if rpn == 0x0000:
                            cur = pn.get("pitch_range", 2)
                            cur = max(0, cur - 1)
                            pn["pitch_range"] = cur
                            bm.BASS_MIDI_StreamEvent(
                                s, channel, MIDI_EVENT_PITCHRANGE, cur)
                    bm.BASS_MIDI_StreamEvent(
                        s, channel, MIDI_EVENT_CONTROL, 97 | (val << 8))

                # --- Standard Controllers ---
                elif cc == 0:    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_BANK, val)
                elif cc == 1:    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_MODULATION, val)
                elif cc == 2:    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 2  | (val << 8))
                elif cc == 4:    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 4  | (val << 8))
                elif cc == 5:    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_PORTATIME, val)
                elif cc == 7:    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_VOLUME, val)
                elif cc == 8:    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 8  | (val << 8))
                elif cc == 10:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_PAN, val)
                elif cc == 11:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_EXPRESSION, val)
                elif cc == 12:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 12 | (val << 8))
                elif cc == 13:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 13 | (val << 8))
                elif cc == 32:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_BANK_LSB, val)
                elif cc == 64:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_SUSTAIN, val)
                elif cc == 65:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_PORTAMENTO, val)
                elif cc == 66:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 66 | (val << 8))
                elif cc == 67:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_SOFT, val)
                elif cc == 68:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 68 | (val << 8))
                elif cc == 69:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 69 | (val << 8))
                elif cc == 71:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_RESONANCE, val)
                elif cc == 72:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_RELEASE, val)
                elif cc == 73:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_ATTACK, val)
                elif cc == 74:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CUTOFF, val)
                elif cc == 75:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_DECAY, val)
                elif cc == 76:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 76 | (val << 8))
                elif cc == 77:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 77 | (val << 8))
                elif cc == 78:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 78 | (val << 8))
                elif cc == 84:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_PORTANOTE, val)
                elif cc == 91:
                    # Reverb Send (CC91) — gate against the "Reverb"
                    # setting instead of forwarding it unconditionally.
                    # If reverb is disabled, block the song's own reverb
                    # commands (force send level to 0). If enabled, allow
                    # them through but scale by reverb_level so the Level
                    # slider still acts as an overall amount control
                    # rather than being all-or-nothing.
                    if bool(self._config.get("reverb_enabled", True)):
                        _lvl = max(0.0, min(1.0,
                                   float(self._config.get("reverb_level", 0.35))))
                        _eff = max(0, min(127, int(round(val * _lvl))))
                    else:
                        _eff = 0
                    bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_REVERB, _eff)
                elif cc == 92:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 92 | (val << 8))
                elif cc == 93:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CHORUS, val)
                elif cc == 94:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 94 | (val << 8))
                elif cc == 95:   bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 95 | (val << 8))
                elif cc == 120:  bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_SOUNDOFF, 0)
                elif cc == 121:  bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_RESET, 0)
                elif cc == 123:  bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_NOTESOFF, 0)
                elif cc == 124:  bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 124 | (val << 8))
                elif cc == 125:  bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 125 | (val << 8))
                elif cc == 126:  bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 126 | (val << 8))
                elif cc == 127:  bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL, 127 | (val << 8))
                else:            bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CONTROL,
                                                           cc | (val << 8))
                with self._stats_lock:
                    self.stats_events_total += 1

            elif msg_type == 0xA0:      # Polyphonic Key Pressure
                bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_KEYPRES,
                                         data1 | (data2 << 8))
                with self._stats_lock:
                    self.stats_events_total += 1

            elif msg_type == 0xD0:      # Channel Pressure
                bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_CHANPRES, data1)
                with self._stats_lock:
                    self.stats_events_total += 1

            elif msg_type == 0xE0:      # Pitch Bend
                # data1 = LSB (7-bit), data2 = MSB (7-bit)
                # 14-bit value: 0x0000=max down, 0x2000=centre, 0x3FFF=max up
                # BASSMIDI MIDI_EVENT_PITCH expects the same 14-bit range.
                bend = ((data2 & 0x7F) << 7) | (data1 & 0x7F)
                bm.BASS_MIDI_StreamEvent(s, channel, MIDI_EVENT_PITCH, bend)
                with self._stats_lock:
                    self.stats_events_total += 1

        except Exception as e:
            with self._stats_lock:
                self.stats_errors += 1
            print(f"[BASSMIDI] send_raw error (port {port}): {e}")

    def send_sysex(self, data: bytes, port: int = 0):
        """
        Send a SysEx message to the specified stream.
        GM/GS/XG reset events are mapped to MIDI_EVENT_SYSTEM so BASSMIDI
        activates the correct mode.  All other SysEx is forwarded raw.
        """
        stream = self._stream[port] if 0 <= port <= 1 else 0
        if not stream or not data:
            return
        bm = self._bassmidi
        s  = stream

        try:
            # GM1 Reset
            if data[:6] == b'\xF0\x7E\x7F\x09\x01\xF7':
                bm.BASS_MIDI_StreamEvent(s, 0, MIDI_EVENT_SYSTEM, MIDI_SYSTEM_GM1)
                print(f"[BASSMIDI] GM1 reset applied (port {port}).")
                return

            # GM2 Reset
            if data[:6] == b'\xF0\x7E\x7F\x09\x03\xF7':
                bm.BASS_MIDI_StreamEvent(s, 0, MIDI_EVENT_SYSTEM, MIDI_SYSTEM_GM2)
                print(f"[BASSMIDI] GM2 reset applied (port {port}).")
                return

            # GS Reset
            if (len(data) >= 11
                    and data[0] == 0xF0
                    and data[1] == 0x41
                    and data[3] == 0x42
                    and data[4] == 0x12
                    and data[5] == 0x40
                    and data[6] == 0x00
                    and data[7] == 0x7F):
                bm.BASS_MIDI_StreamEvent(s, 0, MIDI_EVENT_SYSTEM, MIDI_SYSTEM_GS)
                print(f"[BASSMIDI] GS reset applied (port {port}).")
                return

            # XG Reset
            if (len(data) >= 9
                    and data[0] == 0xF0
                    and data[1] == 0x43
                    and data[3] == 0x4C
                    and data[4] == 0x00
                    and data[5] == 0x00
                    and data[6] == 0x7E):
                bm.BASS_MIDI_StreamEvent(s, 0, MIDI_EVENT_SYSTEM, MIDI_SYSTEM_XG)
                print(f"[BASSMIDI] XG reset applied (port {port}).")
                return

            # Forward raw SysEx
            raw = (ctypes.c_ubyte * len(data))(*data)
            bm.BASS_MIDI_StreamEvents(s, 0x10000,
                                      ctypes.cast(raw, ctypes.c_void_p),
                                      len(data))

        except Exception as e:
            with self._stats_lock:
                self.stats_errors += 1
            print(f"[BASSMIDI] send_sysex error (port {port}): {e}")

    def reset_stream(self, port: int = -1):
        """
        Send All Notes Off + Reset Controllers + centre pitch.
        port=-1 resets both streams.
        """
        ports = [0, 1] if port == -1 else [port]
        bm = self._bassmidi
        with self._lock:
            for p in ports:
                s = self._stream[p]
                if not s:
                    continue
                for ch in range(BASSMIDI_CHANNELS_PER_STREAM):
                    bm.BASS_MIDI_StreamEvent(s, ch, MIDI_EVENT_NOTESOFF, 0)
                    bm.BASS_MIDI_StreamEvent(s, ch, MIDI_EVENT_SOUNDOFF,  0)
                    bm.BASS_MIDI_StreamEvent(s, ch, MIDI_EVENT_RESET,     0)
                    bm.BASS_MIDI_StreamEvent(s, ch, MIDI_EVENT_PITCH, 8192)
        print(f"[BASSMIDI] Stream(s) reset (ports={ports}).")

    # ------------------------------------------------------------------
    # Soundfont management (shared handle for both streams)
    # ------------------------------------------------------------------

    def _load_soundfont_locked(self):
        """
        Load the configured soundfont and assign it to BOTH streams.
        Must be called with self._lock held AND after streams are created.
        """
        self._free_soundfont_locked()

        sf_path = self._config.get("soundfont", "").strip()
        if not sf_path or not os.path.exists(sf_path):
            if not sf_path:
                print("[BASSMIDI] No soundfont configured — checking defaults.")
            else:
                print(f"[BASSMIDI] Soundfont file not found: {sf_path}")
            fallback = _default_soundfont()
            if fallback and os.path.exists(fallback) and fallback != sf_path:
                print(f"[BASSMIDI] Using fallback soundfont: {fallback}")
                sf_path = fallback
            else:
                if not sf_path:
                    print("[BASSMIDI] No soundfont available — streams will be silent.")
                return

        load_mode = int(self._config.get("sf_load_mode", 0))
        # Only Memory-Map has a real BASS_MIDI_FontInit flag; the other
        # three modes differ in whether we eagerly preload with
        # BASS_MIDI_FontLoad afterwards (see below).
        _MODE_FLAGS = {0: 0, 1: 0, 2: 0, 3: BASS_MIDI_FONT_MMAP}
        font_flags = _MODE_FLAGS.get(load_mode, 0)

        hfont = self._bassmidi.BASS_MIDI_FontInit(
            sf_path.encode("utf-8"), font_flags)

        if not hfont:
            err = self._bass.BASS_ErrorGetCode()
            print(f"[BASSMIDI] FontInit failed for '{sf_path}' (error {err})")
            return

        self._sfhandle = hfont
        print(f"[BASSMIDI] Soundfont loaded: {os.path.basename(sf_path)}")

        font_entry        = BASS_MIDI_FONT()
        font_entry.font   = hfont
        font_entry.preset = -1   # all presets
        font_entry.bank   = 0    # default bank

        arr_type = BASS_MIDI_FONT * 1
        arr = arr_type(font_entry)

        for port_idx in range(2):
            s = self._stream[port_idx]
            if not s:
                continue
            ok = self._bassmidi.BASS_MIDI_StreamSetFonts(s, arr, 1)
            if not ok:
                err = self._bass.BASS_ErrorGetCode()
                print(f"[BASSMIDI] StreamSetFonts failed for port {port_idx} "
                      f"(error {err})")
            else:
                print(f"[BASSMIDI] Soundfont assigned to stream {port_idx}.")

        # ---- Preload sample data so playback never blocks on disk I/O ----
        # BASS_MIDI_FontInit alone never loads sample data — it opens the
        # file and BASSMIDI streams samples in lazily on first use, from
        # *inside the mixer callback*. On a slow disk / low-end CPU that
        # first-use read is exactly what causes the tiny stutters.
        #
        # Mode 2 ("Entire Soundfont") preloads everything right here, since
        # it doesn't depend on which song is about to play.
        #
        # Mode 1 ("Referenced Instruments only") is intentionally NOT
        # handled here. At this point in open_stream() no song has sent any
        # Program Change / Bank events to the stream yet — these streams
        # are created with BASS_MIDI_StreamCreate (real-time event streams,
        # not file streams), so there's nothing "referenced" to preload
        # until a song actually starts feeding it events. Call
        # preload_referenced_samples() instead, once per song, right after
        # sending that song's initial PC/Bank events but before the first
        # Note On — see that method's docstring.
        if load_mode == 2:
            # preset = -1, bank = -1 -> load every preset in the soundfont.
            ok = self._bassmidi.BASS_MIDI_FontLoad(hfont, -1, -1)
            if not ok:
                err = self._bass.BASS_ErrorGetCode()
                print(f"[BASSMIDI] FontLoad (entire soundfont) failed "
                      f"(error {err}) — falling back to on-demand streaming.")
            else:
                print("[BASSMIDI] Entire soundfont preloaded into RAM.")

    def _free_soundfont_locked(self):
        if self._sfhandle:
            try:
                self._bassmidi.BASS_MIDI_FontFree(self._sfhandle)
            except Exception:
                pass
            self._sfhandle = 0

    def reload_soundfont(self):
        with self._lock:
            if self._stream[0] or self._stream[1]:
                self._load_soundfont_locked()

    def preload_referenced_samples(self):
        """
        sf_load_mode == 1 ("Referenced Instruments only") support.

        Wraps BASS_MIDI_StreamLoadSamples, which the BASSMIDI docs
        recommend over manually preloading individual presets with
        FontLoad: it inspects a *stream* and preloads only the samples
        that stream's own events actually reference, which is both
        simpler and more precise than us tracking presets ourselves.

        Because our streams are real-time BASS_MIDI_StreamCreate streams
        (not file streams), a stream only "knows" what it references once
        events have actually been sent to it — there's no file to pre-scan.
        Call this once per song, right after sending that song's initial
        Program Change / Bank Select events to both ports, but *before*
        the first Note On — e.g. immediately after your MIDI loader does
        its initial "set up all channel patches" pass at song start.

        Do NOT call this while notes are actively sounding: the docs warn
        that preloading a soundfont while it's rendering can itself delay
        rendering, so this is meant for the brief silent window between
        "patches assigned" and "playback begins," not mid-song.

        No-ops safely if sf_load_mode isn't 1, or if streams aren't open.
        """
        if int(self._config.get("sf_load_mode", 0)) != 1:
            return
        with self._lock:
            for port_idx in range(2):
                s = self._stream[port_idx]
                if not s:
                    continue
                ok = self._bassmidi.BASS_MIDI_StreamLoadSamples(s)
                if not ok:
                    err = self._bass.BASS_ErrorGetCode()
                    print(f"[BASSMIDI] StreamLoadSamples failed for port "
                          f"{port_idx} (error {err}).")
                else:
                    print(f"[BASSMIDI] Referenced samples preloaded for "
                          f"port {port_idx}.")

    # ------------------------------------------------------------------
    # Volume, Reverb, Chorus (applied to both streams)
    # ------------------------------------------------------------------

    def _apply_volume_locked(self):
        vol = float(self._config.get("master_volume", 100)) / 100.0
        for port_idx in range(2):
            s = self._stream[port_idx]
            if s:
                self._bass.BASS_ChannelSetAttribute(
                    s, BASS_ATTRIB_MIDI_VOL, ctypes.c_float(vol))

    def set_master_volume(self, volume_0_200: float):
        self._config["master_volume"] = max(0.0, min(200.0, volume_0_200))
        with self._lock:
            self._apply_volume_locked()

    def _apply_reverb_locked(self):
        """
        BASSMIDI-native reverb (per-channel send level) — NOT the old DX8
        BASS_ChannelSetFX post-effect. That implementation fed the reverb
        stage a hardcoded 0 dB input gain regardless of the Level slider,
        which caused loud/crackly clipping output; it's been replaced
        entirely rather than patched again.

        Instead this drives BASSMIDI's own built-in reverb per MIDI
        channel via MIDI_EVENT_REVERB — the same mechanism as MIDI CC91
        ("Effect 1 Depth / Reverb Send"). This is also what "enabling
        Reverb" now actually gates for a loaded song:

          * reverb_enabled == False -> every channel's reverb send is
            forced to 0 here, AND any CC91 reverb command *in the MIDI
            file itself* is blocked/ignored while streaming (see the
            CC91 handler in send_event()) — the song cannot turn reverb
            back on behind the user's back.
          * reverb_enabled == True  -> channels start at a baseline
            send level derived from reverb_level (0.0-1.0 -> 0-127),
            and any CC91 the song sends is allowed through, scaled by
            reverb_level so the Level slider still acts as an overall
            amount control instead of being all-or-nothing.

        reverb_room / reverb_damp / reverb_width stay in the config for
        backwards compatibility with old settings files, but BASSMIDI's
        built-in reverb doesn't expose those parameters — only send
        level is controllable per MIDI_EVENT_REVERB, so they're unused.
        """
        cfg = self._config
        enabled    = bool(cfg.get("reverb_enabled", True))
        level_frac = max(0.0, min(1.0, float(cfg.get("reverb_level", 0.35))))
        baseline   = int(round(level_frac * 127)) if enabled else 0

        bm = self._bassmidi
        if bm is None:
            return
        try:
            for port_idx in range(2):
                s = self._stream[port_idx]
                if not s:
                    continue
                for ch in range(BASSMIDI_CHANNELS_PER_STREAM):
                    bm.BASS_MIDI_StreamEvent(s, ch, MIDI_EVENT_REVERB, baseline)
        except Exception as e:
            print(f"[BASSMIDI] Reverb apply error: {e}")

    def _apply_chorus_locked(self):
        cfg = self._config
        if not cfg.get("chorus_enabled", True):
            return
        try:
            # fWetDryMix: 0–100. Keep it modest so the dry signal stays present.
            # chorus_level 0.0–1.0 maps to 10–50 % wet (was 0–100 % — killed the dry signal).
            wet   = max(0.0, min(50.0, 10.0 + cfg.get("chorus_level", 0.3) * 40.0))

            # fDepth: pitch-modulation depth in ms.
            # Cap at 8 ms — values above that cause obvious warble/vibrato.
            # UI range 0–25 ms is preserved but clamped here for safety.
            depth = max(0.0, min(8.0, cfg.get("chorus_depth", 3.0)))

            # fFrequency: LFO rate in Hz.
            # Keep it slow (≤ 1.5 Hz). The UI allows up to 5 Hz which sounds like vibrato.
            freq  = max(0.1, min(1.5, cfg.get("chorus_rate", 0.5)))

            params = BASS_DX8_CHORUS(
                fWetDryMix = ctypes.c_float(wet),
                fDepth     = ctypes.c_float(depth),
                fFeedback  = ctypes.c_float(0.0),    # was 25.0 → metallic ringing
                fFrequency = ctypes.c_float(freq),
                lWaveform  = 1,                       # sine
                fDelay     = ctypes.c_float(5.0),     # was 16.0 ms → flanging comb effect
                lPhase     = 0,                       # was PHASE_180 → extra weirdness
            )
            for port_idx in range(2):
                s = self._stream[port_idx]
                if not s:
                    continue
                if not self._chorus_fx[port_idx]:
                    self._chorus_fx[port_idx] = self._bass.BASS_ChannelSetFX(
                        s, BASS_FX_DX8_CHORUS, 0)
                if self._chorus_fx[port_idx]:
                    self._bass.BASS_FXSetParameters(
                        self._chorus_fx[port_idx], ctypes.byref(params))
        except Exception as e:
            print(f"[BASSMIDI] Chorus apply error: {e}")

    def _apply_eq_locked(self):
        """
        Apply a 3-band EQ (bass shelf + mid peak + treble shelf) to both streams
        using BASS's built-in DX8 Parametric EQ effect.

          • Bass   — centre  80 Hz,   bandwidth 18 semitones
          • Mid    — centre   1 kHz,  bandwidth 12 semitones
          • Treble — centre  10 kHz,  bandwidth 18 semitones
        """
        cfg         = self._config
        bass_gain   = max(-15.0, min(15.0, float(cfg.get("bass_gain",   0.0))))
        mid_gain    = max(-15.0, min(15.0, float(cfg.get("mid_gain",    0.0))))
        treble_gain = max(-15.0, min(15.0, float(cfg.get("treble_gain", 0.0))))

        bass_params = BASS_DX8_PARAMEQ(
            fCenter=ctypes.c_float(80.0), fBandwidth=ctypes.c_float(18.0),
            fGain=ctypes.c_float(bass_gain))
        mid_params = BASS_DX8_PARAMEQ(
            fCenter=ctypes.c_float(1000.0), fBandwidth=ctypes.c_float(12.0),
            fGain=ctypes.c_float(mid_gain))
        treble_params = BASS_DX8_PARAMEQ(
            fCenter=ctypes.c_float(10000.0), fBandwidth=ctypes.c_float(18.0),
            fGain=ctypes.c_float(treble_gain))

        try:
            for port_idx in range(2):
                s = self._stream[port_idx]
                if not s:
                    continue
                if not self._eq_bass_fx[port_idx]:
                    self._eq_bass_fx[port_idx] = self._bass.BASS_ChannelSetFX(
                        s, BASS_FX_DX8_PARAMEQ, 1)
                if self._eq_bass_fx[port_idx]:
                    self._bass.BASS_FXSetParameters(
                        self._eq_bass_fx[port_idx], ctypes.byref(bass_params))

                if not self._eq_mid_fx[port_idx]:
                    self._eq_mid_fx[port_idx] = self._bass.BASS_ChannelSetFX(
                        s, BASS_FX_DX8_PARAMEQ, 2)
                if self._eq_mid_fx[port_idx]:
                    self._bass.BASS_FXSetParameters(
                        self._eq_mid_fx[port_idx], ctypes.byref(mid_params))

                if not self._eq_treble_fx[port_idx]:
                    self._eq_treble_fx[port_idx] = self._bass.BASS_ChannelSetFX(
                        s, BASS_FX_DX8_PARAMEQ, 3)
                if self._eq_treble_fx[port_idx]:
                    self._bass.BASS_FXSetParameters(
                        self._eq_treble_fx[port_idx], ctypes.byref(treble_params))
        except Exception as e:
            print(f"[BASSMIDI] EQ apply error: {e}")

    def set_eq(self, bass_gain: float = 0.0, mid_gain: float = 0.0,
               treble_gain: float = 0.0):
        """
        Adjust bass, mid, and treble gain on the fly (no stream restart required).
        Values are in dB, clamped to [-15, +15].
        """
        self._config["bass_gain"]   = max(-15.0, min(15.0, bass_gain))
        self._config["mid_gain"]    = max(-15.0, min(15.0, mid_gain))
        self._config["treble_gain"] = max(-15.0, min(15.0, treble_gain))
        with self._lock:
            self._apply_eq_locked()

    # ------------------------------------------------------------------
    # Balance
    # ------------------------------------------------------------------

    def _apply_balance_locked(self):
        """Set stereo pan on both streams. -1 = full left, 0 = centre, +1 = full right."""
        pan = float(self._config.get("balance", 0.0))
        pan = max(-1.0, min(1.0, pan))
        for port_idx in range(2):
            s = self._stream[port_idx]
            if s:
                self._bass.BASS_ChannelSetAttribute(
                    s, BASS_ATTRIB_PAN, ctypes.c_float(pan))

    def set_balance(self, balance: float):
        """Set stereo balance live. -1.0 = full left, 0 = centre, +1.0 = full right."""
        self._config["balance"] = max(-1.0, min(1.0, balance))
        with self._lock:
            self._apply_balance_locked()

    # ------------------------------------------------------------------
    # Compressor
    # ------------------------------------------------------------------

    def _apply_compressor_locked(self):
        cfg = self._config
        if not cfg.get("compressor_enabled", False):
            return
        try:
            params = BASS_DX8_COMPRESSOR(
                fGain      = ctypes.c_float(max(0.0,    min(60.0,   float(cfg.get("comp_gain",      0.0))))),
                fAttack    = ctypes.c_float(max(0.01,   min(500.0,  float(cfg.get("comp_attack",    0.01)) * 1000))),
                fRelease   = ctypes.c_float(max(50.0,   min(3000.0, float(cfg.get("comp_release",   0.2))  * 1000))),
                fThreshold = ctypes.c_float(max(-60.0,  min(0.0,    float(cfg.get("comp_threshold", -20.0))))),
                fRatio     = ctypes.c_float(max(1.0,    min(100.0,  float(cfg.get("comp_ratio",     4.0))))),
                fPredelay  = ctypes.c_float(0.0),
            )
            for port_idx in range(2):
                s = self._stream[port_idx]
                if not s:
                    continue
                if not self._comp_fx[port_idx]:
                    self._comp_fx[port_idx] = self._bass.BASS_ChannelSetFX(
                        s, BASS_FX_DX8_COMPRESSOR, 10)
                if self._comp_fx[port_idx]:
                    self._bass.BASS_FXSetParameters(
                        self._comp_fx[port_idx], ctypes.byref(params))
        except Exception as e:
            print(f"[BASSMIDI] Compressor apply error: {e}")

    # ------------------------------------------------------------------
    # Distortion
    # ------------------------------------------------------------------

    def _apply_distortion_locked(self):
        cfg = self._config
        if not cfg.get("distortion_enabled", False):
            return
        try:
            params = BASS_DX8_DISTORTION(
                fGain                  = ctypes.c_float(max(-60.0, min(0.0,    float(cfg.get("dist_gain",       0.0))))),
                fEdge                  = ctypes.c_float(max(0.0,   min(1.0,    float(cfg.get("dist_edge",       0.5))))),
                fPostEQCenterFrequency = ctypes.c_float(max(100.0, min(8000.0, float(cfg.get("dist_post_eq_cf", 4000.0))))),
                fPostEQBandwidth       = ctypes.c_float(max(100.0, min(8000.0, float(cfg.get("dist_post_eq_bw", 4000.0))))),
                fPreLowpassCutoff      = ctypes.c_float(max(100.0, min(8000.0, float(cfg.get("dist_pre_lo_cf",  8000.0))))),
            )
            for port_idx in range(2):
                s = self._stream[port_idx]
                if not s:
                    continue
                if not self._dist_fx[port_idx]:
                    self._dist_fx[port_idx] = self._bass.BASS_ChannelSetFX(
                        s, BASS_FX_DX8_DISTORTION, 11)
                if self._dist_fx[port_idx]:
                    self._bass.BASS_FXSetParameters(
                        self._dist_fx[port_idx], ctypes.byref(params))
        except Exception as e:
            print(f"[BASSMIDI] Distortion apply error: {e}")

    # ------------------------------------------------------------------
    # Echo
    # ------------------------------------------------------------------

    def _apply_echo_locked(self):
        cfg = self._config
        if not cfg.get("echo_enabled", False):
            return
        try:
            params = BASS_DX8_ECHO(
                fWetDryMix  = ctypes.c_float(max(0.0, min(100.0, float(cfg.get("echo_wetdrymix",  50.0))))),
                fFeedback   = ctypes.c_float(max(0.0, min(100.0, float(cfg.get("echo_feedback",   25.0))))),
                fLeftDelay  = ctypes.c_float(max(1.0, min(2000.0, float(cfg.get("echo_left_delay", 333.0))))),
                fRightDelay = ctypes.c_float(max(1.0, min(2000.0, float(cfg.get("echo_right_delay", 333.0))))),
                lPanDelay   = ctypes.c_uint32(1 if cfg.get("echo_pan_delay", False) else 0),
            )
            for port_idx in range(2):
                s = self._stream[port_idx]
                if not s:
                    continue
                if not self._echo_fx[port_idx]:
                    self._echo_fx[port_idx] = self._bass.BASS_ChannelSetFX(
                        s, BASS_FX_DX8_ECHO, 12)
                if self._echo_fx[port_idx]:
                    self._bass.BASS_FXSetParameters(
                        self._echo_fx[port_idx], ctypes.byref(params))
        except Exception as e:
            print(f"[BASSMIDI] Echo apply error: {e}")

    # ------------------------------------------------------------------
    # Flanger
    # ------------------------------------------------------------------

    def _apply_flanger_locked(self):
        cfg = self._config
        if not cfg.get("flanger_enabled", False):
            return
        try:
            params = BASS_DX8_FLANGER(
                fWetDryMix = ctypes.c_float(max(0.0,   min(100.0, float(cfg.get("fl_wetdrymix", 50.0))))),
                fDepth     = ctypes.c_float(max(0.0,   min(100.0, float(cfg.get("fl_depth",     100.0))))),
                fFeedback  = ctypes.c_float(max(-99.0, min(99.0,  float(cfg.get("fl_feedback",  0.0))))),
                fFrequency = ctypes.c_float(max(0.0,   min(10.0,  float(cfg.get("fl_frequency", 0.25))))),
                lWaveform  = ctypes.c_uint32(1),   # sine
                fDelay     = ctypes.c_float(max(0.0,   min(4.0,   float(cfg.get("fl_delay",     2.0))))),
                lPhase     = ctypes.c_uint32(0),
            )
            for port_idx in range(2):
                s = self._stream[port_idx]
                if not s:
                    continue
                if not self._flanger_fx[port_idx]:
                    self._flanger_fx[port_idx] = self._bass.BASS_ChannelSetFX(
                        s, BASS_FX_DX8_FLANGER, 13)
                if self._flanger_fx[port_idx]:
                    self._bass.BASS_FXSetParameters(
                        self._flanger_fx[port_idx], ctypes.byref(params))
        except Exception as e:
            print(f"[BASSMIDI] Flanger apply error: {e}")

    def apply_fx(self):
        """
        Re-apply all FX settings to the live streams without restarting them.

        For each effect:
          1. Call BASS_ChannelRemoveFX on any existing handle so the old slot
             is actually freed inside BASS (not just forgotten in Python).
          2. Let each _apply_*_locked() create a fresh handle via BASS_ChannelSetFX.

        Without step 1, every Apply press stacks a new FX instance on top of
        the previous one, causing reverb/chorus/EQ etc. to layer indefinitely.
        """
        with self._lock:
            for port_idx in range(2):
                self._remove_all_fx_locked(port_idx)
            self._apply_reverb_locked()
            self._apply_chorus_locked()
            self._apply_eq_locked()
            self._apply_compressor_locked()
            self._apply_distortion_locked()
            self._apply_echo_locked()
            self._apply_flanger_locked()
            self._apply_balance_locked()

    # ------------------------------------------------------------------
    # Utility / stats
    # ------------------------------------------------------------------

    def is_available(self) -> bool:
        return self._initialized

    def is_open(self) -> bool:
        return bool(self._stream[0]) and bool(self._stream[1])

    def get_stats(self) -> dict:
        with self._stats_lock:
            return {
                "notes_on":     self.stats_notes_sent,
                "notes_off":    self.stats_notes_off,
                "events_total": self.stats_events_total,
                "errors":       self.stats_errors,
            }

    def reset_stats(self):
        with self._stats_lock:
            self.stats_notes_sent   = 0
            self.stats_notes_off    = 0
            self.stats_events_total = 0
            self.stats_errors       = 0
            self._ch_activity       = [0.0] * 33

    def get_channel_activity(self) -> list:
        """
        Index 0-15  = port 0 channels
        Index 16-31 = port 1 channels
        Index 32    = overflow (should never light with dual-stream)
        """
        with self._stats_lock:
            return list(self._ch_activity)

    # Back-compat shim
    def reload_soundfonts_from_config(self):
        self.reload_soundfont()


# ---------------------------------------------------------------------------
# mido-compatible output port — one per BASSMIDI port/stream
# ---------------------------------------------------------------------------

class BassMidiOutputPort:
    """
    Drop-in replacement for a mido output port targeting one BASSMIDI stream.

    port_index=0  → Stream 0 (MIDI port 0, ch 0-15)
    port_index=1  → Stream 1 (MIDI port 1, ch 0-15)

    Satisfies the interface expected by MidiPlayerThread:
        .send(msg)   — mido Message
        .close()
        .closed      — bool property
        .reset()
    """

    def __init__(self, driver: BassMidiDriver, port_index: int = 0):
        self._driver     = driver
        self._port_index = port_index
        self._closed     = False

        if not driver.is_open():
            ok = driver.open_stream()
            if not ok:
                raise RuntimeError(
                    "[BASSMIDI] Could not open streams. "
                    "Check that BASS.dll / BASSMIDI.dll are in the app folder "
                    "and that a valid soundfont is configured.")

        # Verify the requested stream is actually open
        if not driver._stream[port_index]:
            raise RuntimeError(
                f"[BASSMIDI] Stream {port_index} is not open.")

    # ---- mido interface --------------------------------------------------

    def send(self, msg):
        """Accept a mido Message and forward raw bytes to the correct stream."""
        if self._closed:
            return
        t  = msg.type
        ch = getattr(msg, "channel", 0)
        p  = self._port_index

        if t == "note_on":
            self._driver.send_raw(0x90 | (ch & 0x0F), msg.note, msg.velocity,
                                   channel=ch, port=p)
        elif t == "note_off":
            self._driver.send_raw(0x80 | (ch & 0x0F), msg.note, 0,
                                   channel=ch, port=p)
        elif t == "control_change":
            self._driver.send_raw(0xB0 | (ch & 0x0F), msg.control, msg.value,
                                   channel=ch, port=p)
        elif t == "program_change":
            self._driver.send_raw(0xC0 | (ch & 0x0F), msg.program, 0,
                                   channel=ch, port=p)
        elif t == "pitchwheel":
            raw = msg.pitch + 8192
            self._driver.send_raw(0xE0 | (ch & 0x0F), raw & 0x7F, (raw >> 7) & 0x7F,
                                   channel=ch, port=p)
        elif t == "polytouch":
            self._driver.send_raw(0xA0 | (ch & 0x0F), msg.note, msg.value,
                                   channel=ch, port=p)
        elif t == "aftertouch":
            self._driver.send_raw(0xD0 | (ch & 0x0F), msg.value, 0,
                                   channel=ch, port=p)
        elif t == "sysex":
            data = bytes([0xF0] + list(msg.data) + [0xF7])
            self._driver.send_sysex(data, port=p)
        # realtime / meta — not forwarded

    def close(self):
        if not self._closed:
            self._closed = True
            self._driver.reset_stream(port=self._port_index)

    def reset(self):
        self._driver.reset_stream(port=self._port_index)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def name(self) -> str:
        return (BassMidiDriver.PORT_0_NAME if self._port_index == 0
                else BassMidiDriver.PORT_1_NAME)

    def __enter__(self):  return self
    def __exit__(self, *_): self.close()


# ---------------------------------------------------------------------------
# Module-level singleton driver
# ---------------------------------------------------------------------------

bassmidi_driver = BassMidiDriver()


def get_bassmidi_output_names() -> List[str]:
    """
    Returns the two BASSMIDI port names if DLLs are present, else [].
    Called from audio.get_output_names() so the devices appear in the combo.
    """
    if bassmidi_driver.is_available():
        return [BassMidiDriver.PORT_0_NAME, BassMidiDriver.PORT_1_NAME]
    return []


# ---------------------------------------------------------------------------
# Integration helpers for ui_dialogs.py / audio.py
# ---------------------------------------------------------------------------

def inject_bassmidi_into_device_list(names: list) -> list:
    """
    Called from audio.get_output_names() to append BASSMIDI virtual ports.
    Appends PORT_0_NAME and PORT_1_NAME (Port 0 = primary, Port 1 = secondary).
    """
    for n in get_bassmidi_output_names():
        if n not in names:
            names.append(n)
    return names


def open_bassmidi_port(port_index: int = 0) -> BassMidiOutputPort:
    """
    Convenience function for MidiPlayerThread._open_port_by_name():

        if name == BassMidiDriver.PORT_0_NAME:
            return open_bassmidi_port(0)
        if name == BassMidiDriver.PORT_1_NAME:
            return open_bassmidi_port(1)
    """
    if not bassmidi_driver.is_available():
        raise RuntimeError(
            "BASSMIDI DLLs not found. Place BASS.dll and BASSMIDI.dll "
            "in the application directory."
        )
    return BassMidiOutputPort(bassmidi_driver, port_index=port_index)


# ---------------------------------------------------------------------------
# Module self-test  (python bassmidi.py)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== BASSMIDI module self-test ===")
    print(f"64-bit Python : {_is_64bit()}")
    print(f"App root      : {_APP_ROOT}")
    print(f"Config path   : {_CONFIG_PATH}")
    print(f"Driver avail  : {bassmidi_driver.is_available()}")
    print(f"Port names    : {get_bassmidi_output_names()}")

    if bassmidi_driver.is_available():
        print("Opening both streams …")
        ok = bassmidi_driver.open_stream()
        print(f"Streams open  : {ok}")
        if ok:
            print("Sending test note on port 0 (Middle-C, 500 ms) …")
            bassmidi_driver.send_raw(0x90, 60, 100, channel=0, port=0)
            time.sleep(0.5)
            bassmidi_driver.send_raw(0x80, 60, 0,   channel=0, port=0)

            print("Sending test note on port 1 (G4, 500 ms) …")
            bassmidi_driver.send_raw(0x90, 67, 100, channel=0, port=1)
            time.sleep(0.5)
            bassmidi_driver.send_raw(0x80, 67, 0,   channel=0, port=1)

            time.sleep(0.1)
            bassmidi_driver.reset_stream()
            bassmidi_driver.close_stream()
            print("Done.")
    else:
        print("Skipping stream test (DLLs not present).")


# ---------------------------------------------------------------------------
# Settings Dialog  (preserved exactly — not modified)
# ---------------------------------------------------------------------------

class BassMidiSettingsDialog:
    """
    Standalone Qt dialog for BASSMIDI settings.
    Lazy-imports PyQt5 so the module stays importable without a display.

    Usage:
        dlg = BassMidiSettingsDialog(parent, bassmidi_driver)
        dlg.exec_()
    """

    def __new__(cls, parent=None, driver: Optional[BassMidiDriver] = None):
        """Factory: returns a QDialog instance built on the fly."""
        from PyQt5.QtWidgets import (
            QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QTabWidget, QWidget,
            QGroupBox, QFormLayout, QLabel, QComboBox, QCheckBox,
            QSpinBox, QDoubleSpinBox, QSlider, QPushButton, QListWidget,
            QListWidgetItem, QFileDialog, QMessageBox, QDialogButtonBox,
            QSizePolicy, QScrollArea, QFrame,
        )
        from PyQt5.QtCore import Qt, QSize, QTimer
        from PyQt5.QtGui import QFont, QColor, QIcon, QPixmap

        driver = driver or bassmidi_driver
        cfg    = driver.get_config()

        # ------------------------------------------------------------------ #
        #  Nested QDialog class defined inside __new__                        #
        # ------------------------------------------------------------------ #
        class _Dialog(QDialog):
            def __init__(self):
                super().__init__(parent)
                self.driver = driver
                self._cfg   = driver.get_config()   # working copy
                self._init_ui()
                self._load_values()
                self.setMinimumWidth(580)

            # ---- UI construction ----------------------------------------- #

            def _init_ui(self):
                self.setWindowTitle("Soundfont (BASSMIDI) Settings")
                try:
                    from megaoke.resources import resources_rc  # noqa: F401 - registers Qt resources
                    from PyQt5.QtWidgets import QApplication
                    icon = QIcon(":/icons/bassmidi.ico")
                    if icon.isNull():
                        app_icon = QApplication.windowIcon()
                        if not app_icon.isNull():
                            icon = app_icon
                    self.setWindowIcon(icon)
                except Exception:
                    pass

                main_layout = QVBoxLayout(self)
                main_layout.setSpacing(10)
                main_layout.setContentsMargins(12, 12, 12, 12)

                # Header (icon + title side by side)
                hdr_row = QHBoxLayout()
                hdr_row.setSpacing(8)
                _bm_pix = QPixmap(":/icons/bassmidi.ico")
                if not _bm_pix.isNull():
                    ico_lbl = QLabel()
                    ico_lbl.setPixmap(_bm_pix.scaled(28, 28, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    ico_lbl.setFixedSize(32, 32)
                    ico_lbl.setAlignment(Qt.AlignCenter)
                    hdr_row.addWidget(ico_lbl)
                hdr = QLabel("BASSMIDI Output Settings")
                hdr.setStyleSheet(
                    "font-size: 15px; font-weight: bold; color: #00d5d5;"
                    "padding: 6px 0;"
                )
                hdr_row.addWidget(hdr)
                hdr_row.addStretch()
                main_layout.addLayout(hdr_row)

                sep = QFrame(); sep.setFrameShape(QFrame.HLine)
                sep.setStyleSheet("color: #333;")
                main_layout.addWidget(sep)

                # --- Tabs ---
                tabs = QTabWidget()
                tabs.setDocumentMode(True)
                main_layout.addWidget(tabs, 1)

                tabs.addTab(self._build_soundfont_tab(), "🔊 Soundfont")
                tabs.addTab(self._build_audio_tab(),     "🔧 Audio")
                tabs.addTab(self._build_fx_tab(),        "✨ FX")
                tabs.addTab(self._build_advanced_tab(),  "⚙ Advanced")
                tabs.addTab(self._build_status_tab(),    "📊 Status")

                # --- Buttons ---
                btn_row = QHBoxLayout()

                self.midi_reset_btn = QPushButton("⟳  MIDI Reset")
                self.midi_reset_btn.setToolTip(
                    "Restart the BASS stream completely (close + reopen).\n"
                    "Use this to recover from stuck notes or after changing\n"
                    "Audio / Advanced settings that require a stream rebuild.")
                self.midi_reset_btn.clicked.connect(self._on_midi_reset)
                btn_row.addWidget(self.midi_reset_btn)

                self.reset_defaults_btn = QPushButton("⚠  Reset Configuration")
                self.reset_defaults_btn.setToolTip(
                    "Restore every setting on all tabs to its factory default,\n"
                    "save it, and restart the stream immediately — like MIDI\n"
                    "Reset, but with all values reset to defaults first.")
                self.reset_defaults_btn.clicked.connect(self._on_reset_defaults)
                btn_row.addWidget(self.reset_defaults_btn)

                btn_row.addStretch()

                self.save_btn = QPushButton("Save Config")
                self.save_btn.clicked.connect(self._on_save)
                btn_row.addWidget(self.save_btn)

                self.apply_btn = QPushButton("Apply")
                self.apply_btn.setToolTip(
                    "Write UI values to the driver config and re-apply all FX.\n"
                    "Does NOT restart the stream — playback continues uninterrupted.")
                self.apply_btn.clicked.connect(self._on_apply)
                btn_row.addWidget(self.apply_btn)

                close_btn = QPushButton("Close")
                close_btn.clicked.connect(self.accept)
                btn_row.addWidget(close_btn)

                main_layout.addLayout(btn_row)

            # ---- Tab: Soundfont ------------------------------------------ #

            def _build_soundfont_tab(self):
                w = QWidget()
                lay = QVBoxLayout(w)
                lay.setSpacing(8)

                sf_grp   = QGroupBox("Soundfont File")
                sf_inner = QVBoxLayout(sf_grp)

                # Single-line path display
                path_row = QHBoxLayout()
                self.sf_path_label = QLabel("(none)")
                self.sf_path_label.setWordWrap(True)
                self.sf_path_label.setStyleSheet(
                    "color: #ccc; font-size: 11px; padding: 4px; "
                    "background: #222; border-radius: 3px;")
                path_row.addWidget(self.sf_path_label, 1)
                sf_inner.addLayout(path_row)

                btn_row = QHBoxLayout()
                browse_btn = QPushButton("📂  Browse…")
                browse_btn.clicked.connect(self._sf_browse)
                clear_btn  = QPushButton("✕  Clear")
                clear_btn.clicked.connect(self._sf_clear)
                btn_row.addWidget(browse_btn)
                btn_row.addWidget(clear_btn)
                btn_row.addStretch()
                sf_inner.addLayout(btn_row)

                note = QLabel(
                    "ℹ  Only one soundfont is used at a time.\n"
                    "    Supported: .sf2  .sf3  .dls  .sfz"
                )
                note.setStyleSheet("color: #888; font-size: 11px; padding: 2px 0;")
                sf_inner.addWidget(note)
                lay.addWidget(sf_grp)

                # Load mode
                mode_grp  = QGroupBox("Soundfont Loading Mode")
                mode_form = QFormLayout(mode_grp)
                self.sf_mode_combo = QComboBox()
                self.sf_mode_combo.addItems([
                    "Dynamic  (load on demand, lowest RAM)",
                    "Referenced Instruments only",
                    "Entire Soundfont (fastest playback)",
                    "Memory-Map  (fastest I/O, large files OK)",
                ])
                mode_form.addRow("Mode:", self.sf_mode_combo)
                lay.addWidget(mode_grp)

                lay.addStretch()
                return w

            # ---- Tab: Audio ---------------------------------------------- #

            def _build_audio_tab(self):
                w = QWidget()
                lay = QVBoxLayout(w)

                grp  = QGroupBox("Audio Output")
                form = QFormLayout(grp)

                # --- Output Backend ---
                self.audio_output_combo = QComboBox()
                if sys.platform == "win32":
                    self.audio_output_combo.addItems(["DirectSound", "WASAPI"])
                else:
                    self.audio_output_combo.addItems(["ALSA", "PulseAudio"])
                self.audio_output_combo.currentTextChanged.connect(
                    self._on_audio_mode_changed)
                form.addRow("Output Backend:", self.audio_output_combo)

                self.wasapi_excl_check = QCheckBox("Exclusive Mode (WASAPI only)")
                form.addRow(self.wasapi_excl_check)

                # --- Audio Device ---
                dev_row = QHBoxLayout()
                self.audio_device_combo = QComboBox()
                self.audio_device_combo.setMinimumWidth(260)
                self.audio_device_combo.setToolTip(
                    "Select the audio output device BASSMIDI renders to.\n"
                    "'System Default' uses whatever Windows/OS has set as default.\n"
                    "Changes take effect after pressing Apply."
                )
                dev_row.addWidget(self.audio_device_combo, 1)

                refresh_btn = QPushButton("↺")
                refresh_btn.setFixedWidth(32)
                refresh_btn.setToolTip("Re-scan audio devices")
                refresh_btn.clicked.connect(self._refresh_device_list)
                dev_row.addWidget(refresh_btn)
                form.addRow("Output Device:", dev_row)

                # --- Sample Rate ---
                self.sample_rate_combo = QComboBox()
                self.sample_rate_combo.addItems(["22050", "44100", "48000", "96000"])
                form.addRow("Sample Rate (Hz):", self.sample_rate_combo)

                # --- Master Volume ---
                self.master_vol_slider = QSlider()
                self.master_vol_slider.setOrientation(Qt.Horizontal)
                self.master_vol_slider.setRange(0, 200)
                self.master_vol_slider.setValue(200)
                self.vol_label = QLabel("200 %")
                self.master_vol_slider.valueChanged.connect(
                    lambda v: (self.vol_label.setText(f"{v} %"),
                               self.driver.set_master_volume(float(v))))
                vrow = QHBoxLayout()
                vrow.addWidget(self.master_vol_slider)
                vrow.addWidget(self.vol_label)
                form.addRow("Master Volume:", vrow)

                lay.addWidget(grp)

                note = QLabel(
                    "ℹ  Device list is populated from BASS at dialog open time.\n"
                    "   If a device is missing, click ↺ to re-scan.\n"
                    "   Device changes require Apply to take effect."
                )
                note.setStyleSheet("color: #888; font-size: 11px; padding: 4px 0;")
                lay.addWidget(note)

                lay.addStretch()

                # Defer device enumeration (calls BASS DLL) so the dialog
                # appears before any driver I/O blocks the main thread.
                QTimer.singleShot(50, self._refresh_device_list)

                return w

            # ---- Tab: FX ------------------------------------------------- #

            def _build_fx_tab(self):
                from PyQt5.QtWidgets import QSlider, QScrollArea, QCheckBox as _CB

                scroll = QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setFrameShape(QFrame.NoFrame)

                w = QWidget()
                lay = QVBoxLayout(w)
                lay.setSpacing(10)

                # ---- Reverb ------------------------------------------ #
                rv_grp  = QGroupBox("Reverb")
                rv_grp.setCheckable(True)
                self.reverb_grp = rv_grp
                rv_form = QFormLayout(rv_grp)

                self.rv_room  = self._make_dbl_spin(0.0, 1.0, 0.6, 0.05)
                self.rv_damp  = self._make_dbl_spin(0.0, 1.0, 0.5, 0.05)
                self.rv_width = self._make_dbl_spin(0.0, 1.0, 1.0, 0.05)
                self.rv_level = self._make_dbl_spin(0.0, 1.0, 0.35, 0.05)

                # Reverb now uses BASSMIDI's built-in per-channel reverb
                # send (MIDI CC91) instead of the old, broken DX8 effect.
                # Only "Level" does anything: it scales/gates the song's
                # own CC91 reverb commands. Room/Damping/Width have no
                # native equivalent, so they're kept (for old saved
                # settings) but greyed out rather than silently ignored.
                _rv_unused_note = (
                    "Not used by the current reverb engine (BASSMIDI's "
                    "built-in per-channel send). Kept for compatibility "
                    "with older saved settings only.")
                for _w in (self.rv_room, self.rv_damp, self.rv_width):
                    _w.setEnabled(False)
                    _w.setToolTip(_rv_unused_note)
                self.rv_level.setToolTip(
                    "Enabling Reverb allows the song's own reverb (MIDI "
                    "CC91) to play, scaled by this Level. Disabling "
                    "Reverb blocks the song's reverb commands entirely, "
                    "even if the song requests them. At Level 0, reverb "
                    "is silenced even when enabled.")

                #rv_form.addRow("Room Size:",  self.rv_room)
                #rv_form.addRow("Damping:",    self.rv_damp)
                #rv_form.addRow("Width:",      self.rv_width)
                rv_form.addRow("Level:",      self.rv_level)

                rv_note_lbl = QLabel(
                    "Uses BASSMIDI's built-in reverb (per-channel MIDI "
                    "CC91 send). Level allows/blocks and scales the "
                    "song's own reverb — Room/Damping/Width are inactive.")
                rv_note_lbl.setWordWrap(True)
                rv_note_lbl.setStyleSheet("color: gray; font-size: 10px;")
                rv_form.addRow(rv_note_lbl)

                lay.addWidget(rv_grp)

                # ---- Chorus ------------------------------------------ #
                ch_grp  = QGroupBox("Chorus")
                ch_grp.setCheckable(True)
                self.chorus_grp = ch_grp
                ch_form = QFormLayout(ch_grp)

                self.ch_depth = self._make_dbl_spin(0.0,  8.0, 3.0, 0.5)
                self.ch_rate  = self._make_dbl_spin(0.1,  1.5, 0.5, 0.1)
                self.ch_level = self._make_dbl_spin(0.0,  1.0, 0.3, 0.05)
                ch_form.addRow("Depth (ms):", self.ch_depth)
                ch_form.addRow("Rate (Hz):",  self.ch_rate)
                ch_form.addRow("Level:",      self.ch_level)
                lay.addWidget(ch_grp)

                # ---- Equalizer (3-band) ------------------------------ #
                eq_grp  = QGroupBox("Equalizer  (live)")
                eq_form = QFormLayout(eq_grp)

                def _make_eq_row(label, attr_name, config_key, default_val):
                    row_w   = QWidget()
                    row_lay = QHBoxLayout(row_w)
                    row_lay.setContentsMargins(0, 0, 0, 0)
                    row_lay.setSpacing(6)

                    sl = QSlider(Qt.Horizontal)
                    sl.setRange(-150, 150)
                    sl.setSingleStep(5)
                    sl.setPageStep(10)
                    sl.setTickInterval(50)
                    sl.setTickPosition(QSlider.TicksBelow)
                    sl.setValue(int(default_val * 10))

                    val_lbl = QLabel(f"{default_val:+.1f} dB")
                    val_lbl.setFixedWidth(58)
                    val_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                    val_lbl.setStyleSheet("font-family: monospace; font-size: 11px;")

                    def _on_change(v, lbl=val_lbl, cfg_key=config_key):
                        lbl.setText(f"{v / 10:+.1f} dB")
                        # Live apply — write to the correct config key
                        self.driver._config[cfg_key] = v / 10.0
                        if self.driver.is_open():
                            with self.driver._lock:
                                self.driver._apply_eq_locked()

                    sl.valueChanged.connect(_on_change)
                    row_lay.addWidget(sl, 1)
                    row_lay.addWidget(val_lbl)

                    setattr(self, attr_name, sl)
                    setattr(self, attr_name + "_lbl", val_lbl)
                    eq_form.addRow(label, row_w)
                    return sl

                _make_eq_row("Bass (80 Hz):",    "eq_bass_sl",   "bass_gain",   0.0)
                _make_eq_row("Mid (1 kHz):",     "eq_mid_sl",    "mid_gain",    0.0)
                _make_eq_row("Treble (10 kHz):", "eq_treble_sl", "treble_gain", 0.0)

                eq_note = QLabel("ℹ  Range: −15 dB … +15 dB  |  0 dB = flat  |  Changes heard immediately")
                eq_note.setStyleSheet("color: #888; font-size: 10px; padding-top: 2px;")
                eq_form.addRow(eq_note)
                lay.addWidget(eq_grp)

                # ---- Balance ----------------------------------------- #
                bal_grp  = QGroupBox("Balance  (live)")
                bal_form = QFormLayout(bal_grp)

                bal_row = QWidget()
                bal_row_lay = QHBoxLayout(bal_row)
                bal_row_lay.setContentsMargins(0, 0, 0, 0)
                bal_row_lay.setSpacing(6)

                self.balance_sl = QSlider(Qt.Horizontal)
                self.balance_sl.setRange(-100, 100)
                self.balance_sl.setSingleStep(5)
                self.balance_sl.setPageStep(10)
                self.balance_sl.setTickInterval(25)
                self.balance_sl.setTickPosition(QSlider.TicksBelow)
                self.balance_sl.setValue(0)

                self._bal_lbl = QLabel("Centre")
                self._bal_lbl.setFixedWidth(58)
                self._bal_lbl.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self._bal_lbl.setStyleSheet("font-family: monospace; font-size: 11px;")

                def _on_bal_change(v):
                    if v == 0:
                        self._bal_lbl.setText("Centre")
                    elif v < 0:
                        self._bal_lbl.setText(f"L {abs(v)}%")
                    else:
                        self._bal_lbl.setText(f"R {v}%")
                    self.driver._config["balance"] = v / 100.0
                    if self.driver.is_open():
                        with self.driver._lock:
                            self.driver._apply_balance_locked()

                self.balance_sl.valueChanged.connect(_on_bal_change)

                bal_row_lay.addWidget(QLabel("L"), 0)
                bal_row_lay.addWidget(self.balance_sl, 1)
                bal_row_lay.addWidget(QLabel("R"), 0)
                bal_row_lay.addWidget(self._bal_lbl)
                bal_form.addRow("L / R Balance:", bal_row)

                reset_bal_btn = QPushButton("Centre")
                reset_bal_btn.setFixedWidth(70)
                reset_bal_btn.clicked.connect(lambda: self.balance_sl.setValue(0))
                bal_form.addRow("", reset_bal_btn)
                lay.addWidget(bal_grp)

                # ---- Compressor -------------------------------------- #
                comp_grp  = QGroupBox("Compressor")
                comp_grp.setCheckable(True)
                self.comp_grp = comp_grp
                comp_form = QFormLayout(comp_grp)

                self.comp_gain_sp    = self._make_dbl_spin(0.0,   60.0,  0.0,  1.0)
                self.comp_attack_sp  = self._make_dbl_spin(0.001, 0.5,   0.01, 0.005)
                self.comp_release_sp = self._make_dbl_spin(0.0,   5.0,   0.2,  0.05)
                self.comp_thresh_sp  = self._make_dbl_spin(-60.0, 0.0,  -20.0, 1.0)
                self.comp_ratio_sp   = self._make_dbl_spin(1.0,   100.0, 4.0,  0.5)

                comp_form.addRow("Make-up Gain (dB):",   self.comp_gain_sp)
                comp_form.addRow("Attack (s):",          self.comp_attack_sp)
                comp_form.addRow("Release (s):",         self.comp_release_sp)
                comp_form.addRow("Threshold (dBFS):",    self.comp_thresh_sp)
                comp_form.addRow("Ratio:",               self.comp_ratio_sp)
                lay.addWidget(comp_grp)

                # ---- Distortion -------------------------------------- #
                dist_grp  = QGroupBox("Distortion")
                dist_grp.setCheckable(True)
                self.dist_grp = dist_grp
                dist_form = QFormLayout(dist_grp)

                self.dist_gain_sp    = self._make_dbl_spin(-60.0, 0.0,    0.0,   1.0)
                self.dist_edge_sp    = self._make_dbl_spin(0.0,   1.0,    0.5,   0.05)
                self.dist_post_cf_sp = self._make_dbl_spin(100.0, 8000.0, 4000.0, 100.0)
                self.dist_post_bw_sp = self._make_dbl_spin(100.0, 8000.0, 4000.0, 100.0)
                self.dist_pre_lo_sp  = self._make_dbl_spin(100.0, 8000.0, 8000.0, 100.0)

                dist_form.addRow("Output Gain (dB):",        self.dist_gain_sp)
                dist_form.addRow("Edge (0–1):",              self.dist_edge_sp)
                dist_form.addRow("Post-EQ Centre (Hz):",     self.dist_post_cf_sp)
                dist_form.addRow("Post-EQ Bandwidth (Hz):",  self.dist_post_bw_sp)
                dist_form.addRow("Pre Low-pass (Hz):",       self.dist_pre_lo_sp)
                lay.addWidget(dist_grp)

                # ---- Echo -------------------------------------------- #
                echo_grp  = QGroupBox("Echo")
                echo_grp.setCheckable(True)
                self.echo_grp = echo_grp
                echo_form = QFormLayout(echo_grp)

                self.echo_mix_sp  = self._make_dbl_spin(0.0,   100.0, 50.0,  5.0)
                self.echo_fb_sp   = self._make_dbl_spin(0.0,   100.0, 25.0,  5.0)
                self.echo_ldly_sp = self._make_dbl_spin(1.0,  2000.0, 333.0, 10.0)
                self.echo_rdly_sp = self._make_dbl_spin(1.0,  2000.0, 333.0, 10.0)
                self.echo_pan_chk = QCheckBox("Pan Delay")

                echo_form.addRow("Wet/Dry Mix (%):",  self.echo_mix_sp)
                echo_form.addRow("Feedback (%):",     self.echo_fb_sp)
                echo_form.addRow("Left Delay (ms):",  self.echo_ldly_sp)
                echo_form.addRow("Right Delay (ms):", self.echo_rdly_sp)
                echo_form.addRow("",                  self.echo_pan_chk)
                lay.addWidget(echo_grp)

                # ---- Flanger ----------------------------------------- #
                fl_grp  = QGroupBox("Flanger")
                fl_grp.setCheckable(True)
                self.fl_grp = fl_grp
                fl_form = QFormLayout(fl_grp)

                self.fl_mix_sp   = self._make_dbl_spin(0.0,   100.0, 50.0,  5.0)
                self.fl_depth_sp = self._make_dbl_spin(0.0,   100.0, 100.0, 5.0)
                self.fl_fb_sp    = self._make_dbl_spin(-99.0,  99.0,   0.0, 5.0)
                self.fl_freq_sp  = self._make_dbl_spin(0.0,    10.0,  0.25, 0.05)
                self.fl_dly_sp   = self._make_dbl_spin(0.0,     4.0,  2.0,  0.1)

                fl_form.addRow("Wet/Dry Mix (%):", self.fl_mix_sp)
                fl_form.addRow("Depth (%):",       self.fl_depth_sp)
                fl_form.addRow("Feedback (%):",    self.fl_fb_sp)
                fl_form.addRow("Rate (Hz):",       self.fl_freq_sp)
                fl_form.addRow("Delay (ms):",      self.fl_dly_sp)
                lay.addWidget(fl_grp)

                lay.addStretch()
                scroll.setWidget(w)
                return scroll

            # ---- Tab: Advanced ------------------------------------------- #

            def _build_advanced_tab(self):
                w = QWidget()
                lay = QVBoxLayout(w)

                grp  = QGroupBox("Playback Engine")
                form = QFormLayout(grp)

                self.poly_spin = QSpinBox()
                self.poly_spin.setRange(16, 1024)
                self.poly_spin.setSingleStep(16)
                self.poly_spin.setValue(256)
                form.addRow("Polyphony (max voices):", self.poly_spin)

                self.async_check = QCheckBox("Async Rendering Mode")
                self.async_check.setToolTip(
                    "Lower CPU spikes at the cost of slightly higher latency.\n"
                    "Recommended for most systems.")
                form.addRow(self.async_check)

                self.buf_spin = QSpinBox()
                # Effective floor enforced in open_stream() is 150ms — keep
                # the widget's min in sync so the displayed value can't imply
                # a lower latency than what's actually applied. Unlocked
                # (widened to 1ms) when allow_unsafe_buffer_check is ticked.
                self.buf_spin.setRange(150, 500)
                self.buf_spin.setSuffix(" ms")
                self.buf_spin.setValue(150)
                form.addRow("Buffer Size:", self.buf_spin)

                self.allow_unsafe_buffer_check = QCheckBox(
                    "Allow unsafe low buffer (down to 1ms)")
                self.allow_unsafe_buffer_check.setToolTip(
                    "Unlocks buffer sizes below the 150ms safety floor.\n"
                    "Lower buffer = lower MIDI latency, but any scheduler\n"
                    "hiccup on the mixer thread will cause audible clicks,\n"
                    "crackles, or brief freezes — especially on 4th-6th gen\n"
                    "CPUs or systems with 4GB RAM. Only enable this if you\n"
                    "need tight latency and are willing to tune the value\n"
                    "up again if you hear dropouts.")
                self.allow_unsafe_buffer_check.stateChanged.connect(
                    self._on_allow_unsafe_buffer_toggled)
                form.addRow(self.allow_unsafe_buffer_check)

                lay.addWidget(grp)

                note = QLabel(
                    "ℹ  Changes to Audio / Advanced settings take effect after\n"
                    "   pressing Apply (stream will be rebuilt)."
                )
                note.setStyleSheet(
                    "color: #888; font-size: 11px; padding: 4px;")
                lay.addWidget(note)

                lay.addStretch()
                return w

            def _on_allow_unsafe_buffer_toggled(self, state):
                """
                Widen/restore the Buffer Size spinbox range when the unsafe
                buffer checkbox is toggled. Does NOT touch the live stream —
                that only happens on Apply/MIDI Reset, same as every other
                Advanced setting.
                """
                unsafe = bool(state)
                if unsafe:
                    self.buf_spin.setRange(1, 500)
                    self.buf_spin.setToolTip(
                        "Unsafe mode is ON. Values below ~20ms are very\n"
                        "likely to click/crackle on anything but a fast,\n"
                        "lightly-loaded PC.")
                else:
                    # Clamp back up to the safe floor so we don't leave a
                    # sub-150ms value sitting in the widget if the user
                    # unchecks the box without touching the spinbox again.
                    if self.buf_spin.value() < 150:
                        self.buf_spin.setValue(150)
                    self.buf_spin.setRange(150, 500)
                    self.buf_spin.setToolTip("")

            # ---- Tab: Status --------------------------------------------- #

            def _build_status_tab(self):
                from PyQt5.QtCore import QTimer
                w = QWidget()
                lay = QVBoxLayout(w)
                lay.setSpacing(10)

                # --- Stream status ---
                stream_grp  = QGroupBox("Stream Status")
                stream_form = QFormLayout(stream_grp)

                self._stat_stream = QLabel("—")
                self._stat_libs   = QLabel("—")
                self._stat_sf     = QLabel("—")
                self._stat_sr     = QLabel("—")
                self._stat_buf    = QLabel("—")
                stream_form.addRow("Stream:",       self._stat_stream)
                stream_form.addRow("DLLs Loaded:",  self._stat_libs)
                stream_form.addRow("Soundfont:",    self._stat_sf)
                stream_form.addRow("Sample Rate:",  self._stat_sr)
                stream_form.addRow("Buffer:",       self._stat_buf)
                lay.addWidget(stream_grp)

                # --- MIDI traffic ---
                traffic_grp  = QGroupBox("MIDI Traffic")
                traffic_form = QFormLayout(traffic_grp)

                self._stat_notes_on  = QLabel("0")
                self._stat_notes_off = QLabel("0")
                self._stat_events    = QLabel("0")
                self._stat_errors    = QLabel("0")

                for lbl in (self._stat_notes_on, self._stat_notes_off,
                            self._stat_events, self._stat_errors):
                    lbl.setStyleSheet(
                        "font-family: monospace; font-size: 12px;")

                traffic_form.addRow("Notes On sent:",  self._stat_notes_on)
                traffic_form.addRow("Notes Off sent:", self._stat_notes_off)
                traffic_form.addRow("Total Events:",   self._stat_events)
                traffic_form.addRow("Send Errors:",    self._stat_errors)
                lay.addWidget(traffic_grp)

                # --- Channel Activity LEDs --------------------------------- #
                ch_grp = QGroupBox("Channel Activity  (channels 0 – 31  +  >32 overflow)")
                ch_outer = QVBoxLayout(ch_grp)
                ch_outer.setSpacing(4)

                # 8 columns × 4 rows for channels 0-31, drum channels
                # highlighted with a distinct colour on activity.
                _LED_STYLE_OFF   = (
                    "background:#2a2a2a; border:1px solid #444; border-radius:4px;"
                    "color:#555; font-size:9px; font-family:monospace;")
                _LED_STYLE_ON    = (
                    "background:#00d5d5; border:1px solid #00ffff; border-radius:4px;"
                    "color:#000; font-size:9px; font-family:monospace;")
                _LED_STYLE_DRUM  = (
                    "background:#ff9900; border:1px solid #ffcc44; border-radius:4px;"
                    "color:#000; font-size:9px; font-family:monospace;")
                _LED_STYLE_OVF_OFF = (
                    "background:#2a2a2a; border:1px solid #444; border-radius:4px;"
                    "color:#555; font-size:9px; font-family:monospace;")
                _LED_STYLE_OVF_ON  = (
                    "background:#ff4444; border:1px solid #ff8888; border-radius:4px;"
                    "color:#fff; font-size:9px; font-family:monospace; font-weight:bold;")

                self._led_style_off  = _LED_STYLE_OFF
                self._led_style_on   = _LED_STYLE_ON
                self._led_style_drum = _LED_STYLE_DRUM
                self._led_style_ovf_off = _LED_STYLE_OVF_OFF
                self._led_style_ovf_on  = _LED_STYLE_OVF_ON

                # Build 32 LED labels (channels 0-31) in a 8×4 grid
                grid_w  = QWidget()
                grid_lay = QGridLayout(grid_w)
                grid_lay.setSpacing(3)
                grid_lay.setContentsMargins(0, 0, 0, 0)

                self._ch_leds: list = []
                _DRUM_CHS = {9, 25}   # GM percussion channels (port 1 & 2)

                for ch in range(32):
                    lbl = QLabel(f"{ch:02d}")
                    lbl.setAlignment(Qt.AlignCenter)
                    lbl.setFixedSize(34, 22)
                    lbl.setToolTip(
                        f"Channel {ch}"
                        + ("  🥁 GM Percussion" if ch in _DRUM_CHS else ""))
                    lbl.setStyleSheet(_LED_STYLE_OFF)
                    row_idx = ch // 8
                    col_idx = ch  % 8
                    grid_lay.addWidget(lbl, row_idx, col_idx)
                    self._ch_leds.append(lbl)

                ch_outer.addWidget(grid_w)

                # Row of labels under the grid: channel group legend
                legend_row = QHBoxLayout()
                legend_row.setContentsMargins(0, 0, 0, 0)
                _legend_css = "color:#888; font-size:10px;"
                for text in ("Ch 0-7", "Ch 8-15", "Ch 16-23", "Ch 24-31"):
                    ll = QLabel(text)
                    ll.setStyleSheet(_legend_css)
                    ll.setAlignment(Qt.AlignCenter)
                    legend_row.addWidget(ll, 1)
                ch_outer.addLayout(legend_row)

                # Overflow indicator — lights red when a channel >= 32 is received
                ovf_row = QHBoxLayout()
                ovf_row.setContentsMargins(0, 4, 0, 0)
                self._led_overflow = QLabel(">32 ch  (overflow)")
                self._led_overflow.setAlignment(Qt.AlignCenter)
                self._led_overflow.setFixedHeight(22)
                self._led_overflow.setStyleSheet(_LED_STYLE_OVF_OFF)
                self._led_overflow.setToolTip(
                    "Lights red when a MIDI event is received on channel 32 or higher.\n"
                    "BASSMIDI supports up to 32 channels (0-31).\n"
                    "Events on ch ≥ 32 are out of range and may be ignored by the driver.")
                ovf_row.addWidget(self._led_overflow, 1)
                ch_outer.addLayout(ovf_row)

                lay.addWidget(ch_grp)

                # --- Reset stats button ---
                rst_row = QHBoxLayout()
                rst_btn = QPushButton("🔄  Reset Counters")
                rst_btn.clicked.connect(self._on_reset_stats)
                rst_row.addWidget(rst_btn)
                rst_row.addStretch()
                lay.addLayout(rst_row)

                lay.addStretch()

                # Live refresh every 500 ms
                self._status_timer = QTimer(self)
                self._status_timer.setInterval(500)
                self._status_timer.timeout.connect(self._refresh_status)
                self._status_timer.start()
                # Stop the timer when the dialog closes via accept() OR reject()
                # (closeEvent alone is NOT called when accept() is used).
                self.finished.connect(self._status_timer.stop)
                # Defer the first poll so the dialog renders before any
                # potentially-blocking driver/DLL call executes.
                QTimer.singleShot(100, self._refresh_status)

                return w

            def _refresh_status(self):
                # Guard: the QTimer can fire one last time after the dialog's
                # C++ peer is destroyed (race between finished signal and the
                # 100 ms singleShot).  Bail out silently if that happens.
                try:
                    drv = self.driver
                except RuntimeError:
                    return
                stream_ok = drv.is_open()
                libs_ok   = drv.is_available()
                self._stat_stream.setText(
                    "<b style='color:#00d5d5'>● OPEN</b>" if stream_ok
                    else "<span style='color:#ff5555'>○ Closed</span>")
                self._stat_stream.setTextFormat(3)
                self._stat_libs.setText(
                    "✔  BASS + BASSMIDI" if libs_ok else "✖  Not loaded")

                cfg = drv.get_config()
                sf_path = cfg.get("soundfont", "")
                sf_loaded = bool(drv._sfhandle)
                if sf_path:
                    name = os.path.basename(sf_path)
                    status = "✔ loaded" if sf_loaded else "✖ not loaded"
                    self._stat_sf.setText(f"{name}  [{status}]")
                else:
                    self._stat_sf.setText("(none configured)")

                self._stat_sr.setText(f"{cfg.get('sample_rate', 44100)} Hz")
                self._stat_buf.setText(f"{cfg.get('buffer_ms', 10)} ms")

                st = drv.get_stats()
                self._stat_notes_on.setText(f"{st['notes_on']:,}")
                self._stat_notes_off.setText(f"{st['notes_off']:,}")
                self._stat_events.setText(f"{st['events_total']:,}")
                err = st['errors']
                self._stat_errors.setText(
                    f"<b style='color:#ff5555'>{err:,}</b>" if err
                    else f"{err:,}")
                self._stat_errors.setTextFormat(3)

                # --- Update channel activity LEDs ---
                # An LED is "on" (lit) for 1.5 seconds after the last event.
                _DRUM_CHS = {9, 25}
                _HOLD = 1.5   # seconds an LED stays lit after activity
                now = time.monotonic()
                activity = drv.get_channel_activity()

                for ch in range(32):
                    lbl = self._ch_leds[ch]
                    age = now - activity[ch]
                    if age < _HOLD:
                        # Drum channels get an amber/orange colour when active
                        style = (self._led_style_drum if ch in _DRUM_CHS
                                 else self._led_style_on)
                    else:
                        style = self._led_style_off
                    lbl.setStyleSheet(style)

                # Overflow bucket (index 32)
                ovf_age = now - activity[32]
                self._led_overflow.setStyleSheet(
                    self._led_style_ovf_on if ovf_age < _HOLD
                    else self._led_style_ovf_off)

            def _on_reset_stats(self):
                self.driver.reset_stats()
                self._refresh_status()

            # ---- Helpers ------------------------------------------------- #

            @staticmethod
            def _make_dbl_spin(lo, hi, val, step):
                sp = QDoubleSpinBox()
                sp.setRange(lo, hi)
                sp.setSingleStep(step)
                sp.setValue(val)
                sp.setDecimals(2)
                return sp

            def _on_audio_mode_changed(self, text):
                excl = text.upper() == "WASAPI"
                self.wasapi_excl_check.setEnabled(excl)

            def _refresh_device_list(self):
                """Enumerate BASS audio output devices and populate the combo."""
                saved_idx = self._cfg.get("audio_device_index", -1)
                devices = self.driver.enumerate_devices()
                self._device_index_map = []

                self.audio_device_combo.blockSignals(True)
                self.audio_device_combo.clear()

                select_row = 0
                for row, d in enumerate(devices):
                    label = d["name"]
                    if d["is_default"] and d["index"] != -1:
                        label += "  ★"
                    self.audio_device_combo.addItem(label)
                    self._device_index_map.append(d["index"])
                    if d["index"] == saved_idx:
                        select_row = row

                self.audio_device_combo.blockSignals(False)
                self.audio_device_combo.setCurrentIndex(select_row)

            # ---- Load saved values --------------------------------------- #

            def _load_values(self):
                cfg = self._cfg

                # Soundfont — single path
                sf_path = cfg.get("soundfont", "")
                self.sf_path_label.setText(sf_path if sf_path else "(none)")

                self.sf_mode_combo.setCurrentIndex(
                    int(cfg.get("sf_load_mode", 0)))

                # Audio
                ao = cfg.get("audio_output", "directsound").lower()
                if sys.platform == "win32":
                    idx = 1 if ao == "wasapi" else 0
                else:
                    idx = 1 if ao == "pulseaudio" else 0
                self.audio_output_combo.setCurrentIndex(idx)

                self.wasapi_excl_check.setChecked(
                    bool(cfg.get("wasapi_exclusive", False)))
                self.wasapi_excl_check.setEnabled(ao == "wasapi")

                saved_dev = int(cfg.get("audio_device_index", -1))
                if hasattr(self, "_device_index_map"):
                    try:
                        row = self._device_index_map.index(saved_dev)
                        self.audio_device_combo.setCurrentIndex(row)
                    except ValueError:
                        self.audio_device_combo.setCurrentIndex(0)

                sr = str(cfg.get("sample_rate", 44100))
                sr_idx = self.sample_rate_combo.findText(sr)
                self.sample_rate_combo.setCurrentIndex(max(0, sr_idx))

                self.master_vol_slider.setValue(
                    int(cfg.get("master_volume", 100)))

                # FX — reverb
                self.reverb_grp.setChecked(bool(cfg.get("reverb_enabled", False)))
                self.rv_room.setValue(float(cfg.get("reverb_room",  0.6)))
                self.rv_damp.setValue(float(cfg.get("reverb_damp",  0.5)))
                self.rv_width.setValue(float(cfg.get("reverb_width", 1.0)))
                self.rv_level.setValue(float(cfg.get("reverb_level", 0.35)))

                # FX — chorus
                self.chorus_grp.setChecked(bool(cfg.get("chorus_enabled", False)))
                self.ch_depth.setValue(float(cfg.get("chorus_depth", 8.0)))
                self.ch_rate.setValue(float(cfg.get("chorus_rate",  0.5)))
                self.ch_level.setValue(float(cfg.get("chorus_level", 0.3)))

                # FX — EQ
                bass_gain   = float(cfg.get("bass_gain",   0.0))
                mid_gain    = float(cfg.get("mid_gain",    0.0))
                treble_gain = float(cfg.get("treble_gain", 0.0))
                self.eq_bass_sl.setValue(int(bass_gain * 10))
                self.eq_mid_sl.setValue(int(mid_gain * 10))
                self.eq_treble_sl.setValue(int(treble_gain * 10))

                # Balance
                bal = float(cfg.get("balance", 0.0))
                self.balance_sl.setValue(int(bal * 100))

                # Compressor
                self.comp_grp.setChecked(bool(cfg.get("compressor_enabled", False)))
                self.comp_gain_sp.setValue(float(cfg.get("comp_gain",      0.0)))
                self.comp_attack_sp.setValue(float(cfg.get("comp_attack",   0.01)))
                self.comp_release_sp.setValue(float(cfg.get("comp_release",  0.2)))
                self.comp_thresh_sp.setValue(float(cfg.get("comp_threshold", -20.0)))
                self.comp_ratio_sp.setValue(float(cfg.get("comp_ratio",     4.0)))

                # Distortion
                self.dist_grp.setChecked(bool(cfg.get("distortion_enabled", False)))
                self.dist_gain_sp.setValue(float(cfg.get("dist_gain",       0.0)))
                self.dist_edge_sp.setValue(float(cfg.get("dist_edge",       0.5)))
                self.dist_post_cf_sp.setValue(float(cfg.get("dist_post_eq_cf", 4000.0)))
                self.dist_post_bw_sp.setValue(float(cfg.get("dist_post_eq_bw", 4000.0)))
                self.dist_pre_lo_sp.setValue(float(cfg.get("dist_pre_lo_cf",  8000.0)))

                # Echo
                self.echo_grp.setChecked(bool(cfg.get("echo_enabled", False)))
                self.echo_mix_sp.setValue(float(cfg.get("echo_wetdrymix",   50.0)))
                self.echo_fb_sp.setValue(float(cfg.get("echo_feedback",     25.0)))
                self.echo_ldly_sp.setValue(float(cfg.get("echo_left_delay",  333.0)))
                self.echo_rdly_sp.setValue(float(cfg.get("echo_right_delay", 333.0)))
                self.echo_pan_chk.setChecked(bool(cfg.get("echo_pan_delay", False)))

                # Flanger
                self.fl_grp.setChecked(bool(cfg.get("flanger_enabled", False)))
                self.fl_mix_sp.setValue(float(cfg.get("fl_wetdrymix", 50.0)))
                self.fl_depth_sp.setValue(float(cfg.get("fl_depth",   100.0)))
                self.fl_fb_sp.setValue(float(cfg.get("fl_feedback",   0.0)))
                self.fl_freq_sp.setValue(float(cfg.get("fl_frequency", 0.25)))
                self.fl_dly_sp.setValue(float(cfg.get("fl_delay",      2.0)))

                # Advanced
                self.poly_spin.setValue(int(cfg.get("polyphony",  64)))
                self.async_check.setChecked(bool(cfg.get("async_mode", True)))

                # Unlock the spinbox range *before* setting its value if
                # unsafe buffers are already allowed, otherwise a saved
                # sub-150ms value would get silently clamped back up on load.
                allow_unsafe = bool(cfg.get("allow_unsafe_buffer", False))
                self.allow_unsafe_buffer_check.setChecked(allow_unsafe)
                if allow_unsafe:
                    self.buf_spin.setRange(1, 500)
                else:
                    self.buf_spin.setRange(150, 500)
                self.buf_spin.setValue(int(cfg.get("buffer_ms", 150)))

            # ---- Collect values ------------------------------------------ #

            def _collect_values(self):
                """Read UI → update driver config dict (does NOT save to disk)."""
                cfg = self.driver.get_config()

                # Single soundfont
                cfg["soundfont"]    = self.sf_path_label.text() \
                                        if self.sf_path_label.text() != "(none)" \
                                        else ""
                cfg["soundfonts"]   = []   # clear legacy list
                cfg["sf_load_mode"] = self.sf_mode_combo.currentIndex()

                # Audio
                ao_text = self.audio_output_combo.currentText().lower()
                cfg["audio_output"]     = ao_text
                cfg["wasapi_exclusive"] = self.wasapi_excl_check.isChecked()
                cfg["sample_rate"]      = int(self.sample_rate_combo.currentText())
                cfg["master_volume"]    = self.master_vol_slider.value()

                if hasattr(self, "_device_index_map"):
                    row = self.audio_device_combo.currentIndex()
                    if 0 <= row < len(self._device_index_map):
                        cfg["audio_device_index"] = self._device_index_map[row]
                    else:
                        cfg["audio_device_index"] = -1
                else:
                    cfg["audio_device_index"] = -1

                # FX
                cfg["reverb_enabled"] = self.reverb_grp.isChecked()
                cfg["reverb_room"]    = self.rv_room.value()
                cfg["reverb_damp"]    = self.rv_damp.value()
                cfg["reverb_width"]   = self.rv_width.value()
                cfg["reverb_level"]   = self.rv_level.value()

                cfg["chorus_enabled"] = self.chorus_grp.isChecked()
                cfg["chorus_depth"]   = self.ch_depth.value()
                cfg["chorus_rate"]    = self.ch_rate.value()
                cfg["chorus_level"]   = self.ch_level.value()

                # EQ
                cfg["bass_gain"]   = self.eq_bass_sl.value()   / 10.0
                cfg["mid_gain"]    = self.eq_mid_sl.value()    / 10.0
                cfg["treble_gain"] = self.eq_treble_sl.value() / 10.0

                # Balance
                cfg["balance"] = self.balance_sl.value() / 100.0

                # Compressor
                cfg["compressor_enabled"] = self.comp_grp.isChecked()
                cfg["comp_gain"]      = self.comp_gain_sp.value()
                cfg["comp_attack"]    = self.comp_attack_sp.value()
                cfg["comp_release"]   = self.comp_release_sp.value()
                cfg["comp_threshold"] = self.comp_thresh_sp.value()
                cfg["comp_ratio"]     = self.comp_ratio_sp.value()

                # Distortion
                cfg["distortion_enabled"] = self.dist_grp.isChecked()
                cfg["dist_gain"]       = self.dist_gain_sp.value()
                cfg["dist_edge"]       = self.dist_edge_sp.value()
                cfg["dist_post_eq_cf"] = self.dist_post_cf_sp.value()
                cfg["dist_post_eq_bw"] = self.dist_post_bw_sp.value()
                cfg["dist_pre_lo_cf"]  = self.dist_pre_lo_sp.value()

                # Echo
                cfg["echo_enabled"]    = self.echo_grp.isChecked()
                cfg["echo_wetdrymix"]  = self.echo_mix_sp.value()
                cfg["echo_feedback"]   = self.echo_fb_sp.value()
                cfg["echo_left_delay"] = self.echo_ldly_sp.value()
                cfg["echo_right_delay"]= self.echo_rdly_sp.value()
                cfg["echo_pan_delay"]  = self.echo_pan_chk.isChecked()

                # Flanger
                cfg["flanger_enabled"] = self.fl_grp.isChecked()
                cfg["fl_wetdrymix"]    = self.fl_mix_sp.value()
                cfg["fl_depth"]        = self.fl_depth_sp.value()
                cfg["fl_feedback"]     = self.fl_fb_sp.value()
                cfg["fl_frequency"]    = self.fl_freq_sp.value()
                cfg["fl_delay"]        = self.fl_dly_sp.value()

                # Advanced
                cfg["polyphony"]  = self.poly_spin.value()
                cfg["async_mode"] = self.async_check.isChecked()
                cfg["allow_unsafe_buffer"] = self.allow_unsafe_buffer_check.isChecked()
                cfg["buffer_ms"]  = self.buf_spin.value()

                # Push back into driver
                self.driver._config = cfg

            # ---- Soundfont buttons --------------------------------------- #

            def _sf_browse(self):
                from PyQt5.QtWidgets import QFileDialog
                path, _ = QFileDialog.getOpenFileName(
                    self, "Select Soundfont", "",
                    "Soundfont Files (*.sf2 *.sf3 *.dls *.sfz);;All Files (*)")
                if path:
                    self.sf_path_label.setText(path)

            def _sf_clear(self):
                self.sf_path_label.setText("(none)")

            # ---- Action buttons ------------------------------------------ #

            def _on_midi_reset(self):
                """Full stream restart — close + reopen. Picks up Audio/Advanced changes."""
                self._collect_values()
                self.driver.save_config()
                if self.driver.is_open():
                    self.driver.close_stream()
                ok = self.driver.open_stream()
                if not ok:
                    from PyQt5.QtWidgets import QMessageBox
                    QMessageBox.warning(self, "Soundfont (BASSMIDI)",
                        "Stream could not be started.\n"
                        "Check that BASS.dll / BASSMIDI.dll are present\n"
                        "and that the soundfont file exists.")
                if hasattr(self, '_status_timer'):
                    self._refresh_status()

            def _on_reset_defaults(self):
                """Restore every field on every tab to its factory default,
                save it, and restart the BASS stream so the reset takes
                effect immediately (defaults touch Audio/Advanced fields
                like sample rate, buffer size and device, which — like
                MIDI Reset — need a full stream restart, not just apply_fx).
                """
                from PyQt5.QtWidgets import QMessageBox
                reply = QMessageBox.question(
                    self, "Reset Configuration",
                    "Reset ALL settings (Soundfont, Audio, FX, Advanced) "
                    "to their factory defaults?\n\n"
                    "This takes effect immediately — the stream will be "
                    "restarted and the config saved to disk.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if reply != QMessageBox.Yes:
                    return

                self._cfg = dict(_DEFAULTS)
                self._cfg["soundfonts"] = []
                self._load_values()

                # Push the defaults into the driver and apply them live.
                self.driver._config = dict(self._cfg)
                self.driver.save_config()
                if self.driver.is_open():
                    self.driver.close_stream()
                ok = self.driver.open_stream()
                if not ok:
                    QMessageBox.warning(self, "Soundfont (BASSMIDI)",
                        "Stream could not be started.\n"
                        "Check that BASS.dll / BASSMIDI.dll are present\n"
                        "and that the soundfont file exists.")
                if hasattr(self, '_status_timer'):
                    self._refresh_status()

            def _on_apply(self):
                """Apply config and re-apply all FX without restarting the stream."""
                old_sf = self.driver.get_config().get("soundfont", "")
                self._collect_values()
                new_sf = self.driver.get_config().get("soundfont", "")
                self.driver.save_config()
                if self.driver.is_open():
                    if new_sf != old_sf:
                        # Soundfont changed — hot-swap it on the live streams so
                        # the change is heard immediately, without a full
                        # stream restart (which would cut off playback).
                        self.driver.reload_soundfont()
                    self.driver.apply_fx()
                if hasattr(self, '_status_timer'):
                    self._refresh_status()

            def closeEvent(self, event):
                if hasattr(self, '_status_timer'):
                    self._status_timer.stop()
                super().closeEvent(event)

            def _on_save(self):
                self._collect_values()
                self.driver.save_config()
                from PyQt5.QtWidgets import QMessageBox
                QMessageBox.information(self, "Soundfont (BASSMIDI)",
                    f"Config saved to:\n{_CONFIG_PATH}")

        # Instantiate and return the dialog
        return _Dialog()
