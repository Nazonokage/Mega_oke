# MegaOke — Keyboard Shortcuts

**F1 shows this guide inside the app** (generated from your live bindings).

Two kinds of keys: **rebindable** (stored in your settings, edited in
**Settings → Key Shortcuts**) and **fixed** (handled directly by the app).
Defaults below.

---

## 1. Everyday keys (rebindable)

| Default | Action |
|---|---|
| `Enter` | Play / pause / reserve the typed song |
| `Space` | Play / pause |
| `N` | Next song |
| `S` | Stop |
| `R` | Toggle playback mode (OFF → REPEAT ONE → REPEAT ALL → SHUFFLE) |
| `Ctrl+F` | Open song search |
| `M` | Mute / unmute |
| `I` / `K` | Transpose key up / down |
| `=` / `-` | Volume up / down |
| `]` / `[` | Tempo up / down |
| `F2` | Melody channel volume |
| `F4` | Hide / show the top button bar |
| `F7` | Next background video |
| `F10` | Add / import songs |
| `F11` | Fullscreen |
| `F12` | Legacy (windowed) song list |
| `Tab` | First reservation (priority queue) |
| `C` | Cancel the selected reservation |
| `←` / `→` | Move the queue selection |
| `Ctrl+I` | Smart Link (phone remote) |
| `Ctrl+V` | Enter a voucher code (coin mode) |
| `Ctrl+T` | Next voucher ticket |

---

## 2. Fixed keys

| Key | Action |
|---|---|
| `F1` | **This guide** |
| `Esc` | **Settings** — or cancel search / voucher entry / setup screen |
| `Space` | Play / pause |
| `Ctrl+F` | Song search |
| `F9` | Settings (alias of Esc) |
| `Ctrl+F9` | Soundfont / BASS audio settings |
| `Ctrl+Alt+F9` | Force Settings while the coin-mode voucher screen is up |
| `Ctrl+Alt+D` | Diagnostics (library status, logs, crash report) |
| `F3` | Multiplex: stereo / left / right / mixed |
| `Ctrl+B` | Next background mode (same as F7) |
| `Ctrl+F2` | Coin mode ⇄ Free mode |
| `Ctrl+F4` | Mini progress bar on / off |
| `Ctrl+R` | Replay the current song |
| `Ctrl+O` | Ranking screen |
| `Ctrl+P` | Projector mode |
| `Ctrl+S` | Setup screen (`Esc` closes it) |
| `Esc` (in a dialog) | Close / cancel |

---

## 3. Idle screen — song code entry

| Key | Action |
|---|---|
| `0`–`9` | Type a song number |
| `Enter` | Play (nothing playing) or reserve (song playing) |
| `Backspace` | Delete a digit |
| `C` | Cancel the current selection |

---

## 4. Search overlay (`Ctrl+F`)

| Key | Action |
|---|---|
| letters / digits | Filter |
| `F7` | Toggle input mode: numbers (`123`) ⇄ letters (`abc`) |
| `F6` | Search by TITLE ⇄ ARTIST |
| `F5` | Cycle the language / country filter |
| `↑` / `↓` | Move one result |
| `PageUp` / `PageDown` | Move ten results |
| `Enter` | Play it (nothing playing) or reserve it (search stays open) |
| `F8` | Play the selected result immediately |
| `Backspace` / `Space` | Edit the filter text |
| `Esc` / `Ctrl+F` | Close the overlay |

---

## 5. Coin mode (vouchers)

| Key | Action |
|---|---|
| `Ctrl+V` | Enter a voucher code |
| `Ctrl+T` | Next voucher ticket |
| `Ctrl+F2` | Coin mode ⇄ Free mode |
| digits / letters | With **0 credits**, typing starts voucher entry directly |
| `Enter` | Submit the code |
| `Esc` | Cancel entry |

While the app shows **"Insert code"** (coin mode, no credits, nothing playing)
the function keys are locked, so customers cannot open Settings. The operator
escapes are `Ctrl+Alt+F9`, or `F9`/`Esc` followed by the setup password
(default `0000`, change it in Settings).

---

## 6. Files

- Rebindable list + key handling: `megaoke/app.py` → `KEY_BINDING_ACTIONS`,
  `keyPressEvent`; search keys in `handle_search_input`.
- Guide window: `megaoke/ui/help_dialog.py` (`FIXED_SHORTCUTS`, `build_guide_html`).
- Setup overlay keys: `megaoke/ui/setup_screen.py` → `handle_key`.
- Rebind UI: `megaoke/ui/dialogs.py` → Key Shortcuts dialog.
