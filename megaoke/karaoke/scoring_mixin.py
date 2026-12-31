"""Scoring and ranking-screen mixin for KaraokeApp."""

import json
import os
import random
import time

from PyQt5.QtCore import QTimer

from megaoke.core.config import PLF_DIR, RANKING_PATH, RESOLUTION_PRESETS
from megaoke.services.diagnostics import log_ranking, log_score, log_scoresound


class ScoringRankingMixin:
    """Encapsulates scoring animation, score SFX, and ranking persistence/UI."""

    def _ranking_candidates(self):
        """Where rankings.json may live, best first.

        The song folder is the natural home, but it is often read-only (network
        share, write-protected drive, or a restricted token). Scores must not be
        lost because of that, so fall back to the per-user data folder and then
        the bundled assets folder.
        """
        from megaoke.core import settings_store

        candidates = []
        folder = self.settings.get('idx_folder_path', '')
        if folder and os.path.isdir(folder):
            candidates.append(os.path.join(folder, "rankings.json"))
        candidates.append(os.path.join(settings_store.user_data_dir(), "rankings.json"))
        candidates.append(RANKING_PATH)

        unique, seen = [], set()
        for path in candidates:
            key = os.path.normcase(os.path.normpath(path))
            if key not in seen:
                seen.add(key)
                unique.append(path)
        return unique

    def _get_ranking_path(self):
        """Preferred rankings.json path (first writable-looking candidate)."""
        return self._ranking_candidates()[0]

    def load_rankings(self):
        self.rankings = []

        for path in self._ranking_candidates():
            if not os.path.exists(path):
                continue
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            except json.JSONDecodeError:
                print(f"Error: Rankings file at {path} is corrupt. Starting fresh.")
                return
            except Exception as e:
                print(f"Error loading rankings from {path}: {e}")
                continue
            if isinstance(data, list):
                self.rankings = data
                print(f"Loaded {len(self.rankings)} rankings from {path}")
                return
            print("Warning: Rankings file format invalid (not a list). Resetting.")
            return

        print(f"No rankings file found at {self._get_ranking_path()}. Starting fresh.")

    def save_rankings(self):
        if not self.rankings: return  # Don't save empty if not needed

        errors = []
        for path in self._ranking_candidates():
            try:
                folder = os.path.dirname(path)
                if folder and not os.path.exists(folder):
                    os.makedirs(folder, exist_ok=True)
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(self.rankings, f, indent=2)
                return True
            except Exception as e:
                errors.append(f"{path}: {e}")

        print("Error saving rankings (every location failed): " + "; ".join(errors))
        return False


    def start_scoring(self):
        self._terminate_midi_thread()
        if self.mp3_player:
            self.mp3_player.stop()
            self.mp3_player = None
        self.timer.stop()
        self.painter.set_interlude_state(False)
        self.painter.ui_state = 'SCORING'

        # Disable transport buttons during score screen
        self.play_btn.setEnabled(False)
        self.stop_btn.setEnabled(False)
        self.next_btn.setEnabled(False)

        # Interlude is no longer visible — free its GIF/image memory immediately
        if self.painter.interlude_movie:
            self.painter.interlude_movie.stop()
            self.painter.interlude_movie = None
        self.painter.interlude_pixmap = None
        self.painter._cached_interlude_pixmap = None
        self.painter._interlude_gif_frame_cache = (None, None, -1)

        if getattr(self.painter, '_mega_score_timer', None):
            self.painter._mega_score_timer.start()

        diff = self.settings.get('score_difficulty', 'Normal')
        if diff == 'High':
            base, ceil = 65, 100
        elif diff == 'Low':
            base, ceil = 85, 100
        else:
            base, ceil = 75, 100

        score = random.randint(base, ceil)

        g_low = self.settings.get('score_greeting_text_50',
                                  "Try again next time")
        g_improve = self.settings.get('score_greeting_text_75',
                                      "Improve your singing")
        g_enough = self.settings.get('score_greeting_text_80',
                                     "You Are a Good Singer")
        g_nice = self.settings.get('score_greeting_text_85', "Nice singing")
        g_voice = self.settings.get('score_greeting_text_90',
                                    "What a nice voice!")
        g_excellent = self.settings.get('score_greeting_text_100',
                                        "Excellent Singer!")

        if score < 70:
            t, g = 1, g_low
        elif 70 <= score <= 79:
            t, g = 2, g_improve
        elif 80 <= score <= 84:
            t, g = 3, g_enough
        elif 85 <= score <= 89:
            t, g = 3, g_nice
        elif 90 <= score <= 99:
            t, g = 4, g_voice
        else:
            t, g = 5, g_excellent

        log_score(
            f"Score calculated: {score} — difficulty={diff}, trophies={t}")

        # 'score' = current animated display value (starts at 0, counts up)
        # 'target_score' = the final score (fixed, used by count-style animations)
        self.painter.score_data = {'score': 0, 'target_score': score,
                                   'trophies': t, 'greeting': g}
        log_score(f"Score: {score} | Trophies: {t} | Greeting: {g}")

        self.score_animation_timer = QTimer()
        self.score_animation_timer.setInterval(16)
        self.score_start_time = time.time()
        self.score_target = score
        self.score_animation_timer.timeout.connect(self.update_score_animation)
        self.score_animation_timer.start()

        has_sound = False
        if t > 0:
            base_path = self.settings.get('numbersound_path', '')
            if not base_path: base_path = PLF_DIR

            # Build candidate list same way play_intro() does: check the
            # configured numbersound_path first, then fall back to the
            # bundled PLF_DIR (assets/sounds) so score SFX still plays even
            # if the user's custom sound folder doesn't contain
            # score1..5.mid/.mp3.
            sfx_candidates = []
            if base_path:
                sfx_candidates.append(os.path.join(base_path, f"score{t}.mid"))
                sfx_candidates.append(os.path.join(base_path, f"score{t}.mp3"))
            # FIX: fallback is PLF_DIR (assets/sounds), not FONT_DIR
            # (assets/icons) — icons folder never contains score sounds.
            if PLF_DIR != base_path:
                sfx_candidates.append(os.path.join(PLF_DIR, f"score{t}.mid"))
                sfx_candidates.append(os.path.join(PLF_DIR, f"score{t}.mp3"))

            sfx_mid = next((p for p in sfx_candidates if p.lower().endswith(
                ('.mid', '.midi')) and os.path.exists(p)), None)
            sfx_mp3 = next((p for p in sfx_candidates if
                            p.lower().endswith('.mp3') and os.path.exists(p)),
                           None)

            score_pct = max(0, min(100, int(self.settings.get('score_volume', 100))))
            score_vol = int(round(self.current_master_vol * (score_pct / 100.0)))

            if sfx_mid:
                output_name = self.settings.get('midi_device', 'Default')
                log_scoresound(
                    f"Playing score sound (MIDI): {sfx_mid} via {output_name}")
                # Use dedicated MidiSFXPlayer — does NOT clobber self.player_thread
                # gs_reset_after=True: once the fanfare ends (or is cut short),
                # the GS is reset automatically so the synth is clean again.
                self.midi_sfx.play(
                    sfx_mid,
                    output_name=output_name,
                    volume=score_vol,
                    on_finished=self.finish_scoring,
                    gs_reset_after=True,
                )
                has_sound = True
            elif sfx_mp3:
                log_scoresound(f"Playing score sound (MP3): {sfx_mp3}")
                try:
                    self.sfx_player.player.mediaStatusChanged.disconnect()
                except:
                    pass
                self.sfx_player.player.mediaStatusChanged.connect(
                    self.on_score_sound_finished)
                self.sfx_player.setVolume(score_vol)
                if hasattr(self.sfx_player, 'set_channel_mode'):
                    self.sfx_player.set_channel_mode("STEREO")
                self.sfx_player.play(sfx_mp3)
                has_sound = True
            else:
                log_scoresound(
                    f"No score{t} sound file found in '{base_path}' or fallback '{PLF_DIR}' — silent 5s timeout will be used.")

        # ✅ FIX: Fallback — no sound file, still advance after animation completes
        if not has_sound:
            QTimer.singleShot(5000, self.finish_scoring)

    def on_score_sound_finished(self, status):
        if status == QMediaPlayer.EndOfMedia:
            if hasattr(self,
                       'score_animation_timer') and self.score_animation_timer.isActive():
                self.score_animation_timer.stop()
                self.painter.score_data['score'] = self.score_target
                self.painter.update()
            QTimer.singleShot(500, self.finish_scoring)
            try:
                self.sfx_player.player.mediaStatusChanged.disconnect()
            except:
                pass

    def update_score_animation(self):
        elapsed = time.time() - self.score_start_time
        duration = 2.0
        if elapsed < duration:
            self.painter.score_data['score'] = (
                                                       elapsed / duration) * self.score_target
        else:
            self.painter.score_data['score'] = self.score_target
            self.score_animation_timer.stop()
        # Do NOT call painter.update() here — the 60 fps timer already drives repaints
        # when ui_state == 'SCORING'.  Only schedule one if the main timer is stopped.
        if not self.timer.isActive():
            self.painter.update()

    def finish_scoring(self):
        if getattr(self.painter, '_mega_score_timer', None):
            self.painter._mega_score_timer.stop()
        final_score = self.painter.score_data.get('score', 0)
        song = self.find_song_by_code(self.current_song_code_playing)
        title = song.get('name', 'Unknown') if song else "Unknown"
        # Strip leading zeros so the stored code matches filenames (e.g. 8527, not 008527)
        raw_code = str(
            int(self.current_song_code_playing)) if self.current_song_code_playing.isdigit() else self.current_song_code_playing
        new_entry = {'score': int(final_score), 'code': raw_code,
                     'title': title}
        self.rankings.append(new_entry)
        self.rankings.sort(key=lambda x: x['score'], reverse=True)
        self.rankings = self.rankings[:10]
        self.save_rankings()
        log_ranking(
            f"New entry: {title} — Score: {int(final_score)} | Top {len(self.rankings)} saved")

        # --- REMOTE UPGRADE: Send Score to Remote App ---
        self._remote_send_score(int(final_score))

        show_ranking = self.settings.get('show_ranking_screen', True)
        if show_ranking:
            self.painter.ranking_list = self.rankings
            self.painter.ui_state = 'RANKING'
            self.painter.update()
            self.log_to_status("Ranking Display... Press Next to skip.")
            log_ranking("Ranking screen displayed.")
            self.ranking_timer.start(6000)
        else:
            self.play_btn.setEnabled(True)
            self.next_btn.setEnabled(True)
            # FIX: Reset ui_state so on_stop() doesn't bail out on the SCORING guard
            self.painter.ui_state = 'IDLE'
            self.on_next_song()

    def _is_song_playing(self):
        """Returns True if a song is currently active (MIDI thread or mp3 player running)."""
        if self.player_thread and self.player_thread.is_alive():
            return True
        if self.mp3_player and self.mp3_player.is_playing():
            return True
        return False

    def toggle_ranking_screen(self):
        """
        Ctrl+O — Manually show or hide the Ranking screen.
        • If the ranking screen is currently visible, dismiss it and restore
          the previous ui_state (without advancing to the next song).
        • Otherwise, show the ranking table immediately using the current
          rankings list — but only if no song is currently playing.
        """
        if self.painter.ui_state == 'RANKING':
            # Dismiss: stop any auto-dismiss timer and restore state
            self.ranking_timer.stop()
            # Return to PLAYING if a song is active, otherwise IDLE
            if self._is_song_playing():
                self.painter.ui_state = 'PLAYING'
            else:
                self.painter.ui_state = 'IDLE'
            self.painter.update()
            self.log_to_status("Ranking dismissed.")
        else:
            # Block opening the Ranking screen while a song is playing.
            if self._is_song_playing():
                self.log_to_status(
                    "Can't open Ranking screen while a song is playing.")
                return
            # Show: load rankings and display without starting the auto-dismiss timer
            self.load_rankings()
            self.painter.ranking_list = self.rankings
            self.painter.ui_state = 'RANKING'
            self.painter.update()
            self.log_to_status("Ranking screen — press Ctrl+O again to close.")

    def on_ranking_finished(self):
        self.ranking_timer.stop()
        self.play_btn.setEnabled(True)
        self.next_btn.setEnabled(True)
        # FIX: Reset ui_state so on_stop() doesn't bail out on the RANKING guard
        self.painter.ui_state = 'IDLE'
        self.on_next_song()

    def _on_clear_ranking(self):
        """Clears all rankings, saves the empty list, and exits the ranking screen."""
        self.ranking_timer.stop()
        self.rankings = []
        # Overwrite the JSON with an empty list
        path = self._get_ranking_path()
        try:
            import os, json as _json
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                _json.dump([], f, indent=2)
        except Exception as e:
            print(f"[Ranking] Error clearing rankings file: {e}")
        self.painter.ranking_list = []
        self.painter.ui_state = 'IDLE'  # FIX: Clear RANKING guard before transitioning
        self.painter.update()
        # Return to normal flow
        self.on_next_song()

# ---------------------------------------------------------
