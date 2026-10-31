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

Requires `assets\` next to the repo root (`assets\icons`, `assets\index`,
`assets\BGV`, `assets\mtv`, `assets\sounds`, `assets\fonts`, `assets\sf2`).
The app starts without it, but you get no icons, intro, SFX or song database.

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
tools/                 smoke test, import probe, operator voucher generator
tests/                 stdlib unittest suite
docs/                  architecture + plans; docs/reference for unshipped art
```

**Dependency rule:** `ui -> karaoke -> media/midi/db -> core`.
`core` imports nothing from the app; `ui` never imports `vlc`, `av` or `bass`;
no `from x import *` anywhere (enforced by a test).

---

## Checks

```
tools\run_checks.cmd
```

(No PowerShell execution-policy change needed. If you prefer PowerShell:
`powershell -ExecutionPolicy Bypass -File tools\run_checks.ps1`.)

Runs:

1. `python -m unittest discover -s tests -t .` — 81 tests: tempo maths, queue
   semantics, voucher ledger, encoding selection, MIDI compatibility, import
   graph/layout rules.
2. `python tools/smoke_ui.py` — builds the real `KaraokeApp` with Qt's
   `offscreen` platform and paints one frame. This is the gate that catches a
   broken `build_ui()`/`apply_settings()` chain.

The suite redirects `USERPROFILE`/`HOME` to a temp folder, so it never touches
your real settings, logs or credits.

---

## Where data lives

| Path | Content |
|---|---|
| `<repo or exe>\assets\` | icons, fonts, sounds, sf2, index, BGV, mtv (read-only) |
| `~\megaoke.json` | user settings (~211 keys) |
| `~\bassmidi_config.json` | soundfont / BASS audio config |
| `~\megaoke_credits.json` | voucher tickets and balance |
| `~\Documents\MegaOke\megaoke_log.txt` | log + crash dumps |
| `<idx_folder_path>` (default `C:/songfilepack`) | song database + `mtvbgv/` |

Known carry-over: some settings defaults still hold absolute
`C:/Program Files/Megaoke/...` paths. See `PACKAGING_PLAN.md` §P2.

---

## Docs

| File | Purpose |
|---|---|
| [ARCHITECTURE.md](ARCHITECTURE.md) | module map, dependency matrix, risks |
| [PACKAGING_PLAN.md](PACKAGING_PLAN.md) | turning this into a signed Setup.exe |
| [REPLATFORM_PLAN.md](REPLATFORM_PLAN.md) | dropping VLC / loopMIDI / 88emu, media seams |

---

## Operator tool

`tools/code_generator_gui.py` generates voucher codes + a printable PDF sheet.
It reuses `megaoke.core.credits`, so codes always match the player. Keep it off
customer-facing machines.
