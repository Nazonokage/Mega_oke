"""Song playback, media loading, audio controls, and lyric sync mixin for KaraokeApp."""

import io
import os
import random
import threading
import time

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtGui import QColor

from megaoke.core import romanizer
from megaoke.core.config import (
    HAVE_MIDO,
    PLF_DIR,
    RESOLUTION_PRESETS,
    USER_AUDIO_EXTENSIONS,
    USER_MIDI_EXTENSIONS,
    USER_VIDEO_EXTENSIONS,
)
from megaoke.db.parsers import (
    LyricLine,
    build_lines_from_fragments,
    decode_midi_chunk,
    parse_midi_file,
)
from megaoke.db.workers import SongLoaderWorker
from megaoke.media.audio import MP3Player, MidiPlayerThread
from megaoke.media.video import create_video_worker
from megaoke.services.diagnostics import (
    log_interlude,
    log_intro,
    log_lyric,
    log_midi_device,
    log_title,
)


class PlaybackEngineMixin:
    """Encapsulates song loading, audio/video playback, transport, and 60fps lyric sync."""

    def play_song_by_code(self, code_str: str, _spend_credit: bool = True, _ticket_id=None):
        if getattr(self, '_closing', False):
            return
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.dismiss_all_on_transition()
        self._abort_voucher_entry()
        if self.music_box_active:
            self.stop_music_box()

        self.current_song_code_playing = code_str
        song = self.find_song_by_code(code_str)

        if not song:
            self.log_to_status(f"Song code {code_str} not found.")
            if self.painter.idle_text in ["Next Song", "Loading"]:
                self.painter.idle_text = self._idle_prompt_text()
                self.painter.set_idle_state(True)
                self.update_idle_display()
                self._resume_bg_video()  # leaving Loading/Next Song, unfreeze BGV
            return

        if song.get('type') not in ['midi', 'mp3', 'user_mtv', 'user_mp3',
                                    'user_midi']:
            self.log_to_status(
                f"Cannot play song {code_str} (Type: {song.get('type')}).")
            if self.painter.idle_text in ["Next Song", "Loading"]:
                self.painter.idle_text = self._idle_prompt_text()
                self.painter.set_idle_state(True)
                self.update_idle_display()
                self._resume_bg_video()  # leaving Loading/Next Song, unfreeze BGV
            return

        # Coin/credit system: a replay (_spend_credit=False) doesn't cost a
        # second credit; every other playback spends exactly one.
        if _spend_credit and self.coin_mode_enabled():
            if _ticket_id is None:
                _ticket_id = self._resolve_reserve_ticket()[0]
            if not self.credits.spend(_ticket_id):
                self.log_to_status(
                    f"No credits left. Insert a {self._voucher_tiers_text()} code to continue ({self._voucher_key_name()}).")
                self.current_song_code_playing = ""
                self._show_insert_code_idle()
                return
            self.log_to_status(f"1 credit used (Ticket #{self.credits.last_spent_id}). "
                               f"{self.credits.balance} left.")
            self._update_credit_counter()

        self.on_stop(reset_ui=False)
        self.painter.idle_text = "Loading"
        # Title left blank: the top rectangle already shows "Please wait..."
        self.painter.set_idle_display("      ", "", "")
        self.painter.set_idle_state(True)
        self._pause_bg_video()  # BGV stays paused/frozen during the Loading screen

        self.play_btn.setEnabled(False)
        self.stop_btn.setEnabled(False)
        self.next_btn.setEnabled(False)

        # Suppress Music Box and New Songs display during loading
        if self.music_box_active:
            self.stop_music_box()
        self.music_box_timer.stop()
        if hasattr(self, 'painter'):
            self.painter.idle_mode = 'SELECT'

        try:
            self.loading_timer.timeout.disconnect()
        except:
            pass
        self.loading_timer.timeout.connect(
            lambda: self._start_song_delayed(song, code_str))
        self.loading_timer.start(1500)

    def _countdown_step_ms(self) -> float:
        """Per-number countdown duration (ms); separate for Stacked vs Individual."""
        cd_type = self.settings.get('countdown_type', '')
        key = 'countdown_stacked_step_ms' if cd_type == 'Sprites (Stacked)' else 'countdown_individual_step_ms'
        try:
            return max(100.0, float(self.settings.get(key, 500)))
        except (TypeError, ValueError):
            return 500.0

    def _start_song_delayed(self, song, code_str):
        # Loading screen is done — unfreeze BGV (it will be stopped/restarted
        # below by the type-specific play functions if a new video is needed)
        self._resume_bg_video()
        # Re-enable next button now that loading is done
        self.next_btn.setEnabled(True)
        # Re-arm music box if it was running before
        self.apply_music_box_settings()
        self.current_transpose = 0
        self.current_tempo_idx = 0
        self.update_transpose_display()
        self.is_paused = False
        self.painter.set_paused(False)

        # Clear the glow/text-render cache at each song start.
        # Over a long session, lyric pixmaps from previous songs accumulate
        # (each unique line = unique cache key) and cause progressive lag.
        if hasattr(self.painter, '_glow_cache'):
            self.painter._glow_cache.clear()

        try:
            s_type = song.get('type')

            if s_type == 'midi':
                self._play_midi_song(song, code_str)
            elif s_type == 'mp3':
                self._play_mp3_song(song, code_str)

            # [FIX] Added 'user_midi' to this list so it calls the player function
            elif s_type in ('user_mtv', 'user_mp3', 'user_midi'):
                self._play_user_content(song, code_str)

        except Exception as e:
            self.log_to_status(f"Playback Error: {e}")
            self.on_stop()

    def _play_user_content(self, song, code_str):
        self.on_stop(reset_ui=False)
        file_path = song.get('file_path')

        if not file_path or not os.path.exists(file_path):
            self.log_to_status(f"File not found: {file_path}")
            self.on_stop()
            return

        self.painter.set_idle_state(False)

        # Reset lines logic specifically for non-midi user types (MTV/MP3),
        # MIDI will populate it via load_midi_file
        if song['type'] != 'user_midi':
            self.painter.set_lines("", 0, "", "", None, "", 1, "", "", None)
            if hasattr(self.painter, 'set_4lines_data'):
                self.painter.set_4lines_data([], -1)

        self.current_song_duration_ms = 0

        # 1. Stop existing background video
        self.stop_bg_video()

        # Determine Channel Value for MTV
        channel_val = 1  # Stereo
        if self.multiplex_mode == "LEFT":
            channel_val = 3
        elif self.multiplex_mode == "RIGHT":
            channel_val = 4
        elif self.multiplex_mode == "MIXED":
            channel_val = 2

        if song['type'] == 'user_mtv':
            self.painter.set_show_metadata(False)
            self.video_thread = create_video_worker(file_path, loop=False, max_height=0,
                                            mute=False, audio_channel=channel_val,
                                            volume=self.current_master_vol)
            self.video_thread.frame_ready.connect(self.on_video_frame_ready)
            self.video_thread.finished.connect(self.on_video_finished)
            self.video_thread.start()
            self.log_to_status(f"Playing MTV: {song['name']}")
            self.painter.set_media_icon_state("user_mtv")

        elif song['type'] == 'user_mp3':
            self.painter.set_show_metadata(True)
            meta = {'t': song.get('name', 'Unknown Title'),
                    's': song.get('artistName', 'Unknown Artist'), 'l': '', 'm': ''}
            self._apply_title_romanization(meta)
            self.painter.set_metadata(meta)

            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            if not self._start_mtv_bgv(code_str):
                self.start_video_playback(
                    force_restart=self.bg_video_continuous_play,
                    max_height=max_height)

            self.mp3_player = MP3Player()
            self.mp3_player.load(file_path)
            self.mp3_player.setVolume(self.current_master_vol)
            self.mp3_player.set_channel_mode(self.multiplex_mode)
            self.mp3_player.play()
            self.timer.start()
            self.log_to_status(f"Playing User MP3: {song['name']}")
            self.painter.set_media_icon_state("user_mp3")

        # User MIDI Logic Block
        elif song['type'] == 'user_midi':
            # 1. Load MIDI File (Use "User MIDI" as language to force UTF-8 parsing)
            self.load_midi_file(file_path, "User MIDI")

            # 2. Metadata Setup
            if self.parsed and 'metadata' in self.parsed:
                meta = self.parsed['metadata']
                if not meta.get('t'): meta['t'] = song.get('name', '')
                if not meta.get('s'): meta['s'] = song.get('artistName', '')
                self._apply_title_romanization(meta)
                self.painter.set_metadata(meta)

            # 3. Calculate Duration
            try:
                if HAVE_MIDO:
                    temp_mid = mido.MidiFile(file_path, clip=True)
                    self.current_song_duration_ms = temp_mid.length * 1000
            except:
                self.current_song_duration_ms = 0

            # 4. Start BGV (or synced MTV BGV if a matching video exists)
            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            if not self._start_mtv_bgv(code_str):
                self.start_video_playback(
                    force_restart=self.bg_video_continuous_play,
                    max_height=max_height, show_overlay=False)

            self.painter.randomize_song_color()

            # 5. Start Playback
            self.midi_path = file_path  # Set for player thread
            self.start_playback()

            if self.player_thread:
                mute_states = self.settings.get('midi_mute_states', [False] * 32)
                lock_states = self.settings.get('midi_lock_states', [False] * 32)
                self.player_thread.update_safe_state(mute_states, lock_states)
                self.player_thread.update_safe_transpose(self.current_transpose,
                                                         send_notes_off=False)
                self.player_thread.set_tempo_ratio(1.0)
                self.player_thread.set_melody_level(self.current_melody_level)
                self.player_thread.set_volume(self.current_master_vol)

            # [IMPORTANT] Start the timer to update UI (Fixes "Stuck" screen)
            self.timer.start()
            self.log_to_status(f"Playing User MIDI: {song['name']}")
            self.painter.set_media_icon_state("midi")

        self.play_btn.setText("Pause")
        self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
        self.play_btn.setEnabled(True)
        self.stop_btn.setEnabled(True)
        self.update_now_playing_info()

    def set_global_volume(self, volume):
        new_vol = max(0, min(100, volume))
        if new_vol == self.current_master_vol:
            self.painter.trigger_overlay("VOLUME", self.current_master_vol, 0, 100)
            return

        self.current_master_vol = new_vol
        self.settings['master_volume'] = self.current_master_vol

        if self.player_thread: self.player_thread.set_volume(
            self.current_master_vol)

        mp3_target_vol = self.current_master_vol
        if self.is_chorus_active():
            if self.current_transpose != 0:
                mp3_target_vol = 0  # Keep muted if transposed
            else:
                mp3_target_vol = int(
                    self.current_master_vol * (self.chorus_mp3_level / 10.0))

        if self.mp3_player: self.mp3_player.setVolume(mp3_target_vol)

        self.sfx_player.setVolume(self.current_master_vol)
        if self.intro_player: self.intro_player.setVolume(self.current_master_vol)

        # Music Box MP3/MTV player
        if hasattr(self, 'music_box_player') and self.music_box_player:
            mb_vol = int(self.settings.get('music_box_volume', 30))
            # Scale music box volume by master so the relative level is kept
            scaled_mb_vol = int(mb_vol * (self.current_master_vol / 100.0))
            self.music_box_player.setVolume(scaled_mb_vol)

        # User MTV VideoWorker (video_thread with audio)
        if self.video_thread and hasattr(self.video_thread, 'set_volume'):
            self.video_thread.set_volume(self.current_master_vol)

        self.painter.trigger_overlay("VOLUME", self.current_master_vol, 0, 100)
        self.broadcast_remote_state()  # Tell remote volume changed

    def update_now_playing_info(self):
        # 1. Current Song
        playing_text = "Unknown"
        if self.current_song_code_playing:
            song = self.find_song_by_code(self.current_song_code_playing)
            if song:
                playing_text = f"{song.get('name', '')} - {song.get('artistName', '')}"

        # 2. Next Song (UPDATED FOR QUEUE MANAGER)
        next_text = "None"
        if not self.song_queue.is_empty():
            next_code = self.song_queue.peek_next().code
            next_song = self.find_song_by_code(next_code)
            if next_song:
                next_text = f"{next_song.get('name', '')} - {next_song.get('artistName', '')}"
            else:
                next_text = f"Code {next_code}"

        self.painter.set_info_status(playing_text, next_text)
        self._refresh_remote_window()

    def _play_midi_song(self, song, code_str):
        self.on_stop(reset_ui=False)
        if not hasattr(self, 'megmid_handle') or not self.megmid_handle:
            return
        # Kick off background load; UI stays responsive
        self._start_async_song_load('midi', song, code_str)

    def _start_async_song_load(self, s_type, song, code_str):
        """Launch SongLoaderWorker and connect result signals."""
        # Cancel any previous loader still running
        if self._song_loader and self._song_loader.isRunning():
            self._retain_worker(self._song_loader)
            self._song_loader.load_done.disconnect()
            self._song_loader.load_error.disconnect()
            self._song_loader.quit()

        task = {
            'type': s_type,
            'song': song,
            'code_str': code_str,
            'megmid_handle': getattr(self, 'megmid_handle', None),
            'megmid_lock': self._megmid_lock,
            'megvol_files': self.megvol_files,
            'settings': dict(self.settings),  # snapshot — safe to read off-thread
            'session_temp_dir': self.session_temp_dir,
        }
        self._song_loader = SongLoaderWorker(task)
        self._song_loader.load_done.connect(self._on_song_loaded)
        self._song_loader.load_error.connect(self._on_song_load_error)
        self._song_loader.start()

    def _on_song_load_error(self, msg: str):
        if getattr(self, '_closing', False):
            return
        self.log_to_status(f"Playback Error: {msg}")
        self.on_stop()

    def _on_song_loaded(self, result: dict):
        if getattr(self, '_closing', False):
            return
        """Called on the UI thread once background decompression/parse is done."""
        song = result['song']
        code_str = result['code_str']
        s_type = result['type']

        if s_type == 'midi':
            midi_bytes = result['midi_bytes']
            lang_name = result.get('lang_name', 'OTHER')
            parsed = result.get('parsed')
            duration_ms = result.get('duration_ms', 0)

            self._current_midi_bytes = midi_bytes
            self.current_song_duration_ms = duration_ms
            self.midi_path = None

            # Apply parsed result directly (skips re-parsing on the UI thread)
            self._load_midi_common(parsed, lang_name)

            if self.parsed and 'metadata' in self.parsed:
                meta = self.parsed['metadata']
                if not meta.get('t'): meta['t'] = song.get('name', '')
                if not meta.get('s'): meta['s'] = song.get('artistName', '')
                self._apply_title_romanization(meta)
                self.painter.set_metadata(meta)
                log_title(
                    f"Now displaying: {meta.get('t', '')} / {meta.get('s', '')}")

            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            if not self._start_mtv_bgv(code_str):
                self.start_video_playback(
                    force_restart=self.bg_video_continuous_play,
                    max_height=max_height, show_overlay=False)

            self.painter.set_idle_state(False)
            self.painter.randomize_song_color()
            self.painter.set_media_icon_state("midi")
            self.start_playback()

            if self.player_thread:
                mute_states = self.settings.get('midi_mute_states', [False] * 16)
                lock_states = self.settings.get('midi_lock_states', [False] * 16)
                self.player_thread.update_safe_state(mute_states, lock_states)
                self.player_thread.update_safe_transpose(
                    self.current_transpose, send_notes_off=False)
                self.player_thread.set_tempo_ratio(1.0)
                self.player_thread.set_melody_level(self.current_melody_level)
                self.player_thread.set_volume(self.current_master_vol)

            self.timer.start()
            self.play_btn.setText("Pause")
            self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
            self.play_btn.setEnabled(True)
            self.stop_btn.setEnabled(True)
            self.log_to_status(f"Playing MIDI: [{code_str}] {song.get('name')}")
            self.update_now_playing_info()

        elif s_type == 'mp3':
            self._finish_mp3_song_load(result, song, code_str)

    def _finish_mp3_song_load(self, result: dict, song, code_str: str):
        """
        Continuation of _play_mp3_song — runs on UI thread after background I/O.
        Writes the MP3 temp file (small, fast) and starts playback.
        """
        mp3_data = result['mp3_data']
        guide_bytes = result.get('guide_bytes')
        guide_parsed = result.get('guide_parsed')
        lang_name = result.get('lang_name', 'OTHER')

        # FIX: token to detect + drop stale deferred playback callbacks.
        # In chorus mode, _start_mp3_playback (below) is deferred until the
        # previous MIDI thread's port is confirmed closed. If the user
        # switches songs again before that fires, the OLD callback must not
        # be allowed to load its (now stale) MP3/MIDI on top of the newer
        # song — that mismatch is a plausible source of desync that only
        # shows up after many quick song changes.
        self._song_load_token = getattr(self, '_song_load_token', 0) + 1
        my_token = self._song_load_token

        # Write temp file (just a file copy now, not inside a blocking call)
        default_temp = os.path.join(self.session_temp_dir, "megaoke_temp.mp3")
        try:
            if os.path.exists(default_temp):
                os.remove(default_temp)
            self.temp_mp3_path = default_temp
        except OSError:
            unique_name = f"megaoke_temp_{int(time.time() * 1000)}.mp3"
            self.temp_mp3_path = os.path.join(self.session_temp_dir, unique_name)

        # Snapshot the path now so a deferred callback can never pick up a
        # LATER song's temp file if self.temp_mp3_path gets overwritten
        # again before this callback fires.
        my_temp_mp3_path = self.temp_mp3_path

        try:
            with open(my_temp_mp3_path, "wb") as f:
                f.write(mp3_data)
        except Exception as e:
            self.log_to_status(f"Write Error: {e}")
            return

        res_key = self.settings.get('video_resolution', '720p')
        max_height = RESOLUTION_PRESETS.get(res_key, 720)
        if not self._start_mtv_bgv(code_str):
            self.start_video_playback(
                force_restart=self.bg_video_continuous_play,
                max_height=max_height, show_overlay=False)

        db_metadata = {
            't': song.get('name', ''), 's': song.get('artistName', ''),
            'l': '', 'm': '', 'lag': song.get('langName', ''), 'sty': ''
        }
        self._apply_title_romanization(db_metadata)

        if guide_bytes and guide_parsed:
            self._current_midi_bytes = guide_bytes
            self.temp_guide_path = None
            self._load_midi_common(guide_parsed, lang_name)

            def _start_mp3_playback():
                """
                Actually creates the chorus-mode MIDI thread (if any) and starts
                MP3 playback. In chorus mode this only runs once the PREVIOUS
                MIDI thread has fully released its output port (see below) —
                otherwise the new MidiPlayerThread can hit a "port busy" retry
                (1s sleep, audio.py run()) that desyncs its start_time_anchor
                from the MP3, which only showed up intermittently depending on
                how quickly the next song was loaded.
                """
                if getattr(self, '_song_load_token', 0) != my_token:
                    # A newer song was requested while we were waiting for the
                    # old MIDI port to close. Drop this stale attempt instead
                    # of loading it (possibly mismatched with the newer song).
                    return
                if self.settings.get('chorus_mode', False):
                    self.log_to_status("Chorus Mode: Syncing MIDI guide with MP3...")
                    output_name = self.settings.get('midi_device', 'Default')
                    output_name_2 = self.settings.get('midi_device_2', 'Default')
                    dual_mode = bool(self.settings.get('dual_midi_port', False))
                    mel_ch = int(self.settings.get('melody_channel', 0))
                    self.player_thread = MidiPlayerThread(
                        None,
                        parsed=self.parsed,
                        use_mido=self.use_synth,
                        output_name=output_name,
                        output_name_sec=output_name_2,
                        dual_mode=dual_mode,
                        melody_channel_idx=mel_ch,
                        midi_bytes=guide_bytes,
                    )
                    self.player_thread.start()
                    mute_states = self.settings.get('midi_mute_states', [False] * 32)
                    lock_states = self.settings.get('midi_lock_states', [False] * 32)
                    self.player_thread.update_safe_state(mute_states, lock_states)
                    self.player_thread.set_volume(self.current_master_vol)
                    self.player_thread.set_melody_level(self.current_melody_level)
                    self.current_transpose = 0
                    self.update_transpose_display()
                    self.player_thread.update_safe_transpose(0, send_notes_off=False)
                    self.player_thread.set_tempo_ratio(1.0)
                    self.player_thread.resume()

                if self.parsed and 'metadata' in self.parsed:
                    meta = self.parsed['metadata']
                    if not meta.get('t'): meta['t'] = db_metadata['t']
                    if not meta.get('s'): meta['s'] = db_metadata['s']
                    self._apply_title_romanization(meta)
                    self.painter.set_metadata(meta)
                else:
                    self.lines = []
                    self.parsed = None
                    self.painter.set_metadata(db_metadata)

                self.painter.set_idle_state(False)
                if self.painter.metadata_title_lines:
                    self.painter.set_show_metadata(True)
                self.painter.randomize_song_color()

                self.current_song_duration_ms = 0
                self.mp3_player = MP3Player()
                self.mp3_player.load(my_temp_mp3_path)

                start_vol = self.current_master_vol
                if self.settings.get('chorus_mode', False):
                    start_vol = int(
                        self.current_master_vol * (self.chorus_mp3_level / 10.0))
                self.mp3_player.setVolume(start_vol)

                if self.is_chorus_active():
                    self.multiplex_mode = "STEREO"
                    self.mp3_player.set_channel_mode("STEREO")
                else:
                    self.apply_multiplex_mode()

                self.mp3_player.play()

                if self.settings.get('chorus_mode', False):
                    self.painter.set_media_icon_state("chorus")
                    _vol = start_vol
                    QTimer.singleShot(50, lambda v=_vol: self.mp3_player.setVolume(
                        v) if self.mp3_player else None)
                    QTimer.singleShot(250, lambda v=_vol: self.mp3_player.setVolume(
                        v) if self.mp3_player else None)
                else:
                    self.painter.set_media_icon_state("mpx")

                self.timer.start()
                self.play_btn.setText("Pause")
                self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
                self.stop_btn.setEnabled(True)
                self.log_to_status(
                    f"Playing MP3: [{code_str}] {song.get('name')} (Vol: {start_vol})")
                self.update_now_playing_info()

            if self.settings.get('chorus_mode', False):
                # FIX: don't open the new MIDI port until the previous MIDI
                # thread's reaper has actually closed it. _terminate_midi_thread()
                # detaches self.player_thread immediately but closes the port
                # asynchronously (fade + reset + stop + join, ~650ms-3s later).
                # Racing a new MidiPlayerThread.start() against that close was
                # the source of the intermittent chorus-mode desync: whenever
                # the new thread's _open_port_by_name() hit the still-open old
                # port, it fell into a 1-second sleep-and-retry (audio.py
                # run()) before setting start_time_anchor, so the MIDI guide
                # could start audibly ~1s+ late relative to the MP3 — but only
                # when songs were loaded back-to-back quickly enough for the
                # two threads' lifetimes to overlap.
                self._terminate_midi_thread()
                self._after_midi_fade(_start_mp3_playback)
            else:
                _start_mp3_playback()

    def _play_mp3_song(self, song, code_str):
        self.on_stop(reset_ui=False)
        vol_index = song["mp3_vol_index"]
        if not (0 <= vol_index < len(self.megvol_files)):
            self.log_to_status(
                f"Error: Song requires Volume {vol_index}, but it is not loaded.")
            return
        if self.megvol_files[vol_index] is None:
            self.log_to_status(
                f"Error: MEGVOL{vol_index} is missing from the folder.")
            return
        self._start_async_song_load('mp3', song, code_str)

    def load_midi_file(self, path: str, lang_name: str = "OTHER"):
        self.midi_path = path
        self._current_midi_bytes = None  # disk-based load — clear RAM cache
        self._load_midi_common(parse_midi_file(path, lang_name), lang_name)

    def load_midi_bytes(self, raw_bytes: bytes, lang_name: str = "OTHER",
                        _preparsed=None):
        """Load MIDI directly from RAM bytes — no disk temp file involved. Pass _preparsed to skip re-parsing."""
        self.midi_path = None
        self._current_midi_bytes = raw_bytes
        parsed = _preparsed if _preparsed is not None else parse_midi_file(
            raw_bytes, lang_name)
        self._load_midi_common(parsed, lang_name)

    def _load_midi_common(self, parsed_result, lang_name: str):
        self.song_is_ending = False
        self.lyrics_end_cleared = False
        try:
            self.parsed = parsed_result
            # --- REMOTE UPGRADE: HOOK TEMPO MAP ---
            if self.parsed:
                self.tempo_map = self.parsed.get('tempo_map', [])
            # --------------------------------------
            lyric_tuples = self.parsed['lyric_events_ticks']
            self.lines = build_lines_from_fragments(lyric_tuples)
            log_lyric(f"Parsed {len(self.lines)} lyric lines — lang={lang_name}")

            # --- Authored chord-name track (e.g. "CHORD NAME"/"Chords") ---
            # parse_midi_file() already excludes these from lyric_events_ticks
            # entirely (see parsers.py: _is_chord_track_name). If present,
            # they drive the Chords Display directly via time-lookup instead
            # of relying on real-time note detection — see
            # _update_chord_display().
            self._authored_chord_events = list(self.parsed.get('chord_events_ticks', []))
            self._authored_chord_idx = 0
            self._chord_stable_name = ""
            self._chord_stable_count = 0
            if self._authored_chord_events:
                log_lyric(f"Found {len(self._authored_chord_events)} authored chord "
                           f"events — Chords Display will use the MIDI chord track")

            if self.settings.get('romanization_enabled', False):
                lang_key = lang_name.upper()
                # List of keywords that imply Romanization is valid
                target_langs = ['CHINA', 'CHINESE', 'KOREA', 'JAPAN', 'MAN', 'CAN',
                                'TAI', 'MINNAN', 'VIETNAM']
                is_target_lang = any(k in lang_key for k in target_langs)

                for line in self.lines:
                    txt = line.full_text()
                    # Only apply if Language is CJK-related OR text strictly contains CJK characters
                    # AND ensure we don't romanize empty lines
                    if txt.strip() and (is_target_lang or romanizer.is_cjk(txt)):
                        line.romanized = romanizer.get_romanization(txt, lang_name)
                    else:
                        line.romanized = ""

        except Exception as e:
            print(f"Load Error: {e}")
            self.lines = []
            self.parsed = None
            self._authored_chord_events = []
            self._authored_chord_idx = 0

        fm = QFontMetrics(self.painter.font)
        for ln in self.lines:
            total = 0.0
            for frag in ln.fragments:
                w = fm.horizontalAdvance(frag.text)
                frag.width_px = float(w)
                total += frag.width_px
            ln.total_width_px = float(total)

        self.top_line_index = 0
        self.bottom_line_index = 1 if len(self.lines) > 1 else 0
        self._update_painter_lines()
        self.painter.set_highlights(0.0, 0.0)
        metadata = self.parsed.get('metadata', {}) if self.parsed else {}
        self.painter.set_metadata(metadata)
        self.painter.set_countdown_state("")

        # --- Auto Ruby Toggle ---
        # Ruby (furigana) is only meaningful for Japanese songs.
        # If the user has ruby_enabled ON in settings, activate it only when
        # the current song is Japanese; suppress it for all other languages.
        if self.settings.get('ruby_enabled', False):
            lang_key = lang_name.upper()
            is_japanese = any(k in lang_key for k in ['JAPAN', 'JAP', 'JP'])
            self.painter.set_ruby_enabled(is_japanese)
            if is_japanese:
                log_lyric(f"Ruby ON for Japanese song (lang={lang_name})")
            else:
                log_lyric(
                    f"Ruby suppressed for non-Japanese song (lang={lang_name})")

        ## --- REMOTE UPGRADE: BROADCAST SONG DICTIONARY ---
        if self.remote_thread and self.remote_thread.isRunning() and self.lines:
            try:
                ppqn = self.parsed.get('ticks_per_beat', 480)
                tempo_map = self.parsed.get('tempo_map', [])

                # Extract Tempo Map safely
                js_tempo_map = []
                for t in tempo_map:
                    if isinstance(t, dict):
                        js_tempo_map.append(t)
                    elif isinstance(t, (list, tuple)) and len(t) >= 2:
                        js_tempo_map.append({"tick": t[0], "mpqn": t[1]})

                # 1. Flatten all fragments to easily calculate gaps (JS Logic)
                all_frags = []
                for line in self.lines:
                    for frag in line.fragments:
                        all_frags.append(frag)

                # 2. Calculate endTick for each fragment
                for i in range(len(all_frags)):
                    curr = all_frags[i]
                    if i + 1 < len(all_frags):
                        nxt = all_frags[i + 1]
                        gap = nxt.abs_tick - curr.abs_tick
                        # Hard cap the lyric fill duration! (JS gap > currentPPQN * 4)
                        duration = (ppqn * 2) if gap > (ppqn * 4) else gap
                    else:
                        # Last syllable fallback
                        duration = ppqn * 2

                    # Inject calculated endTick temporarily
                    curr._endTick = curr.abs_tick + duration

                # 3. Build the exact "lines > syllables" array JS expects
                js_lines = []
                for line in self.lines:
                    syllables = []
                    for frag in line.fragments:
                        syllables.append({
                            "text": frag.text,
                            "startTick": frag.abs_tick,
                            "endTick": getattr(frag, '_endTick', frag.abs_tick + (ppqn * 2))
                        })

                    speaker_tag = line.speaker_tag.replace("@", "").lower() if line.speaker_tag else ""
                    js_lines.append({
                        "speaker": speaker_tag,
                        "syllables": syllables
                    })

                    # 4. Final Payload Assembly (MOVED OUTSIDE THE LOOP)
                dict_data = {
                    "type": "SONG_LOADED",
                    "ppqn": ppqn,
                    "tempoMap": js_tempo_map,
                    "lines": js_lines
                }

                self.current_song_dict = dict_data
                # broadcast_state automatically converts the dict to a JSON string
                self.remote_thread.worker.broadcast_state(dict_data)
            except Exception as e:
                print(f"[Remote] Failed to build/send song dictionary: {e}")
        # -------------------------------------------------

    def _apply_title_romanization(self, meta):
        # Check muna kung naka-ON ang setting
        if not self.settings.get('romanization_enabled', False):
            return

        title = meta.get('t', '')
        # If title already has a slash, assume it is already processed or has a subtitle.
        # This stops "Title / Rom / Rom" from happening.
        if " / " in title:
            return

        # Try to get language from metadata 'lag' (Language) tag if available
        lang_hint = meta.get('lag', '')

        # If not in meta, try to infer from loaded song database if we are playing one
        if not lang_hint and self.current_song_code_playing:
            song = self.find_song_by_code(self.current_song_code_playing)
            if song:
                lang_hint = song.get('langName', '')

        if title and romanizer.is_cjk(title):
            try:
                # Pass lang_hint to ensure correct JAP/CHI handling
                rom = romanizer.get_romanization(title, lang_hint)

                if rom and rom.strip() != title.strip():
                    meta['t'] = f"{title} / {rom}"
            except Exception as e:
                print(f"Title Romanization Error: {e}")

    def _update_painter_lines(self):
        top_line = self.lines[self.top_line_index] if self.top_line_index < len(
            self.lines) else None
        bottom_line = self.lines[
            self.bottom_line_index] if self.bottom_line_index < len(
            self.lines) else None

        # Extract data safely
        t_text = top_line.full_text() if top_line else ""
        t_tag = top_line.speaker_tag if top_line else ""
        t_rom = top_line.romanized if top_line else ""

        b_text = bottom_line.full_text() if bottom_line else ""
        b_tag = bottom_line.speaker_tag if bottom_line else ""
        b_rom = bottom_line.romanized if bottom_line else ""

        # Pass objects (top_line, bottom_line) at indices 4 and 9
        self.painter.set_lines(
            t_text, self.top_line_index, t_tag, t_rom, top_line,
            b_text, self.bottom_line_index, b_tag, b_rom, bottom_line
        )

    def cycle_chorus_mp3_volume(self):
        """Cycles MP3 volume in Chorus Mode (0-10 steps) independently of MIDI."""
        # Cycle 0 -> 10 (Step up, loop back to 0)
        self.chorus_mp3_level = (self.chorus_mp3_level + 1) % 11

        # Calculate effective volume: Master * (Level / 10)
        mp3_vol = int(self.current_master_vol * (self.chorus_mp3_level / 10.0))

        if self.current_transpose != 0:
            mp3_vol = 0  # Keep muted if transposed
        #

        if self.mp3_player:
            self.mp3_player.setVolume(mp3_vol)

            # Show Overlay (Generic Bar)
        self.painter.trigger_overlay("MP3 VOL", self.chorus_mp3_level, 0, 10)
        self.broadcast_remote_state()

    def on_transpose_up(self):
        if self.current_transpose < 8:
            self.current_transpose += 1
            self.update_transpose_display()
            self.apply_live_transpose()
            self.painter.trigger_overlay("KEY", self.current_transpose, -8, 8)
            self.broadcast_remote_state()

    def on_transpose_down(self):
        if self.current_transpose > -8:
            self.current_transpose -= 1
            self.update_transpose_display()
            self.apply_live_transpose()
            self.painter.trigger_overlay("KEY", self.current_transpose, -8, 8)
            self.broadcast_remote_state()

    def on_melody_cycle(self):
        if self.current_melody_level >= 8:
            self.current_melody_level = 0
        else:
            self.current_melody_level += 1
        if self.player_thread:
            self.player_thread.set_melody_level(self.current_melody_level)
        self.painter.trigger_overlay("MELODY", self.current_melody_level, 0, 8)
        self.broadcast_remote_state()

    def on_volume_up(self):
        self.set_global_volume(self.current_master_vol + 5)

    def on_volume_down(self):
        self.set_global_volume(self.current_master_vol - 5)

    def on_toggle_mute(self):
        """Toggle audio mute. Saves/restores the pre-mute volume so un-muting
        returns to the original level rather than setting to 0."""
        if not hasattr(self, '_pre_mute_vol'):
            self._pre_mute_vol = 0
        if self.current_master_vol > 0:
            # Currently audible — mute
            self._pre_mute_vol = self.current_master_vol
            self.set_global_volume(0)
            self.painter.trigger_overlay("VOLUME", "MUTED", 0, 100)
            self.log_to_status("Audio Muted.")
        else:
            # Currently muted — restore
            restore_vol = self._pre_mute_vol if self._pre_mute_vol > 0 else 80
            self.set_global_volume(restore_vol)
            self.log_to_status(f"Audio Unmuted ({restore_vol}%).")

    def on_tempo_up(self, from_bracket_key=False):
        if from_bracket_key and self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            if s and s.get('type') == 'user_mtv' and self.video_thread:
                self.video_thread.seek_relative_ms(5000)
                self.log_to_status("Forward 5s >>")
                self.painter.trigger_overlay("MODE", ">> 5s", 0, 0)
                return
        if self.current_tempo_idx < 8:
            self.current_tempo_idx += 1
            ratio = 1.0 + (self.current_tempo_idx * 0.05)
            if ratio <= 0.05: ratio = 0.05
            if self.player_thread:
                self.player_thread.set_tempo_ratio(ratio)
            if self.mp3_player:
                self.mp3_player.set_rate(ratio)
            self.painter.trigger_overlay("TEMPO", self.current_tempo_idx, -8, 8)
            self._remote_heartbeat_tick()
            self.broadcast_remote_state()

    def on_tempo_down(self, from_bracket_key=False):
        if from_bracket_key and self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            if s and s.get('type') == 'user_mtv' and self.video_thread:
                self.video_thread.seek_relative_ms(-5000)
                self.log_to_status("<< Backward 5s")
                self.painter.trigger_overlay("MODE", "<< 5s", 0, 0)
                return
        if self.current_tempo_idx > -8:
            self.current_tempo_idx -= 1
            ratio = 1.0 + (self.current_tempo_idx * 0.05)
            if ratio <= 0.05: ratio = 0.05
            if self.player_thread:
                self.player_thread.set_tempo_ratio(ratio)
            if self.mp3_player:
                self.mp3_player.set_rate(ratio)
            self.painter.trigger_overlay("TEMPO", self.current_tempo_idx, -8, 8)
            self._remote_heartbeat_tick()
            self.broadcast_remote_state()

    def on_mpx(self):
        is_user_mp3 = False
        if self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            if s and s.get('type') == 'user_mp3':
                is_user_mp3 = True
        if self.is_chorus_active() and not is_user_mp3:
            self.cycle_chorus_mp3_volume()
        else:
            self.toggle_multiplex()

    def update_transpose_display(self):
        self.transpose_label.setText(f"Key: {self.current_transpose:+d}")

    def apply_live_transpose(self):
        # Calculate the rate change caused by transposition
        # Formula: 2 ^ (semitones / 12)
        if self.current_transpose == 0:
            transpose_rate = 1.0
        else:
            transpose_rate = 2.0 ** (self.current_transpose / 12.0)

        # 1. Apply to MIDI
        if self.player_thread:
            # Apply Pitch Shift to MIDI (This works perfectly without spee
            self.player_thread.update_safe_transpose(self.current_transpose,
                                                     send_notes_off=True)

            base_ratio = 1.0 + (self.current_tempo_idx * 0.05)
            if base_ratio <= 0.05: base_ratio = 0.05
            self.player_thread.set_tempo_ratio(base_ratio)

        # 2. Apply to MP3
        if self.mp3_player:
            # This keeps MP3 rate at 1.0 so it doesn't desync
            self.mp3_player.set_transpose(self.current_transpose)

        if self.is_chorus_active() and self.mp3_player:
            if self.current_transpose != 0:
                # Transposed: Mute MP3 so only MIDI (pitch-shifted) is heard
                self.mp3_player.setVolume(0)
                self.log_to_status(
                    f"Key {self.current_transpose:+d}: MP3 Muted (MIDI Only)")
            else:
                # Normal Key (0): Restore MP3 Volume based on current settings
                target_vol = int(
                    self.current_master_vol * (self.chorus_mp3_level / 10.0))
                self.mp3_player.setVolume(target_vol)
                self.log_to_status("Key Normal: MP3 Audio Restored")
        #

        self.settings['midi_transpose'] = self.current_transpose

    def toggle_multiplex(self):
        # if self.is_chorus_active():
        # self
        # return

        modes = ["STEREO", "LEFT", "RIGHT", "MIXED"]
        try:
            current_idx = modes.index(self.multiplex_mode)
        except ValueError:
            current_idx = 0

        new_idx = (current_idx + 1) % len(modes)
        self.multiplex_mode = modes[new_idx]

        self.painter.trigger_overlay("MPX", self.multiplex_mode, 0, 0)
        self.apply_multiplex_mode()
        self._refresh_remote_window()

    def apply_multiplex_mode(self):
        # 1. Convert mode string to VLC integer constant
        val = 1  # Default Stereo

        # VLC Constants:
        # 1 = Stereo
        # 3 = Left
        # 4 = Right
        # 2 = ReverseStereo (Ginagamit natin ito as Mixed/Mono)

        if self.multiplex_mode == "LEFT":
            val = 3
        elif self.multiplex_mode == "RIGHT":
            val = 4
        elif self.multiplex_mode == "MIXED":
            val = 2

        # 2. Apply to MP3 Player (if active)
        if self.mp3_player:
            if hasattr(self.mp3_player, 'set_channel_mode'):
                self.mp3_player.set_channel_mode(self.multiplex_mode)

        if self.video_thread and hasattr(self.video_thread, 'set_channel'):
            try:
                # Direct integer value ang ipapasa natin sa VideoWorker
                self.video_thread.set_channel(val)
                print(f"Applied MTV Channel Mode: {self.multiplex_mode} -> {val}")
            except Exception as e:
                print(f"Failed to set MTV multiplex: {e}")


    def on_play_pause(self):
        if self.painter.ui_state in ('SCORING', 'RANKING'):
            return
        has_active_player = (
                (self.player_thread is not None) or
                (self.mp3_player is not None) or
                (self.video_thread is not None) or
                (self.mtv_bgv_thread is not None)
            # synced BGV counts as an active player
        )

        # Helper Check If Current Song
        is_mtv = False
        if self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            if s and s.get('type') == 'user_mtv':
                is_mtv = True
        #

        if not has_active_player:
            if not self.current_song_code_playing:
                self.log_to_status("Load files and enter a song code.")
                return
            else:
                self.on_enter_key()
                return

        if self.is_paused:
            # === UNPAUSE ===
            self.is_paused = False
            self.play_start_time = time.perf_counter()
            if self.player_thread: self.player_thread.resume()
            if self.mp3_player: self.mp3_player.play()

            if is_mtv and self.video_thread:
                self.video_thread.set_paused(False)

            # Resume synced MTV BGV (MIDI/MP3 songs with a matching mtvbgv/ video)
            if self.mtv_bgv_thread:
                try:
                    self.mtv_bgv_thread.set_paused(False)
                except Exception as e:
                    print(f"[MTV BGV] Resume error: {e}")

            self.timer.start()
            self.play_btn.setText("Pause")
            self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPause))
            self.status_label.setText("Playing")
            self.painter.set_paused(False, manual_trigger=True)
            if hasattr(self, 'remote_heartbeat_timer'):
                self.remote_heartbeat_timer.start(1000)
            self.broadcast_remote_state()
        else:
            # === PAUSE ===
            self.paused_offset_ms = self.current_play_time_ms()
            self.is_paused = True
            if self.player_thread: self.player_thread.pause()
            if self.mp3_player: self.mp3_player.pause()

            if is_mtv and self.video_thread:
                self.video_thread.set_paused(True)

            # Pause synced MTV BGV (MIDI/MP3 songs with a matching mtvbgv/ video)
            if self.mtv_bgv_thread:
                try:
                    self.mtv_bgv_thread.set_paused(True)
                except Exception as e:
                    print(f"[MTV BGV] Pause error: {e}")

            self.play_btn.setText("Play")
            self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
            self.status_label.setText("Paused")
            self.painter.set_paused(True)
            if hasattr(self, 'remote_heartbeat_timer'):
                self.remote_heartbeat_timer.stop()
            self.broadcast_remote_state()
        self.stop_btn.setEnabled(True)

    def trigger_stop(self):
        # Stop while typing a voucher = back out to the idle screen.
        if self.voucher_entry_active:
            self._cancel_voucher_entry()
            return
        if self._manual_skip_blocked():
            self.log_to_status('Song finishing — waiting for the next queued song.')
            return
        if self.painter.ui_state in ('SCORING', 'RANKING', 'LOADING'):
            return
        # Fade the lyrics out, let the MIDI notes fade, then land on the idle
        # screen automatically once the fades are done (see on_stop).
        self.on_stop(reset_ui=True, with_fadeout=True)

    def start_playback(self):
        self._terminate_midi_thread()
        self.play_start_time = None
        self.paused_offset_ms = 0.0

        # --- REMOTE UPGRADE: RESET LYRICS SYNC STATE ---
        self.lyrics_sync.reset()
        # -----------------------------------------------

        # --- PORT SAFETY: Ensure all other MIDI threads have released the port
        # before opening a new one. midi_sfx.stop() calls stop_and_join() internally,
        # guaranteeing the port is physically closed before MidiPlayerThread starts.
        self.midi_sfx.stop()
        if self.music_box_midi_thread:
            try:
                self.music_box_midi_thread.reset_midi_output()
                self.music_box_midi_thread.stop_and_join(timeout=2.0)
            except Exception:
                pass
            self.music_box_midi_thread = None
        # -------------------------------------------------------------------------

        # Read Settings
        output_name = self.settings.get('midi_device', 'Default')
        output_name_2 = self.settings.get('midi_device_2', 'Default')
        dual_mode = bool(self.settings.get('dual_midi_port', False))
        output_name, output_name_2, dual_mode = self._resolve_midi_output_names(
            output_name, output_name_2, dual_mode
        )
        mel_ch = int(self.settings.get('melody_channel', 0))
        log_midi_device(f"Using MIDI device: '{output_name}'" + (
            f" + '{output_name_2}' (dual)" if dual_mode else ""))

        # Pass to Thread — prefer RAM bytes over disk path to avoid temp files
        _midi_bytes = getattr(self, '_current_midi_bytes', None)
        self.player_thread = MidiPlayerThread(
            self.midi_path,
            parsed=self.parsed,
            use_mido=self.use_synth,
            output_name=output_name,
            output_name_sec=output_name_2,
            dual_mode=dual_mode,
            melody_channel_idx=mel_ch,
            midi_bytes=_midi_bytes,
        )

        self.player_thread.start()
        self.player_thread.set_volume(self.current_master_vol)
        metadata = self.parsed.get('metadata', {}) if self.parsed else {}
        self.painter.set_show_metadata(bool(metadata and metadata.get('t')))
        self.player_thread.resume()
        if not (self.player_thread and self.player_thread.use_mido):
            self.play_start_time = time.perf_counter()

        if hasattr(self, 'remote_heartbeat_timer'):
            self.remote_heartbeat_timer.start(1000)
        self.broadcast_remote_state()

    def on_stop(self, reset_ui: bool = True, _skip_bgv_change: bool = False,
                with_fadeout: bool = False):
        self._abort_voucher_entry()  # a stale voucher entry must never outlive a stop
        self.current_song_dict = None
        if hasattr(self, 'remote_heartbeat_timer'):
            self.remote_heartbeat_timer.stop()
        self.broadcast_remote_state()
        # Block stop during score/ranking screen — user must wait for it to finish
        if self.painter.ui_state in ('SCORING', 'RANKING'):
            return
        # If a graphics fade-out was requested AND we are currently playing,
        # run the animation first, then re-call on_stop without the flag.
        if with_fadeout and hasattr(self,
                                    'painter') and self.painter.ui_state == 'PLAYING':
            # Start the MIDI fade-out + reset NOW, in step with the lyric
            # fade (the reaper fades the notes, resets the port, then stops
            # the thread). The idle screen waits for both to finish.
            # Freeze the lyric clock first, otherwise detaching the player
            # thread would snap the lyrics back to 0:00 mid-fade.
            if not self.is_paused:
                self.paused_offset_ms = self.current_play_time_ms()
                self.is_paused = True
            self._terminate_midi_thread()
            self.painter.start_graphics_fadeout(
                callback=lambda: self.on_stop(reset_ui=reset_ui,
                                              _skip_bgv_change=_skip_bgv_change,
                                              with_fadeout=False)
            )
            return

        if getattr(self, 'painter', None) and getattr(self.painter,
                                                      '_mega_score_timer',
                                                      None):
            self.painter._mega_score_timer.stop()
        if self.music_box_active:
            self._interrupt_music_box()
        self.next_song_timer.stop()
        self.ranking_timer.stop()
        if hasattr(self, 'loading_timer'):
            self.loading_timer.stop()
        # Stop dedicated MIDI SFX (intro / score sounds)
        self.midi_sfx.stop()
        if self.player_thread:
            # NOTE: reset_midi_output + fade + join all happen inside the reaper
            # thread in _terminate_midi_thread — never on the UI thread.
            self._terminate_midi_thread()
        if self.mp3_player:
            self.mp3_player.stop()
            self.mp3_player = None

        # Stop synced MTV background video (mtvbgv), if active.
        self.stop_mtv_bgv()
        # BGV is managed by start_video_playback/stop_bg_video; the MTV thread is
        # a dedicated VideoWorker started in _play_user_content with loop=False and
        # mute=False. It must be explicitly stopped here so pressing Stop (or Next)
        # while an MTV is playing actually halts playback.
        is_mtv = False
        if self.current_song_code_playing:
            _s = self.find_song_by_code(self.current_song_code_playing)
            if _s and _s.get('type') == 'user_mtv':
                is_mtv = True
        if is_mtv and self.video_thread:
            try:
                self.video_thread.frame_ready.disconnect()
                self.video_thread.finished.disconnect()
            except Exception:
                pass
            # Non-blocking teardown: don't stall the UI thread waiting for
            # libVLC to release — let it clean up on its own thread and
            # reap itself via deleteLater once it actually finishes.
            self.video_thread.finished.connect(self.video_thread.deleteLater)
            self._retain_worker(self.video_thread)
            self.video_thread.request_stop()
            self.video_thread = None
            self.painter.current_video_frame = None

        if self.temp_guide_path and os.path.exists(self.temp_guide_path):
            try:
                os.remove(self.temp_guide_path)
            except Exception as e:
                print(
                    f"Cleanup warning: Could not delete {self.temp_guide_path}: {e}")
            self.temp_guide_path = None
        self.timer.stop()
        self.is_paused = False
        self.painter.set_paused(False)
        self.painter.set_interlude_state(False)

        self.play_btn.setText("Play")
        self.play_btn.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.stop_btn.setEnabled(False)
        self.paused_offset_ms = 0.0
        self.play_start_time = None
        self.song_is_ending = False
        self.lyrics_end_cleared = False

        self.playback_song_code_input = ""
        if hasattr(self, 'painter'):
            self.painter.set_playback_input_display("", "", "")

        if reset_ui:
            self.current_song_code_playing = ""
            self.painter.set_media_icon_state(None)
            self.painter.idle_text = self._idle_prompt_text()
            self.status_label.setText("Stopped. Enter a song code.")
            self.lines = []
            self.parsed = None
            self.midi_path = None
            self.painter.set_lines("", 0, "", "", None, "", 1, "", "", None)
            self.painter.set_highlights(0, 0)
            self.painter.set_countdown_state("")
            self.painter.set_show_metadata(False)
            self.debug_label.setText("")
            self.update_queue_ui()
            if self.search_active: self.toggle_search()
            # Clear 4-lines display immediately so stale lyrics do not linger
            if hasattr(self.painter, 'set_4lines_data'):
                self.painter.set_4lines_data([], -1)

            # --- Wait for MIDI fade before switching to idle screen and BGV ---
            # Prevents the idle/next-song state from appearing while old MIDI
            # notes are still fading out (~650 ms).
            _skip = _skip_bgv_change  # capture for closure

            def _do_idle_transition():
                # Coin Mode, credits just ran out: land on a BLANK voucher
                # entry — no leftover song digits or previously typed voucher.
                _locked = (self.coin_mode_enabled()
                           and not self.credits.has_credit()
                           and not self.voucher_entry_active)
                if _locked:
                    self.current_song_code_input = ""
                    self.voucher_input_buffer = ""
                self.painter.set_idle_state(True)
                self.update_idle_display()
                if _locked:
                    self.painter.idle_text = "Enter Voucher"
                    self.painter.set_voucher_display("", "Type your code, press ENTER")
                self.painter.idle_mode = 'SELECT'
                self.idle_cycle_timer.stop()
                self.idle_cycle_timer.start()

                # Free all playback-only RAM (interlude images, score BG, caches)
                self.painter.release_playback_cache()

                res_key = self.settings.get('video_resolution', '720p')
                max_height = RESOLUTION_PRESETS.get(res_key, 720)
                # Only change BGV on explicit Stop or Play — not when advancing via Next button
                if not _skip:
                    self.start_video_playback(
                        force_restart=self.bg_video_continuous_play,
                        max_height=max_height, show_overlay=False)

            self._after_midi_fade(_do_idle_transition)

    def current_play_time_ms(self):
        # 1. Handle Paused State
        if self.is_paused:
            if self.player_thread and self.player_thread.use_mido:
                with self.player_thread._playback_lock:
                    return self.player_thread.playback_time_ms
            elif self.mp3_player:
                # Return static time if paused
                with self.mp3_player._playback_lock:
                    return self.mp3_player.playback_time_ms
            return self.paused_offset_ms

        # 2. Handle MP3 (Active)
        if self.mp3_player:
            if self.mp3_player.mediaStatus() != QMediaPlayer.EndOfMedia:
                # --- FIX: Use interpolated time for smoothness ---
                return self.mp3_player.get_interpolated_ms()

        # 3. Handle MIDI (Active or Fallback)
        if self.player_thread and getattr(self.player_thread, 'use_mido',
                                          False):
            with self.player_thread._playback_lock: return getattr(
                self.player_thread, 'playback_time_ms', 0.0)

        # 4. Fallback to System Timer
        if self.play_start_time is None: return self.paused_offset_ms
        return ((
                        time.perf_counter() - self.play_start_time) * 1000.0) + self.paused_offset_ms

    def get_line_end_time(self, line_index):
        if line_index >= len(self.lines): return 999999999.0
        next_line_idx = line_index + 1

        # If there is a next line, use its start time
        if next_line_idx < len(self.lines):
            return self.lines[next_line_idx].start_ms
        else:
            # === THE JS FIX: Scale by Tempo, not hardcoded 2000ms ===
            last_line = self.lines[line_index]

            # Safe inline BPM calculation to prevent AttributeError crashes
            from megaoke.karaoke.tempo_utils import get_current_bpm
            rate = 1.0 + (self.current_tempo_idx * 0.05)
            if rate <= 0.05: rate = 0.05
            current_tick = getattr(self.player_thread, 'current_tick', 0) if self.player_thread else 0

            current_bpm = get_current_bpm(self.tempo_map, current_tick, rate)

            # Calculate how many MS half a beat is at the current tempo
            ms_per_half_beat = (60000.0 / current_bpm) / 2.0 if current_bpm > 0 else 1000.0

            if last_line.fragments:
                return last_line.fragments[-1].abs_ms + ms_per_half_beat
            else:
                return last_line.start_ms + ms_per_half_beat

    def calculate_highlight_for_line(self, line_index, now_ms):
        if line_index >= len(self.lines): return 0.0
        line = self.lines[line_index]
        if not line.fragments: return 0.0
        line_end_ms = self.get_line_end_time(line_index)
        if now_ms < line.start_ms: return 0.0
        if now_ms >= line_end_ms: return getattr(line, 'total_width_px', 0.0)
        frag_idx = 0
        while frag_idx + 1 < len(line.fragments) and now_ms >= line.fragments[
            frag_idx + 1].abs_ms: frag_idx += 1
        frag = line.fragments[frag_idx]
        frag_start = frag.abs_ms
        if frag_idx + 1 < len(line.fragments):
            frag_end = line.fragments[frag_idx + 1].abs_ms
        else:
            time_to_next = line_end_ms - frag_start
            frag_end = frag_start + min(time_to_next, 1800.0)
        if frag_end <= frag_start:
            progress = 1.0
        else:
            progress = (now_ms - frag_start) / (frag_end - frag_start)
            progress = max(0.0, min(1.0, progress))
        completed_width = 0.0
        for i in range(frag_idx): completed_width += getattr(line.fragments[i],
                                                             'width_px', 0.0)
        current_frag_width = getattr(frag, 'width_px', 0.0)
        highlight_width = completed_width + (current_frag_width * progress)
        return min(highlight_width, getattr(line, 'total_width_px', 0.0))

    def update_debug_label(self, now_ms):
        self.debug_label.setText(f"Time: {now_ms / 1000.0:.1f}s")

    # line transitioning (1 pag feeling generic, 2 pag feeling reyna)
    def get_first_word_end_ms(self, line_index):
        if 0 <= line_index < len(self.lines):
            line = self.lines[line_index]
            if line.fragments:
                if len(line.fragments) > 1:
                    # Multi-word line: trigger lookahead at start of 2nd word
                    return line.fragments[1].abs_ms
                else:
                    # Single-word line: trigger lookahead at the START of the
                    # word (fragments[0].abs_ms) so the next line appears
                    # BEFORE this word begins highlighting, not after it ends.
                    return line.fragments[0].abs_ms
            return line.start_ms + 500
        return 0.0

    def update_ui(self):
        if not self.timer.isActive(): return

        # Calculate 'now' unconditionally at the very top
        now = self.current_play_time_ms()

        # --- 1. Audio Status Check (For Stop/Next) ---
        should_stop = False

        if not self.is_paused:
            has_midi = (self.player_thread is not None)
            has_mp3 = (self.mp3_player is not None)

            midi_alive = has_midi and self.player_thread.is_alive()
            mp3_ended = False
            if has_mp3:
                try:
                    mp3_ended = (self.mp3_player.mediaStatus() == QMediaPlayer.EndOfMedia)
                except:
                    mp3_ended = True

            if has_midi and has_mp3:
                if (not midi_alive) and mp3_ended: should_stop = True
            elif has_midi:
                if not midi_alive: should_stop = True
            elif has_mp3:
                if mp3_ended: should_stop = True

        if should_stop and not self.song_is_ending and self.painter.show_lyrics:
            self.song_is_ending = True
            song = self.find_song_by_code(self.current_song_code_playing)
            if song and song.get('type') in ('user_mtv', 'user_mp3', 'user_midi'):
                QTimer.singleShot(100, self.on_next_song)
                return
            if not self.current_song_code_playing:
                QTimer.singleShot(100, lambda: self.on_stop(reset_ui=True))
                return
            val = self.settings.get('score_mode', 'No MIC for random scoring')
            is_off = (val is False) or ("OFF" in str(val).upper())
            if is_off:
                self.log_to_status("Song finished. Next in 100ms...")
                QTimer.singleShot(100, lambda: self.on_next_song())
            else:
                self.start_scoring()
            return

            # Guard local graphic rendering
            if not self.lines or not self.painter.show_lyrics: return

        # --- 2. Sync Logic ---
        if self.is_chorus_active() and self.player_thread and self.mp3_player and not self.is_paused:
            if self.mp3_player.mediaStatus() != QMediaPlayer.EndOfMedia:
                drift = now - self.player_thread.playback_time_ms
                if abs(drift) > 150:
                    self.player_thread.sync_to_time(now)

        self.update_debug_label(now)

        # --- 4. Timer & Metadata ---
        total_ms = self.current_song_duration_ms
        if self.mp3_player:
            dur = self.mp3_player.media_player.duration()
            if dur > 0: total_ms = dur
        self.painter.set_mini_timer(now, total_ms, self.show_mini_timer)

        if self.painter.show_metadata and self.lines:
            first_line_start_ms = self.lines[0].start_ms
            time_until_first_line = first_line_start_ms - now

            # The exact moment the "4" countdown sprite appears is 2250ms
            # This seamlessly hands off the UI to the countdown
            if time_until_first_line <= (self._countdown_step_ms() * 4.5) or now >= first_line_start_ms:
                self.painter.set_show_metadata(False)
                self.current_countdown_state = ""  # Force immediate UI refresh

        # --- 5. Interlude Calculation (Common for both modes) ---
        countdown_state = ""
        interlude_active = False

        next_start_ms = None
        gap_duration = 0
        found_idx = -1
        prev_line_end_ms = 0

        # Calculate unconditionally for the remote
        for i, line in enumerate(self.lines):
            # Look ahead slightly to find the "next playable line"
            if line.start_ms > (now - 1000):
                next_start_ms = line.start_ms
                found_idx = i
                if i > 0:
                    prev_line = self.lines[i - 1]
                    start_of_last_frag = prev_line.fragments[
                        -1].abs_ms if prev_line.fragments else prev_line.start_ms
                    prev_line_end_ms = start_of_last_frag + 2000
                    gap_duration = line.start_ms - start_of_last_frag
                else:
                    gap_duration = 999999
                break

        if next_start_ms is not None:
            time_until = next_start_ms - now
            if gap_duration > 10000:
                is_gap_safe = (now > prev_line_end_ms)
                # Trigger interlude screen if gap is large
                if time_until > 4000 and found_idx > 0 and is_gap_safe: interlude_active = True

                # Countdown logic — step length depends on countdown type
                # (Stacked and Individual have separate timings).
                step = self._countdown_step_ms()
                if time_until > step * 5:
                    countdown_state = ""
                elif time_until > step * 4:
                    countdown_state = "4"
                elif time_until > step * 3:
                    countdown_state = "3"
                elif time_until > step * 2:
                    countdown_state = "2"
                elif time_until > step:
                    countdown_state = "1"
                elif time_until > 0:
                    countdown_state = "Go"

        if interlude_active and not self.current_interlude_state:
            self.painter.cycle_interlude_image()
            log_interlude(
                f"Interlude started — gap before line {found_idx}, next lyrics in {int(next_start_ms - now) if next_start_ms else '?'}ms")

            # Keep background state tracking clean
        self.current_countdown_state = countdown_state
        self.current_interlude_state = interlude_active

        # --- LINKED UI GUARD ---
        # Only push to Host UI AND Remote UI if the song title (metadata) has cleared
        if not self.painter.show_metadata:

            # 1. Update Host UI (Host handles Images or Text internally)
            self.painter.set_countdown_state(countdown_state)
            self.painter.set_interlude_state(interlude_active)

            # 2. Update Remote UI (Remote expects raw text strings)
            remote_display_text = ""
            if interlude_active:
                if not self.song_queue.is_empty():
                    next_code = self.song_queue.peek_next().code
                    next_song = self.find_song_by_code(next_code)
                    remote_display_text = f"Next: {next_song.get('name', 'Unknown')}" if next_song else "Next: ..."
                else:
                    import random
                    # Prevent flickering by locking the random message while interlude is active
                    if not getattr(self, '_stable_remote_msg', None) or not getattr(self, '_was_interlude', False):
                        self._stable_remote_msg = random.choice(
                            ["Enjoy Singing!", "MegaOke", "Relax & Sing", "Queue is Empty"])
                    remote_display_text = self._stable_remote_msg
                self._was_interlude = True
            else:
                self._was_interlude = False
                remote_display_text = countdown_state  # "4", "3", "2", "1", "Go", or ""

            # Transmit to Remote
            self._remote_send_countdown(remote_display_text)
        else:
            # If metadata/title is still showing, keep the remote cleared
            self._remote_send_countdown("")

        # --- 6. Lyric Display Logic (Branching) ---
        # Check Mode
        if self.lyrics_end_cleared:
            pass  # Song already ended and screen cleared — do not overwrite with stale data
        elif self.painter.lyric_mode == '4 Lines':
            # --- 4 LINE SLOT REPLACEMENT LOGIC (FIXED) ---

            # 1. Identify where we are in the song (Absolute Index)
            current_active_line = 0
            for i, line in enumerate(self.lines):
                if now < self.get_line_end_time(i):
                    current_active_line = i
                    break
            else:
                current_active_line = len(self.lines) - 1

            # Handle Lookahead/Interlude Jumps
            if found_idx != -1 and next_start_ms is not None:
                # If we are in an active interlude OR within 8 seconds of the next line
                if interlude_active or (next_start_ms - now < 8000):
                    # Only jump forward if found_idx is actually ahead of current
                    if found_idx > current_active_line:
                        current_active_line = found_idx

            # 2. Determine which "Pair" is active (0=Lines 0-1, 1=Lines 2-3, etc.)
            active_pair_idx = current_active_line // 2

            # 3. Determine Block State
            is_top_active = (active_pair_idx % 2 == 0)

            # 4. Calculate Lookahead Trigger for Swapping
            should_lookahead = False
            if (current_active_line % 2 == 1):
                # We are on the 2nd line of the pair -> Swap immediately
                should_lookahead = True
            else:
                # We are on the 1st line -> Check time trigger
                trigger_ms = self.get_first_word_end_ms(current_active_line)
                if now >= trigger_ms:
                    should_lookahead = True

            top_pair_display = -1
            bot_pair_display = -1

            if is_top_active:
                # We are singing the Top Block
                top_pair_display = active_pair_idx
                if should_lookahead:
                    bot_pair_display = active_pair_idx + 1  # Show Next
                else:
                    prev = active_pair_idx - 1
                    bot_pair_display = prev if prev >= 0 else active_pair_idx + 1
            else:
                # We are singing the Bottom Block
                bot_pair_display = active_pair_idx
                if should_lookahead:
                    top_pair_display = active_pair_idx + 1  # Show Next
                else:
                    prev = active_pair_idx - 1
                    top_pair_display = prev if prev >= 0 else active_pair_idx + 1

            # 5. Fetch Data and Calculate Visual Index
            four_lines_data = []
            visual_indices_map = []

            def get_line_data_safe(idx):
                if 0 <= idx < len(self.lines):
                    line_obj = self.lines[idx]
                    hl = self.calculate_highlight_for_line(idx, now)
                    # [MODIFIED] Return Romanization (4th element)
                    return (line_obj.full_text(), hl, line_obj.speaker_tag,
                            line_obj.romanized)
                return ("", 0, "",
                        "")  # [MODIFIED] Return 4 elements for empty slots

            # Slot 0 (Top A)
            idx_0 = top_pair_display * 2
            four_lines_data.append(get_line_data_safe(idx_0))
            visual_indices_map.append(idx_0)

            # Slot 1 (Top B)
            idx_1 = top_pair_display * 2 + 1
            four_lines_data.append(get_line_data_safe(idx_1))
            visual_indices_map.append(idx_1)

            # Slot 2 (Bottom A)
            idx_2 = bot_pair_display * 2
            four_lines_data.append(get_line_data_safe(idx_2))
            visual_indices_map.append(idx_2)

            # Slot 3 (Bottom B)
            idx_3 = bot_pair_display * 2 + 1
            four_lines_data.append(get_line_data_safe(idx_3))
            visual_indices_map.append(idx_3)
            self.current_4lines_indices = visual_indices_map

            # 6. Find which visual slot corresponds to the Active Line
            # This ensures the arrow points to the line currently being sung (or about to be sung)
            visual_target_index = -1
            if current_active_line in visual_indices_map:
                visual_target_index = visual_indices_map.index(
                    current_active_line)

            # Pass both the data AND the calculated target index
            self.painter.set_4lines_data(four_lines_data, visual_target_index)

        else:
            # --- DEFAULT 2 LINE LOGIC ---
            did_lines_change = False

            if interlude_active and found_idx != -1:
                # INTERLUDE MODE: Update lyrics secretly behind the curtain
                if self.top_line_index != found_idx:
                    self.top_line_index = found_idx
                    # FIX: Only pre-load the bottom line if it immediately follows
                    # found_idx with no interlude gap in between. If lines[found_idx+1]
                    # is itself separated by a large gap (another interlude), set
                    # bottom_line_index out-of-range so it resolves to None → blank.
                    next_bot_idx = found_idx + 1
                    if next_bot_idx < len(self.lines):
                        cur_line_obj = self.lines[found_idx]
                        last_frag_ms = cur_line_obj.fragments[
                            -1].abs_ms if cur_line_obj.fragments else cur_line_obj.start_ms
                        gap_to_next = self.lines[
                                          next_bot_idx].start_ms - last_frag_ms
                        if gap_to_next > 10000:
                            # Another big gap ahead — leave bottom blank (out-of-range sentinel)
                            self.bottom_line_index = len(self.lines)
                        else:
                            self.bottom_line_index = next_bot_idx
                    else:
                        self.bottom_line_index = len(self.lines)
                    did_lines_change = True
            else:
                curr_top = self.top_line_index
                curr_bot = self.bottom_line_index

                # Check TOP Line Switch
                if curr_top < len(self.lines):
                    trigger_ms = self.get_first_word_end_ms(curr_top)
                    if now >= trigger_ms:
                        target = curr_top + 1
                        if target < len(self.lines):
                            dist_to_next = self.lines[target].start_ms - now
                            if dist_to_next < 8000:
                                if self.bottom_line_index != target:
                                    self.bottom_line_index = target
                                    did_lines_change = True

                # Check BOTTOM Line Switch
                if curr_bot < len(self.lines):
                    trigger_ms = self.get_first_word_end_ms(curr_bot)
                    if now >= trigger_ms:
                        target = curr_bot + 1
                        if target < len(self.lines):
                            dist_to_next = self.lines[target].start_ms - now
                            if dist_to_next < 8000:
                                if self.top_line_index != target:
                                    self.top_line_index = target
                                    did_lines_change = True

            # Data Preparation for 2-Lines
            hide_enabled = self.settings.get('interlude_hiding_enabled', False)
            lookahead_ms = float(self.settings.get('lyric_lookahead', 8000.0))

            def get_lyric_text(line_obj, now_ms):
                if not line_obj: return "", "", ""
                if hide_enabled:
                    if line_obj.start_ms - now_ms > lookahead_ms: return "", "", ""
                return line_obj.full_text(), line_obj.speaker_tag, line_obj.romanized

            if did_lines_change or (
                    not self.lyrics_end_cleared and
                    (
                            self.painter.top_line == "" or self.painter.bottom_line == "")
            ):
                top_line = self.lines[
                    self.top_line_index] if self.top_line_index < len(
                    self.lines) else None
                bottom_line = self.lines[
                    self.bottom_line_index] if self.bottom_line_index < len(
                    self.lines) else None

                t_text, t_tag, t_rom = get_lyric_text(top_line, now)
                b_text, b_tag, b_rom = get_lyric_text(bottom_line, now)

                self.painter.set_lines(
                    t_text, self.top_line_index, t_tag, t_rom, top_line,
                    b_text, self.bottom_line_index, b_tag, b_rom, bottom_line
                )

            top_highlight = self.calculate_highlight_for_line(
                self.top_line_index, now)
            bottom_highlight = self.calculate_highlight_for_line(
                self.bottom_line_index, now)
            self.painter.set_highlights(top_highlight, bottom_highlight)

        # -------------------------------------------------------------------------
        # [NEW] Clean Ending Logic (Clear screen after last lyric)
        # Place this AT THE END of update_ui, usually after the lyric update logic
        # -------------------------------------------------------------------------
        if self.lines:
            last_line = self.lines[-1]

            # Determine the exact time the last word finishes
            if last_line.fragments:
                last_finish_ms = last_line.fragments[-1].abs_ms
            else:
                last_finish_ms = last_line.end_ms

            # Add a 1.5 second buffer + 0.5s extra delay before clearing
            if now > (last_finish_ms + 2000.0):
                if not self.lyrics_end_cleared:  # Only clear ONCE, then lock it
                    self.lyrics_end_cleared = True

                    # Clear Default 2-Line Mode
                    self.painter.set_lines("", 0, "", "", None, "", 1, "", "",
                                           None)
                    self.painter.set_highlights(0.0, 0.0)

                # Clear 4-Line Mode
                if hasattr(self.painter, 'set_4lines_data'):
                    self.painter.set_4lines_data([], -1)

                self.painter.update()

            # --- REMOTE UPGRADE: 60FPS Instant Line Flip Broadcast ---
            self._broadcast_line_flip_if_changed(now)

            # ── Chord detection (throttled to ~10 fps) ────────────────────────
            self._chord_update_counter = (self._chord_update_counter + 1) % 6
            if self._chord_update_counter == 0:
                self._update_chord_display()
            # ─────────────────────────────────────────────────────────────────
            # ─────────────────────────────────────────────────────────────────

    def _update_chord_display(self):
        """
        Push the current chord name to the painter. Respects the
        chord_display_enabled setting and the current transpose value so
        chord names always track the key.

        Two sources, in priority order:
          1. Authored chord track — if the loaded MIDI had a dedicated
             "CHORD NAME"/"Chords"/"Chord" track (parsed separately from
             lyrics, see parsers.py), its time-stamped chord names are
             looked up directly. This is exact, so it's always shown when
             available, regardless of the Smart Chords setting.
          2. Smart Chords (real-time detection) — only used as a fallback
             for songs with NO authored chord track, and only when the
             separate "smart_chords_enabled" setting is turned on. This
             keeps the two features clearly distinct: exact authored chords
             always show if present; auto-guessed chords are opt-in.
        """
        if not getattr(self.painter, 'chord_display_enabled', False):
            self.painter.set_chord("")
            return

        if self.painter.ui_state != 'PLAYING':
            self.painter.set_chord("")
            return

        # --- Source 1: authored chord track (exact, from the MIDI file) ---
        if self._authored_chord_events:
            now = self.current_play_time_ms()
            events = self._authored_chord_events
            idx = self._authored_chord_idx
            # Advance forward while the next event is due
            while idx + 1 < len(events) and events[idx + 1][1] <= now:
                idx += 1
            # Handle seeking backward (e.g. song restarted / rewound)
            while idx > 0 and events[idx][1] > now:
                idx -= 1
            self._authored_chord_idx = idx

            chord = events[idx][2] if events and events[idx][1] <= now else ""
            self.painter.set_chord(chord)
            return

        # --- Source 2: Smart Chords real-time detection ---
        # No authored chord track for this song — only proceed if the user
        # has explicitly opted into Smart Chords (auto-detect) in settings.
        if not getattr(self, 'smart_chords_enabled', False):
            self.painter.set_chord("")
            return

        if not self.player_thread or not self.player_thread.is_alive():
            self.painter.set_chord("")
            return

        # Snapshot active notes safely (MidiPlayerThread._playback_lock)
        try:
            with self.player_thread._playback_lock:
                active_notes = {ch: set(notes)
                                for ch, notes in
                                self.player_thread.active_notes.items()
                                if notes}
                is_drum = list(self.player_thread._safe_is_drum)
        except Exception:
            self.painter.set_chord("")
            return

        # NOTE: active_notes stores already-transposed pitches (msg_to_send.note),
        # so we must NOT apply transpose a second time here.
        chord = self._chord_detector.detect(
            active_notes, is_drum,
            transpose=0
        )

        # Temporal smoothing: both chord names AND blank results must persist
        # for _CHORD_STABLE_THRESHOLD consecutive frames before being pushed to
        # the display.  This prevents the chord from flashing off during brief
        # rests or note transitions where the detector momentarily returns "".
        if chord == self._chord_stable_name:
            self._chord_stable_count += 1
            if self._chord_stable_count >= self._CHORD_STABLE_THRESHOLD:
                self.painter.set_chord(chord)
        else:
            self._chord_stable_name = chord
            self._chord_stable_count = 1
            # Don't push yet — wait for it to stabilise

    def play_intro(self):
        if getattr(self, '_closing', False):
            return
        if not self.settings.get('startup_sound_enabled', True):
            return
        target = None
        base_path = self.settings.get('numbersound_path', '')
        if not base_path: base_path = PLF_DIR

        # Simplified Check List (Using set to avoid duplicates)
        paths_to_check = []
        if base_path:
            paths_to_check.append(os.path.join(base_path, "intro.mid"))
            paths_to_check.append(os.path.join(base_path, "intro.mp3"))

        # FIX: fallback must be PLF_DIR (assets/sounds), not FONT_DIR
        # (assets/icons) — FONT_DIR never contains sound files, so this
        # fallback was previously a no-op whenever numbersound_path was
        # pointed somewhere that didn't have intro.mid/.mp3.
        if PLF_DIR != base_path:
            paths_to_check.append(os.path.join(PLF_DIR, "intro.mid"))
            paths_to_check.append(os.path.join(PLF_DIR, "intro.mp3"))

        for p in paths_to_check:
            if os.path.exists(p):
                target = p
                break

        if not target:
            log_intro(
                f"No intro.mid/.mp3 found in '{base_path}' or fallback '{PLF_DIR}'.")

        if target:
            self.log_to_status(f"Playing Intro: {target}")
            log_intro(f"Playing intro: {target}")
            intro_pct = max(0, min(100, int(self.settings.get('intro_volume', 100))))
            intro_vol = int(round(self.current_master_vol * (intro_pct / 100.0)))
            if target.lower().endswith(('.mid', '.midi')):
                # Use dedicated MidiSFXPlayer — does NOT touch self.player_thread
                output_name = self.settings.get('midi_device', 'Default')
                self.midi_sfx.play(target, output_name=output_name,
                                   volume=intro_vol)
            else:
                self.intro_player = MP3Player()
                self.intro_player.load(target)
                self.intro_player.setVolume(intro_vol)
                if hasattr(self.intro_player, 'set_channel_mode'):
                    self.intro_player.set_channel_mode("STEREO")
                self.intro_player.play()

