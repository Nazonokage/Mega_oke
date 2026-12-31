# MegaOke — Architecture & Dependency Review

> **Snapshot:** `Mega_oke` · app version **27.3.71** · updated 2026-12-31
> **Scope:** what the program is made of, what it needs at runtime, and what will fight you when you turn it into one installable EXE.
> **Companion docs:** [PACKAGING_PLAN.md](PACKAGING_PLAN.md) — monolith/installer plan ·
> [REPLATFORM_PLAN.md](REPLATFORM_PLAN.md) — removing VLC, loopMIDI and 88emu, and cleaning the structure.

---

## 1. What this program actually is

MegaOke is a **coin-operated / commercial karaoke player for Windows**, not a toy player:

| Capability | Where it lives |
|---|---|
| Song database over proprietary `MEGIDX` archives (`.megidx`, optionally encrypted `.mgd`) | `parsers.py` |
| MIDI (`.mid/.kar`) playback with lyrics, GS/XG sysex, transpose, tempo, mute-per-channel | `audio.py`, `parsers.py` |
| MP3/MTV playback with VLC, A/V sync, tempo stretch | `audio.py` (`MP3Player`), `megaoke.pyw` (`VideoWorker`) |
| Animated lyric renderer (vanbasco-style 2-line / 4-line, ruby, romanization, transitions) | `ui_painter.py`, `ui_painter_4lines.py`, `ui_overlays.py` |
| Scoring screen (4 themes), ranking, mic-based scoring | `scoring.py`, `megaoke.pyw` |
| LED dot-matrix / marquee displays, projector mode, overlays | `dotmatrix_display.py`, `dotmatrix_marquee.py`, `marquee_overlay.py` |
| Queue + "tickets" + peso voucher credits (P10/P15) — the money side | `queue_manager.py`, `credits.py` |
| Smart Link: phone remote over WebSocket (JSON + binary opcodes) | `remote_server.py`, `remote_protocol.py`, `remote_actions.py` |
| Single-instance CLI/IPC (`-playsong`, `-rsv`, `-keyup`, `-kill`, …) | `cli_args.py` |
| Licensing / activation (currently a **dev stub**) | `licensing.py` |
| Diagnostics, in-app log, crash reporter with email | `diagnostics.py` |
| Anti-piracy check against Wine-on-Android (Winlator/Termux/JoiPlay) | `anti_emulator.py` |
| Operator voucher generator (separate Tkinter tool, **not** part of the player) | `code_generator_gui.py` / `.pyw` |

**Size:** ~**44,100 hand-written lines** across 31 source files (30 `.py` + `megaoke.pyw`), plus a generated Qt resource module (`resources_rc.py`) of **332,795 lines** (~5 MB of embedded PNG/ICO data). Effective total ≈ 377k lines.

---

## 2. Current repository and historical snapshot

The earlier inventory below describes the original flat source tree. The current
repository has a `megaoke/` package, Git, `requirements.txt`, `assets/`, `tests/`,
and verification tools under `tools/`. Native Qt handles audio and audible video
when VLC is unavailable; OpenCV handles muted backgrounds. The latest behavior,
cleanup decisions, and validation are recorded in [docs/REFACTOR_AUDIT.md](docs/REFACTOR_AUDIT.md).

Historical inventory, retained for packaging context:

| Fact | Value |
|---|---|
| Entry point | `megaoke.pyw` (pythonw / windowed — no console) |
| Second entry point | `code_generator_gui.pyw` (operator tool, Tkinter, standalone) |
| Python seen in caches | **3.11** (this folder), 3.11 + 3.13 in the older `megaoke15` copy |
| Build files | **none** — no `.spec`, no `.iss`, no `build.ps1`, no `.github/` |
| Dependency manifest | **none** — only `install first b4 operating.txt` with a single unpinned `pip install` line |
| Assets folder | **not in this folder** (see §11) |
| Tests | **none** |
| VCS | no `.git` |
| Older distribution found nearby | `E:\Documents\karaoke_data\Mega_oke_files\megaoke15` → **v24.1.67** (source-flat layout + `Sound/`, `signal/`) |
| Third-party payloads already collected | `Mega_oke_files\{88emu, loopMIDISetup_1_0_16_27}` + `bass.dll`, `bassmidi.dll` |

So: current `megaoke_latestVer` is the **newest source (27.3.67)**, `megaoke15` is the **previous shipped build (24.1.67)**. Keep the old one — it is the closest thing you have to a working reference deployment.

---

## 2.5 Layout after the modular refactor (v27.3.71)

`megaoke/app.py` was reduced from ~9,437 lines to ~2,567 lines by extracting
cohesive workers, overlays, and feature mixins into their respective packages:

| Package | Modules |
|---|---|
| `megaoke/` | `__init__` (`__version__ = "27.3.71"`), `__main__`, `app.py` (`KaraokeApp` window shell, keybindings, shutdown & startup) |
| `megaoke/core/` | `config` (**Qt-free**: paths, constants, `HAVE_MIDO`/`HAVE_VLC`), `paths`, `settings_store`, `settings_mixin` (`SettingsMixin`), `session_cache`, `utils`, `licensing`, `credits`, `romanizer`, `anti_emulator` |
| `megaoke/db/` | `parsers`, `locate`, `workers` (`SearchWorker`, `SongLoaderWorker`, search normalization), `library_mixin` (`SongLibraryMixin`: MEGIDX/MGD loading, user content scan, song CRUD) |
| `megaoke/karaoke/` | `queue` (`QueueManager` + atomic `save_queue_atomic`/`load_queue_safe`), `queue_mixin` (`QueueControllerMixin`), `playback_mixin` (`PlaybackEngineMixin`), `music_box_mixin` (`MusicBoxMixin`), `coin_mixin` (`CoinVoucherMixin`), `scoring_mixin` (`ScoringRankingMixin`), `lyrics_sync`, `tempo_utils`, `chord_detector` |
| `megaoke/media/` | `audio`, `bassmidi`, `video` / `video_cv` / `qt_media`, `bg_media_mixin` (`BackgroundMediaMixin` + `CameraWorker`, recursive BGV/image scanning), `bgv_folders`, `vlc_runtime`, `ports`, `midi_devices`, `capabilities` |
| `megaoke/services/` | `cli_args`, `diagnostics`, `remote/{server,protocol,actions}`, `remote_mixin` (`RemoteControlMixin`) |
| `megaoke/ui/` | `overlay_manager` (`SecondaryWindowManager`: fade, 10s auto-dismiss, click-outside, transition cleanup), `search_mixin` (`SearchOverlayMixin`), `playback_controls`, `painter`, `painter_4lines`, `overlays`, `dialogs`, `help_dialog`, `setup_screen`, `scoring`, `dotmatrix_display`, `dotmatrix_marquee`, `marquee_overlay`, `changelogs`, `database_prompt`, `panel_theme` |
| `megaoke/resources/` | `resources_rc` (generated) |

Also gone: every `from config import *` (14 of them) and the ~40 dead Qt
re-exports inside `config.py`. `megaoke.pyw` at the repo root is now a 6-line
launcher. Verification lives in `tests/` (81 tests) plus
`tools/smoke_ui.py` (offscreen `KaraokeApp` construction); run both with
`tools\run_checks.cmd`.

---

## 3. Startup sequence (exact order)

```
megaoke.pyw  (module import time)
 ├─ os.environ["QT_MULTIMEDIA_PREFERRED_PLUGINS"] = "windowsmediafoundation"
 ├─ SetProcessDpiAwareness(1)
 ├─ megaoke.media.vlc_runtime.prepare()   ← runs BEFORE the vlc import; resolves
 │                                          vlc/ dir, unzips plugins.zip, sets
 │                                          PYTHON_VLC_LIB_PATH / VLC_PLUGIN_PATH / PATH
 ├─ import vlc, cv2 (optional)
 ├─ from megaoke.core import config; megaoke.db.parsers; megaoke.media.audio;
 │  megaoke.ui.dialogs / painter (explicit names only — no wildcards)
 ├─ megaoke.ui.setup_screen.install_setup_screen, licensing.LicenseManager,
 │  megaoke.services.remote.server, …
 └─ main() → _main_inner()
     1. anti_emulator.is_android_emulated()  → sys.exit(0) if Wine-on-Android
     2. cli_args.handle_cli()                → 2nd instance forwards to IPC :17171
     3. read gpu_render_mode from SETTINGS_PATH (assets/icons/settings.json)  ← legacy path
     4. QT_OPENGL + per-user DirectX GPU preference (HKCU)
     5. QApplication + HiDPI attributes
     6. diagnostics.install_global_exception_hook()
     7. LicenseManager.check_license_status()  → stub: always 'VALID'
     8. mido.get_output_names()  (MIDI warm-up)
     9. splash from :/icons/splash.png, version text painted on it
    10. KaraokeApp()                            ← builds the whole UI (~7.7k lines)
    11. try_auto_load_idx_folder()              ← loads .megidx song DB
    12. play_intro()                            ← intro.mid / intro.mp3
    13. start_ipc_server(win)  → asyncio TCP 127.0.0.1:17171
    14. show / showMaximized / showFullScreen  per settings['startup_behavior']
    15. app.exec_()
```

---

## 4. Module map

| Module | LOC | Role | Talks to |
|---|---:|---|---|
| `ui_dialogs.py` | **9,902** | Every dialog/window: full Settings (hundreds of widgets), Activation, Diagnostics, Changelog, RemoteControlWindow, ProjectorVoucherBox/SearchPanel, volume/VFD widgets, camera + MIDI enumeration threads | config, audio, licensing, diagnostics, changelogs, dotmatrix, bassmidi |
| `megaoke.pyw` | **8,712** | `KaraokeApp(QWidget)` — **216 methods** (239 `def`s in the file incl. worker classes): UI build, key handling, search, queue, playback orchestration, BGV/camera/video, scoring, coin/voucher, DB load/save/import, remote dispatch, 4 worker QThreads | everything |
| `ui_painter.py` | **6,557** | Frame renderer: lyrics, fades, glow, metadata, queue panel, search overlay, idle screen, countdown sprites | config, ui_overlays, ui_painter_4lines, scoring, romanizer |
| `bassmidi.py` | **2,993** | Self-contained BASS+BASSMIDI synth via `ctypes` (dual 16-ch stream, EQ/reverb/chorus/compressor), + its own settings dialog | PyQt5 (lazy), bass.dll, bassmidi.dll |
| `ui_overlays.py` | 2,054 | Overlay style engine (text/image/clock/legacy renderers) | config, ui_painter (TYPE_CHECKING only) |
| `k_setup.py` | 1,933 | Neon "Setup Screen" overlay rendered inside the painter (80+ settings cycled with keys/remote) | config, audio, bassmidi |
| `parsers.py` | 1,859 | MEGIDX format, AES-encrypted `.mgd`, MIDI/KAR parse, lyric fragments, chord track, charset decode | config, utils, romanizer, tempo_utils, Crypto |
| `dotmatrix_display.py` | 1,253 | LED matrix widget (block font raster, palettes) | dotmatrix_marquee |
| `audio.py` | 1,062 | `MidiPlayerThread` (mido out, dual-port, GS reset, tempo/transpose), `MP3Player` (VLC + tempo stretch), `SFXPlayer` (QMediaPlayer), `MidiSFXPlayer` | config, mido, vlc, bassmidi, PyQt5.QtMultimedia |
| `diagnostics.py` | 1,059 | Singleton logger → `~/Documents/MegaOke/megaoke_log.txt`, DiagnosticDialog, crash report + email | config, audio, licensing |
| `scoring.py` | 1,024 | 4 score themes (Default/New/Lotto/Mega), count-up animations, digit slot machine | PyQt5.QtGui only |
| `remote_protocol.py` | 582 | Binary opcode codec for phone↔PC (clock anchor, line flips, score, DB) | remote_actions |
| `chord_detector.py` | 506 | Real-time chord detection from MIDI note stream | — |
| `lyrics_sync.py` | 436 | Builds song dictionary + 2/4-line flip state | — |
| `remote_actions.py` | 412 | Action registry (decorator-based dispatch) | — |
| `tempo_utils.py` | 399 | Tempo map, tick↔ms, BPM at tick | — |
| `ui_painter_4lines.py` | 386 | 4-line lyric variant | config |
| `cli_args.py` | 356 | argv parse + IPC client/server | diagnostics |
| `queue_manager.py` | 312 | Queue entries, shuffle/repeat modes | — |
| `credits.py` | 308 | Voucher codes (HMAC), tickets, balance → `~/megaoke_credits.json` | — |
| `remote_server.py` | 295 | asyncio WebSocket server on **:48080** in a QThread | websockets, remote_protocol |
| `config.py` | 272 | **Global hub**: paths, extension lists, `mido` import + monkey-patch, `HAVE_MIDO`/`HAVE_VLC`, Qt re-exports | PyQt5, mido, vlc |
| `utils.py` | 260 | `ByteStream`, `VietnamCode` (VNI-WIN), language→encoding table, `translate_text` | config |
| `marquee_overlay.py` | 253 | Scrolling text overlay widget | — |
| `anti_emulator.py` | 235 | ARM/Android/Wine detection (4 heuristics) | ctypes, winreg |
| `code_generator_gui.py` | 220 | Operator voucher generator + PDF sheet | tkinter, credits |
| `changelogs.py` | 202 | Markdown→HTML changelog dialog | config |
| `dotmatrix_marquee.py` | 149 | Text rasteriser for the LED matrix | PyQt5.QtGui |
| `romanizer.py` | 85 | Tagalog-free romanization for ZH/KO/JA | pypinyin, korean_romanizer, pykakasi |
| `licensing.py` | **51** | ⚠️ **Dev stub** — always returns `VALID`, HWID is a constant | — |
| `resources_rc.py` | 332,795 | Generated Qt resource: 11 images (splash, logo, kara/crash/set/playlist/diag/midi/about/bassmidi icons) | PyQt5 |

**Concentration:** the top 3 files are **25,171 lines (57%)**; top 5 = 66%. `KaraokeApp` alone is ~7,700 lines (lines 798–8501) with 216 methods — that is the real "monolith" in the architectural sense, independent of packaging.

---

## 5. Layered view

```
┌──────────────────────────────────────────────────────────────────────┐
│  ENTRY / BOOTSTRAP      megaoke.pyw (VLC bootstrap, splash, license) │
├──────────────────────────────────────────────────────────────────────┤
│  UI / PRESENTATION      ui_dialogs · ui_painter · ui_overlays        │
│                         k_setup · dotmatrix* · marquee · scoring     │
│                         ↑ all driven by KaraokeApp (god object)      │
├──────────────────────────────────────────────────────────────────────┤
│  DOMAIN / STATE         queue_manager · lyrics_sync · tempo_utils    │
│                         chord_detector · credits · remote_actions    │
├──────────────────────────────────────────────────────────────────────┤
│  MEDIA / IO             audio.py (VLC, mido, QtMM) · bassmidi.py     │
│                         parsers.py (MEGIDX/MIDI/AES)                │
├──────────────────────────────────────────────────────────────────────┤
│  SERVICES               remote_server (ws:48080) · cli_args (ipc:17171)│
│                         diagnostics (log/crash) · changelogs          │
├──────────────────────────────────────────────────────────────────────┤
│  PLATFORM / CONFIG      config.py (wildcard hub) · utils · licensing │
│                         anti_emulator · resources_rc                 │
└──────────────────────────────────────────────────────────────────────┘
```

**Coupling pattern that matters for you:** every layer does `from config import *`, and `config.py` re-exports ~30 PyQt5 classes plus `QMediaPlayer`. That means:

* you cannot import *any* subsystem without a working `PyQt5` + a display-ish environment;
* `config.py` is imported by `bassmidi` (comment says "same convention"), `diagnostics`, `audio`, `parsers`, `utils`, `k_setup`, `ui_*` — it is the de-facto global namespace;
* names like `SETTINGS_PATH`, `FONT_DIR`, `HAVE_VLC` leak into modules that only need one constant.

Circular-ish edges exist but are survivable only because of *lazy imports inside functions* (`from bassmidi import …` inside methods, `from ui_overlays import …` inside draw code, `from PyQt5… import` inside dialog bodies). Do not "clean up imports" casually — that laziness is load-bearing.

---

## 6. Threads, timers, sockets

| Worker | Type | Job |
|---|---|---|
| `MidiPlayerThread` | `threading.Thread` | Schedules MIDI events, tempo map, transpose/mute, GS reset on start/stop |
| `VideoWorker` | `QThread` + VLC video callbacks | Decodes BGV/MTV → `QImage` frames (60 fps target) |
| `mtv_bgv_thread` | second `VideoWorker` | Per-song synced background (`<idx_folder>/mtvbgv/<code>.mp4`) |
| `CameraWorker` | `QThread` + OpenCV | Live camera background |
| `SearchWorker` | `QThread` | Fuzzy search across the in-RAM database |
| `SongLoaderWorker` | `QThread` | Async song load (keeps UI responsive) |
| `RemoteThread` / `RemoteServerWorker` | `QThread` + asyncio loop | WebSocket server :48080, broadcast state at ~heartbeat |
| IPC server | asyncio (via `cli_args`) | 127.0.0.1:17171 command socket |
| `QTimer` (16 ms) | main thread | `update_ui()` — the master animation clock |

Ports used: **48080** (remote, bind 0.0.0.0) and **17171** (IPC, loopback). Both are hardcoded → firewall prompt on first run is expected; installer should pre-authorise or document it.

---

## 7. Data & file layout

### 7.1 Paths the code resolves

| Path | Content | Writable needed |
|---|---|---|
| `APP_ROOT/assets/` | `icons/` (PNG, `intro.mid`, `intro.mp3`, `arrow.gif`, `logo*`, `boy/girl/duet.png`), `index/` (song DB), `BGV/`, `mtv/`, `sounds/` (SFX), `fonts/DS-DIGII.TTF`, `sf2/` (soundfont) | **install dir** |
| `APP_ROOT/assets/icons/settings.json` (`SETTINGS_PATH`) | legacy settings file — **only read** once, for `gpu_render_mode` | install dir (read) |
| `~/megaoke.json` | **the real settings file** (`config_path()`), ~160 keys | user profile |
| `~/bassmidi_config.json` | soundfont + DSP/audio config | user profile |
| `~/megaoke_credits.json` | balance / tickets / redemption history | user profile |
| `~/Documents/MegaOke/megaoke_log.txt` + `megaoke_log_crash_*.txt` | logs, crash dumps | user profile |
| `<idx_folder_path>` (default `C:/songfilepack`) | `.megidx` / `.mgd` DB + `mtvbgv/` | configurable, often a second drive |
| `%TEMP%/mgcache_*` (`mgoka.dat`, `mgokb.dat`, …) | decrypted per-song MIDI/MP3 temp files, hidden attribute | temp |
| `APP_ROOT/assets/{BGV,mtv}` | background video folders | install dir |

### 7.2 The hardcoded-path problem (important)

`load_config()` bakes **absolute `C:/Program Files/Megaoke/...` paths** into the defaults:

```python
'countdown_sprite_4': 'C:/Program Files/Megaoke/assets/s04.png',   # ×4
'background_images': ["C:/Program Files/Megaoke/assets/bg1.jpg", …] # ×3
'numbersound_path': 'C:/Program Files/MegaOke/assets/sound',        # note: sound, not sounds
```

Consequences:
* install anywhere else (or per-user `%LOCALAPPDATA%`) → countdown sprites, default backgrounds and number sounds silently missing;
* `numbersound_path` points at `assets/sound` while `config.PLF_DIR` is `assets/sounds` — two different folders for SFX; whoever ships assets must know this;
* a fresh `~/megaoke.json` is created on first save from these defaults, so the wrong paths then **persist**.

### 7.3 Read-only install dir vs writable data

`ui_dialogs.py:8889` literally documents it:

> `# NOTE: SETTINGS_PATH points to Program Files (read-only on most systems)`

The app *mostly* writes to the user profile already (good), but `config.ensure_krk_structure()` still tries `os.makedirs` inside `APP_ROOT/assets`, and `resources_rc`/QSS expects `assets/` next to the EXE. That is the main reason a `Program Files` install is only *accidentally* working today.

---

## 8. Third-party dependencies (the part you asked about)

### 8.1 Python packages

**Hard requirements** (app is degraded or broken without them):

| Package | Import name | Why it is needed | Version note |
|---|---|---|---|
| `PyQt5` | `PyQt5` | Entire UI, QtMultimedia for SFX, Qt resources | 5.15.11 (Qt 5.15.2 — same as `resources_rc.py` was generated with) |
| `python-vlc` | `vlc` | **All** media: MP3 songs, BGV videos, MTV | 3.0.21xxx, must match the **libvlc 3.0.x** runtime — the code uses the VLC 3 `video_set_callbacks` API, **not** VLC 4 |
| `mido` | `mido` | Reads `.mid/.kar`, enumerates & opens MIDI outputs | 1.3.x |
| `pycryptodome` | `Crypto` | AES for encrypted `.mgd` song DBs | 3.21.x (only needed if DB is encrypted, but treat as required) |

**Optional with graceful fallback** (code catches `ImportError` and disables the feature):

| Package | Import name | Feature lost if missing | Where |
|---|---|---|---|
| `opencv-python` | `cv2` | Camera background mode | `megaoke.pyw`, `ui_dialogs.py` |
| `websockets` | `websockets` | Smart Link phone remote | `remote_server.py` |
| `pygrabber` | `pygrabber` | Friendly camera names in Settings | `ui_dialogs.py` |
| `WMI` | `wmi` | Camera enumeration fallback | `ui_dialogs.py` |
| `pypinyin` | `pypinyin` | Chinese romanization (pinyin/ruby) | `romanizer.py` |
| `korean-romanizer` | `korean_romanizer` | Korean romanization | `romanizer.py` |
| `pykakasi` | `pykakasi` | Japanese romanization | `romanizer.py` |
| `tkinter` | stdlib | **Only** `code_generator_gui.pyw` (operator tool) | not needed in the player EXE |

**Not needed but often assumed:** `python-rtmidi`. `mido` can use its own `win32` backend (pure ctypes → winmm). Your install note only lists `mido`; that works, but if device enumeration is unreliable on a target machine, installing `python-rtmidi` and forcing `MIDO_BACKEND=mido.backends.rtmidi` is the escape hatch. Verify per machine with `mido.get_output_names()`.

### 8.2 Native DLLs (must match Python bitness)

| Binary | Location in repo | Loaded by | Notes |
|---|---|---|---|
| `bass.dll` | repo root | `bassmidi._load_bass_libs()` (ctypes) | un4seen BASS, free for non-commercial; **commercial use needs a licence** |
| `bassmidi.dll` | repo root | same | BASSMIDI add-on, same licence caveat |

Search order: `APP_ROOT` → `sys._MEIPASS` → `ctypes.util.find_library`. So they must sit **next to the EXE** (onedir) or be bundled as data (onefile). 64-bit Python needs 64-bit DLLs — check before you package.

### 8.3 External programs / services (this is where VLC, 88emu and loopMIDI fit)

| Dependency | Required? | What it does for MegaOke | Shipping consideration |
|---|---|---|---|
| **VLC 3.0.x runtime** (`libvlc.dll`, `libvlccore.dll`, `plugins/`) | **Yes** — MP3 + all video | `python-vlc` is only a binding; without libvlc, `HAVE_VLC=False` and everything except MIDI dies | You can bundle: put `vlc/` next to the EXE — `megaoke.media.vlc_runtime.prepare()` prefers `APP_ROOT/vlc/libvlc.dll` and extracts `plugins.zip`. VLC is **LGPL/GPL** → include licence text, keep it a separate folder |
| **Soundfont `.sf2/.sf3/.dls`** | **Yes for the default path** | Software synth (`Soundfont (BASSMIDI) Port 0/1`) — zero external apps, no driver, no admin | Soundfonts have their own licences; do not bundle a commercial one |
| **loopMIDI** | **No longer required** | Virtual MIDI cable used *only* when routing to an external module / emulator | Kernel driver → admin + reboot. Not shipped by the installer any more; if a saved port disappears, `midi_devices.resolve_output_name()` falls back to BASSMIDI and logs it |
| **88Emu** (`88emuPlayer.exe`, `88EmuCli.exe`) | **Optional** | Roland Sound Canvas **SC-88/SC-88Pro** emulator — alternative sound source for venues that want it | **GPLv3**; ships *no ROMs* (operator's responsibility). Windows build has no virtual MIDI ports → would still need loopMIDI |
| **Microphone** | Only for "By MIC" scoring | Score accuracy | hardware |
| **Display / projector** | For projector mode, dot-matrix | — | hardware |

### 8.4 The two MIDI chains (and why the external one is now optional)

**Default (shipped) — no external app, no driver:**

```
MegaOke ──► bassmidi.py (BASS + BASSMIDI + assets\sf2\<bank>.sf2) ──► speakers
```

The code's own defaults already point here (`Soundfont (BASSMIDI) Port 0/1`,
`dual_midi_port: True`), and it sends proper **GS Reset / GM System On** sysex, so
this is a first-class path rather than a fallback.

**Optional (venue choice) — the old chain:**

```
MegaOke  ──mido/winmm──►  "loopMIDI Port"  ──►  loopMIDI (kernel driver)
                                                    │
                                                    ▼
                                              88emuPlayer (SC-88Pro + ROMs) ──► speakers
```

This still works when selected in Settings, but it is no longer installed by
default: it needs a kernel driver (admin + reboot), a GPLv3 emulator, and ROM
images the operator must source. If the saved port has disappeared — driver
removed, emulator uninstalled, settings copied from another PC — `megaoke.media.
midi_devices.resolve_output_name()` quietly falls back to the BASSMIDI port and
logs the substitution instead of failing at song start.

### 8.5 OS APIs used (no installer action, just awareness)

`winmm` (via mido) · DirectShow/MediaFoundation (QtMultimedia SFX) · VLC's Direct3D/windowless output · OpenCV/DirectShow capture · WMI for camera names · `winreg` (GPU preference under `HKCU\…\DirectX\UserGpuPreferences`, autostart?) · `kernel32` (file attributes on temp dir) · DPI awareness.

---

## 9. Configuration system

* **~160 settings keys** with defaults inside `KaraokeApp.load_config()` (colors, fonts, layout, keybindings, scoring, MIDI, BGV, coin mode…).
* Persisted to `~/megaoke.json`; merged over defaults on load; `save_config()` flattens `QColor` → hex.
* `bassmidi` keeps its **own** config (`~/bassmidi_config.json`), separate lifecycle.
* `credits` keeps its **own** (`~/megaoke_credits.json`).
* Three config files + log dir = four writable artefacts per user; the installer/uninstaller must decide what survives an uninstall (recommend: keep them).
* Keyboard shortcuts are rebindable and stored in the same JSON (`key_*` keys) — the setup screen (`k_setup.py`) and the phone remote both drive the same settings dict.

---

## 10. What makes "monolith + setup.exe" non-trivial

Ranked by how much they will hurt:

| # | Risk | Why it matters | Fix direction |
|---|---|---|---|
| **R1** | **Install dir must be writable** (`assets/` created at runtime, legacy `SETTINGS_PATH`) | `Program Files` install → silent failures, UAC virtualization | Split `APP_ROOT` (read-only) vs `USER_DATA` (`%LOCALAPPDATA%\MegaOke`) in one `paths.py`; or install per-user |
| **R2** | **Hardcoded `C:/Program Files/Megaoke/...` defaults** (~8 keys) | Wrong paths forever after first save | Replace with `asset_path("s04.png")` helpers; add a one-time migration that rewrites old absolute paths |
| **R3** | **No dependency manifest / no pins** | Rebuilding in 6 months gives different wheels | `requirements.txt` (see this repo's new file) + `pip freeze` lock |
| **R4** | **`licensing.py` is a stub** | Any build you ship is "fully licensed" for free | Decide now: restore real licensing, or lean on `credits.py` vouchers only |
| **R5** | **VLC bootstrapping duplicated** in `megaoke.pyw:33` and `audio.py:55` with *different* rules (one extracts `plugins.zip`, one doesn't; one sets `PYTHON_VLC_LIB_PATH` to a **folder** vs a **dll path**) | Works by luck; fragile when frozen | One `vlc_setup.py`, called once, before `import vlc` |
| **R6** | **`resources_rc.py` = 332k lines** | PyInstaller/Nuitka compile time, ~5 MB in the EXE, slow cold start | Accept it for now (it works), or convert to `app.qrc` + `pyrcc5`/`rcc` and load externally |
| **R7** | **`KaraokeApp` god object** (216 methods) | Any change risks regressions; no unit-test seams | Do not refactor before shipping the installer; refactor after, behind the same public methods |
| **R8** | **`mido.checks.check_data_byte` global monkey-patch** | Needed for 8-bit "California/Hotdog" MIDI files; brittle across mido versions | Pin `mido==1.3.3`; add a startup self-test |
| **R9** | **`resource_path()` falls back to `os.path.abspath(".")`** | In plain-Python runs started from another cwd, resource lookups break | Only affects dev runs; frozen path is fine |
| **R10** | **`anti_emulator` exits silently (`sys.exit(0)`)** | It flags **any ARM64 Windows PC** (Snapdragon X, Surface Pro X…) as Wine-on-Android — a legit customer sees the app "not start" | Either accept (documented) or gate the ARM check behind a real Wine marker; a silent exit is undebuggable |
| **R11** | **Firewall prompts** on first run (48080) + SmartScreen (unsigned EXE) | Users think it's a virus | Inno Setup firewall rule; code-signing certificate |
| **R12** | **GPLv3 (88emu) + BASS commercial licence + VLC licences** | Bundling without notices = licence violation | Ship `THIRD-PARTY-LICENSES.txt`; keep 88emu optional/separate installer |

---

## 11. What is missing from this handover (checklist for you)

1. **`assets/` folder** — not present in `megaoke_latestVer`. Without it: no icon, no intro, no SFX, no fonts, no `index/` DB, no BGV/MTV. Look for it in `Mega_oke_files\*.rar` (`mega tech a.rar`, `megaoke15 coin - Copy.rar`) or on the machine you copied from (`C:\Program Files\MegaOke\assets` on the original karaoke PC). **This is the first thing to secure.**
2. **Real `licensing.py`** — the shipped one is a debug stub.
3. **Build recipe** — comments prove the previous dev used both PyInstaller *and* Nuitka; no config survived.
4. **Python version decision** — 3.11 vs 3.13 caches both exist; pin 3.11 for widest wheel support.
5. **`megaoke15` comparison** — treat v24.1.67 as the known-good behaviour reference; diff the two trees before changing anything (v27 has +915 lines in `megaoke` alone).
6. **`0scoring.py`** in the old folder looks like a disabled variant — do not copy it into a build.

---

## 12. Glossary (terms used throughout the code)

| Term | Meaning |
|---|---|
| **MEGIDX / `.megidx`** | Proprietary song-database container (header + blocks: songs, singers, languages, styles) |
| **`.mgd`** | AES-encrypted variant of the DB — read-only in the app (`_refuse_if_encrypted_db`) |
| **BGV** | Background video (looped, folder- or pool-based) |
| **MTV** | Per-song music video; `mtvbgv/<code>.<ext>` = synced background video |
| **Smart Link** | Phone remote (WebSocket) — JSON for control, binary opcodes for timing/lyrics |
| **Coin mode / voucher** | Pay-per-song: P10 → 2 songs, P15 → 4 songs, HMAC voucher codes |
| **Ticket** | A redeemed voucher with its own remaining-song count |
| **GS Reset / GM System On** | Roland/Yamaha sysex sent before a song so the synth starts clean |
