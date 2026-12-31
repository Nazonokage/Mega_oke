"""Remote control / WebSocket server mixin for KaraokeApp."""

from megaoke.services.remote.server import RemoteThread
from megaoke.services.remote.actions import default_registry as remote_action_registry


class RemoteControlMixin:
    """Encapsulates WebSocket remote-control server lifecycle, handlers, and sync."""

    def stop_remote_server(self):
        """Stops the remote server thread if running."""
        if self.remote_thread:
            self.log_to_status("Stopping Remote Server...")
            self.remote_thread.stop()
            self.remote_thread.wait()
            self.remote_thread = None
            self.painter.set_remote_ip("", 0)
            self.log_to_status("Remote Server Stopped.")

    def init_remote_server(self):
        if not self.settings.get('enable_remote_server', False):
            return
        if self.remote_thread:
            return

        self.log_to_status("Starting Remote Server on port 48080...")
        self.remote_thread = RemoteThread(song_database_ref=self.song_database)
        self.remote_thread.worker.log_msg.connect(self.log_to_status)
        self.remote_thread.worker.direct_command.connect(self.handle_remote_command)
        self.remote_thread.start()

        self.local_ip = self.remote_thread.worker.get_local_ip()
        self.painter.set_remote_ip(self.local_ip, 48080)
        self.log_to_status(f"Remote access ready: ws://{self.local_ip}:48080")

    def handle_remote_command(self, action, payload):
        remote_action_registry.dispatch(action, payload, app=self)

    def _remote_handle_play(self, payload):
        if isinstance(payload, dict):
            payload = payload.get('code', payload)
        if payload and str(payload).strip():
            self.play_song_by_code(str(payload).strip())
        else:
            self.on_play_pause()

    def _remote_handle_remove(self, payload):
        try:
            slot_id = int(payload)
            removed_entry = self.song_queue.remove_by_slot_id(slot_id)
            if removed_entry:
                self._persist_queue()
                self.update_queue_ui()
                self.broadcast_remote_state()
                self.log_to_status(f"Remote removed reservation: {removed_entry.code}")
                return
        except (ValueError, TypeError):
            pass

        code_str = str(payload).strip()
        entries = self.song_queue.entries()
        for i, entry in enumerate(entries):
            if str(entry.code) == code_str:
                if self.song_queue.remove_by_index(i):
                    self._persist_queue()
                    self.update_queue_ui()
                    self.broadcast_remote_state()
                    self.log_to_status(f"Remote removed reservation by code: {code_str}")
                    return

    def _remote_handle_key(self, payload):
        try:
            val = int(payload)
            if val > 0:
                self.on_transpose_up()
            elif val < 0:
                self.on_transpose_down()
        except Exception:
            pass

    def _remote_handle_tempo(self, payload):
        try:
            val = int(payload)
            if val > 0:
                self.on_tempo_up()
            elif val < 0:
                self.on_tempo_down()
        except Exception:
            pass

    def _remote_handle_melody(self, payload):
        self.on_melody_cycle()

    def _remote_send_song_dict(self):
        if hasattr(self, 'current_song_dict') and self.current_song_dict:
            if self.remote_thread and self.remote_thread.isRunning():
                self.remote_thread.worker.broadcast_state(self.current_song_dict)

    def _on_client_connected(self):
        """Fired automatically when a remote connects to Python Host."""
        self.broadcast_remote_state()
        if self.current_song_code_playing and getattr(self, 'remote_thread', None) and self.remote_thread.isRunning():
            if hasattr(self, 'current_song_dict') and self.current_song_dict:
                self.remote_thread.worker.broadcast_state(self.current_song_dict)

            self.last_broadcast_lines_hash = ""
            self._remote_heartbeat_tick()

            if getattr(self, 'current_interlude_state', False):
                remote_display_text = getattr(self, '_stable_remote_msg', "Enjoy Singing!")
            else:
                remote_display_text = getattr(self, 'current_countdown_state', "")

            self._last_broadcast_countdown = None
            self._remote_send_countdown(remote_display_text)

    def broadcast_remote_state(self):
        """Sends JSON update to the Remote App."""
        if not self.remote_thread or not self.remote_thread.isRunning():
            return
        queue_data = [str(entry.code) for entry in self.song_queue.entries()]
        now_playing_title = "Unknown"
        now_playing_artist = ""
        if self.current_song_code_playing:
            s = self.find_song_by_code(self.current_song_code_playing)
            now_playing_title = s.get('name', 'Unknown') if s else "Unknown"
            now_playing_artist = s.get('artistName', '') if s else ""
        current_time_sec = int(self.current_play_time_ms() / 1000)
        state = {
            "type": "state_update",
            "status": "paused" if getattr(self, 'is_paused', False) else getattr(self.painter, 'ui_state', 'IDLE'),
            "volume": getattr(self, 'current_master_vol', 100),
            "is_muted": getattr(self, 'current_master_vol', 100) == 0,
            "transpose": getattr(self, 'current_transpose', 0),
            "tempo": getattr(self, 'current_tempo_idx', 0),
            "melody": getattr(self, 'current_melody_level', 5),
            "mpx_mode": getattr(self, 'multiplex_mode', 'STEREO'),
            "current_song_code": self.current_song_code_playing or "",
            "countdown": getattr(self, 'current_countdown_state', ""),
            "interlude": getattr(self, 'current_interlude_state', False),
            "queue": queue_data,
            "now_playing": {
                "code": self.current_song_code_playing or None,
                "title": now_playing_title if self.current_song_code_playing else "Unknown",
                "artist": now_playing_artist if self.current_song_code_playing else "",
                "time": current_time_sec if self.current_song_code_playing else 0,
            },
            "idle_mode": getattr(self.painter, 'idle_mode', 'SELECT'),
        }
        self.remote_thread.worker.broadcast_state(state)

    def _send_binary_to_remote(self, payload_bytes):
        """Safely bypasses JSON encoders to send raw 16-bit binary data to the remote."""
        if not getattr(self, 'remote_thread', None) or not self.remote_thread.isRunning():
            return
        worker = self.remote_thread.worker
        if hasattr(worker, 'broadcast_binary'):
            worker.broadcast_binary(payload_bytes)
        elif hasattr(worker, 'clients') and hasattr(worker, 'loop'):
            import asyncio
            for client in worker.clients:
                try:
                    asyncio.run_coroutine_threadsafe(client.send(payload_bytes), worker.loop)
                except Exception:
                    pass
        else:
            try:
                worker.broadcast_state(payload_bytes)
            except Exception:
                pass

    def _remote_heartbeat_tick(self):
        """Called by remote_heartbeat_timer every 1000ms when playing. Handles Time and Tick Sync ONLY."""
        if not getattr(self, 'remote_thread', None) or not self.remote_thread.isRunning():
            return
        if not self.current_song_code_playing or getattr(self, 'is_paused', False):
            return

        now = self.current_play_time_ms()
        import struct
        tick = self._get_current_tick(now)
        live_bpm = self.get_current_bpm(tick)
        payload = struct.pack('<Bidf', 6, int(tick), float(now), float(live_bpm))
        self._send_binary_to_remote(payload)

    def _broadcast_line_flip_if_changed(self, now):
        """Called inside update_ui (60FPS) to send instantaneous 16-bit Line Flips (Opcode 7)."""
        if not getattr(self, 'remote_thread', None) or not self.remote_thread.isRunning():
            return
        if not self.current_song_code_playing or getattr(self, 'is_paused', False):
            return

        if getattr(self, 'lines', None):
            current_active_line = 0
            for i, _line in enumerate(self.lines):
                if now < self.get_line_end_time(i):
                    current_active_line = i
                    break
            else:
                current_active_line = len(self.lines) - 1

            t_idx = self.top_line_index
            b_idx = self.bottom_line_index
            current_hash = f"{t_idx}_{b_idx}_{current_active_line}_{self.current_song_code_playing}"

            if current_hash != getattr(self, 'last_broadcast_lines_hash', ''):
                self.last_broadcast_lines_hash = current_hash
                import struct
                tick = self._get_current_tick(now)
                live_bpm = self.get_current_bpm(tick)
                flip_payload = struct.pack('<BHHHif', 7, int(t_idx), int(b_idx), int(current_active_line), int(tick), float(live_bpm))
                self._send_binary_to_remote(flip_payload)

    def _remote_send_countdown(self, countdown_state):
        """Safely sends countdown string to remote only when it changes."""
        if getattr(self, '_last_broadcast_countdown', None) != countdown_state:
            self._last_broadcast_countdown = countdown_state
            if getattr(self, 'remote_thread', None) and self.remote_thread.isRunning():
                import struct
                text_bytes = countdown_state.encode('utf-8')
                payload = struct.pack('<B', 8) + text_bytes
                self._send_binary_to_remote(payload)

    def _remote_send_score(self, final_score):
        """Sends the final calculated score to the remote."""
        if getattr(self, 'remote_thread', None) and self.remote_thread.isRunning():
            self.remote_thread.worker.broadcast_state({
                "type": "score_update",
                "score": int(final_score),
            })

    def _get_current_tick(self, current_ms):
        """Accurately calculates the current MIDI tick, fixing the 0-tick bug for MP3/MTV playback."""
        if self.player_thread and getattr(self.player_thread, 'current_tick', 0) > 0:
            return self.player_thread.current_tick
        if not hasattr(self, 'tempo_map') or not self.tempo_map:
            return int(current_ms * (480.0 / 500.0))
        rate = 1.0 + (self.current_tempo_idx * 0.05)
        if rate <= 0.05:
            rate = 0.05
        tpq = self.parsed.get('ticks_per_beat', 480) if hasattr(self, 'parsed') and self.parsed else 480
        c_tick = 0
        c_time = 0.0
        c_bpm = 120.0
        for tm in getattr(self, 'tempo_map', []):
            tm_tick = tm.get('tick', 0) if isinstance(tm, dict) else tm[0]
            tm_bpm = tm.get('bpm', tm.get('tempo', 120)) if isinstance(tm, dict) else tm[1]
            ticks_in_seg = tm_tick - c_tick
            seg_ms = ticks_in_seg * (60000.0 / (c_bpm * tpq * rate))
            if c_time + seg_ms > current_ms:
                break
            c_time += seg_ms
            c_tick = tm_tick
            c_bpm = tm_bpm
        rem_ms = current_ms - c_time
        if rem_ms > 0:
            c_tick += rem_ms * ((c_bpm * tpq * rate) / 60000.0)
        return int(c_tick)

    def get_current_bpm(self, tick: int) -> float:
        from megaoke.karaoke import tempo_utils
        rate = 1.0 + (self.current_tempo_idx * 0.05)
        if rate <= 0.05:
            rate = 0.05
        return tempo_utils.get_current_bpm(getattr(self, 'tempo_map', []), tick, rate)
