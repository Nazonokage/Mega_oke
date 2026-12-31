"""Idle Music Box background-jukebox mixin for KaraokeApp."""

import os
import random

from PyQt5.QtCore import QTimer

from megaoke.core.config import USER_AUDIO_EXTENSIONS, USER_MIDI_EXTENSIONS, USER_VIDEO_EXTENSIONS
from megaoke.db.parsers import decode_midi_chunk
from megaoke.media.audio import MP3Player, MidiPlayerThread
from megaoke.services.diagnostics import log_musicbox


class MusicBoxMixin:
    """Encapsulates idle Music Box playback, polling, and interruption."""

    def apply_music_box_settings(self):
        """Read settings and arm/disarm the Music Box timer."""
        self.music_box_timer.stop()
        if self.music_box_active:
            self.stop_music_box()

        enabled = self.settings.get('music_box_enabled', False)
        if not enabled:
            return

        interval_min = int(self.settings.get('music_box_interval', 5))
        self.music_box_timer.setInterval(interval_min * 60 * 1000)
        self.music_box_timer.start()

    def trigger_music_box(self):
        if getattr(self, '_closing', False):
            return
        """Fire only when the app is truly idle (no song playing)."""
        if self.painter.ui_state != 'IDLE':
            # A real song is playing — restore the full configured interval and wait
            interval_min = int(self.settings.get('music_box_interval', 5))
            self.music_box_timer.setInterval(interval_min * 60 * 1000)
            self.music_box_timer.start()
            return

        source = self.settings.get('music_box_source', 'Both')
        vol = int(self.settings.get('music_box_volume', 30))

        # --- Build candidate pools ---
        # Pool A: IDX MIDI songs (extracted from megmid blob)
        idx_candidates = []
        if source in ('Both', 'MIDI (in IDX)'):
            if hasattr(self, 'megmid_handle') and self.megmid_handle:
                idx_candidates = [s for s in self.song_database
                                  if s.get('type') == 'midi' and s.get('midi_size', 0) > 0]

        # Pool B: User file songs (already scanned into song_database via scan_user_content)
        file_candidates = []
        if source in ('Both', 'User Files'):
            file_candidates = [s for s in self.song_database
                               if s.get('type') in ('user_mp3', 'user_midi', 'user_mtv')
                               and s.get('file_path')
                               and os.path.exists(s.get('file_path', ''))]

        if not idx_candidates and not file_candidates:
            self.log_to_status("♪ Music Box: No playable songs found.")
            self.music_box_timer.start()
            return

        # --- Pick a random song from the combined pool ---
        all_candidates = [('idx', s) for s in idx_candidates] + \
                         [('file', s) for s in file_candidates]
        pick_type, song = random.choice(all_candidates)

        self.music_box_active = True
        log_musicbox(
            f"Music Box triggered — picked: [{pick_type}] {song.get('name', '?')} / {song.get('artistName', '?')}")

        # Ensure any SFX/intro MIDI has fully released the port before music box opens it.
        # stop() internally calls stop_and_join(), so the port is guaranteed closed here.
        self.midi_sfx.stop()

        try:
            if pick_type == 'idx':
                # Extract MIDI data from the megmid blob into a temp file
                start_byte = song['midi_pos'] * SECTOR_SIZE
                length_byte = song['midi_size'] * SECTOR_SIZE
                self.megmid_handle.seek(start_byte)
                compressed = self.megmid_handle.read(length_byte)
                midi_data = decode_midi_chunk(compressed)
                mb_midi_path = os.path.join(self.session_temp_dir, "mb_midi.dat")
                with open(mb_midi_path, 'wb') as f:
                    f.write(midi_data)

                out_name = self.settings.get('midi_device', 'Default')
                out_name_2 = self.settings.get('midi_device_2', 'Default')
                dual_mode = bool(self.settings.get('dual_midi_port', False))
                mel_ch = int(self.settings.get('melody_channel', 0))
                self.music_box_midi_thread = MidiPlayerThread(
                    mb_midi_path, use_mido=self.use_synth,
                    output_name=out_name, output_name_sec=out_name_2,
                    dual_mode=dual_mode, melody_channel_idx=mel_ch
                )
                self.music_box_midi_thread.start()
                self.music_box_midi_thread.resume()
                self.music_box_midi_thread.set_volume(vol)

                self._music_box_poll_timer = QTimer(self)
                self._music_box_poll_timer.setInterval(2000)
                self._music_box_poll_timer.timeout.connect(self._check_music_box_midi_done)
                self._music_box_poll_timer.start()
                self.log_to_status(f"♪ Music Box [IDX]: {song.get('name', '?')}")
                log_musicbox(f"IDX MIDI playing: {song.get('name', '?')} | vol={vol}")

            else:  # 'file'
                fp = song.get('file_path', '')
                stype = song.get('type', '')

                if stype == 'user_midi':
                    # Use MidiPlayerThread from audio.py
                    out_name = self.settings.get('midi_device', 'Default')
                    out_name_2 = self.settings.get('midi_device_2', 'Default')
                    dual_mode = bool(self.settings.get('dual_midi_port', False))
                    mel_ch = int(self.settings.get('melody_channel', 0))
                    self.music_box_midi_thread = MidiPlayerThread(
                        fp, use_mido=self.use_synth,
                        output_name=out_name, output_name_sec=out_name_2,
                        dual_mode=dual_mode, melody_channel_idx=mel_ch
                    )
                    self.music_box_midi_thread.start()
                    self.music_box_midi_thread.resume()
                    self.music_box_midi_thread.set_volume(vol)

                    self._music_box_poll_timer = QTimer(self)
                    self._music_box_poll_timer.setInterval(2000)
                    self._music_box_poll_timer.timeout.connect(
                        self._check_music_box_midi_done)
                    self._music_box_poll_timer.start()
                else:
                    # Use MP3Player (VLC) from audio.py for user_mp3 / user_mtv
                    self.music_box_player = MP3Player()
                    self.music_box_player.load(fp)
                    self.music_box_player.setVolume(vol)

                    self._music_box_poll_timer = QTimer(self)
                    self._music_box_poll_timer.setInterval(2000)
                    self._music_box_poll_timer.timeout.connect(
                        self._check_music_box_audio_done)
                    self._music_box_poll_timer.start()
                    self.music_box_player.play()

                self.log_to_status(f"♪ Music Box [File]: {song.get('name', '?')}")
                log_musicbox(
                    f"File playing: {song.get('name', '?')} | type={song.get('type', '?')} | vol={vol}")

        except Exception as e:
            print(f"[MusicBox] Error starting playback: {e}")
            self.music_box_active = False
            self.stop_music_box()

    def _check_music_box_midi_done(self):
        """Poll to check if the music box MIDI thread has finished."""
        if self.music_box_midi_thread and not self.music_box_midi_thread.is_alive():
            if hasattr(self, '_music_box_poll_timer'):
                self._music_box_poll_timer.stop()
            self.stop_music_box()

    def _check_music_box_audio_done(self):
        """Poll to check if the music box audio player has finished."""
        if self.music_box_player:
            try:
                if self.music_box_player.is_finished():
                    if hasattr(self, '_music_box_poll_timer'):
                        self._music_box_poll_timer.stop()
                    self.stop_music_box()
            except Exception:
                self.stop_music_box()

    def stop_music_box(self):
        """Stop Music Box playback and rearm if still enabled."""
        self.music_box_active = False
        log_musicbox("Music Box stopped.")
        # Stop poll timer
        if hasattr(self, '_music_box_poll_timer') and self._music_box_poll_timer:
            self._music_box_poll_timer.stop()
            self._music_box_poll_timer = None
        # Stop MIDI thread — reset output FIRST so notes don't hang, then stop thread
        if self.music_box_midi_thread:
            try:
                # Send all-notes-off and controller reset before killing thread
                self.music_box_midi_thread.reset_midi_output()
                self.music_box_midi_thread.stop()
                # Give the thread a moment to close its port cleanly
                self.music_box_midi_thread.join(timeout=1.5)
            except:
                pass
            self.music_box_midi_thread = None
            # Brief pause so the MIDI port is fully released before the next song opens it
            QTimer.singleShot(300, self._rearm_music_box)
            return  # _rearm_music_box will handle the rest
        # Stop audio player
        if self.music_box_player:
            try:
                self.music_box_player.stop()
            except:
                pass
            self.music_box_player = None
        # Rearm immediately for audio (no port contention)
        self._rearm_music_box()

    def _rearm_music_box(self):
        if getattr(self, '_closing', False):
            return
        """Rearm the music box after a song finishes.

        After a song completes naturally, we play the next one after a short
        3-second breath, NOT after the full configured interval again.
        The full interval only applies to the very first trigger (idle → first song).
        """
        if not self.settings.get('music_box_enabled', False):
            return
        # Use a short 3-second gap between songs instead of the full interval.
        # We bypass apply_music_box_settings() to avoid resetting to the full countdown.
        self.music_box_timer.stop()
        self.music_box_timer.setInterval(3000)  # 3-second gap between songs
        self.music_box_timer.start()

    def _interrupt_music_box(self):
        """Stop Music Box because the user pressed a key, then rearm using the
        full configured interval (not the 3-second between-song gap).

        This is different from _rearm_music_box(), which is called when a song
        finishes naturally and only waits 3 seconds before the next one.
        Here we respect the user's intent: they pressed a key, so we wait the
        full idle-timeout they configured before trying again.
        """
        if not self.music_box_active:
            return

        log_musicbox("Music Box interrupted by user key-press.")

        # Temporarily override _rearm_music_box so that the stop_music_box()
        # call below does NOT schedule the normal 3-second gap.  We restore it
        # immediately after and schedule the full interval ourselves.
        _orig_rearm = self._rearm_music_box

        def _no_rearm():
            pass  # swallow the automatic rearm

        self._rearm_music_box = _no_rearm
        try:
            self.stop_music_box()
        finally:
            self._rearm_music_box = _orig_rearm

        # Now rearm with the full configured interval.
        if self.settings.get('music_box_enabled', False):
            interval_min = int(self.settings.get('music_box_interval', 5))
            interval_ms = interval_min * 60 * 1000
            self.music_box_timer.stop()
            self.music_box_timer.setInterval(interval_ms)
            self.music_box_timer.start()
            self.log_to_status(
                f"♪ Music Box paused — resumes in {interval_min} min."
            )
            log_musicbox(
                f"Music Box rearmed after user interrupt — next trigger in {interval_min} min."
            )



