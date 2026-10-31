"""Locating a MegaOke song database inside a folder.

A site's database is normally a pair of files that live together on any drive,
in a folder the operator names whatever they like:

    megidx.idx      (or songindex*.idx / *.idx / encrypted *.mgd)
    megmid          (or songdata*.dat / *.dat)

So the app has to *recognise* the pair instead of relying on a fixed path. This
module is the single source of truth for that recognition; the UI only asks it
questions.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List

INDEX_NAME_PREFIXES = ("megidx", "songindex")
INDEX_SUFFIXES = (".idx", ".mgd")
MIDI_PACK_PREFIXES = ("megmid", "songdata")


def is_index_file(name: str) -> bool:
    """True if this filename can be a MEGIDX database index."""
    lower = (name or "").lower()
    return lower.startswith(INDEX_NAME_PREFIXES) or lower.endswith(INDEX_SUFFIXES)


def is_midi_pack_file(name: str) -> bool:
    """True if this filename can be the binary MIDI pack next to an index."""
    lower = (name or "").lower()
    return lower.startswith(MIDI_PACK_PREFIXES) or lower.endswith(".dat")


def _index_priority(name: str):
    """Lower sorts first: plaintext megidx > songindex > *.idx > other > *.mgd."""
    lower = name.lower()
    if lower.startswith("megidx"):
        return (0, lower)
    if lower.startswith("songindex"):
        return (1, lower)
    if lower.endswith(".idx"):
        return (2, lower)
    if lower.endswith(".mgd"):
        # Encrypted database: only picked when no plaintext index exists.
        return (4, lower)
    return (3, lower)


def find_index_file(folder: str) -> str:
    """Return the index file to load from *folder*, or "" when there is none."""
    if not folder or not os.path.isdir(folder):
        return ""
    names = [name for name in os.listdir(folder) if is_index_file(name)]
    if not names:
        return ""
    names.sort(key=_index_priority)
    return os.path.join(folder, names[0])


def find_midi_pack(folder: str) -> str:
    """Return the MIDI pack file in *folder*, preferring 'megmid*', or ""."""
    if not folder or not os.path.isdir(folder):
        return ""
    names = [name for name in os.listdir(folder) if is_midi_pack_file(name)]
    if not names:
        return ""

    def priority(name: str):
        lower = name.lower()
        if "megmid" in lower:
            return (0, lower)
        if lower.startswith("songdata"):
            return (1, lower)
        return (2, lower)

    names.sort(key=priority)
    return os.path.join(folder, names[0])


@dataclass(frozen=True)
class DatabaseFolder:
    """What a candidate folder actually contains."""

    folder: str
    index_path: str = ""
    midi_pack_path: str = ""

    @property
    def has_index(self) -> bool:
        return bool(self.index_path)

    @property
    def has_midi_pack(self) -> bool:
        return bool(self.midi_pack_path)

    @property
    def is_usable(self) -> bool:
        """A folder can be loaded when an index exists (pack is optional)."""
        return self.has_index

    @property
    def needs_import(self) -> bool:
        """No index yet - the operator must import MIDI files to create one."""
        return not self.has_index

    def describe(self) -> str:
        """Short human-readable summary for the UI / log."""
        parts: List[str] = []
        if self.index_path:
            parts.append(f"index: {os.path.basename(self.index_path)}")
        if self.midi_pack_path:
            parts.append(f"MIDI pack: {os.path.basename(self.midi_pack_path)}")
        return ", ".join(parts) if parts else "no database files"


def inspect_database_folder(folder: str) -> DatabaseFolder:
    """Classify *folder* as a usable database, an import target, or empty."""
    return DatabaseFolder(
        folder=folder or "",
        index_path=find_index_file(folder),
        midi_pack_path=find_midi_pack(folder),
    )
