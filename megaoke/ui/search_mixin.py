"""Search overlay, mouse navigation, and touch-popup mixin for KaraokeApp."""

from PyQt5.QtCore import QTimer, Qt

from megaoke.db.workers import SearchWorker


class SearchOverlayMixin:
    """Encapsulates search worker lifecycle, search input/pills, and mouse overlays."""

    def initialize_search_engine(self):
        # --- UPDATED: Grouping Logic ---
        self.search_country_list = []

        # 1. Define your groups and keywords
        groups = {
            "MAIN": [],
            "MEDIA": [],
            "CHINESE": [],
            "KOREAN": [],
            "JAPANESE": [],
            "LATIN": [],
            "VIETNAMESE": [],
            "INTERNATIONAL": []
        }

        def matches(name, keywords):
            n = name.upper()
            return any(k in n for k in keywords)

        # 2. Sort IDs into groups based on Language Name
        if self.language_map:
            for lid, name in self.language_map.items():
                if matches(name, ["TAGALOG", "FILIPINO", "PHILIPPINE", "ENGLISH", "POP", "OPM", "GOSPEL", "REGIONAL", "MANILA", "NEW SONG"]):
                    groups["MAIN"].append(lid)
                elif matches(name, ["MP3", "MTV", "USER MIDI", "MIDI"]):
                    groups["MEDIA"].append(lid)
                elif matches(name, ["CHINESE", "CHINA U", "CHINA G", "CHINA", "TAIWAN U", "TAIWAN B", "TAIWAN", "HONGKONG", "MANDARIN", "CANTONESE", "MINNAN"]):
                    groups["CHINESE"].append(lid)
                elif matches(name, ["KOREA", "KOREAN", "KOREAN E", "KOREAN U"]):
                    groups["KOREAN"].append(lid)
                elif matches(name, ["JAPAN", "JAPAN U", "JAPAN S", "JAPANESE"]):
                    groups["JAPANESE"].append(lid)
                elif matches(name, ["SPANISH", "PORTUGUES", "ESPANOL", "ESPANA", "PORTUGUESE", "ITALIANO", "ITALY"]):
                    groups["LATIN"].append(lid)
                elif matches(name, ["VIETNAM", "VIETNAM U", "VIETNAM V", "VIETNAM C", "REMIX", "CA SI", "VIETNAMESE", "CALIFORNIA", "HOTDOG", "ARIRANG"]):
                    groups["VIETNAMESE"].append(lid)
                elif matches(name, ["RUSSIA", "INDONESIA", "INDIA", "THAI", "UZBEK", "MALAYSIA", "FRENCH", "ARAB", "AFRICA", "AUSTRALIAN"]):
                    groups["INTERNATIONAL"].append(lid)

        # 3. Build the final list: (List_of_IDs, Display_Name)
        # Always add "ALL" first (IDs = None)
        self.search_country_list.append((None, "ALL"))

        # Add groups in your specific order if they have content
        order = ["MAIN", "MEDIA", "CHINESE", "KOREAN", "JAPANESE", "LATIN", "VIETNAMESE", "INTERNATIONAL"]
        for key in order:
            if groups[key]:
                self.search_country_list.append((groups[key], key))

        # --- Build precomputed search index ---
        # .upper() is called ONCE per song here at database-load time.
        # The SearchWorker hot loop then does zero .upper() calls per keystroke,
        # making search latency flat regardless of database size.
        # Tuple layout: (s_code, title_upper, artist_upper, lang_id,
        #                code, name, artist, song_type)
        self.search_index = []
        for s_ in self.song_database:
            name_ = s_.get('name') or ''
            art_  = s_.get('artistName') or ''
            t_n = _norm_search_text(name_)
            a_n = _norm_search_text(art_)
            t_c = _compact_search_text(name_)
            a_c = _compact_search_text(art_)
            t_w = " " + t_n
            a_w = " " + a_n
            t_cw = t_w if t_c == t_n else (" " + t_c)
            a_cw = a_w if a_c == a_n else (" " + a_c)
            t_i = "".join(w[0] for w in t_n.split())
            a_i = "".join(w[0] for w in a_n.split())
            t_ci = t_i if t_c == t_n else "".join(w[0] for w in t_c.split())
            a_ci = a_i if a_c == a_n else "".join(w[0] for w in a_c.split())
            self.search_index.append((
                str(s_.get('code', '')),
                name_.upper(),
                art_.upper(),
                s_.get('lang_id'),
                s_.get('code'),
                s_.get('name'),
                s_.get('artistName'),
                s_.get('type', 'midi'),
                t_w,                                         # title_words (space-padded)
                a_w,                                         # artist_words
                t_i,                                         # title initials
                a_i,                                         # artist initials
                t_cw,                                        # title_compact (space-padded)
                a_cw,                                        # artist_compact
                t_ci,                                        # title compact initials
                a_ci,                                        # artist compact initials
                t_c.replace(" ", ""),                        # title_spaceless
                a_c.replace(" ", ""),                        # artist_spaceless
            ))

        # Keep the projector-remote search worker's index in sync too
        if self.projector_search_worker:
            self.projector_search_worker.update_database(self.search_index)

        # If worker exists, just swap the index (no restart needed)
        if self.search_worker:
            self.search_worker.update_database(self.search_index)
            if self.search_active:
                self.update_search_results()
            return

        if not self.song_database: return
        self.search_worker = SearchWorker(self.search_index)
        self.search_worker.results_ready.connect(self.on_search_results_ready)
        self.search_worker.start()

    def get_projector_search_worker(self):
        """Dedicated SearchWorker (same class + same index as F1) for the
        Projector Remote's side search panel. Separate instance so its results
        never touch the F1 on-screen search state. Created lazily."""
        if self.projector_search_worker is None:
            index = getattr(self, 'search_index', None)
            if not index:
                return None
            self.projector_search_worker = SearchWorker(index)
            self.projector_search_worker.start()
        return self.projector_search_worker

    def on_search_results_ready(self, results, count):
        self.search_filtered_results = results
        # count == -1 means the worker stopped early because it already
        # collected more matches (MAX_COLLECTED) than anyone would scroll
        # through — the true total wasn't computed to avoid scanning the
        # whole database. Remember that so sync_search_ui can show "N+".
        self.search_results_truncated = (count == -1)
        if self.search_selection_index >= len(results):
            self.search_selection_index = 0
        self.sync_search_ui()

    def _mouse_open_search(self):
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.dismiss("queue", animated=False, restore_focus=False)
            if self.setup_screen.is_visible():
                self.overlay_manager.dismiss("setup", animated=False, restore_focus=False)
                self._setup_navigation_pending = True
        else:
            self.mouse_controls.panel.hide()
            if self.setup_screen.is_visible():
                self.setup_screen.hide()
                self._setup_navigation_pending = True
        self.toggle_search()
        self.setFocus()

    def _mouse_open_settings(self):
        if self.setup_screen.is_visible():
            self.setup_screen._do_exit()
            if hasattr(self, 'overlay_manager'):
                self.overlay_manager.unregister("setup")
                self.overlay_manager.restore_main_focus()
            return
        if self._fkeys_locked() or self._on_voucher_screen():
            if not self._ask_setup_password():
                return
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.dismiss("queue", animated=False, restore_focus=False)
            if self.search_active:
                self.overlay_manager.dismiss("search", animated=False, restore_focus=False)
        else:
            self.mouse_controls.panel.hide()
            if self.search_active:
                self.toggle_search()
        # Moving between panels keeps the draft; switching never applies it.
        if not getattr(self, '_setup_navigation_pending', False):
            self.setup_screen.load_settings(self.settings)
        self._setup_navigation_pending = False
        self.setup_screen.set_opacity(0.0)
        self.setup_screen.show()
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.notify_opened("setup", animated=True)
        self.setFocus()

    def _mouse_open_queue(self):
        if hasattr(self, 'overlay_manager'):
            if self.setup_screen.is_visible():
                self.overlay_manager.dismiss("setup", animated=False, restore_focus=False)
                self._setup_navigation_pending = True
            if self.search_active:
                self.overlay_manager.dismiss("search", animated=False, restore_focus=False)
        else:
            if self.setup_screen.is_visible():
                self.setup_screen.hide()
                self._setup_navigation_pending = True
            if self.search_active:
                self.toggle_search()

    def _refresh_mouse_playback(self):
        self.mouse_controls.set_playback(
            bool(self.current_song_code_playing), self.is_paused,
            self.play_btn.isEnabled() and self.next_btn.isEnabled(),
            skip_allowed=not self._manual_skip_blocked(),
            has_queue=not self.song_queue.is_empty())

    def _manual_skip_blocked(self):
        """Let the last ten seconds and natural queue handoff finish once."""
        if not getattr(self, 'current_song_code_playing', ''):
            return False
        if getattr(self, 'song_is_ending', False) or getattr(self, '_advancing_next', False):
            return True
        duration = getattr(self, 'current_song_duration_ms', 0) or 0
        position = self.current_play_time_ms() if duration > 0 else 0
        audio = getattr(self, 'mp3_player', None)
        if audio is not None:
            media_duration = audio.media_player.duration()
            if media_duration > 0:
                duration, position = media_duration, self.current_play_time_ms()
        # A video's own timeline is authoritative; background video is unrelated.
        if getattr(self, 'video_thread', None) is not None:
            song = self.find_song_by_code(self.current_song_code_playing) or {}
            if song.get('type') == 'user_mtv':
                player = getattr(self.video_thread, 'player', None)
                if player is not None:
                    if hasattr(player, 'get_length'):
                        duration, position = player.get_length(), player.get_time()
                    elif hasattr(player, 'duration'):
                        duration, position = player.duration(), player.position()
        return bool(duration > 0 and duration-position <= 10000)

    def toggle_search(self):
        self.painter.overlay_renderer.hide_touch_popup()
        if self.search_active:
            self._close_search_immediate()
            if hasattr(self, 'overlay_manager'):
                self.overlay_manager.restore_main_focus()
        else:
            self.search_active = True
            # Dismiss new song screen immediately when search opens
            if self.painter.idle_mode == 'NEW_SONGS':
                self.painter.idle_mode = 'SELECT'
            self.idle_cycle_timer.stop()
            if self.painter.show_lyrics: self.search_mode = 'PLAYING_SMALL'
            else: self.search_mode = 'IDLE_LARGE'
            self.search_input_buffer = ""
            self.search_selection_index = 0
            self.update_search_results()
            self.sync_search_ui()
            if hasattr(self, 'overlay_manager'):
                self.overlay_manager.notify_opened("search", animated=True)
            return

        self.sync_search_ui()

    def update_search_results(self):
        if not self.search_worker: return

        query = self.search_input_buffer
        s_type = self.search_search_type

        # --- UPDATED: Extract List of IDs (or None) ---
        target_ids = None
        if 0 <= self.search_country_index < len(self.search_country_list):
            target_ids = self.search_country_list[self.search_country_index][0]

        # Pass the list (target_ids) to the worker
        self.search_worker.request_search(query, s_type, target_ids)

    def sync_search_ui(self):
        if 0 <= self.search_country_index < len(self.search_country_list):
            c_name = self.search_country_list[self.search_country_index][1]
        else: c_name = "ALL"

        g_name = "Full Song"

        if getattr(self, 'search_results_truncated', False):
            total_display = f"{len(self.search_filtered_results)}+"
        else:
            total_display = str(len(self.search_filtered_results))

        self.painter.set_search_state(
            self.search_active, self.search_mode,
            self.search_input_buffer, self.search_input_type,
            c_name, self.search_filtered_results,
            self.search_selection_index, total_display,
            self.search_search_type, g_name
        )

    def _on_search_row_selected(self, index):
        if 0 <= index < len(self.search_filtered_results):
            self.search_selection_index = index
            self.sync_search_ui()

    def handle_search_input(self, key, text):
        if key == Qt.Key_Escape:
            if self.painter.overlay_renderer.touch_popup_active:
                self.painter.overlay_renderer.hide_touch_popup()
            else:
                self.toggle_search()
            return
        if self.painter.overlay_renderer.touch_popup_active:
            self.painter.overlay_renderer.hide_touch_popup()
        if key == Qt.Key_F1:
            self.on_open_song_menu()
            return

        if key == Qt.Key_F7:
            self.search_input_type = 'abc' if self.search_input_type == '123' else '123'
            self.sync_search_ui()
            return

        if key == Qt.Key_F6:
            self.search_search_type = "ARTIST" if self.search_search_type == "TITLE" else "TITLE"
            self.update_search_results()
            self.sync_search_ui()
            return

        if key == Qt.Key_F5:
            if self.search_country_list:
                self.search_country_index = (self.search_country_index + 1) % len(self.search_country_list)
                self.update_search_results()
                self.sync_search_ui()
            return

        if key == Qt.Key_F8:
            if 0 <= self.search_selection_index < len(self.search_filtered_results):
                code = self.search_filtered_results[self.search_selection_index][0]
                if self._confirm_play_song(code):
                    self.toggle_search()
                    self.play_song_by_code(str(code))
                else:
                    self.log_to_status('Kept the current song.')
            return

        if key == Qt.Key_Return or key == Qt.Key_Enter:
            if 0 <= self.search_selection_index < len(self.search_filtered_results):
                code = self.search_filtered_results[self.search_selection_index][0]

                # Check if a song is currently playing
                if not self.current_song_code_playing:
                    # CASE A: No song playing -> PLAY Immediately
                    self.toggle_search() # Close overlay
                    self.play_song_by_code(str(code))
                else:
                    # CASE B: Song playing -> RESERVE and KEEP the keyword/results
                    # (user clears the search text manually when they want to)
                    self.reserve_song(str(code))
            return

        if key == Qt.Key_Up:
            self.search_selection_index = max(0, self.search_selection_index - 1)
            self.sync_search_ui()
            return
        elif key == Qt.Key_Down:
            if self.search_filtered_results:
                self.search_selection_index = min(len(self.search_filtered_results) - 1, self.search_selection_index + 1)
            self.sync_search_ui()
            return
        elif key == Qt.Key_PageUp:
            self.search_selection_index = max(0, self.search_selection_index - 10)
            self.sync_search_ui()
            return
        elif key == Qt.Key_PageDown:
            if self.search_filtered_results:
                self.search_selection_index = min(len(self.search_filtered_results) - 1, self.search_selection_index + 10)
            self.sync_search_ui()
            return

        processed = False

        if key == Qt.Key_Backspace:
            if self.search_input_buffer:
                self.search_input_buffer = self.search_input_buffer[:-1]
                self.update_search_results()
                processed = True

        elif key == Qt.Key_Space:
            self.search_input_buffer += " "
            self.update_search_results()
            processed = True

        elif text and len(text) == 1 and text.isprintable():
            if text.isdigit() and self.search_input_type == 'abc':
                digit = int(text)
                now = time.time()
                chars = self.t9_map.get(digit, str(digit))

                if digit == self.t9_last_key and (now - self.t9_last_time < 1.2):
                    self.t9_key_index = (self.t9_key_index + 1) % len(chars)
                    if self.search_input_buffer:
                        self.search_input_buffer = self.search_input_buffer[:-1] + chars[self.t9_key_index]
                else:
                    self.t9_key_index = 0
                    self.search_input_buffer += chars[0]

                self.t9_last_key = digit
                self.t9_last_time = now
                self.update_search_results()
                processed = True

            else:
                if text.isdigit() and self.search_input_type == '123':
                    self.search_input_buffer += text
                    self.update_search_results()
                    processed = True
                elif not text.isdigit():
                    self.search_input_buffer += text.upper()
                    self.update_search_results()
                    processed = True

        if processed:
            self.sync_search_ui()

    def toggle_playback_mode(self):
        """Cycles through playback modes: Off -> Repeat One -> Repeat All -> Shuffle."""
        self.playback_mode_index = (self.playback_mode_index + 1) % len(
            self.playback_modes)
        mode_name = self.playback_modes[self.playback_mode_index]

        if hasattr(self, 'painter'):
            self.painter.trigger_overlay("MODE", mode_name, 0, 0)

        if mode_name == "SHUFFLE" and len(self.song_queue) > 1:
            self.song_queue.shuffle()
            self._persist_queue()
            self.update_queue_ui()
            self.log_to_status("Queue Shuffled.")
        else:
            self.log_to_status(f"Playback Mode: {mode_name}")

    def _on_touch_song_action(self, action: str, code: str):
        """Slot for painter.song_action_requested — dispatches touch popup actions."""
        if action == "RES":
            self.reserve_song(code)
        elif action == "PLAY":
            if self._confirm_play_song(code):
                if self.search_active:
                    self.toggle_search()
                self.play_song_by_code(code)
            else:
                self.log_to_status('Kept the current song.')
        elif action == "FIRST":
            self.reserve_song_first(code)
        elif action == "PILL_CYCLE":
            # `code` is actually the pill key: 'genre', 'search_type', 'sub_genre'
            self._cycle_search_pill(code)
        elif action == "EXIT_SEARCH":
            # Just close the search overlay — do NOT call on_open_song_menu()
            # here, since that also launches the Song Menu dialog on top.
            # The "Exit" hint only ever meant "close this search screen".
            if self.search_active:
                self.toggle_search()

    def _cycle_search_pill(self, pill_key: str):
        """Cycles the search filter pill identified by pill_key."""
        if pill_key == 'search_type':
            # Toggle TITLE / ARTIST / ALL
            opts = ["TITLE", "ARTIST"]
            cur = self.painter.search_data.get('search_type', 'TITLE')
            nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0]
            self.painter.search_data['search_type'] = nxt
            self.search_search_type = nxt
            self.update_search_results()

        elif pill_key == 'sub_genre':
            # Cycle through available sub-genres
            opts = self.search_genre_options if self.search_genre_options else [
                "Full Song"]
            cur = self.painter.search_data.get('sub_genre', 'Full Song')
            nxt = opts[(opts.index(cur) + 1) % len(opts)] if cur in opts else opts[0]
            self.painter.search_data['sub_genre'] = nxt
            self.update_search_results()

        elif pill_key == 'genre':
            # Cycle through language/country categories
            cur_idx = self.search_country_index
            opts = self.search_country_list
            if not opts:
                return
            new_idx = (cur_idx + 1) % len(opts)
            self.search_country_index = new_idx
            # opts entries are (list_of_ids, display_name) tuples
            entry = opts[new_idx]
            genre_label = entry[1] if isinstance(entry, (tuple, list)) and len(
                entry) > 1 else str(entry)
            self.painter.search_data['genre'] = genre_label
            self.update_search_results()

        self.painter.update()

    def reserve_song_first(self, code_str: str):
        if hasattr(self, '_reserve_song_impl'):
            self._reserve_song_impl(code_str, priority=True)
        else:
            from megaoke.app import KaraokeApp
            KaraokeApp._reserve_song_impl(self, code_str, priority=True)

