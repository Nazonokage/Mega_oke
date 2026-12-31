"""Queue UI, persistence, duplicate confirmation, and song-advance mixin for KaraokeApp."""

from typing import Optional

from PyQt5.QtCore import QRect, QTimer
from PyQt5.QtWidgets import QDialog

from megaoke.core.config import RESOLUTION_PRESETS
from megaoke.karaoke.queue import QueueEntry, load_queue_safe, save_queue_atomic
from megaoke.services.diagnostics import log_queue_remove
from megaoke.ui.dialogs import DuplicateQueueDialog
from megaoke.ui.overlay_manager import SecondaryWindowManager


class QueueControllerMixin:
    """Encapsulates overlay manager wiring, queue persistence/UI, and next-song transitions."""

    def _init_overlay_manager(self):
        self.overlay_manager = SecondaryWindowManager(
            self, auto_dismiss_sec=self.settings.get('overlay_auto_dismiss_sec', 10)
        )
        self.overlay_manager.install()
        self.overlay_manager.register(
            "queue",
            is_open=lambda: bool(self.mouse_controls.panel.isVisible()),
            close_fn=lambda: self.mouse_controls.panel.hide(),
            widget=self.mouse_controls.panel,
            toggle_rect_fn=lambda: self._widget_global_rect(self.mouse_controls),
            auto_dismiss=True,
            close_on_transition=True,
            click_outside_dismiss=True,
        )
        self.overlay_manager.register(
            "search",
            is_open=lambda: bool(self.search_active),
            close_fn=self._close_search_immediate,
            rect_fn=self.painter.search_panel_global_rect,
            toggle_rect_fn=lambda: self._widget_global_rect(self.mouse_controls),
            set_opacity_fn=self.painter.set_search_opacity,
            auto_dismiss=True,
            close_on_transition=True,
            click_outside_dismiss=True,
        )
        self.overlay_manager.register(
            "setup",
            is_open=lambda: bool(self.setup_screen.is_visible()),
            close_fn=self._close_setup_immediate,
            rect_fn=self.setup_screen.panel_global_rect,
            toggle_rect_fn=lambda: self._widget_global_rect(self.mouse_controls),
            set_opacity_fn=self.setup_screen.set_opacity,
            auto_dismiss=True,
            close_on_transition=True,
            click_outside_dismiss=True,
        )
        self.mouse_controls.queue_opened.connect(
            lambda: self.overlay_manager.notify_opened("queue", animated=True)
        )
        self.mouse_controls.queue_closing.connect(
            lambda: self.overlay_manager.dismiss("queue", animated=True, restore_focus=True)
        )

    @staticmethod
    def _widget_global_rect(widget):
        if widget is None or not widget.isVisible():
            return None
        r = widget.rect()
        return QRect(widget.mapToGlobal(r.topLeft()), r.size())

    def _close_search_immediate(self):
        self.painter.overlay_renderer.hide_touch_popup()
        if self.search_active:
            self.search_active = False
            self.search_input_buffer = ""
            self.search_selection_index = 0
            self.painter.idle_mode = 'SELECT'
            self.idle_cycle_timer.stop()
            self.idle_cycle_timer.start()
            self.sync_search_ui()
        self.painter.set_search_opacity(1.0)

    def _close_setup_immediate(self):
        if self.setup_screen.is_visible():
            self.setup_screen.hide()
        self.setup_screen.set_opacity(1.0)

    def _persist_queue(self):
        if getattr(self, '_queue_persistence_disabled', False):
            return
        save_queue_atomic(
            self.song_queue,
            current_song_code=getattr(self, 'current_song_code_playing', ''),
        )

    def _restore_persisted_queue(self):
        if getattr(self, '_queue_persistence_disabled', False):
            return
        load_queue_safe(self.song_queue)
        if not self.song_queue.is_empty():
            self.update_queue_ui()

    def _find_duplicate_in_queue(self, queue_code: str, song: Optional[dict]):
        norm_code = str(queue_code or "").lstrip("0") or str(queue_code or "")
        norm_title = str((song or {}).get('name', '') or '').strip().lower()
        norm_artist = str((song or {}).get('artistName', '') or '').strip().lower()
        for idx, entry in enumerate(self.song_queue.entries(), 1):
            e_code = str(entry.code or "").lstrip("0") or str(entry.code or "")
            if e_code == norm_code:
                return idx, entry
            if norm_title and norm_artist:
                existing = self.find_song_by_code(entry.code)
                if existing:
                    ex_title = str(existing.get('name', '') or '').strip().lower()
                    ex_artist = str(existing.get('artistName', '') or '').strip().lower()
                    if ex_title == norm_title and ex_artist == norm_artist:
                        return idx, entry
        return None

    def _confirm_duplicate_queue(self, queue_code: str, song: Optional[dict]) -> bool:
        dup = self._find_duplicate_in_queue(queue_code, song)
        if dup is None:
            return True
        pos, _entry = dup
        title = (song or {}).get('name', '') or queue_code
        artist = (song or {}).get('artistName', '') or ''
        label = f"{title} - {artist}" if artist else title
        dlg = DuplicateQueueDialog(
            label,
            code_str=str(queue_code).zfill(6),
            position_text=f"Position #{pos}",
            parent=self._skip_confirm_parent(),
        )
        return self._exec_modal_with_fade(dlg)

    def _exec_modal_with_fade(self, dialog: QDialog) -> bool:
        from PyQt5.QtCore import QPropertyAnimation, QEasingCurve
        dialog.setWindowOpacity(0.0)
        anim = QPropertyAnimation(dialog, b"windowOpacity", dialog)
        anim.setDuration(150)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setEasingCurve(QEasingCurve.OutCubic)
        QTimer.singleShot(0, anim.start)
        accepted = (dialog.exec_() == QDialog.Accepted)
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.restore_main_focus()
        return accepted

    def update_queue_ui(self):
        total = len(self.song_queue)
        display_limit = int(self.settings.get('queue_display_limit', 8))

        start_index = 0
        if self.queue_selection_index != -1:
            if self.queue_selection_index >= display_limit:
                start_index = self.queue_selection_index - (display_limit - 1)
            start_index = max(0, min(start_index, total - display_limit))
            if start_index < 0: start_index = 0

        end_index = min(start_index + max(display_limit, 24), total)
        all_entries = self.song_queue.entries()
        display_queue_entries = all_entries[start_index: end_index]
        # Painter expects strings, so extract .code (and titles for swap-fade)
        display_queue = [entry.code for entry in display_queue_entries]
        display_titles = []
        for entry in display_queue_entries:
            s = self.find_song_by_code(entry.code)
            display_titles.append(s.get('name', '') if s else '')

        visual_selected_index = -1
        if self.queue_selection_index != -1:
            visual_selected_index = self.queue_selection_index - start_index
            if not (0 <= visual_selected_index < len(
                    display_queue)): visual_selected_index = -1

        info_text = ""
        if self.queue_selection_index != -1 and 0 <= self.queue_selection_index < total:
            code = all_entries[self.queue_selection_index].code
            song = self.find_song_by_code(code)
            if song:
                info_text = f"[{self.queue_selection_index + 1}/{total}] {song.get('name', 'Unknown')} - {song.get('artistName', 'Unknown')}"
            else:
                info_text = f"[{self.queue_selection_index + 1}/{total}] Unknown Song"

        self.painter.set_queue(display_queue, total, visual_selected_index,
                               info_text, next_index=0 if start_index == 0 and total else -1,
                               titles=display_titles)
        if hasattr(self, 'mouse_controls'):
            songs = []
            for entry in all_entries:
                song = self.find_song_by_code(entry.code) or {}
                songs.append((entry.code, song.get('name', entry.code), song.get('artistName', '')))
            self.mouse_controls.set_queue(songs, [entry.slot_id for entry in all_entries])
        self.update_now_playing_info()

    def _reorder_upcoming_songs(self, slot_ids):
        if getattr(self, '_closing', False):
            return
        entries = self.song_queue.entries()
        selected = entries[self.queue_selection_index].slot_id if 0 <= self.queue_selection_index < len(entries) else None
        if self.song_queue.reorder(slot_ids):
            self.queue_selection_index = next((i for i, entry in enumerate(self.song_queue.entries())
                                               if entry.slot_id == selected), -1)
            if hasattr(self, '_persist_queue'):
                self._persist_queue()
            self.broadcast_remote_state()
        # A stale drop can race a naturally advancing song; redraw the real queue.
        self.update_queue_ui()

    def _remove_upcoming_song(self, slot_id):
        if getattr(self, '_closing', False):
            return
        for index, entry in enumerate(self.song_queue.entries()):
            if entry.slot_id == slot_id:
                self.queue_selection_index = index
                self.cancel_selected_reservation()
                return
        self.update_queue_ui()

    def clear_queue_selection(self):
        self.queue_selection_index = -1
        self.update_queue_ui()

    def navigate_queue(self, direction):
        total = len(self.song_queue)
        if total == 0: return
        if self.queue_selection_index == -1:
            if direction > 0:
                self.queue_selection_index = 0
            else:
                self.queue_selection_index = total - 1
        else:
            self.queue_selection_index += direction
            if self.queue_selection_index < 0:
                self.queue_selection_index = total - 1
            elif self.queue_selection_index >= total:
                self.queue_selection_index = 0
        self.queue_selection_timer.start(7000)
        self.update_queue_ui()

    def cancel_selected_reservation(self):
        if self.song_queue.is_empty() or self.queue_selection_index == -1: return
        real_index = self.queue_selection_index
        if 0 <= real_index < len(self.song_queue):
            removed_entry = self.song_queue.remove_by_index(real_index)
            if removed_entry:
                removed_code = removed_entry.code
                self.log_to_status(f"Cancelled reservation: {removed_code}")
                removed_song = self.find_song_by_code(removed_code)
                log_queue_remove(
                    f"{removed_code} — {removed_song.get('name', '?') if removed_song else '?'} (slot {real_index + 1})")

            if self.queue_selection_index >= len(self.song_queue):
                self.queue_selection_index = max(0, len(self.song_queue) - 1)

            if self.song_queue.is_empty():
                self.queue_selection_index = -1
                self.queue_selection_timer.stop()
            else:
                self.queue_selection_timer.start(7000)

            if hasattr(self, '_persist_queue'):
                self._persist_queue()
            self.update_queue_ui()
            self.broadcast_remote_state()

        # ----------------------------------------

    def request_manual_next(self):
        """Button Next. Score and ranking screens still advance immediately.
        Skipping a song that is actually playing goes through the confirm."""
        if self.painter.ui_state in ('SCORING', 'RANKING'):
            self.on_next_song()
            return
        self._on_next_with_fadeout()

    def _skip_confirm_parent(self):
        """In projector mode the song is on the TV, so the question stays on the laptop."""
        remote = getattr(self, 'remote_window', None)
        if getattr(self, 'is_projector_mode', False) and remote is not None and remote.isVisible():
            return remote
        return self

    def _confirm_skip_current_song(self):
        """Ask before a manual Next cuts off the song that is on right now."""
        if not self.current_song_code_playing or self.painter.ui_state != 'PLAYING':
            return True
        playing = getattr(self.painter, 'info_text_playing', '') or self.current_song_code_playing
        upcoming = getattr(self.painter, 'info_text_next', '') or ''
        if not upcoming or upcoming == 'None':
            upcoming = 'Nothing queued'
        from megaoke import app as _app
        dialog = _app.SkipSongDialog(playing, upcoming, self._skip_confirm_parent())
        if hasattr(self, '_exec_modal_with_fade'):
            return self._exec_modal_with_fade(dialog)
        return dialog.exec_() == QDialog.Accepted

    def _confirm_play_song(self, code_str):
        """Ask before playing a chosen song immediately if another song is on."""
        if not self.current_song_code_playing or self.painter.ui_state != 'PLAYING':
            return True
        playing = getattr(self.painter, 'info_text_playing', '') or self.current_song_code_playing
        code = str(code_str).zfill(6)
        song = self.find_song_by_code(code) if hasattr(self, 'find_song_by_code') else None
        if song:
            name = song.get('name') or code
            artist = song.get('artistName') or ''
            chosen = f"{name} - {artist}" if artist else name
        else:
            chosen = code
        from megaoke import app as _app
        dialog = _app.SkipSongDialog(playing, chosen, self._skip_confirm_parent())
        if hasattr(self, '_exec_modal_with_fade'):
            return self._exec_modal_with_fade(dialog)
        return dialog.exec_() == QDialog.Accepted

    def request_play_song(self, code_str):
        """Play a song immediately, confirming first if one is already playing."""
        if not self._confirm_play_song(code_str):
            self.log_to_status('Kept the current song.')
            return False
        self.play_song_by_code(str(code_str))
        return True

    def _on_next_with_fadeout(self):
        """Next-button handler: fade out graphics first, then advance the queue."""
        if self._manual_skip_blocked():
            self.log_to_status('Song finishing — waiting for the next queued song.')
            return
        if self.painter.ui_state in ('SCORING', 'RANKING'):
            return
        if not self._confirm_skip_current_song():
            self.log_to_status('Kept the current song.')
            return
        if hasattr(self, 'painter') and self.painter.ui_state == 'PLAYING':
            self.painter.start_graphics_fadeout(callback=self.on_next_song)
        else:
            self.on_next_song()

    def on_next_song(self):
        if getattr(self, '_closing', False):
            return
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.dismiss_all_on_transition()
        # Guard against re-entrant advances. There's a window — up to ~1.5s
        # with MIDI fadeout on — between a Next press and the next song
        # actually starting, during which the Next button is still
        # clickable and a song can also auto-advance on its own (song end,
        # ranking finished, etc). If a second on_next_song() call landed in
        # that window it used to kick off a fully independent second advance
        # sequence in parallel with the first; whichever one settled last
        # would win, which is why "Select a Song" sometimes flashed in over
        # "Next Song". Ignore duplicate calls until the current advance
        # finishes (cleared in _play_next_from_queue / the empty-queue path
        # below).
        if getattr(self, '_advancing_next', False):
            return
        self._advancing_next = True
        # Safety net so a stuck flag (e.g. from an unexpected exception
        # somewhere in the chain) can't permanently disable Next.
        QTimer.singleShot(6000, lambda: setattr(self, '_advancing_next', False))

        # Pass _skip_bgv_change=True so on_stop does NOT restart the video
        # (BGV should only change on explicit Play or Stop, not on queue advance)
        self.on_stop(reset_ui=True, _skip_bgv_change=True)

        mode = self.playback_modes[self.playback_mode_index]
        has_songs = not self.song_queue.is_empty()
        will_repeat = (mode in ["REPEAT ONE",
                                "REPEAT ALL"] and self.current_song_code_playing)

        if has_songs or will_repeat:
            next_code = self.song_queue.peek_next().code if has_songs else self.current_song_code_playing

            song = self.find_song_by_code(next_code)
            title = song.get('name', '') if song else ""
            s_type = song.get('type') if song else ""

            if s_type in ('user_mtv', 'user_mp3', 'user_midi'):
                # Wait for MIDI fade before triggering next song so audio does not overlap
                self.log_to_status(f"Next (User Content): {title}")
                self._after_midi_fade(lambda: self.next_song_timer.start(100))
            else:
                # Standard delay for MIDI/Standard MP3 — defer idle display until fade done
                def _start_next_countdown():
                    self.painter.idle_text = "Next Song"
                    self.painter.set_idle_display("      ", "", "")
                    self._pause_bg_video()  # BGV stays paused/frozen during the Next Song screen
                    self.log_to_status("Next song starting in 1.5 seconds...")
                    self.next_song_timer.start(1500)

                self._after_midi_fade(_start_next_countdown)
            #
        else:
            self.log_to_status("Queue is empty.")
            self._advancing_next = False  # nothing left to advance to — settled

            # Queue is empty after song/scoring/ranking — restart BGV so the idle
            # screen doesn't stay black. on_stop() was called above with
            # _skip_bgv_change=True (correct for queue advances), so we must
            # explicitly kick the video back here in the empty-queue branch.
            def _restart_bgv_on_empty():
                res_key = self.settings.get('video_resolution', '720p')
                max_height = RESOLUTION_PRESETS.get(res_key, 720)
                self.start_video_playback(
                    force_restart=self.bg_video_continuous_play,
                    max_height=max_height,
                    show_overlay=False,
                )
                # Coin/credit system: queue just emptied out — if that's
                # because the balance hit 0, make the lockout visible on
                # screen rather than leaving a plain idle prompt.
                if self.coin_mode_enabled() and not self.credits.has_credit():
                    self._show_insert_code_idle()

            self._after_midi_fade(_restart_bgv_on_empty)

        # --- REMOTE UPGRADE: PLAY NEXT QUEUE POP FIX ---

    def _play_next_from_queue(self):
        # The advance we were guarding against duplicates for is now
        # committing to a real outcome (playing a song, or empty queue) —
        # safe to allow a fresh Next press again from here on.
        self._advancing_next = False
        mode_name = self.playback_modes[self.playback_mode_index]

        if self.current_song_code_playing:
            if mode_name == "REPEAT ONE":
                # Create a dummy entry for repeat one to reinsert front safely
                dummy = QueueEntry(0, self.current_song_code_playing)
                self.song_queue.reinsert_front(dummy)
                self.log_to_status(
                    f"Repeat One: Re-playing {self.current_song_code_playing}")
            elif mode_name == "REPEAT ALL":
                dummy = QueueEntry(0, self.current_song_code_playing)
                self.song_queue.reinsert_back(dummy)
                self.log_to_status(
                    f"Repeat All: Cycling {self.current_song_code_playing}")

        if not self.song_queue.is_empty():
            entry = self.song_queue.pop_next()
            code = entry.code
            self._persist_queue()
            self.update_queue_ui()
            self.broadcast_remote_state()
            self.log_to_status(f"Playing next: {code}")
            self.play_song_by_code(code, _ticket_id=getattr(entry, 'ticket_id', None))
        else:
            self.log_to_status("Queue is empty.")
            if self.painter.idle_text == "Next Song":
                self.painter.idle_text = self._idle_prompt_text()
                self.painter.set_idle_state(True)
                self.update_idle_display()
                self.painter.idle_mode = 'SELECT'
                self.idle_cycle_timer.stop()
                self.idle_cycle_timer.start()
            # BGV was skipped by on_next_song (_skip_bgv_change=True). Now that
            # the queue is confirmed empty, restart it so idle doesn't go black.
            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            self.start_video_playback(
                force_restart=self.bg_video_continuous_play,
                max_height=max_height,
                show_overlay=False,
            )
            # In case start_video_playback kept the existing (paused) thread
            # instead of creating a fresh one, make sure it's unfrozen.
            self._resume_bg_video()

        # ---------------------------------------------

