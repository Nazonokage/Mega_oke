# Refactor audit — decision queue

Reviewed 2026-10-31. This is an audit of the current working tree, including recent uncommitted UI/shutdown changes. No application code was changed or deleted by this audit. Recommendations below remain proposals.

## Scope and baseline

- Parsed all 52 application Python files other than generated `resources_rc.py`: 45,623 lines, no syntax failures.
- Examined duplicate definitions, identical function bodies, large functions, private-name references, imports, playback/settings/shutdown flows, UI backends, resource packaging, and existing architecture notes.
- Full test baseline: `python -m unittest discover -s tests -t .` — **213 passed**.
- Native video/MP3 playback was not validated: this machine reports incomplete VLC plugins. Passing unit tests does not establish uninterrupted native playback or real-device shutdown.
- AST scan found no identical function bodies of at least 12 lines after excluding docstrings. This does **not** rule out near-duplicate logic, small duplicates, or repeated configuration tables.
- Private-name and unused-import findings are candidates, not proof of dead code. Qt signals, dynamic dispatch, re-exports, and import side effects require manual checks.

## Prioritized flags

| Flag | Priority | Location | Evidence / consequence | Proposed decision |
|---|---|---|---|---|
| F01 | High | `megaoke/services/cli_args.py:206` | CLI `-kill` calls `os._exit(0)`, bypassing settings saves and the new graceful worker cleanup. Earlier exit work did not cover this path. | Route ordinary CLI exit to main-window close on the GUI thread; retain a force-exit option only if explicitly wanted. |
| F02 | Medium | `megaoke/ui/painter.py:1650`, `:6200` | `on_video_frame_ready` is defined twice in the same class. Python uses the later definition, so the earlier `_schedule_repaint()` path is inactive. Qt already coalesces updates, so a performance improvement from changing this must be measured. | Keep one implementation after selecting the intended repaint behavior. Add a regression test against duplicate definitions. |
| F03 | Low | `megaoke/media/video_cv.py:55`, `:59` | Two consecutive `request_stop` definitions both set `active = False`; the second shadows the documented first. This duplicate was introduced during the recent shutdown edits. | Delete the redundant second definition. No product decision needed beyond approving cleanup. |
| F04 | Medium | `megaoke/app.py:1888`; `megaoke/ui/dialogs.py:9335`; `megaoke/ui/dialogs.py:2769` | Removed N/S actions remain in default/save/remote-lighting tables; the dialog's reserve fallback remains R while the action registry uses Enter. Multiple sources of shortcut truth can drift. | Use one action schema for defaults, guide, editor, and remote labels; migrate old settings without reviving removed shortcuts. |
| F05 | Medium | `megaoke/app.py:3130` onward | Accepting advanced Settings still constructs a SoundBank and calls database/library/ranking/new-song refresh routines even for unrelated edits. Background-video restart is now guarded, but broader refresh work remains. | Compare changed keys and refresh only the affected subsystem. Verify with call counts and a realistic library. |
| F06 | Medium | `megaoke/app.py:2590` onward | Normal close polls workers, but `shutdown()` fallback uses unbounded `wait()` / `join()`. A stuck driver or worker can keep application quit waiting indefinitely. | Decide acceptable shutdown timeout and stalled-worker UI. Never destroy a live QThread merely to meet a timeout. Test slow/failing workers. |
| F07 | Medium | `megaoke/ui/setup_screen.py:1859` onward | Setup installs replacement paint, mouse, wheel, and key handlers on instances. This makes event order and ownership harder to reason about, especially with normal dialog shortcuts and closing. | Replace runtime event patching with an explicit overlay controller/event filter after behavior tests are in place. |
| F08 | Medium | `megaoke/ui/overlays.py:871`, `:1970` onward; `megaoke/ui/painter.py:1971` | Search geometry and row/hit-test math appear in multiple places across the two renderers. A drawing change can leave click targets or scroll rows out of sync. | Share a layout-result object between painting and hit testing; keep visual style choices separate. |
| F09 | Medium | `megaoke/app.py:6920` onward; `:6970` onward; `:7450` onward | Background-video file enumeration exists in multiple paths, alongside configuration-time playlist assembly. Eligibility/order can diverge and folders can be scanned repeatedly. | Consolidate playlist discovery and invalidate a cache when source settings or explicit refresh change. Preserve folder filtering and random/ordered modes. |
| F10 | Low | `megaoke/ui/overlays.py:2020` onward | Roughly 50 lines of already-applied integration instructions remain as commented code. They refer to older flat module names. | Move useful design notes to docs; remove the obsolete installation recipe from runtime source. |
| F11 | Low | `ARCHITECTURE.md:35` onward | Snapshot sections still say no Git, tests, dependency manifest, or assets; the current tree has all of these. Old and new architecture information are mixed. | Separate historical notes from the current architecture map. |
| F12 | Product decision | `megaoke/core/licensing.py:3` | LicenseManager is explicitly a development stub and returns successful validation. It is connected compatibility code, not automatically removable bloat. | Decide whether licensing is a retained product requirement, a development-only adapter, or a feature to remove. |
| F13 | Product decision | `megaoke/media/audio.py:811`; `megaoke/app.py:5852` | MP3 transpose ignores the semitone argument and reapplies playback rate. Removing it outright could break the common backend interface; leaving it suggests a capability that is not implemented. | Either implement pitch support or expose unsupported capability clearly. Keep interface compatibility until callers are migrated. |

## Likely dead-code candidates

Search covered application and test Python references. These need final dynamic/visual checks before deletion.

| Candidate | Evidence | Confidence / caution |
|---|---|---|
| `SetupScreen._draw_buttons`, `megaoke/ui/setup_screen.py:1534` | Only definition found; current draw uses `_draw_footer`. Old button rectangles are explicitly reset. Approximately 43 lines. | High-confidence candidate. Remove stale rectangles/handlers only after tracing their remaining reads. |
| Nested `_draw_code_band`, `megaoke/ui/painter.py:2804` | Only definition found; approximately 117 lines inside persistent-overlay drawing. | High-confidence candidate; inspect closure contents and visual modes before removing. |
| `_ov_draw_panel`, `megaoke/ui/painter.py:3737` | Only definition found, approximately 13 lines. | High-confidence candidate. |
| `_on_music_box_finished`, `megaoke/app.py:2511` | Empty legacy compatibility stub; no caller found. | High-confidence candidate unless an external integration depends on its name. |
| `_remote_send_interlude`, `megaoke/app.py:8655` | Only definition found, approximately 28 lines. | Medium confidence: decide whether unused transport path should be removed or wired up. |
| Old `draw_setup_menu`, `megaoke/ui/painter.py:3389` | Still called by the painter's `SETUP` branch, but no assignment of SETUP state was found in app.py; new SetupScreen uses its own overlay. | Medium confidence; branch existence means this is not yet proven dead. Trace all external/state consumers first. |
| Imports | Static scan flagged 60 potential unused import bindings. Examples: `datetime` in licensing, `glob` in parsers, `QMutex` in audio. | Triage individually. Count includes false positives; do not apply a bulk import deletion. |

## Keep until a feature decision says otherwise

- **Default and Legacy overlay renderers:** both have active routes. Legacy search delegates to `VanbascoPainter.draw_search_overlay`; its roughly 400 lines are not dead simply because the default renderer also exists.
- **LED animation helpers:** static name counts incorrectly suggest they are unused. `dotmatrix_display.py:359` invokes them via `getattr(self, "_a_" + self._anim_name)`.
- **Parser property getters/setters:** repeated `name` definitions in parser classes are legitimate `@property` / setter pairs, not accidental overrides.
- **Qt resource imports:** `resources_rc` registers resources on import. An unused-import scanner cannot safely remove it.
- **Generated resource source:** `megaoke/resources/resources_rc.py` is 22,291,614 bytes (about 21.3 MiB). That is generated asset data, not 21 MiB of hand-written application logic. Evaluate duplicated assets and build output size before changing the resource pipeline.
- **VLC and OpenCV backends:** they provide different capabilities. OpenCV frame decoding does not replace MP3 audio or video audio tracks. Removing either needs a supported-feature decision.
- **MIDI formats, romanization, scoring themes, queue/ticket handling, remote/projector support:** feature scope, not automatically bloat. Keep format/backward-compatibility paths until representative libraries and settings migrations are tested.
- **Media Protocol classes:** these document backend contracts and support testing; low runtime usage alone is not a reason to delete them.

## Structural refactor candidates

Largest source files: dialogs.py 9,910 lines; app.py 8,951; painter.py 6,602. Together they contain approximately 56% of the scanned hand-written source.

1. **Settings:** split the 2,599-line SettingsDialog constructor (`dialogs.py:4200`) into tab builders. Move persistence/default/restore tables into a typed configuration schema. `get_settings` is 384 lines and `restore_defaults` is 453 lines; their parallel tables are a consistency risk.
2. **Playback:** move media ownership, song loading, transitions and shutdown out of the window into a playback controller. Preserve queue consumption, credit spending, natural completion versus manual skip, scoring, and fade semantics with tests before moving them.
3. **Rendering:** separate lyric layout from drawing in the 587-line `draw_lyrics_screen` method; split search, persistent overlays, ranking and scoring into cohesive renderers. Do not rewrite all drawing at once.
4. **Input:** replace the 340-line keyPressEvent chain with explicit context handling: dialogs/setup, search text, voucher text, playback, global controls. Ensure printable search input and Space hold behavior remain regression-tested.
5. **BASS settings UI:** the 1,132-line `__new__` in bassmidi.py includes substantial dialog construction. Separate UI from the native synth wrapper without changing native handle lifetime.

## Proposed order — no implementation approved yet

**Pass 1: behavior-preserving cleanup.** Remove the redundant stop definition, approved dead helpers, obsolete comments, and genuinely unused imports. Fix stale docs. Keep changes small and reviewable.

**Pass 2: targeted correctness.** Decide CLI exit semantics, canonicalize shortcuts, deduplicate frame callback, and make settings refresh selective. Add direct tests for uncovered cases first.

**Pass 3: extraction.** Split settings tabs and schemas, then media/controller ownership, then shared search geometry. Run the suite and UI smoke check after each extraction.

**Pass 4: optional feature/package reduction.** Only after product decisions: Legacy style, unused remote messages, licensing, optional language libraries, resource compression and distribution payloads. Measure installed size and startup/memory cost; source line counts do not establish runtime bloat.

## Validation still needed before calling a refactor complete

- Real MIDI device/BASS, MP3 and MTV playback with a complete backend installation.
- Shutdown during intro, scoring, active song load, remote connection and delayed driver cleanup; CLI exit coverage.
- Both overlay styles, small-screen/high-DPI rendering, mouse hit testing and keyboard focus.
- Settings edits that must keep the same live MV, plus edits that must legitimately rebuild its source list.
- Representative proprietary song archives and credit/ticket persistence.

No code removal or feature retirement was performed. This report is the decision list, not a claim that a full refactor has already been implemented.

## Cleanup implemented — 2026-10-31

The audit above records the pre-cleanup snapshot. The following changes are now implemented:

- F01: CLI `-kill` uses window close, returns without applying additional commands, and receives IPC commands through a GUI-owned queued signal. IPC has a read timeout, tracks its listener thread, and stops/joins it during shutdown.
- F02: removed the later shadowing frame callback; the single remaining callback uses the existing repaint scheduler.
- F03: removed the redundant OpenCV `request_stop` definition.
- F04: removed obsolete N/S entries from runtime defaults, dialog persistence and remote keyboard lighting; corrected the reserve fallback to Enter. Remote mouse Stop/Next controls remain available.
- F10: removed obsolete overlay integration instructions.
- Removed unused `_draw_code_band`, `_ov_draw_panel`, `_draw_buttons`, `_on_music_box_finished`, `_remote_send_interlude`, and three verified unused imports (`datetime`, `glob`, `QMutex`).
- Removed temporary audit scripts, staging files and completed smoke/test profiles; ignored local runtime caches and verification output. Existing karaoke caches were not deleted because they can belong to a running session.
- Fixed a startup regression discovered by the smoke test: dismissing the first-use guide now schedules the missing-database prompt; closing the application cannot spawn that prompt.

Validation: **216 unit/regression tests passed**; offscreen app construction/render/quit smoke passed; real entry-point smoke passed, including first-use guide followed by database setup. Source integrity tests prohibit accidental duplicate class methods while allowing property setters. IPC tests exercise cross-thread delivery and ignore commands after shutdown begins. `git diff --check` passed.

Limit: native VLC audio/video playback still cannot be fully exercised on this machine because VLC plugins are incomplete. Tests cover the available OpenCV/BASS and mocked media contracts; this is not a substitute for a real-device playback soak test.

Remaining flags are retained proposals, not deletions: active Legacy rendering, media backends, resource registration, licensing/product choices, shutdown timeout policy, settings-tab extraction, shared layout geometry and selective advanced-settings refresh.

## Native media and cache follow-up

Session creation and CLI cache-reset now use `~/Documents/MegaOke/cache` with unique session subdirectories; graceful shutdown still removes the session. Fifteen old project-root caches were deleted, while the running application's recent cache was retained.

Native Qt/Windows audio and video backends now provide the no-VLC playback path. OpenCV remains the muted-background decoder. VLC is an optional enhancement for codec coverage and left/right vocal-channel routing; native Qt5 uses stereo for unsupported routing choices and warns rather than crashing. File compatibility depends on Windows codecs.

Verification: 222 tests passed, including native WAV loading/playback, generated AVI frame decoding/completion, resource release, Documents cache placement and CLI reset placement. Both UI/startup smoke checks passed with VLC unavailable. A representative MP3/MTV library and audible channel-routing checks still need manual testing; generated sample tests do not establish support for every media format.

## Mouse UI and shutdown validation follow-up

- Up Next remains a separate non-modal window. It now contains Play/Pause, Stop, and a single-fire, three-second hold-to-Next button. Closing the window cancels a pending hold.
- Search, Setup, and Up Next share a translucent dark background (alpha 180/255); text and controls remain opaque. Selected queue text is explicitly white. Compact Search and Setup now occupy 52% of screen height starting at 10%, leaving the area below 62% clear. Up Next uses the same upper-screen placement and adds height for controls.
- Design references supplied by the user were read: Emil design-engineering, Design-First UI Prompting, Audit AI Design Slop, and Garden web-design engineering. Applied native-desktop principles: preserve existing visual language, consistent surfaces, explicit type contrast, restrained motion, and deliberate hold/release feedback. No browser/HTML rewrite or new font dependency was introduced.
- Native-media crashes were reproduced under tests. Removed a forced Windows Media Foundation backend selection, eliminated forced player deletion, and replaced transient capability probes. Digit and scoring sound engines are lazy and included in shutdown. Cleanup waits for Qt player lifetime as well as workers, including stale destroyed-callback flags. Native fault capture is enabled for real app launches beside the normal log.
- Full suite: 238 tests passed. This includes subprocess native playback checks with checked exit statuses, UI controls, transparency, expanded bounds, and legacy audio cleanup. The active-playback shutdown smoke also covers Default + BASS Port 1, video, digit audio and scoring audio simultaneously.
- These checks exercise concrete cleanup defects; they do not prove every laptop/driver combination is crash-free. New native-fault logs provide evidence if the intermittent Windows error returns.

## Restoration after reverted changes — 2026-10-31

Reapplied the agreed behavior after tracked edits were discarded. This section supersedes the earlier three-button/hold-to-Next description.

- Search, Settings, and Up next switch directly between panels. Setup allows navigation clicks through its input filter; switching preserves unapplied drafts.
- Up next has exactly two playback actions: Play/Pause and single-click Skip. A short double-click guard prevents accidental repeat skips.
- Restored normal search typing, Enter-to-search without a code, and Space tap / three-second hold with countdown, early cancellation, and one skip per physical hold. Removed N/S action mappings.
- Restored the larger F1 guide with Getting started and All shortcuts tabs, automatic first-use display, and the subsequent database prompt.
- Shared translucent surfaces and bounded search popups keep lyrics clear. Unrelated settings changes preserve the current background video. Startup sound defaults on.
- Reconnected cache fallback to writable user storage. Session creation now fails promptly on permission denial instead of hitting the Windows tempfile retry loop.
- Restored Qt audio/audible-video fallback without VLC. Corrected native audio capability reporting to use QMultimedia.NotSupported.
- Restored cooperative close, GUI-thread CLI/IPC exit, retired-worker tracking, lazy owned sound players, deferred Qt cleanup, and BASS stream/font/device release order.
- Fixed the reported 23:49 shutdown crash: already-deleted video QObjects are skipped before reading release metadata. A deleted-CvVideoWorker regression test covers it.
- Reapplied confirmed duplicate/dead-helper cleanup. Active Legacy renderers, resources, optional backends, and product features remain; broader extraction proposals above remain decisions for later.
- Verification profiles stay in ignored .pir_tmp/verification. Removed the two abandoned root test profiles and temporary restoration scripts.

Validation: 244 tests passed, including native audio/video subprocess checks and the exact shutdown regression. Real-window render/navigation/close smoke, startup (first-use guide followed by database setup), and active dual-MIDI/BASS + video + digit/scoring-audio shutdown smoke passed. These checks do not establish compatibility with every laptop driver or every media encoding.

## Search selection and Escape fixes — 2026-11-01

- Both search styles now retain their painted row rectangles for hit testing. Removed the Default-only geometry calculation that disagreed with Legacy rendering.
- Mouse row selection updates the application's selected index as well as the painter, so Enter uses the clicked song instead of the first result. New result sets invalidate stale click targets and popups.
- Escape dismisses the song-action popup first, then Search. Closing or switching Search clears its popup. Verified Escape in Setup, Up next, and the F1 guide; projector search/remote also back out locally instead of forwarding Escape into main settings.
- Setup's mouse filter now handles its widget surfaces only. Native QWindow mouse events reach the actual navigation buttons, allowing direct switches to Search and Up next.
- Validation: 250 tests passed. Real-window smoke uses native-window mouse/key events to switch panels, select a lower song, dismiss its popup and search with Escape, and close normally.

## Queue editing and end-of-song protection — 2026-11-01

- Successful normal and priority reservations show a timed, non-modal message naming the song. Feedback appears inside Up next when that window is open; otherwise it appears below the number overlays.
- Up next supports internal drag/drop, arrow move buttons (Alt+Up/Down), and removal of the selected reservation. Plain Up/Down still select rows. Edits preserve stable slot IDs and duplicate songs; stale drag snapshots are rejected if playback changed the queue. Model refresh waits until Qt finishes its drop event.
- The actual next entry is underlined in Up next and both on-screen number styles. A scrolled slice does not incorrectly mark a later song as next.
- Pause/Play badge sits below persistent number/info overlays. Its width grows to fit the text with padding. Pixel comparisons verify that pausing leaves the number band unchanged.
- Manual Skip and Stop are blocked in the final ten seconds and during automatic advancement. A hold rechecks at countdown completion, preventing an already-started hold from skipping across the cutoff. Play/Pause remains available; natural queue progression is not routed through the manual guard.
- Validation: 264 tests passed, including queue identity/order, stale edits, feedback, badge placement, and end-of-song boundary cases. Real-window render/navigation/search/close smoke passed.

## Notification placement and selected removal — 2026-11-01

Moved the song-added message into the top gutter above Search/Setup, left of the navigation controls. The search text field stays clear. Up next keeps its inline message when open. Remove selected also supports Delete while the queue window is active; it targets the reservation slot, leaving any other copy of the same song intact.

Validation: 267 tests passed, including notification bounds at 854×480, 1280×720 and 1920×1080, Delete-key routing, and removal of a selected duplicate.

## Native Linux verification — 2026-11-01

- Prepared an isolated CPython 3.11 environment on fresh Kali WSL2 with WSLg display/audio, standard OS media/GUI libraries, native synth libraries, and a General MIDI SoundFont.
- Fixed Windows-only dependency markers, nonexistent Korean dependency pin, outdated Japanese dependency reliance on removed pkg_resources, and the conflicting OpenCV Qt bundle on Linux.
- Corrected BASS effects structures to fixed 32-bit fields, added native-library directory support and Linux soname discovery, and repaired Windows-style folder names when loading profiles on Linux.
- Playback diagnostics now describe feature readiness rather than requiring the user to know backend names. Startup device discovery includes built-in MIDI ports.
- 270 tests passed on Linux and Windows. Linux GUI and first-use startup checks passed. Real-library smoke loaded 35,157 songs and verified actual MIDI output, both synth ports, nonzero audio levels, parsed lyrics, background-video frames, rendering, and clean shutdown.
- Added tools/run_linux.sh, tools/wsl_alsa.conf, tools/smoke_linux_playback.py, and docs/LINUX_TESTING.md. Linux profile settings are separate from Windows settings. Physical Linux audio/microphone/hardware checks remain outside this WSL run.
