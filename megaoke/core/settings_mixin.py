"""Configuration persistence and live settings application mixin for KaraokeApp."""

import copy
import json
import os
import threading

from PyQt5.QtCore import QTimer, Qt
from PyQt5.QtGui import QColor, QFont
from PyQt5.QtWidgets import QDialog

from megaoke.core import settings_store
from megaoke.core.config import (
    APP_ROOT,
    IDX_DIR,
    PLF_DIR,
    RESOLUTION_PRESETS,
    filter_adult_bg_folders,
    get_default_ui_font_family,
)
from megaoke.core.paths import asset_path
from megaoke.media.capabilities import video_available
from megaoke.services.diagnostics import log_midi_device, log_settings
from megaoke.ui import scoring as _scoring_module
from megaoke.ui.dialogs import SettingsDialog


class SettingsMixin:
    """Encapsulates config load/save, SettingsDialog orchestration, and apply_settings."""

    def config_path(self) -> str:
        """Where settings were last read from / written to."""
        if self._settings_file:
            return self._settings_file
        return settings_store.candidate_paths()[0]

    def _bgv_search_roots(self) -> list:
        """Folders to look in when a saved background-video folder has moved."""
        roots = []
        idx_folder = self.settings.get('idx_folder_path', '')
        if idx_folder:
            parent = os.path.dirname(os.path.normpath(idx_folder))
            roots.extend([parent, os.path.dirname(parent)])
        from megaoke.core.paths import app_root

        roots.append(app_root())
        return [root for root in roots if root]

    def _repair_bgv_folders(self):
        """Re-point background-video folders the operator has moved.

        A stale list reads as "the MV won't load": every entry is a path that no
        longer exists, so the BGV playlist comes out empty.
        """
        from megaoke.media.bgv_folders import repair

        folders = self.settings.get('background_video_folders') or []
        if not folders:
            return

        repaired, changed, unresolved = repair(folders, self._bgv_search_roots())
        if not changed and not unresolved:
            return

        self.settings['background_video_folders'] = repaired
        if changed:
            detail = ", ".join(
                f"{os.path.basename(old)} -> {new}" for old, new in changed.items())
            self.log_to_status(f"Background video folders moved: {detail}")
            self.save_config()
        if unresolved:
            names = ", ".join(os.path.basename(path) for path in unresolved)
            self.log_to_status(f"Background video folders not found: {names}")

    def load_config(self) -> dict:
        defaults = {
            'h_align_mode': 'Center', 'v_align': 'Bottom', 'line_gap': 30,
            'lyric_margin_left': 60, 'lyric_margin_right': 60,
            'lyric_vertical_offset': -12,
            'base_color': "#ffffff", 'highlight_color': "#0000ff",
            'background_color': "#000000",
            'speaker_m_color': "#0000ff", 'speaker_w_color': "#ff0000",
            'speaker_c_color': "#00ff00",
            'outline_enabled': True, 'outline_thickness': 4,
            'outline_base_color': "#000000",
            'romanization_font_size_percent': 50, 'romanization_enabled': False,
            'romanization_position': 'Top', 'ruby_enabled': False,
            'outline_highlight_color': "#ffffff", 'font_size': 70, 'font_style': 'Bold',
            'lyric_display_mode': 'Default',
            'glow_enabled': False, 'glow_main_enabled': True, 'main_glow_color': "#ffffff",
            'glow_speaker_enabled': True, 'glow_strength': 4,
            'font_smoothing': True,
            'lyric_shadow_enabled': False, 'lyric_shadow_color': '#96000000',
            'lyric_shadow_radius': 8,
            'countdown_size_percent': 80, 'countdown_image_size_px': 65,
            'countdown_type': 'Sprites (Individual Images)',
            'countdown_individual_step_ms': 500, 'countdown_stacked_step_ms': 500,
            'countdown_4lines_placement': 'Default',
            'countdown_sprite_4': asset_path('signal', 'signal_11.png'),
            'countdown_sprite_3': asset_path('signal', 'signal_12.png'),
            'countdown_sprite_2': asset_path('signal', 'signal_13.png'),
            'countdown_sprite_1': asset_path('signal', 'signal_14.png'),
            'countdown_sprite_go': asset_path('signal', 'signal_15.png'), 'countdown_stacked_spacing': 10,
            'midi_device': 'Soundfont (BASSMIDI) Port 0',
            'midi_device_2': 'Soundfont (BASSMIDI) Port 1',
            'dual_midi_port': True,
            'bg_type': 'Background Image',
            'background_images': [
                "C:/Program Files/Megaoke/assets/bg1.jpg",
                "C:/Program Files/Megaoke/assets/bg2.jpg",
                "C:/Program Files/Megaoke/assets/bg3.jpg"
            ],
            'bg_slideshow': True, 'bg_slideshow_interval': 15,
            'background_videos': [], 'bg_video_random': True,
            'enable_sexy_bgv': False,
            # F7 BGV Toggle Exclusion (Settings > Display > Background):
            # controls which non-folder modes pressing F7 is allowed to
            # cycle into. All default to True (included) so existing
            # behavior is unchanged unless the user opts out.
            'bgv_f7_include_camera': False,
            'bgv_f7_include_solid_color': False,
            'bgv_f7_include_image': True,
            'camera_device_index': 0,
            'camera_resolution': 'Native',
            'idle_text_font_size': 72, 'idle_code_font_size': 72,
            'idle_title_font_size': 60,
            'queue_font_size': 24, 'idle_text_color': "#ffffff",
            'idle_code_color': "#ffffff",
            'idle_title_color': "#ffffff", 'queue_text_color': "#ffff00",
            'idle_glow_color': "#ffffff",
            'idle_greeting_1': '', 'idle_greeting_2': '', 'idle_greeting_interval_sec': 5,
            'idle_greeting_1_color': '#ffffff', 'idle_greeting_2_color': '#ffffff',
            'queue_random_colors': False, 'current_title_color': "#ffa500",
            'hide_status_bar': True, 'playback_input_color': "#ffffff",
            'show_playback_info': False,
            'metadata_title_color': "#ffffff", 'metadata_title_size': 79,
            'metadata_title_align': 'Center', 'metadata_title_glow': True,
            'metadata_title_glow_strength': 4,
            'metadata_title_outline_color': "#FFFFFF",
            'metadata_title_outline_thickness': 4,
            'metadata_title_random_colors': True,
            'metadata_singer_color': "#ffffff", 'metadata_singer_size': 32,
            'metadata_singer_align': 'Bottom Center', 'metadata_singer_glow': False,
            'metadata_singer_glow_strength': 4,
            'metadata_singer_outline_color': "#000000",
            'metadata_singer_outline_thickness': 4,
            'show_metadata_info': False, 'metadata_info_color': "#ffffff",
            'metadata_info_size': 32, 'metadata_info_align': 'Bottom Center',
            'metadata_info_glow': False, 'metadata_info_glow_strength': 4,
            'metadata_info_outline_color': "#000000", 'metadata_info_outline_thickness': 4,
            'metadata_bg_path': '',
            'key_reserve': 'Enter',
            'key_playback_mode': 'R', 'key_transpose_up': 'I', 'key_transpose_down': 'K',
            'key_melody': 'F2', 'key_voucher': 'Ctrl+V', 'key_ticket_next': 'Ctrl+T', 'key_hide_buttons': 'F4', 'key_cancel': 'C',
            'key_left': 'Left', 'key_right': 'Right', 'key_open_menu': 'Ctrl+F',
            'key_add_midi': 'F10',
            'key_song_menu': 'F12', 'key_volume_up': '=', 'key_volume_down': '-',
            'key_tempo_up': ']', 'key_tempo_down': '[',
            'key_bgv_cycle': 'F7', 'key_smart_link': 'Ctrl+I',
            'idx_folder_path': (
                os.path.join(APP_ROOT, 'Platinum 6.2026')
                if os.path.isdir(os.path.join(APP_ROOT, 'Platinum 6.2026'))
                else 'C:/songfilepack'
            ),
            'numbersound_path': PLF_DIR,
            'midi_transpose': 0, 'midi_mute_states': [False] * 16,
            'midi_lock_states': [False] * 9 + [True] + [False] * 6,
            'melody_channel': 0, 'melody_level': 5,
            'song_menu_font_string': "Arial,14,-1,5,50,0,0,0,0,0",
            'startup_behavior': 'Maximized',
            'startup_sound_enabled': True,
            'intro_volume': 100,
            'score_volume': 100,
            'key_queue': 'Tab',
            'key_next': 'N',
            'key_first_res': 'Shift+Return',
            'song_outline_color': '#000000', 'song_code_outline_color': '#000000',
            'song_title_outline_color': '#000000', 'queue_list_outline_color': '#000000',
            'current_title_outline_color': '#000000',
            'current_playback_outline_color': '#000000', 'queue_display_limit': 8,
            'overlay_auto_dismiss_sec': 10,
            'idle_glow_enabled': False, 'show_reservation_queue': True,
            'bg_display_mode': 'Fill', 'bg_video_continuous_play': True,
            'idle_select_style': 'Default',
            'idle_select_song_font_family': get_default_ui_font_family(),
            'idle_song_code_font_family': get_default_ui_font_family(),
            'idle_current_title_font_family': get_default_ui_font_family(),
            'idle_queue_list_font_family': get_default_ui_font_family(),
            'idle_current_playback_font_family': get_default_ui_font_family(),
            'font_family': get_default_ui_font_family(),
            'minimal_greeting_layout': 'Image Bottom, Text Center',
            'queue_outline_thickness': 2, 'interlude_hiding_enabled': False,
            'lyric_lookahead': 8000,
            'interlude_type': 'Text', 'interlude_text': 'Instrumental',
            'interlude_image_path': '',
            'interlude_font_size': 60, 'interlude_color': '#ffffff',
            'interlude_outline_color': '#000000', 'interlude_glow_enabled': False,
            'interlude_glow_color': '#ffffff',
            'random_highlight_enabled': False,
            'random_base_enabled': False,
            'random_outline_darker': False,
            'score_mode': 'No MIC for random scoring', 'score_difficulty': 'Normal',
            'show_ranking_screen': True,
            'score_container_size': 100,
            'score_num_font_family': 'Arial', 'score_num_size': 72,
            'score_num_color': '#ffffff', 'score_num_glow_enabled': True,
            'score_num_glow_color': '#ffffff', 'score_num_glow_strength': 6,
            'score_num_outline_color': '#000000', 'score_num_outline_thickness': 4,
            'score_bg_mode': 'Default', 'score_bg_image_path': '',
            'score_greeting_text_50': 'Try again next time',
            'score_greeting_text_75': 'Improve your singing',
            'score_greeting_text_80': 'You are a Good Singer',
            'score_greeting_text_85': 'Nice singing',
            'score_greeting_text_90': 'What a nice voice!',
            'score_greeting_text_100': 'Excellent Singer!',
            'score_greeting_font_family': 'Arial', 'score_greeting_size': 36,
            'score_greeting_color': '#ffffff', 'score_greeting_outline_color': '#0000ff',
            'score_greeting_glow_enabled': False, 'score_greeting_glow_color': '#ffffff',
            'score_trophy_mode': 'Stars', 'score_trophy_color': '#ffd700',
            'score_trophy_size': 99,
            'score_trophy_align': 'Bottom of Score',
            'video_resolution': '480p', 'aspect_ratio': '16:9', 'master_volume': 100,
            'hide_top_buttons': False, 'overlay_scale_percent': 100,
            'multiplex_mode': 'STEREO', 'show_mini_timer': False, 'always_on_top': False,
            'show_smart_link': True, 'enable_remote_server': False, 'chorus_mode': False,
            'chorus_mp3_level': 10, 'show_new_songs_screen': False, 'user_content_path': '',
            'coin_mode_enabled': False,
        }
        data, path = settings_store.read_settings()
        self._settings_file = path
        if data:
            merged = defaults.copy()
            merged.update(data)
            return merged
        return defaults

    def save_config(self):
        self.settings['midi_transpose'] = self.current_transpose
        self.settings['master_volume'] = self.current_master_vol
        self.settings['melody_level'] = self.current_melody_level
        self.settings['multiplex_mode'] = self.multiplex_mode
        self.settings['show_mini_timer'] = self.show_mini_timer
        self.settings['chorus_mp3_level'] = self.chorus_mp3_level

        cfg = dict(self.settings)

        def to_hex(v):
            return v.name() if isinstance(v, QColor) else v

        for k in list(cfg.keys()): cfg[k] = to_hex(cfg[k])

        saved_path, error = settings_store.write_settings(cfg)
        if saved_path is None:
            # Never fail silently: a read-only profile used to swallow the error,
            # so a picked database folder looked like it had not been remembered.
            safe_print(f"[Settings] could not save settings: {error}")
            self.log_to_status(
                "WARNING: settings could not be saved (profile folder is read-only).")
            return False

        self._settings_file = saved_path
        primary = settings_store.candidate_paths()[0]
        if os.path.normcase(saved_path) != os.path.normcase(primary) \
                and not self._settings_fallback_logged:
            self._settings_fallback_logged = True
            safe_print(f"[Settings] profile is read-only; saving to {saved_path}")
            self.log_to_status(
                f"Settings are being saved to {saved_path} (profile folder is read-only).")
        return True


    def on_open_settings(self):
        old_midi_device = self.settings.get('midi_device', 'Default')
        old_remote_state = self.settings.get('enable_remote_server', False)

        self.settings['midi_transpose'] = self.current_transpose
        dialog = SettingsDialog(self, self.settings)
        self._active_settings_dialog = dialog
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.register(
                "settings_dialog",
                is_open=lambda d=dialog: bool(d is not None and d.isVisible()),
                close_fn=lambda d=dialog: d.reject(),
                widget=dialog,
                auto_dismiss=True,
                close_on_transition=True,
                click_outside_dismiss=True,
            )
            self.overlay_manager.notify_opened("settings_dialog", animated=True)

        accepted = (dialog.exec_() == QDialog.Accepted)
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.unregister("settings_dialog")
            self.overlay_manager.restore_main_focus()
        self._active_settings_dialog = None
        if accepted:
            new_settings = dialog.get_settings()
            for k, v in new_settings.items(): self.settings[k] = v

            self.current_transpose = int(self.settings.get('midi_transpose', 0))
            self.update_transpose_display()

            ns_path = self.settings.get('numbersound_path', '')
            self.sound_bank.release()
            from megaoke.app import SoundBank
            self.sound_bank = SoundBank(ns_path)
            self.apply_settings()
            self.save_config()
            self.refresh_coin_mode_ui()
            self.try_auto_load_idx_folder()
            self.load_rankings()
            self.load_new_songs()
            self.scan_user_content()
            new_remote_state = self.settings.get('enable_remote_server', False)

            if old_remote_state != new_remote_state:
                if new_remote_state:
                    self.init_remote_server()
                else:
                    self.stop_remote_server()

            new_midi_device = self.settings.get('midi_device', 'Default')

            if old_midi_device != new_midi_device:
                if self.player_thread and self.player_thread.is_alive():
                    self.log_to_status(f"Switching MIDI Output to: {new_midi_device}...")
                    log_midi_device(
                        f"Device changed: '{old_midi_device}' → '{new_midi_device}' (live switch)")
                    threading.Thread(target=self.player_thread.switch_output_port,
                                     args=(new_midi_device,), daemon=True).start()

    BACKGROUND_SETTING_KEYS = (
        'bg_type', 'background_images', 'bg_slideshow', 'bg_slideshow_interval',
        'bg_display_mode', 'background_videos', 'bg_video_random',
        'background_video_folders', 'bg_video_continuous_play', 'video_resolution',
        'aspect_ratio', 'camera_device_index', 'camera_resolution',
        'enable_sexy_bgv', 'bgv_auto_switch_done', 'background_color',
    )

    def _apply_background_settings(self):
        import copy
        state = {k: copy.deepcopy(self.settings.get(k)) for k in self.BACKGROUND_SETTING_KEYS}
        if state == getattr(self, '_background_settings_snapshot', None):
            return
        # If BGV folders are configured but "Background Type" is still the inert
        # default, turn video on once and record it (see capabilities docstring).
        from megaoke.media.capabilities import should_auto_enable_video

        if should_auto_enable_video(
                self.settings.get('bg_type', 'Solid Color'),
                self.settings.get('background_video_folders'),
                self.settings.get('bgv_auto_switch_done', False),
                video_available()):
            self.settings['bg_type'] = 'Background Video (Mixed)'
            self.settings['bgv_auto_switch_done'] = True
            self.save_config()
            self.log_to_status(
                "Background Type was 'Solid Color'; switched to 'Background Video (Mixed)' "
                "because video folders are configured.")

        self.painter.bg_type = self.settings.get('bg_type', 'Solid Color')
        if self.painter.bg_type in ("Background Video (Mixed)",
                                    "Background Video (By Folders)") and not video_available():
            self.painter.bg_type = "Solid Color"
            # No decoder: keep the fallback black (a light background reads as
            # "the app is broken / white screen" on a TV).
            self.painter.background_color = QColor("#000000")
        if self.painter.bg_type == "Camera" and not HAVE_CV2:
            self.painter.bg_type = "Solid Color"
            self.painter.background_color = QColor("#000000")

        raw_bg_paths = self.settings.get('background_images', []) or []
        _img_exts = ('.png', '.jpg', '.jpeg', '.bmp', '.webp', '.gif')
        bg_paths = []
        for p in raw_bg_paths:
            if p and os.path.isdir(p):
                for img in self._scan_media_files_recursive(p, _img_exts):
                    if img not in bg_paths:
                        bg_paths.append(img)
            elif p and p not in bg_paths:
                bg_paths.append(p)
        bg_slideshow = bool(self.settings.get('bg_slideshow', False))
        bg_interval = int(self.settings.get('bg_slideshow_interval', 5))
        bg_display_mode = self.settings.get('bg_display_mode', 'Fill')
        self.painter.set_background_images(bg_paths, bg_slideshow, bg_interval,
                                           bg_display_mode)

        bg_video_paths = self.settings.get('background_videos', []) or []
        bg_video_random = bool(self.settings.get('bg_video_random', True))
        bg_video_folders = self.settings.get('background_video_folders', []) or []
        # Safety filter: hide folders whose names indicate adult/explicit
        # content (sexy, adult, macho, porn, bold) unless the user has
        # explicitly enabled "Sexy Background Video" in Settings.
        bg_video_folders = filter_adult_bg_folders(bg_video_folders, self.settings)
        self.painter.bg_video_folders = bg_video_folders
        if not hasattr(self.painter, 'bg_video_current_folder_index'):
            self.painter.bg_video_current_folder_index = 0

        # AUTO (Mixed) mode: merge individually-added files + all files from every
        # configured folder into one flat pool so random pick works across all clips.
        _video_exts = ('.mp4', '.mkv', '.avi', '.mov', '.mpg', '.vob', '.webm', '.plf',
                       '.mpeg')
        combined_paths = list(bg_video_paths)
        for folder in bg_video_folders:
            for full in self._scan_media_files_recursive(folder, _video_exts):
                if full not in combined_paths:
                    combined_paths.append(full)
        self.painter.set_background_videos(combined_paths, bg_video_random, bg_display_mode)

        self.bg_video_continuous_play = bool(
            self.settings.get('bg_video_continuous_play', True))

        res_key = self.settings.get('video_resolution', '720p')
        max_height = RESOLUTION_PRESETS.get(res_key, 720)
        self.painter.aspect_ratio_mode = self.settings.get('aspect_ratio', '16:9')

        # Say it out loud when MV folders exist but the background type ignores
        # them (this is the "the MV won't load" case: nothing is ever started).
        from megaoke.media.capabilities import bgv_hint

        hint = bgv_hint(self.painter.bg_type,
                        self.settings.get('background_video_folders'))
        if hint:
            self.log_to_status(hint)

        self.start_video_playback(force_restart=True, max_height=max_height,
                                  show_overlay=False)

        # Start camera capture if Camera mode was saved in settings.
        # IMPORTANT: Do NOT stop+restart an already-running camera worker unless
        # the device or resolution actually changed.  Unconditionally restarting
        # tears down the live feed every time Settings is closed with OK, which
        # blacks out the Camera BGV and can crash the worker thread.
        if self.painter.bg_type == "Camera":
            new_device_idx = int(self.settings.get('camera_device_index', 0))
            new_res_label = self.settings.get('camera_resolution', 'Native')
            cam_already_running = (
                    self.camera_thread is not None
                    and self.camera_thread.isRunning()
            )
            cam_settings_changed = (
                    not cam_already_running
                    or self.camera_thread.device_index != new_device_idx
                    or getattr(self.camera_thread, '_res_label', None) != new_res_label
            )
            if cam_settings_changed:
                self.start_camera_background()
            # else: camera is already live with the same settings — leave it alone
        else:
            self.stop_camera_background()

        self._background_settings_snapshot = {
            k: copy.deepcopy(self.settings.get(k)) for k in self.BACKGROUND_SETTING_KEYS}

    def apply_settings(self):
        # Saved background-video folders can point at a path the operator has
        # since moved (C: -> E:, or into the karaoke data folder). Re-point what
        # we can before anything builds the BGV playlist from them.
        self._repair_bgv_folders()

        # Re-derive key bindings every time settings are applied, so a
        # rebind made in the Key Shortcuts dialog takes effect immediately
        # — no restart required.
        self.load_key_bindings()
        if hasattr(self, 'overlay_manager'):
            self.overlay_manager.set_auto_dismiss_seconds(
                self.settings.get('overlay_auto_dismiss_sec', 10)
            )

        # Dot-matrix marquee (Projector Remote) — Display > Marquee settings
        if getattr(self, 'remote_window', None):
            self.remote_window.apply_marquee_settings(self.settings)

        def qcol(v, default):
            if isinstance(v, QColor): return v
            try:
                return QColor(v) if v is not None else default
            except:
                return QColor(default)

        should_be_on_top = bool(self.settings.get('always_on_top', False))
        current_flags = self.windowFlags()
        is_on_top = bool(current_flags & Qt.WindowStaysOnTopHint)

        if should_be_on_top != is_on_top:
            was_visible = self.isVisible()
            if should_be_on_top:
                self.setWindowFlags(current_flags | Qt.WindowStaysOnTopHint)
            else:
                self.setWindowFlags(current_flags & ~Qt.WindowStaysOnTopHint)
            if was_visible:
                # setWindowFlags forces a hide/show cycle on Windows; disable
                # updates briefly so the re-show doesn't produce a visible flash.
                self.setUpdatesEnabled(False)
                self.show()
                self.setUpdatesEnabled(True)

        self.painter.h_align_mode = self.settings.get('h_align_mode', 'Center')
        self.painter.lyric_margin_left = int(self.settings.get('lyric_margin_left', 60))
        self.painter.lyric_margin_right = int(self.settings.get('lyric_margin_right', 60))
        v_align = self.settings.get('v_align', 'Bottom')
        if v_align == "Top": v_align = "Bottom"
        self.painter.v_align = v_align
        self.painter.line_gap = float(self.settings.get('line_gap', 30))
        self.painter.lyric_vertical_offset = int(
            self.settings.get('lyric_vertical_offset', -12))
        self.painter.base_color = qcol(self.settings.get('base_color'), QColor("#ffffff"))
        self.painter.highlight_color = qcol(self.settings.get('highlight_color'),
                                            QColor("#0000ff"))
        self.painter.background_color = qcol(
            self.settings.get('background_color', "#000000"), QColor("#000000"))
        self.painter.speaker_m_color = qcol(self.settings.get('speaker_m_color', "#42a5f5"),
                                            QColor("#42a5f5"))
        self.painter.speaker_w_color = qcol(self.settings.get('speaker_w_color', "#ef5350"),
                                            QColor("#ef5350"))
        self.painter.speaker_c_color = qcol(self.settings.get('speaker_c_color', "#66bb6a"),
                                            QColor("#66bb6a"))
        self.painter.speaker_hl_outline_mode = self.settings.get('speaker_hl_outline_mode',
                                                                 'white')
        self.painter.speaker_hl_outline_custom_color = qcol(
            self.settings.get('speaker_hl_outline_custom_color', "#ffffff"),
            QColor("#ffffff"))
        self.painter.outline_enabled = bool(self.settings.get('outline_enabled', True))
        self.painter.outline_thickness = int(self.settings.get('outline_thickness', 2))
        self.painter.outline_base_color = qcol(
            self.settings.get('outline_base_color', "#000000"), QColor("#000000"))
        self.painter.outline_highlight_color = qcol(
            self.settings.get('outline_highlight_color', "#ffffff"), QColor("#ffffff"))
        self.painter.set_romanization_settings(
            bool(self.settings.get('romanization_enabled', False)),
            int(self.settings.get('romanization_font_size_percent', 50)),
            self.settings.get('romanization_position', 'Top')
        )

        ruby_enabled = bool(self.settings.get('ruby_enabled', False))
        self.painter.set_ruby_enabled(ruby_enabled)

        self.painter.lyric_mode = self.settings.get('lyric_display_mode', 'Default')
        font_size = int(self.settings.get('font_size', 48))
        font_family = self.settings.get('font_family') or get_default_ui_font_family()
        font_style_str = self.settings.get('font_style', 'Bold')
        weight = QFont.Bold if "Bold" in font_style_str else QFont.Normal
        is_italic = "Italic" in font_style_str
        f = QFont(font_family, font_size, weight)
        f.setItalic(is_italic)
        self.painter.font = f

        self.painter.glow_enabled = bool(self.settings.get('glow_enabled', False))
        self.painter.glow_main_enabled = bool(self.settings.get('glow_main_enabled', True))
        self.painter.main_glow_color = qcol(self.settings.get('main_glow_color', "#ffffff"),
                                            QColor("#ffffff"))
        self.painter.glow_speaker_enabled = bool(
            self.settings.get('glow_speaker_enabled', True))
        self.painter.glow_strength = int(self.settings.get('glow_strength', 5))
        self.painter.font_smoothing_enabled = bool(
            self.settings.get('font_smoothing', True))

        cd_size_percent = int(self.settings.get('countdown_size_percent', 80))
        cd_size_ratio = cd_size_percent / 100.0
        cd_font_size = max(10, int(font_size * cd_size_ratio))
        self.painter.countdown_font = QFont(font_family, cd_font_size, QFont.Bold)
        cd_type = self.settings.get('countdown_type', 'Default (Color Text)')
        target_cd_height = float(self.settings.get('countdown_image_size_px', 60))
        if cd_type == 'Default (Color Text)':
            cd_metrics = QFontMetrics(self.painter.countdown_font)
            target_cd_height = float(cd_metrics.height())
        self.painter.set_countdown_settings(self.settings, target_cd_height)
        self.painter.countdown_4lines_placement = self.settings.get(
            'countdown_4lines_placement', 'Default')

        self.painter.metadata_title_color = qcol(
            self.settings.get('metadata_title_color', "#ffffff"), QColor("#ffffff"))
        self.painter.metadata_title_outline_color = qcol(
            self.settings.get('metadata_title_outline_color', "#000000"), QColor("#000000"))
        self.painter.metadata_title_outline_thickness = int(
            self.settings.get('metadata_title_outline_thickness', 3))
        self.painter.metadata_title_glow = bool(
            self.settings.get('metadata_title_glow', False))
        self.painter.metadata_title_glow_strength = int(
            self.settings.get('metadata_title_glow_strength', 5))
        self.painter.metadata_title_align = self.settings.get('metadata_title_align',
                                                              'Center')

        self.painter.metadata_singer_color = qcol(
            self.settings.get('metadata_singer_color', "#ffff00"), QColor("#ffff00"))
        self.painter.metadata_singer_outline_color = qcol(
            self.settings.get('metadata_singer_outline_color', "#000000"),
            QColor("#000000"))
        self.painter.metadata_singer_outline_thickness = int(
            self.settings.get('metadata_singer_outline_thickness', 2))
        self.painter.metadata_singer_glow = bool(
            self.settings.get('metadata_singer_glow', False))
        self.painter.metadata_singer_glow_strength = int(
            self.settings.get('metadata_singer_glow_strength', 5))
        self.painter.metadata_singer_align = self.settings.get('metadata_singer_align',
                                                               'Center')

        self.painter.show_metadata_info = bool(
            self.settings.get('show_metadata_info', True))
        self.painter.metadata_info_color = qcol(
            self.settings.get('metadata_info_color', "#ffffff"), QColor("#ffffff"))
        self.painter.metadata_info_outline_color = qcol(
            self.settings.get('metadata_info_outline_color', "#000000"), QColor("#000000"))
        self.painter.metadata_info_outline_thickness = int(
            self.settings.get('metadata_info_outline_thickness', 2))
        self.painter.metadata_info_glow = bool(
            self.settings.get('metadata_info_glow', False))
        self.painter.metadata_info_glow_strength = int(
            self.settings.get('metadata_info_glow_strength', 5))
        self.painter.metadata_info_align = self.settings.get('metadata_info_align',
                                                             'Bottom Center')

        self.painter.idle_glow_color = qcol(self.settings.get('idle_glow_color'),
                                            self.painter.idle_text_color)

        self.painter.set_idle_fonts_and_colors(self.settings)

        self._apply_background_settings()

        hide_status = bool(self.settings.get('hide_status_bar', False))
        if not self.isFullScreen():
            self.status_bar_widget.setVisible(not hide_status)

        self.current_transpose = int(self.settings.get('midi_transpose', 0))
        self.update_transpose_display()

        # Chord display settings
        self.painter.chord_display_enabled = bool(
            self.settings.get('chord_display_enabled', False))
        # Smart Chords: real-time auto-detected chords, used only as a fallback
        # for songs that have NO authored chord track in their MIDI. Songs that
        # DO have an authored chord track always show those exact names
        # regardless of this setting — see _update_chord_display().
        self.smart_chords_enabled = bool(
            self.settings.get('smart_chords_enabled', False))
        self.painter.chord_font_size = int(
            self.settings.get('chord_font_size', 36))
        # Clear stale chord when settings change, and reset the decay buffer
        self.painter.set_chord("")
        self._chord_detector.reset()
        self._chord_stable_name = ""
        self._chord_stable_count = 0

        self.apply_music_box_settings()

        if self.player_thread:
            # Update States (Supports 32 channels now)
            mute_states = self.settings.get('midi_mute_states', [False] * 32)
            lock_states = self.settings.get('midi_lock_states', [False] * 32)

            # Ensure safe length logic in audio.py handles list expansion
            self.player_thread.update_safe_state(mute_states, lock_states)
            for i in range(16):
                if mute_states[i] and not self.player_thread._safe_muted[i]:
                    self.player_thread.send_channel_notes_off(i)
            self.player_thread.update_safe_state(mute_states, lock_states)
            self.player_thread.update_safe_transpose(self.current_transpose,
                                                     send_notes_off=False)
            new_mel_ch = int(self.settings.get('melody_channel', 0))
            self.player_thread.melody_channel_idx = new_mel_ch
            self.player_thread.set_melody_level(self.current_melody_level)

        self.painter.score_container_scale = float(
            self.settings.get('score_container_size', 100)) / 100.0

        s_num_fam = self.settings.get('score_num_font_family', 'Arial')
        s_num_size = int(self.settings.get('score_num_size', 72))
        self.painter.score_num_font = QFont(s_num_fam, s_num_size, QFont.Bold)

        self.painter.score_num_color = qcol(self.settings.get('score_num_color', "#ffffff"),
                                            QColor("#ffffff"))
        self.painter.score_num_glow_enabled = bool(
            self.settings.get('score_num_glow_enabled', True))
        self.painter.score_num_glow_color = qcol(
            self.settings.get('score_num_glow_color', "#ffffff"), QColor("#ffffff"))
        self.painter.score_num_glow_strength = int(
            self.settings.get('score_num_glow_strength', 6))
        self.painter.score_num_outline_color = qcol(
            self.settings.get('score_num_outline_color', "#000000"), QColor("#000000"))
        self.painter.score_num_outline_thickness = int(
            self.settings.get('score_num_outline_thickness', 4))

        s_greet_fam = self.settings.get('score_greeting_font_family', 'Arial')
        s_greet_size = int(self.settings.get('score_greeting_size', 24))
        self.painter.score_greeting_font = QFont(s_greet_fam, s_greet_size)

        self.painter.score_greeting_color = qcol(
            self.settings.get('score_greeting_color', "#ffffff"), QColor("#ffffff"))
        self.painter.score_greeting_outline_color = qcol(
            self.settings.get('score_greeting_outline_color', "#0000ff"), QColor("#0000ff"))

        self.painter.score_greeting_glow_enabled = bool(
            self.settings.get('score_greeting_glow_enabled', False))
        self.painter.score_greeting_glow_color = qcol(
            self.settings.get('score_greeting_glow_color'), QColor("#ffffff"))

        self.painter.score_trophy_mode = self.settings.get('score_trophy_mode', 'Stars')
        self.painter.score_trophy_color = qcol(
            self.settings.get('score_trophy_color', "#ffd700"), QColor("#ffd700"))
        self.painter.score_trophy_size = int(self.settings.get('score_trophy_size', 32))

        self.painter.score_trophy_align = self.settings.get('score_trophy_align',
                                                            'Bottom of Score')

        self.painter.score_bg_mode = self.settings.get('score_bg_mode', 'Default')

        self.painter.score_trophy_image_path = self.settings.get('score_trophy_image_path',
                                                                 '')
        if self.painter.score_trophy_image_path and os.path.exists(
                self.painter.score_trophy_image_path):
            self.painter.score_trophy_pixmap = QPixmap(self.painter.score_trophy_image_path)
        else:
            self.painter.score_trophy_pixmap = None

        self.painter.score_bg_image_path = self.settings.get('score_bg_image_path', '')
        if self.painter.score_bg_image_path and os.path.exists(
                self.painter.score_bg_image_path):
            self.painter.score_bg_pixmap = QPixmap(self.painter.score_bg_image_path)
        else:
            self.painter.score_bg_pixmap = None
        self.painter.set_show_smart_link(bool(self.settings.get('show_smart_link', True)))
        self.painter.show_4lines_arrow = bool(self.settings.get('show_4lines_arrow', True))
        self.painter.show_media_icon = bool(self.settings.get('show_media_icon', True))

        # Pre-cache the interlude image so draw_interlude never hits disk during playback
        interlude_img_path = self.settings.get('interlude_image_path', '')
        if hasattr(self.painter, 'preload_interlude_image'):
            self.painter.preload_interlude_image(interlude_img_path, self.size())

        # ── New Song Screen settings ──────────────────────────────────────────
        self.painter.newsong_title_color = qcol(
            self.settings.get('newsong_title_color', '#00bcd4'), QColor('#00bcd4'))
        self.painter.newsong_code_color = qcol(
            self.settings.get('newsong_code_color', '#f5a623'), QColor('#f5a623'))
        self.painter.newsong_name_color = qcol(
            self.settings.get('newsong_name_color', '#ffffff'), QColor('#ffffff'))
        self.painter.newsong_artist_color = qcol(
            self.settings.get('newsong_artist_color', '#aaaaaa'), QColor('#aaaaaa'))
        self.painter.newsong_panel_color = qcol(
            self.settings.get('newsong_panel_color', '#1a1a2e'), QColor('#1a1a2e'))
        self.painter.newsong_row_hl_color = qcol(
            self.settings.get('newsong_row_highlight_color', '#16213e'), QColor('#16213e'))
        self.painter.newsong_font_size = int(self.settings.get('newsong_font_size', 20))
        self.painter.newsong_header_font_size = int(
            self.settings.get('newsong_header_font_size', 28))
        self.painter.newsong_corner_radius = int(
            self.settings.get('newsong_corner_radius', 12))
        self.painter.newsong_panel_opacity = int(
            self.settings.get('newsong_panel_opacity', 88))
        self.painter.newsong_songs_per_page = int(
            self.settings.get('newsong_songs_per_page', 10))
        self.painter.newsong_row_animation = self.settings.get('newsong_row_animation',
                                                               'Fade In')
        self.painter.newsong_anim_delay_ms = int(
            self.settings.get('newsong_anim_delay_ms', 80))
        self.painter.newsong_anim_duration_ms = int(
            self.settings.get('newsong_anim_duration_ms', 320))
        self.painter.newsong_flicker_count = int(
            self.settings.get('newsong_flicker_count', 4))

        # ── Ranking Overlay settings ──────────────────────────────────────────
        self.painter.ranking_title_color = qcol(
            self.settings.get('ranking_title_color', '#ffd700'), QColor('#ffd700'))
        self.painter.ranking_name_color = qcol(
            self.settings.get('ranking_name_color', '#ffffff'), QColor('#ffffff'))
        self.painter.ranking_score_color = qcol(
            self.settings.get('ranking_score_color', '#00e5ff'), QColor('#00e5ff'))
        self.painter.ranking_panel_color = qcol(
            self.settings.get('ranking_panel_color', '#1a1a2e'), QColor('#1a1a2e'))
        self.painter.ranking_font_size = int(self.settings.get('ranking_font_size', 22))
        self.painter.ranking_panel_opacity = int(
            self.settings.get('ranking_panel_opacity', 88))

        # ── Score Mode (New / Lotto / Mega) settings ─────────────────────────
        _scoring_module.apply_score_settings(self.painter, self.settings)

        log_settings(
            f"Settings applied — MIDI: {self.settings.get('midi_device', 'Default')} | "
            f"Font: {self.settings.get('font_family', '?')} {self.settings.get('font_size', '?')}px | "
            f"BGType: {self.settings.get('bg_type', '?')} | "
            f"Score: {self.settings.get('score_mode', '?')} | "
            f"Vol: {self.current_master_vol}"
        )

