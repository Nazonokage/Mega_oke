"""
remote_protocol.py
--------------------
Standalone binary wire-protocol definitions for MegaOke's remote control
layer.

Purpose
-------
Defines the opcode numbers and exact byte layouts used for the
HIGH-FREQUENCY / low-latency remote messages, and provides pack/unpack
functions to convert between plain Python values and the raw bytes sent
over the socket. This module has NO knowledge of sockets, threading, Qt,
or the KaraokeApp class -- it is purely "given these values, produce
these bytes" and "given these bytes, produce these values."

Scope: which actions get a binary opcode, and which stay JSON
----------------------------------------------------------------
The JS reference (network.js) was checked carefully for this. Its binary
opcode switch (`handleBinaryMessage`) only covers opcodes 0-8:
    0 = Play/Pause (no payload)
    1 = Play Song Code (opcode + UTF-8 code string)
    2 = Reserve Song Code (opcode + UTF-8 code string)
    3 = Volume (opcode + signed int8)
    4 = Key/Pitch (opcode + signed int8)
    5 = Tempo (opcode + signed int8)
    6 = Clock Anchor (opcode + tick int32 + hostTime float64 + bpm float32)
    7 = Line Flip, 2-line mode (opcode + top/bot/act uint8 + tick int32 + bpm float32)
    8 = Countdown/interlude text (opcode + UTF-8 string)
Opcode 9 (Database payload) is also sent as binary in the JS reference
(`compileDatabaseToBinary` in main.js), even though it is not decoded
inside network.js's own switch statement -- it is produced there and
consumed elsewhere. It is included here for completeness/symmetry.

Everything else the JS reference sends over the wire -- reserve-with-
priority ("priority"/"insert"), cancel/remove, melody, replay/restart,
next/skip, stop -- stays as plain JSON messages dispatched by *action
name string*, not a binary opcode, even in that "optimized" JS build.
This module deliberately mirrors that same split rather than inventing
new binary opcodes for those actions: they are low-frequency (a person
does not reserve/cancel/change melody dozens of times per second the way
lyric lines flip or the clock anchor repeats), so the bytes saved by
binary-packing them would be negligible compared to the added protocol
complexity. Those actions continue to be dispatched through
remote_actions.py's registry using plain action-name strings + JSON (or
whatever transport encoding remote_server.py already uses for JSON
messages) -- this module does not touch that path at all.

Opcode 10 (Four-Line Flip) is a Python-only addition, agreed on during
planning, with no JS-reference equivalent, since the JS version does not
have an equivalent "4 Lines" display mode. Its shape deliberately follows
the same design pattern as opcode 7 (compact, fixed-size, carries tick +
live BPM alongside the index data) rather than introducing a different
style of packet.

Design notes / assumptions
---------------------------
- Byte order is little-endian throughout ('<' struct prefix), matching
  the JS reference's explicit use of `true` (littleEndian) in every
  DataView.setInt32/setFloat32/setFloat64 call it makes. There is no
  strict technical requirement to match this (Python's remote_server.py
  is a different transport than the JS Electron relay, and the two are
  not intended to talk to each other), but matching keeps the design
  philosophy consistent and leaves the door open for shared tooling
  later without an endianness surprise.

- Line-index fields (top/bot/act for opcode 7; the four slot indices +
  active_slot for opcode 10) are packed as UNSIGNED single bytes
  (struct 'B', range 0-255), exactly matching the JS reference's use of
  Uint8Array/`view[1]` for these fields. This was flagged during
  planning as an open decision: a song with more than 255 lyric lines
  would overflow this field. Kept at 1 byte here for exact JS parity by
  default; widening every occurrence of 'B' below to 'H' (unsigned
  16-bit, 0-65535) throughout opcodes 7 and 10 is a mechanical, well-
  contained change if that ceiling ever turns out to matter -- flagging
  again here since it was never explicitly confirmed either way.

- Volume/Key/Tempo delta fields are packed as SIGNED single bytes
  (struct 'b', range -128..127), matching the JS reference's explicit
  use of `Int8Array` for these three fields. This module only packs and
  unpacks the raw signed value -- it does NOT interpret what a given
  magnitude *means* (e.g. the JS reference's dual-mode "small values are
  a relative delta, larger values are an absolute set" interpretation
  for volume). That interpretation is business logic and belongs in
  whatever handler main.py eventually registers for the volume action
  in remote_actions.py, not here. This was flagged as an open question
  during planning and is intentionally left unresolved by this file.

- Tick fields are packed as SIGNED 32-bit integers (struct 'i'),
  matching the JS reference's `Int32` choice.

- BPM fields are packed as 32-bit floats (struct 'f'), matching the JS
  reference's `Float32`.

- The clock anchor's host-time field is packed as a 64-bit float
  (struct 'd'), matching the JS reference's `Float64`.

- Variable-length text opcodes (1, 2, 8, 9) are encoded as UTF-8 bytes
  with no explicit length prefix -- the opcode byte is the only header,
  and the remainder of the buffer is the string, exactly matching how
  the JS reference decodes them (`view.slice(1)` then TextDecoder). This
  relies on the transport layer (remote_server.py) delivering each
  message as one discrete frame (which a WebSocket message already is by
  nature), not on any length field inside this module's own payloads.

- This module raises `ProtocolDecodeError` for malformed/truncated
  buffers rather than letting a raw struct.error or UnicodeDecodeError
  propagate, so a corrupted or unexpected packet from a remote can be
  caught and logged by the caller instead of crashing the receive loop.

- `decode_message()` cross-references opcode numbers 0-5 (the inbound,
  remote-to-host command opcodes) against the ACTION_* constants already
  defined in remote_actions.py, so its output can be handed directly to
  `RemoteActionRegistry.dispatch()` without the caller needing its own
  opcode-to-action-name lookup table. This is an intentional dependency
  on remote_actions.py (already built) -- opcodes 6-10 (host-to-remote
  sync data) have no action-name mapping, since they are never dispatched
  through the action registry; they are consumed by lyrics_sync.py /
  tempo_utils.py instead.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any, Dict, Optional

from megaoke.services.remote.actions import (
    ACTION_PLAY_PAUSE,
    ACTION_PLAY,
    ACTION_RESERVE,
    ACTION_VOLUME,
    ACTION_KEY,
    ACTION_TEMPO,
)


# ---------------------------------------------------------------------------
# Opcode constants
# ---------------------------------------------------------------------------

OPCODE_PLAY_PAUSE = 0
OPCODE_PLAY_CODE = 1
OPCODE_RESERVE_CODE = 2
OPCODE_VOLUME = 3
OPCODE_KEY = 4
OPCODE_TEMPO = 5
OPCODE_CLOCK_ANCHOR = 6
OPCODE_LINE_FLIP_2LINE = 7
OPCODE_COUNTDOWN = 8
OPCODE_DATABASE = 9
OPCODE_LINE_FLIP_4LINE = 10  # Python-only addition; no JS-reference equivalent.

# Maps the inbound (remote -> host) opcodes to the canonical action name
# strings already defined in remote_actions.py, so decode_message() can
# hand its result straight to RemoteActionRegistry.dispatch().
_INBOUND_OPCODE_TO_ACTION: Dict[int, str] = {
    OPCODE_PLAY_PAUSE: ACTION_PLAY_PAUSE,
    OPCODE_PLAY_CODE: ACTION_PLAY,
    OPCODE_RESERVE_CODE: ACTION_RESERVE,
    OPCODE_VOLUME: ACTION_VOLUME,
    OPCODE_KEY: ACTION_KEY,
    OPCODE_TEMPO: ACTION_TEMPO,
}


class ProtocolDecodeError(Exception):
    """
    Raised when a buffer cannot be decoded as a valid message for the
    opcode it claims to be (too short, wrong opcode byte, invalid UTF-8,
    etc.). Callers (e.g. remote_server.py's receive loop) are expected to
    catch this per-message so one malformed packet from a remote cannot
    take down the whole receive loop.
    """
    pass


# ---------------------------------------------------------------------------
# Struct format strings (documented alongside each opcode's pack/unpack
# functions below, repeated here as a single at-a-glance reference).
# ---------------------------------------------------------------------------
# Opcode 0  (Play/Pause):        '<B'          ->  1 byte  total
# Opcode 3  (Volume):            '<Bb'         ->  2 bytes total
# Opcode 4  (Key):               '<Bb'         ->  2 bytes total
# Opcode 5  (Tempo):             '<Bb'         ->  2 bytes total
# Opcode 6  (Clock Anchor):      '<Bidf'       -> 17 bytes total
# Opcode 7  (Line Flip 2-line):  '<BBBBif'     -> 12 bytes total
# Opcode 10 (Line Flip 4-line):  '<BBBBBBif'   -> 14 bytes total
# Opcodes 1, 2, 8, 9 are variable-length (opcode byte + UTF-8 text/JSON).

_FMT_PLAY_PAUSE = "<B"
_FMT_INT8_PAYLOAD = "<Bb"          # shared by Volume, Key, Tempo
_FMT_CLOCK_ANCHOR = "<Bidf"
_FMT_LINE_FLIP_2LINE = "<BBBBif"
_FMT_LINE_FLIP_4LINE = "<BBBBBBif"


# ---------------------------------------------------------------------------
# Opcode 0: Play/Pause (remote -> host, no payload)
# ---------------------------------------------------------------------------

def pack_play_pause() -> bytes:
    """Packs a Play/Pause toggle message. 1 byte total, no payload."""
    return struct.pack(_FMT_PLAY_PAUSE, OPCODE_PLAY_PAUSE)


def unpack_play_pause(buffer: bytes) -> None:
    """
    Validates a Play/Pause message. There is no payload to return; this
    function exists purely for symmetry with the other unpack_* functions
    and to raise ProtocolDecodeError if the buffer is malformed.
    """
    try:
        struct.unpack(_FMT_PLAY_PAUSE, buffer)
    except struct.error as exc:
        raise ProtocolDecodeError(f"Malformed Play/Pause message: {exc}") from exc


# ---------------------------------------------------------------------------
# Opcodes 1 & 2: Play Song Code / Reserve Song Code (remote -> host)
# ---------------------------------------------------------------------------
# Shape: opcode byte (1) + UTF-8 encoded code string (variable length).
# Both opcodes share identical framing, differing only in the opcode
# number, so one pair of helper functions serves both.

def _pack_opcode_with_text(opcode: int, text: str) -> bytes:
    return bytes([opcode]) + text.encode("utf-8")


def _unpack_opcode_with_text(buffer: bytes, expected_opcode: int) -> str:
    if not buffer:
        raise ProtocolDecodeError("Empty buffer; expected at least an opcode byte.")
    actual_opcode = buffer[0]
    if actual_opcode != expected_opcode:
        raise ProtocolDecodeError(
            f"Opcode mismatch: expected {expected_opcode}, got {actual_opcode}."
        )
    try:
        return buffer[1:].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtocolDecodeError(f"Invalid UTF-8 payload: {exc}") from exc


def pack_play_code(code: str) -> bytes:
    """Packs a 'play this song code now' message. Opcode 1 + UTF-8 code string."""
    return _pack_opcode_with_text(OPCODE_PLAY_CODE, code)


def unpack_play_code(buffer: bytes) -> str:
    """Unpacks an opcode-1 message, returning the song code string."""
    return _unpack_opcode_with_text(buffer, OPCODE_PLAY_CODE)


def pack_reserve_code(code: str) -> bytes:
    """Packs a 'reserve this song code' message. Opcode 2 + UTF-8 code string."""
    return _pack_opcode_with_text(OPCODE_RESERVE_CODE, code)


def unpack_reserve_code(buffer: bytes) -> str:
    """Unpacks an opcode-2 message, returning the song code string."""
    return _unpack_opcode_with_text(buffer, OPCODE_RESERVE_CODE)


# ---------------------------------------------------------------------------
# Opcodes 3, 4, 5: Volume / Key / Tempo (remote -> host, signed int8 payload)
# ---------------------------------------------------------------------------

def _pack_int8_payload(opcode: int, value: int) -> bytes:
    if not -128 <= value <= 127:
        raise ValueError(
            f"Value {value} out of range for signed int8 payload (opcode {opcode})."
        )
    return struct.pack(_FMT_INT8_PAYLOAD, opcode, value)


def _unpack_int8_payload(buffer: bytes, expected_opcode: int) -> int:
    try:
        actual_opcode, value = struct.unpack(_FMT_INT8_PAYLOAD, buffer)
    except struct.error as exc:
        raise ProtocolDecodeError(f"Malformed int8-payload message: {exc}") from exc
    if actual_opcode != expected_opcode:
        raise ProtocolDecodeError(
            f"Opcode mismatch: expected {expected_opcode}, got {actual_opcode}."
        )
    return value


def pack_volume(value: int) -> bytes:
    """
    Packs a Volume message. Opcode 3 + signed int8 value. `value`'s
    meaning (relative delta vs. absolute set) is NOT interpreted here --
    see this module's top docstring.
    """
    return _pack_int8_payload(OPCODE_VOLUME, value)


def unpack_volume(buffer: bytes) -> int:
    """Unpacks an opcode-3 message, returning the raw signed int8 value."""
    return _unpack_int8_payload(buffer, OPCODE_VOLUME)


def pack_key(value: int) -> bytes:
    """Packs a Key/Transpose message. Opcode 4 + signed int8 value."""
    return _pack_int8_payload(OPCODE_KEY, value)


def unpack_key(buffer: bytes) -> int:
    """Unpacks an opcode-4 message, returning the raw signed int8 value."""
    return _unpack_int8_payload(buffer, OPCODE_KEY)


def pack_tempo(value: int) -> bytes:
    """Packs a Tempo message. Opcode 5 + signed int8 value."""
    return _pack_int8_payload(OPCODE_TEMPO, value)


def unpack_tempo(buffer: bytes) -> int:
    """Unpacks an opcode-5 message, returning the raw signed int8 value."""
    return _unpack_int8_payload(buffer, OPCODE_TEMPO)


# ---------------------------------------------------------------------------
# Opcode 6: Clock Anchor (host -> remote)
# ---------------------------------------------------------------------------

@dataclass
class ClockAnchor:
    """Decoded payload of an opcode-6 Clock Anchor message."""
    tick: int
    host_time_ms: float
    bpm: float


def pack_clock_anchor(tick: int, host_time_ms: float, bpm: float) -> bytes:
    """
    Packs a Clock Anchor message. 17 bytes total:
        opcode(1) + tick int32(4) + host_time_ms float64(8) + bpm float32(4).
    `tick` and `bpm` are expected to come from tempo_utils.py /
    audio.py once those exist; this function only packs whatever values
    it is given.
    """
    return struct.pack(_FMT_CLOCK_ANCHOR, OPCODE_CLOCK_ANCHOR, int(tick), float(host_time_ms), float(bpm))


def unpack_clock_anchor(buffer: bytes) -> ClockAnchor:
    """Unpacks an opcode-6 message into a ClockAnchor."""
    try:
        opcode, tick, host_time_ms, bpm = struct.unpack(_FMT_CLOCK_ANCHOR, buffer)
    except struct.error as exc:
        raise ProtocolDecodeError(f"Malformed Clock Anchor message: {exc}") from exc
    if opcode != OPCODE_CLOCK_ANCHOR:
        raise ProtocolDecodeError(
            f"Opcode mismatch: expected {OPCODE_CLOCK_ANCHOR}, got {opcode}."
        )
    return ClockAnchor(tick=tick, host_time_ms=host_time_ms, bpm=bpm)


# ---------------------------------------------------------------------------
# Opcode 7: Line Flip, 2-line mode (host -> remote)
# ---------------------------------------------------------------------------

@dataclass
class LineFlip2Line:
    """Decoded payload of an opcode-7 Line Flip (2-line mode) message."""
    top_idx: int
    bot_idx: int
    active_idx: int
    tick: int
    bpm: float


def pack_line_flip_2line(top_idx: int, bot_idx: int, active_idx: int, tick: int, bpm: float) -> bytes:
    """
    Packs a 2-line Line Flip message. 12 bytes total:
        opcode(1) + top(1) + bot(1) + act(1) + tick int32(4) + bpm float32(4).
    Line-index fields are unsigned bytes (0-255) -- see this module's top
    docstring for the documented ceiling this implies and how to widen it
    if ever needed. Expected to be called with the values produced by
    `lyrics_sync.LyricsSyncManager.compute_2line_flip()` once main.py is
    wired up, though this function itself takes plain ints and has no
    dependency on lyrics_sync.py.
    """
    for name, val in (("top_idx", top_idx), ("bot_idx", bot_idx), ("active_idx", active_idx)):
        if not 0 <= val <= 255:
            raise ValueError(f"{name}={val} out of range for unsigned byte (0-255).")
    return struct.pack(
        _FMT_LINE_FLIP_2LINE,
        OPCODE_LINE_FLIP_2LINE,
        top_idx, bot_idx, active_idx,
        int(tick), float(bpm),
    )


def unpack_line_flip_2line(buffer: bytes) -> LineFlip2Line:
    """Unpacks an opcode-7 message into a LineFlip2Line."""
    try:
        opcode, top_idx, bot_idx, active_idx, tick, bpm = struct.unpack(_FMT_LINE_FLIP_2LINE, buffer)
    except struct.error as exc:
        raise ProtocolDecodeError(f"Malformed 2-line Line Flip message: {exc}") from exc
    if opcode != OPCODE_LINE_FLIP_2LINE:
        raise ProtocolDecodeError(
            f"Opcode mismatch: expected {OPCODE_LINE_FLIP_2LINE}, got {opcode}."
        )
    return LineFlip2Line(top_idx=top_idx, bot_idx=bot_idx, active_idx=active_idx, tick=tick, bpm=bpm)


# ---------------------------------------------------------------------------
# Opcode 8: Countdown / interlude text (host -> remote)
# ---------------------------------------------------------------------------

def pack_countdown(text: str) -> bytes:
    """Packs a Countdown/interlude text message. Opcode 8 + UTF-8 string."""
    return _pack_opcode_with_text(OPCODE_COUNTDOWN, text)


def unpack_countdown(buffer: bytes) -> str:
    """Unpacks an opcode-8 message, returning the countdown/interlude text."""
    return _unpack_opcode_with_text(buffer, OPCODE_COUNTDOWN)


# ---------------------------------------------------------------------------
# Opcode 9: Database payload (host -> remote)
# ---------------------------------------------------------------------------

def pack_database(json_text: str) -> bytes:
    """
    Packs a Database payload message. Opcode 9 + UTF-8 JSON text. The
    caller is responsible for producing `json_text` (e.g. via
    `json.dumps(...)`) -- this function does not serialize anything
    itself, matching how opcode 1/2/8 also take pre-formed strings.
    """
    return _pack_opcode_with_text(OPCODE_DATABASE, json_text)


def unpack_database(buffer: bytes) -> str:
    """
    Unpacks an opcode-9 message, returning the raw JSON text. The caller
    is responsible for parsing it (e.g. via `json.loads(...)`) -- this
    function does not parse it itself.
    """
    return _unpack_opcode_with_text(buffer, OPCODE_DATABASE)


# ---------------------------------------------------------------------------
# Opcode 10: Line Flip, 4-line mode (host -> remote) -- Python-only addition
# ---------------------------------------------------------------------------

@dataclass
class LineFlip4Line:
    """Decoded payload of an opcode-10 Line Flip (4-line mode) message."""
    slot_indices: tuple  # (slot0, slot1, slot2, slot3)
    active_slot: int
    tick: int
    bpm: float


def pack_line_flip_4line(slot_indices, active_slot: int, tick: int, bpm: float) -> bytes:
    """
    Packs a 4-line Line Flip message. 14 bytes total:
        opcode(1) + slot0(1) + slot1(1) + slot2(1) + slot3(1)
        + active_slot(1) + tick int32(4) + bpm float32(4).

    `slot_indices` must contain exactly 4 values, each an unsigned byte
    (0-255) -- matching main.py's existing use of -1 as an out-of-range
    sentinel is NOT directly representable in an unsigned byte; callers
    should map any sentinel value to 255 (or another agreed-upon
    reserved value) before calling this function. This mapping decision
    is intentionally left to the caller (main.py, once wired up) rather
    than silently handled here, since main.py's exact sentinel convention
    was not confirmed while writing this file.

    Expected to be called with the values produced by
    `lyrics_sync.LyricsSyncManager.compute_4line_flip()` once main.py is
    wired up, though this function itself takes plain values and has no
    dependency on lyrics_sync.py.
    """
    slots = list(slot_indices)
    if len(slots) != 4:
        raise ValueError(f"slot_indices must contain exactly 4 values, got {len(slots)}.")
    for i, val in enumerate(slots):
        if not 0 <= val <= 255:
            raise ValueError(f"slot_indices[{i}]={val} out of range for unsigned byte (0-255).")
    if not 0 <= active_slot <= 255:
        raise ValueError(f"active_slot={active_slot} out of range for unsigned byte (0-255).")

    return struct.pack(
        _FMT_LINE_FLIP_4LINE,
        OPCODE_LINE_FLIP_4LINE,
        slots[0], slots[1], slots[2], slots[3],
        active_slot,
        int(tick), float(bpm),
    )


def unpack_line_flip_4line(buffer: bytes) -> LineFlip4Line:
    """Unpacks an opcode-10 message into a LineFlip4Line."""
    try:
        (opcode, slot0, slot1, slot2, slot3,
         active_slot, tick, bpm) = struct.unpack(_FMT_LINE_FLIP_4LINE, buffer)
    except struct.error as exc:
        raise ProtocolDecodeError(f"Malformed 4-line Line Flip message: {exc}") from exc
    if opcode != OPCODE_LINE_FLIP_4LINE:
        raise ProtocolDecodeError(
            f"Opcode mismatch: expected {OPCODE_LINE_FLIP_4LINE}, got {opcode}."
        )
    return LineFlip4Line(
        slot_indices=(slot0, slot1, slot2, slot3),
        active_slot=active_slot,
        tick=tick,
        bpm=bpm,
    )


# ---------------------------------------------------------------------------
# Generic dispatcher: decode any inbound (remote -> host) opcode 0-5
# ---------------------------------------------------------------------------

@dataclass
class DecodedInboundMessage:
    """
    Result of decode_message() for opcodes 0-5 (the remote-to-host
    command opcodes). `action` is a canonical action-name string already
    defined in remote_actions.py, ready to be passed directly into
    `RemoteActionRegistry.dispatch(action, payload, app=...)`.
    `payload` holds whatever value opcode-specific unpacking produced
    (a code string for play/reserve, a raw signed int for volume/key/
    tempo, or None for play_pause).
    """
    opcode: int
    action: str
    payload: Optional[Any]


def decode_message(buffer: bytes) -> DecodedInboundMessage:
    """
    Decodes a raw inbound (remote -> host) message buffer for opcodes
    0-5, returning a DecodedInboundMessage ready to hand to
    RemoteActionRegistry.dispatch().

    Opcodes 6-10 are host-to-remote sync payloads and are NOT handled by
    this function -- decode those directly with unpack_clock_anchor(),
    unpack_line_flip_2line(), unpack_countdown(), unpack_database(), or
    unpack_line_flip_4line() instead, since they do not correspond to a
    dispatchable action and have no single unified return shape with the
    command opcodes.

    Raises ProtocolDecodeError for an empty buffer, an opcode outside the
    0-5 range, or any malformed payload for the opcode found.
    """
    if not buffer:
        raise ProtocolDecodeError("Empty buffer; expected at least an opcode byte.")

    opcode = buffer[0]

    if opcode == OPCODE_PLAY_PAUSE:
        unpack_play_pause(buffer)
        return DecodedInboundMessage(opcode=opcode, action=ACTION_PLAY_PAUSE, payload=None)

    if opcode == OPCODE_PLAY_CODE:
        code = unpack_play_code(buffer)
        return DecodedInboundMessage(opcode=opcode, action=ACTION_PLAY, payload=code)

    if opcode == OPCODE_RESERVE_CODE:
        code = unpack_reserve_code(buffer)
        return DecodedInboundMessage(opcode=opcode, action=ACTION_RESERVE, payload=code)

    if opcode == OPCODE_VOLUME:
        value = unpack_volume(buffer)
        return DecodedInboundMessage(opcode=opcode, action=ACTION_VOLUME, payload=value)

    if opcode == OPCODE_KEY:
        value = unpack_key(buffer)
        return DecodedInboundMessage(opcode=opcode, action=ACTION_KEY, payload=value)

    if opcode == OPCODE_TEMPO:
        value = unpack_tempo(buffer)
        return DecodedInboundMessage(opcode=opcode, action=ACTION_TEMPO, payload=value)

    raise ProtocolDecodeError(
        f"Opcode {opcode} is not a recognized inbound (remote -> host) command opcode "
        f"(expected one of 0-5). Opcodes 6-10 are host-to-remote only and are not "
        f"handled by decode_message()."
    )