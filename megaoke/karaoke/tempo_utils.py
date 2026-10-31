"""
tempo_utils.py
----------------
Standalone, stateless tempo-map math utilities for MegaOke.

Purpose
-------
Python's MIDI playback engine currently tracks only elapsed milliseconds
(`playback_time_ms` in MidiPlayerThread, `abs_ms`/`start_ms` on lyric
lines/fragments) -- there is no tempo map and no BPM lookup anywhere in
the codebase today. This module provides that missing math, mirroring
the JS reference's tempo-handling formulas exactly (found across
parser.js's tempoMap construction / tickToMs helper, lyrics.js's
ticksToMs duration converter, and main.js's getCurrentBpm), so that once
parsers.py is extended to extract raw tempo events from a MIDI file (a
separate, not-yet-done phase) and audio.py is extended to expose the
current tick during playback (also a separate, not-yet-done phase), this
module already has correct, tested math ready to consume both.

This module is intentionally pure and stateless: every function takes
its inputs explicitly and returns a value, with no hidden state, no
class instance to construct, no dependency on Qt, threading, or any
other module in this codebase (including parsers.py and audio.py, which
were both unavailable while writing this file -- this module does not
need their internals, only a plain list of (tick, mpqn) tuples supplied
by whichever caller extracts them).

Unit convention: MILLISECONDS, not seconds (deliberate deviation from
the JS reference)
-----------------------------------------------------------------------
The JS reference (parser.js) builds its tempoMap with a cumulative
`time` field expressed in SECONDS:
    currentTime += (deltaTicks * currentMpqn) / (timeDiv * 1000000);
    ... return { tick, mpqn, time: currentTime };
Every function in this module instead produces and consumes a
`time_ms` field expressed in MILLISECONDS, because the rest of this
codebase already works exclusively in milliseconds (main.py's
`current_play_time_ms()`, `LyricLine.start_ms`, fragment `abs_ms`, etc.).
Working natively in ms here avoids introducing a unit-conversion seam at
every boundary between this module and the rest of the app. The
underlying math is otherwise identical to the JS reference -- only the
scale factor differs (dividing by `ppqn * 1000` instead of
`ppqn * 1000000`), and this is called out explicitly in each function's
docstring alongside the exact JS function it mirrors, so the
correspondence can be checked against the original source at any time.

Tempo map shape
----------------
A "tempo map" throughout this module is a list of dicts, sorted
ascending by `tick`, each shaped as:
    {"tick": <int>, "mpqn": <int>, "time_ms": <float>}
`mpqn` is microseconds-per-quarter-note (the raw unit MIDI tempo
meta-events use; this matches the JS reference's own field name and
unit exactly -- e.g. mpqn=500000 is the MIDI default, 120 BPM). `time_ms`
is the absolute playback time, in milliseconds, at which this tempo
change takes effect -- i.e. it is the cumulative/precomputed value, not
a duration.

`build_tempo_map()` below is the function that produces a tempo map of
this shape from a raw list of (tick, mpqn) events (e.g. once parsers.py
is extended to extract them from MIDI tempo meta-events). Every other
function in this module accepts an already-built tempo map as input.
"""

from __future__ import annotations

from typing import Dict, Iterable, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_MPQN = 500000       # Standard MIDI default tempo: 120 BPM.
DEFAULT_BPM = 120.0         # Fallback BPM used whenever no tempo map / entry is available.
DEFAULT_PPQN = 480          # Common default pulses-per-quarter-note, used only as a
                             # fallback if a caller does not supply one; the real ppqn
                             # for a given song always comes from that song's own MIDI
                             # header, never from this constant.


# ---------------------------------------------------------------------------
# Conversions between MIDI tempo units
# ---------------------------------------------------------------------------

def mpqn_to_bpm(mpqn: float) -> float:
    """
    Converts microseconds-per-quarter-note to beats-per-minute.
    Mirrors the formula used inline in main.js's getCurrentBpm():
        bpm = 60000000 / tm.mpqn
    Returns DEFAULT_BPM if `mpqn` is falsy/zero, to avoid a
    division-by-zero for a malformed tempo event.
    """
    if not mpqn:
        return DEFAULT_BPM
    return 60000000.0 / mpqn


def bpm_to_mpqn(bpm: float) -> float:
    """
    Converts beats-per-minute to microseconds-per-quarter-note. The
    exact inverse of mpqn_to_bpm(). Not directly present in the JS
    reference (which only ever converts mpqn -> bpm, never the other
    direction), but included here as a natural, low-risk companion
    function in case a future caller needs to go the other way (e.g.
    constructing a synthetic tempo map from a known BPM value). Returns
    DEFAULT_MPQN if `bpm` is falsy/zero, to avoid a division-by-zero.
    """
    if not bpm:
        return DEFAULT_MPQN
    return 60000000.0 / bpm


# ---------------------------------------------------------------------------
# Tempo map construction
# ---------------------------------------------------------------------------

def build_tempo_map(tempo_events: Iterable[Tuple[int, int]], ppqn: int) -> List[Dict]:
    """
    Builds a tempo map (see this module's top docstring for its exact
    shape) from a raw, unsorted iterable of (tick, mpqn) tuples --
    typically whatever a future parsers.py extracts directly from a
    MIDI file's tempo meta-events (0xFF 0x51 in the raw MIDI byte
    stream), matching how the JS reference's parseRawMidi() collects
    tempo events during its own track-parsing pass.

    Mirrors parser.js's tempoMap construction exactly:
        let currentTime = 0; let currentTick = 0; let currentMpqn = 500000;
        const tempoMap = tempos.map((t) => {
            const deltaTicks = t.tick - currentTick;
            if (deltaTicks > 0) {
                currentTime += (deltaTicks * currentMpqn) / (timeDiv * 1000000);
            }
            currentTick = t.tick;
            currentMpqn = t.mpqn;
            return { tick: t.tick, mpqn: t.mpqn, time: currentTime };
        });
    with the only change being that `time_ms` is produced instead of
    `time` in seconds -- see this module's top docstring for why.

    Also mirrors the JS reference's tick-0 fallback exactly:
        if (tempos.length === 0 || tempos[0].tick !== 0) {
            tempos.unshift({ tick: 0, mpqn: 500000 });
        }
    so a tempo map always has a well-defined tempo from tick 0 onward,
    even if the source MIDI file's first tempo event does not start
    exactly at tick 0.

    `tempo_events` does not need to be pre-sorted; this function sorts
    a local copy by tick before processing, mirroring how the JS
    reference explicitly sorts before building its tempoMap
    (`tempos.sort((a, b) => a.tick - b.tick);`).
    """
    events = sorted(tempo_events, key=lambda e: e[0])

    if not events or events[0][0] != 0:
        events = [(0, DEFAULT_MPQN)] + events

    tempo_map: List[Dict] = []
    current_time_ms = 0.0
    current_tick = 0
    current_mpqn = DEFAULT_MPQN

    for tick, mpqn in events:
        delta_ticks = tick - current_tick
        if delta_ticks > 0:
            # (delta_ticks * current_mpqn) is in "ticks * microseconds-per-quarter"
            # units; dividing by ppqn converts to microseconds elapsed; dividing by
            # a further 1000 converts microseconds -> milliseconds. The JS
            # reference divides by (timeDiv * 1000000) in one step to land on
            # SECONDS; dividing by (ppqn * 1000) instead lands on MILLISECONDS,
            # which is the only difference from the mirrored JS formula.
            current_time_ms += (delta_ticks * current_mpqn) / (ppqn * 1000.0)
        current_tick = tick
        current_mpqn = mpqn
        tempo_map.append({"tick": tick, "mpqn": mpqn, "time_ms": current_time_ms})

    return tempo_map


# ---------------------------------------------------------------------------
# Tempo map lookup
# ---------------------------------------------------------------------------

def get_active_tempo_entry(tempo_map: List[Dict], tick: int) -> Optional[Dict]:
    """
    Returns the tempo map entry that is active AT the given tick -- i.e.
    the entry with the largest `tick` value that is still <= the given
    tick. Returns None if `tempo_map` is empty.

    Mirrors the linear-scan-with-early-break pattern used repeatedly in
    the JS reference for this exact lookup (e.g. inside main.js's
    getCurrentBpm(), and inside parser.js's local `tickToMs` helper):
        let tObj = tempoMap[0];
        for (let i = 0; i < tempoMap.length; i++) {
            if (tick >= tempoMap[i].tick) tObj = tempoMap[i];
            else break;
        }
    Since `tempo_map` is expected to already be sorted ascending by tick
    (as produced by build_tempo_map()), a linear scan with early break is
    sufficient and matches the reference's own approach rather than
    introducing a different algorithm (e.g. binary search) that could
    behave subtly differently on malformed/unsorted input.
    """
    if not tempo_map:
        return None

    active = tempo_map[0]
    for entry in tempo_map:
        if entry["tick"] <= tick:
            active = entry
        else:
            break
    return active


def get_active_tempo_entry_by_time(tempo_map: List[Dict], time_ms: float) -> Optional[Dict]:
    """
    Same idea as get_active_tempo_entry(), but looks up by absolute
    playback time (milliseconds) instead of by tick. Mirrors the
    equivalent lookup inside the JS reference's getTickFromTime():
        let tObj = this.tempoMap[0];
        for (let i = 0; i < this.tempoMap.length; i++) {
            if (seconds >= this.tempoMap[i].time) tObj = this.tempoMap[i];
            else break;
        }
    with `time_ms` used in place of the JS reference's `seconds`, per
    this module's milliseconds convention.
    """
    if not tempo_map:
        return None

    active = tempo_map[0]
    for entry in tempo_map:
        if entry["time_ms"] <= time_ms:
            active = entry
        else:
            break
    return active


# ---------------------------------------------------------------------------
# Live BPM
# ---------------------------------------------------------------------------

def get_current_bpm(tempo_map: List[Dict], tick: int, rate: float = 1.0) -> float:
    """
    Returns the live, playback-rate-adjusted BPM at the given tick.

    Mirrors main.js's getCurrentBpm() exactly:
        getCurrentBpm(tick) {
            let bpm = 120;
            if (this.lyricsEngine && this.lyricsEngine.tempoMap) {
                for (let tm of this.lyricsEngine.tempoMap) {
                    if (tm.tick <= tick) {
                        if (tm.mpqn) bpm = 60000000 / tm.mpqn;
                        else bpm = tm.bpm || tm.tempo || 120;
                    } else break;
                }
            }
            const rate = (this.audio && this.audio.currentPlaybackRate)
                ? this.audio.currentPlaybackRate : 1.0;
            return bpm * rate;
        }
    including its fallback chain (prefer `mpqn` if present, else a
    `bpm`/`tempo` field, else the 120 BPM default) and its final
    multiplication by the live playback rate, so a tempo change (key/
    tempo remote command) is reflected immediately the next time this
    is called, exactly as in the JS reference. This is the function
    intended to be exposed as `get_current_bpm()` on the host app object
    (mirroring `this.app.getCurrentBpm` being called directly from
    network.js when building clock-anchor / line-flip packets) once
    main.py is wired up -- this module only provides the underlying
    math; main.py will own the thin wrapper that calls this with its own
    tempo_map/tick/rate values.
    """
    bpm = DEFAULT_BPM
    entry = get_active_tempo_entry(tempo_map, tick)
    if entry is not None:
        mpqn = entry.get("mpqn")
        if mpqn:
            bpm = mpqn_to_bpm(mpqn)
        else:
            bpm = entry.get("bpm") or entry.get("tempo") or DEFAULT_BPM
    return bpm * rate


# ---------------------------------------------------------------------------
# Tick <-> millisecond conversion
# ---------------------------------------------------------------------------

def tick_to_ms(tempo_map: List[Dict], tick: int, ppqn: int) -> float:
    """
    Converts an ABSOLUTE tick position to an absolute playback time in
    milliseconds.

    Mirrors parser.js's local `tickToMs` helper (used while computing
    each lyric syllable's startMs/endMs during MIDI parsing):
        const tickToMs = (tick) => {
            let tObj = tempoMap[0];
            for (let i = 0; i < tempoMap.length; i++) {
                if (tick >= tempoMap[i].tick) tObj = tempoMap[i];
                else break;
            }
            const deltaTicks = tick - tObj.tick;
            const deltaSeconds = (deltaTicks * tObj.mpqn) / (currentPPQN * 1000000);
            return (tObj.time + deltaSeconds) * 1000;
        };
    Note the JS version itself multiplies by 1000 at the very end to
    convert its internal seconds-based `time` into the milliseconds it
    actually returns -- i.e. the JS reference's own public return value
    for this helper is ALREADY in milliseconds, same as this function.
    The only structural difference here is that this module's tempo map
    already stores `time_ms` natively (see this module's top docstring),
    so no final *1000 conversion step is needed on this side.

    Returns 0.0 if `tempo_map` is empty.
    """
    entry = get_active_tempo_entry(tempo_map, tick)
    if entry is None:
        return 0.0

    delta_ticks = tick - entry["tick"]
    delta_ms = (delta_ticks * entry["mpqn"]) / (ppqn * 1000.0)
    return entry["time_ms"] + delta_ms


def ms_to_tick(tempo_map: List[Dict], time_ms: float, ppqn: int) -> float:
    """
    Converts an absolute playback time in milliseconds to an absolute
    tick position. The inverse of tick_to_ms().

    Mirrors audio.js's getTickFromTime() exactly:
        getTickFromTime(seconds) {
            let tObj = this.tempoMap[0];
            for (let i = 0; i < this.tempoMap.length; i++) {
                if (seconds >= this.tempoMap[i].time) tObj = this.tempoMap[i];
                else break;
            }
            const timeSinceTempo = seconds - tObj.time;
            const ticksSinceTempo = (timeSinceTempo * 1000000 * this.currentPPQN) / tObj.mpqn;
            return tObj.tick + ticksSinceTempo;
        }
    with `time_ms` used in place of the JS reference's `seconds`
    throughout, per this module's milliseconds convention -- the scale
    factor is adjusted from *1000000 to *1000 to account for the input
    already being in milliseconds rather than seconds (i.e. one factor
    of 1000 is already "used up" by the input unit itself).

    Returns 0.0 if `tempo_map` is empty.
    """
    entry = get_active_tempo_entry_by_time(tempo_map, time_ms)
    if entry is None:
        return 0.0

    time_since_tempo_ms = time_ms - entry["time_ms"]
    ticks_since_tempo = (time_since_tempo_ms * 1000.0 * ppqn) / entry["mpqn"]
    return entry["tick"] + ticks_since_tempo


def duration_ticks_to_ms(tempo_map: List[Dict], ticks: float, reference_tick: int, ppqn: int) -> float:
    """
    Converts a tick DURATION (a delta/span of ticks, not an absolute
    position) to milliseconds, using whichever tempo is active at
    `reference_tick`.

    Mirrors lyrics.js's ticksToMs() exactly:
        ticksToMs(ticks, currentTickRef) {
            if (ticks <= 0) return 0;
            let mpqn = 500000;
            for (let i = 0; i < this.tempoMap.length; i++) {
                if (this.tempoMap[i].tick <= currentTickRef) {
                    mpqn = this.tempoMap[i].mpqn;
                } else break;
            }
            return (ticks * mpqn) / (this.ppqn * 1000);
        }
    Note this JS function already divides by (ppqn * 1000), i.e. its
    return value is ALREADY in milliseconds -- unlike tickToMs/
    getTickFromTime above (which needed a seconds<->ms adjustment when
    mirrored), this formula needed NO scale-factor change at all,
    since the JS reference itself was already doing millisecond-based
    duration math here. This is the one function in this module that is
    a byte-for-byte formula match to its JS counterpart.

    This is the function intended for converting the fixed 8-syllable-
    lookahead / gap-detection windows used in 4-line and countdown
    logic (mirroring how lyrics.js uses ticksToMs for its own countdown
    threshold checks), once that logic is ported to operate on ticks.

    Returns 0.0 if `ticks` is <= 0, matching the JS reference's own
    early-return guard.
    """
    if ticks <= 0:
        return 0.0

    entry = get_active_tempo_entry(tempo_map, reference_tick)
    mpqn = entry["mpqn"] if entry is not None else DEFAULT_MPQN
    return (ticks * mpqn) / (ppqn * 1000.0)