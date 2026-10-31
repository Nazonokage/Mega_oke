"""
chord_detector.py — Real-time MIDI chord detection for MegaOke
==============================================================
Detects the current chord from a set of active MIDI notes
(already transposed by the player) with 100% theory-accurate
interval matching against every standard chord quality.

Transpose-awareness:
    The notes passed in are the ACTUAL sounding pitches
    (i.e. original note + transpose already applied by MidiPlayerThread).
    So chord root names automatically reflect the current key.

Usage:
    from megaoke.karaoke.chord_detector import ChordDetector
    detector = ChordDetector()
    chord_name = detector.detect(active_notes_set, is_drum_flags)

Stability fixes (v4):
    Root cause of false chords (e.g. C → Cadd9, G → Gadd11):
    ──────────────────────────────────────────────────────────
    Karaoke MIDIs contain a dedicated melody channel that plays a single
    note at a time (strictly monophonic). As the melody moves through
    passing tones (e.g. D while the chord is C), those passing-tone pitch
    classes would bleed into the harmonic snapshot and produce false chord
    names (Cadd9, CMaj9, etc.).

    Fix — Two-tier pitch-class filtering:
    1. "Harmonic" pitch classes: pitch classes present in channels that
       currently have ≥ 2 simultaneous notes (polyphonic / chordal channels).
    2. "Candidate" pitch classes from monophonic channels (1 note at a time)
       are only admitted if the same pitch class is ALREADY present in the
       harmonic set. This means a melody passing tone that is NOT a chord tone
       is quietly discarded, while bass notes that double the root (a common
       arrangement technique) are still included because the root is already
       confirmed by a polyphonic channel.
    3. When NO polyphonic channel is present (e.g. sparse intro passages),
       all non-drum channels contribute equally (fallback to original behaviour
       so chord detection still works on stripped-down passages).

    Additional retained fixes from v3:
    - decay_ms (default 500): released notes stay alive in an internal buffer
      so that rapid note sequences still show the full harmonic picture.
    - min_pitch_classes (default 3): requires at least 3 distinct pitch classes
      before any chord name is returned.
    - min_channels (default 2): chord must be contributed by at least 2
      non-drum channels.
    - Dyad entries kept in DB but skipped when ≥ 3 pitch classes are present.
    - Extended mod-12 mixing path tightened so root must be in at least one
      full-interval match.
"""

import time
from typing import Set, Dict, FrozenSet, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Note name table — 12 chromatic pitches, sharps preferred
# ---------------------------------------------------------------------------
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F",
              "F#", "G", "G#", "A", "A#", "B"]

# ---------------------------------------------------------------------------
# Complete chord interval database
# ---------------------------------------------------------------------------
_CHORD_DB: List[tuple] = [
    # ── 13-chord family ──────────────────────────────────────────────────────
    (frozenset({0, 4, 7, 10, 14, 21}),      "13"),
    (frozenset({0, 4, 7, 11, 14, 21}),      "Maj13"),
    (frozenset({0, 3, 7, 10, 14, 21}),      "m13"),
    (frozenset({0, 4, 7, 10, 14, 17, 21}),  "13"),
    # ── 11-chord family ──────────────────────────────────────────────────────
    (frozenset({0, 4, 7, 10, 14, 17}),      "11"),
    (frozenset({0, 4, 7, 11, 14, 17}),      "Maj11"),
    (frozenset({0, 3, 7, 10, 14, 17}),      "m11"),
    (frozenset({0, 5, 7, 10, 14, 17}),      "11"),
    # ── 9-chord family ───────────────────────────────────────────────────────
    (frozenset({0, 4, 7, 10, 14}),          "9"),
    (frozenset({0, 4, 7, 11, 14}),          "Maj9"),
    (frozenset({0, 3, 7, 10, 14}),          "m9"),
    (frozenset({0, 3, 7, 11, 14}),          "mMaj9"),
    (frozenset({0, 4, 7, 10, 13}),          "7b9"),
    (frozenset({0, 4, 7, 10, 15}),          "7#9"),
    (frozenset({0, 4, 6, 10, 14}),          "9b5"),
    (frozenset({0, 4, 8, 10, 14}),          "9#5"),
    (frozenset({0, 3, 6, 10, 14}),          "ø9"),
    # ── 7-chord family ───────────────────────────────────────────────────────
    (frozenset({0, 4, 7, 10}),              "7"),
    (frozenset({0, 4, 7, 11}),              "Maj7"),
    (frozenset({0, 3, 7, 10}),              "m7"),
    (frozenset({0, 3, 7, 11}),              "mMaj7"),
    (frozenset({0, 4, 8, 11}),              "Maj7#5"),
    (frozenset({0, 4, 8, 10}),              "7#5"),
    (frozenset({0, 4, 6, 10}),              "7b5"),
    (frozenset({0, 4, 6, 11}),              "Maj7b5"),
    (frozenset({0, 3, 6, 10}),              "ø7"),
    (frozenset({0, 3, 6, 9}),               "dim7"),
    # ── 6-chord family ───────────────────────────────────────────────────────
    (frozenset({0, 4, 7, 9}),               "6"),
    (frozenset({0, 3, 7, 9}),               "m6"),
    (frozenset({0, 4, 7, 9, 14}),           "6/9"),
    (frozenset({0, 3, 7, 9, 14}),           "m6/9"),
    # ── Added-tone chords ────────────────────────────────────────────────────
    (frozenset({0, 4, 7, 14}),              "add9"),
    (frozenset({0, 3, 7, 14}),              "madd9"),
    (frozenset({0, 4, 7, 5}),              "add11"),
    (frozenset({0, 4, 7, 2}),               "add2"),
    # ── Suspended chords ─────────────────────────────────────────────────────
    (frozenset({0, 5, 7}),                  "sus4"),
    (frozenset({0, 2, 7}),                  "sus2"),
    (frozenset({0, 5, 7, 10}),              "7sus4"),
    (frozenset({0, 2, 7, 10}),              "7sus2"),
    (frozenset({0, 5, 7, 11}),              "Maj7sus4"),
    (frozenset({0, 5, 7, 14}),              "9sus4"),
    # ── Augmented ────────────────────────────────────────────────────────────
    (frozenset({0, 4, 8}),                  "aug"),
    (frozenset({0, 4, 8, 10}),              "aug7"),
    (frozenset({0, 4, 8, 11}),              "augMaj7"),
    # ── Diminished ───────────────────────────────────────────────────────────
    (frozenset({0, 3, 6}),                  "dim"),
    # ── Triads ───────────────────────────────────────────────────────────────
    (frozenset({0, 4, 7}),                  ""),
    (frozenset({0, 3, 7}),                  "m"),
    # ── Power chord / dyad ───────────────────────────────────────────────────
    (frozenset({0, 7}),                     "5"),
    (frozenset({0, 5}),                     "5"),
    # ── Intervals ────────────────────────────────────────────────────────────
    (frozenset({0, 4}),                     "(3rd)"),
    (frozenset({0, 3}),                     "m(3rd)"),
    (frozenset({0, 6}),                     "(b5)"),
]

_DYAD_SETS: set = frozenset(
    candidate for candidate, _ in _CHORD_DB if len(candidate) == 2
)


class ChordDetector:
    """
    Detects the current chord name from a set of sounding MIDI note numbers.

    Parameters
    ----------
    min_notes : int
        Minimum note count before detection is attempted. Default 2.
    min_pitch_classes : int
        Minimum distinct pitch classes required. Default 3.
    min_channels : int
        Minimum non-drum channels that must contribute notes. Default 2.
    exclude_drums : bool
        Exclude drum channels (ch 9 / ch 25). Default True.
    decay_ms : int
        How long (ms) a released note stays alive in the harmonic buffer.
        Default 500 ms.
    poly_threshold : int
        A channel with this many or more simultaneous notes is considered
        "polyphonic" (chordal). Default 2. Monophonic channels (below this
        threshold) can only contribute pitch classes that are ALREADY present
        in the polyphonic channels, preventing melody passing tones from
        generating false chord extensions.
    chord_cut_reset : bool
        Enables freshness-window filtering (see below). Default True.
    freshness_window_ms : int
        Karaoke MIDI arrangements typically split harmony across several
        instruments (pad, comp guitar, bass) that don't all re-strike a new
        chord at exactly the same instant — one may lead by 50-150ms, and a
        sustaining pad may hold its OLD note through a brief passing chord
        played only by the other instruments. Naively blending all of them
        produces a falsely "rich" chord (e.g. a held Am pad bleeding into a
        passing G played by the comp guitar reads as "Am11").

        Fix: each channel's last pitch-class-content change time is tracked.
        On every detect() call, channels that changed within
        freshness_window_ms of the MOST RECENTLY changed channel are
        "fresh"; channels that haven't changed in longer than that are
        "lagging" (typically a sustained pad/bass holding through a chord
        change elsewhere). If the fresh channels alone already form a valid
        chord (>= min_pitch_classes pitch classes from >= min_channels
        channels), the lagging channels are excluded from this frame's
        harmonic snapshot. If fresh material alone isn't enough to form a
        chord, all channels are blended as before. Default 250 ms.
    """

    def __init__(
        self,
        min_notes: int = 2,
        min_pitch_classes: int = 3,
        min_channels: int = 2,
        exclude_drums: bool = True,
        decay_ms: int = 500,
        poly_threshold: int = 2,
        chord_cut_reset: bool = True,
        freshness_window_ms: int = 250,
    ):
        self._min_notes = min_notes
        self._min_pitch_classes = min_pitch_classes
        self._min_channels = min_channels
        self._exclude_drums = exclude_drums
        self._decay_ms = decay_ms
        self._poly_threshold = poly_threshold
        self._chord_cut_reset = chord_cut_reset
        self._freshness_window_ms = freshness_window_ms
        # decay buffer: {(ch_idx, note): expiry_time_ms}
        self._decay_buf: Dict[tuple, float] = {}
        # previous frame's physically-active (ch, note) set, used to detect
        # "fresh note-on while old notes from the same channel are decaying"
        self._prev_active_set: Set[tuple] = set()
        # per-channel pitch-class signature from the previous frame, used to
        # detect when a channel's harmonic content actually changes
        self._ch_prev_pcs: Dict[int, FrozenSet[int]] = {}
        # per-channel timestamp (ms) of the last time its pitch-class content changed
        self._ch_last_change_ms: Dict[int, float] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def _build_pitch_set(
        self,
        poly_channels: Set[int],
        lagging_channels: Set[int],
        transpose: int,
    ) -> Tuple[Set[int], FrozenSet[int], Set[int]]:
        """
        Build the effective (pitches, pitch_classes, contributing_channels)
        triple from the current decay buffer, applying:
          - lagging-channel exclusion (freshness window)
          - two-tier mono/poly filtering (a monophonic channel's pitch class
            is only admitted if a polyphonic channel already confirms it)
        Shared by the freshness-window validity check and the main detect()
        path so both always agree on what "the chord" actually is.
        """
        poly_pcs: Set[int] = set()
        mono_pcs: Set[int] = set()
        poly_pitches: Set[int] = set()
        contributing_channels: Set[int] = set()

        for (ch_idx, note) in self._decay_buf:
            if ch_idx in lagging_channels:
                continue
            sounding = max(0, min(127, note + transpose))
            pc = sounding % 12
            contributing_channels.add(ch_idx)

            if ch_idx in poly_channels:
                poly_pcs.add(pc)
                poly_pitches.add(sounding)
            else:
                mono_pcs.add(pc)

        if poly_channels - lagging_channels:
            effective_pcs = poly_pcs | (mono_pcs & poly_pcs)
            pitches = poly_pitches
        else:
            effective_pcs = poly_pcs | mono_pcs
            pitches = set()
            for (ch_idx, note) in self._decay_buf:
                if ch_idx in lagging_channels:
                    continue
                pitches.add(max(0, min(127, note + transpose)))

        return pitches, frozenset(effective_pcs), contributing_channels

    def detect(
        self,
        active_notes: Dict[int, Set[int]],
        is_drum: List[bool],
        transpose: int = 0,
    ) -> str:
        """
        Return a chord name string or "" if no chord is detectable.

        Released notes stay alive in a decay buffer for decay_ms ms so
        that rapid note sequences still show the full harmonic picture.

        Monophonic channels (channels currently playing < poly_threshold
        simultaneous notes) can only contribute pitch classes that are
        already confirmed by a polyphonic channel. This prevents single-
        voice melody lines from adding spurious extensions (Cadd9, Gadd11,
        CMaj9, etc.) to clean triads.
        """
        now_ms = time.monotonic() * 1000.0

        # ── 1. Classify channels as polyphonic or monophonic ──────────────
        # Based on how many notes they are CURRENTLY holding (physically
        # active, not decaying). We must compute this before updating the
        # decay buffer so we use the live note count.
        poly_channels: Set[int] = set()   # ≥ poly_threshold live notes
        mono_channels: Set[int] = set()   # < poly_threshold live notes

        active_set: Set[tuple] = set()
        for ch_idx, notes in active_notes.items():
            if self._exclude_drums:
                drum_flag = is_drum[ch_idx] if ch_idx < len(is_drum) else False
                if drum_flag:
                    continue
            for note in notes:
                key = (ch_idx, note)
                active_set.add(key)
                self._decay_buf[key] = now_ms + self._decay_ms

            ch_live_count = len(notes)
            if ch_live_count >= self._poly_threshold:
                poly_channels.add(ch_idx)
            elif ch_live_count > 0:
                mono_channels.add(ch_idx)

        # Also classify channels that are only in the decay buffer
        # (recently released). Count their decaying notes toward polyphony.
        decaying_ch_counts: Dict[int, int] = {}
        for (ch_idx, note), exp in self._decay_buf.items():
            if (ch_idx, note) not in active_set:
                decaying_ch_counts[ch_idx] = decaying_ch_counts.get(ch_idx, 0) + 1
        for ch_idx, cnt in decaying_ch_counts.items():
            if ch_idx not in poly_channels and ch_idx not in mono_channels:
                if cnt >= self._poly_threshold:
                    poly_channels.add(ch_idx)
                elif cnt > 0:
                    mono_channels.add(ch_idx)

        # ── 1.5 Stale-note cleanup (single-channel re-articulation) ───────
        # If a channel struck brand-new notes while OTHER notes from that
        # SAME channel are still sitting in the decay buffer (released, not
        # physically active), clear that channel's own stale notes — a
        # single instrument re-voicing shouldn't keep blending with its own
        # previous notes for the rest of the decay window.
        freshly_struck_channels: Set[int] = set()
        for key in active_set:
            if key not in self._prev_active_set:
                freshly_struck_channels.add(key[0])

        if self._chord_cut_reset and freshly_struck_channels:
            stale_keys = [
                k for k in self._decay_buf
                if k[0] in freshly_struck_channels and k not in active_set
            ]
            for k in stale_keys:
                del self._decay_buf[k]

        self._prev_active_set = active_set

        expired = [k for k, exp in self._decay_buf.items()
                   if exp <= now_ms and k not in active_set]
        for k in expired:
            del self._decay_buf[k]

        # ── 2.5 Freshness-window tracking ──────────────────────────────────
        # Update each contributing channel's pitch-class signature and the
        # timestamp of its last actual change (not just continuing to hold
        # the same notes).
        ch_current_pcs: Dict[int, Set[int]] = {}
        for (ch_idx, note) in self._decay_buf:
            sounding = max(0, min(127, note + transpose))
            ch_current_pcs.setdefault(ch_idx, set()).add(sounding % 12)

        for ch_idx, pcs in ch_current_pcs.items():
            frozen_pcs = frozenset(pcs)
            if self._ch_prev_pcs.get(ch_idx) != frozen_pcs:
                self._ch_last_change_ms[ch_idx] = now_ms
                self._ch_prev_pcs[ch_idx] = frozen_pcs
        # Drop bookkeeping for channels no longer contributing at all
        for ch_idx in list(self._ch_prev_pcs.keys()):
            if ch_idx not in ch_current_pcs:
                del self._ch_prev_pcs[ch_idx]
                self._ch_last_change_ms.pop(ch_idx, None)

        # Determine "fresh" vs "lagging" channels relative to the most
        # recently changed channel in the current harmonic snapshot.
        # Only POLYPHONIC channels participate in this comparison — a
        # monophonic melody note changing (e.g. a passing tone) is not a
        # harmonic event and must never cause real chordal channels to be
        # marked "lagging" and excluded.
        lagging_channels: Set[int] = set()
        poly_current = {ch for ch in ch_current_pcs if ch in poly_channels}
        if self._chord_cut_reset and poly_current:
            change_times = [self._ch_last_change_ms.get(ch, now_ms) for ch in poly_current]
            latest_change = max(change_times)
            for ch_idx in poly_current:
                last_change = self._ch_last_change_ms.get(ch_idx, now_ms)
                if (latest_change - last_change) > self._freshness_window_ms:
                    lagging_channels.add(ch_idx)

            # Only actually exclude lagging channels if the FRESH ones alone
            # already form a valid, NAMEABLE chord on their own — otherwise
            # we'd risk losing information when the "freshest" channel is
            # just a lone melody ornament or a single passing note that
            # doesn't itself spell out a real chord (e.g. a one-note edit
            # in a comping channel while the actual harmony instrument is
            # untouched). Requiring a successful chord-name match (not just
            # "enough pitch classes") prevents the freshness window from
            # outvoting a clean, stable chord with an incomplete fragment.
            # Uses the SAME two-tier pitch-set builder as the main path so
            # the validity check matches what would actually be returned.
            if lagging_channels:
                fresh_pitches, fresh_pcs, fresh_channels = self._build_pitch_set(
                    poly_channels, lagging_channels, transpose
                )
                fresh_is_valid = (
                    len(fresh_pcs) >= self._min_pitch_classes and
                    len(fresh_channels) >= self._min_channels and
                    self._resolves_to_named_chord(fresh_pitches, fresh_pcs)
                )
                if not fresh_is_valid:
                    # Fresh material insufficient/unnameable on its own;
                    # don't exclude anyone — fall back to the full blend.
                    lagging_channels = set()

        # ── 3. Build final harmonic pitch set (lagging channels excluded) ──
        pitches, pitch_classes, all_contributing_channels = self._build_pitch_set(
            poly_channels, lagging_channels, transpose
        )

        # ── 4. Gate checks ────────────────────────────────────────────────
        if len(pitches) < self._min_notes:
            return ""

        if len(pitch_classes) < self._min_pitch_classes:
            return ""

        if len(all_contributing_channels) < self._min_channels:
            return ""

        return self._identify(pitches, pitch_classes)

    def reset(self):
        """Clear the decay buffer (call when playback stops or seeks)."""
        self._decay_buf.clear()
        self._prev_active_set.clear()
        self._ch_prev_pcs.clear()
        self._ch_last_change_ms.clear()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _resolves_to_named_chord(self, pitches: Set[int], pitch_classes: FrozenSet[int]) -> bool:
        """
        True if _identify() would return an actual chord name (root + quality)
        for this pitch set, rather than falling back to a raw space-separated
        list of note names (which means no entry in _CHORD_DB matched).
        """
        if not pitches or not pitch_classes:
            return False
        result = self._identify(pitches, pitch_classes)
        if not result:
            return False
        # The raw-note-name fallback joins multiple note names with spaces;
        # a real chord name never contains a space.
        return " " not in result

    def _identify(self, pitches: Set[int], pitch_classes: FrozenSet[int]) -> str:
        """
        Try every pitch class as the potential root and return the best match.
        pitch_classes is pre-filtered (two-tier) so only genuine chord tones
        are considered.
        """
        lowest_note = min(pitches)
        lowest_pc   = lowest_note % 12

        best_root    = -1
        best_quality = None
        best_score   = -1
        best_is_bass = False

        for root_pc in pitch_classes:
            intervals = frozenset((pc - root_pc) % 12 for pc in pitch_classes)

            root_pitches = sorted(p for p in pitches if p % 12 == root_pc)
            lowest_root  = root_pitches[0] if root_pitches else 0
            ext_filtered = frozenset(
                (p - lowest_root) for p in pitches
                if p >= lowest_root and (p - lowest_root) <= 24
            )
            ext_mod12 = frozenset(iv % 12 for iv in ext_filtered)

            for candidate_set, quality in _CHORD_DB:
                if candidate_set in _DYAD_SETS and len(pitch_classes) >= 3:
                    continue

                candidate_mod12 = frozenset(iv % 12 for iv in candidate_set)

                if not candidate_mod12.issubset(intervals):
                    has_extended = any(iv > 11 for iv in candidate_set)
                    if not has_extended:
                        continue
                    base_of_candidate = frozenset(iv % 12 for iv in candidate_set if iv <= 12)
                    if not base_of_candidate.issubset(intervals):
                        continue
                    if not candidate_mod12.issubset(ext_mod12):
                        continue

                score   = len(candidate_set)
                is_bass = (root_pc == lowest_pc)

                if (score > best_score or
                        (score == best_score and is_bass and not best_is_bass)):
                    best_score   = score
                    best_root    = root_pc
                    best_quality = quality
                    best_is_bass = is_bass
                break

        if best_root == -1 or best_quality is None:
            names = " ".join(sorted(NOTE_NAMES[pc] for pc in pitch_classes))
            return names or ""

        root_name = NOTE_NAMES[best_root]
        return f"{root_name}{best_quality}"