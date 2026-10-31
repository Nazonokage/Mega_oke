# MegaOke — Keyboard Shortcuts

Two kinds: **rebindable** actions (stored in your settings, editable in
**Settings (F9) → Key Shortcuts**) and **fixed** shortcuts that the operator
cannot change.

Default keys are shown. Anything marked *rebindable* can be changed per machine;
the rest are hard-coded in `megaoke/app.py` (`keyPressEvent`).

---

## 1. Rebindable actions

Defaults, as shipped (`KEY_BINDING_ACTIONS` in `megaoke/app.py`):

| Default | Action |
|---|---|
| `Enter` | Play / pause / reserve the typed song |
| `N` | Next song |
| `S` | Stop |
| `R` | Toggle playback mode (OFF → REPEAT ONE → REPEAT ALL → SHUFFLE) |
| `I` | Transpose key up |
| `K` | Transpose key down |
| `=` | Volume up |
| `-` | Volume down |
| `]` | Tempo up |
| `[` | Tempo down |
| `F2` | Melody channel volume |
| `Ctrl+V` | Enter voucher (coin mode) |
| `Ctrl+T` | Next voucher ticket (Auto → #1 → #2 …) |
| `F4` | Hide / show the top button bar |
| `C` | Cancel the selected reservation |
| `←` | Move the queue selection left |
| `→` | Move the queue selection right |
| `F1` | Open song search |
| `F10` | Add MIDI / import songs |
| `F12` | Open the legacy/windowed song list |
| `F7` | Cycle background video |
| `Ctrl+I` | Toggle Smart Link (phone remote server) |
| `Del` | Mute / unmute |
| `Tab` | First reservation (priority queue) |
| `F11` | Fullscreen |

---

## 2. Fixed shortcuts

### Always available

| Key | Action |
|---|---|
| `F9` | Settings |
| `Ctrl+F9` | Soundfont / BASS audio settings |
| `Ctrl+Alt+F9` | Force Settings **even while the voucher screen is up** (operator escape hatch) |
| `Ctrl+Alt+D` | Diagnostics (library status, logs, crash report) |
| `F1` | Song search overlay |
| `F3` | Multiplex (MPX): STEREO / LEFT / RIGHT / MIXED |
| `Ctrl+F2` | Coin Mode ⇄ Free Mode |
| `Ctrl+F4` | Mini progress bar on/off |
| `Ctrl+B` | Cycle background mode (same as the `F7` binding) |
| `Ctrl+R` | Replay the current song |
| `Ctrl+O` | Ranking screen on/off |
| `Ctrl+P` | Projector mode (second display + remote window) |
| `Ctrl+S` | Setup screen (neon overlay; `Esc` closes it) |
| `F11` | Fullscreen (also rebindable above) |
| `Esc` | Close search / cancel voucher entry / leave the setup screen |

### Idle screen — song code entry

| Key | Action |
|---|---|
| `0`–`9` | Type a song number |
| `Enter` | Play / reserve the typed number |
| `Backspace` | Delete a digit |
| `C` | Cancel the current selection (rebindable) |

### While a song is playing

| Key | Action |
|---|---|
| digits | Reserve another song without stopping the current one |
| `Enter` | Play / pause |
| `Tab` | Insert the reserved number at the front of the queue |
| `Del` | Mute / unmute |

---

## 3. Search overlay

Opened with `F1` (or the `key_open_menu` binding). Keys here are fixed:

| Key | Action |
|---|---|
| type letters/digits | Filter |
| `F7` | Toggle input mode: numbers (`123`) ⇄ letters (`abc`) |
| `F6` | Search by TITLE ⇄ ARTIST |
| `F5` | Cycle the language/country filter |
| `↑` / `↓` | Move the selection by one |
| `PageUp` / `PageDown` | Move by ten |
| `Enter` | Play it if nothing is playing, otherwise reserve it (search stays open) |
| `F8` | Play the selected result immediately |
| `Backspace` | Delete the last character |
| `Space` | Add a space to the filter |
| `Esc` / `F1` | Close the overlay |
| `F12` | Open the legacy song list instead |

---

## 4. Coin mode (vouchers)

| Key | Action |
|---|---|
| `Ctrl+V` | Enter a voucher code (rebindable) |
| `Ctrl+T` | Cycle which ticket pays for new reservations (rebindable) |
| `Ctrl+F2` | Toggle Coin Mode ⇄ Free Mode |
| digits/letters, `Backspace` | On the idle screen with **0 credits**, typing starts voucher entry directly — no shortcut needed |
| `Enter` | Submit the code |
| `Esc` | Cancel entry |

While the app shows **"Insert code"** (coin mode, no credits, nothing playing),
the function keys are locked so customers cannot open Settings. The operator
escapes are `Ctrl+Alt+F9` (Settings) and the password prompt on `F9`
(default password `0000`, see Settings).

---

## 5. Files

- Shortcut code: `megaoke/app.py` → `KEY_BINDING_ACTIONS` (rebindable list) and
  `keyPressEvent` (fixed map), plus `handle_search_input` for the search overlay.
- Setup overlay keys: `megaoke/ui/setup_screen.py` → `handle_key`.
- Rebind UI: `megaoke/ui/dialogs.py` → Key Shortcuts dialog.
