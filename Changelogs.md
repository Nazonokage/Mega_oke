# MegaOke Changelogs

**27.3.71**
- Fixed idle timer reset on keyboard input (`KeyPress`/`KeyRelease`) and hover (`HoverMove`) inside painted overlays (Search / Setup) so interacting no longer triggers premature auto-dismiss
- Added active-popup guard to click-outside detection so dropdown menus inside secondary windows cannot dismiss the parent window
- Updated default overlay idle auto-dismiss timeout to 10 seconds

**27.3.70**
- Auto-fade and 10-second idle auto-dismiss for all secondary windows and overlays (Search, Up next, Settings/Setup, F1 Help, dialogs), configurable in Settings
- Click-outside-to-exit and automatic main-window focus restoration without soft-locking hotkeys
- Non-blocking song transitions: open overlays auto-close on skip or song end
- Top-left HUD queue swap-fade cycling 6-digit song codes and 6-character title previews, with smooth fade-in/out on the `Playing:` track readout
- Crash-safe atomic queue persistence (`queue.json`) with automatic title restoration after database load
- Duplicate queue confirmation dialog (`Reserve anyway` / `Cancel`)
- `Tab` key to toggle the `Up next` queue, `N` key / `Play next (N)` / `Skip (N)` button support even when idle after restart
- In-app `Intro Sound Volume` and `Score Sound Volume` settings, plus cascading disable locks when parent features are turned off
- Automatic OS MIDI synth fallback when BASSMIDI has no SoundFont loaded
- F1 Help guide sized to avoid covering lyrics during playback with larger readable fonts
