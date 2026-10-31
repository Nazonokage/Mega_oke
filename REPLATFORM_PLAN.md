# MegaOke — Replatforming Plan
## Drop VLC · Drop loopMIDI + 88emu · Clean the structure

> Companion to [ARCHITECTURE.md](ARCHITECTURE.md) (what exists) and [PACKAGING_PLAN.md](PACKAGING_PLAN.md) (how to install it).
> This doc answers: *can we remove the external dependencies, what replaces them, and how do we restructure without a big-bang rewrite?*
>
> **Progress (2026-10-31, round 2):** the *structure* half is done — package layout,
> explicit imports, Qt-free `core/config.py`, one path resolver (`core/paths.py`),
> one VLC bootstrap (`media/vlc_runtime.py`), the backend contract
> (`media/ports.py`) and MIDI-device failover (`media/midi_devices.py`), all gated
> by 81 tests + the offscreen UI smoke (`tools\run_checks.cmd`).
> loopMIDI/88emu are no longer part of the default install.
> The *engine* half (BASS/PyAV replacing VLC) is **not** done: it needs audio
> hardware to verify, so it stays behind the seam in §3.

---

## 0. Verdict

| Dependency | Drop it? | Replacement | Effort | Net result |
|---|---|---|---|---|
| **VLC** (150 MB runtime + plugins + LGPL/GPL payload + AV flags) | **Yes** — but only after the new backend is A/B tested | **FFmpeg decode (PyAV) → BASS mix/output** (BASS already ships in the repo) | 2–3 weeks | −100 MB installer, better lyric sync, tempo/pitch finally works, one audio engine |
| **loopMIDI** (kernel driver, admin, reboot) | **Yes, immediately** | Nothing — code already defaults to `Soundfont (BASSMIDI) Port 0` | 1–2 days + a soundfont | No driver, no admin, no reboot, tighter MIDI timing |
| **88emu** (GPLv3, no ROMs, operator must source them) | **Yes** | Same BASSMIDI synth + a good GS soundfont | included above | GPL/ROM risk gone from the installer |
| **Code structure** | **Yes, incrementally** | Ports & adapters around the media/MIDI boundaries; package split | 2–3 weeks, spread out | Testable seams, no `from config import *`, 9.9k-line files gone |

**Do not do these in one go.** Every phase below ends with a working app. You can ship the installer from [PACKAGING_PLAN.md](PACKAGING_PLAN.md) at M0 (still on VLC) and keep the replatforming for v28.

---

## 1. Part A — What VLC is actually doing

I traced every call. The dependency is much narrower than "media playback" — it is **two adapters**:

### 1.1 `MP3Player` (audio.py:799) — the public surface the app actually uses

| Used by | Member | Behaviour that must survive |
|---|---|---|
| song load | `load(path)`, `play()`, `pause()`, `stop()` | seek-to-0, volume re-applied after `play()` |
| mixer | `setVolume(0..100)` | independent of master volume; called on a 50/250 ms ramp |
| multiplex | `set_channel_mode("STEREO"/"LEFT"/"RIGHT"/"MIXED")` | **live** switch mid-song, no restart |
| tempo | `set_rate(ratio)` | tempo change **without pitch shift** (VLC `scaletempo`) |
| transpose | `set_transpose(semitones)` | ⚠️ currently a **no-op** (just re-sets the same rate) |
| lyric clock | `get_interpolated_ms()`, `mediaStatus()`, `media_player.duration()` | monotonic, interpolated, never runs backwards, ±600 ms clamp |
| clock/UI | `playback_time_ms`, `_playback_lock` | read directly by `current_play_time_ms()` |

**Found while tracing this:** `megaoke.pyw:8087` calls `self.mp3_player.is_playing()` — `MP3Player` has no such method (`is_playing` exists only on `MidiSFXPlayer`). So **`_is_song_playing()` raises `AttributeError` during MP3 playback** (e.g. when Ctrl+O toggles the ranking screen). Nobody noticed because `player_thread` short-circuits most paths. This is exactly the class of bug an explicit media interface prevents.

### 1.2 `VideoWorker` (megaoke.pyw:188) — what it must reproduce

| Requirement | Current mechanism | Why it matters |
|---|---|---|
| Raw frames → `QImage` | `video_set_callbacks` (RV32 lock/unlock/display) + `img.copy()` | painter composites video behind lyrics |
| Downscale | `max_height` from `video_resolution` preset, even dimensions | 4K BGV on a 480p machine |
| Loop | `input-repeat=65535` for single clip; manual advance for pools | F7 folder cycling fires "finished" between clips |
| **Audio (MTV)** | unmuted VLC audio, volume 0–100, channel 1/2/3/4 | music videos keep their audio; multiplex vocals |
| Pause/hold | `set_pause` on voucher screen (`hold_paused`) | music must stop while the customer types a code |
| Non-blocking teardown | `stop()` (blocking, worker thread) vs `request_stop()` (flag only) | joining VLC in the UI thread caused a visible stutter every song start — hard-won fix |
| Aspect | `w/h` from media tracks, fallback 1920×1080 | — |

Anything that replaces VLC must reproduce **all 12 behaviours above**, including the teardown split and the `copy()` on frames. That is where regressions live — not in the decoding.

---

## 2. Part A2 — Replacement options

### 2.1 Audio (MP3 / WAV / OGG / M4A / WMA / FLAC)

| Option | Formats | Tempo w/o pitch | L/R multiplex | Verdict |
|---|---|---|---|---|
| **BASS core** (already in repo) | mp3, wav, ogg (+ flac/aac via free plugins, **no wma**) | ❌ (`BASS_ATTRIB_FREQ` = pitch+tempo together) | via `bassmix` matrix or manual PCM | Good, but incomplete |
| **PyAV decode → BASS push stream** | **all** (FFmpeg) | via BASS_FX / SoundTouch on the stream | trivial in numpy | ✅ **recommended** |
| QtMultimedia `QMediaPlayer` | mp3/wav/… via WMF | ❌ pitch shifts | ❌ no channel routing | ❌ insufficient |
| `sounddevice` + own decoder | all | manual DSP | manual | ❌ more moving parts than BASS |

**Why PyAV-as-decoder + BASS-as-output is the right split:**

* `bass.dll` and `bassmidi.dll` are **already** in the repo and already loaded — you are not adding an engine, you are *using* the one you ship.
* BASS gives sample-accurate `BASS_ChannelGetPosition` → the lyric clock stops needing `600 ms` interpolation hacks. **This is a real, visible quality fix** for MP3 guide-track sync.
* MIDI (BASSMIDI) and MP3 share **one device and one mixer** → no exclusive-mode conflicts, no cross-app latency, master volume actually controls everything.
* Tempo *and* pitch (transpose) become possible — the current `set_transpose()` no-op can finally be implemented (`BASS_ATTRIB_TEMPO_PITCH`).
* Format coverage is **better than today** (FFmpeg decodes `.wma`, `.m4a`, `.flac`, everything).

Tempo/pitch engine, pick one:

| | Licence | Note |
|---|---|---|
| **BASS_FX** (`bass_fx.dll`) | free for non-commercial; **commercial licence required** | smallest integration; `BASS_FX_TempoCreate` + `BASS_ATTRIB_TEMPO*` |
| **SoundTouch** (LGPL, ctypes) | LGPL — shippable with notice | no extra licence fee, ~40 more lines of DSP glue, slightly worse quality than BASS_FX |

You already need a commercial **BASS** licence for the coin-op product; adding BASS_FX is usually the cheaper engineering path. Decide at M1.

### 2.2 Video

| Option | Audio in MTV | Formats | Dep size | Verdict |
|---|---|---|---|---|
| **PyAV** (FFmpeg wheels) | ✅ decode + push to BASS | all | ~45–60 MB + numpy | ✅ **recommended** |
| **OpenCV** (already optional) | ❌ none | most, weaker on wmv/vob | ~60 MB | ✅ if MTV audio is expendable |
| QtMultimedia + `QVideoProbe` | ✅ | WMF-dependent | 0 | ❌ flaky frame formats on Win |
| libmpv | ✅ | all | ~40 MB | ❌ another VLC-class native dep |
| FFmpeg CLI subprocess | ✅ | all | ~120 MB | ❌ process plumbing, no frame control |

**Recommended:** PyAV frame pump + **video audio pushed into the same BASS mixer** as the MP3 path. Video becomes just a frame source paced by `BASS_ChannelGetPosition` — one clock for lyrics, video, MIDI, score. That removes the entire class of "video drifts after pause/tempo change" bugs.

**Decision gate G1 — check your library before committing.** Count your song files by type (`.mid/.kar` vs `.mp3` vs `.mp4/.mtv`). If MTV-with-audio is a small share, ship **Tier 1** (BASS audio + OpenCV muted video) first and add MTV audio later.

---

## 3. Part A3 — Target media architecture

```
ui/                    (never imports vlc / av / bass — only the ports)
  └─ main_window, painter, dialogs
karaoke/
  └─ session (playback state machine: idle → load → play → score → next)
media/                 ← THE SEAM
  ├─ ports.py          AudioSource, VideoSource, PlaybackClock (Protocol)
  ├─ bass_engine.py    BASS_Init once, shared by synth + player + SFX
  ├─ av_decoder.py     PyAV: file/memory bytes → PCM frames & video frames
  ├─ bass_player.py    AudioSource impl: push stream, channel matrix, tempo/pitch
  ├─ av_video.py       VideoSource impl: frame thread → QImage
  └─ null_*.py         no-media fallbacks (headless / build without FFmpeg)
midi/
  ├─ synth_bassmidi.py (from bassmidi.py — driver half only)
  ├─ player.py         (from audio.py MidiPlayerThread)
  └─ devices.py        enumeration + bassmidi injection
```

The port is deliberately the *shape the app already uses*, so the first commit is a pure move:

```python
# media/ports.py
from typing import Protocol, Optional, Callable
from PyQt5.QtMultimedia import QMediaPlayer   # only for the EndOfMedia enum

class AudioSource(Protocol):
    def load(self, path: str) -> None: ...
    def play(self) -> None: ...
    def pause(self) -> None: ...
    def stop(self) -> None: ...
    def set_volume(self, vol: int) -> None: ...          # 0..100
    def set_channel_mode(self, mode: str) -> None: ...   # STEREO/LEFT/RIGHT/MIXED
    def set_rate(self, ratio: float) -> None: ...        # 0.5..2.0
    def set_pitch(self, semitones: float) -> None: ...   # NEW: real transpose
    def position_ms(self) -> float: ...                  # monotonic, sample-accurate
    def duration_ms(self) -> int: ...                    # -1 if unknown
    def status(self) -> QMediaPlayer.MediaStatus: ...
    def is_playing(self) -> bool: ...                    # ← fixes the AttributeError
    def close(self) -> None: ...

class VideoSource(Protocol):
    frame_ready: object        # pyqtSignal(QImage)
    def start(self) -> None: ...
    def request_stop(self) -> None: ...    # non-blocking, UI thread
    def join(self) -> None: ...            # worker thread only
    def set_paused(self, paused: bool) -> None: ...
    def set_volume(self, vol: int) -> None: ...
    def set_channel(self, ch: int) -> None: ...
```

Then `karaoke/session.py` owns a `MediaFactory` and the rest of the app stops caring which backend is live. A settings key (`media_backend = "bass" | "vlc"`) lets you A/B on real machines during M1–M3 — and deletes the flag at M4.

**One subtlety to design for now:** `bassmidi.BassMidiDriver` currently calls `BASS_Init` itself and frees it when the MIDI stream closes. Move `BASS_Init`/`BASS_Free` into `media/bass_engine.py` with refcounting, otherwise closing the MIDI device will kill MP3 playback. This is a 1-file refactor but it must happen *before* the BASS player is written.

---

## 4. Part B — Dropping loopMIDI + 88emu

This is the cheap win, and the code is already on your side:

```python
# megaoke.pyw load_config() defaults — already:
'midi_device':      'Soundfont (BASSMIDI) Port 0',
'midi_device_2':    'Soundfont (BASSMIDI) Port 1',
'dual_midi_port':   True,
```

So **the shipped default is already the no-loopMIDI path**. Your deployment switched to loopMIDI by hand; the installer just has to not do that.

### 4.1 What to change

1. Ship a **GM/GS soundfont** in `assets/sf2/` and point `bassmidi`'s default at `asset_path("sf2/<your>.sf2")` (today it's a hardcoded `C:/Program Files/...` path).
2. **Migrate saved devices:** existing machines have `midi_device = "loopMIDI Port"` (or `"88emu MIDI IN B"`) in `~/megaoke.json`. On first run of the new build, if the saved device is not in `get_output_names()` → silently fall back to `Soundfont (BASSMIDI) Port 0/1` and log it. Otherwise the karaoke machine boots silent and everyone blames the update.
3. Keep the `mido` external-device path exactly as is — venues with a real SC-88/hardware module must still be able to pick it from the dropdown.
4. Remove from the installer: `88emu\`, `redist\loopMIDISetup.exe`, the GPL-v3 notice for 88emu, the "run loopMIDI as admin" step, and the reboot instruction. (`PACKAGING_PLAN.md` §3/§6 get simpler.)
5. Update the About credits ("BGV driver made by VLC © VideoLAN" in `ui_dialogs.py:3937` and the "Check VLC" diagnostics button both go away at M5).

### 4.2 Soundfont choice (do this before you promise anything)

| Candidate | Licence | Size | Notes |
|---|---|---|---|
| **FluidR3_GS** | MIT (verify the exact GS redistribution terms) | ~30–60 MB trimmed | built for GS; safest licence story |
| FluidR3_GM | MIT | ~140 MB | too big for the installer, GM only |
| GeneralUser GS | free-to-use, **check commercial redistribution clause** | ~30 MB | good character, licence needs a read |
| Commercial GM/GS bank | paid | varies | cleanest legally, costs money |

Requirements: **GS variation banks + reverb/chorus** must work, because the app sends `GM System On` / `GS Reset` (`audio.py:416-438`) and karaoke MIDIs rely on GS patch variations. BASSMIDI maps CC0/CC32 bank selects and responds to those resets — verify on 10 real songs from the operator's library, not on one test file.

### 4.3 What improves / what risks

| ✅ Better | ⚠️ Risk |
|---|---|
| No kernel driver, no admin, no reboot | Sound character changes vs an SC-88Pro — **this is the product risk**, not a technical one |
| No 88emu (GPLv3, ROM legality, operator must source ROMs) | Two external apps' state (88emu settings, loopMIDI ports) disappear — nothing to keep in sync, but also nothing to tweak |
| MIDI + MP3 in **one** mixer, one clock, no cross-app latency | If the SF2 is weak on a specific instrument family, the operator will notice on their signature songs |
| MIDI keeps working when the customer's machine has no audio driver for external apps | SF2 adds 30–60 MB to the installer (acceptable) |

**Decision gate G2:** run a 30-song shoot-out (your top-requested songs) — 88emu SC-88Pro vs BASSMIDI+SF2. Keep notes per song. If >2 songs are unacceptable, keep an **optional "external device" mode** (already supported) and ship SF2 as the default; do not block the installer on this.

---

## 5. Part C — Cleaning the structure

### 5.1 Target tree

```
megaoke/
  __main__.py              # 30 lines: argv → bootstrap → App.run()
  app.py                   # wiring/context only; no drawing, no business rules
  core/
    paths.py               # APP_ROOT, USER_DATA, asset(), log_dir()
    settings.py            # defaults + load/save + migration (ONE source of truth)
    version.py             # single __version__ (title, splash, installer)
    errors.py
  media/                   # §3
  midi/                    # §3
  db/
    megidx.py              # format, AES, blocks (from parsers.py)
    midi_parse.py          # SMF/KAR + lyric fragments (from parsers.py)
    songs.py               # Song model + repository (load/save/import/edit/delete)
  karaoke/
    session.py             # playback state machine (today: ~2,000 lines inside KaraokeApp)
    queue.py               # from queue_manager.py
    lyrics.py              # lyrics_sync.py + tempo_utils.py
    chords.py              # chord_detector.py
    credits.py             # credits.py
  ui/
    main_window.py         # KaraokeApp, ~1,500 lines: wiring + input only
    painter/               # ui_painter, ui_painter_4lines, ui_overlays, dotmatrix*, marquee
    dialogs/               # settings/ (split by tab), activation, diagnostics, changelog, remote
    setup_screen.py        # k_setup.py
  services/
    remote/                # remote_server, remote_protocol, remote_actions
    ipc.py                 # cli_args
    logging.py             # diagnostics logger
    crash.py               # crash dialog + report
  platform/                # win32-only: dpi, gpu_pref, anti_emulator, camera_enum
  resources/
    app.qrc  →  resources_rc.py   (generated; keep out of review diffs)
tests/
  test_megidx.py  test_tempo.py  test_queue.py  test_credits.py  test_settings_migration.py
  test_media_ports.py     # fake AudioSource → session behaves
build/  megaoke.spec  megaoke.iss  version_info.txt
```

### 5.2 Dependency rule (enforce it, don't just document it)

```
ui ──► karaoke ──► media / midi / db ──► core
services ──► core                platform ──► core
```
* `core` imports **nothing** from the app (no Qt widgets, no vlc, no av).
* `media`/`midi`/`db` never import `ui`.
* `ui` never imports `vlc`, `av`, or `bass` — only ports.
* No `from config import *` anywhere (kill it in step 1; it is the root cause of "everything depends on everything").

Enforce with a 30-line test that AST-parses imports and fails on violations:

```python
# tests/test_import_rules.py
FORBIDDEN = {("ui", "vlc"), ("ui", "av"), ("core", "PyQt5.QtWidgets"), ("db", "ui")}
```
(A 30-line AST walker is enough; no extra dependency.)

### 5.3 Refactor order (each step leaves the app running)

| # | Step | Why first | Effort | Risk |
|---|---|---|---|---|
| 1 | `core/paths.py` + `core/settings.py`; delete wildcard imports | Kills the global namespace; unblocks everything else | 2 days | low |
| 2 | Move files into the package tree, **no logic changes** (git mv + fix imports) | Makes the rest reviewable | 1 day | low |
| 3 | `media/ports.py` + VLC adapters (`vlc_audio.py`, `vlc_video.py`) | Creates the seam while behaviour is identical | 2 days | low |
| 4 | `midi/`: split `bassmidi.py` (driver) from its 1,100-line settings dialog; extract `MidiPlayerThread` | 3k-line file → 3 files; enables shared BASS engine | 3 days | medium |
| 5 | `media/bass_engine.py` (refcounted `BASS_Init`) + `bass_player.py` | The real replatform | 4–6 days | **high** |
| 6 | `media/av_decoder.py` + `av_video.py` (frame pump, audio push) | Second half of replatform | 4–6 days | **high** |
| 7 | `karaoke/session.py`: pull playback state out of `KaraokeApp` | Makes the window testable; needed before deleting VLC | 5 days | medium |
| 8 | Split `ui_dialogs.py` (9.9k lines) by dialog; split Settings by tab | Pure mechanical, big readability win | 4 days | low |
| 9 | Delete VLC: `vlc/` payload, `setup_vlc_runtime`, `HAVE_VLC` gates, About credit, diagnostics button, `python-vlc` pin | The payoff | 0.5 day | low |

Steps 1–4 and 7–8 are **safe mechanical work** you can do while the VLC backend still ships. Steps 5–6 are the only ones that can break playback, and they are hidden behind the seam from step 3.

### 5.4 Tests worth writing *before* touching media (cheap, high value)

The codebase has zero tests. These five cover the parts the replatform will stress:

1. `test_settings_migration.py` — old `C:/Program Files/...` paths and `loopMIDI` device names get remapped; unknown keys survive.
2. `test_megidx.py` — parse a real `.megidx` + an encrypted `.mgd`; golden values for song count/first song.
3. `test_tempo.py` — `tick↔ms` round-trip on a multi-tempo MIDI.
4. `test_queue.py` — reserve/remove/shuffle/repeat invariants.
5. `test_media_ports.py` — a fake `AudioSource` drives `session` through play→pause→tempo→stop; asserts state transitions and that `is_playing()` exists on every implementation (the bug from §1.1 becomes impossible).

---

## 6. Part D — Milestones

| M | Ships | Deps after | Notes |
|---|---|---|---|
| **M0** | Installer as planned in [PACKAGING_PLAN.md](PACKAGING_PLAN.md) — **still VLC**, but loopMIDI/88emu optional | VLC + BASS + mido | Ship this first; it's a business win even if the replatforming slips |
| **M1** | BASS audio backend for MP3/intro/music-box behind `media_backend=bass` | VLC + BASS | A/B on 2 machines; keep VLC default |
| **M2** | loopMIDI + 88emu removed from installer, soundfont shipped, device migration | VLC + BASS | The cheap win — do it early |
| **M3** | PyAV video + MTV audio on BASS; `media_backend=bass` becomes default | VLC + BASS + PyAV | Biggest risk window |
| **M4** | Structure steps 1–4, 7–8 done; `media_backend` flag deleted | BASS + PyAV | Code review / onboarding win |
| **M5** | VLC deleted; installer −100 MB | BASS + PyAV | Done |

---

## 7. Part E — Risks & gates

| Risk | Gate / mitigation |
|---|---|
| Audio regression (seek/pause/loop/live channel switch) | G3: side-by-side harness — same song, VLC vs BASS, scripted play→pause→tempo→mpx→stop; compare position curve and audio |
| Video A/V drift (the current design has none because VLC does it) | Gate: MTV with lyrics overlay for 5 minutes, pause/resume ×10, tempo change mid-song |
| 1080p60 decode cost in Python | Measure `av` CPU on the karaoke PC; fall back to `video_resolution=720p` or OpenCV |
| SF2 sound character | G2 shoot-out (§4.3) |
| BASS_FX licence | Decide before M1; SoundTouch is the LGPL fallback |
| Big-bang temptation | Hard rule: no step may leave `main` un-runnable; every step ends with a build + smoke test |
| PyAV wheels on Python 3.11 | yes, `av==13.x` supports 3.11; pin it |

**What you gain at the end (worth putting on the box):**
* installer ~110 MB → no VLC folder, no plugin soup, fewer AV false positives;
* **lyrics sync on MP3 improves** (sample-accurate clock instead of interpolated);
* **transpose works on MP3/MTV** (today it's a stub) and tempo no longer chipmunks;
* one audio device, one mixer, one clock — MIDI, MP3, MTV, SFX;
* no kernel driver, no admin install, no reboot, no GPL/ROM baggage;
* `media/`, `midi/`, `db/`, `karaoke/` seams that a new hire can read in a day.

---

## Appendix — what I'd delete and what it costs

| Deleted | Lines / bytes | Replaced by |
|---|---|---|
| `setup_vlc_runtime()` (megaoke.pyw:33-80) + `audio._setup_vlc_path()` (audio.py:44-86) | ~120 lines, duplicated | nothing (PyAV/BASS need no path bootstrap) |
| `MP3Player` VLC body (audio.py:799-954) | ~155 lines | `media/bass_player.py` (~350 lines, incl. tempo/pitch) |
| `VideoWorker` VLC body (megaoke.pyw:188-398) | ~210 lines | `media/av_video.py` (~280 lines) |
| `vlc/` payload | ~150 MB installed | `av` wheel (~45–60 MB in `_internal`) |
| loopMIDI + 88emu | ~11 MB + driver | `assets/sf2/<bank>.sf2` (~30–60 MB) |
| `HAVE_VLC` branches, About credit, diagnostics "Check VLC" | ~40 lines | diagnostics "Check FFmpeg/BASS" screen |
| `python-vlc` pin | 1 line | `av`, `numpy` |
