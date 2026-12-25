"""
queue_manager.py
-----------------
Standalone, network-agnostic song queue manager for MegaOke.

Purpose
-------
Replaces the bare list-of-code-strings queue (`self.song_queue` in main.py)
with a list of structured entries, each carrying a unique, monotonically
increasing `slot_id`. This makes it possible to unambiguously target ONE
specific reservation for cancellation/removal even when the same song code
appears multiple times in the queue -- something a bare code string cannot
do (Python's `list.remove(code)` only ever removes the FIRST match).

Design notes / assumptions (pending confirmation, kept minimal per project
rules -- nothing beyond what was explicitly discussed is included):

- slot_id is assigned in-memory and resets to 1 each time QueueManager is
  constructed (i.e. resets per app session, NOT persisted across restarts).
  If persistence across restarts is wanted later, the counter's starting
  value can be seeded from a saved value at construction time.
- Queue entries currently carry ONLY `slot_id` and `code`. No timestamp or
  "reserved by" field has been added, since that was not yet confirmed.
- This module has NO knowledge of networking/broadcasting. It is a pure
  data structure + operations module. The caller (main.py) is responsible
  for calling its own broadcast function after every mutating call here,
  per the "every mutation must broadcast immediately" rule agreed on for
  the remote-control upgrade.
- This module has NO knowledge of the Qt/painter UI. Display windowing/
  pagination (e.g. `queue_display_limit`) stays the responsibility of the
  caller, exactly as it does today in `update_queue_ui()`.

Nothing in this file removes, replaces, or reaches into any existing
main.py logic. It is purely additive and stands on its own until main.py
is explicitly wired up to use it in a later step.
"""

from __future__ import annotations

import json
import os
import random
from typing import List, Optional, Iterable


class QueueEntry:
    """
    A single reservation in the song queue.

    Attributes:
        slot_id (int): Unique, monotonically increasing identifier for this
            specific reservation. Never reused within a session. This is
            the value that should be sent to/received from the remote
            control layer when targeting a specific queue entry (e.g. for
            cancellation), NOT the song code, since song codes can repeat.
        code (str): The normalized (unpadded) song code string, matching
            the same normalization already used by `song_queue` in
            main.py (see `reserve_song()`'s comment about storing the
            normalized code rather than the zero-padded input code).
    """

    __slots__ = ("slot_id", "code")

    def __init__(self, slot_id: int, code: str):
        self.slot_id = slot_id
        self.code = code

    def __repr__(self):
        return f"QueueEntry(slot_id={self.slot_id}, code={self.code!r})"

    def __eq__(self, other):
        if isinstance(other, QueueEntry):
            return self.slot_id == other.slot_id
        return NotImplemented

    def __hash__(self):
        return hash(self.slot_id)


class QueueManager:
    """
    Owns the ordered list of QueueEntry objects and all operations that
    add, remove, reorder, or inspect them.

    This class intentionally does not know about Qt, painters, sockets,
    or broadcasting. It is meant to be a small, easily testable core that
    main.py wires into the rest of the application.
    """

    def __init__(self):
        self._entries: List[QueueEntry] = []
        self._next_slot_id: int = 1

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _allocate_slot_id(self) -> int:
        """Returns a fresh, never-before-used slot_id and advances the counter."""
        sid = self._next_slot_id
        self._next_slot_id += 1
        return sid

    # ------------------------------------------------------------------
    # Mutating operations
    # ------------------------------------------------------------------

    def add(self, code: str) -> QueueEntry:
        """
        Reserves `code` at the END of the queue (standard reservation).
        Mirrors the current behavior of `reserve_song()` in main.py, which
        does `self.song_queue.append(queue_code)`.

        Returns the newly created QueueEntry (so the caller can, for
        example, immediately log or broadcast its slot_id).
        """
        entry = QueueEntry(self._allocate_slot_id(), code)
        self._entries.append(entry)
        return entry

    def add_priority(self, code: str) -> QueueEntry:
        """
        Reserves `code` at the FRONT of the queue (priority/"First Reserve").
        Mirrors the current behavior of `reserve_song_first()` in main.py,
        which does `self.song_queue.insert(0, queue_code)`.

        Returns the newly created QueueEntry.
        """
        entry = QueueEntry(self._allocate_slot_id(), code)
        self._entries.insert(0, entry)
        return entry

    def remove_by_slot_id(self, slot_id: int) -> Optional[QueueEntry]:
        """
        Removes and returns the entry with the given slot_id, wherever it
        currently sits in the queue. Returns None (safe no-op) if no entry
        with that slot_id exists -- e.g. because it was already played or
        already cancelled by another remote. This is the operation the
        remote's "remove"/"cancel" action should call instead of the
        current ambiguous `song_queue.remove(code)`.
        """
        for i, entry in enumerate(self._entries):
            if entry.slot_id == slot_id:
                return self._entries.pop(i)
        return None

    def remove_by_index(self, index: int) -> Optional[QueueEntry]:
        """
        Removes and returns the entry currently sitting at `index`.
        Mirrors the current behavior of `cancel_selected_reservation()` in
        main.py, which removes by list position (`self.queue_selection_index`).
        Returns None (safe no-op) if index is out of range.
        """
        if 0 <= index < len(self._entries):
            return self._entries.pop(index)
        return None

    def pop_next(self) -> Optional[QueueEntry]:
        """
        Removes and returns the entry at the FRONT of the queue (the next
        song to play). Mirrors the current behavior of
        `_play_next_from_queue()` in main.py, which does
        `code = self.song_queue.pop(0)`. Returns None if the queue is empty.
        """
        if self._entries:
            return self._entries.pop(0)
        return None

    def reinsert_front(self, entry: QueueEntry) -> None:
        """
        Re-inserts an existing entry at the front of the queue WITHOUT
        allocating a new slot_id. Used for REPEAT ONE mode, mirroring
        main.py's `self.song_queue.insert(0, self.current_song_code_playing)`.
        The entry keeps its original slot_id, since conceptually it is the
        same reservation being replayed, not a brand new one.
        """
        self._entries.insert(0, entry)

    def reinsert_back(self, entry: QueueEntry) -> None:
        """
        Re-inserts an existing entry at the back of the queue WITHOUT
        allocating a new slot_id. Used for REPEAT ALL mode, mirroring
        main.py's `self.song_queue.append(self.current_song_code_playing)`.
        The entry keeps its original slot_id.
        """
        self._entries.append(entry)

    def shuffle(self) -> None:
        """
        Shuffles the queue order in place. Mirrors the current behavior of
        SHUFFLE playback mode in `toggle_playback_mode()`, which does
        `random.shuffle(self.song_queue)`. slot_ids travel with their
        entries, so shuffling never changes which slot_id refers to which
        reservation -- only the play order changes.
        """
        random.shuffle(self._entries)

    def reorder(self, slot_ids: List[int]) -> bool:
        """Apply a complete order without replacing reservations or their IDs.

        Reject stale orders when playback or another client changed the queue.
        """
        by_id = {entry.slot_id: entry for entry in self._entries}
        if len(slot_ids) != len(by_id) or set(slot_ids) != set(by_id):
            return False
        self._entries = [by_id[slot_id] for slot_id in slot_ids]
        return True

    def clear(self) -> None:
        """Removes all entries from the queue. Does NOT reset the slot_id counter."""
        self._entries.clear()

    # ------------------------------------------------------------------
    # Read-only / inspection operations
    # ------------------------------------------------------------------

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterable[QueueEntry]:
        return iter(self._entries)

    def is_empty(self) -> bool:
        return len(self._entries) == 0

    def entries(self) -> List[QueueEntry]:
        """
        Returns a shallow copy of the current queue entries, in order.
        A copy is returned (not the internal list) so callers cannot
        accidentally mutate the queue by holding onto this reference.
        """
        return list(self._entries)

    def codes(self) -> List[str]:
        """
        Returns a plain list of bare code strings, in queue order, with NO
        slot_id information. This exists purely for backward-compatible
        display/logging code that only ever cared about the code, not
        which specific reservation it was (e.g. quick debug logging).
        Do NOT use this for anything that needs to identify or act on a
        SPECIFIC reservation -- use `entries()` and each entry's slot_id
        for that instead.
        """
        return [entry.code for entry in self._entries]

    def find_by_slot_id(self, slot_id: int) -> Optional[QueueEntry]:
        """Returns the entry with the given slot_id, or None if not found."""
        for entry in self._entries:
            if entry.slot_id == slot_id:
                return entry
        return None

    def index_of_slot_id(self, slot_id: int) -> Optional[int]:
        """Returns the current list position of the given slot_id, or None if not found."""
        for i, entry in enumerate(self._entries):
            if entry.slot_id == slot_id:
                return i
        return None

    def peek_next(self) -> Optional[QueueEntry]:
        """Returns the entry at the front of the queue WITHOUT removing it, or None if empty."""
        if self._entries:
            return self._entries[0]
        return None

    # ------------------------------------------------------------------
    # Display-numbering helper (the "3rd reservation of song 2" feature)
    # ------------------------------------------------------------------

    def instance_number_of(self, slot_id: int) -> Optional[int]:
        """
        Computes, ON THE FLY, which duplicate-of-its-code this reservation
        currently is, counting from 1 in queue order.

        Example: if the queue (in order) is
            [code=1, code=2(slotA), code=3, code=2(slotB), code=2(slotC)]
        then instance_number_of(slotA) == 1, instance_number_of(slotB) == 2,
        and instance_number_of(slotC) == 3 -- regardless of what slot_id
        values those entries actually have, since numbering is recomputed
        fresh from current queue order every time this is called rather
        than being stored anywhere.

        This is intentionally NOT cached or stored on the entry itself:
        recomputing it fresh on every call guarantees it can never go
        stale or desync from the real queue state, and it automatically
        "resets" back to 1 for the next reservation of a code once all
        earlier same-code reservations have been removed/played, with no
        manual bookkeeping required anywhere.

        Returns None if the given slot_id is not currently in the queue.
        """
        target_entry = self.find_by_slot_id(slot_id)
        if target_entry is None:
            return None

        count = 0
        for entry in self._entries:
            if entry.code == target_entry.code:
                count += 1
                if entry.slot_id == slot_id:
                    return count
        # Should be unreachable since target_entry was confirmed present above.
        return None

    def instance_numbers_by_code(self) -> dict:
        """
        Computes instance numbers for EVERY entry in the queue in a single
        pass, keyed by slot_id, e.g.:
            { slotA: 1, slotB: 2, slotC: 3, ... }

        More efficient than calling `instance_number_of()` once per entry
        when a caller (e.g. a full-queue broadcast/display refresh) needs
        the instance number for every entry at once, since it only walks
        the queue once instead of once per entry.
        """
        counters: dict = {}
        result: dict = {}
        for entry in self._entries:
            counters[entry.code] = counters.get(entry.code, 0) + 1
            result[entry.slot_id] = counters[entry.code]
        return result

    def count_of_code(self, code: str) -> int:
        """Returns how many reservations of `code` currently exist in the queue."""
        return sum(1 for entry in self._entries if entry.code == code)

    # ------------------------------------------------------------------
    # Serialization / crash-safe persistence helpers
    # ------------------------------------------------------------------

    def to_state(self, current_song_code: str = "") -> dict:
        """Serialize queue entries and next slot_id into a JSON-safe dict."""
        return {
            "version": 1,
            "next_slot_id": int(self._next_slot_id),
            "current_song_code": str(current_song_code or ""),
            "entries": [
                {"slot_id": int(entry.slot_id), "code": str(entry.code)}
                for entry in self._entries
            ],
        }

    def load_state(self, data: object) -> str:
        """Restore queue state from a parsed dict, ignoring malformed entries.

        Returns the saved ``current_song_code`` string (or ``""``).
        """
        self._entries.clear()
        self._next_slot_id = 1
        if not isinstance(data, dict):
            return ""

        raw_entries = data.get("entries")
        max_slot_id = 0
        seen_ids = set()
        if isinstance(raw_entries, list):
            for item in raw_entries:
                if not isinstance(item, dict):
                    continue
                code = item.get("code")
                if not isinstance(code, str) or not code.strip():
                    continue
                raw_sid = item.get("slot_id")
                try:
                    sid = int(raw_sid)
                except (TypeError, ValueError):
                    sid = 0
                if sid <= 0 or sid in seen_ids:
                    sid = max_slot_id + 1
                seen_ids.add(sid)
                if sid > max_slot_id:
                    max_slot_id = sid
                self._entries.append(QueueEntry(sid, code.strip()))

        try:
            saved_next = int(data.get("next_slot_id", 1))
        except (TypeError, ValueError):
            saved_next = 1
        self._next_slot_id = max(saved_next, max_slot_id + 1, 1)

        current_code = data.get("current_song_code", "")
        return current_code.strip() if isinstance(current_code, str) else ""


def default_queue_path() -> str:
    """Default per-user writable path for persisted queue state."""
    from megaoke.core.settings_store import user_data_dir

    return os.path.join(user_data_dir(), "queue.json")


def save_queue_atomic(
    queue_mgr: QueueManager,
    path: Optional[str] = None,
    current_song_code: str = "",
) -> bool:
    """Atomically persist the queue to disk (temp file -> flush + fsync -> os.replace)."""
    target = path or default_queue_path()
    directory = os.path.dirname(target)
    temp_path = f"{target}.{os.getpid()}.tmp"
    try:
        if directory:
            os.makedirs(directory, exist_ok=True)
        payload = queue_mgr.to_state(current_song_code=current_song_code)
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(temp_path, target)
        return True
    except OSError:
        if os.path.exists(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass
        return False


def load_queue_safe(queue_mgr: QueueManager, path: Optional[str] = None) -> str:
    """Load persisted queue state from disk with corruption fallback.

    Never raises on missing, unreadable, or corrupt files. Returns the saved
    ``current_song_code`` if present, or ``""``.
    """
    target = path or default_queue_path()
    try:
        if not os.path.isfile(target):
            return ""
        with open(target, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError, TypeError):
        return ""
    return queue_mgr.load_state(data)

