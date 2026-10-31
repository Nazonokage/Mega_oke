"""The seam between the karaoke domain and whatever media engine is used.

Everything the app may call on an audio or video backend is declared here.
Backends implement these *structurally* (no inheritance), so they can be
swapped - VLC today, BASS/FFmpeg later - and faked in tests without touching
window or playback code.

Note on naming: the audio backend mirrors the historical QMediaPlayer-ish API
(``setVolume``, ``mediaStatus``, ``get_interpolated_ms``). Renaming those to
snake_case is a separate, call-site-wide change; the contract documents reality
so the next backend can implement exactly this and nothing else.
"""
from typing import Protocol


class AudioSource(Protocol):
    """A file-backed audio player (MP3 guide tracks, intro, music box)."""

    def load(self, path: str) -> None:
        """Point the player at a file (does not start playback)."""

    def play(self) -> None: ...
    def pause(self) -> None: ...
    def stop(self) -> None: ...

    def is_playing(self) -> bool: ...

    def is_finished(self) -> bool:
        """True once playback ended, was stopped, or failed (polling helper)."""

    def setVolume(self, volume: int) -> None:
        """0..100, independent of the master volume."""

    def set_channel_mode(self, mode: str) -> None:
        """'STEREO' | 'LEFT' | 'RIGHT' | 'MIXED' - live, for multiplex files."""

    def set_rate(self, rate: float) -> None:
        """Tempo multiplier; pitch must stay unchanged (time-stretch)."""

    def set_transpose(self, semitones: float) -> None:
        """Key change. Currently a no-op in the VLC backend."""

    def get_interpolated_ms(self) -> float:
        """Monotonic playback position, interpolated between engine updates."""

    def mediaStatus(self):
        """QMediaPlayer.MediaStatus-compatible value (call sites compare it)."""

    def duration(self) -> int:
        """Length in milliseconds, -1 when unknown."""

    def position(self) -> int:
        """Current position in milliseconds."""

    def set_position(self, pos_ms: int) -> None: ...


class VideoSource(Protocol):
    """A frame-producing backend (background video, MTV, camera)."""

    def start(self) -> None:
        """Start decoding; frames arrive on ``frame_ready`` (QImage)."""

    def request_stop(self) -> None:
        """Non-blocking stop - safe to call from the UI thread."""

    def stop(self) -> None:
        """Blocking teardown - worker thread only."""

    def set_volume(self, volume: int) -> None: ...

    def set_channel(self, channel: int) -> None:
        """1 = stereo, 2 = mixed, 3 = left, 4 = right (multiplex karaoke)."""

    def set_paused(self, paused: bool) -> None:
        """Freeze/unfreeze playback from the UI thread."""

    def seek_relative_ms(self, delta_ms: int) -> None:
        """Skip forward (positive) or back (negative) within the clip."""
