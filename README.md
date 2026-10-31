# MegaOke

Coin-operated karaoke player for Windows: MEGIDX song database, MIDI/MP3/MTV
playback, animated lyrics, scoring, queue + voucher credits, and a phone remote
("Smart Link").

Version: **27.3.67** (single source: `megaoke/__init__.py`).

---

## Quick start (from source)

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements.txt
python -m megaoke          # or double-click megaoke.pyw
```

The `.venv` in this repo was created with `--system-site-packages`, so it works
immediately on a machine that already has the dependencies installed. On a fresh
machine drop that flag and run the `pip install` above.

Requires `assets\` next to the repo root (`assets\icons`, `assets\index`,
`assets\BGV`, `assets\mtv`, `assets\sounds`, `assets\fonts`, `assets\sf2`).
The app starts without it, but you get no icons, intro or SFX.

## First run: the song database

A database is a folder containing `megidx.idx` (or `*.idx` / encrypted `*.mgd`)
plus the binary pack `megmid`. It normally lives on its own drive, not next to
the program.

* If no folder is configured — or the configured one has no index — the app
  shows **"Find your song database"** with three choices:
  **Browse for folder…**, **Import MIDI files…**, or **Continue without songs**.
* Choosing a folder that has no index offers to create one and import your MIDI
  files (same flow as `F10`).
* Settings → Song Database (`F9`) can change the folder later; `F10` adds songs.

If the app still says "no database", check the folder with:

```powershell
python tools\db_probe.py "E:\Documents\karaoke_data\xts deluxe"
```

It prints exactly which files were picked and how many songs parse.

---

## Layout

```
megaoke/
  __main__.py          python -m megaoke
  app.py               KaraokeApp (window, wiring, input) + main()
  core/                paths (APP_ROOT resolver), config (paths/constants),
                       utils, licensing, credits, romanizer, anti_emulator
                       <- no Qt, no UI
  db/                  parsers: MEGIDX / encrypted .mgd / MIDI + lyric parse
  karaoke/             queue, lyrics_sync, tempo_utils, chord_detector
  media/               audio (MIDI + MP3 player), video (VLC frames),
                       bassmidi synth, vlc_runtime, ports, midi_devices
  services/            remote/ (websocket server, protocol, actions),
                       cli_args (IPC), diagnostics (log + crash dialog)
  ui/                  painter, overlays, dialogs, setup_screen, scoring,
                       dotmatrix_*, marquee_overlay, changelogs
  resources/           generated Qt resources (icons, splash)
megaoke.pyw            thin launcher (double-click / pythonw)
tools/                 smoke test, db probe, import probe, voucher generator
tests/                 stdlib unittest suite
docs/                  architecture + plans; docs/reference for unshipped art
```

**Dependency rule:** `ui -> karaoke -> media/midi/db -> core`.
`core` imports nothing from the app; `ui` never imports `vlc`, `av` or `bass`;
no `from x import *` anywhere (enforced by a test).

---

## Vouchers (coin mode)

The payer-facing side of the app. It ships **off** in the saved settings you were
given (`"coin_mode_enabled": false`), which is why no voucher UI was visible.

| What | Where |
|---|---|
| Coin Mode vs Free Mode | **Ctrl+F2**, or Settings (`F9`) → *"Coin Mode (vouchers required — uncheck for Free Mode)"* |
| Enter a code | **Ctrl+V** on the idle screen (rebindable), then type the 6 characters and press **Enter**. At 0 credits you can also just start typing. |
| Choose which ticket pays | **Ctrl+T** cycles Auto → #1 → #2 … |
| Code tiers | `megaoke/core/credits.py` → `TIERS`: **A = ₱10 → 2 songs**, **B = ₱15 → 4 songs** |
| Ledger | `~/megaoke_credits.json` (tickets, balance, every redeemed code — a code can never be redeemed twice) |
| Code generator | `python tools\code_generator_gui.py` — operator tool (Tkinter), makes codes + a cut-out PDF sheet. Keep it off the karaoke PC. |
| Quick codes (CLI) | `python -m megaoke.core.credits A -n 10` — reference implementation at the bottom of `credits.py`; also the spec to port to a standalone exe |

`SECRET_KEY` in `megaoke/core/credits.py` is still the placeholder
`CHANGE-ME-…`. Change it before going live (the generator imports the same
module, so both sides stay in sync). Note this is obscurity, not strong
licensing: anyone with the machine can read the key.

---

## Video & audio backends (VLC is optional)

| What | Backend | Install needed |
|---|---|---|
| Background video / MTV / per-song video frames | VLC if libvlc can actually start, otherwise **OpenCV** (`cv2`, already in `requirements.txt`) | **none** — video works without VLC |
| A video's own audio track, and MP3 / intro audio | VLC when usable, otherwise native Qt/Windows media | no VLC installation required; file support depends on Windows codecs |

The decoder is chosen at runtime (`megaoke/media/capabilities.py`): a broken VLC
install (e.g. a `libvlc.dll` without its `plugins` folder) is skipped instead of
being trusted. `video_cv.py` decodes with OpenCV and is silent by design;
background videos are muted anyway.

VLC remains optional for additional codecs and left/right vocal-channel routing.
The native Qt fallback uses stereo when channel routing is unsupported.

Search, Settings, and Up next stay available at the top right. Click another
button to switch directly without closing the current panel first. Up next has
two playback buttons: Play/Pause and single-click Skip. F1 opens the larger
getting-started guide, which also appears on first use. Tap Space to play/pause;
holding Space for three seconds skips one song with a cancellable countdown.
Letters and quick Space taps type normally in Search.

Up next supports drag-and-drop reordering, ↑/↓ move buttons (Alt+Up/Down), and
removal of the selected reservation. The next song is underlined. Successful
reservations show a brief message with the song title. Manual Skip/Stop is blocked
during the final ten seconds so the song and automatic queue handoff can finish;
Play/Pause remains available. The pause badge sits below the song numbers.

Session caches live outside the project in writable user storage, with fallbacks
when Documents is protected. Test and smoke-test profiles stay in `.pir_tmp/verification`.

Check whether a specific clip can be decoded:

```powershell
python tools\video_probe.py                 # folders from your settings
python tools\video_probe.py "E:\Videos"     # or a folder you name
```

---

## Checks

```
tools\run_checks.cmd
```

(No PowerShell execution-policy change needed. If you prefer PowerShell:
`powershell -ExecutionPolicy Bypass -File tools\run_checks.ps1`.)

Runs:

1. `python -m unittest discover -s tests -t .` — 107 tests: tempo maths, queue
   semantics, voucher ledger, encoding selection, MIDI compatibility, database
   folder recognition, first-run dialog, media contract, import graph/layout rules.
2. `python tools/smoke_ui.py` — builds the real `KaraokeApp` with Qt's
   `offscreen` platform and paints one frame. This is the gate that catches a
   broken `build_ui()`/`apply_settings()` chain.
3. `python tools/smoke_startup.py` — runs the **actual entry point**
   (`_main_inner`: splash, database attempt, intro, IPC server, show, event
   loop) offscreen and asserts the main window and first-run prompt appear.
   It exists because a bug inside `_main_inner` once slipped past gate 2.

The suite redirects `USERPROFILE`/`HOME` to a temp folder, so it never touches
your real settings, logs or credits.

---

## Where data lives

| Path | Content |
|---|---|
| `<repo or exe>\assets\` | icons, fonts, sounds, sf2, index, BGV, mtv (read-only) |
| `~\megaoke.json` | user settings (~211 keys). Fallbacks, in order: `%LOCALAPPDATA%\MegaOke\settings.json`, then `<repo or exe>\megaoke_settings.json`. The app says in the status bar which one it uses |
| `~\bassmidi_config.json` | soundfont / BASS audio config |
| `~\megaoke_credits.json` | voucher tickets and balance |
| `~\Documents\MegaOke\megaoke_log.txt` | log + crash dumps |
| `<idx_folder_path>` | song database (`megidx.idx` + `megmid`) and `mtvbgv/` |

Saved **background-video folders** are repaired at startup: if a folder like
`E:\Classic` no longer exists, the app looks for a directory with the same name
next to the song database (e.g. `E:\Documents\karaoke_data\Classic`), re-points
it, saves, and reports the change. Folders it cannot match are dropped and
named in the status bar instead of failing silently.

Known carry-over: some settings defaults still hold absolute
`C:/Program Files/Megaoke/...` paths. See `PACKAGING_PLAN.md` §P2.

---

## Docs

| File | Purpose |
|---|---|
| [docs/KEYBOARD_SHORTCUTS.md](docs/KEYBOARD_SHORTCUTS.md) | every shortcut: rebindable, fixed, search overlay, coin mode |
| [ARCHITECTURE.md](ARCHITECTURE.md) | module map, dependency matrix, risks |
| [PACKAGING_PLAN.md](PACKAGING_PLAN.md) | turning this into a signed Setup.exe |
| [REPLATFORM_PLAN.md](REPLATFORM_PLAN.md) | dropping VLC / loopMIDI / 88emu, media seams |

---

## Operator tool

`tools/code_generator_gui.py` generates voucher codes + a printable PDF sheet.
It reuses `megaoke.core.credits`, so codes always match the player. Keep it off
customer-facing machines.
