"""
lyrics_sync.py
----------------
Standalone, network-agnostic lyric synchronization helper for MegaOke.

Purpose
-------
Today, lyric synchronization for the remote (Smart Link) is smeared
across `update_ui()` and `_broadcast_lyrics_if_changed()` in main.py:
every time the displayed top/bottom line changes, main.py serializes the
FULL line text + every fragment + timing into a JSON dict and sends it
over the socket again, every single time the line changes.

This module introduces the JS-reference-style split instead:
    1. A "song dictionary" is built ONCE per song (when it starts, or
       when a remote reconnects mid-song) -- the full lyric line/fragment
       text and timing for the whole song, sent one time.
    2. After that, only small INDEX-based "flip" updates are needed each
       time the displayed line(s) change (which line indices are now
       active), since the remote already has the full text from step 1
       and only needs to know which line(s) to point at.

Scope boundary (deliberately conservative)
-------------------------------------------
This module does NOT reimplement or replace any of the existing lyric
SCROLLING logic in main.py's update_ui() (the code that decides *when*
top_line_index/bottom_line_index/current_4lines_indices should advance,
including all of the interlude/lookahead/8-second-window rules). That
logic continues to live in main.py, completely untouched, and remains
the single source of truth for what is currently on screen.

This module's job starts AFTER main.py has already decided which line
indices are current. It is handed those indices and:
    - detects whether they actually changed since the last time it was
      asked (so main.py/the transport layer don't need to track their
      own hash state, and so the transport layer never sends a duplicate
      "nothing changed" packet), and
    - prepares a small, plain-Python-data description of what the new
      "flip" packet should contain.

This module intentionally does NOT perform the actual binary packing
(that is remote_protocol.py's job, not yet built) and does NOT know
anything about sockets, Qt, or the KaraokeApp class. It is handed plain
data (a list of line-like objects, and index integers) and hands back
plain data (dicts / None). This mirrors the same design philosophy as
queue_manager.py and remote_actions.py: small, dependency-light, easily
testable modules that main.py wires together.

Design notes / assumptions (kept explicit since utils.py, ui_painter.py,
and romanizer.py were not available while writing this file)
-----------------------------------------------------------------------
- Line objects are accessed defensively via getattr(), not assumed to be
  an exact class. The specific attribute names assumed below are taken
  directly from how main.py itself already accesses them (not guessed):
    line.full_text()          -> str, the full display text of a line
    line.speaker_tag          -> str, e.g. '@m' / '@w' / '@c' / ''
    line.romanized             -> str, romanized text or ''
    line.start_ms              -> float, when the line begins
    line.fragments             -> list of fragment-like objects
    line.total_width_px        -> float (NOT used here; rendering-only,
                                   intentionally excluded from the wire
                                   payload since this module never draws
                                   anything)
  Fragment objects, likewise taken directly from main.py's own usage:
    frag.text                  -> str
    frag.abs_ms                -> float, absolute start time of fragment
    frag.width_px               -> float (rendering-only, excluded here
                                   for the same reason as total_width_px)
  If any attribute is missing on a real line/fragment object, a safe
  default is substituted (empty string / 0.0) rather than raising, so a
  slightly different object shape does not crash the sync/broadcast
  path -- it may just produce a slightly degraded payload for that one
  line, which is far preferable to taking down playback.

- Per-line end time is computed with the SAME formula as
  `get_line_end_time()` in main.py: the next line's start_ms, or (for
  the last line) the last fragment's abs_ms + 2000.0 ms, or (if a line
  somehow has no fragments) start_ms + 100.0 ms. This is mirrored
  exactly, not reimplemented differently, so that a remote replicating
  this math locally gets identical timing to what the host itself uses.

- Per-fragment end time is computed with the SAME formula as
  `calculate_highlight_for_line()` in main.py: the next fragment's
  abs_ms, or (for the last fragment in a line) frag_start + min(time
  remaining until the line's end, 1800.0 ms). Mirrored exactly for the
  same reason as above.

- Romanization and speaker_tag ARE included in the dictionary payload by
  default, since they are cheap (small strings) and excluding them would
  foreclose a future remote UI from displaying them without a protocol
  change. Whether a remote actually RENDERS them (matching the visual
  richness of ui_painter_4lines.py, e.g. stacked romanization) is a
  decision for that future remote UI, not for this module -- this module
  only makes the data available.

- Tempo/BPM data is intentionally NOT included in the dictionary payload
  built here. That is tempo_utils.py's responsibility (not yet built).
  main.py is expected to merge tempo map / live BPM data in separately
  when it actually sends the dictionary payload over the wire, once
  tempo_utils.py exists. This keeps the two concerns (lyric text/timing
  vs. tempo/BPM) cleanly separated, matching the file-responsibility
  split agreed on during planning.

- Timing throughout this module is in MILLISECONDS, matching what
  main.py's LyricLine/fragment objects already carry (`abs_ms`,
  `start_ms`). Tick-based fields (to mirror the JS reference's
  startTick/endTick) are NOT fabricated here since Python does not
  currently parse a tempo map (that work is scoped to parsers.py /
  audio.py in a later phase). If/when tick data becomes available, it
  can be added as additional optional keys in the dictionary payload
  without breaking this module's existing structure.

- The "active line index" concept for 2-line mode (as opposed to just
  top/bottom) does not currently exist as tracked state in main.py. The
  2-line flip function below accepts an explicit `active_idx` parameter
  so a future main.py change can supply it once it exists, but if the
  caller passes None, this module defaults active_idx to whatever
  top_idx currently is, purely so a well-formed packet can still be
  produced today. This default is a placeholder, not a claim about
  which line is "really" active -- once main.py is extended to track a
  genuine active-line concept, the caller should simply start passing
  the real value and this fallback stops being used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Timing helpers (formulas mirrored exactly from main.py -- see module
# docstring for exactly which functions these correspond to).
# ---------------------------------------------------------------------------

def _safe_getattr(obj: Any, name: str, default: Any = None) -> Any:
    """Thin wrapper around getattr() kept as its own function purely so
    every defensive attribute access in this module reads the same way
    and can be swapped/instrumented in one place later if needed."""
    return getattr(obj, name, default)


def _line_full_text(line: Any) -> str:
    """
    Returns a line's display text. Prefers calling `line.full_text()` if
    present and callable (matching main.py's LyricLine usage); falls back
    to a plain `.text` attribute, then to an empty string.
    """
    full_text_fn = _safe_getattr(line, "full_text", None)
    if callable(full_text_fn):
        try:
            result = full_text_fn()
            if result is not None:
                return str(result)
        except Exception:
            pass
    return str(_safe_getattr(line, "text", "") or "")


def _line_end_ms(lines: Sequence[Any], line_index: int) -> float:
    """
    Mirrors `get_line_end_time(self, line_index)` in main.py exactly:
        - if there is a next line, its start_ms is this line's end.
        - otherwise (last line of the song), this line's end is its last
          fragment's abs_ms + 2000.0 ms (main.py's comment: this prevents
          the last word from rushing/blinking too fast), or, if the line
          somehow has no fragments at all, start_ms + 100.0 ms.
    """
    if line_index < 0 or line_index >= len(lines):
        return 999999999.0  # matches main.py's out-of-range fallback

    next_index = line_index + 1
    if next_index < len(lines):
        return float(_safe_getattr(lines[next_index], "start_ms", 0.0) or 0.0)

    last_line = lines[line_index]
    fragments = _safe_getattr(last_line, "fragments", None) or []
    if fragments:
        last_frag = fragments[-1]
        last_abs_ms = float(_safe_getattr(last_frag, "abs_ms", 0.0) or 0.0)
        return last_abs_ms + 2000.0
    return float(_safe_getattr(last_line, "start_ms", 0.0) or 0.0) + 100.0


def _fragment_boundaries_ms(lines: Sequence[Any], line_index: int) -> List[Tuple[str, float, float]]:
    """
    Returns a list of (text, start_ms, end_ms) for every fragment/syllable
    in the given line, using the SAME per-fragment end-time formula as
    `calculate_highlight_for_line()` in main.py:
        - if there is a next fragment in the same line, its abs_ms is
          this fragment's end.
        - otherwise (last fragment in the line), end is
          frag_start + min(line_end_ms - frag_start, 1800.0).
    """
    if line_index < 0 or line_index >= len(lines):
        return []

    line = lines[line_index]
    fragments = _safe_getattr(line, "fragments", None) or []
    if not fragments:
        return []

    line_end_ms = _line_end_ms(lines, line_index)
    boundaries: List[Tuple[str, float, float]] = []

    for i, frag in enumerate(fragments):
        frag_text = str(_safe_getattr(frag, "text", "") or "")
        frag_start = float(_safe_getattr(frag, "abs_ms", 0.0) or 0.0)

        if i + 1 < len(fragments):
            frag_end = float(_safe_getattr(fragments[i + 1], "abs_ms", 0.0) or 0.0)
        else:
            time_to_next = line_end_ms - frag_start
            frag_end = frag_start + min(time_to_next, 1800.0)

        boundaries.append((frag_text, frag_start, frag_end))

    return boundaries


# ---------------------------------------------------------------------------
# Song dictionary payload (Tier 1: one-time, full-text handshake)
# ---------------------------------------------------------------------------

def build_song_dictionary(lines: Sequence[Any], song_code: Optional[str] = None) -> Dict[str, Any]:
    """
    Builds the full, one-time "song dictionary" payload for the given
    ordered list of line-like objects (expected to be main.py's
    `self.lines`, or anything exposing the same duck-typed attributes
    documented in this module's top docstring).

    Returns a plain dict (JSON-serializable) shaped as:
        {
            "song_code": <str or None>,
            "line_count": <int>,
            "lines": [
                {
                    "index": <int>,
                    "text": <str>,
                    "speaker_tag": <str>,
                    "romanized": <str>,
                    "start_ms": <float>,
                    "end_ms": <float>,
                    "fragments": [
                        {"text": <str>, "start_ms": <float>, "end_ms": <float>},
                        ...
                    ],
                },
                ...
            ],
        }

    This is intended to be sent ONCE per song start (and once more to
    any remote that connects/reconnects mid-song), not on every line
    change -- that is exactly the bandwidth/CPU saving this module
    exists to provide. Tempo/BPM data is deliberately NOT included here;
    see this module's top docstring for why.
    """
    serialized_lines: List[Dict[str, Any]] = []

    for idx, line in enumerate(lines):
        text = _line_full_text(line)
        speaker_tag = str(_safe_getattr(line, "speaker_tag", "") or "")
        romanized = str(_safe_getattr(line, "romanized", "") or "")
        start_ms = float(_safe_getattr(line, "start_ms", 0.0) or 0.0)
        end_ms = _line_end_ms(lines, idx)

        fragments_payload = [
            {"text": frag_text, "start_ms": frag_start, "end_ms": frag_end}
            for (frag_text, frag_start, frag_end) in _fragment_boundaries_ms(lines, idx)
        ]

        serialized_lines.append({
            "index": idx,
            "text": text,
            "speaker_tag": speaker_tag,
            "romanized": romanized,
            "start_ms": start_ms,
            "end_ms": end_ms,
            "fragments": fragments_payload,
        })

    return {
        "song_code": song_code,
        "line_count": len(serialized_lines),
        "lines": serialized_lines,
    }


# ---------------------------------------------------------------------------
# Flip packets (Tier 2: small, frequent, index-only updates)
# ---------------------------------------------------------------------------

@dataclass
class TwoLineFlip:
    """
    Describes a 2-line-mode "which lines are now shown" update. Mirrors
    the conceptual shape of opcode 7 in the wire protocol plan (top, bot,
    act indices) but is plain data here -- remote_protocol.py is
    responsible for actually packing this into bytes.
    """
    top_idx: int
    bot_idx: int
    active_idx: int


@dataclass
class FourLineFlip:
    """
    Describes a 4-line-mode "which lines are now shown" update. Mirrors
    the conceptual shape of the new opcode 10 discussed in planning: four
    absolute line indices (one per visual slot, in display order) plus
    which of those four slots (0-3) is currently the actively-sung one.
    """
    slot_indices: Tuple[int, int, int, int]
    active_slot: int


class LyricsSyncManager:
    """
    Tracks change-detection state (last-broadcast hashes) for both 2-line
    and 4-line sync modes, and for countdown text, across the lifetime of
    one song. A fresh instance (or a call to `reset()`) should be used
    for each new song, mirroring the existing `self.last_broadcast_lines_hash
    = ""` reset points already present in main.py at song-start/song-stop.

    This class does not read from or reach into any KaraokeApp/painter
    object -- it is only ever handed plain index values by the caller
    (main.py, once wired up), and only ever hands back plain data
    (TwoLineFlip / FourLineFlip / str, or None when nothing changed).
    """

    def __init__(self):
        self._last_2line_key: Optional[Tuple[int, int, int]] = None
        self._last_4line_key: Optional[Tuple[int, int, int, int, int]] = None
        self._last_countdown_state: Optional[str] = None

    def reset(self) -> None:
        """
        Clears all change-detection state. Should be called whenever a
        new song starts (so the first flip of the new song is never
        accidentally suppressed as "unchanged" by leftover state from
        the previous song) and whenever a remote reconnects mid-song (so
        the next flip check is guaranteed to produce a packet even if the
        indices happen to match what was last sent to a *different*
        remote).
        """
        self._last_2line_key = None
        self._last_4line_key = None
        self._last_countdown_state = None

    # ------------------------------------------------------------------
    # 2-line mode
    # ------------------------------------------------------------------

    def compute_2line_flip(
        self,
        top_idx: int,
        bot_idx: int,
        active_idx: Optional[int] = None,
    ) -> Optional[TwoLineFlip]:
        """
        Given the CURRENT top/bottom (and optionally active) line
        indices already decided by main.py's existing scrolling logic,
        returns a TwoLineFlip describing the new packet to send if and
        only if something changed since the last call. Returns None if
        nothing changed (caller should skip sending a packet entirely).

        See this module's top docstring for the documented fallback
        behavior when `active_idx` is not supplied.
        """
        resolved_active = active_idx if active_idx is not None else top_idx
        key = (top_idx, bot_idx, resolved_active)

        if key == self._last_2line_key:
            return None

        self._last_2line_key = key
        return TwoLineFlip(top_idx=top_idx, bot_idx=bot_idx, active_idx=resolved_active)

    # ------------------------------------------------------------------
    # 4-line mode
    # ------------------------------------------------------------------

    def compute_4line_flip(
        self,
        slot_indices: Sequence[int],
        active_slot: int,
    ) -> Optional[FourLineFlip]:
        """
        Given the CURRENT four visual-slot line indices (already decided
        by main.py's existing 4-line scrolling logic -- see
        `visual_indices_map` / `current_4lines_indices` in main.py's
        update_ui()) and which of those four slots (0-3) is currently the
        actively-sung one, returns a FourLineFlip describing the new
        packet to send if and only if something changed since the last
        call. Returns None if nothing changed.

        `slot_indices` is expected to have exactly 4 entries, in display
        order (slot0..slot3), matching main.py's existing
        `four_lines_data` / `current_4lines_indices` ordering. If fewer
        than 4 are supplied, missing slots are treated as -1 (matching
        main.py's own use of -1 / out-of-range sentinels for empty
        slots), so this function never raises on a short list.
        """
        padded = list(slot_indices[:4])
        while len(padded) < 4:
            padded.append(-1)

        key = (padded[0], padded[1], padded[2], padded[3], active_slot)

        if key == self._last_4line_key:
            return None

        self._last_4line_key = key
        return FourLineFlip(
            slot_indices=(padded[0], padded[1], padded[2], padded[3]),
            active_slot=active_slot,
        )

    # ------------------------------------------------------------------
    # Countdown / interlude text
    # ------------------------------------------------------------------

    def compute_countdown_update(self, countdown_state: str) -> Optional[str]:
        """
        Mirrors the existing gating already present in main.py (only
        broadcast the countdown text when it actually changes, e.g. from
        "" to "4", "4" to "3", etc.). Returns the new countdown_state
        string if it changed since the last call, or None if it did not
        (caller should skip sending a packet entirely).
        """
        if countdown_state == self._last_countdown_state:
            return None
        self._last_countdown_state = countdown_state
        return countdown_state