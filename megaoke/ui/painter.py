from megaoke.ui.panel_theme import PANEL_BACKGROUND, PLAYBACK_PANEL_HEIGHT
from megaoke.ui import painter_4lines as ui_painter_4lines
from megaoke.core import romanizer
from megaoke.ui import scoring as _scoring_module
from PyQt5.QtCore import (
    QAbstractAnimation, QEasingCurve, QPointF, QRect, QRectF, QTimer,
    QVariantAnimation, Qt, pyqtSignal,
)
from PyQt5.QtGui import (
    QBrush, QColor, QFont, QFontMetrics, QImage, QPainter, QPainterPath, QPen, QPixmap,
)
from PyQt5.QtWidgets import QWidget
import math
import os
import random
import time
from megaoke.core.config import (
    FONT_DIR, PLF_DIR, RANDOM_HIGHLIGHT_COLORS, REFRESH_INTERVAL, get_default_ui_font_family,
)
from typing import Dict, List, Optional, Tuple
from collections import OrderedDict                          # <-- idagdag ito
from PyQt5.QtGui import QMovie, QPolygonF, QTransform, QLinearGradient
from megaoke.ui.overlays import OverlayRenderer

class VanbascoPainter(QWidget):
    # Emitted when a touch/click action is confirmed from the popup.
    # args: (action: str, code: str)
    # action is one of: 'RES', 'PLAY', 'FIRST'
    song_action_requested = pyqtSignal(str, str)
    search_row_selected = pyqtSignal(int)
    # Emitted when the user clicks "Clear Ranking" on the ranking screen.
    clear_ranking_requested = pyqtSignal()
    # Emitted when the user clicks the gear icon on the Idle (Select Song) screen.
    setup_requested = pyqtSignal()
    # Emitted when the user clicks the search icon on the Idle (Select Song) screen.
    search_requested = pyqtSignal()
    def __init__(self, parent=None):
        super().__init__(parent)

        # Core State
        self.ui_state = 'IDLE'
        self.idle_mode = 'SELECT'

        # Data Containers
        self.top_line = ""
        self.bottom_line = ""
        self.top_line_index = -1
        self.bottom_line_index = -1
        self.top_speaker_tag = ''
        self.bottom_speaker_tag = ''
        self.ruby_enabled = True
        
        self.setup_data = {}
        self.score_data = {}
        self.ranking_list = []
        self._ranking_clear_btn_rect = None   # QRectF in widget coords, set during draw
        self._idle_setup_btn_rect = None      # QRectF in widget coords, set during draw_idle_select
        self._idle_search_btn_rect = None     # QRectF in widget coords, set during draw_idle_select
        self._playing_search_btn_rect = None  # QRectF in widget coords, set during PLAYING state
        self.new_songs_list = []
        self.new_songs_page = 0

        # New Song Screen settings (applied from main.py apply_settings)
        self.newsong_title_color   = QColor('#00bcd4')
        self.newsong_code_color    = QColor('#f5a623')
        self.newsong_name_color    = QColor('#ffffff')
        self.newsong_artist_color  = QColor('#aaaaaa')
        self.newsong_panel_color   = QColor('#1a1a2e')
        self.newsong_row_hl_color  = QColor('#16213e')
        self.newsong_font_size        = 20
        self.newsong_header_font_size = 28
        self.newsong_corner_radius    = 12
        self.newsong_panel_opacity    = 88
        self.newsong_row_animation    = 'Fade In'
        self.newsong_anim_delay_ms    = 1000  # 1000ms stagger = 1 second per row
        self.newsong_anim_duration_ms = 320
        self.newsong_flicker_count    = 4    # number of visibility pulses for Flicker mode

        # New Song animation runtime state
        self._ns_anim_start_ms   = 0      # QElapsedTimer-style: ms since epoch when anim began
        self._ns_anim_running    = False
        self._ns_anim_timer      = QTimer(self)
        self._ns_anim_timer.setInterval(16)   # ~60 fps — single shared timer, very lightweight
        self._ns_anim_timer.timeout.connect(self._ns_anim_tick)

        # Ranking Overlay settings
        self.ranking_title_color  = QColor('#ffd700')
        self.ranking_name_color   = QColor('#ffffff')
        self.ranking_score_color  = QColor('#00e5ff')
        self.ranking_panel_color  = QColor('#1a1a2e')
        self.ranking_font_size    = 22
        self.ranking_panel_opacity = 88

        self.idle_song_artist = ""

        # Pause State
        self.pause_mode = False
        self.pause_visible = False
        self.pause_timer = QTimer(self)
        self.pause_timer.setSingleShot(True)
        self.pause_timer.timeout.connect(self._hide_pause_indicator)

        # Overlay State
        self.overlay_active = False
        self.overlay_type = "VOLUME"
        self.overlay_value = 0
        self.overlay_min = 0
        self.overlay_max = 100
        self.overlay_timer = QTimer(self)
        self.overlay_timer.setSingleShot(True)
        self.overlay_timer.timeout.connect(self._hide_overlay)
        self.show_4lines_arrow = True
        self.show_media_icon = True
        
        self.top_roman = ""
        self.bottom_roman = ""
        self.romanization_enabled = False
        self.roman_font_scale = 0.5  # 50% size
        self.roman_position = "Top"  # "Top" or "Bottom"
        self.roman_color = QColor("#dddddd") # Slightly grey/white

        # Overlay Scale
        self.overlay_scale = 1.0
        self.overlay_ui_style = 'Default'

        # Search Overlay State
        self.search_active = False
        self._search_opacity = 1.0
        self.search_mode = 'IDLE_LARGE' # 'IDLE_LARGE' or 'PLAYING_SMALL'
        self.search_data = {
            'input': '',
            'type': '123', # 123 or abc
            'genre': 'ALL',
            'search_type': 'TITLE', # TITLE or ARTIST
            'sub_genre': 'Full Song',
            'results': [],
            'selection': 0,
            'total': 0
        }

        # Queue swap-fade state (toggles 6-digit code <-> 6-char title preview)
        self.reservation_titles: List[str] = []
        self._queue_swap_show_title = False
        self._queue_swap_alpha = 1.0
        self._queue_swap_anim = None
        self._queue_swap_hold_timer = QTimer(self)
        self._queue_swap_hold_timer.setInterval(3500)
        self._queue_swap_hold_timer.timeout.connect(self._start_queue_swap_fade)

        # Info Status Display Playing Next
        self.info_mode_show_playing = True # True = Playing, False = Next
        self.info_text_playing = ""
        self.info_text_next = ""
        self._playing_info_displayed = ""
        self._playing_info_target = ""
        self._playing_info_alpha = 1.0
        self._playing_info_anim = None
        self.info_playing_color = QColor("#00ff00")
        self.info_next_color = QColor("#ffff00")
        self.info_timer = QTimer(self)
        self.info_timer.timeout.connect(self._toggle_info_mode)
        self.info_timer.start(10000) # Toggle every 10 seconds

        # Assets Fonts
        self.font = QFont(get_default_ui_font_family(), 48, QFont.Bold)

        self.setup_font_category = QFont("Arial", 24, QFont.Bold)
        self.setup_font_option = QFont("Arial", 24)
        self.setup_font_header = QFont("Arial", 32, QFont.Bold)

        self.table_font_header = QFont("Arial", 32, QFont.Bold)
        self.table_font_row = QFont("Arial", 26, QFont.Bold)

        self.score_font_big = QFont("Arial", 100, QFont.Bold)
        self.score_font_med = QFont("Arial", 50, QFont.Bold)

        self.overlay_font = QFont("Arial", 28, QFont.Bold)
        self.pause_font = QFont("Arial", 28, QFont.Bold)

        # Search Fonts
        self.search_font_header = QFont("Arial", 28, QFont.Bold)
        self.search_font_row = QFont("Arial", 26, QFont.Bold)
        self.search_font_small = QFont("Arial", 20, QFont.Bold)

        # Cached Search Fonts
        self.search_head_font_large = QFont("Arial", 24, QFont.Bold)
        self.search_footer_font_large = QFont("Arial", 12, QFont.Bold)
        self.search_icon_font_large = QFont("Arial", 14, QFont.Bold)

        self.search_head_font_small = QFont("Arial", 20, QFont.Bold)
        self.search_footer_font_small = QFont("Arial", 10, QFont.Bold)
        self.search_icon_font_small = QFont("Arial", 12, QFont.Bold)

        # Search List Dynamic Font Config
        self.search_list_font_family = "Arial"
        self.search_list_font_size = 24

        # Images
        self.logo_pixmap: Optional[QPixmap] = None
        self.trophy_pixmap: Optional[QPixmap] = None
        # ---- Singer Icons ---
        self.icon_man: Optional[QPixmap] = None
        self.icon_woman: Optional[QPixmap] = None
        self.icon_duet: Optional[QPixmap] = None
        # --- Media Icon State ---
        self.media_icons = {}  # Stores QPixmap or QMovie
        self.current_media_type = None
        
        self._load_assets()
        
        # Show smart link
        self.show_smart_link = True

        # Colors
        self.base_color = QColor("#ffffff")
        self.highlight_color = QColor("#0000ff")
        self.speaker_m_color = QColor("#42a5f5")
        self.speaker_w_color = QColor("#ef5350")
        self.speaker_c_color = QColor("#66bb6a")
        # Outline color used when a speaker-tagged line is highlighted (duet songs)
        # Modes: 'black', 'white', 'custom', 'super_light'
        self.speaker_hl_outline_mode = 'white'
        self.speaker_hl_outline_custom_color = QColor("#ffffff")
        self.background_color = QColor("#000000")

        self.h_align_mode = 'Center'
        self.v_align = 'Bottom'
        self.line_gap = 30
        self.font_size = 48

        self.outline_enabled = True
        self.outline_thickness = 2
        self.outline_base_color = QColor("black")
        self.outline_highlight_color = QColor("white")

        self.glow_enabled = False
        self.glow_main_enabled = True
        self.main_glow_color = QColor("#ffffff")
        self.glow_speaker_enabled = True
        self.glow_strength = 5
        
        # 4 Lines State
        self.lyric_mode = 'Default' # 'Default' or '4 Lines'
        self.four_lines_data = [] # List of tuples: [(text, highlight_px, speaker_tag)] * 4
        
        # Lyric Shadow Settings
        self.lyric_shadow_enabled = False
        self.lyric_shadow_color = QColor(0, 0, 0, 150)
        self.lyric_shadow_radius = 8
        self.manual_shadow_padding = 15.0

        # Lyric Transition Animation
        self.lyric_transition_mode = 'Off'   # 'Off', 'Fade In', 'Slide Up', 'Crossfade',
                                             # 'Flip', 'Squeeze', 'Push Up', 'Pop Bounce',
                                             # 'Left Right Slide', 'CRT TV', 'Wipe', 'Cut'
        self._transition_alpha = 255          # 0=transparent → 255=opaque
        self._transition_offset_y = 0.0       # px shift for Slide Up / Push Up
        self._transition_offset_x = 0.0       # px shift for Left Right Slide
        self._transition_scale_y = 1.0        # y-scale for Squeeze / Flip / Pop Bounce
        self._transition_scale_x = 1.0        # x-scale for CRT TV
        self._transition_frame = 0            # generic frame counter (0..FRAMES)
        self._transition_new_line = 'none'    # 'top', 'bottom', 'both', 'none'
        self._transition_changed_slots = set()  # which 4-lines slot indices are new
        self._transition_timer = QTimer(self)
        self._transition_timer.setInterval(16)  # ~60 fps
        self._transition_timer.timeout.connect(self._step_transition)
        self._prev_top_line = None
        self._prev_bottom_line = None
        self._prev_top_idx = None
        self._prev_bottom_idx = None
        self._flip_old_top_line    = None
        self._flip_old_bottom_line = None
        self._flip_old_top_obj    = None
        self._flip_old_bottom_obj = None
        self._flip_old_4lines_data = []
        self._transition_slide_dir = 1        # +1 = from right, -1 = from left (alternates)
        self._transition_flip_phase = 2       # 1 = collapsing old text, 2 = expanding new text
        self._transition_wipe_dir = 'L2R'     # 'L2R', 'R2L', 'T2B', 'B2T' — randomized per Wipe transition
        self._active_transition_mode = 'Off'  # Resolved mode (Random picks a real mode each time)

        # --- Graphics Fade-Out (on Stop / Next) ---
        # Fades only the lyrics/metadata graphics layer, NOT the background.
        self._fadeout_alpha = 255             # 255 = fully visible, 0 = invisible
        self._fadeout_active = False
        self._fadeout_callback = None         # Called once fade reaches 0
        self._fadeout_timer = QTimer(self)
        self._fadeout_timer.setInterval(16)   # ~60 fps
        self._fadeout_timer.timeout.connect(self._step_fadeout)

        self._glow_cache = OrderedDict()
        self._GLOW_CACHE_MAX = 300
        self.font_smoothing_enabled = True

        # Background Handling
        self.bg_type = "Solid Color"
        self.bg_pixmaps: List[QPixmap] = []
        self.bg_current_index = 0
        self.bg_slideshow = False
        self.bg_slideshow_interval_ms = 5000
        self.bg_timer = QTimer(self)
        self.bg_timer.timeout.connect(self._advance_bg)
        self.bg_video_paths: List[str] = []
        self.bg_video_current_index = 0
        self.current_video_frame: Optional[QPixmap] = None
        self.bg_camera_frame: Optional[QPixmap] = None   # live camera background
        self.bg_video_random = True
        self.bg_display_mode = "Fill"
        self._bg_cache = None  # To store the scaled version
        self._last_bg_path = ""
        self._bg_cache_pixmap = None
        self._bg_cache_key = None

        # Countdown
        self.countdown_state = ""
        self.countdown_text = ""
        self.countdown_color = QColor("#ffff00")
        self.countdown_font = QFont("Sans Serif", 40, QFont.Bold)
        self.countdown_image_height = 60.0
        self.countdown_type = "Default (Color Text)"
        self.countdown_sprites: dict[str, Optional[QPixmap]] = {}
        self.countdown_stacked_spacing = 10
        self.countdown_stacked_cache = []
        self.countdown_4lines_placement = 'Default' # <--- ADD THIS LINE

        # Metadata
        self.metadata_title_lines = []
        self.metadata_singer = ""
        self.metadata_l = ""
        self.metadata_m = ""
        self.show_metadata = False

        # Metadata Styling
        self.metadata_title_color = QColor("#ffffff")
        self.metadata_title_outline_color = QColor("#000000")
        self.metadata_title_font = QFont("Sans Serif", 55, QFont.Bold)
        self.metadata_title_outline_thickness = 3
        self.metadata_title_glow = False
        self.metadata_title_glow_strength = 5
        self.metadata_title_align = "Center"
        self.metadata_title_random_colors = False
        self.metadata_title_pos_x = 0
        self.metadata_title_pos_y = -60

        self.metadata_singer_color = QColor("#ffff00")
        self.metadata_singer_outline_color = QColor("#000000")
        self.metadata_singer_font = QFont("Sans Serif", 30, QFont.Bold)
        self.metadata_singer_outline_thickness = 2
        self.metadata_singer_glow = False
        self.metadata_singer_glow_strength = 5
        self.metadata_singer_align = "Center"
        self.metadata_singer_pos_x = 0
        self.metadata_singer_pos_y = 40

        self.show_metadata_info = True
        self.metadata_info_color = QColor("#ffffff")
        self.metadata_info_outline_color = QColor("#000000")
        self.metadata_info_font = QFont("Sans Serif", 24, QFont.Bold)
        self.metadata_info_outline_thickness = 2
        self.metadata_info_glow = False
        self.metadata_info_glow_strength = 5
        self.metadata_info_align = "Bottom Center"
        
        # Single image
        self.metadata_bg_path = ""
        self.metadata_bg_type = "Single Image/GIF" 
        self.metadata_bg_pixmap: Optional[QPixmap] = None
        self.metadata_bg_movie: Optional[QMovie] = None
        
        # Folder Animation State
        self.metadata_bg_folder_images = []
        self.metadata_bg_folder_index = 0
        self.metadata_bg_timer = QTimer(self)
        self.metadata_bg_timer.timeout.connect(self._advance_metadata_bg_folder)

        # Score Screen Customization
        self.score_container_scale = 1.0

        self.score_num_font = QFont("Arial", 72, QFont.Bold)
        self.score_num_color = QColor("#ffffff")
        self.score_num_glow_enabled = True
        self.score_num_glow_color = QColor("#ffffff")
        self.score_num_glow_strength = 6
        self.score_num_outline_color = QColor("#000000")
        self.score_num_outline_thickness = 4

        self.score_greeting_font = QFont("Arial", 24)
        self.score_greeting_color = QColor("#ffffff")
        self.score_greeting_outline_color = QColor("#0000ff")
        self.score_greeting_glow_enabled = False
        self.score_greeting_glow_color = QColor("#ffffff")

        self.score_trophy_mode = "Stars"
        self.score_trophy_image_path = ""
        self.score_trophy_pixmap: Optional[QPixmap] = None
        self.score_trophy_color = QColor("#ffd700")
        self.score_trophy_size = 32
        self.score_trophy_align = "Bottom of Score" # Options: Top of Score, Bottom of Score, Bottom of Greeting

        self.score_bg_mode = "Default" # Default, Custom Image, None
        self.score_bg_image_path = ""
        self.score_bg_pixmap: Optional[QPixmap] = None
        self.score_bg_movie: Optional[QMovie] = None

        # Score display mode (New / Lotto / Mega / Default)
        self.score_display_mode = 'Default'
        self.score_mega_anim_phase = 0.0
        # Mega animation timer (~30fps)
        self._mega_score_timer = QTimer(self)
        self._mega_score_timer.setInterval(33)
        self._mega_score_timer.timeout.connect(self._tick_mega_score_anim)

        # Idle Inputs
        self.idle_text = "Select a Song"
        # Coin Mode voucher screen (drawn when idle_text == "Enter Voucher")
        self.voucher_buffer = ""
        self.voucher_message = ""
        self.voucher_error = False
        self.voucher_code_len = 6
        # Coin Mode credit pill (top-right, under the search/gear chips)
        self.credit_visible = False
        self.show_top_icons = True            # Setup: show Search / Setup chips top-right
        self.credit_balance = 0
        self.idle_song_code = "000000"
        self.idle_song_title = ""
        self.idle_select_style = 'Default'  # 'Default' or 'Minimal'
        self.minimal_pill_scale = 1.0       # pill + text size multiplier for Minimal mode
        self.reservation_list: List[str] = []
        self.total_reservations = 0
        # Layout anchors used by draw_idle_queue_resume_hint() — kept up to
        # date every frame by the persistent-overlay / idle-select painters.
        self._reservation_row_bottom_y = 22.0
        self._idle_default_block_bottom_y = 0.0

        # IP address in idle
        self.remote_ip = None
        self.remote_port = None

        # Idle Greetings — Greeting 1 / Greeting 2 are now static (always
        # visible together on the idle screen, each with its own color) and
        # are hidden instantly the moment the user starts typing a song code.
        self.idle_greeting_1_text = ""
        self.idle_greeting_2_text = ""
        self.idle_greeting_1_color = QColor("#ffffff")
        self.idle_greeting_2_color = QColor("#ffffff")
        self.idle_greeting_gap = 12   # px extra spacing between Greeting 1 / Greeting 2

        # Idle Bottom Brand-Text Cycle — alternates "Select a Song" / "Megaoke"
        # at the bottom of the idle screen. Each entry is shown for
        # idle_bottom_show_interval ms, then cuts to a blank gap of
        # idle_bottom_blank_interval ms before the next entry appears.
        # Reset to index 0 ("Select a Song") every time the app returns to
        # idle (see set_idle_state) and hidden entirely while a song is
        # Loading / about to play (Next Song).
        self.idle_bottom_texts = ["Select a Song", "Megaoke"]
        self.idle_bottom_index = 0
        self.idle_bottom_blank = False
        self.idle_bottom_show_interval = 5000   # ms — driven by idle_greeting_interval_sec setting
        self.idle_bottom_blank_interval = 1000  # ms — fixed blank gap between entries
        self.idle_bottom_text_gap = 50          # px from the bottom edge — configurable
        self.idle_bottom_timer = QTimer(self)
        self.idle_bottom_timer.timeout.connect(self._cycle_idle_bottom_text)
        self.idle_bottom_timer.start(self.idle_bottom_show_interval)

        # Idle Greeting Image (Minimal mode only)
        # Supports: Single Image/GIF or By Folders (cycles with fade)
        self.idle_greeting_image_enabled = False
        self.idle_greeting_image_mode = 'Single'      # 'Single' or 'By Folders'
        self.idle_greeting_image_path = ''            # file path (Single) or folder path (By Folders)
        self.idle_greeting_image_height_pct = 25      # % of screen height allocated for the image strip
        self.idle_greeting_image_show_sec = 5         # seconds to SHOW each image (By Folders)
        self.idle_greeting_image_hide_sec = 5         # seconds to HIDE (blank gap) between images
        self.idle_greeting_image_align = 'Center'     # 'Left', 'Center', 'Right'

        # Runtime state for Single mode
        self._idle_gi_pixmap: Optional[QPixmap] = None
        self._idle_gi_movie: Optional[QMovie] = None

        # Runtime state for By Folders mode
        self._idle_gi_folder_images: List[str] = []
        self._idle_gi_folder_index: int = 0
        self._idle_gi_folder_visible: bool = True     # True = show image, False = blank gap
        self._idle_gi_folder_current_pixmap: Optional[QPixmap] = None
        self._idle_gi_folder_current_movie: Optional[QMovie] = None
        self._idle_gi_timer = QTimer(self)
        self._idle_gi_timer.setSingleShot(True)
        self._idle_gi_timer.timeout.connect(self._idle_gi_on_timer)

        # Minimal mode greeting layout option
        # Values: 'Image Bottom, Text Center' | 'Text Bottom, Image Center' | 'Text Only' | 'Image Only'
        self.minimal_greeting_layout = 'Image Bottom, Text Center'

        # Queue Selection State
        self.queue_selected_index = -1
        self.queue_selected_info = ""
        self.show_playback_info = True # <--- NEW: Init variable

        # Idle Fonts
        default_family = get_default_ui_font_family()
        self.idle_text_font = QFont(default_family, 72, QFont.Bold)
        self.idle_greeting_font = QFont(default_family, 50, QFont.Bold)
        self.idle_code_font = QFont(default_family, 60, QFont.Bold)
        self.idle_title_font = QFont(default_family, 40, QFont.Bold)
        self.queue_font = QFont(default_family, 24, QFont.Bold)
        self.playback_input_font = QFont(default_family, 24, QFont.Bold)

        # Font Families
        self.idle_select_song_font_family = default_family
        self.idle_song_code_font_family = default_family
        self.idle_current_title_font_family = default_family
        self.idle_queue_list_font_family = default_family
        self.idle_current_playback_font_family = default_family

        self.idle_text_color = QColor("#ffffff")
        self.idle_code_color = QColor("#ffffff")
        self.idle_title_color = QColor("#ffffff")
        self.queue_text_color = QColor("#ffff00")
        self.queue_random_colors = False
        self.current_title_color = QColor("#ffa500")
        self.show_reservation_queue = True

        self.playback_input_code = ""
        self.playback_input_title = ""
        self.playback_input_artist = ""
        self.playback_input_color = QColor("#ffffff")

        self.song_outline_color = QColor("#000000")
        self.song_code_outline_color = QColor("#000000")
        self.song_title_outline_color = QColor("#000000")
        self.queue_list_outline_color = QColor("#000000")
        self.current_title_outline_color = QColor("#000000")
        self.current_playback_outline_color = QColor("#000000")
        self.idle_glow_enabled = False
        self.queue_outline_thickness = 2

        # ── Chord display ──────────────────────────────────────────────────
        self.chord_display_enabled = False   # toggled by settings
        self.chord_font_size       = 36      # pt — user-configurable
        self.current_chord         = ""      # updated by KaraokeApp each frame
        self._chord_phase          = 0.0     # 0→1 fade-in for smooth transitions
        self._chord_fade_step      = 0.07    # alpha increment per 16 ms tick
        self._chord_timer          = QTimer(self)
        self._chord_timer.setInterval(16)    # ~60 fps fade tick
        self._chord_timer.timeout.connect(self._tick_chord_fade)
        self._prev_chord           = ""      # detect changes to trigger fade
        self._chord_displayed      = False   # True once the chord has been shown at full opacity
        # ──────────────────────────────────────────────────────────────────

        self._top_highlight = 0.0
        self._bottom_highlight = 0.0

        self.show_lyrics = False

        self.lyric_vertical_offset = -12
        self.lyric_margin_left = 60
        self.lyric_margin_right = 60

        self.virtual_height = 1080.0
        self.aspect_ratio_mode = "Fit to Screen"

        self.interlude_active = False
        self.interlude_type = "Text"
        self.interlude_custom_text = "Instrumental"
        self.interlude_image_path = ""
        self.interlude_folder_images = [] 
        self.interlude_folder_index = -1  
        self.interlude_pixmap: Optional[QPixmap] = None
        self.interlude_movie: Optional[QMovie] = None
        self.interlude_text_color = QColor("#ffffff")
        self.interlude_font = QFont("Arial", 48, QFont.Bold)
        self.interlude_outline_color = QColor("#000000")
        self.interlude_glow_enabled = False
        self._cached_interlude_pixmap = None   # pre-scaled pixmap cache (set via preload_interlude_image)
        self._interlude_image_path = ""        # tracks which path is cached
        self._interlude_gif_frame_cache = (None, None, -1)  # (scaled_pix, src_pix, frame_num)
        self._metadata_layout_cache = None     # invalidated on resize / metadata change
        self.interlude_glow_color = QColor("#ffffff")

        self.random_highlight_enabled = False
        self.random_base_enabled = False       # random base text color per song
        self.random_outline_darker = False     # outlines = darker shade of the random colors
        self.random_base_color = None          # QColor picked in randomize_song_color()
        self.current_random_color_idx = 0

        self.setMinimumHeight(300)

        # Overlay renderer (Default = Neon Glass, Legacy = original flat-pill)
        self.overlay_renderer = OverlayRenderer(painter_ref=self)

        self.mini_timer_visible = False
        self.mini_timer_current_ms = 0
        self.mini_timer_total_ms = 0
        self.mini_timer_font = QFont("Arial", 12, QFont.Bold)
        
        #repaint pending
        self._repaint_pending = False
    
    def _schedule_repaint(self):
        """Throttled repaint — ensures at most one pending update at a time."""
        if not self._repaint_pending:
            self._repaint_pending = True
            QTimer.singleShot(0, self._do_repaint)

    def _do_repaint(self):
        self._repaint_pending = False
        self.update()
        
    def set_romanization_settings(self, enabled, scale_percent, position):
        self.romanization_enabled = enabled
        self.roman_font_scale = max(0.2, min(1.5, scale_percent / 100.0))
        self.roman_position = position
        self.update()

    def _load_assets(self):
        for ext in ['.png', '.jpg', '.jpeg']:
            path = os.path.join(FONT_DIR, f"logo{ext}")
            if os.path.exists(path):
                self.logo_pixmap = QPixmap(path)
                break

        trophy_path = os.path.join(PLF_DIR, "trophy.png")
        if os.path.exists(trophy_path):
            self.trophy_pixmap = QPixmap(trophy_path)
        else:
            self.trophy_pixmap = QPixmap(64, 64)
            self.trophy_pixmap.fill(Qt.transparent)
            p = QPainter(self.trophy_pixmap)
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(QBrush(QColor("gold")))
            p.setPen(QPen(QColor("orange"), 2))
            p.drawPolygon(QPolygonF([QPointF(10, 10), QPointF(54, 10), QPointF(44, 44), QPointF(20, 44)]))
            p.drawRect(28, 44, 8, 10)
            p.drawRect(20, 54, 24, 6)
            p.end()

        try:
            p_man = os.path.join(FONT_DIR, "boy.png")
            p_woman = os.path.join(FONT_DIR, "girl.png")
            p_duet = os.path.join(FONT_DIR, "duet.png")

            if os.path.exists(p_man): self.icon_man = QPixmap(p_man)
            if os.path.exists(p_woman): self.icon_woman = QPixmap(p_woman)
            if os.path.exists(p_duet): self.icon_duet = QPixmap(p_duet)
        except Exception as e:
            print(f"Error loading singer icons: {e}")
        
        # --- NEW: Load Media Indicators ---
        icon_defs = {
            'midi': ['midi.png', 'midi.gif'],
            'mpx': ['mpx.png', 'mpx.gif'],
            'chorus': ['chorus.png', 'chorus.gif'],
            'user_mp3': ['mp3.png', 'mp3.gif'],
            'user_mtv': ['mtv.png', 'mtv.gif']
        }

        for key, filenames in icon_defs.items():
            self.media_icons[key] = {'pixmap': None, 'movie': None}
            for fname in filenames:
                path = os.path.join(FONT_DIR, fname)
                if os.path.exists(path):
                    if fname.lower().endswith('.gif'):
                        m = QMovie(path)
                        m.setCacheMode(QMovie.CacheAll)
                        m.frameChanged.connect(lambda: self.update())
                        self.media_icons[key]['movie'] = m
                    else:
                        self.media_icons[key]['pixmap'] = QPixmap(path)
                    break # Found a match, move to next type

    # --- NEW: Method to set the current icon type ---
    def set_media_icon_state(self, type_str):
        """
        type_str options: 'midi', 'mpx', 'chorus', 'user_mp3', 'user_mtv', or None
        """
        if self.current_media_type == type_str:
            return

        # Stop previous movie if it was active
        if self.current_media_type:
            prev_data = self.media_icons.get(self.current_media_type)
            if prev_data and prev_data['movie']:
                prev_data['movie'].stop()

        self.current_media_type = type_str

        # Start new movie if applicable
        if self.current_media_type:
            new_data = self.media_icons.get(self.current_media_type)
            if new_data and new_data['movie']:
                new_data['movie'].start()

        self.update()

    def draw_media_indicator(self, painter: QPainter, w: float, h: float):
        if not self.show_media_icon:
            return

        if not self.current_media_type or self.ui_state != 'PLAYING':
            return

        data = self.media_icons.get(self.current_media_type)
        if not data:
            return

        target_pix = None
        if data['movie'] and data['movie'].isValid():
            target_pix = data['movie'].currentPixmap()
        elif data['pixmap']:
            target_pix = data['pixmap']

        if target_pix and not target_pix.isNull():
            # Determine size (Limit max height to 100px or keep original if smaller)
            max_h = 80.0
            if target_pix.height() > max_h:
                scaled = target_pix.scaledToHeight(int(max_h), Qt.SmoothTransformation)
            else:
                scaled = target_pix

            # Position: Right Center
            margin_right = 65
            x = w - scaled.width() - margin_right
            # Use strict vertical center or align with singer icons (approx h/2.5)
            # Using strict center here:
            y = (h - scaled.height()) / 4.9

            painter.save()
            # Optional: Slight transparency to blend better
            painter.setOpacity(0.9)
            painter.drawPixmap(int(x), int(y), scaled)
            painter.restore()
            
    # Data Setters
    def set_idle_state(self, is_idle: bool):
        self.ui_state = 'IDLE' if is_idle else 'PLAYING'
        self.show_lyrics = not is_idle
        if is_idle:
            # "When the dialog finishes, select song appears again" — always
            # restart the bottom idle-text cycle from the first entry.
            self.idle_bottom_index = 0
            self.idle_bottom_blank = False
            self.idle_bottom_timer.start(self.idle_bottom_show_interval)
        else:
            self.idle_bottom_timer.stop()
            self.idle_bottom_index = 0
            self.idle_bottom_blank = False
            # release_playback_cache() (run when the previous song returned
            # to idle) discards the interlude QMovie/pixmap. cycle_interlude_image()
            # re-derives these for "Image Folder" mode on its next call, but
            # single-file "Image" mode has no such re-derivation step — without
            # this call its interlude would silently fall back to the text-only
            # "Instrumental" box for every song after the first.
            self._restore_interlude_media()
        self.update()

    # ------------------------------------------------------------------
    # Graphics Fade-Out  (lyrics / metadata layer only, bg unchanged)
    # ------------------------------------------------------------------
    def start_graphics_fadeout(self, callback=None, duration_ms=380):
        """
        Smoothly fade the lyrics/metadata graphics layer from fully opaque
        to fully transparent over `duration_ms` milliseconds.
        The background video/image is NOT affected.
        `callback` is invoked once the fade reaches zero (e.g. switch to idle).
        """
        # A fade is already running (e.g. Next pressed twice quickly, or the
        # physical button and a remote/phone control both fired almost at
        # once). Don't fire the callback early here AND don't restart the
        # animation — just swap in the newest callback so it fires exactly
        # once, when the in-flight fade finishes. Firing immediately used to
        # leave the OLD callback still armed too, so it fired again later
        # (e.g. on_next_song running twice) — that duplicate second run is
        # what caused "Select a Song" to flash in over "Next Song".
        # A fade flagged active whose timer is no longer running is stale
        # (it can never finish), so it must not swallow this request.
        if self._fadeout_active and not self._fadeout_timer.isActive():
            self._fadeout_active = False
            self._fadeout_alpha = 255
            self._fadeout_callback = None

        if self._fadeout_active:
            self._fadeout_callback = callback
            return

        # Not currently playing — nothing to fade, fire immediately.
        if self.ui_state != 'PLAYING':
            if callback:
                callback()
            return

        self._fadeout_alpha = 255
        self._fadeout_active = True
        self._fadeout_callback = callback
        # Compute how much alpha to subtract per 16 ms tick
        total_ticks = max(1, duration_ms // 16)
        self._fadeout_step = 255.0 / total_ticks
        self._fadeout_timer.start()

    def _step_fadeout(self):
        """Timer tick — advance the fade-out by one step."""
        self._fadeout_alpha = max(0, self._fadeout_alpha - int(self._fadeout_step + 0.5))

        if self._fadeout_alpha <= 0:
            # Fade complete: stop timer and reset state BEFORE calling the
            # callback. The callback (e.g. on_stop, _on_next) may immediately
            # trigger its own repaint or state change — we want _fadeout_active
            # already False by then so paintEvent doesn't apply stale opacity.
            self._fadeout_timer.stop()
            self._fadeout_active = False
            self._fadeout_alpha = 255   # Reset for next time
            if self._fadeout_callback:
                cb = self._fadeout_callback
                self._fadeout_callback = None
                cb()
            # One final repaint after state is fully reset — the callback may
            # have already scheduled one, in which case this collapses into it.
            self._schedule_repaint()
        else:
            # Still fading — throttled repaint, no storm even at 60 fps.
            self._schedule_repaint()

    def set_aspect_ratio_mode(self, mode: str):
        self.aspect_ratio_mode = mode
        self.update()

    def set_lines(self, top: str, top_idx: int, top_tag: str, top_rom: str, top_obj,
                  bottom: str, bottom_idx: int, bottom_tag: str, bot_rom: str, bottom_obj):

        # Compare by LINE INDEX so that identical text on different lines still
        # triggers a transition (e.g. a repeated phrase like "There's a freedom").
        # Fall back to text comparison when index is -1/None (pre-song state).
        # Also suppress transitions when clearing to empty (end-of-song clean-up).
        clearing_to_empty = (top == "" and bottom == "")

        top_changed    = (top_idx    != self._prev_top_idx)    if (top_idx    is not None and self._prev_top_idx    is not None) else (top    != self._prev_top_line)
        bottom_changed = (bottom_idx != self._prev_bottom_idx) if (bottom_idx is not None and self._prev_bottom_idx is not None) else (bottom != self._prev_bottom_line)

        self.top_line = top
        self.top_line_index = top_idx
        self.top_speaker_tag = top_tag
        self.top_roman = top_rom
        self.top_line_obj = top_obj # <--- Store the object containing Ruby data

        self.bottom_line = bottom
        self.bottom_line_index = bottom_idx
        self.bottom_speaker_tag = bottom_tag
        self.bottom_roman = bot_rom
        self.bottom_line_obj = bottom_obj # <--- Store the object containing Ruby data

        # Kick off transition only when text actually changes,
        # but never animate the end-of-song clear-to-empty.
        if self.lyric_transition_mode != 'Off' and (top_changed or bottom_changed) and not clearing_to_empty:
            # Save the currently-displayed text/objects so Flip phase-1 can render them
            self._flip_old_top_line    = self._prev_top_line    # text that's ON screen now
            self._flip_old_bottom_line = self._prev_bottom_line
            self._flip_old_top_obj    = getattr(self, 'top_line_obj',    None)
            self._flip_old_bottom_obj = getattr(self, 'bottom_line_obj', None)

        # ALWAYS sync prev-line state so the changed-detection stays accurate
        # even when the mode is 'Off' or the transition block is skipped.
        self._prev_top_line    = top
        self._prev_bottom_line = bottom
        self._prev_top_idx     = top_idx
        self._prev_bottom_idx  = bottom_idx

        if self.lyric_transition_mode != 'Off' and (top_changed or bottom_changed) and not clearing_to_empty:
            if top_changed and bottom_changed:
                self._transition_new_line = 'both'
            elif top_changed:
                self._transition_new_line = 'top'
            else:
                self._transition_new_line = 'bottom'
            self._transition_alpha    = 0
            self._transition_frame    = 0
            # Resolve Random → pick a real mode for this transition
            _RANDOM_POOL = ['Fade In', 'Crossfade', 'Slide Up', 'Push Up', 'Wipe',
                            'Left Right Slide', 'Flip', 'Squeeze', 'Pop Bounce', 'CRT TV', 'Cut']
            m = random.choice(_RANDOM_POOL) if self.lyric_transition_mode == 'Random' else self.lyric_transition_mode
            self._active_transition_mode = m
            self._transition_offset_y = 120.0 if m == 'Push Up' else (40.0 if m == 'Slide Up' else 0.0)
            # Left Right Slide: initial X = ±full screen width (recalculated per-frame anyway)
            if m == 'Left Right Slide':
                self._transition_offset_x = float(self.width()) * self._transition_slide_dir
                self._transition_slide_dir *= -1
            elif m == 'Wipe':
                self._transition_offset_x = 0.0  # Wipe uses clip rect, not offset
                self._transition_wipe_dir = random.choice(['L2R', 'R2L', 'T2B', 'B2T'])
            else:
                self._transition_offset_x = 0.0
            self._transition_scale_y  = 0.0 if m in ('Flip', 'Squeeze', 'Pop Bounce') else 1.0
            self._transition_scale_x  = 0.0  if m == 'CRT TV' else 1.0
            # Flip & Squeeze are single-phase: old line cuts out instantly,
            # only the new line animates in.
            self._transition_flip_phase = 2
            if not self._transition_timer.isActive():
                self._transition_timer.start()

        self.update()

    def _step_transition(self):
        """Advances the transition animation one frame (~16 ms, ~60 fps)."""
        import math
        m = self._active_transition_mode  # Use resolved mode (handles Random correctly)

        # Per-mode frame budgets — each animation gets its own timing
        FRAMES_FAST   = 15   # ~224 ms  — Fade In, Slide Up
        FRAMES_NORMAL = 20   # ~320 ms  — Flip, Squeeze, CRT TV
        FRAMES_SLOW   = 28   # ~448 ms  — Left Right Slide (needs to feel weighty)
        FRAMES_BOUNCE = 24   # ~384 ms  — Pop Bounce (needs room for overshoot)
        FRAMES_PUSH   = 16   # ~256 ms  — Push Up (crisp, mechanical)
        FRAMES_WIPE   = 20   # ~600 ms  — Wipe (slow, deliberate reveal)
        FRAMES_CUT    = 1    # instant  — Cut (hard swap, no easing)

        frame_budget = {
            'Fade In':         FRAMES_FAST,
            'Slide Up':        FRAMES_FAST,
            'Crossfade':       FRAMES_FAST,
            'Flip':            FRAMES_NORMAL,
            'Squeeze':         FRAMES_NORMAL,
            'Push Up':         FRAMES_PUSH,
            'Pop Bounce':      FRAMES_BOUNCE,
            'Left Right Slide':FRAMES_SLOW,
            'CRT TV':          FRAMES_NORMAL,
            'Wipe':            FRAMES_WIPE,
            'Cut':             FRAMES_CUT,
        }
        FRAMES = frame_budget.get(m, FRAMES_FAST)

        self._transition_frame = min(FRAMES, self._transition_frame + 1)
        t    = self._transition_frame / FRAMES   # linear 0 → 1
        # Ease-out quad (smooth deceleration)
        ease = 1.0 - (1.0 - t) ** 2

        # --- Per-mode state updates ---
        if m == 'Fade In':
            # Pure opacity: 0 → 255, no movement
            self._transition_alpha    = int(ease * 255)
            self._transition_offset_y = 0.0

        elif m == 'Slide Up':
            # Text rises smoothly from 40 px below its target position
            self._transition_alpha    = min(255, int(ease * 255))
            self._transition_offset_y = max(0.0, 40.0 * (1.0 - ease))

        elif m == 'Crossfade':
            # Fade in only — caller composes over old content
            self._transition_alpha = int(ease * 255)

        elif m == 'Flip':
            # Old line is cut instantly; only the NEW line animates in,
            # scaling vertically from a thin line (scaleY 0->1) around its own
            # centre. Fully opaque throughout — pure geometric, no fade.
            self._transition_scale_y = ease
            self._transition_alpha   = 255

        elif m == 'Squeeze':
            # Old line is cut instantly; only the NEW line animates in,
            # expanding upward from height=0 (its baseline).
            # No fade — fully opaque, pure geometric expansion.
            self._transition_scale_y = ease          # 0 → 1 (pure scaleY, no fade)
            self._transition_alpha   = 255

        elif m == 'Push Up':
            # Hard mechanical push: NEW text enters from BELOW at full opacity.
            # Large offset (full line height ~120 px) so it clearly slides in, not fades.
            # No alpha fade at all — pure positional entry.
            self._transition_alpha    = 255
            self._transition_offset_y = max(0.0, 120.0 * (1.0 - ease))

        elif m == 'Pop Bounce':
            # Spring overshoot: scaleY 0 → 1.25 → 1.0 with a real elastic tail.
            # Uses damped sine so the bounce is visible and settles cleanly.
            # Fully opaque from start (no fade confusion with Fade In).
            decay   = math.exp(-t * 4.5)
            spring  = 1.0 - decay * math.cos(t * math.pi * 3.5)
            self._transition_scale_y = max(0.0, spring)
            self._transition_alpha   = 255           # no alpha — pure scale bounce

        elif m == 'Left Right Slide':
            # Slides from ±full screen width — slow enough to feel like a real wipe.
            # Uses ease-out cubic (stronger deceleration) so the start is fast
            # and it coasts into place, unlike Slide Up's ease-out quad.
            ease_cubic = 1.0 - (1.0 - t) ** 3
            w = float(self.width()) or 800.0
            sign = 1 if self._transition_offset_x >= 0 else -1
            # Recompute from initial full-width each frame for accuracy
            initial_x = sign * w
            self._transition_offset_x = initial_x * (1.0 - ease_cubic)
            # Alpha: only the first 30% of travel — text is fully opaque by midway
            self._transition_alpha = min(255, int((t / 0.3) * 255))

        elif m == 'CRT TV':
            # Horizontal scanline expand: scaleX 0→1 (widens from centre)
            self._transition_scale_x = ease
            self._transition_alpha   = int(ease * 255)

        elif m == 'Wipe':
            # Clip-reveal wipe: expose text left-to-right via expanding clip rect.
            # Smoothstep easing: starts slow, accelerates through the middle, eases to finish.
            # This gives a deliberate "curtain pull" feel instead of an instant blink.
            ease_wipe = t * t * (3.0 - 2.0 * t)    # smoothstep — 0.0 (hidden) → 1.0 (revealed)
            self._transition_offset_x = ease_wipe
            self._transition_alpha    = 255          # no alpha — pure clip reveal

        elif m == 'Cut':
            # Hard cut: no fade, no movement, no easing — new line just appears.
            self._transition_alpha = 255

        else:  # 'Off' or unknown — instant
            self._transition_alpha = 255

        # --- Completion check ---
        done = (self._transition_frame >= FRAMES)
        if done:
            self._transition_timer.stop()
            self._transition_alpha    = 255
            self._transition_offset_y = 0.0
            self._transition_offset_x = 0.0
            self._transition_scale_y  = 1.0
            self._transition_scale_x  = 1.0
            self._transition_frame    = 0
            self._transition_new_line = 'none'
            self._transition_changed_slots = set()
            self._transition_flip_phase = 2
        self.update()

    def set_highlights(self, top_highlight: float, bottom_highlight: float):
        if abs(top_highlight - self._top_highlight) < 0.5 and abs(bottom_highlight - self._bottom_highlight) < 0.5:
            return  # walang pagbabago, huwag mag-repaint
        self._top_highlight = top_highlight
        self._bottom_highlight = bottom_highlight

        # Throttle highlight-only repaints to ~30 fps (every 33 ms).
        # Full repaints (line changes, state changes) still use update() directly.
        import time as _time
        _now = _time.monotonic()
        _last = getattr(self, '_hl_last_repaint', 0.0)
        if _now - _last >= 0.033:
            self._hl_last_repaint = _now
            self.update()

    def set_interlude_state(self, active: bool):
        if self.interlude_active != active:
            self.interlude_active = active
            # New interlude/instrumental starts -> give the lyrics a fresh random
            # color set so the next lines come back in different colors.
            if active and (self.random_highlight_enabled or self.random_base_enabled):
                self.randomize_song_color(avoid_repeat=True)
            self.update()

    def set_search_opacity(self, alpha: float):
        self._search_opacity = max(0.0, min(1.0, float(alpha)))
        self.update()

    def search_panel_global_rect(self) -> Optional[QRect]:
        if not self.search_active:
            return None
        r = getattr(self.overlay_renderer, '_last_search_rect', QRectF())
        if r.isEmpty():
            return None
        ir = r.toRect()
        return QRect(self.mapToGlobal(ir.topLeft()), ir.size())

    @staticmethod
    def _queue_chip_preview(code: str, title: str) -> str:
        clean = (title or "").strip()
        if not clean:
            return code.zfill(6)
        return clean[:6]

    def _start_queue_swap_fade(self):
        if not self.reservation_list or not any((t or "").strip() for t in self.reservation_titles):
            self._queue_swap_hold_timer.stop()
            self._queue_swap_show_title = False
            self._queue_swap_alpha = 1.0
            return
        if self._queue_swap_anim is not None:
            self._queue_swap_anim.stop()
            self._queue_swap_anim = None

        fade_out = QVariantAnimation(self)
        fade_out.setDuration(200)
        fade_out.setStartValue(1.0)
        fade_out.setEndValue(0.0)
        fade_out.setEasingCurve(QEasingCurve.InCubic)

        def _on_out_val(val):
            self._queue_swap_alpha = float(val)
            self.update()

        def _on_out_done():
            if self._queue_swap_anim is not fade_out:
                return
            self._queue_swap_show_title = not self._queue_swap_show_title
            fade_in = QVariantAnimation(self)
            fade_in.setDuration(200)
            fade_in.setStartValue(0.0)
            fade_in.setEndValue(1.0)
            fade_in.setEasingCurve(QEasingCurve.OutCubic)

            def _on_in_val(val):
                self._queue_swap_alpha = float(val)
                self.update()

            def _on_in_done():
                if self._queue_swap_anim is fade_in:
                    self._queue_swap_anim = None
                self._queue_swap_alpha = 1.0
                self.update()

            fade_in.valueChanged.connect(_on_in_val)
            fade_in.finished.connect(_on_in_done)
            self._queue_swap_anim = fade_in
            fade_in.start()

        fade_out.valueChanged.connect(_on_out_val)
        fade_out.finished.connect(_on_out_done)
        self._queue_swap_anim = fade_out
        fade_out.start()

    def set_queue(self, queue: List[str], total_count: int = None, selected_index: int = -1, selected_info: str = "", next_index: int = 0, titles: Optional[List[str]] = None):
        self.reservation_list = list(queue)
        self.reservation_titles = list(titles) if titles is not None else [""] * len(self.reservation_list)
        self.total_reservations = total_count if total_count is not None else len(queue)
        self.queue_selected_index = selected_index
        self.queue_selected_info = selected_info
        self.next_queue_index = next_index
        if not self.reservation_list or not any((t or "").strip() for t in self.reservation_titles):
            self._queue_swap_hold_timer.stop()
            if self._queue_swap_anim is not None:
                self._queue_swap_anim.stop()
                self._queue_swap_anim = None
            self._queue_swap_show_title = False
            self._queue_swap_alpha = 1.0
        elif not self._queue_swap_hold_timer.isActive():
            self._queue_swap_hold_timer.start()
        self.update()

    def set_credit_display(self, visible: bool, balance: int = 0):
        """Coin Mode credit pill: hidden entirely in Free Mode."""
        self.credit_visible = bool(visible)
        self.credit_balance = int(balance)
        self.update()

    def set_voucher_display(self, buffer: str, message: str = "", error: bool = False):
        """Feed the 'Enter Voucher' screen: the raw typed characters (NOT
        zero-padded like song codes) and an optional hint/error line."""
        self.voucher_buffer = buffer or ""
        self.voucher_message = message or ""
        self.voucher_error = bool(error)
        self.update()

    def set_idle_display(self, code: str, title: str, artist: str = ""):
        self.idle_song_code = code.zfill(6) if code else "000000"
        self.idle_song_title = title
        self.idle_song_artist = artist
        self.update()

    def set_remote_ip(self, ip, port):
        """Sets the IP and port to be displayed."""
        self.remote_ip = ip
        self.remote_port = port
        self.update() # Force repaint

    def set_playback_input_display(self, code: str, title: str, artist: str):
        self.playback_input_code = code
        self.playback_input_title = title
        self.playback_input_artist = artist
        self.update()

    def _cycle_idle_bottom_text(self):
        """Two-phase cycle for the bottom idle brand text:
        SHOW (idle_bottom_show_interval) -> BLANK (idle_bottom_blank_interval)
        -> next entry SHOW -> ... "cuts off blank" between each entry.
        """
        if self.ui_state != 'IDLE':
            return
        if not self.idle_bottom_texts:
            return
        if self.idle_bottom_blank:
            # Blank gap elapsed — reveal the next entry in the cycle.
            self.idle_bottom_blank = False
            self.idle_bottom_index = (self.idle_bottom_index + 1) % len(self.idle_bottom_texts)
            self.idle_bottom_timer.start(self.idle_bottom_show_interval)
        else:
            # Show period elapsed — cut to blank before the next entry.
            self.idle_bottom_blank = True
            self.idle_bottom_timer.start(self.idle_bottom_blank_interval)
        self.update()

    def _on_idle_gi_frame_changed(self):
        """Repaint only when the greeting image is actually visible (saves CPU)."""
        if (self.ui_state == 'IDLE'
                and self.idle_select_style == 'Minimal'
                and self.idle_greeting_image_enabled
                and self.minimal_greeting_layout not in ('Text Only',)):
            self.update()

    # -- Idle Greeting Image (By Folders) timer ----------------------------
    def _idle_gi_on_timer(self):
        if self._idle_gi_folder_visible:
            self._idle_gi_folder_visible = False
            self._idle_gi_timer.start(int(self.idle_greeting_image_hide_sec * 1000))
        else:
            self._idle_gi_folder_visible = True
            self._advance_idle_gi_folder()
            self._idle_gi_timer.start(int(self.idle_greeting_image_show_sec * 1000))
        self.update()

    def _advance_idle_gi_folder(self):
        if not self._idle_gi_folder_images:
            return
        if self._idle_gi_folder_current_movie:
            self._idle_gi_folder_current_movie.stop()
            self._idle_gi_folder_current_movie = None
        self._idle_gi_folder_current_pixmap = None
        self._idle_gi_folder_index = (self._idle_gi_folder_index + 1) % len(self._idle_gi_folder_images)
        path = self._idle_gi_folder_images[self._idle_gi_folder_index]
        if path.lower().endswith('.gif'):
                    m = QMovie(path)
                    m.setCacheMode(QMovie.CacheNone)   # saves RAM
                    m.frameChanged.connect(self._on_idle_gi_frame_changed)
                    m.start()
                    self._idle_gi_folder_current_movie = m
        else:
            self._idle_gi_folder_current_pixmap = QPixmap(path)

    def apply_idle_greeting_image_settings(self, settings: dict):
        enabled   = bool(settings.get('idle_greeting_image_enabled', False))
        mode      = settings.get('idle_greeting_image_mode', 'Single')
        path      = settings.get('idle_greeting_image_path', '')
        show_sec  = float(settings.get('idle_greeting_image_show_sec', 5))
        hide_sec  = float(settings.get('idle_greeting_image_hide_sec', 5))
        height_pct = int(settings.get('idle_greeting_image_height_pct', 25))
        align     = settings.get('idle_greeting_image_align', 'Center')

        changed = (
            enabled   != self.idle_greeting_image_enabled or
            mode      != self.idle_greeting_image_mode    or
            path      != self.idle_greeting_image_path    or
            show_sec  != self.idle_greeting_image_show_sec or
            hide_sec  != self.idle_greeting_image_hide_sec
        )

        self.idle_greeting_image_enabled    = enabled
        self.idle_greeting_image_mode       = mode
        self.idle_greeting_image_path       = path
        self.idle_greeting_image_show_sec   = show_sec
        self.idle_greeting_image_hide_sec   = hide_sec
        self.idle_greeting_image_height_pct = height_pct
        self.idle_greeting_image_align      = align

        if not changed:
            return

        # Stop and clear everything
        self._idle_gi_timer.stop()
        if self._idle_gi_movie:
            self._idle_gi_movie.stop()
            self._idle_gi_movie = None
        self._idle_gi_pixmap = None
        if self._idle_gi_folder_current_movie:
            self._idle_gi_folder_current_movie.stop()
            self._idle_gi_folder_current_movie = None
        self._idle_gi_folder_current_pixmap = None
        self._idle_gi_folder_images = []
        self._idle_gi_folder_index  = 0
        self._idle_gi_folder_visible = True

        if not enabled or not path:
            return

        if mode == 'Single':
            if os.path.isfile(path):
                if path.lower().endswith('.gif'):
                    m = QMovie(path)
                    m.setCacheMode(QMovie.CacheNone)   # saves RAM; frames decoded on the fly
                    # Only trigger a repaint when we are actually in minimal-idle
                    m.frameChanged.connect(self._on_idle_gi_frame_changed)
                    m.start()
                    self._idle_gi_movie = m
                else:
                    self._idle_gi_pixmap = QPixmap(path)

        elif mode == 'By Folders':
            if os.path.isdir(path):
                valid_exts = ('.png', '.jpg', '.jpeg', '.bmp', '.gif')
                self._idle_gi_folder_images = sorted([
                    os.path.join(path, f) for f in os.listdir(path)
                    if f.lower().endswith(valid_exts)
                ])
                if self._idle_gi_folder_images:
                    self._idle_gi_folder_index = -1
                    self._advance_idle_gi_folder()
                    self._idle_gi_folder_visible = True
                    self._idle_gi_timer.start(int(show_sec * 1000))

    def set_idle_greetings_list(self, main_text, g1, g2, interval_sec):
        """Kept name for backward compatibility with existing call sites.
        Greeting 1 / Greeting 2 are now static text drawn together on the
        idle screen (not cycled); `main_text` is ignored — the bottom brand
        text ("Select a Song" / "Megaoke") is its own independent cycle.
        `interval_sec` still controls how long each bottom entry is shown.
        """
        self.idle_greeting_1_text = (g1 or "").strip()
        self.idle_greeting_2_text = (g2 or "").strip()
        try:
            self.idle_bottom_show_interval = max(1000, int(interval_sec) * 1000)
            if self.idle_bottom_timer.isActive() and not self.idle_bottom_blank:
                self.idle_bottom_timer.setInterval(self.idle_bottom_show_interval)
        except:
            pass

    def set_countdown_state(self, state: str):
        if self.countdown_state != state:
            self.countdown_state = state
            if self.countdown_type == "Default (Color Text)":
                self.countdown_text = state
                if state == "4": self.countdown_color = QColor("#ef5350")
                elif state == "3": self.countdown_color = QColor("#ffa726")
                elif state == "2": self.countdown_color = QColor("#ffff00")
                elif state == "1": self.countdown_color = QColor("#42a5f5")
                elif state == "Go": self.countdown_color = QColor("#66bb6a")
                else: self.countdown_color = QColor("#ffff00")
            self.update()

    def set_metadata(self, metadata: dict):
        title = metadata.get('t', '') if metadata else ''
        lines = [ln.strip() for ln in title.split('/') if ln.strip()] if title else []
        singer = metadata.get('s', '').strip() if metadata else ''
        l = metadata.get('l', '').strip() if metadata else ''
        m = metadata.get('m', '').strip() if metadata else ''

        changed = (lines != self.metadata_title_lines) or (singer != self.metadata_singer) or (l != self.metadata_l) or (m != self.metadata_m)
        if changed:
            self.metadata_title_lines = lines
            self.metadata_singer = singer
            self.metadata_l = l
            self.metadata_m = m
            # Invalidate layout cache so draw_metadata_screen rebuilds it once
            self._metadata_layout_cache = None

    def _wrap_text_to_lines(self, text: str, font: QFont, max_width: float, max_lines: int = 2) -> List[str]:
        """Wraps text to fit within a max_width, limited by max_lines."""
        if not text:
            return []

        fm = QFontMetrics(font)
        words = text.split()
        lines = []
        current_line = []

        for word in words:
            # Check if adding the word to the current line exceeds max_wid
            test_line = " ".join(current_line + [word])

            if fm.horizontalAdvance(test_line) <= max_width:
                current_line.append(word)
            else:
                # If current_line is not empty, wrap the current line
                if current_line:
                    lines.append(" ".join(current_line))

                current_line = [word]

                # If we've reached the line limit, stop here
                if len(lines) >= max_lines:
                    current_line = [] # Discard the word that pushed it over the limit
                    break

        # Append the last accumulated line if it's not empty
        if current_line and len(lines) < max_lines:
            lines.append(" ".join(current_line))

        return lines[:max_lines] # Ensure final output respects max_lines

    def set_show_metadata(self, show: bool):
        if self.show_metadata != show:
            self.show_metadata = show
            self.update()
    
    def _advance_metadata_bg_folder(self):
        if not self.metadata_bg_folder_images: return
        self.metadata_bg_folder_index = (self.metadata_bg_folder_index + 1) % len(self.metadata_bg_folder_images)
        self.update()
        
    def set_idle_fonts_and_colors(self, settings: Dict):
        def to_qcolor(v, default):
            if isinstance(v, QColor): return v
            try: return QColor(v) if v is not None else default
            except: return default

        default_font_family = get_default_ui_font_family()
        self.info_playing_color = to_qcolor(settings.get('info_playing_color'), QColor("#00ff00"))
        self.info_next_color = to_qcolor(settings.get('info_next_color'), QColor("#ffff00"))
        self.idle_select_song_font_family = settings.get('idle_select_song_font_family', default_font_family)
        self.idle_song_code_font_family = settings.get('idle_song_code_font_family', default_font_family)
        self.idle_current_title_font_family = settings.get('idle_current_title_font_family', default_font_family)
        self.idle_queue_list_font_family = settings.get('idle_queue_list_font_family', default_font_family)
        self.idle_current_playback_font_family = settings.get('idle_current_playback_font_family', default_font_family)

        self.idle_text_font = QFont(self.idle_select_song_font_family, int(settings.get('idle_text_font_size', 72)), QFont.Bold)
        self.idle_greeting_font = QFont(self.idle_select_song_font_family, int(settings.get('idle_greeting_font_size', 50)), QFont.Bold)
        self.idle_greeting_gap = int(settings.get('idle_greeting_gap', 12))
        self.idle_bottom_text_gap = int(settings.get('idle_bottom_text_gap', 50))
        self.idle_code_font = QFont(self.idle_song_code_font_family, int(settings.get('idle_code_font_size', 60)), QFont.Bold)
        self.idle_title_font = QFont(self.idle_current_title_font_family, int(settings.get('idle_title_font_size', 40)), QFont.Bold)

        queue_font_size = int(settings.get('queue_font_size', 24))
        self.queue_font = QFont(self.idle_queue_list_font_family, queue_font_size, QFont.Bold)
        self.playback_input_font = QFont(self.idle_current_playback_font_family, queue_font_size, QFont.Bold)

        self.search_list_font_family = settings.get('search_list_font_family', default_font_family)
        self.search_list_font_size = int(settings.get('search_list_font_size', 24))
        self.search_font_row = QFont(self.search_list_font_family, self.search_list_font_size, QFont.Bold)

        self.idle_text_color = to_qcolor(settings.get('idle_text_color'), QColor("#ffffff"))
        self.idle_code_color = to_qcolor(settings.get('idle_code_color'), QColor("#ffffff"))
        self.idle_title_color = to_qcolor(settings.get('idle_title_color'), QColor("#ffffff"))
        self.queue_text_color = to_qcolor(settings.get('queue_text_color'), QColor("#ffff00"))

        self.show_reservation_queue = bool(settings.get('show_reservation_queue', True)) # <--- ADD THIS LINE
        self.queue_random_colors = bool(settings.get('queue_random_colors', False))
        self.current_title_color = to_qcolor(settings.get('current_title_color'), QColor("#ffa500"))

        self.playback_input_color = to_qcolor(settings.get('playback_input_color'), QColor("#ffffff"))
        self.show_playback_info = bool(settings.get('show_playback_info', True))
        self.show_top_icons = bool(settings.get('show_top_icons', True))
        self.song_outline_color = to_qcolor(settings.get('song_outline_color'), QColor("#000000"))
        self.song_code_outline_color = to_qcolor(settings.get('song_code_outline_color'), QColor("#000000"))
        self.song_title_outline_color = to_qcolor(settings.get('song_title_outline_color'), QColor("#000000"))
        self.queue_list_outline_color = to_qcolor(settings.get('queue_list_outline_color'), QColor("#000000"))
        self.current_title_outline_color = to_qcolor(settings.get('current_title_outline_color'), QColor("#000000"))
        self.current_playback_outline_color = to_qcolor(settings.get('current_playback_outline_color'), QColor("#000000"))
        self.idle_glow_enabled = bool(settings.get('idle_glow_enabled', False))
        self.queue_outline_thickness = int(settings.get('queue_outline_thickness', 2))
        self.idle_select_style = settings.get('idle_select_style', 'Default')
        self.minimal_pill_scale = float(settings.get('minimal_pill_scale_percent', 100)) / 100.0
        self.minimal_greeting_layout = settings.get('minimal_greeting_layout', 'Image Bottom, Text Center')

        self.metadata_title_align = settings.get('metadata_title_align', 'Center')
        self.metadata_singer_align = settings.get('metadata_singer_align', 'Center')

        self.show_metadata_info = bool(settings.get('show_metadata_info', True))
        self.metadata_info_align = settings.get('metadata_info_align', 'Bottom Center')
        self.metadata_info_color = to_qcolor(settings.get('metadata_info_color'), QColor("#ffffff"))
        self.metadata_info_outline_color = to_qcolor(settings.get('metadata_info_outline_color'), QColor("#000000"))
        self.metadata_info_glow = bool(settings.get('metadata_info_glow', False))
        self.metadata_info_outline_thickness = int(settings.get('metadata_info_outline_thickness', 2))

        def get_meta_font(family_key, size_key, bold=True):
            fam = settings.get(family_key, default_font_family)
            size = int(settings.get(size_key, 30))
            return QFont(fam, size, QFont.Bold if bold else QFont.Normal)

        self.metadata_title_font = get_meta_font('metadata_title_font_family', 'metadata_title_size')
        self.metadata_singer_font = get_meta_font('metadata_singer_font_family', 'metadata_singer_size')
        self.metadata_info_font = get_meta_font('metadata_info_font_family', 'metadata_info_size')

        self.metadata_title_outline_color = to_qcolor(settings.get('metadata_title_outline_color'), QColor("#000000"))
        self.metadata_singer_outline_color = to_qcolor(settings.get('metadata_singer_outline_color'), QColor("#000000"))
        self.metadata_title_color = to_qcolor(settings.get('metadata_title_color'), QColor("#ffffff"))
        self.metadata_singer_color = to_qcolor(settings.get('metadata_singer_color'), QColor("#ffff00"))

        self.metadata_title_outline_thickness = int(settings.get('metadata_title_outline_thickness', 3))
        self.metadata_singer_outline_thickness = int(settings.get('metadata_singer_outline_thickness', 2))
        self.metadata_title_random_colors = bool(settings.get('metadata_title_random_colors', False))
        self.metadata_title_glow = bool(settings.get('metadata_title_glow', False))
        self.metadata_singer_glow = bool(settings.get('metadata_singer_glow', False))
        self.metadata_title_glow_strength = int(settings.get('metadata_title_glow_strength', 5))
        self.metadata_singer_glow_strength = int(settings.get('metadata_singer_glow_strength', 5))

        self.metadata_title_pos_x = int(settings.get('metadata_title_pos_x', 0))
        self.metadata_title_pos_y = int(settings.get('metadata_title_pos_y', -60))
        self.metadata_singer_pos_x = int(settings.get('metadata_singer_pos_x', 0))
        self.metadata_singer_pos_y = int(settings.get('metadata_singer_pos_y', 0))

        new_bg_path = settings.get('metadata_bg_path', '')
        new_bg_type = settings.get('metadata_bg_type', 'Single Image/GIF') # Get Type

        # Reload if: path/type changed, OR the pixmap/movie was cleared externally
        # while the path is still set (defense-in-depth).
        _banner_missing = (
            new_bg_path and
            self.metadata_bg_pixmap is None and
            self.metadata_bg_movie is None and
            not self.metadata_bg_folder_images
        )
        if new_bg_path != self.metadata_bg_path or new_bg_type != self.metadata_bg_type or _banner_missing:
            self.metadata_bg_path = new_bg_path
            self.metadata_bg_type = new_bg_type
            
            # Reset all states
            self.metadata_bg_pixmap = None
            if self.metadata_bg_movie:
                self.metadata_bg_movie.stop()
                self.metadata_bg_movie = None
            self.metadata_bg_timer.stop()
            self.metadata_bg_folder_images = []

            if new_bg_path and os.path.exists(new_bg_path):
                # CASE 1: Folder Mode
                if self.metadata_bg_type == "Image Folder" and os.path.isdir(new_bg_path):
                    try:
                        valid_exts = ('.png', '.jpg', '.jpeg', '.bmp')
                        # Sort to ensure animation order (e.g. 001.png, 002.png)
                        self.metadata_bg_folder_images = sorted([
                            os.path.join(new_bg_path, f) for f in os.listdir(new_bg_path)
                            if f.lower().endswith(valid_exts)
                        ])
                        if self.metadata_bg_folder_images:
                            self.metadata_bg_folder_index = 0
                            # Start animation (100ms = 10fps, adjust if needed)
                            self.metadata_bg_timer.start(100) 
                    except Exception as e:
                        print(f"Error loading banner folder: {e}")

                # CASE 2: Single File Mode
                elif self.metadata_bg_type == "Single Image/GIF" and os.path.isfile(new_bg_path):
                    if new_bg_path.lower().endswith('.gif'):
                        self.metadata_bg_movie = QMovie(new_bg_path)
                        self.metadata_bg_movie.frameChanged.connect(lambda: self.update())
                        self.metadata_bg_movie.start()
                    else:
                        self.metadata_bg_pixmap = QPixmap(new_bg_path)

        prev_interlude_type = self.interlude_type
        self.interlude_type = settings.get('interlude_type', 'Text')
        self.interlude_custom_text = settings.get('interlude_text', 'Instrumental')

        new_interlude_path = settings.get('interlude_image_path', '')

        # When switching away from Image/GIF mode, tear down the old media so
        # draw_interlude doesn't keep rendering stale pixels while in Text mode.
        if prev_interlude_type in ("Image", "Image Folder") and self.interlude_type not in ("Image", "Image Folder"):
            if self.interlude_movie:
                self.interlude_movie.stop()
                self.interlude_movie = None
            self.interlude_pixmap = None
            self._cached_interlude_pixmap = None
            self._interlude_image_path = ""

        # Detect Folder Mode and Load Images
        if self.interlude_type == "Image Folder":
            if new_interlude_path != self.interlude_image_path or not self.interlude_folder_images:
                self.interlude_image_path = new_interlude_path
                self.interlude_folder_images = []
                self.interlude_folder_index = -1
                
                if os.path.exists(new_interlude_path) and os.path.isdir(new_interlude_path):
                    try:
                        valid_exts = ('.png', '.jpg', '.jpeg', '.bmp', '.gif')
                        files = sorted([os.path.join(new_interlude_path, f) for f in os.listdir(new_interlude_path) 
                                        if f.lower().endswith(valid_exts)])
                        self.interlude_folder_images = files
                    except Exception as e:
                        print(f"Error scanning interlude folder: {e}")
        
        # Standard Image Mode (Single File)
        # Only reload when the path actually changed — avoids re-creating QMovie
        # on every apply_settings call and prevents conflicts with preload_interlude_image.
        elif self.interlude_type == "Image":
            # Stop any previously running GIF first
            if self.interlude_movie:
                self.interlude_movie.stop()
                self.interlude_movie = None
            self.interlude_pixmap = None
            self._cached_interlude_pixmap = None

            self.interlude_image_path = new_interlude_path

            if self.interlude_image_path and os.path.exists(self.interlude_image_path):
                if self.interlude_image_path.lower().endswith('.gif'):
                    # GIF — drive repaints via frameChanged signal
                    self.interlude_movie = QMovie(self.interlude_image_path)
                    # Do NOT use CacheAll — it holds every decoded frame in RAM
                    self.interlude_movie.frameChanged.connect(lambda: self.update())
                    self.interlude_movie.start()
                else:
                    # Static image — load via preload_interlude_image (called by
                    # megaoke.apply_settings right after painter.apply_settings) so
                    # the pixmap is pre-scaled to the current widget size.  Set the
                    # path here; the actual QPixmap is created there.
                    self._interlude_image_path = self.interlude_image_path
        elif self.interlude_type != "Image":
            # Text mode — keep image_path in sync so the elif above triggers
            # correctly if the user later switches back to Image mode.
            self.interlude_image_path = new_interlude_path

        interlude_fam = settings.get('interlude_font_family', default_font_family)
        interlude_size = int(settings.get('interlude_font_size', 48))
        self.interlude_font = QFont(interlude_fam, interlude_size, QFont.Bold)
        self.interlude_text_color = to_qcolor(settings.get('interlude_color'), QColor("#ffffff"))

        self.interlude_outline_color = to_qcolor(settings.get('interlude_outline_color'), QColor("#000000"))
        self.interlude_glow_enabled = bool(settings.get('interlude_glow_enabled', False))
        self.interlude_glow_color = to_qcolor(settings.get('interlude_glow_color'), QColor("#ffffff"))

        self.random_highlight_enabled = bool(settings.get('random_highlight_enabled', False))
        self.random_base_enabled = bool(settings.get('random_base_enabled', False))
        self.random_outline_darker = bool(settings.get('random_outline_darker', False))
        if not self.random_base_enabled:
            self.random_base_color = None

        self.lyric_shadow_enabled = bool(settings.get('lyric_shadow_enabled', False))
        self.lyric_shadow_color = to_qcolor(settings.get('lyric_shadow_color'), QColor(0, 0, 0, 150))
        self.lyric_shadow_radius = int(settings.get('lyric_shadow_radius', 8))

        self.lyric_transition_mode = settings.get('lyric_transition_mode', 'Off')

        # Update Overlay Scale
        try:
            val = int(settings.get('overlay_scale_percent', 100))
            self.overlay_scale = max(0.1, val / 100.0)
        except:
            self.overlay_scale = 1.0

        self.overlay_ui_style = settings.get('overlay_ui_style', 'Default')

        # Update Greetings (static Greeting 1 / Greeting 2, each own color)
        g1 = settings.get('idle_greeting_1', '')
        g2 = settings.get('idle_greeting_2', '')
        interval = settings.get('idle_greeting_interval_sec', 5)
        self.set_idle_greetings_list("Select a Song", g1, g2, interval)
        self.idle_greeting_1_color = to_qcolor(settings.get('idle_greeting_1_color'), QColor("#ffffff"))
        self.idle_greeting_2_color = to_qcolor(settings.get('idle_greeting_2_color'), QColor("#ffffff"))

        # Score Customization
        self.score_container_scale = float(settings.get('score_container_size', 100)) / 100.0

        score_num_fam = settings.get('score_num_font_family', default_font_family)
        score_num_size = int(settings.get('score_num_size', 72))
        self.score_num_font = QFont(score_num_fam, score_num_size, QFont.Bold)
        self.score_num_color = to_qcolor(settings.get('score_num_color'), QColor("#ffffff"))
        self.score_num_glow_enabled = bool(settings.get('score_num_glow_enabled', True))
        self.score_num_glow_color = to_qcolor(settings.get('score_num_glow_color'), QColor("#ffffff"))
        self.score_num_glow_strength = int(settings.get('score_num_glow_strength', 6))
        self.score_num_outline_color = to_qcolor(settings.get('score_num_outline_color'), QColor("#000000"))
        self.score_num_outline_thickness = int(settings.get('score_num_outline_thickness', 4))

        score_greet_fam = settings.get('score_greeting_font_family', default_font_family)
        score_greet_size = int(settings.get('score_greeting_size', 24))
        self.score_greeting_font = QFont(score_greet_fam, score_greet_size)
        self.score_greeting_color = to_qcolor(settings.get('score_greeting_color'), QColor("#ffffff"))
        self.score_greeting_outline_color = to_qcolor(settings.get('score_greeting_outline_color'), QColor("#0000ff"))
        self.score_greeting_glow_enabled = bool(settings.get('score_greeting_glow_enabled', False))
        self.score_greeting_glow_color = to_qcolor(settings.get('score_greeting_glow_color'), QColor("#ffffff"))

        self.score_trophy_mode = settings.get('score_trophy_mode', 'Stars')
        self.score_trophy_color = to_qcolor(settings.get('score_trophy_color'), QColor("#ffd700"))
        self.score_trophy_size = int(settings.get('score_trophy_size', 32))
        self.score_trophy_align = settings.get('score_trophy_align', 'Bottom of Score')
        self.score_animation_timer = QTimer()
        self.score_animation_timer.setInterval(REFRESH_INTERVAL) # Align with global FPS
        self.score_start_time = time.time()

        # Score BG
        self.score_bg_mode = settings.get('score_bg_mode', 'Default')
        new_score_bg_path = settings.get('score_bg_image_path', '')

        # Check if path changed to reload assets
        if new_score_bg_path != self.score_bg_image_path:
            self.score_bg_image_path = new_score_bg_path

            # Clear existing assets
            self.score_bg_pixmap = None
            if self.score_bg_movie:
                self.score_bg_movie.stop()
                self.score_bg_movie = None

            if new_score_bg_path and os.path.exists(new_score_bg_path):
                if new_score_bg_path.lower().endswith('.gif'):
                    # Gif Loading Logic
                    self.score_bg_movie = QMovie(new_score_bg_path)
                    self.score_bg_movie.setCacheMode(QMovie.CacheAll)
                    self.score_bg_movie.frameChanged.connect(lambda: self.update())
                    self.score_bg_movie.start()
                else:
                    # Static Image Logic
                    self.score_bg_pixmap = QPixmap(new_score_bg_path)

        new_trophy_path = settings.get('score_trophy_image_path', '')
        if new_trophy_path != self.score_trophy_image_path:
            self.score_trophy_image_path = new_trophy_path
            # Reload pixmap if path changed
            if new_trophy_path and os.path.exists(new_trophy_path):
                self.score_trophy_pixmap = QPixmap(new_trophy_path)
            else:
                self.score_trophy_pixmap = None
        elif new_trophy_path and not self.score_trophy_pixmap and os.path.exists(new_trophy_path):
            # Retry loading if previously failed or init
            self.score_trophy_pixmap = QPixmap(new_trophy_path)

        # Idle Greeting Image
        self.apply_idle_greeting_image_settings(settings)

    def set_background_image(self, path):
        """Sets the background and clears cache to force a reload."""
        if path != self._last_bg_path:
            self._last_bg_path = path
            self._bg_cache = None  # Clear cache for the new image
            self.update()

    def set_background_images(self, paths: List[str], slideshow: bool, interval_sec: int, display_mode: str):
        self.bg_pixmaps = []
        self.bg_current_index = 0
        self.bg_slideshow = bool(slideshow)
        self.bg_display_mode = display_mode

        # --- [FIX START] ---
        # Force clear the internal cache so the new image is re-processed immediately
        self._bg_cache_pixmap = None
        self._bg_cache_key = None
        # --- [FIX END] ---

        try:
            self.bg_slideshow_interval_ms = max(1000, int(interval_sec) * 1000)
        except Exception:
            self.bg_slideshow_interval_ms = 5000

        for p in paths or []:
            try:
                if p and os.path.exists(p):
                    pm = QPixmap(p)
                    if not pm.isNull():
                        self.bg_pixmaps.append(pm)
            except Exception: pass

        if self.bg_slideshow and len(self.bg_pixmaps) > 1 and self.bg_type == "Background Image":
            self.bg_timer.start(self.bg_slideshow_interval_ms)
        else:
            self.bg_timer.stop()
            self.bg_current_index = 0

        self.update()

    def set_background_videos(self, paths: List[str], random_play: bool, display_mode: str):
        self.bg_video_paths = []
        self.bg_video_current_index = 0
        self.bg_video_random = random_play
        self.bg_display_mode = display_mode
        for p in paths or []:
            if p and os.path.exists(p):
                self.bg_video_paths.append(p)
        self.update()

    def _advance_bg(self):
        if not self.bg_pixmaps or self.bg_type != "Background Image": return
        self.bg_current_index = (self.bg_current_index + 1) % len(self.bg_pixmaps)
        self.update()

    def on_video_frame_ready(self, q_image: QImage):
        old = self.current_video_frame
        self.current_video_frame = QPixmap.fromImage(q_image)
        del old
        self._schedule_repaint() 

    def set_countdown_settings(self, settings: dict, cd_height: float):
        self.countdown_type = settings.get('countdown_type', 'Default (Color Text)')
        self.countdown_stacked_spacing = int(settings.get('countdown_stacked_spacing', 10))
        self.countdown_image_height = cd_height
        self.countdown_sprites = {}
        self.countdown_stacked_cache = []
        try:
            if self.countdown_type in ("Sprites (Individual Images)", "Sprites (Stacked)"):
                for state in ["4", "3", "2", "1", "Go"]:
                    key = f'countdown_sprite_{state.lower()}'
                    path = settings.get(key, '')
                    if path and os.path.exists(path):
                        self.countdown_sprites[state] = QPixmap(path)
                    else:
                        self.countdown_sprites[state] = None
                if self.countdown_type == "Sprites (Stacked)":
                    draw_order = ["Go", "1", "2", "3", "4"]
                    for state in draw_order:
                        pixmap = self.countdown_sprites.get(state)
                        if pixmap and not pixmap.isNull():
                            aspect = pixmap.width() / pixmap.height()
                            target_w = cd_height * aspect
                            self.countdown_stacked_cache.append( (pixmap, target_w) )
                        else:
                            self.countdown_stacked_cache.append( (None, cd_height) )
        except Exception:
            self.countdown_type = "Default (Color Text)"

    def set_paused(self, is_paused: bool, manual_trigger: bool = False):
        self.pause_mode = is_paused
        if is_paused:
            self.pause_visible = True
            self.pause_timer.stop()
        else:
            if manual_trigger:
                self.pause_visible = True
                self.pause_timer.start(1000)
            else:
                self.pause_visible = False
                self.pause_timer.stop()
        self.update()

    def _hide_pause_indicator(self):
        self.pause_visible = False
        self.update()

    def trigger_overlay(self, mode, value, min_v, max_v):
        self.overlay_active = True
        self.overlay_type = mode
        self.overlay_value = value
        self.overlay_min = min_v
        self.overlay_max = max_v
        self.overlay_timer.start(2000)
        if hasattr(self, 'overlay_renderer'):
            self.overlay_renderer.trigger(mode, value, min_v, max_v)
        self.update()

    def _hide_overlay(self):
        self.overlay_active = False
        self.update()

    # --- Search Overlay State Methods ---
    def set_search_state(self, active, mode, input_text, input_type, genre, results, selection, total, search_type="TITLE", sub_genre="Full Song"):
        if results is not self.search_data.get('results'):
            self._search_row_rects = []
            self.overlay_renderer._default._search_row_rects = []
            self.overlay_renderer._legacy._search_row_rects = []
            self.overlay_renderer.hide_touch_popup()
        self.search_active = active
        self.search_mode = mode
        self.search_data['input'] = input_text
        self.search_data['type'] = input_type
        self.search_data['genre'] = genre
        self.search_data['search_type'] = search_type
        self.search_data['sub_genre'] = sub_genre
        self.search_data['results'] = results # List of (code, title, artist)
        self.search_data['selection'] = selection
        self.search_data['total'] = total
        self.update()

    def set_4lines_data(self, lines_list, active_idx=-1):
        """
        lines_list: List of 4 tuples [(text, highlight, tag), ...]
        active_idx: The visual index (0-3) of the line currently being sung or about to start.
        """
        # Find which slot indices have new text content
        old_data = self.four_lines_data or []
        changed_slots = set()
        for i, item in enumerate(lines_list or []):
            old_text = old_data[i][0] if i < len(old_data) and old_data[i] else ""
            new_text = item[0] if item else ""
            if new_text != old_text:
                changed_slots.add(i)

        self.four_lines_data = lines_list
        self.active_line_index = active_idx

        if changed_slots and self.lyric_transition_mode != 'Off':
            # Snapshot old slot texts for Flip phase-1 (old text collapsing)
            self._flip_old_4lines_data = list(old_data) if old_data else []
            self._transition_changed_slots = changed_slots
            self._transition_alpha    = 0
            self._transition_frame    = 0
            # Resolve Random → pick a real mode for this transition
            _RANDOM_POOL = ['Fade In', 'Crossfade', 'Slide Up', 'Push Up', 'Wipe',
                            'Left Right Slide', 'Flip', 'Squeeze', 'Pop Bounce', 'CRT TV', 'Cut']
            m = random.choice(_RANDOM_POOL) if self.lyric_transition_mode == 'Random' else self.lyric_transition_mode
            self._active_transition_mode = m
            self._transition_offset_y = 120.0 if m == 'Push Up' else (40.0 if m == 'Slide Up' else 0.0)
            if m == 'Left Right Slide':
                self._transition_offset_x = float(self.width()) * self._transition_slide_dir
                self._transition_slide_dir *= -1
            elif m == 'Wipe':
                self._transition_offset_x = 0.0
                self._transition_wipe_dir = random.choice(['L2R', 'R2L', 'T2B', 'B2T'])
            else:
                self._transition_offset_x = 0.0
            self._transition_scale_y  = 0.0 if m in ('Flip', 'Squeeze', 'Pop Bounce') else 1.0
            self._transition_scale_x  = 0.0  if m == 'CRT TV' else 1.0
            self._transition_flip_phase = 2
            if not self._transition_timer.isActive():
                self._transition_timer.start()

        self.update()
        
    def paintEvent(self, e):
        painter = QPainter(self)

        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)

        w = float(self.width())
        h = float(self.height())

        self.draw_background(painter, w, h)
        self.draw_persistent_overlays(painter, w, h)

        if self.ui_state == 'SETUP':
            self.draw_setup_menu(painter, w, h)
        elif self.ui_state == 'SCORING':
            self.draw_score_screen(painter, w, h)
        elif self.ui_state == 'RANKING':
            self.draw_ranking_table(painter, w, h)

        # --- CLEAN INTERLUDE ---
        elif self.ui_state == 'PLAYING':
            # --- MODIFIED LOGIC START ---

            # Apply graphics fade-out opacity when Stop/Next fade is active.
            # Only the lyrics/metadata layer is affected; the background is drawn
            # above with full opacity and is not touched here.
            _apply_fadeout = self._fadeout_active and self._fadeout_alpha < 255
            if _apply_fadeout:
                painter.save()
                painter.setOpacity(self._fadeout_alpha / 255.0)

            # If in 4 Lines Mode, let the module handle the Clean Break internally.
            # Per-slot transition is applied inside draw_4lines_mode via _transition_changed_slots.
            if self.lyric_mode == '4 Lines':
                ui_painter_4lines.draw_4lines_mode(self, painter, w, h)

            # Fallback for Default Mode — transition is applied per-line inside
            # draw_lyrics_screen, so no wrapper needed here.
            else:
                if self.interlude_active:
                    self.draw_interlude(painter, w, h)
                else:
                    self.draw_lyrics_screen(painter, w, h)

            if _apply_fadeout:
                painter.restore()

            # Search icon stays available while a song is playing so the user
            # can jump back into search without waiting for the song to end.
            # Drawn outside the fadeout block so it doesn't dim/fade with the
            # lyrics during Stop/Next transitions.
            self._draw_playing_search_button(painter, w, h)
        # ---------------------------------------------

        elif self.ui_state == 'IDLE':
            if self.idle_mode == 'SELECT':
                self.draw_idle_select(painter, w, h)
            elif self.idle_mode == 'LOGO':
                self.draw_idle_logo(painter, w, h)
            elif self.idle_mode == 'NEW_SONGS':
                self.draw_new_songs(painter, w, h)

        if self.pause_visible:
            self.draw_pause_indicator(painter, w, h)

        if self.overlay_active:
            self.overlay_renderer.paint(painter, w, h)

        if self.mini_timer_visible and self.ui_state == 'PLAYING':
            self.draw_mini_timer(painter, w, h)
            
        self.draw_media_indicator(painter, w, h)

        if self.ui_state in ('IDLE', 'PLAYING') and not self.search_active:
            self._draw_credit_pill(painter, w, h)
        
        if self.search_active:
            painter.save()
            painter.setOpacity(getattr(self, '_search_opacity', 1.0))
            self.overlay_renderer.paint_search(painter, w, h)
            painter.restore()

        self.draw_overlay_info(painter)

        self.draw_skip_hold_indicator(painter, float(self.width()), float(self.height()))
        painter.end()


    # ── Touch / click handler called by main window's eventFilter ────────────
    def handle_search_click(self, x: float, y: float):
        """
        Called by the main window eventFilter when a mouse click lands on the
        painter area while search_active is True.
        Handles the search icon (tap-to-close), popup buttons, pill taps, and
        row taps.
        """
        or_ = self.overlay_renderer

        # Case 0: search icon tapped again while search is open — close it.
        # The icon itself isn't redrawn on top of the search overlay, but its
        # hit rect (set the last time the Idle/Playing screen drew it) is
        # still valid screen real-estate, so treat a tap there as "close".
        from PyQt5.QtCore import QPointF
        pt = QPointF(x, y)
        if self._idle_search_btn_rect is not None and self._idle_search_btn_rect.contains(pt):
            self.song_action_requested.emit("EXIT_SEARCH", "")
            return
        if self._playing_search_btn_rect is not None and self._playing_search_btn_rect.contains(pt):
            self.song_action_requested.emit("EXIT_SEARCH", "")
            return

        # Case 1: popup is visible — resolve button hit
        if or_.touch_popup_active:
            action = or_.hit_test_popup_button(x, y)
            if action == "CANCEL" or action is None:
                or_.hide_touch_popup()
                return
            code = or_._touch_popup_song.get("code", "") if or_._touch_popup_song else ""
            if code:
                or_.hide_touch_popup()
                self.song_action_requested.emit(action, str(code))
            return

        # Case 2: pill tap — cycle the filter value, or exit search if the
        # "Exit" hint column (mirrors the Esc key) was tapped.
        pill_key = or_.hit_test_pill(x, y)
        if pill_key == 'exit':
            self.song_action_requested.emit("EXIT_SEARCH", "")
            return
        if pill_key is not None:
            self.song_action_requested.emit("PILL_CYCLE", pill_key)
            return

        # Case 3: no popup — tap a row to open popup
        row_idx = or_.hit_test_search_row(x, y)
        if row_idx is not None:
            results = self.search_data.get("results", [])
            if 0 <= row_idx < len(results):
                item = results[row_idx]
                code   = str(item[0]) if len(item) > 0 else ""
                title  = str(item[1]) if len(item) > 1 else ""
                artist = str(item[2]) if len(item) > 2 else ""
                self.search_data["selection"] = row_idx
                self.search_row_selected.emit(row_idx)
                or_.show_touch_popup({"code": code, "title": title, "artist": artist})
            return

        # Case 4: click outside the search panel dismisses search
        sr = getattr(or_, '_last_search_rect', QRectF())
        if not sr.isEmpty() and not sr.contains(pt):
            self.song_action_requested.emit("EXIT_SEARCH", "")

    # ── Mouse wheel scroll for the search list ──────────────────────────────
    def handle_search_scroll(self, delta_rows: int):
        """
        Called by the main window's wheelEvent / touch handler when the search
        overlay is visible.  delta_rows > 0 = scroll down, < 0 = scroll up.
        """
        if not self.search_active:
            return
        self.overlay_renderer.scroll_search(delta_rows)

    # ── Ranking screen click — hit-test Clear Ranking button ─────────────────
    def handle_ranking_click(self, x: float, y: float):
        """Called by the main window eventFilter when a click lands during RANKING state."""
        if self._ranking_clear_btn_rect is None:
            return
        from PyQt5.QtCore import QPointF
        if self._ranking_clear_btn_rect.contains(QPointF(x, y)):
            self.clear_ranking_requested.emit()


    # --- Draw Search Overlay ---
    def draw_search_overlay(self, painter: QPainter, w: float, h: float):
        # 1. Determine dimensions (Responsive)
        is_playing_mode = self.show_lyrics or (self.search_mode != 'IDLE_LARGE')

        # Fixed horizontal margin (50px on each side)
        margin_x = 50.0
        available_visual_w = w - (margin_x * 2)
        min_logical_w = 300.0

        # Dynamic Scaling to Fit Margins
        effective_scale = self.overlay_scale
        if (min_logical_w * effective_scale) > available_visual_w:
            effective_scale = available_visual_w / min_logical_w

        # Logical box width based on effective scale
        box_w = available_visual_w / effective_scale

        # Dynamic top margin (10% of screen height)
        start_y = h * 0.10

        if not is_playing_mode:
            # IDLE MODE (Large)
            box_h = h - start_y - (h * 0.05)
            bg_color = QColor(20, 20, 20, 240)
            rows_visible = 10

            # Standard Sizes
            header_height = 80
            footer_height = 60
            padding_top = 20
            elem_h = 60 # Input/Pill height

            # Use cached Large Fonts
            head_font = self.search_head_font_large
            footer_font = self.search_footer_font_large
            icon_font = self.search_icon_font_large
        else:
            # PLAYING/COMPACT MODE
            box_h = (h * PLAYBACK_PANEL_HEIGHT) / effective_scale
            bg_color = PANEL_BACKGROUND
            rows_visible = 5

            # Compact Sizes
            header_height = 50
            footer_height = 40
            padding_top = 10
            elem_h = 40

            # Use cached Small Fonts
            head_font = self.search_head_font_small
            footer_font = self.search_footer_font_small
            icon_font = self.search_icon_font_small

        # Use cached dynamic font
        row_font = self.search_font_row

        # Center logically
        box_x = (w - (box_w * effective_scale)) / 2  # Visual Center

        # We want Visual Box to start at margin_x
        visual_box_x = margin_x
        visual_box_y = start_y

        # Logical Box dimensions are (box_w, box_h)
        rect = QRectF(0, 0, box_w, box_h) # Local coords

        painter.save()
        # Move to top-left of visual position
        painter.translate(visual_box_x, visual_box_y)
        # Apply scale
        painter.scale(effective_scale, effective_scale)
        # Now drawing at (0,0) inside the scaled context corresponds to visual (visual_box_x, visual_box_y)

        # Adjust internal variables to be relative to (0,0) of the box
        local_x = 0
        local_y = 0

        # 3. Draw Background & Frame (Direct Drawing)
        painter.setBrush(QBrush(bg_color))
        painter.setPen(QPen(Qt.white, 3))
        painter.drawRoundedRect(rect, 10, 10)

        # 4. Header
        header_y = local_y + padding_top

        painter.setFont(head_font)
        painter.setPen(Qt.white)
        # Search Label
        search_label_w = 220 # Slightly adjusted
        painter.drawText(QRectF(local_x + 30, header_y, search_label_w, elem_h), Qt.AlignLeft | Qt.AlignVCenter, "🔍 Search")

        # Input Box
        right_edge = local_x + box_w - 20
        # Dynamic input width: 35% but clamp max/min
        input_w = max(150.0, box_w * 0.35)
        input_x = right_edge - input_w
        input_rect = QRectF(input_x, header_y, input_w, elem_h)

        painter.setBrush(QColor(60, 60, 60))
        painter.setPen(QPen(Qt.white, 2))
        painter.drawRoundedRect(input_rect, 5, 5)

        # Input Text
        painter.setPen(Qt.white)
        inp_text = self.search_data['input'] + "|"
        painter.drawText(input_rect.adjusted(10, 0, -10, 0), Qt.AlignLeft | Qt.AlignVCenter, inp_text)

        # Pills - Dynamic Resizing
        spacing = 10

        # Calculate available space for pills
        start_pills_x = local_x + 30 + search_label_w + spacing
        end_pills_x = input_x - spacing
        available_w = end_pills_x - start_pills_x

        if available_w > 50:
            # Desired widths
            desired_fs_w = 180.0
            desired_title_w = 150.0
            # Genre takes remainder, but we want minimums

            # If constrained, scale down
            min_total = desired_fs_w + desired_title_w + 100.0 + (2 * spacing)

            if available_w < min_total:
                # Tight space: distribute proportionally
                avail_content = available_w - (2 * spacing)
                fs_w = avail_content * 0.40
                title_w = avail_content * 0.35
                genre_w = avail_content * 0.25
            else:
                # Ample space: Use fixed for Title/FS, Genre expands
                fs_w = desired_fs_w
                title_w = desired_title_w
                genre_w = available_w - fs_w - title_w - (2 * spacing)

            # Draw Sub-Genre (Green) - Right aligned to input
            fs_x = end_pills_x - fs_w
            fs_rect = QRectF(fs_x, header_y, fs_w, elem_h)
            self._draw_pill_scaled(painter, fs_rect, self.search_data['sub_genre'], QColor("#388E3C"), head_font)

            # Draw Search Type (Red)
            title_x = fs_x - spacing - title_w
            title_rect = QRectF(title_x, header_y, title_w, elem_h)
            self._draw_pill_scaled(painter, title_rect, self.search_data['search_type'], QColor("#D32F2F"), head_font)

            # Draw Genre/Country (Blue)
            genre_rect = QRectF(start_pills_x, header_y, genre_w, elem_h)
            self._draw_pill_scaled(painter, genre_rect, self.search_data['genre'], QColor("#1976D2"), head_font)

            # Store screen-coord pill rects for click hit-testing
            # (painter is currently in scaled+translated context; convert to screen)
            def _to_screen(r):
                return QRectF(
                    visual_box_x + r.x() * effective_scale,
                    visual_box_y + r.y() * effective_scale,
                    r.width()  * effective_scale,
                    r.height() * effective_scale,
                )
            self._last_pill_rects = {
                'sub_genre':   _to_screen(fs_rect),
                'search_type': _to_screen(title_rect),
                'genre':       _to_screen(genre_rect),
            }
        else:
            self._last_pill_rects = {}

        # 5. List Items
        # Footer Y relative to local
        footer_y = local_y + box_h - footer_height - 5

        list_y = header_y + header_height + 5
        list_h = footer_y - list_y - 5
        row_h = list_h / rows_visible

        results = self.search_data['results']
        sel_idx = self.search_data['selection']

        # Sliding window shared with ui_overlays (same state in search_data['start'])
        from megaoke.ui.overlays import search_window_start
        start_idx = search_window_start(self.search_data, len(results), rows_visible)

        visible_items = results[start_idx : start_idx + rows_visible]

        # Use the dynamic font calculated above
        painter.setFont(row_font)
        fm = QFontMetrics(row_font)

        # Dynamic Column dimensions
        col_code_w = max(100.0, box_w * 0.12) # Min 100px or 18%
        col_artist_w = max(150.0, box_w * 0.35) # Min 150px or 35%

        # Adjust title width to account for the new Pill indicator
        pill_w = 60.0
        pill_gap = 10.0
        col_title_w = max(50.0, box_w - col_code_w - col_artist_w - 40 - pill_w - pill_gap)

        # Clip to list area to prevent bleeding
        painter.save()
        painter.setClipRect(QRectF(local_x, list_y, box_w, list_h))

        self._search_row_rects = []
        for i, item in enumerate(visible_items):
            current_idx = start_idx + i
            rx = int(local_x)
            ry = int(list_y + (i * row_h))
            rw = int(box_w)
            rh = int(row_h)
            self._search_row_rects.append((current_idx, painter.worldTransform().mapRect(
                QRectF(rx, ry, rw, rh))))

            # Highlight
            if current_idx == sel_idx:
                # 1. Fill the background with Permanent RED
                painter.fillRect(rx + 2, ry + 2, rw - 4, rh - 4, QColor(220, 0, 33))

                # 2. Set Pen for White Border
                painter.setPen(QPen(QColor("white"), 3))

                # 3. IMPORTANT FIX: Tanggalin ang fill para hindi matakpan ang Red
                painter.setBrush(Qt.NoBrush)

                # 4. Draw the Border
                painter.drawRect(rx + 2, ry + 2, rw - 4, rh - 4)

            elif i % 2 == 1:
                painter.fillRect(rx, ry, rw, rh, QColor(255, 255, 255, 20))

            text_y = int(ry + rh/2 + (fm.ascent() / 2) - 2)

            # Prepare Text
            str_code = str(item[0])
            str_title = str(item[1])
            str_artist = str(item[2])

            # --- FIX: Define s_type and Pill Rect ---
            s_type = str(item[3]).lower() if len(item) > 3 else 'midi'

            # Positions
            x_code = rx + 20

            # Insert Pill Logic here:
            # Title starts AFTER the pill
            x_pill = rx + col_code_w
            x_title = x_pill + pill_w + pill_gap
            x_artist = rx + rw - col_artist_w - 20

            elided_title = fm.elidedText(str_title, Qt.ElideRight, int(col_title_w))
            elided_artist = fm.elidedText(str_artist, Qt.ElideRight, int(col_artist_w))

            # --- DRAW PILL with FIXED COLORS ---
            pill_h = 22
            pill_y = ry + (rh - pill_h) / 2
            pill_rect = QRectF(x_pill, pill_y, pill_w, pill_h)

            # Determine Color & Text based on Type
            # MIDI = Cyan/Blue
            # MP3 (Non-User) = Red
            # MP3 (User) = Green
            # MTV (User) = Yellow

            if s_type == 'user_mtv':
                pill_color = QColor("#FFEB3B") # Yellow
                pill_text = "MTV"
                pill_text_color = QColor("black") # Black text for visibility on yellow
            elif s_type == 'user_mp3':
                pill_color = QColor("#4CAF50") # Green
                pill_text = "MP3"
                pill_text_color = QColor("white")
            elif s_type == 'mp3':
                pill_color = QColor("#F44336") # Red
                pill_text = "MP3"
                pill_text_color = QColor("white")
            elif s_type == 'mtv':
                pill_color = QColor("#FF9800") # Orange (Fallback for standard MTV)
                pill_text = "MTV"
                pill_text_color = QColor("white")
            else: # MIDI
                pill_color = QColor("#00bcd4") # Cyan
                pill_text = "MIDI"
                pill_text_color = QColor("white")

            # Draw Pill Background
            painter.setBrush(pill_color)
            painter.setPen(Qt.NoPen)
            painter.drawRoundedRect(pill_rect, 6, 6)

            # Draw Pill Text
            painter.save()
            pill_font = QFont(row_font)
            pill_font.setPointSizeF(max(8, row_font.pointSizeF() * 0.6))
            painter.setFont(pill_font)
            painter.setPen(pill_text_color)
            painter.drawText(pill_rect, Qt.AlignCenter, pill_text)
            painter.restore()

            painter.setFont(row_font)

            # Restore settings for main text to prevent highlight color bleeding
            painter.setPen(QColor("black"))
            painter.drawText(int(x_code + 2), text_y + 2, str_code)
            painter.drawText(int(x_title + 2), text_y + 2, elided_title)
            painter.drawText(int(x_artist + 2), text_y + 2, elided_artist)

            # --- LOGIC START: Draw Main Text ---
            is_selected = (current_idx == sel_idx)

            # Define exact colors for selected vs unselected
            if is_selected:
                # SELECTED: All White (or your preferred highlight color)
                col_code = Qt.white
                col_title = Qt.white
                col_artist = Qt.white
            else:
                # UNSELECTED: Distinct colors per column
                col_code = QColor("#FFD700")   # Gold for Number
                col_title = Qt.white           # White for Title
                col_artist = QColor("#69F0AE") # Greenish for Artist

            # 1. Draw Code
            painter.setPen(col_code)
            painter.drawText(int(x_code), text_y, str_code)

            # 2. Draw Title
            painter.setPen(col_title)
            painter.drawText(int(x_title), text_y, elided_title)

            # 3. Draw Artist
            painter.setPen(col_artist)
            painter.drawText(int(x_artist), text_y, elided_artist)

            # Foreground Text (Ensure this is always reset)
            # Use distinct colors for unselected rows, Pure White for selected row
            is_selected = (current_idx == sel_idx)

            col_code = Qt.white if is_selected else QColor("#FFD700") # Gold if not selected
            col_title = Qt.white # Always white for title
            col_artist = Qt.white if is_selected else QColor("#69F0AE") # Greenish if not selected

            painter.setPen(col_code)
            painter.drawText(int(x_code), text_y, str_code)

            painter.setPen(col_title)
            painter.drawText(int(x_title), text_y, elided_title)

            painter.setPen(col_artist)
            painter.drawText(int(x_artist), text_y, elided_artist)

            # Foreground Text
            painter.setPen(QColor("#FFD700") if current_idx != sel_idx else Qt.white)
            painter.drawText(int(x_code), text_y, str_code)

            painter.setPen(Qt.white)
            painter.drawText(int(x_title), text_y, elided_title)

            painter.setPen(QColor("#69F0AE") if current_idx != sel_idx else Qt.white)
            painter.drawText(int(x_artist), text_y, elided_artist)

        painter.restore() # End Clip

        # 6. Footer
        # Count Box
        c_h = footer_height - 10
        c_rect = QRectF(local_x + 20, footer_y, 180, c_h)
        painter.setBrush(QColor(80, 80, 80))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(c_rect, 5, 5)

        count_str = f"{sel_idx + 1}/{self.search_data['total']}"

        # Use cached small font for footer text
        painter.setFont(self.search_font_small)

        painter.setPen(Qt.white)
        painter.drawText(c_rect, Qt.AlignCenter, count_str)

        # Controls
        start_x_controls = c_rect.right() + 20
        available_w_controls = (local_x + box_w) - start_x_controls - 20

        controls = [
            ("F5", "Country"), ("F6", "Type"), ("↔", "Genre"),
            ("F8", "Play"), ("ENTER", "Reserve"),
            ("Esc", "Exit"), ("F12", "Legacy Songlist")
        ]
        num_controls = len(controls)
        col_width = available_w_controls / num_controls

        text_h = footer_height * 0.4
        icon_h = footer_height * 0.4

        for i, (icon, text) in enumerate(controls):
            center_x = start_x_controls + (i * col_width) + (col_width / 2)

            painter.setPen(QColor("#B0BEC5"))
            painter.setFont(footer_font)
            painter.drawText(QRectF(center_x - (col_width/2), footer_y, col_width, text_h), Qt.AlignCenter, text)

            painter.setPen(Qt.white)
            painter.setFont(icon_font)
            painter.drawText(QRectF(center_x - (col_width/2), footer_y + text_h, col_width, icon_h), Qt.AlignCenter, icon)

        painter.restore() # End Scale

    def _draw_pill_scaled(self, painter, rect, text, color, font=None):
        painter.setBrush(color)
        painter.setPen(QPen(Qt.white, 2))
        painter.drawRoundedRect(rect, 20, 20)
        painter.setPen(Qt.white)

        use_font = font if font else self.search_font_header
        s_font, _, _ = self.scaled_font_for_text(text, use_font, rect.width() - 20)
        painter.setFont(s_font)
        painter.drawText(rect, Qt.AlignCenter, text)

    def draw_skip_hold_indicator(self, painter, w, h):
        remaining = getattr(self, 'skip_hold_remaining', 0)
        if remaining <= 0:
            return
        painter.save()
        rect = QRectF(w*.5-190, 8, 380, 44)
        painter.setPen(Qt.NoPen)
        painter.setBrush(PANEL_BACKGROUND)
        painter.drawRoundedRect(rect, 8, 8)
        painter.setPen(QColor('#ffffff'))
        painter.setFont(QFont('Segoe UI', 15, QFont.Bold))
        painter.drawText(rect, Qt.AlignCenter, f'Skip in {remaining:.1f}s · release to cancel')
        painter.restore()

    def draw_pause_indicator(self, painter: QPainter, w: float, h: float):
        x = 40.0
        text = 'PAUSED' if self.pause_mode else 'PLAY'
        box_w = max(280.0, float(QFontMetrics(self.pause_font).horizontalAdvance(text)) + 96.0)
        box_h = 60.0
        # Scaling around the badge centre must not pull it up over the queue.
        y = max(110.0, getattr(self, '_persistent_overlay_bottom', 96.0) + 12.0)
        y += box_h * (self.overlay_scale - 1.0) / 2.0
        rect = QRectF(x, y, box_w, box_h)

        # Apply Scale
        pivot_x = x + box_w / 2
        pivot_y = y + box_h / 2
        painter.save()
        painter.translate(pivot_x, pivot_y)
        painter.scale(self.overlay_scale, self.overlay_scale)
        painter.translate(-pivot_x, -pivot_y)
        self._pause_indicator_rect = painter.worldTransform().mapRect(rect)

        if self.pause_mode:
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0, QColor(200, 0, 0, 240))
            bg_grad.setColorAt(1, QColor(100, 0, 0, 240))
            text = "PAUSED"
        else:
            bg_grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            bg_grad.setColorAt(0, QColor(0, 200, 0, 240))
            bg_grad.setColorAt(1, QColor(0, 100, 0, 240))
            text = "PLAY"

        painter.save()
        painter.setBrush(QBrush(bg_grad))
        painter.setPen(QPen(Qt.white, 2))
        painter.drawRoundedRect(rect, 8, 8)

        logo_rect = QRectF(x + 15, y + 10, 40, 40)
        painter.setBrush(Qt.white)
        painter.setPen(Qt.NoPen)

        if self.pause_mode:
            bar_w = 10
            bar_h = 30
            painter.drawRoundedRect(QRectF(logo_rect.x(), logo_rect.y() + 5, bar_w, bar_h), 2, 2)
            painter.drawRoundedRect(QRectF(logo_rect.x() + 20, logo_rect.y() + 5, bar_w, bar_h), 2, 2)
        else:
            path = QPainterPath()
            p1 = QPointF(logo_rect.x() + 5, logo_rect.y() + 5)
            p2 = QPointF(logo_rect.x() + 5, logo_rect.bottom() - 5)
            p3 = QPointF(logo_rect.right() - 5, logo_rect.center().y())
            path.moveTo(p1)
            path.lineTo(p2)
            path.lineTo(p3)
            path.closeSubpath()
            painter.drawPath(path)

        text_rect = QRectF(x + 60, y, box_w - 70, box_h)
        painter.setFont(self.pause_font)
        painter.setPen(Qt.white)
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.restore()
        painter.restore() # Restore scale

    def draw_status_bar(self, painter: QPainter, w: float, h: float):
        bar_w = w * 0.5
        bar_h = 60.0
        bar_x = (w - bar_w) / 2
        bar_y = h * 0.10

        # Apply Scale
        pivot_x = w / 2
        pivot_y = bar_y + bar_h / 2
        painter.save()
        painter.translate(pivot_x, pivot_y)
        painter.scale(self.overlay_scale, self.overlay_scale)
        painter.translate(-pivot_x, -pivot_y)

        # Prepare overlay rectangles
        full_rect = QRectF(bar_x, bar_y, bar_w, bar_h)
        label_w = 260.0
        label_rect = QRectF(bar_x, bar_y, label_w, bar_h)
        track_rect = QRectF(bar_x + label_w, bar_y, bar_w - label_w, bar_h)

        painter.setFont(self.overlay_font)
        painter.setPen(Qt.white)

        icon_sym = ""
        text_str = self.overlay_type

        if self.overlay_type == "VOLUME": icon_sym = "🔊"
        elif self.overlay_type == "KEY": icon_sym = "♭/♯"
        elif self.overlay_type == "TEMPO": icon_sym = "⏱"
        elif self.overlay_type == "MELODY": icon_sym = "♫"
        elif self.overlay_type == "MPX":
            text_str = "AUDIO" # Override label text for MPX
            icon_sym = "🎧"
        elif self.overlay_type == "MODE":
            icon_sym = "🔁"
        elif self.overlay_type == "LINK":
            icon_sym = "📡"

        # Special-case all background/camera overlays: show as a single
        # coloured rectangle with text — no progress bar.
        _is_bg_type = (self.overlay_type == "BGV" or
                       "BGV" in self.overlay_type or "BG" in self.overlay_type or
                       "CAM" in self.overlay_type or self.overlay_type.startswith("📷"))
        if _is_bg_type:
            grad = QLinearGradient(full_rect.topLeft(), full_rect.bottomLeft())
            grad.setColorAt(0, QColor("#ff9800"))
            grad.setColorAt(1, QColor("#f57c00"))
            painter.setBrush(QBrush(grad))
            painter.setPen(QPen(Qt.black, 2))
            painter.drawRoundedRect(full_rect, 6, 6)
            try:
                val = str(self.overlay_value).strip()
                val_upper = val.upper()
                if "CAMERA" in val_upper or "CAM" in val_upper:
                    emoji = "📷"
                elif "SOLID" in val_upper or "COLOR" in val_upper:
                    emoji = "🎨"
                elif "IMAGE" in val_upper or "IMG" in val_upper:
                    emoji = "🖼"
                else:
                    emoji = "🎥"
                display_label = f"{emoji} BGV {val}"
            except Exception:
                display_label = "🎥 BGV"
            painter.setPen(Qt.white)
            painter.drawText(full_rect, Qt.AlignCenter, display_label)
            painter.restore()
            return

        # Non-BGV overlays: draw label (red) and track (blue)
        grad = QLinearGradient(label_rect.topLeft(), label_rect.bottomLeft())
        grad.setColorAt(0, QColor("#d32f2f"))
        grad.setColorAt(1, QColor("#b71c1c"))
        painter.setBrush(QBrush(grad))
        painter.setPen(QPen(Qt.black, 2))
        painter.drawRoundedRect(label_rect, 5, 5)

        painter.setPen(Qt.white)
        if self.overlay_type == "MPX 🎶":
            text_display = "AUDIO 🎧"
        else:
            text_display = f"{text_str} {icon_sym}"
        painter.drawText(label_rect, Qt.AlignCenter, text_display)

        painter.setBrush(QBrush(QColor(0, 100, 255, 100)))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(track_rect, 5, 5)

        painter.setPen(QPen(Qt.black, 1))
        padding_x = 10
        avail_w = track_rect.width() - (2 * padding_x)
        start_x = track_rect.x() + padding_x
        oval_y = bar_y + 10
        oval_h = bar_h - 20

        # <--- [FIX 2] Added "SERVER" to this check so it draws Text instead of Bar
        if self.overlay_type == "MPX" or self.overlay_type == "MODE" or self.overlay_type == "LINK":
            # Draw the text value
            text_val = str(self.overlay_value)

            painter.setPen(Qt.white)
            painter.setFont(self.overlay_font)
            painter.drawText(track_rect, Qt.AlignCenter, text_val)

        elif self.overlay_type == "KEY":
            steps = 17
            oval_w = (avail_w / steps) - 4
            current_idx = self.overlay_value + 8
            for i in range(steps):
                ox = start_x + i * (oval_w + 4)
                if i == 8:
                    fill_col = QColor("#00e676") if i == current_idx else QColor("#1b5e20")
                else:
                    if i == current_idx: fill_col = QColor("#ff1744")
                    else: fill_col = QColor("#ffeb3b")
                painter.setBrush(QBrush(fill_col))
                painter.drawRoundedRect(QRectF(ox, oval_y, oval_w, oval_h), 5, 5)

        elif self.overlay_type == "TEMPO":
            steps = 17
            oval_w = (avail_w / steps) - 4
            current_idx = self.overlay_value + 8
            for i in range(steps):
                ox = start_x + i * (oval_w + 4)
                if i == current_idx:
                     if i == 8: fill_col = QColor("#00e676")
                     elif i < 8: fill_col = QColor("#2979ff")
                     else: fill_col = QColor("#ff1744")
                else:
                     if i == 8: fill_col = QColor("#1b5e20")
                     else: fill_col = QColor("#fdd835")
                painter.setBrush(QBrush(fill_col))
                painter.drawRoundedRect(QRectF(ox, oval_y, oval_w, oval_h), 5, 5)

        elif self.overlay_type == "MELODY":
            steps = 8
            oval_w = (avail_w / steps) - 4
            active_level = int(self.overlay_value)
            for i in range(steps):
                ox = start_x + i * (oval_w + 4)
                if i < active_level:
                    hue = 120 + (i * 15)
                    fill_col = QColor.fromHsv(int(hue), 255, 255)
                else:
                    fill_col = QColor("#424242")
                painter.setBrush(QBrush(fill_col))
                painter.drawRoundedRect(QRectF(ox, oval_y, oval_w, oval_h), 5, 5)

        else:
            steps = 20
            oval_w = (avail_w / steps) - 4
            # Safely convert overlay_value to a numeric percentage between overlay_min and overlay_max
            try:
                val = float(self.overlay_value)
            except Exception:
                # Non-numeric values (e.g. folder names) -> treat as 0
                val = float(self.overlay_min or 0)

            try:
                min_v = float(self.overlay_min)
            except Exception:
                min_v = 0.0
            try:
                max_v = float(self.overlay_max)
            except Exception:
                max_v = 100.0

            if max_v == min_v:
                pct = 0.0
            else:
                pct = (val - min_v) / (max_v - min_v)

            pct = max(0.0, min(1.0, pct))
            fill_count = int(pct * steps)

            for i in range(steps):
                ox = start_x + i * (oval_w + 4)
                if i < fill_count:
                    progress = i / steps
                    if progress < 0.5:
                         local_p = progress * 2
                         hue = int(120 - (local_p * 60))
                         fill_col = QColor.fromHsv(hue, 255, 255)
                    else:
                         local_p = (progress - 0.5) * 2
                         hue = int(60 - (local_p * 60))
                         fill_col = QColor.fromHsv(hue, 255, 255)
                else:
                    fill_col = QColor("#424242")
                painter.setBrush(QBrush(fill_col))
                painter.drawRoundedRect(QRectF(ox, oval_y, oval_w, oval_h), 5, 5)

        painter.restore()

    def draw_background(self, painter: QPainter, w: float, h: float):
        bg_rect = QRectF(0, 0, w, h)

        # ── LAYER 1 (MAIN): Pure solid black — always the bottommost base ──────
        # This guarantees no transparent holes regardless of what the secondary
        # layer shows, matching the visual stacking diagram:
        #   MAIN     → Pure solid black
        #   SECONDARY→ BGV Video / BGV Camera / BGV Solid Color / Background Image
        #   LAST     → Lyrics / other painters (drawn by paintEvent callers)
        painter.fillRect(bg_rect, QBrush(QColor(0, 0, 0)))

        # ── LAYER 2 (SECONDARY): BGV Video Frame ─────────────────────────────
        # Composited on top of black. Does NOT return early — allows layers below
        # and above to render correctly (e.g. MTV video still overrides BGV).
        if self.current_video_frame is not None and not self.current_video_frame.isNull():
            painter.drawPixmap(bg_rect, self.current_video_frame, QRectF(self.current_video_frame.rect()))
            return  # Video is full-frame; no need to draw image/solid-color on top

        # ── LAYER 2b (SECONDARY): BGV Camera ─────────────────────────────────
        if self.bg_type == "Camera" and self.bg_camera_frame is not None and not self.bg_camera_frame.isNull():
            painter.drawPixmap(bg_rect, self.bg_camera_frame, QRectF(self.bg_camera_frame.rect()))
            return  # Camera is full-frame; skip solid-color/image layers

        # ── LAYER 2c (SECONDARY): BGV Solid Color (user-customized color) ────
        # Only painted when explicitly set to "Solid Color" — NOT as a catch-all
        # fallback. During BGV transitions (camera/video warming up), the pure
        # black base (Layer 1) shows instead of the custom color peeking through.
        if self.bg_type == "Solid Color":
            painter.fillRect(bg_rect, QBrush(self.background_color))

        # ── LAYER 2d (SECONDARY): Background Image (Static or Slideshow) ─────
        if self.bg_type == "Background Image" and self.bg_pixmaps:
            try:
                current_img = self.bg_pixmaps[self.bg_current_index]

                # --- CACHE LOGIC START ---
                cache_key = (self.bg_current_index, w, h, self.bg_display_mode)

                if self._bg_cache_key != cache_key or self._bg_cache_pixmap is None:
                    if current_img and not current_img.isNull():
                        if self.bg_display_mode == "Stretched":
                            self._bg_cache_pixmap = current_img.scaled(int(w), int(h), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                        elif self.bg_display_mode == "Fit":
                            self._bg_cache_pixmap = current_img.scaled(int(w), int(h), Qt.KeepAspectRatio, Qt.SmoothTransformation)
                        else: # Expand/Fill
                            self._bg_cache_pixmap = current_img.scaled(int(w), int(h), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)

                        self._bg_cache_key = cache_key

                if self._bg_cache_pixmap:
                    cx = (w - self._bg_cache_pixmap.width()) / 2
                    cy = (h - self._bg_cache_pixmap.height()) / 2
                    painter.drawPixmap(int(cx), int(cy), self._bg_cache_pixmap)
                # --- CACHE LOGIC END ---

            except Exception as e:
                print(f"Draw BG Error: {e}")

    def draw_persistent_overlays(self, painter: QPainter, w: float, h: float):
        """Entry point — delegates to Default (glassmorphic) or Legacy renderer."""
        use_default = getattr(self, 'overlay_ui_style', 'Default') == 'Default'
        if use_default:
            self._draw_persistent_overlays_default(painter, w, h)
        else:
            self._draw_persistent_overlays_legacy(painter, w, h)

    # ── NEW: Default / Glassmorphic queue renderer ───────────────────────────
    def _draw_persistent_overlays_default(self, painter: QPainter, w: float, h: float):
        """
        New-style queue rendering (Default / Glassmorphic):

        ROW 1 — "R (xx)" glassmorphic badge  +  code numbers on a straight
                 gradient band (no per-number pill).  Selected number gets a
                 bright cyan underline accent.
        ROW 2 — Selected song info rendered in a taller glass pill.
        ROW 3 — Playback-input pill (typing while playing).
        ROW 4 — Now-Playing / Next-Song status pill.
        """
        from PyQt5.QtGui import QLinearGradient, QRadialGradient

        padding  = 22.0

        # ── Font sizing ──────────────────────────────────────────────────────
        # Badge uses the full queue_font size (or slightly larger).
        badge_font = QFont(self.queue_font)
        badge_font.setPointSizeF(self.queue_font.pointSizeF())
        badge_font.setBold(True)
        bfm = QFontMetrics(badge_font)

        # Code-row font — same size as queue_font
        code_font = QFont(self.queue_font)
        code_font.setBold(True)
        cfm = QFontMetrics(code_font)

        # Info-pill font — slightly smaller
        info_font_size = max(9.0, self.queue_font.pointSizeF() * 0.82)

        total_count = (self.total_reservations
                       if self.total_reservations is not None
                       else len(self.reservation_list))

        # Row heights derived from actual font metrics
        band_h   = float(cfm.height()) + 16.0   # gradient band height for codes
        badge_h  = band_h                        # R / count chips match the code chips
        row_h    = max(band_h, badge_h)          # both elements share the same row
        pill_h   = float(cfm.height()) + 8.0    # info pill — compact height

        row_y    = padding
        next_row = row_y

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)

        # ════════════════════════════════════════════════════════════════════
        # ── Helper: glassmorphic "R (xx)" badge ─────────────────────────────
        # ════════════════════════════════════════════════════════════════════
        def _glass_chip(rect, rad, tint_rgb, border_rgb, tint_a=70, border_a=120, strong=False):
            """Round-square glass chip (same look as the coin-credit chips):
            dark base + transparent accent tint + top shine + accent border."""
            tr, tg, tb = tint_rgb
            br, bg_, bb = border_rgb
            clip = QPainterPath()
            clip.addRoundedRect(rect, rad, rad)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(8, 10, 22, 215))
            painter.drawRoundedRect(rect, rad, rad)
            painter.save()
            painter.setClipPath(clip)
            tg_ = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
            tg_.setColorAt(0.0, QColor(tr, tg, tb, tint_a + (35 if strong else 0)))
            tg_.setColorAt(1.0, QColor(tr, tg, tb, max(8, tint_a // 4)))
            painter.setBrush(QBrush(tg_))
            painter.drawRect(rect)
            shine = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + rect.height() * 0.5)
            shine.setColorAt(0.0, QColor(255, 255, 255, 50))
            shine.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(QBrush(shine))
            painter.drawRect(QRectF(rect.left(), rect.top(), rect.width(), rect.height() * 0.5))
            painter.restore()
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(QColor(br, bg_, bb, border_a), 1.3 if strong else 1.2))
            painter.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), rad, rad)

        def _draw_r_badge(bx, by, count):
            """Two separate round-square chips: [ R ] [ count ] — cyan / violet
            transparent accents, matching the coin-credit chips."""
            r_str, cnt_str = "R", f"{count}"
            rad = min(10.0, badge_h * 0.30)
            gap = 4.0
            r_w = max(badge_h, float(bfm.horizontalAdvance(r_str)) + 24.0)
            cnt_w = max(float(bfm.horizontalAdvance("99")), float(bfm.horizontalAdvance(cnt_str))) + 24.0
            r_rect = QRectF(bx, by, r_w, badge_h)
            c_rect = QRectF(bx + r_w + gap, by, cnt_w, badge_h)

            _glass_chip(r_rect, rad, (0, 200, 220), (0, 212, 210), tint_a=80, border_a=130)
            _glass_chip(c_rect, rad, (110, 70, 220), (139, 92, 246), tint_a=60, border_a=120)

            painter.setFont(badge_font)
            for rect, txt, col in ((r_rect, r_str, QColor(0, 230, 235)),
                                   (c_rect, cnt_str, QColor(235, 240, 255))):
                painter.setPen(QColor(0, 0, 0, 120))
                painter.drawText(rect.translated(0, 1.5), Qt.AlignCenter, txt)
                painter.setPen(col)
                painter.drawText(rect, Qt.AlignCenter, txt)
            return r_w + gap + cnt_w

        # ════════════════════════════════════════════════════════════════════
        # ── Helper: gradient band behind the whole code row ─────────────────
        # ════════════════════════════════════════════════════════════════════

        # ════════════════════════════════════════════════════════════════════
        # ── Helper: info pill (taller, for song name / status rows) ─────────
        # ════════════════════════════════════════════════════════════════════
        def _info_pill(py, text, accent_col, icon="▶"):
            info_font = QFont(self.queue_font)
            info_font.setPointSizeF(info_font_size)
            ifm   = QFontMetrics(info_font)
            label = f"{icon}  {text}"
            avail = w - padding * 2
            label = ifm.elidedText(label, Qt.ElideRight, int(avail - 32))

            pill_w = min(avail, float(ifm.horizontalAdvance(label)) + 52.0)
            pill_x = padding
            pill_r = pill_h / 2   # radius for the RIGHT side only

            r_, g_, b_, _ = accent_col.getRgb()

            # ── Rectangle shape (square corners) ──────────────────────────
            def _half_pill_path(rx, ry, rw, rh, radius):
                path = QPainterPath()
                path.addRect(QRectF(rx, ry, rw, rh))
                return path

            rect   = QRectF(pill_x, py, pill_w, pill_h)
            clip   = _half_pill_path(pill_x, py, pill_w, pill_h, pill_r)

            # Dark base
            painter.setBrush(QColor(8, 10, 20, 205))
            painter.setPen(Qt.NoPen)
            painter.drawPath(clip)

            # Accent tint
            tint = QLinearGradient(pill_x, py, pill_x + pill_w, py)
            tint.setColorAt(0.0, QColor(r_, g_, b_, 42))
            tint.setColorAt(0.5, QColor(r_, g_, b_, 20))
            tint.setColorAt(1.0, QColor(r_, g_, b_, 42))
            painter.setBrush(QBrush(tint))
            painter.setPen(Qt.NoPen)
            painter.drawPath(clip)

            # Top shine (clipped to half-pill)
            painter.save()
            painter.setClipPath(clip)
            shine = QLinearGradient(pill_x, py, pill_x, py + pill_h * 0.42)
            shine.setColorAt(0.0, QColor(255, 255, 255, 48))
            shine.setColorAt(1.0, QColor(255, 255, 255,  0))
            painter.setBrush(QBrush(shine))
            painter.setPen(Qt.NoPen)
            painter.drawRect(QRectF(pill_x, py, pill_w, pill_h * 0.42))
            # Bottom reflection
            refl = QLinearGradient(pill_x, py + pill_h * 0.72, pill_x, py + pill_h)
            refl.setColorAt(0.0, QColor(255, 255, 255, 0))
            refl.setColorAt(1.0, QColor(r_, g_, b_, 18))
            painter.setBrush(QBrush(refl))
            painter.drawRect(QRectF(pill_x, py + pill_h * 0.72, pill_w, pill_h * 0.28))
            painter.setClipping(False)
            painter.restore()

            # Left accent bar (vertical stripe on flat left edge)
            painter.setBrush(QColor(r_, g_, b_, 200))
            painter.setPen(Qt.NoPen)
            painter.drawRect(QRectF(pill_x, py, 3, pill_h))

            # Border — stroke the half-pill path
            painter.setPen(QPen(QColor(r_, g_, b_, 80), 1.0))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(_half_pill_path(pill_x + 0.5, py + 0.5, pill_w - 1, pill_h - 1, pill_r))

            # Text — icon + label
            painter.setFont(info_font)
            text_rect = rect.adjusted(16, 0, -10, 0)
            # Shadow
            painter.setPen(QColor(0, 0, 0, 100))
            painter.drawText(text_rect.translated(0, 1), Qt.AlignVCenter | Qt.AlignLeft, label)
            # Main
            painter.setPen(accent_col)
            painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, label)

            return pill_h + 6.0   # height consumed

        # ════════════════════════════════════════════════════════════════════
        # ROW 1 — R (xx) badge  +  code numbers on gradient band
        # ════════════════════════════════════════════════════════════════════
        if self.show_reservation_queue and total_count > 0:

            # Draw badge — returns its width
            badge_w = _draw_r_badge(padding, row_y, total_count)

            # Draw code band to the right of the badge (with a gap)
            band_gap = 10.0
            band_x_offset = padding + badge_w + band_gap

            # We need to temporarily translate the painter so the band helper
            # draws at the right horizontal offset.  Simpler: draw band full-
            # width then let badge overlap it (badge drawn on top).
            # Actually: draw band starting at band_x_offset — re-implement inline.
            if self.reservation_list:
                codes    = self.reservation_list
                titles   = getattr(self, 'reservation_titles', [])
                sel_idx  = self.queue_selected_index
                chip_gap = 6.0
                chip_pad = 14.0
                chip_rad = min(10.0, band_h * 0.30)
                cy       = row_y + (badge_h - band_h) / 2.0
                cx       = band_x_offset
                right_lim = w - padding
                max_rows = 3
                cur_row  = 1
                painter.setFont(code_font)
                text_dy = (band_h + float(cfm.ascent()) - float(cfm.descent())) / 2.0
                show_title = bool(getattr(self, '_queue_swap_show_title', False))
                swap_alpha = float(getattr(self, '_queue_swap_alpha', 1.0))

                for idx, code in enumerate(codes):
                    code_label = code.zfill(6)
                    title_raw = titles[idx] if idx < len(titles) else ""
                    title_label = self._queue_chip_preview(code_label, title_raw)
                    label = title_label if (show_title and title_raw.strip()) else code_label
                    cw = max(
                        float(cfm.horizontalAdvance(code_label)),
                        float(cfm.horizontalAdvance(title_label)),
                    ) + chip_pad * 2
                    if cx + cw > right_lim:
                        if cur_row >= max_rows:
                            break
                        cur_row += 1
                        cx = band_x_offset
                        cy += band_h + 6.0
                    rect   = QRectF(cx, cy, cw, band_h)
                    is_sel = (idx == sel_idx)

                    if is_sel:
                        col = QColor(255, 255, 255)
                        _glass_chip(rect, chip_rad, (0, 220, 235), (0, 235, 240),
                                    tint_a=95, border_a=210, strong=True)
                    else:
                        if self.queue_random_colors:
                            try:
                                col = QColor.fromHsv(abs(hash(code)) % 360, 200, 220)
                            except Exception:
                                col = self.queue_text_color
                        else:
                            col = self.queue_text_color
                        cr, cg, cb, _ = QColor(col).getRgb()
                        _glass_chip(rect, chip_rad, (cr, cg, cb), (cr, cg, cb),
                                    tint_a=34, border_a=95)

                    painter.save()
                    painter.setOpacity(painter.opacity() * swap_alpha)
                    painter.setFont(code_font)
                    painter.setPen(QColor(0, 0, 0, 120))
                    painter.drawText(QPointF(cx + chip_pad, cy + text_dy + 1.0), label)
                    painter.setPen(col)
                    painter.drawText(QPointF(cx + chip_pad, cy + text_dy), label)
                    painter.restore()
                    if idx == getattr(self, 'next_queue_index', 0):
                        painter.save()
                        painter.setPen(QPen(col, 2.0))
                        painter.drawLine(QPointF(cx+chip_pad, cy+text_dy+4),
                                         QPointF(cx+cw-chip_pad, cy+text_dy+4))
                        painter.restore()
                    cx += cw + chip_gap

                next_row = max(row_y + row_h + 6.0, cy + band_h + 6.0)
            else:
                next_row = row_y + row_h + 6.0
            # Remember where the reservation-queue row ends so the new idle
            # "Press Next..." hint (Minimal idle style) can sit right below it.
            self._reservation_row_bottom_y = next_row

        # ════════════════════════════════════════════════════════════════════
        # ROW 2 — Selected song info pill
        # ════════════════════════════════════════════════════════════════════
        if self.queue_selected_info:
            consumed = _info_pill(next_row, self.queue_selected_info,
                                  QColor(0, 212, 210, 220), icon="▶")
            next_row += consumed

        # ════════════════════════════════════════════════════════════════════
        # ROW 3 — Playback input (typing while playing)
        # ════════════════════════════════════════════════════════════════════
        if self.ui_state == 'PLAYING' and self.playback_input_code:
            display_code = self.playback_input_code.zfill(6)
            pb_text = (f"{display_code} : {self.playback_input_title} - {self.playback_input_artist}"
                       if self.playback_input_artist else
                       f"{display_code} : {self.playback_input_title}")
            pb_pill_color = QColor("red") if self.playback_input_title == "NO SONG" else self.playback_input_color
            consumed = _info_pill(next_row, pb_text,
                                  pb_pill_color, icon="⌨")
            next_row += consumed

        # ════════════════════════════════════════════════════════════════════
        # ROW 4 — Now Playing status (anchored below queue with smooth fade)
        # ════════════════════════════════════════════════════════════════════
        if self.ui_state == 'PLAYING' and not self.playback_input_code and self.show_playback_info:
            playing_str = getattr(self, '_playing_info_displayed', '') or self.info_text_playing
            if playing_str:
                display_text = f"Playing: {playing_str}"
                label_color = self.info_playing_color
                painter.save()
                painter.setOpacity(painter.opacity() * float(getattr(self, '_playing_info_alpha', 1.0)))
                _info_pill(next_row, display_text, label_color, icon="▶ ♪")
                painter.restore()
                next_row += float(QFontMetrics(self.queue_font).height()) + 16.0 + 6.0

        # ════════════════════════════════════════════════════════════════════
        # ROW 5 — Chord display  (glass rect, centered, tri-colour accent)
        # Only shown during MIDI playback with chord_display_enabled.
        # ════════════════════════════════════════════════════════════════════
        if (self.chord_display_enabled
                and self.ui_state == 'PLAYING'
                and self.current_chord):
            self._draw_chord_display(painter, w, h, next_row)

        self._persistent_overlay_bottom = next_row
        painter.restore()

    def _tick_chord_fade(self):
        """Advance the chord fade-in animation."""
        self._chord_phase = min(1.0, self._chord_phase + self._chord_fade_step)
        if self._chord_phase >= 1.0:
            self._chord_displayed = True
            self._chord_fade_step = 0.07   # reset to default for next transition
            self._chord_timer.stop()
        self.update()

    def set_chord(self, chord_name: str):
        """Called by KaraokeApp to push a new chord name to the painter."""
        if chord_name != self._prev_chord:
            self._prev_chord = chord_name
            if chord_name:
                if not self._chord_displayed:
                    # First appearance: fade in from zero (normal intro fade)
                    self._chord_phase = 0.0
                    self._chord_fade_step = 0.07
                else:
                    # Chord changed while already visible: crossfade quickly
                    # from wherever we are now (keeps it from blinking to black)
                    self._chord_phase = max(0.4, self._chord_phase)
                    self._chord_fade_step = 0.12   # faster step for the quick swap
                self._chord_timer.start()
            else:
                # Chord cleared — fade out fast
                self._chord_displayed = False
                self._chord_phase = 0.0
                self._chord_timer.stop()
        self.current_chord = chord_name
        # Don't call self.update() here — the 60 fps repaint loop already does it.

    def _draw_chord_display(self, painter: QPainter, w: float, h: float, top_y: float):
        """
        Draw the chord name in a frosted-glass rectangle.

        Layout:
          • Centred horizontally, width ~30% of screen (min 200 px, max 420 px)
          • Height = chord font height + 20 px padding
          • Left and right edges fade to transparent (horizontal gradient mask)
          • Super-thin (1 px) tri-colour accent line on top and bottom edges
          • Chord text is centred inside the rectangle
          • The whole widget fades in via self._chord_phase (0→1)
        """
        chord = self.current_chord
        if not chord:
            return

        phase   = max(0.0, min(1.0, self._chord_phase))
        opacity = int(phase * 255)

        # Font for chord text
        chord_font = QFont("Arial", int(self.chord_font_size), QFont.Bold)
        cfm        = QFontMetrics(chord_font)

        # Geometry
        rect_h  = float(cfm.height()) + 20.0
        rect_w  = max(200.0, min(w * 0.32, 420.0,
                                  float(cfm.horizontalAdvance(chord)) + 80.0))
        rect_x  = (w - rect_w) / 2.0
        rect_y  = top_y + 6.0
        radius  = 8.0

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        # ── 1. Dark frosted base (clipped to rounded rect) ───────────────
        rect_path = QPainterPath()
        rect_path.addRoundedRect(QRectF(rect_x, rect_y, rect_w, rect_h), radius, radius)

        base_alpha = int(0.82 * opacity)
        painter.setBrush(QColor(6, 8, 18, base_alpha))
        painter.setPen(Qt.NoPen)
        painter.drawPath(rect_path)

        # ── 2. Subtle teal/cyan tint ─────────────────────────────────────
        tint_g = QLinearGradient(rect_x, rect_y, rect_x + rect_w, rect_y)
        tint_g.setColorAt(0.0, QColor(0,  180, 210, int(opacity * 0.18)))
        tint_g.setColorAt(0.5, QColor(0,  140, 180, int(opacity * 0.06)))
        tint_g.setColorAt(1.0, QColor(0,  180, 210, int(opacity * 0.18)))
        painter.setBrush(QBrush(tint_g))
        painter.setPen(Qt.NoPen)
        painter.drawPath(rect_path)

        # ── 3. Top-shine ─────────────────────────────────────────────────
        painter.save()
        painter.setClipPath(rect_path)
        shine_g = QLinearGradient(rect_x, rect_y, rect_x, rect_y + rect_h * 0.42)
        shine_g.setColorAt(0.0, QColor(255, 255, 255, int(opacity * 0.22)))
        shine_g.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(QBrush(shine_g))
        painter.setPen(Qt.NoPen)
        painter.drawRect(QRectF(rect_x, rect_y, rect_w, rect_h * 0.42))
        painter.setClipping(False)
        painter.restore()

        # ── 4. Left+Right edge fade (mask via horizontal gradient) ────────
        fade_w  = rect_w * 0.22   # 22% on each side fades out
        # Left fade
        lf_g = QLinearGradient(rect_x, rect_y, rect_x + fade_w, rect_y)
        lf_g.setColorAt(0.0, QColor(0, 0, 0, int(opacity * 0.72)))
        lf_g.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(QBrush(lf_g))
        painter.setPen(Qt.NoPen)
        painter.save()
        painter.setClipPath(rect_path)
        painter.drawRect(QRectF(rect_x, rect_y, fade_w, rect_h))
        # Right fade
        rf_g = QLinearGradient(rect_x + rect_w - fade_w, rect_y, rect_x + rect_w, rect_y)
        rf_g.setColorAt(0.0, QColor(0, 0, 0, 0))
        rf_g.setColorAt(1.0, QColor(0, 0, 0, int(opacity * 0.72)))
        painter.setBrush(QBrush(rf_g))
        painter.drawRect(QRectF(rect_x + rect_w - fade_w, rect_y, fade_w, rect_h))
        painter.setClipping(False)
        painter.restore()

        # ── 5. Super-thin tri-colour accent lines (top + bottom) ─────────
        #   Tri-colour: cyan → magenta/purple → cyan, 1 px thick
        accent_h = 1.0
        for edge_y in (rect_y, rect_y + rect_h - accent_h):
            acc_g = QLinearGradient(rect_x, edge_y, rect_x + rect_w, edge_y)
            acc_g.setColorAt(0.00, QColor(0, 210, 230, opacity))
            acc_g.setColorAt(0.30, QColor(0, 200, 255, opacity))
            acc_g.setColorAt(0.55, QColor(190,  60, 255, opacity))
            acc_g.setColorAt(0.80, QColor(0, 200, 255, opacity))
            acc_g.setColorAt(1.00, QColor(0, 210, 230, opacity))
            painter.save()
            painter.setClipPath(rect_path)
            painter.setBrush(QBrush(acc_g))
            painter.setPen(Qt.NoPen)
            painter.drawRect(QRectF(rect_x, edge_y, rect_w, accent_h))
            painter.setClipping(False)
            painter.restore()

        # ── 6. Border ─────────────────────────────────────────────────────
        border_color = QColor(255, 255, 255, int(opacity * 0.18))
        painter.setPen(QPen(border_color, 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(
            QRectF(rect_x + 0.5, rect_y + 0.5, rect_w - 1.0, rect_h - 1.0),
            radius, radius
        )

        # ── 7. Chord text (centred, with shadow) ─────────────────────────
        painter.setFont(chord_font)
        text_rect = QRectF(rect_x, rect_y, rect_w, rect_h)

        # Shadow
        painter.setPen(QColor(0, 0, 0, int(opacity * 0.7)))
        painter.drawText(text_rect.translated(0, 1), Qt.AlignCenter, chord)

        # Main text — white with slight cyan tint
        painter.setPen(QColor(220, 248, 255, opacity))
        painter.drawText(text_rect, Qt.AlignCenter, chord)

        painter.restore()

    # ── LEGACY queue renderer (original behaviour preserved exactly) ─────────
    def _draw_persistent_overlays_legacy(self, painter: QPainter, w: float, h: float):
        padding = 40.0
        painter.setFont(self.queue_font)
        fm = QFontMetrics(self.queue_font)
        q_ascent = float(fm.ascent())
        q_height = float(fm.height())
        q_y = padding
        q_x = padding

        total_count = self.total_reservations if self.total_reservations is not None else len(self.reservation_list)

        if self.show_reservation_queue and total_count > 0:
            r_text = f"R: {total_count}   "
            r_width = float(fm.horizontalAdvance(r_text))
            self._draw_text_with_outline(painter, q_x, q_y + q_ascent, r_text,
                                            self.queue_font, self.queue_text_color, self.queue_list_outline_color,
                                            False, outline_thickness=self.queue_outline_thickness)
            q_x += r_width

            if self.reservation_list:
                titles = getattr(self, 'reservation_titles', [])
                show_title = bool(getattr(self, '_queue_swap_show_title', False))
                swap_alpha = float(getattr(self, '_queue_swap_alpha', 1.0))
                row_start_x = q_x
                cur_row = 1
                max_rows = 3
                gap_w = float(fm.horizontalAdvance("   "))
                for idx, code in enumerate(self.reservation_list):
                    code_str = code.zfill(6)
                    title_raw = titles[idx] if idx < len(titles) else ""
                    title_str = self._queue_chip_preview(code_str, title_raw)
                    draw_str = title_str if (show_title and title_raw.strip()) else code_str
                    item_w = max(float(fm.horizontalAdvance(code_str)), float(fm.horizontalAdvance(title_str)))
                    code_width = item_w + gap_w
                    if q_x + item_w > w - padding:
                        if cur_row >= max_rows:
                            break
                        cur_row += 1
                        q_x = row_start_x
                        q_y += q_height + 6.0

                    if idx == self.queue_selected_index:
                        box_pad = 4
                        box_rect = QRectF(q_x - box_pad, q_y, item_w + (box_pad * 2), q_height + box_pad)
                        painter.save()
                        painter.setPen(QPen(QColor("yellow"), 2))
                        painter.setBrush(QColor(0, 0, 255, 150))
                        painter.drawRoundedRect(box_rect, 4, 4)
                        painter.restore()

                    if self.queue_random_colors:
                        try:
                            hue = abs(hash(code)) % 360
                            code_color = QColor.fromHsv(hue, 255, 220)
                        except Exception:
                            code_color = self.queue_text_color
                    else:
                        code_color = self.queue_text_color

                    painter.save()
                    painter.setOpacity(painter.opacity() * swap_alpha)
                    self._draw_text_with_outline(painter, q_x, q_y + q_ascent, draw_str,
                                                    self.queue_font, code_color, self.queue_list_outline_color,
                                                    False, outline_thickness=self.queue_outline_thickness)
                    painter.restore()
                    if idx == getattr(self, 'next_queue_index', 0):
                        painter.save()
                        painter.setPen(QPen(code_color, 2.0))
                        painter.drawLine(QPointF(q_x, q_y+q_ascent+4),
                                         QPointF(q_x+item_w, q_y+q_ascent+4))
                        painter.restore()
                    q_x += code_width

            # Remember where the reservation-queue row ends so the new idle
            # "Press Next..." hint (Minimal idle style) can sit right below it.
            self._reservation_row_bottom_y = q_y + q_height + 10.0

        # --- Draw Selected Info ---
        if self.queue_selected_info:
            info_font = QFont(self.queue_font)
            painter.setFont(info_font)
            info_text = f"▶ {self.queue_selected_info}"
            info_y = q_y + q_height + 10
            info_color = QColor("#00ffff")
            self._draw_text_with_outline(painter, padding, info_y + q_ascent, info_text,
                                         info_font, info_color, self.queue_list_outline_color,
                                         False, outline_thickness=self.queue_outline_thickness)

        # Calculate Y for subsequent elements
        next_y_start = q_y + q_height + 10
        if self.queue_selected_info:
            next_y_start += q_height + 10

        if self.ui_state == 'PLAYING' and self.playback_input_code:
            painter.setFont(self.playback_input_font)
            fm_pb = QFontMetrics(self.playback_input_font)
            display_code = self.playback_input_code.zfill(6)
            pb_text = (f"{display_code} : {self.playback_input_title} - {self.playback_input_artist}"
                       if self.playback_input_artist else
                       f"{display_code} : {self.playback_input_title}")
            pb_y = next_y_start
            pb_pill_color = QColor("red") if self.playback_input_title == "NO SONG" else self.playback_input_color
            self._draw_text_with_outline(painter, padding, pb_y + fm_pb.ascent(), pb_text,
                                         self.playback_input_font, pb_pill_color, self.current_playback_outline_color,
                                         False, outline_thickness=self.queue_outline_thickness)
            next_y_start += q_height + 10

        if self.ui_state == 'PLAYING' and not self.playback_input_code and self.show_playback_info:
            playing_str = getattr(self, '_playing_info_displayed', '') or self.info_text_playing
            if playing_str:
                display_text = f"Playing: {playing_str}"
                status_font = QFont(self.queue_font)
                painter.setFont(status_font)
                painter.save()
                painter.setOpacity(painter.opacity() * float(getattr(self, '_playing_info_alpha', 1.0)))
                self._draw_text_with_outline(painter, padding, next_y_start + q_ascent, display_text,
                                             status_font, self.info_playing_color, self.queue_list_outline_color,
                                             False, outline_thickness=self.queue_outline_thickness)
                painter.restore()

            next_y_start += q_height + 10

        self._persistent_overlay_bottom = next_y_start

    def draw_setup_menu(self, painter: QPainter, w: float, h: float):
        menu_w = w * 0.7
        menu_h = h * 0.7
        menu_x = (w - menu_w) / 2
        menu_y = (h - menu_h) / 2
        painter.fillRect(QRectF(menu_x, menu_y, menu_w, menu_h), QColor(0, 0, 100, 230))

        pen = QPen(QColor("cyan"))
        pen.setWidth(10)
        painter.setPen(pen)
        painter.drawLine(QPointF(menu_x, menu_y), QPointF(menu_x + menu_w, menu_y))
        pen.setWidth(3)
        painter.setPen(pen)
        painter.drawLine(QPointF(menu_x, menu_y + menu_h), QPointF(menu_x + menu_w, menu_y + menu_h))
        painter.drawLine(QPointF(menu_x, menu_y), QPointF(menu_x, menu_y + menu_h))
        painter.drawLine(QPointF(menu_x + menu_w, menu_y), QPointF(menu_x + menu_w, menu_y + menu_h))

        mid_x = menu_x + (menu_w * 0.4)
        painter.setPen(QPen(QColor(0, 255, 255, 100), 1))
        painter.drawLine(QPointF(mid_x, menu_y + 10), QPointF(mid_x, menu_y + menu_h - 10))

        data = self.setup_data
        categories = data.get('categories', [])
        options = data.get('options', [])
        left_idx = data.get('left_idx', 0)
        right_idx = data.get('right_idx', 0)
        active_col = data.get('active_col', 'left')

        start_idx = max(0, left_idx - 12)
        visible_cats = categories[start_idx : start_idx + 13]
        item_h = 50
        start_y_text = menu_y + 60

        painter.setFont(self.setup_font_category)
        for i, (key, label) in enumerate(visible_cats):
            real_idx = start_idx + i
            y = start_y_text + (i * item_h)
            rect = QRectF(menu_x + 20, y, mid_x - menu_x - 40, item_h)
            is_selected = (real_idx == left_idx)
            if is_selected:
                bg_col = QColor(255, 50, 50) if active_col == 'left' else QColor(200, 200, 50)
                painter.fillRect(rect, bg_col)
                painter.setPen(Qt.black)
            else:
                painter.setPen(Qt.white)
            painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, label)

        painter.setFont(self.setup_font_option)
        header_rect = QRectF(mid_x + 20, menu_y + 20, menu_w - (mid_x - menu_x) - 40, 40)
        painter.setPen(Qt.cyan)
        painter.drawText(header_rect, Qt.AlignLeft, "Options:")
        start_y_opt = start_y_text
        for i, opt_label in enumerate(options):
            y = start_y_opt + (i * item_h)
            rect = QRectF(mid_x + 40, y, menu_w * 0.5, item_h)
            is_highlighted = (i == right_idx and active_col == 'right')
            if is_highlighted:
                painter.fillRect(rect, QColor(255, 255, 0))
                painter.setPen(Qt.black)
            else:
                current_val = data.get('current_val')
                if current_val is not None and str(current_val) == str(opt_label):
                     painter.setPen(Qt.green)
                else:
                     painter.setPen(Qt.white)
            painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, str(opt_label))

    # --- Scoring Screen ---
    def _tick_mega_score_anim(self):
        self.score_mega_anim_phase = (self.score_mega_anim_phase + 0.008) % 1.0
        if self.ui_state == 'SCORING':
            self.update()

    def draw_score_screen(self, painter: QPainter, w: float, h: float):
        mode = getattr(self, 'score_display_mode', 'Default')
        if mode != 'Default':
            _scoring_module.draw_score(painter, w, h, self)
            return

        score = self.score_data.get('score', 0)
        trophies = self.score_data.get('trophies', 0)
        greeting = self.score_data.get('greeting', "")

        # Apply Container Scale (Default 60% of screen)
        scale_factor = self.score_container_scale # e.g. 1.0 = 100% of default size

        default_w = w * 0.6
        default_h = h * 0.6

        box_w = default_w * scale_factor
        box_h = default_h * scale_factor

        # Clamp to screen size to prevent overflow
        if box_w > w * 0.95: box_w = w * 0.95
        if box_h > h * 0.95: box_h = h * 0.95

        box_x = (w - box_w) / 2
        box_y = (h - box_h) / 2

        # --- Draw Score Container Background ---
        # "Default", "Custom Image", "None"
        if self.score_bg_mode == "Default":
             painter.fillRect(QRectF(box_x, box_y, box_w, box_h), QColor(0, 0, 0, 180))
             painter.setPen(QPen(QColor("gold"), 6))
             painter.drawRect(QRectF(box_x, box_y, box_w, box_h))

        elif self.score_bg_mode == "Custom Image":
             target_bg = None

             # Check for Movie (GIF) first, then Pixmap
             if self.score_bg_movie and self.score_bg_movie.isValid():
                 target_bg = self.score_bg_movie.currentPixmap()
             elif self.score_bg_pixmap:
                 target_bg = self.score_bg_pixmap

             if target_bg and not target_bg.isNull():
                 painter.drawPixmap(QRectF(box_x, box_y, box_w, box_h), target_bg, QRectF(target_bg.rect()))

        # If "None", do nothing

        center_x = w / 2

        # Define base Y positions
        # Standard Order: Score -> Trophies -> Greeting
        # We will adjust Y based on self.score_trophy_align

        y_score = box_y + box_h * 0.32
        y_trophy = box_y + box_h * 0.48
        y_greet = box_y + box_h * 0.85

        align_mode = self.score_trophy_align # "Top of Score", "Bottom of Score", "Bottom of Greeting"

        if align_mode == "Top of Score":
            # Trophies at top (around 20%), Score (around 50%), Greeting (85%)
            y_trophy = box_y + box_h * 0.20
            y_score = box_y + box_h * 0.55
            y_greet = box_y + box_h * 0.85
        elif align_mode == "Bottom of Greeting":
            # Score (32%), Greeting (60%), Trophies (85%)
            y_score = box_y + box_h * 0.32
            y_greet = box_y + box_h * 0.60
            y_trophy = box_y + box_h * 0.85
        else:
            # Default: Bottom of Score
            y_score = box_y + box_h * 0.32
            y_trophy = box_y + box_h * 0.65 # Moved down a bit
            y_greet = box_y + box_h * 0.85

        # --- Draw Score Number ---
        painter.setFont(self.score_num_font)
        score_text = str(int(score))

        fm_num = QFontMetrics(self.score_num_font)
        text_w = fm_num.horizontalAdvance(score_text)

        self._draw_text_with_outline(painter,
            center_x - (text_w / 2),
            y_score,
            score_text,
            self.score_num_font,
            self.score_num_color,
            self.score_num_outline_color,
            self.score_num_glow_enabled,
            self.score_num_glow_color,
            self.score_num_glow_strength,
            self.score_num_outline_thickness,
            use_cache=False) # <--- Disable cache here

        # --- Draw Trophies / Stars ---
        if self.score_trophy_mode == "None":
            target_pixmap = None
        else:
            icon_size = self.score_trophy_size

            # Use custom image OR built-in
            if self.score_trophy_mode == "Custom Image" and self.score_trophy_image_path and self.score_trophy_pixmap:
                 target_pixmap = self.score_trophy_pixmap
            elif self.score_trophy_image_path and self.score_trophy_pixmap: # Fallback if path exists but mode says Star/Trophy (Legacy behavior support)
                 target_pixmap = self.score_trophy_pixmap
            elif self.score_trophy_mode == "Trophies":
                 target_pixmap = self.trophy_pixmap
            else:
                 # Stars Mode
                 if not hasattr(self, '_cached_star_pixmap') or self._cached_star_size != icon_size or self._cached_star_color != self.score_trophy_color:
                     self._cached_star_size = icon_size
                     self._cached_star_color = self.score_trophy_color
                     pm = QPixmap(icon_size, icon_size)
                     pm.fill(Qt.transparent)
                     p = QPainter(pm)
                     p.setRenderHint(QPainter.Antialiasing)
                     p.setBrush(QBrush(self.score_trophy_color))
                     p.setPen(QPen(Qt.black, 1))
                     # Simple Star Polygon
                     cx, cy = icon_size/2, icon_size/2
                     outer_r = icon_size * 0.45
                     inner_r = icon_size * 0.2
                     points = []
                     import math
                     for i in range(10):
                         angle = i * 36 - 90
                         r = outer_r if i % 2 == 0 else inner_r
                         rad = math.radians(angle)
                         points.append(QPointF(cx + math.cos(rad)*r, cy + math.sin(rad)*r))
                     p.drawPolygon(QPolygonF(points))
                     p.end()
                     self._cached_star_pixmap = pm
                 target_pixmap = self._cached_star_pixmap

        if target_pixmap and not target_pixmap.isNull():
            # Use y_trophy calculated above
            gap = 15

            scaled_pm = target_pixmap.scaled(icon_size, icon_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            actual_w = scaled_pm.width()
            slot_offset = (icon_size - actual_w) / 2

            # Center alignment for trophies row
            if trophies > 0:
                total_w = (trophies * icon_size) + (max(0, trophies - 1) * gap)
                start_x = center_x - (total_w / 2)

                for i in range(trophies):
                    x_pos = start_x + (i * (icon_size + gap))
                    # y_trophy is baseline, let's center it vertically around y_trophy point?
                    # Actually standard is usually top-left of draw, so let's center it around y_trophy
                    draw_y = y_trophy - (icon_size / 2)
                    painter.drawPixmap(int(x_pos + slot_offset), int(draw_y), scaled_pm)

            else:
                # Draw dimmed version for 0 score
                grey_pix = QImage(scaled_pm.toImage())
                grey_pix = grey_pix.convertToFormat(QImage.Format_Grayscale8)
                pm = QPixmap.fromImage(grey_pix)
                single_x = center_x - (pm.width() / 2)
                draw_y = y_trophy - (icon_size / 2)
                painter.setOpacity(0.5)
                painter.drawPixmap(int(single_x), int(draw_y), pm)
                painter.setOpacity(1.0)

        # --- Draw Greeting ---
        painter.setFont(self.score_greeting_font)
        fm_greet = QFontMetrics(self.score_greeting_font)
        text_w = fm_greet.horizontalAdvance(greeting)

        self._draw_text_with_outline(painter,
                                     center_x - text_w/2,
                                     y_greet,
                                     greeting,
                                     self.score_greeting_font,
                                     self.score_greeting_color,
                                     self.score_greeting_outline_color,
                                     self.score_greeting_glow_enabled,
                                     self.score_greeting_glow_color,
                                     8, # Glow strength
                                     3) # Outline Thickness

    # --- Ranking Table ---
    # ── Overlay colour palette ────────────────────────────────────────────────
    # Dark-theme defaults (used for ranking table which has no user palette)
    _OV_BG_PANEL     = QColor(22,  22,  46,  235)
    _OV_BG_ALT_ROW   = QColor(255, 255, 255,  10)
    _OV_DIV_L        = QColor(124,  58, 237, 200)
    _OV_DIV_R        = QColor(  6, 182, 212, 200)
    _OV_COL_HEAD_TS  = QColor(167, 139, 250, 255)
    _OV_COL_HEAD_NS  = QColor(103, 232, 249, 255)
    _OV_RANK_GOLD    = QColor(251, 191,  36, 255)
    _OV_RANK_SILVER  = QColor(203, 213, 225, 255)
    _OV_RANK_BRONZE  = QColor(217, 119,   6, 255)
    _OV_RANK_DEF     = QColor(100, 116, 139, 255)
    _OV_SCORE_TOP3   = [QColor(251, 191, 36), QColor(203, 213, 225), QColor(217, 119, 6)]
    _OV_SCORE_REST   = QColor( 52, 211, 153, 255)
    _OV_NUM_TS       = QColor(103, 232, 249, 255)
    _OV_NUM_NS       = QColor(245, 158,  11, 255)
    _OV_TITLE        = QColor(241, 245, 249, 255)
    _OV_ARTIST       = QColor(148, 163, 184, 255)
    _OV_BADGE_BG     = QColor(124,  58, 237, 180)
    _OV_BADGE_TXT    = QColor(237, 233, 254, 255)
    _OV_TAG_BG       = QColor(124,  58, 237,  60)
    _OV_TAG_BD       = QColor(167, 139, 250, 100)
    _OV_TAG_TXT      = QColor(196, 181, 253, 255)

    @staticmethod
    def _is_light_color(color: QColor) -> bool:
        """Returns True if the color is perceived as light (luminance > 0.5)."""
        r, g, b = color.red() / 255.0, color.green() / 255.0, color.blue() / 255.0
        luminance = 0.299 * r + 0.587 * g + 0.114 * b
        return luminance > 0.55

    def _ns_ov_colors(self):
        """
        Returns a dict of adaptive OV colors for the New Songs overlay.
        When the panel background is light (e.g. Minimal Light preset),
        returns dark-ink variants so text and accents remain readable.
        """
        panel = QColor(self.newsong_panel_color)
        if not self._is_light_color(panel):
            # Dark panel — use the standard vivid dark-theme accents
            return dict(
                alt_row  = QColor(255, 255, 255,  18),
                div_l    = QColor(124,  58, 237, 200),
                div_r    = QColor(  6, 182, 212, 200),
                badge_bg = QColor(124,  58, 237, 180),
                badge_txt= QColor(237, 233, 254, 255),
                tag_bg   = QColor(124,  58, 237,  60),
                tag_bd   = QColor(167, 139, 250, 100),
                tag_txt  = QColor(196, 181, 253, 255),
            )
        else:
            # Light panel — switch to dark-ink accents so everything is legible
            return dict(
                alt_row  = QColor(0,   0,   0,   18),
                div_l    = QColor( 79,  70, 229, 180),   # indigo-600
                div_r    = QColor(  2, 132, 199, 180),   # sky-600
                badge_bg = QColor( 79,  70, 229, 210),
                badge_txt= QColor(255, 255, 255, 255),
                tag_bg   = QColor( 79,  70, 229,  45),
                tag_bd   = QColor( 79,  70, 229, 140),
                tag_txt  = QColor( 55,  48, 163, 255),   # indigo-800 — readable on white
            )

    def _ov_draw_divider(self, painter: QPainter, x: float, y: float, w: float,
                         col_l: QColor, col_r: QColor, thickness: float = 2.5):
        grad = QLinearGradient(x, y, x + w, y)
        grad.setColorAt(0.0, QColor(0, 0, 0, 0))
        grad.setColorAt(0.2, col_l)
        grad.setColorAt(0.5, col_r)
        grad.setColorAt(0.8, col_l)
        grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        pen = QPen(QBrush(grad), thickness)
        pen.setCapStyle(Qt.RoundCap)
        painter.save()
        painter.setPen(pen)
        painter.drawLine(QPointF(x, y), QPointF(x + w, y))
        painter.restore()

    def _ov_draw_score_bar(self, painter: QPainter, x: float, y: float, w: float,
                           score: int, max_score: int, color: QColor):
        bar_h = 3.0
        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 18))
        painter.drawRoundedRect(QRectF(x, y, w, bar_h), 1.5, 1.5)
        fill_w = w * max(0.0, min(1.0, score / max(max_score, 1)))
        if fill_w > 0:
            painter.setBrush(QBrush(color))
            painter.drawRoundedRect(QRectF(x, y, fill_w, bar_h), 1.5, 1.5)
        painter.restore()



    def draw_ranking_table(self, painter: QPainter, w: float, h: float):
        # ── Panel geometry ────────────────────────────────────────────────────
        panel_w = w * 0.82
        panel_h = h * 0.88
        px = (w - panel_w) / 2.0
        py = (h - panel_h) / 2.0
        inner_pad = 28.0
        avail = panel_w - inner_pad * 2

        # ── Resolve colors from instance settings ─────────────────────────────
        rank_panel_col = QColor(self.ranking_panel_color)
        rank_panel_col.setAlpha(int(self.ranking_panel_opacity / 100.0 * 255))
        rank_title_col = QColor(self.ranking_title_color)
        rank_name_col  = QColor(self.ranking_name_color)
        rank_score_col = QColor(self.ranking_score_color)
        rank_sz = max(10, self.ranking_font_size)

        # Adaptive outline & accents based on panel luminance
        _rk_light   = self._is_light_color(QColor(self.ranking_panel_color))
        _rk_outline = QColor(0, 0, 0, 0) if _rk_light else QColor(0, 0, 0, 110)
        _rk_border  = QColor(0, 0, 0, 40) if _rk_light else QColor(255, 255, 255, 0)
        _rk_alt_row = QColor(0, 0, 0, 18) if _rk_light else self._OV_BG_ALT_ROW
        _rk_div_l   = QColor(79, 70, 229, 180) if _rk_light else self._OV_DIV_L
        _rk_div_r   = QColor(2, 132, 199, 180) if _rk_light else self._OV_DIV_R
        # On light panels, rank/score colors need to stay dark enough to read
        _rk_gold    = QColor(161, 109, 0, 255) if _rk_light else self._OV_RANK_GOLD
        _rk_silver  = QColor( 80,  90, 110, 255) if _rk_light else self._OV_RANK_SILVER
        _rk_bronze  = QColor(140,  60,   0, 255) if _rk_light else self._OV_RANK_BRONZE
        _rk_def     = QColor( 60,  80, 100, 255) if _rk_light else self._OV_RANK_DEF

        # ── Draw panel ────────────────────────────────────────────────────────
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(_rk_border, 1.5) if _rk_light else Qt.NoPen)
        painter.setBrush(QBrush(rank_panel_col))
        painter.drawRoundedRect(QRectF(px, py, panel_w, panel_h), 12.0, 12.0)
        painter.restore()

        # ── Trophy + title ────────────────────────────────────────────────────
        title_font = QFont("Arial", 28, QFont.Bold)
        title_fm   = QFontMetrics(title_font)
        trophy_size = 36.0
        total_title_w = trophy_size + 12 + title_fm.horizontalAdvance("Top Scores")
        trophy_x = px + (panel_w - total_title_w) / 2.0
        trophy_y = py + 18.0

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(QColor(245, 158, 11, 220)))
        painter.drawEllipse(QRectF(trophy_x, trophy_y + 2, trophy_size, trophy_size))
        cx_t = trophy_x + trophy_size / 2.0
        cy_t = trophy_y + trophy_size / 2.0 + 2
        painter.setPen(QPen(QColor(120, 60, 0, 200), 1.5))
        painter.setBrush(QColor(255, 220, 80, 220))
        cup = QPolygonF([
            QPointF(cx_t - 7, cy_t - 9), QPointF(cx_t + 7, cy_t - 9),
            QPointF(cx_t + 5, cy_t + 2), QPointF(cx_t + 3, cy_t + 6),
            QPointF(cx_t - 3, cy_t + 6), QPointF(cx_t - 5, cy_t + 2),
        ])
        painter.drawPolygon(cup)
        painter.drawLine(QPointF(cx_t - 2, cy_t + 6), QPointF(cx_t - 2, cy_t + 10))
        painter.drawLine(QPointF(cx_t + 2, cy_t + 6), QPointF(cx_t + 2, cy_t + 10))
        painter.drawLine(QPointF(cx_t - 5, cy_t + 10), QPointF(cx_t + 5, cy_t + 10))
        painter.restore()

        title_x = trophy_x + trophy_size + 12
        title_y  = py + 18 + title_fm.ascent() + 6
        self._draw_text_with_outline(painter, title_x, title_y, "Top Scores",
                                     title_font, rank_title_col, _rk_outline, False)

        # ── Divider ───────────────────────────────────────────────────────────
        div_y = py + 70.0
        self._ov_draw_divider(painter, px + inner_pad, div_y, avail,
                              _rk_div_l, _rk_div_r)

        # ── Column headers ────────────────────────────────────────────────────
        head_font = QFont("Arial", 13, QFont.Bold)
        col_y = div_y + 22.0
        col_w = [avail * 0.09, avail * 0.14, avail * 0.18, avail * 0.59]
        cx = px + inner_pad
        for hdr in ["RANK", "SCORE", "NUMBER", "TITLE"]:
            self._draw_text_with_outline(painter, cx, col_y, hdr, head_font,
                                         rank_title_col, QColor(0, 0, 0, 0), False)
            cx += col_w[["RANK","SCORE","NUMBER","TITLE"].index(hdr)]

        # ── Data rows ─────────────────────────────────────────────────────────
        row_font   = QFont("Arial", rank_sz, QFont.Bold)
        row_fm     = QFontMetrics(row_font)
        score_font = QFont("Arial", rank_sz + 1, QFont.Bold)
        rank_font  = QFont("Arial", rank_sz + 2, QFont.Bold)
        # Row height: divide available space evenly, but cap at the height of
        # 10 rows so a short list (< 10 entries) doesn't produce giant rows.
        avail_rows_h = (py + panel_h - 14.0) - (col_y + 12.0)
        max_row_h    = avail_rows_h / 10.0          # never taller than 1/10th of the area
        row_h        = min(max_row_h,
                           avail_rows_h / max(len(self.ranking_list) + 1, 1))
        start_y    = col_y + 12.0
        max_score  = max((s.get('score', 0) for s in self.ranking_list), default=100)

        for i, s in enumerate(self.ranking_list):
            ry    = start_y + i * row_h
            rank  = i + 1
            score = int(s.get('score', 0))
            number = str(s.get('code', '000000'))
            title  = str(s.get('title', 'Unknown'))

            if i % 2 == 1:
                painter.save()
                painter.setRenderHint(QPainter.Antialiasing)
                _rk_rect   = QRectF(px + inner_pad - 6, ry, avail + 12, row_h)
                _rk_radius = 8.0
                if _rk_light:
                    # Light theme — original solid highlight
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(_rk_alt_row))
                    painter.drawRoundedRect(_rk_rect, _rk_radius, _rk_radius)
                else:
                    # Dark theme — glassmorphic frosted glass with accent color tint
                    _rk_frost = QColor(rank_title_col.red(), rank_title_col.green(), rank_title_col.blue(), 25)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(_rk_frost))
                    painter.drawRoundedRect(_rk_rect, _rk_radius, _rk_radius)
                    _rk_bgrad = QLinearGradient(_rk_rect.left(), _rk_rect.top(),
                                                _rk_rect.right(), _rk_rect.top())
                    _rk_bgrad.setColorAt(0.0,  QColor(rank_title_col.red(), rank_title_col.green(), rank_title_col.blue(),  0))
                    _rk_bgrad.setColorAt(0.25, QColor(rank_title_col.red(), rank_title_col.green(), rank_title_col.blue(), 90))
                    _rk_bgrad.setColorAt(0.5,  QColor(255, 255, 255, 50))
                    _rk_bgrad.setColorAt(0.75, QColor(rank_title_col.red(), rank_title_col.green(), rank_title_col.blue(), 75))
                    _rk_bgrad.setColorAt(1.0,  QColor(rank_title_col.red(), rank_title_col.green(), rank_title_col.blue(),  0))
                    painter.setPen(QPen(QBrush(_rk_bgrad), 1.0))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawRoundedRect(_rk_rect, _rk_radius, _rk_radius)
                    _rk_tgrad = QLinearGradient(_rk_rect.left(), _rk_rect.top(),
                                                _rk_rect.right(), _rk_rect.top())
                    _rk_tgrad.setColorAt(0.0,  QColor(255, 255, 255,  0))
                    _rk_tgrad.setColorAt(0.2,  QColor(255, 255, 255, 55))
                    _rk_tgrad.setColorAt(0.5,  QColor(255, 255, 255, 35))
                    _rk_tgrad.setColorAt(0.8,  QColor(255, 255, 255, 50))
                    _rk_tgrad.setColorAt(1.0,  QColor(255, 255, 255,  0))
                    painter.setPen(QPen(QBrush(_rk_tgrad), 1.0))
                    painter.drawLine(QPointF(_rk_rect.left() + _rk_radius, _rk_rect.top() + 1),
                                     QPointF(_rk_rect.right() - _rk_radius, _rk_rect.top() + 1))
                painter.restore()

            baseline = ry + row_fm.ascent() + (row_h - row_fm.height()) / 2.0
            cx = px + inner_pad

            rank_color = (_rk_gold   if rank == 1 else
                          _rk_silver if rank == 2 else
                          _rk_bronze if rank == 3 else _rk_def)
            self._draw_text_with_outline(painter, cx, baseline, str(rank),
                                         rank_font, rank_color, _rk_outline, False,
                                         outline_thickness=2)
            cx += col_w[0]

            self._draw_text_with_outline(painter, cx, baseline, str(score),
                                         score_font, rank_score_col, _rk_outline, False,
                                         outline_thickness=2)
            self._ov_draw_score_bar(painter, cx, baseline + 2.0, col_w[1] - 8,
                                    score, max_score, rank_score_col)
            cx += col_w[1]

            self._draw_text_with_outline(painter, cx, baseline, number,
                                         row_font, rank_title_col, _rk_outline, False,
                                         outline_thickness=2)
            cx += col_w[2]

            disp_title = row_fm.elidedText(title, Qt.ElideRight, int(col_w[3] - 16))
            self._draw_text_with_outline(painter, cx, baseline, disp_title,
                                         row_font, rank_name_col, _rk_outline, False,
                                         outline_thickness=2)

        # ── Clear Ranking button ──────────────────────────────────────────────
        btn_h   = 36.0
        btn_w   = 180.0
        btn_x   = px + (panel_w - btn_w) / 2.0
        btn_y   = py + panel_h - 14.0 - btn_h - 10.0   # just above bottom accent
        btn_rect = QRectF(btn_x, btn_y, btn_w, btn_h)
        self._ranking_clear_btn_rect = btn_rect

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        # Fill — deep red glass
        btn_fill = QLinearGradient(btn_rect.topLeft(), btn_rect.bottomLeft())
        btn_fill.setColorAt(0.0, QColor(180, 30, 30, 210))
        btn_fill.setColorAt(1.0, QColor(120, 10, 10, 210))
        painter.setBrush(QBrush(btn_fill))
        painter.setPen(Qt.NoPen)
        painter.drawRoundedRect(btn_rect, btn_h / 2, btn_h / 2)
        # Top shine
        shine_clip = QPainterPath()
        shine_clip.addRoundedRect(btn_rect, btn_h / 2, btn_h / 2)
        painter.setClipPath(shine_clip)
        shine_g = QLinearGradient(btn_rect.left(), btn_rect.top(),
                                  btn_rect.left(), btn_rect.top() + btn_h * 0.45)
        shine_g.setColorAt(0.0, QColor(255, 255, 255, 60))
        shine_g.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(QBrush(shine_g))
        painter.setPen(Qt.NoPen)
        painter.drawRect(QRectF(btn_rect.left(), btn_rect.top(), btn_w, btn_h * 0.45))
        painter.setClipping(False)
        # Border
        painter.setPen(QPen(QColor(255, 100, 100, 160), 1.2))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(btn_rect.adjusted(0.6, 0.6, -0.6, -0.6), btn_h / 2, btn_h / 2)
        # Label
        btn_font = QFont("Arial", 13, QFont.Bold)
        painter.setFont(btn_font)
        painter.setPen(QColor(0, 0, 0, 80))
        painter.drawText(btn_rect.translated(0, 1), Qt.AlignCenter, "🗑  Clear Ranking")
        painter.setPen(QColor(255, 220, 220, 245))
        painter.drawText(btn_rect, Qt.AlignCenter, "🗑  Clear Ranking")
        painter.restore()

        # ── Bottom accent ─────────────────────────────────────────────────────
        self._ov_draw_divider(painter, px + inner_pad, py + panel_h - 14,
                              avail, _rk_div_r, _rk_div_l, 1.5)


    # ── New Song Animation Helpers ────────────────────────────────────────────

    def start_newsong_animation(self):
        """Call this whenever a new page of songs becomes visible."""
        import time
        self._ns_anim_start_ms = int(time.monotonic() * 1000)
        self._ns_anim_running  = True
        if not self._ns_anim_timer.isActive():
            self._ns_anim_timer.start()

    def _ns_anim_tick(self):
        """Timer slot: repaint while animation is running; stop when done."""
        import time
        page_size   = getattr(self, 'newsong_songs_per_page', 10)
        start_idx   = self.new_songs_page * page_size
        actual_rows = len(self.new_songs_list[start_idx: start_idx + page_size])
        delay_ms    = max(0, self.newsong_anim_delay_ms)
        dur_ms      = max(50, self.newsong_anim_duration_ms)
        elapsed     = int(time.monotonic() * 1000) - self._ns_anim_start_ms
        last_start  = delay_ms * max(0, actual_rows - 1)
        if elapsed >= last_start + dur_ms:
            self._ns_anim_running = False
            self._ns_anim_timer.stop()
        self._schedule_repaint()

    def _ns_row_progress(self, row_index: int) -> float:
        """
        Returns 0.0–1.0 progress for a single row at current time.
        Uses monotonic clock so it is immune to wall-clock jumps.
        Always returns 1.0 when animation is not running (no idle cost).
        """
        if not self._ns_anim_running:
            return 1.0
        import time
        elapsed  = int(time.monotonic() * 1000) - self._ns_anim_start_ms
        delay_ms = max(0, self.newsong_anim_delay_ms)
        dur_ms   = max(50, self.newsong_anim_duration_ms)
        row_start = delay_ms * row_index
        t = (elapsed - row_start) / dur_ms
        return max(0.0, min(1.0, t))

    # ── Easing helpers (static, no allocations) ──────────────────────────────
    @staticmethod
    def _ease_out_cubic(t: float) -> float:
        return 1.0 - (1.0 - t) ** 3

    @staticmethod
    def _ease_out_back(t: float) -> float:
        c1 = 1.70158
        c3 = c1 + 1.0
        return 1.0 + c3 * (t - 1.0) ** 3 + c1 * (t - 1.0) ** 2

    def draw_new_songs(self, painter: QPainter, w: float, h: float):
        page_size    = getattr(self, 'newsong_songs_per_page', 10)
        start_idx    = self.new_songs_page * page_size
        page_items   = self.new_songs_list[start_idx: start_idx + page_size]
        total_pages  = max(1, (len(self.new_songs_list) + page_size - 1) // page_size)
        current_page = self.new_songs_page + 1

        # ── Panel geometry ────────────────────────────────────────────────────
        panel_w = w * 0.80
        panel_h = h * 0.86
        px = (w - panel_w) / 2.0
        py = (h - panel_h) / 2.0
        inner_pad = 28.0
        avail = panel_w - inner_pad * 2

        # ── Resolve colors from instance settings ─────────────────────────────
        panel_col  = QColor(self.newsong_panel_color)
        panel_col.setAlpha(int(self.newsong_panel_opacity / 100.0 * 255))
        title_col  = QColor(self.newsong_title_color)
        name_col   = QColor(self.newsong_name_color)
        artist_col = QColor(self.newsong_artist_color)
        code_col   = QColor(self.newsong_code_color)
        row_hl_col = QColor(self.newsong_row_hl_color)
        radius     = float(self.newsong_corner_radius)

        # Adaptive outline & panel border — invisible on light panels, subtle on dark
        _is_light = self._is_light_color(QColor(self.newsong_panel_color))
        _outline  = QColor(0, 0, 0, 0) if _is_light else QColor(0, 0, 0, 110)
        # Panel border: faint dark stroke on light bg, none on dark
        _border   = QColor(0, 0, 0, 40) if _is_light else QColor(255, 255, 255, 0)

        # ── Panel ─────────────────────────────────────────────────────────────
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(_border, 1.5) if _is_light else Qt.NoPen)
        painter.setBrush(QBrush(panel_col))
        painter.drawRoundedRect(QRectF(px, py, panel_w, panel_h), radius, radius)
        painter.restore()

        # ── Adaptive accent colors (light vs dark panel) ──────────────────────
        _ov = self._ns_ov_colors()
        _ov_alt_row   = _ov['alt_row']
        _ov_div_l     = _ov['div_l']
        _ov_div_r     = _ov['div_r']
        _ov_badge_bg  = _ov['badge_bg']
        _ov_badge_txt = _ov['badge_txt']
        _ov_tag_bg    = _ov['tag_bg']
        _ov_tag_bd    = _ov['tag_bd']
        _ov_tag_txt   = _ov['tag_txt']

        # ── Title + page badge ────────────────────────────────────────────────
        header_sz  = max(12, self.newsong_header_font_size)
        title_font = QFont("Arial", header_sz, QFont.Bold)
        title_fm   = QFontMetrics(title_font)
        title_y    = py + 18 + title_fm.ascent() + 4
        # Subtle glow — use a darkened version of the title color so it reads
        # as a soft inner halo rather than a thick outer stroke.
        # We darken by blending toward black at ~60%, low alpha.
        _gc = title_col
        _title_glow_col = QColor(int(_gc.red() * 0.5), int(_gc.green() * 0.5),
                                 int(_gc.blue() * 0.5), 70)
        self._draw_text_with_outline(painter, px + inner_pad, title_y, "New Songs",
                                     title_font, title_col, QColor(0, 0, 0, 0),
                                     glow_enabled=True,
                                     glow_color=_title_glow_col,
                                     glow_strength=2,
                                     outline_thickness=0)

        badge_text = f"Page {current_page} / {total_pages}"
        badge_font = QFont("Arial", 14, QFont.Bold)
        badge_fm   = QFontMetrics(badge_font)
        badge_pad  = 14
        badge_w    = badge_fm.horizontalAdvance(badge_text) + badge_pad * 2
        badge_h    = 28.0
        badge_x    = px + panel_w - inner_pad - badge_w
        badge_y    = py + 22.0
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        _pill_rect = QRectF(badge_x, badge_y, badge_w, badge_h)
        _pill_r    = badge_h / 2.0
        if _is_light:
            # Light theme — keep original solid accent pill, it reads clearly
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(_ov_badge_bg))
            painter.drawRoundedRect(_pill_rect, _pill_r, _pill_r)
        else:
            # Dark theme — glassmorphic frosted pill with accent color
            _pill_frost = QColor(title_col.red(), title_col.green(), title_col.blue(), 45)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(_pill_frost))
            painter.drawRoundedRect(_pill_rect, _pill_r, _pill_r)
            # Colored shimmer border
            _pill_bgrad = QLinearGradient(_pill_rect.left(), _pill_rect.top(),
                                          _pill_rect.right(), _pill_rect.top())
            _pill_bgrad.setColorAt(0.0,  QColor(title_col.red(), title_col.green(), title_col.blue(),   0))
            _pill_bgrad.setColorAt(0.3,  QColor(title_col.red(), title_col.green(), title_col.blue(), 160))
            _pill_bgrad.setColorAt(0.5,  QColor(255, 255, 255, 90))
            _pill_bgrad.setColorAt(0.7,  QColor(title_col.red(), title_col.green(), title_col.blue(), 140))
            _pill_bgrad.setColorAt(1.0,  QColor(title_col.red(), title_col.green(), title_col.blue(),   0))
            painter.setPen(QPen(QBrush(_pill_bgrad), 1.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(_pill_rect, _pill_r, _pill_r)
            # Inner top specular line
            _pill_tgrad = QLinearGradient(_pill_rect.left(), _pill_rect.top(),
                                          _pill_rect.right(), _pill_rect.top())
            _pill_tgrad.setColorAt(0.0,  QColor(255, 255, 255,  0))
            _pill_tgrad.setColorAt(0.25, QColor(255, 255, 255, 80))
            _pill_tgrad.setColorAt(0.5,  QColor(255, 255, 255, 50))
            _pill_tgrad.setColorAt(0.75, QColor(255, 255, 255, 70))
            _pill_tgrad.setColorAt(1.0,  QColor(255, 255, 255,  0))
            painter.setPen(QPen(QBrush(_pill_tgrad), 1.0))
            painter.drawLine(QPointF(_pill_rect.left()  + _pill_r, _pill_rect.top() + 1),
                             QPointF(_pill_rect.right() - _pill_r, _pill_rect.top() + 1))
        painter.restore()
        self._draw_text_with_outline(
            painter,
            badge_x + badge_pad,
            badge_y + badge_fm.ascent() + (badge_h - badge_fm.height()) / 2.0,
            badge_text, badge_font, _ov_badge_txt, QColor(0, 0, 0, 0), False)

        # ── Divider ───────────────────────────────────────────────────────────
        # Anchored below actual title text so it never overlaps
        div_y = py + 18 + title_fm.height() + 14.0
        self._ov_draw_divider(painter, px + inner_pad, div_y, avail,
                              _ov_div_r, _ov_div_l)

        # ── Column headers ────────────────────────────────────────────────────
        head_font = QFont("Arial", 13, QFont.Bold)
        col_y = div_y + 22.0
        col_w = [avail * 0.12, avail * 0.55, avail * 0.33]
        cx = px + inner_pad
        for hdr in ["NO.", "TITLE", "ARTIST"]:
            self._draw_text_with_outline(painter, cx, col_y, hdr, head_font,
                                         code_col, QColor(0, 0, 0, 0), False)
            cx += col_w[["NO.","TITLE","ARTIST"].index(hdr)]

        # ── Data rows ─────────────────────────────────────────────────────────
        row_sz      = max(10, self.newsong_font_size)
        row_font    = QFont("Arial", row_sz, QFont.Bold)
        row_fm      = QFontMetrics(row_font)
        artist_font = QFont("Arial", max(10, row_sz - 4))
        artist_fm   = QFontMetrics(artist_font)
        tag_font    = QFont("Arial", 11, QFont.Bold)
        tag_fm      = QFontMetrics(tag_font)
        start_y     = col_y + 12.0
        # Use actual available height: from start_y to the bottom accent line (14px reserve).
        # Row height fills the full content area exactly — no fixed pixel cap — so the
        # panel looks complete at all resolutions (720p, 1080p, 4K) instead of leaving
        # empty space at the bottom on larger displays.
        avail_row_h = (py + panel_h - 14.0) - start_y
        row_h       = avail_row_h / max(len(page_items), 1)


        anim_mode = self.newsong_row_animation  # 'Fade In','Slide In','Zoom In','Bounce In','None'

        for i, item in enumerate(page_items):
            num    = str(item[0]) if len(item) > 0 else ""
            title  = str(item[1]) if len(item) > 1 else ""
            artist = str(item[2]) if len(item) > 2 else ""
            is_new = len(item) > 3 and bool(item[3])

            ry = start_y + i * row_h

            # ── Per-row animation progress (0.0 → 1.0, staggered) ────────────
            t = self._ns_row_progress(i)  # instantly 1.0 when idle — zero cost

            if anim_mode == 'Fade In':
                alpha   = self._ease_out_cubic(t)
                x_shift = 0.0
                sy      = 1.0
            elif anim_mode == 'Slide In':
                # slide from right, ease-out so it decelerates into position
                alpha   = min(1.0, t * 1.5)
                x_shift = (1.0 - self._ease_out_cubic(t)) * panel_w * 0.18
                sy      = 1.0
            elif anim_mode == 'Zoom In':
                alpha   = min(1.0, t * 1.5)
                x_shift = 0.0
                sy      = 0.35 + 0.65 * self._ease_out_cubic(t)
            elif anim_mode == 'Bounce In':
                # slide + overshoot spring
                alpha   = min(1.0, t * 2.0)
                x_shift = (1.0 - self._ease_out_back(min(t, 1.0))) * panel_w * 0.14
                sy      = 1.0
            elif anim_mode == 'Flicker':
                # Rapid visibility pulses that resolve to fully visible.
                # The first half of the duration flickers; the second half holds solid.
                flicker_count = max(2, getattr(self, 'newsong_flicker_count', 4))
                if t >= 0.5:
                    alpha = 1.0
                else:
                    # t in [0, 0.5) → map to a sawtooth with flicker_count teeth.
                    # Each tooth: fade in quickly then snap off, last tooth stays on.
                    phase = (t / 0.5) * flicker_count          # 0 → flicker_count
                    tooth = phase - int(phase)                  # 0 → 1 sawtooth within tooth
                    alpha = self._ease_out_cubic(tooth)
                x_shift = 0.0
                sy      = 1.0
            elif anim_mode == 'Flip':
                # Vertical flip: row scaleY goes 0 → 1 with a mid-point colour flash.
                # Uses ease_out_back for a slight overshoot snap at the end.
                x_shift = 0.0
                alpha   = min(1.0, t * 2.0)
                # scaleY: starts flat (0), overshoots slightly, settles at 1
                sy      = self._ease_out_back(min(t, 1.0))
                sy      = max(0.0, sy)                         # clamp — no negative scale
            else:  # 'None'
                alpha   = 1.0
                x_shift = 0.0
                sy      = 1.0

            # Skip rows not yet visible — saves all paint work
            if alpha <= 0.005:
                continue

            # ── One outer save/restore wraps ALL per-row drawing ─────────────
            # This is the key fix: setOpacity + translate are set ONCE here and
            # remain active for every nested draw call including _draw_text_with_outline.
            # Inner save()/restore() calls (highlight, NEW badge) inherit these
            # states correctly because QPainter state is a push-down stack.
            painter.save()

            if alpha < 0.999:
                painter.setOpacity(alpha)

            if x_shift > 0.5 or abs(sy - 1.0) > 0.01:
                # Translate so the row slides in from the right
                # Scale vertically around the row's centre (Zoom mode)
                row_cx = px + inner_pad + avail / 2.0
                row_cy = ry + row_h / 2.0
                painter.translate(x_shift, 0.0)          # horizontal slide offset
                if abs(sy - 1.0) > 0.01:
                    painter.translate(row_cx, row_cy)
                    painter.scale(1.0, sy)
                    painter.translate(-row_cx, -row_cy)

            # ── Alternating row highlight ─────────────────────────────────────
            if i % 2 == 1:
                painter.setRenderHint(QPainter.Antialiasing)
                _glass_rect = QRectF(px + inner_pad - 6, ry, avail + 12, row_h)
                _radius = 8.0
                if _is_light:
                    # Light theme — keep original solid tinted highlight
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(row_hl_col))
                    painter.drawRoundedRect(_glass_rect, _radius, _radius)
                else:
                    # Dark theme — glassmorphic frosted glass with accent color tint
                    # Use title_col at low opacity for a colored frost rather than invisible white
                    _frost_col = QColor(title_col.red(), title_col.green(), title_col.blue(), 30)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QBrush(_frost_col))
                    painter.drawRoundedRect(_glass_rect, _radius, _radius)
                    # Shimmer border using title color
                    _border_grad = QLinearGradient(_glass_rect.left(), _glass_rect.top(),
                                                   _glass_rect.right(), _glass_rect.top())
                    _border_grad.setColorAt(0.0,  QColor(title_col.red(), title_col.green(), title_col.blue(),  0))
                    _border_grad.setColorAt(0.25, QColor(title_col.red(), title_col.green(), title_col.blue(), 90))
                    _border_grad.setColorAt(0.5,  QColor(255, 255, 255, 50))
                    _border_grad.setColorAt(0.75, QColor(title_col.red(), title_col.green(), title_col.blue(), 75))
                    _border_grad.setColorAt(1.0,  QColor(title_col.red(), title_col.green(), title_col.blue(),  0))
                    painter.setPen(QPen(QBrush(_border_grad), 1.0))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawRoundedRect(_glass_rect, _radius, _radius)
                    # Inner top specular highlight
                    _top_grad = QLinearGradient(_glass_rect.left(), _glass_rect.top(),
                                                _glass_rect.right(), _glass_rect.top())
                    _top_grad.setColorAt(0.0,  QColor(255, 255, 255,  0))
                    _top_grad.setColorAt(0.2,  QColor(255, 255, 255, 55))
                    _top_grad.setColorAt(0.5,  QColor(255, 255, 255, 35))
                    _top_grad.setColorAt(0.8,  QColor(255, 255, 255, 50))
                    _top_grad.setColorAt(1.0,  QColor(255, 255, 255,  0))
                    painter.setPen(QPen(QBrush(_top_grad), 1.0))
                    painter.drawLine(QPointF(_glass_rect.left() + _radius, _glass_rect.top() + 1),
                                     QPointF(_glass_rect.right() - _radius, _glass_rect.top() + 1))

            baseline       = ry + row_fm.ascent()    + (row_h - row_fm.height())    / 2.0
            small_baseline = ry + artist_fm.ascent() + (row_h - artist_fm.height()) / 2.0
            col_x = px + inner_pad

            self._draw_text_with_outline(painter, col_x, baseline, num,
                                         row_font, code_col, _outline, False,
                                         outline_thickness=2)
            col_x += col_w[0]

            disp_title = row_fm.elidedText(title, Qt.ElideRight, int(col_w[1] - 16))
            self._draw_text_with_outline(painter, col_x, baseline, disp_title,
                                         row_font, name_col, _outline, False,
                                         outline_thickness=2)

            if is_new:
                tag_tw  = tag_fm.horizontalAdvance("NEW")
                tag_pad = 6
                tag_x   = col_x + row_fm.horizontalAdvance(disp_title) + 8
                tag_h   = 18.0
                tag_y   = baseline - tag_fm.ascent() - 2
                painter.save()
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(QPen(_ov_tag_bd, 1.0))
                painter.setBrush(QBrush(_ov_tag_bg))
                painter.drawRoundedRect(QRectF(tag_x, tag_y, tag_tw + tag_pad * 2, tag_h), 4, 4)
                painter.restore()
                self._draw_text_with_outline(painter, tag_x + tag_pad, baseline - 4,
                                             "NEW", tag_font, _ov_tag_txt,
                                             QColor(0, 0, 0, 0), False)
            col_x += col_w[1]

            disp_artist = artist_fm.elidedText(artist, Qt.ElideRight, int(col_w[2] - 12))
            self._draw_text_with_outline(painter, col_x, small_baseline, disp_artist,
                                         artist_font, artist_col, _outline, False,
                                         outline_thickness=1)

            painter.restore()  # restore opacity + translate for this row

        # ── Bottom accent ─────────────────────────────────────────────────────
        self._ov_draw_divider(painter, px + inner_pad, py + panel_h - 14,
                              avail, _ov_div_l, _ov_div_r, 1.5)

        # ── Setup (gear) + Search icons — top-right corner, same as Idle/Select ──
        self._draw_idle_setup_button(painter, w, h)

    def _draw_chip_icon(self, painter: QPainter, rect: QRectF, glyph: str, font_scale: float = 0.58):
        """Shared glassy chip style used for the gear/search icons, on both
        the Idle screen (gear + search) and the Playing screen (search only)."""
        accent = QColor(0, 212, 210, 255)   # matches k_setup.py's _ACCENT_A
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QBrush(QColor(4, 8, 18, 170)))
        painter.setPen(QPen(QColor(accent.red(), accent.green(), accent.blue(), 140), 1.5))
        painter.drawRoundedRect(rect, 8, 8)
        painter.setFont(QFont("Arial", max(14, int(rect.height() * font_scale)), QFont.Bold))
        painter.setPen(QColor(accent.red(), accent.green(), accent.blue(), 230))
        painter.drawText(rect, Qt.AlignCenter, glyph)
        painter.restore()

    def _draw_playing_search_button(self, painter: QPainter, w: float, h: float):
        """
        Draws a small search icon (🔍) in the top-right corner while a song
        is playing, so the user can open search without stopping playback.
        Mirrors the Idle screen's search chip but omits the gear (Setup is
        not offered mid-playback).
        """
        if not self.show_top_icons or getattr(self, 'external_navigation', False):
            self._playing_search_btn_rect = None
            return
        padding = 40.0
        icon_sz = max(34.0, min(48.0, h * 0.045))

        search_rect = QRectF(w - padding - icon_sz, 18.0, icon_sz, icon_sz)
        self._playing_search_btn_rect = QRectF(search_rect)

        self._draw_chip_icon(painter, search_rect, "🔍", font_scale=0.5)

    def handle_playing_click(self, x: float, y: float) -> bool:
        """
        Called by the main window when a click lands during PLAYING state.
        Returns True if the click hit the search icon and was consumed.
        """
        pt = QPointF(x, y)
        if self._playing_search_btn_rect is not None and self._playing_search_btn_rect.contains(pt):
            self.search_requested.emit()
            return True
        return False

    def _draw_idle_voucher(self, painter: QPainter, w: float, h: float):
        """Voucher entry section: one underlined slot per code character
        (typed characters sit on the underlines — no zeros) plus a hint /
        error line, all on a slightly transparent rounded panel. The
        'Enter Voucher' greeting itself lives in the bottom text cycle."""
        n = max(1, int(self.voucher_code_len))
        fm = QFontMetrics(self.idle_code_font)
        slot_w = float(fm.horizontalAdvance("W")) * 1.15
        slot_gap = slot_w * 0.35
        total_w = n * slot_w + (n - 1) * slot_gap

        # Hint / error line (shrunk to fit the panel if needed)
        msg = self.voucher_message
        tf = QFont(self.idle_title_font)
        fm_t = QFontMetrics(tf)
        max_msg_w = w - 120.0
        if msg and fm_t.horizontalAdvance(msg) > max_msg_w:
            tf.setPointSizeF(max(10.0, tf.pointSizeF() * max_msg_w / fm_t.horizontalAdvance(msg)))
            fm_t = QFontMetrics(tf)
        msg_h = float(fm_t.height()) if msg else 0.0
        msg_w = float(fm_t.horizontalAdvance(msg)) if msg else 0.0

        code_h = float(fm.height())
        pad_x, pad_y = 44.0, 26.0
        inner_gap = 18.0 if msg else 0.0
        panel_w = max(total_w, msg_w) + pad_x * 2
        panel_h = code_h + inner_gap + msg_h + pad_y * 2
        panel = QRectF((w - panel_w) / 2.0, h * 0.50 - panel_h / 2.0, panel_w, panel_h)

        ac = QColor(self.idle_code_color)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        # Translucent panel
        painter.setBrush(QColor(8, 10, 22, 120))
        painter.setPen(QPen(QColor(ac.red(), ac.green(), ac.blue(), 90), 1.2))
        painter.drawRoundedRect(panel, 22.0, 22.0)

        # Slots
        x0 = panel.left() + (panel_w - total_w) / 2.0
        base_y = panel.top() + pad_y + float(fm.ascent())
        line_y = panel.top() + pad_y + code_h - float(fm.descent()) * 0.2
        thick = max(3.0, h * 0.006)
        buf = self.voucher_buffer[:n]
        for i in range(n):
            sx = x0 + i * (slot_w + slot_gap)
            filled = i < len(buf)
            is_next = (i == len(buf))
            pen_color = QColor(ac)
            if not filled and not is_next:
                pen_color.setAlpha(150)
            painter.setPen(QPen(pen_color, thick + (2.0 if is_next else 0.0),
                                Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(sx, line_y), QPointF(sx + slot_w, line_y))
            if filled:
                ch = buf[i]
                cw = float(fm.horizontalAdvance(ch))
                self._draw_text_with_outline(
                    painter, sx + (slot_w - cw) / 2.0, base_y, ch,
                    self.idle_code_font, self.idle_code_color, self.song_code_outline_color,
                    glow_enabled=self.idle_glow_enabled, glow_color=self.idle_code_color,
                    glow_strength=5)
        painter.restore()

        if msg:
            color = QColor("red") if self.voucher_error else self.current_title_color
            self._draw_text_with_outline(
                painter, (w - msg_w) / 2.0,
                panel.top() + pad_y + code_h + inner_gap + float(fm_t.ascent()),
                msg, tf, color, self.song_title_outline_color,
                glow_enabled=self.idle_glow_enabled, glow_color=color, glow_strength=5)

    def _draw_credit_pill(self, painter: QPainter, w: float, h: float):
        """Coin Mode credit counter in the Minimal glass style: a small 'C'
        chip and a number chip, right-aligned under the search/gear icons."""
        if not self.credit_visible:
            return
        padding = 40.0
        icon_sz = max(34.0, min(48.0, h * 0.045))
        top = (18.0 + icon_sz + 10.0) if self.show_top_icons else 18.0

        font = QFont(self.playback_input_font)
        font.setBold(True)
        scale = getattr(self, 'minimal_pill_scale', 1.0)
        font.setPointSizeF(max(8.0, font.pointSizeF() * scale))
        fm = QFontMetrics(font)

        num = f"{self.credit_balance:02d}"
        box_h = float(fm.height()) + 10.0
        c_w = box_h
        n_w = max(float(fm.horizontalAdvance("00")), float(fm.horizontalAdvance(num))) + 28.0
        gap = 4.0
        right = w - padding
        c_rect = QRectF(right - n_w - gap - c_w, top, c_w, box_h)
        n_rect = QRectF(right - n_w, top, n_w, box_h)

        ac = self.playback_input_color
        r_, g_, b_, _ = ac.getRgb()
        low = self.credit_balance <= 0

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setFont(font)
        for rect, label, is_c in ((c_rect, "C", True), (n_rect, num, False)):
            painter.setBrush(QColor(8, 10, 22, 210))
            painter.setPen(QPen(QColor(r_, g_, b_, 120), 1.2))
            painter.drawRoundedRect(rect, 7.0, 7.0)
            # top shine
            painter.setPen(Qt.NoPen)
            shine = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.top() + rect.height() * 0.5)
            shine.setColorAt(0.0, QColor(255, 255, 255, 45))
            shine.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(QBrush(shine))
            painter.drawRoundedRect(QRectF(rect.left(), rect.top(), rect.width(), rect.height() * 0.5), 7.0, 7.0)
            # text
            painter.setPen(QColor(0, 0, 0, 120))
            painter.drawText(rect.translated(0, 1), Qt.AlignCenter, label)
            if not is_c and low:
                painter.setPen(QColor(255, 90, 90))
            else:
                painter.setPen(ac if is_c else QColor(255, 255, 255))
            painter.drawText(rect, Qt.AlignCenter, label)
        painter.restore()

    def draw_idle_select(self, painter: QPainter, w: float, h: float):
        # ── COIN MODE: voucher screen replaces the normal idle select ────────
        if self.idle_text == "Enter Voucher":
            self._draw_idle_voucher(painter, w, h)
            self._draw_idle_bottom_cycle_text(painter, w, h)   # Enter Voucher <-> Megaoke
            self._draw_idle_setup_button(painter, w, h)
            return
        # ── MINIMAL STYLE ────────────────────────────────────────────────────
        if self.idle_select_style == 'Minimal':
            self._draw_idle_select_minimal(painter, w, h)
        else:
            # ── DEFAULT STYLE ────────────────────────────────────────────────
            self._draw_idle_select_default(painter, w, h)

        # ── Bottom brand-text cycle ("Select a Song" <-> "Megaoke") — shared
        # by both idle sub-styles; hidden while Loading/Next Song is active.
        self._draw_idle_bottom_cycle_text(painter, w, h)

        # ── Reservation-queue resume hint ("Press Next to play..." / "Enter
        # song number to play.") — standalone routine, shown only while the
        # queue still has songs waiting.
        self.draw_idle_queue_resume_hint(painter, w, h)

        # ── Setup (gear) + Search icons — top-right corner, both sub-styles ──
        self._draw_idle_setup_button(painter, w, h)

    def _draw_idle_bottom_cycle_text(self, painter: QPainter, w: float, h: float):
        """Draws the current entry of the bottom idle brand-text cycle
        ("Select a Song" / "Megaoke"), anchored near the bottom of the
        screen. Hidden entirely during the blank gap between entries, and
        cut instantly the moment a new song is Loading / about to play."""
        if self.idle_text in ("Loading", "Next Song"):
            return
        if self.idle_bottom_blank:
            return
        if not self.idle_bottom_texts:
            return

        idx = self.idle_bottom_index % len(self.idle_bottom_texts)
        text = self.idle_bottom_texts[idx]
        # Coin Mode lockout: the "Select a Song" slot reads "Enter Voucher"
        # (Enter Voucher > Megaoke > Enter Voucher > Megaoke ...).
        if self.idle_text == "Enter Voucher" and idx == 0:
            text = "Enter Voucher"
        if not text:
            return

        fm = QFontMetrics(self.idle_text_font)
        text_w = float(fm.horizontalAdvance(text))
        margin_bottom = float(getattr(self, 'idle_bottom_text_gap', 50))
        text_x = (w - text_w) / 2.0
        text_y = h - margin_bottom

        self._draw_text_with_outline(
            painter, text_x, text_y, text,
            self.idle_text_font, self.idle_text_color, self.song_outline_color,
            glow_enabled=self.idle_glow_enabled,
            glow_color=self.idle_text_color, glow_strength=5)

    def draw_idle_queue_resume_hint(self, painter: QPainter, w: float, h: float):
        """
        Standalone hint shown on the idle Select-Song screen while the
        reservation queue still has songs waiting (e.g. right after Stop is
        pressed but the queue is not empty):

            "Press Next to play the next song on queue or Enter song
             number to play."

        This is a dedicated paint routine — it does not call or repurpose
        _draw_idle_input_pill, the greeting-cycling code, _info_pill, etc.

        Positioning is style-aware:
          • Default idle style  → centered, directly below the 000000 code
                                   block (anchored off _idle_default_block_bottom_y).
          • Minimal idle style  → centered, near the top, directly under the
                                   reservation queue badge/codes (anchored
                                   off _reservation_row_bottom_y).
        """
        total_count = (self.total_reservations
                       if self.total_reservations is not None
                       else len(self.reservation_list))
        if total_count <= 0:
            return

        # Don't show it during the Loading / Next-Song transition states, or
        # while the user is actively typing a song code.
        if self.idle_text in ("Next Song", "Loading"):
            return
        if self.idle_song_code and self.idle_song_code != "000000":
            return

        font_family = getattr(self, 'idle_song_code_font_family', None) or self.font().family()
        font_size = max(22.0, min(38.0, h * 0.035))
        hint_font = QFont(font_family, int(font_size))
        hint_font.setBold(True)
        fm_hint = QFontMetrics(hint_font)

        # Always shown as exactly two lines, split at "or".
        lines: List[str] = [
            "Press Next to play the next song on queue",
            "or Enter song number to play.",
        ]

        line_h = float(fm_hint.height())

        if self.idle_select_style == 'Minimal':
            y_start = getattr(self, '_reservation_row_bottom_y', 22.0) + 14.0
        else:
            y_start = getattr(self, '_idle_default_block_bottom_y', h / 2.0) + 26.0

        hint_color = getattr(self, 'current_title_color', QColor("#ffe066"))
        outline_color = getattr(self, 'song_title_outline_color', QColor("#000000"))

        current_y = y_start + float(fm_hint.ascent())
        for line in lines:
            line_w = float(fm_hint.horizontalAdvance(line))
            line_x = (w - line_w) / 2.0
            self._draw_text_with_outline(
                painter, line_x, current_y, line,
                hint_font, hint_color, outline_color,
                glow_enabled=False)
            current_y += line_h

    def _draw_idle_setup_button(self, painter: QPainter, w: float, h: float):
        """
        Draws two clickable icons in the top-right corner of the Idle
        (Select Song) screen:
          - a search icon (🔍), immediately to the left of the gear
          - a gear icon, which opens the Setup overlay (same as Ctrl+S)
        Mirrors the glassy chip style used for the gear icon in
        k_setup.py's own title bar.
        """
        # NOTE: the Minimal idle style's input pill (_draw_idle_input_pill) is
        # left-anchored but capped to a max width of (w - 40px margin), so its
        # right edge never passes x = w - 40. Using the same 40px margin here
        # guarantees these icons never overlap it, regardless of title length.
        if not self.show_top_icons or getattr(self, 'external_navigation', False):
            self._idle_setup_btn_rect = None
            self._idle_search_btn_rect = None
            return
        padding  = 40.0
        icon_sz  = max(34.0, min(48.0, h * 0.045))
        icon_gap = 10.0

        gear_rect = QRectF(w - padding - icon_sz, 18.0, icon_sz, icon_sz)
        self._idle_setup_btn_rect = QRectF(gear_rect)

        search_rect = QRectF(gear_rect.left() - icon_gap - icon_sz, 18.0, icon_sz, icon_sz)
        self._idle_search_btn_rect = QRectF(search_rect)

        self._draw_chip_icon(painter, search_rect, "🔍", font_scale=0.5)
        self._draw_chip_icon(painter, gear_rect, "⚙")

    # ── Idle screen click — hit-test the Setup gear / Search icons ───────────
    def handle_idle_select_click(self, x: float, y: float) -> bool:
        """
        Called by the main window when a click lands during IDLE state, in
        either 'SELECT' or 'NEW_SONGS' idle_mode (both draw the same gear +
        search chips in the top-right corner).
        Returns True if the click hit the gear or search icon and was consumed.
        """
        pt = QPointF(x, y)
        if self._idle_search_btn_rect is not None and self._idle_search_btn_rect.contains(pt):
            self.search_requested.emit()
            return True
        if self._idle_setup_btn_rect is not None and self._idle_setup_btn_rect.contains(pt):
            self.setup_requested.emit()
            return True
        return False

    def _draw_idle_select_minimal(self, painter: QPainter, w: float, h: float):
        """
        Minimal idle style:
        - Only the cycling greeting is shown (centred).
        - When the user is typing a code (idle_song_code != '000000'), a small
          pill banner appears at the top showing the partial code and the
          resolved title (if any), mirroring the PLAYING-state input pill.

        Layout modes (minimal_greeting_layout):
          'Image Bottom, Text Center'  — greeting text centred, image anchored bottom (default)
          'Text Bottom, Image Center'  — image centred, greeting text anchored bottom
          'Text Only'                  — greeting text centred, no image drawn
          'Image Only'                 — image centred, no greeting text drawn
        """
        layout = getattr(self, 'minimal_greeting_layout', 'Image Bottom, Text Center')

        # 2. Status pill for Loading / Next Song — pill only, no centered text
        if self.idle_text in ("Loading", "Next Song"):
            self._draw_idle_input_pill(painter, w, "", self.idle_text, "")
            return

        # 1. Greeting 1 / Greeting 2 are static (not cycled) and are cut
        # instantly the moment the user starts typing a song code.
        code_str = self.idle_song_code
        is_typing = bool(code_str) and code_str != "000000"
        greeting_lines = []
        if not is_typing:
            if self.idle_greeting_1_text:
                greeting_lines.append(self.idle_greeting_1_text)
            if self.idle_greeting_2_text:
                greeting_lines.append(self.idle_greeting_2_text)

        greeting_colors = [self.idle_greeting_1_color, self.idle_greeting_2_color][:len(greeting_lines)]

        fm_text = QFontMetrics(self.idle_greeting_font)
        text_h = float(fm_text.height())
        gap = float(getattr(self, 'idle_greeting_gap', 12))
        total_greeting_h = text_h * len(greeting_lines) + gap * max(0, len(greeting_lines) - 1)

        def _draw_greeting_centered(y_offset=0.0):
            """Draw the greeting block centred vertically with optional offset."""
            y_start = (h - total_greeting_h) / 2.0 + y_offset
            current_y = y_start + float(fm_text.ascent())
            for line, color in zip(greeting_lines, greeting_colors):
                text_w = float(fm_text.horizontalAdvance(line))
                text_x = (w - text_w) / 2.0
                self._draw_text_with_outline(
                    painter, text_x, current_y, line,
                    self.idle_greeting_font, color, self.song_outline_color,
                    glow_enabled=self.idle_glow_enabled,
                    glow_color=color, glow_strength=5)
                current_y += text_h + gap

        def _draw_greeting_bottom():
            """Draw the greeting block anchored to the bottom of the screen."""
            margin_bottom = 30.0
            y_start = h - total_greeting_h - margin_bottom
            current_y = y_start + float(fm_text.ascent())
            for line, color in zip(greeting_lines, greeting_colors):
                text_w = float(fm_text.horizontalAdvance(line))
                text_x = (w - text_w) / 2.0
                self._draw_text_with_outline(
                    painter, text_x, current_y, line,
                    self.idle_greeting_font, color, self.song_outline_color,
                    glow_enabled=self.idle_glow_enabled,
                    glow_color=color, glow_strength=5)
                current_y += text_h + gap

        if layout == 'Text Only':
            # No image — greeting centred (slight upward nudge like original)
            _draw_greeting_centered(y_offset=-40.0)

        elif layout == 'Image Only':
            # No greeting text — image centred vertically
            if self.idle_greeting_image_enabled:
                self._draw_idle_greeting_image(painter, w, h, position='center')

        elif layout == 'Text Bottom, Image Center':
            # Image centred vertically, greeting text pinned to bottom
            if self.idle_greeting_image_enabled:
                self._draw_idle_greeting_image(painter, w, h, position='center')
            _draw_greeting_bottom()

        else:
            # Default: 'Image Bottom, Text Center'
            # Greeting centred (nudged upward), image anchored at bottom
            _draw_greeting_centered(y_offset=-40.0)
            if self.idle_greeting_image_enabled:
                self._draw_idle_greeting_image(painter, w, h, position='bottom')

        # 3. Typing pill — only shown when user has started entering a code
        if is_typing:
            self._draw_idle_input_pill(painter, w, code_str,
                                       self.idle_song_title, self.idle_song_artist)

    def _draw_idle_greeting_image(self, painter: QPainter, w: float, h: float, position: str = 'bottom'):
        """
        Draws the greeting image strip.
        Supports:
          - Single mode: one static image or animated GIF, always visible.
          - By Folders mode: cycles through images in a folder with a show
            period and a blank hide period between images.

        position: 'bottom' — anchored to the bottom of the screen (default)
                  'center' — centred vertically on the screen
        """
        # Determine which pixmap to draw
        target_pix: Optional[QPixmap] = None

        if self.idle_greeting_image_mode == 'Single':
            if self._idle_gi_movie and self._idle_gi_movie.isValid():
                target_pix = self._idle_gi_movie.currentPixmap()
            elif self._idle_gi_pixmap and not self._idle_gi_pixmap.isNull():
                target_pix = self._idle_gi_pixmap

        elif self.idle_greeting_image_mode == 'By Folders':
            if not self._idle_gi_folder_visible:
                return  # blank gap — nothing to draw
            if self._idle_gi_folder_current_movie and self._idle_gi_folder_current_movie.isValid():
                target_pix = self._idle_gi_folder_current_movie.currentPixmap()
            elif self._idle_gi_folder_current_pixmap and not self._idle_gi_folder_current_pixmap.isNull():
                target_pix = self._idle_gi_folder_current_pixmap

        if not target_pix or target_pix.isNull():
            return

        # Compute target dimensions
        strip_h = h * (max(5, min(60, self.idle_greeting_image_height_pct)) / 100.0)
        aspect  = target_pix.width() / max(1, target_pix.height())
        strip_w = strip_h * aspect

        # Clamp width to screen width
        if strip_w > w:
            strip_w = w
            strip_h = strip_w / aspect

        # Vertical position
        margin_bottom = 60.0
        if position == 'center':
            img_y = (h - strip_h) / 2.0
        else:  # 'bottom'
            img_y = h - strip_h - margin_bottom

        # Horizontal alignment
        align = getattr(self, 'idle_greeting_image_align', 'Center')
        margin_side = 20.0
        if align == 'Left':
            img_x = margin_side
        elif align == 'Right':
            img_x = w - strip_w - margin_side
        else:  # Center
            img_x = (w - strip_w) / 2.0

        painter.save()
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
        dest_rect = QRectF(img_x, img_y, strip_w, strip_h)
        painter.drawPixmap(dest_rect, target_pix, QRectF(target_pix.rect()))
        painter.restore()

    def _draw_idle_input_pill(self, painter: QPainter, w: float,
                               code: str, title: str, artist: str):
        """
        Glassmorphic frosted-glass pill at the top of the screen (Minimal idle
        style) showing the currently typed code + resolved title/artist.

        Visual layers (bottom → top):
          1. Dark frosted base
          2. Accent-colour tint gradient (horizontal)
          3. Top-shine highlight (vertical, upper ~40 %)
          4. Bottom warm reflection (vertical, lower ~28 %)
          5. Crisp border with accent tint
          6. Left accent bar (vertical stripe — keyboard icon side)
          7. Text shadow + main text
        """
        font = self.playback_input_font
        fm   = QFontMetrics(font)

        # ── Apply pill scale (Minimal mode setting) ───────────────────────────
        scale = getattr(self, 'minimal_pill_scale', 1.0)
        if scale != 1.0:
            scaled_size = max(6.0, font.pointSizeF() * scale)
            font = QFont(font)
            font.setPointSizeF(scaled_size)
            fm = QFontMetrics(font)

        # ── Build display string ──────────────────────────────────────────────
        if not code:
            # Status-only mode (e.g. Loading / Next Song) — no code or keyboard icon.
            # "Loading" is shown at the top as "Please wait...".
            if title == "Loading":
                title = "Please wait..."
            if title and artist:
                raw_label = f"  {title} — {artist}"
            elif title:
                raw_label = f"  {title}"
            else:
                raw_label = "  …"
        else:
            display_code = code.zfill(6)
            if title and artist:
                raw_label = f"⌨  {display_code} : {title} - {artist}"
            elif title:
                raw_label = f"⌨  {display_code} : {title}"
            else:
                raw_label = f"⌨  {display_code}"

        # ── Geometry ──────────────────────────────────────────────────────────
        h_pad    = 28.0 * scale  # horizontal inner padding
        v_pad    = 5.0  * scale  # vertical inner padding (reduced for slimmer pill)
        margin   = 40.0          # min gap from screen edges (keep fixed)

        text_h   = float(fm.height())
        pill_h   = text_h + v_pad * 2
        max_pill_w = w - margin * 2
        radius   = pill_h / 2.0      # true capsule — capped so it never exceeds half-height

        # Elide text if it won't fit
        label = fm.elidedText(raw_label, Qt.ElideRight, int(max_pill_w - h_pad * 2))
        pill_w = min(float(fm.horizontalAdvance(label)) + h_pad * 2, max_pill_w)

        pill_x = margin          # left-aligned with the same margin used for clamping

        # ── Pill vertical position ────────────────────────────────────────────
        # Default: 36 px from top — clears the contextual-buttons row.
        # The glassmorphic reserve bar (badge + code band) is drawn at the very
        # top of the screen by _draw_persistent_overlays_default() whenever the
        # Default (glassmorphic) overlay style is active — regardless of which
        # idle *select* style (Default / Minimal) is in use. When that bar is
        # visible we push this pill down so it sits just below the bar instead
        # of overlapping it; with no reservations queued, the bar isn't drawn
        # at all, so the pill stays at its normal spot above where the bar
        # would have been.
        pill_y = 36.0
        _has_queue = (self.total_reservations or len(self.reservation_list)) > 0
        _overlay_is_default = getattr(self, 'overlay_ui_style', 'Default') == 'Default'
        if (self.ui_state == 'IDLE'
                and self.show_reservation_queue
                and _has_queue
                and _overlay_is_default):
            # Mirror the row-height formula used in _draw_persistent_overlays_default
            # so the pill clears the badge + code band row precisely.
            _ov_pad   = 22.0
            _bf       = QFont(self.queue_font)
            _bf.setPointSizeF(self.queue_font.pointSizeF() * 1.2)
            _bf.setBold(True)
            _band_h   = float(QFontMetrics(self.queue_font).height()) + 16.0
            _badge_h  = _band_h
            _row_h    = max(_band_h, _badge_h)
            pill_y    = _ov_pad + _row_h + 8.0   # 8 px breathing gap

        rect = QRectF(pill_x, pill_y, pill_w, pill_h)

        # ── Shape helper: plain rectangle path ────────────────────────────────
        def _pill_path(rx, ry, rw, rh, r):
            """QPainterPath for a plain rectangle (square corners)."""
            path = QPainterPath()
            path.addRect(QRectF(rx, ry, rw, rh))
            return path

        pill_path  = _pill_path(pill_x, pill_y, pill_w, pill_h, radius)
        # Inset path for border (0.5 px inset on all sides)
        border_path = _pill_path(pill_x + 0.5, pill_y + 0.5,
                                  pill_w - 1.0, pill_h - 1.0, max(1.0, radius - 0.5))

        # ── Accent colour (reuse playback_input_color) ────────────────────────
        ac = self.playback_input_color
        r_, g_, b_, _ = ac.getRgb()

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        # ── 1. Dark frosted base ──────────────────────────────────────────────
        painter.setBrush(QColor(8, 10, 22, 210))
        painter.setPen(Qt.NoPen)
        painter.drawPath(pill_path)

        # ── 2. Accent tint (horizontal gradient) ─────────────────────────────
        tint = QLinearGradient(pill_x, pill_y, pill_x + pill_w, pill_y)
        tint.setColorAt(0.0, QColor(r_, g_, b_, 50))
        tint.setColorAt(0.4, QColor(r_, g_, b_, 18))
        tint.setColorAt(0.6, QColor(r_, g_, b_, 18))
        tint.setColorAt(1.0, QColor(r_, g_, b_, 50))
        painter.setBrush(QBrush(tint))
        painter.setPen(Qt.NoPen)
        painter.drawPath(pill_path)

        # ── 3 & 4. Shine / reflection (clip to pill shape) ────────────────────
        painter.save()
        painter.setClipPath(pill_path)

        # Top shine
        shine = QLinearGradient(pill_x, pill_y, pill_x, pill_y + pill_h * 0.44)
        shine.setColorAt(0.0, QColor(255, 255, 255, 55))
        shine.setColorAt(1.0, QColor(255, 255, 255,  0))
        painter.setBrush(QBrush(shine))
        painter.setPen(Qt.NoPen)
        painter.drawRect(QRectF(pill_x, pill_y, pill_w, pill_h * 0.44))

        # Bottom warm reflection
        refl = QLinearGradient(pill_x, pill_y + pill_h * 0.74, pill_x, pill_y + pill_h)
        refl.setColorAt(0.0, QColor(r_, g_, b_,  0))
        refl.setColorAt(1.0, QColor(r_, g_, b_, 22))
        painter.setBrush(QBrush(refl))
        painter.drawRect(QRectF(pill_x, pill_y + pill_h * 0.74, pill_w, pill_h * 0.26))

        painter.setClipping(False)
        painter.restore()

        # ── 5. Border ─────────────────────────────────────────────────────────
        painter.setPen(QPen(QColor(r_, g_, b_, 90), 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(border_path)

        # ── 6. Left accent bar — full pill height ─────────────────────────────
        painter.setBrush(QColor(r_, g_, b_, 210))
        painter.setPen(Qt.NoPen)
        painter.drawRect(QRectF(pill_x, pill_y, 3.0, pill_h))

        # ── 7. Text ───────────────────────────────────────────────────────────
        text_rect = rect.adjusted(14, 0, -h_pad * 0.5, 0)
        painter.setFont(font)

        # Shadow
        painter.setPen(QColor(0, 0, 0, 120))
        painter.drawText(text_rect.translated(0, 1), Qt.AlignVCenter | Qt.AlignLeft, label)

        # Main text
        painter.setPen(ac)
        painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, label)

        painter.restore()

    def _draw_idle_select_default(self, painter: QPainter, w: float, h: float):
        # Loading / Next Song status pill — unchanged short-circuit; nothing
        # else (greetings, code/title, bottom cycle) is drawn in this state.
        if self.idle_text in ("Loading", "Next Song"):
            self._draw_idle_input_pill(painter, w, "", self.idle_text, "")
            self._idle_default_block_bottom_y = h / 2.0
            return

        code_str = self.idle_song_code
        is_typing = bool(code_str) and code_str != "000000"

        # ── Greeting 1 / Greeting 2 — static, shown together near the top of
        # the idle screen. Cut instantly (not drawn at all) the moment the
        # user starts entering a song code.
        if not is_typing:
            self._draw_idle_static_greetings(painter, w, h)

        # ── Song code + title — vertically centered in the middle of the
        # screen, only while a code is actually being typed. Title only
        # (no artist line) per the revised layout.
        self._draw_idle_code_and_title(painter, w, h, code_str, draw=is_typing)

    def _draw_idle_static_greetings(self, painter: QPainter, w: float, h: float):
        """Draws Greeting 1 and Greeting 2 stacked and centered horizontally,
        anchored in the upper part of the idle screen. Each greeting keeps
        its own configurable color; either one may be blank/omitted."""
        entries = []
        if self.idle_greeting_1_text:
            entries.append((self.idle_greeting_1_text, self.idle_greeting_1_color))
        if self.idle_greeting_2_text:
            entries.append((self.idle_greeting_2_text, self.idle_greeting_2_color))
        if not entries:
            return

        fm_text = QFontMetrics(self.idle_greeting_font)
        text_h = float(fm_text.height())
        gap = float(getattr(self, 'idle_greeting_gap', 12))
        total_h = text_h * len(entries) + gap * (len(entries) - 1)

        # Anchored in the upper third of the screen so it reads as a header,
        # clear of the vertically-centered code/title block below it.
        y_start = h * 0.30 - (total_h / 2.0)
        current_y = y_start + float(fm_text.ascent())
        for line, color in entries:
            text_w = float(fm_text.horizontalAdvance(line))
            text_x = (w - text_w) / 2.0
            self._draw_text_with_outline(
                painter, text_x, current_y, line,
                self.idle_greeting_font, color, self.song_outline_color,
                glow_enabled=self.idle_glow_enabled, glow_color=color, glow_strength=5)
            current_y += text_h + gap

    def _draw_idle_code_and_title(self, painter: QPainter, w: float, h: float,
                                   code_str: str, draw: bool = True):
        """Lays out the song code + title centered in the middle of the
        screen. When draw=False, the layout is still computed (so
        _idle_default_block_bottom_y stays consistent for the queue-resume
        hint anchor) but nothing is actually painted."""
        fm_code = QFontMetrics(self.idle_code_font)
        code_w = float(fm_code.horizontalAdvance(code_str))
        code_h = float(fm_code.height())
        code_x = (w - code_w) / 2.0

        title_font = self.idle_title_font
        fm_title = QFontMetrics(title_font)
        title_h = 0.0
        if self.idle_song_title:
            avail_w = w - 80
            if fm_title.horizontalAdvance(self.idle_song_title) > avail_w:
                factor = avail_w / fm_title.horizontalAdvance(self.idle_song_title)
                new_size = title_font.pointSize() * factor
                title_font = QFont(title_font)
                title_font.setPointSizeF(max(10, new_size))
                fm_title = QFontMetrics(title_font)
            title_h = float(fm_title.height())

        gap = 20.0
        total_h = code_h + (gap + title_h if title_h > 0 else 0.0)
        y_start = (h - total_h) / 2.0
        current_y = y_start + float(fm_code.ascent())

        if draw:
            self._draw_text_with_outline(painter, code_x, current_y, code_str,
                                         self.idle_code_font, self.idle_code_color, self.song_code_outline_color,
                                         glow_enabled=self.idle_glow_enabled, glow_color=self.idle_code_color, glow_strength=5)
        current_y += float(fm_code.descent())

        if self.idle_song_title:
            current_y += gap + float(fm_title.ascent())
            if draw:
                title_x = (w - float(fm_title.horizontalAdvance(self.idle_song_title))) / 2.0
                # "NO SONG" overrides the configured title color with red so
                # it reads unmistakably as an error, not just another title.
                is_no_song = (self.idle_song_title == "NO SONG")
                title_fill_color = QColor("red") if is_no_song else self.current_title_color
                self._draw_text_with_outline(painter, title_x, current_y, self.idle_song_title,
                                             title_font, title_fill_color, self.song_title_outline_color,
                                             glow_enabled=self.idle_glow_enabled, glow_color=title_fill_color, glow_strength=5)
            current_y += float(fm_title.descent())

        # Remember where this block ends so the idle queue-resume hint
        # (Default idle style) can render directly below the code/title.
        self._idle_default_block_bottom_y = current_y

    def draw_idle_logo(self, painter: QPainter, w: float, h: float):
        if self.logo_pixmap:
            target_h = h * 0.5
            scaled = self.logo_pixmap.scaledToHeight(int(target_h), Qt.SmoothTransformation)
            x = (w - scaled.width()) / 2
            y = (h - scaled.height()) / 2
            painter.drawPixmap(int(x), int(y), scaled)
        else:
            painter.setFont(self.font)
            self._draw_text_with_outline(painter, (w - QFontMetrics(self.font).horizontalAdvance("MegaOke"))/2, h/2, "MegaOke", self.font, QColor(Qt.white), QColor(Qt.black), True, QColor(Qt.cyan), 10)

    def _draw_text_with_outline(self, painter: QPainter, x: float, y_baseline: float,
                                text: str, font: QFont, fill_color: QColor,
                                outline_color: QColor, glow_enabled: bool=False,
                                glow_color: QColor=QColor("#ffff00"), glow_strength: int=3,
                                outline_thickness: int = None, use_cache: bool = True):

        if not text: return

        # --- FIX: Define these variables OUTSIDE the if use_cache block ---
        dpr = self.devicePixelRatioF()
        active_thickness = outline_thickness if outline_thickness is not None else self.outline_thickness
        fm = QFontMetrics(font)
        ascent = float(fm.ascent())
        # ------------------------------------------------------------------

        if use_cache:
            # No hasattr guard needed — __init__ always creates this now

            cache_key = (
                text, font.family(), float(font.pointSizeF() or font.pointSize()), int(font.weight()),
                fill_color.name(), outline_color.name(), bool(glow_enabled),
                glow_color.name(), int(glow_strength), int(active_thickness), round(dpr, 2)
            )
            cached_data = self._glow_cache.get(cache_key)
            if cached_data:
                pixmap, offset_x, offset_y = cached_data
                self._glow_cache.move_to_end(cache_key)  # mark as recently used
                painter.drawPixmap(QPointF(x - offset_x, y_baseline - ascent - offset_y), pixmap)
                return

        path = QPainterPath()
        # ascent is now guaranteed to be defined
        path.addText(0.0, ascent, font, text)
        path.setFillRule(Qt.WindingFill)
        br = path.boundingRect()
        pad = max(10, int(glow_strength * 2 + active_thickness * 2))
        img_w = int(math.ceil((br.width() + pad * 2) * dpr))
        img_h = int(math.ceil((br.height() + pad * 2) * dpr))
        if img_w <= 0 or img_h <= 0: return
        img = QImage(img_w, img_h, QImage.Format_ARGB32_Premultiplied)
        img.fill(0)
        p2 = QPainter(img)
        p2.setRenderHint(QPainter.Antialiasing, True)
        p2.setRenderHint(QPainter.TextAntialiasing, bool(self.font_smoothing_enabled))
        p2.setRenderHint(QPainter.SmoothPixmapTransform, True)
        p2.scale(dpr, dpr)
        offset_x = pad - br.x()
        offset_y = pad - br.y()
        p2.translate(offset_x, offset_y)
        if glow_enabled and glow_strength > 0:
            levels = max(1, min(6, glow_strength))
            for i in range(levels, 0, -1):
                alpha = int(110 * (i / levels) * 0.6)
                wpen = max(1, int(active_thickness * (i * 1.3)))
                col = QColor(glow_color)
                col.setAlpha(alpha)
                pen = QPen(col)
                pen.setWidth(wpen)
                pen.setJoinStyle(Qt.RoundJoin)
                p2.setPen(pen)
                p2.setBrush(Qt.NoBrush)
                p2.drawPath(path)
        if self.outline_enabled and active_thickness > 0:
            pen = QPen(outline_color)
            pen.setWidth(active_thickness * 2)
            pen.setJoinStyle(Qt.RoundJoin)
            p2.setPen(pen)
            p2.setBrush(Qt.NoBrush)
            p2.drawPath(path)
        p2.setPen(Qt.NoPen)
        p2.setBrush(QBrush(fill_color))
        p2.drawPath(path)
        p2.end()
        pixmap = QPixmap.fromImage(img)
        pixmap.setDevicePixelRatio(dpr)

        if use_cache:
            if len(self._glow_cache) >= self._GLOW_CACHE_MAX:
                self._glow_cache.popitem(last=False)  # evict oldest entry only
            self._glow_cache[cache_key] = (pixmap, offset_x, offset_y)

        painter.drawPixmap(QPointF(x - offset_x, y_baseline - ascent - offset_y), pixmap)

    def scaled_font_for_text(self, text: str, font: QFont, avail_w: float) -> Tuple[QFont, QFontMetrics, float]:
        if not text: return font, QFontMetrics(font), 0.0
        fm = QFontMetrics(font)
        text_w = float(fm.horizontalAdvance(text))
        if text_w <= avail_w or text_w == 0:
            return font, fm, text_w
        point = font.pointSizeF() or 12.0
        scale = avail_w / text_w
        new_font = QFont(font)
        new_font.setPointSizeF(max(8.0, point * scale))
        fm_new = QFontMetrics(new_font)
        return new_font, fm_new, float(fm_new.horizontalAdvance(text))

    def _calculate_align_x(self, w: float, text_w: float, align: str, padding: float) -> float:
        if "Left" in align: return padding
        if "Right" in align: return w - text_w - padding
        return (w - text_w) / 2.0

    def randomize_song_color(self, avoid_repeat: bool = False):
        """Picks new random colors for each tag independently.
        avoid_repeat=True (used on interlude) re-rolls so the new colors differ
        from the previous ones."""
        if RANDOM_HIGHLIGHT_COLORS and len(RANDOM_HIGHLIGHT_COLORS) > 0:
            prev_map = getattr(self, 'random_color_map', None) or {}

            def _pick(key):
                c = random.choice(RANDOM_HIGHLIGHT_COLORS)
                if avoid_repeat and len(RANDOM_HIGHLIGHT_COLORS) > 1 and key in prev_map:
                    for _ in range(10):
                        if QColor(c) != QColor(prev_map[key]):
                            break
                        c = random.choice(RANDOM_HIGHLIGHT_COLORS)
                return c

            # Gumawa ng map para sa bawat tag
            self.random_color_map = {
                'default': _pick('default'),
                '@m': _pick('@m'),  # Male
                '@w': _pick('@w'),  # Female
                '@c': _pick('@c'),  # Chorus
            }
            # Fallback index (kung sakaling may legacy code na gumagamit n
            self.current_random_color_idx = 0
        prev_base = self.random_base_color if avoid_repeat else None
        new_base = self._pick_random_base_color()
        if prev_base is not None:
            for _ in range(10):
                dh = abs(new_base.hue() - prev_base.hue())
                if min(dh, 360 - dh) >= 40:
                    break
                new_base = self._pick_random_base_color()
        self.random_base_color = new_base
        self.update()

    def _pick_random_base_color(self) -> QColor:
        """Random light/pastel base text color, kept >= 60 degrees of hue away
        from the default highlight so base and highlight stay distinguishable."""
        ref = self.highlight_color
        cmap = getattr(self, 'random_color_map', None)
        if self.random_highlight_enabled and cmap:
            ref = QColor(cmap.get('default', ref))
        ref_h = ref.hue()          # -1 for greys
        for _ in range(20):
            h = random.randint(0, 359)
            if ref_h < 0 or min(abs(h - ref_h), 360 - abs(h - ref_h)) >= 60:
                break
        return QColor.fromHsv(h, random.randint(60, 140), 255)

    def _get_base_color(self) -> QColor:
        """Base text color: the per-song random one when enabled, else the setting."""
        if self.random_base_enabled:
            if self.random_base_color is None:
                self.random_base_color = self._pick_random_base_color()
            return self.random_base_color
        return self.base_color

    def _get_base_outline(self) -> QColor:
        """Base outline: darker shade of the random base color when enabled."""
        if self.random_base_enabled and self.random_outline_darker:
            return self._get_base_color().darker(200)
        return self.outline_base_color

    def _get_highlight_color(self, speaker_tag: str, text_context: str = "") -> QColor:
        # Check kung naka-enable ang Random Highlight
        if self.random_highlight_enabled and RANDOM_HIGHLIGHT_COLORS:
            # Siguraduhing may laman ang map (initialization safety)
            if not hasattr(self, 'random_color_map') or not self.random_color_map:
                self.randomize_song_color()

            # Ibalik ang random color base sa tag
            if speaker_tag == '@m': return QColor(self.random_color_map.get('@m', '#0000ff'))
            elif speaker_tag == '@w': return QColor(self.random_color_map.get('@w', '#ff0000'))
            elif speaker_tag == '@c': return QColor(self.random_color_map.get('@c', '#00ff00'))
            else: return QColor(self.random_color_map.get('default', self.highlight_color))

        # Kung hindi naka-random, gamitin ang settings colors (Origina
        if speaker_tag == '@m': return self.speaker_m_color
        elif speaker_tag == '@w': return self.speaker_w_color
        elif speaker_tag == '@c': return self.speaker_c_color
        return self.highlight_color
    
    def release_playback_cache(self):
        """
        Free all heavyweight pixmaps and movies that are only needed during
        active playback (interlude images/GIFs, score backgrounds, bg cache).
        Call this whenever returning to the idle screen so RAM is reclaimed.
        """
        # --- Interlude ---
        if self.interlude_movie:
            self.interlude_movie.stop()
            self.interlude_movie = None
        self.interlude_pixmap = None
        self._cached_interlude_pixmap = None
        self._interlude_gif_frame_cache = (None, None, -1)

        # --- Score background ---
        if self.score_bg_movie:
            self.score_bg_movie.stop()
            self.score_bg_movie = None
        self.score_bg_pixmap = None

        # --- Metadata (song-info) background ---
        # NOTE: Do NOT clear metadata_bg_movie / metadata_bg_pixmap here.
        # The banner is a persistent display setting shared by the idle screen
        # and the lyrics screen. Clearing it here causes the banner to disappear
        # after the first song because set_idle_fonts_and_colors() skips the
        # reload when the path hasn't changed between songs.

        # --- Background image tile cache ---
        self._bg_cache_pixmap = None
        self._bg_cache_key = None
        self._bg_cache = None

        # --- Current video frame (VLC) ---
        self.current_video_frame = None

        # --- Glow / text-render cache ---
        # Clear between songs so stale pixmaps from old lyric text don't
        # accumulate across a long session and cause progressive lag.
        if hasattr(self, "_glow_cache"):
            self._glow_cache.clear()

        import gc
        gc.collect()

    def cycle_interlude_image(self):
        """Called when a new interlude starts to pick the next image from folder."""
        if self.interlude_type != "Image Folder" or not self.interlude_folder_images:
            return

        # Advance Index
        self.interlude_folder_index = (self.interlude_folder_index + 1) % len(self.interlude_folder_images)
        
        # Load Image
        next_path = self.interlude_folder_images[self.interlude_folder_index]
        if os.path.exists(next_path):
            try:
                # Stop existing movie if any
                if self.interlude_movie:
                    self.interlude_movie.stop()
                    self.interlude_movie = None
                
                if next_path.lower().endswith('.gif'):
                    self.interlude_movie = QMovie(next_path)
                    # Do NOT use CacheAll — it decodes every frame into RAM upfront
                    self.interlude_movie.frameChanged.connect(lambda: self.update())
                    self.interlude_movie.start()
                    self.interlude_pixmap = None
                    # Reset the per-frame scale cache when a new GIF starts
                    self._interlude_gif_frame_cache = (None, None, 0)
                else:
                    raw = QPixmap(next_path)
                    # Pre-scale for smooth painting without per-frame scaling
                    w = self.width() or 1920
                    h = self.height() or 1080
                    self.interlude_pixmap = raw.scaled(
                        int(w * 0.8), int(h * 0.8),
                        Qt.KeepAspectRatio, Qt.SmoothTransformation)
            except Exception as e:
                print(f"Error loading interlude image: {e}")

    def preload_interlude_image(self, path: str, widget_size):
        """
        Call from main window's apply_settings whenever the interlude image path changes.
        Stores a ready-to-paint QPixmap so draw_interlude never hits disk during playback.
        """
        self._interlude_image_path = path
        if not path or not os.path.exists(path):
            self._cached_interlude_pixmap = None
            return
        pix = QPixmap(path)
        if pix.isNull():
            self._cached_interlude_pixmap = None
            return
        target_w = widget_size.width()  if widget_size else 1920
        target_h = widget_size.height() if widget_size else 1080
        self._cached_interlude_pixmap = pix.scaled(
            int(target_w * 0.8), int(target_h * 0.8),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation
        )
        # Keep interlude_pixmap in sync so draw_interlude's fallback path also works
        self.interlude_pixmap = self._cached_interlude_pixmap

    def _restore_interlude_media(self):
        """
        Re-create whatever release_playback_cache() tore down for single-file
        "Image" interlude mode (the looping QMovie and/or the pre-scaled static
        pixmap). Without this, the interlude for this mode renders correctly
        only for the first song played after settings were applied/loaded —
        every song after that has interlude_movie/_cached_interlude_pixmap/
        interlude_pixmap all None, so draw_interlude falls through to the
        text-only "Instrumental" box.

        "Image Folder" mode needs no action: cycle_interlude_image() rebuilds
        its current image/movie itself on the next interlude start.
        "Text" mode has nothing to restore.
        """
        if self.interlude_type != "Image":
            return

        path = self.interlude_image_path
        if not path or not os.path.exists(path):
            return

        if path.lower().endswith('.gif'):
            if not self.interlude_movie:
                self.interlude_movie = QMovie(path)
                # Do NOT use CacheAll — it holds every decoded frame in RAM
                self.interlude_movie.frameChanged.connect(lambda: self.update())
                self.interlude_movie.start()

        # Ensure the pre-scaled static pixmap is cached too — it's the
        # fallback draw_interlude uses for static images, and the fallback
        # frame-0 image for GIFs if the QMovie ever fails to decode.
        if not self._cached_interlude_pixmap or self._cached_interlude_pixmap.isNull():
            self.preload_interlude_image(path, self.size())


    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Invalidate metadata layout cache on resize so it rebuilds at new size
        self._metadata_layout_cache = None
        # Re-scale cached interlude image to new size
        path = getattr(self, '_interlude_image_path', '')
        if path:
            self.preload_interlude_image(path, event.size())


                
    def draw_interlude(self, painter: QPainter, w: float, h: float):
        bottom_margin = 100.0
        target_pixmap = None

        # Check for BOTH Image and Image Folder
        if self.interlude_type in ["Image", "Image Folder"]:
            if self.interlude_movie and self.interlude_movie.isValid():
                target_pixmap = self.interlude_movie.currentPixmap()
            elif getattr(self, '_cached_interlude_pixmap', None) and not self._cached_interlude_pixmap.isNull():
                # Use pre-scaled cache (set by preload_interlude_image) to avoid
                # scaling on every frame — valid for both Image and Image Folder.
                target_pixmap = self._cached_interlude_pixmap
            elif self.interlude_pixmap and not self.interlude_pixmap.isNull():
                target_pixmap = self.interlude_pixmap

        if target_pixmap and not target_pixmap.isNull():
             # If the pixmap is already pre-scaled (from cache), use it directly;
             # otherwise scale on the fly (e.g. GIF frames, folder images).
             is_precached = (target_pixmap is getattr(self, '_cached_interlude_pixmap', None))
             if is_precached:
                 scaled = target_pixmap
             else:
                 # For GIF frames: only re-scale when the frame number or target size changes.
                 # This avoids creating a new QPixmap on every paint tick (60×/sec).
                 frame_num = self.interlude_movie.currentFrameNumber() if self.interlude_movie else -1
                 target_w, target_h = int(w * 0.8), int(h * 0.8)
                 cache = getattr(self, '_interlude_gif_frame_cache', (None, None, -1))
                 if (cache[2] == frame_num and cache[0] is not None
                         and cache[0].width() == target_w and cache[0].height() <= target_h):
                     scaled = cache[0]
                 else:
                     scaled = target_pixmap.scaled(target_w, target_h,
                                                   Qt.KeepAspectRatio, Qt.SmoothTransformation)
                     self._interlude_gif_frame_cache = (scaled, target_pixmap, frame_num)
             ix = (w - scaled.width()) / 2

             if self.v_align == 'Center':
                 iy = h - scaled.height() - bottom_margin
             else:
                 iy = (h - scaled.height()) / 2.8

             painter.drawPixmap(int(ix), int(iy), scaled)

        else:
             # Text Fallback (Instrumental)
             text = self.interlude_custom_text
             painter.setFont(self.interlude_font)
             fm = QFontMetrics(self.interlude_font)

             lines = text.split('\n')
             line_h = fm.height()
             total_h = line_h * len(lines)

             # Calculate Box Dimensions
             max_w = 0
             for line in lines:
                 max_w = max(max_w, fm.horizontalAdvance(line))

             box_pad_x = 35
             box_pad_y = 15
             box_w = max_w + (box_pad_x * 2)
             box_h = total_h + (box_pad_y * 2)

             if self.v_align == 'Center':
                 start_y = h - total_h - bottom_margin + fm.ascent()
                 box_y = h - total_h - bottom_margin - box_pad_y
             else:
                 start_y = (h / 2.8) + fm.ascent() - (total_h / 2) + (line_h/2)
                 box_y = (h / 2.8) - (total_h / 2) + (line_h/2) - box_pad_y

             box_x = (w - box_w) / 2

             # Draw Box Background
             painter.setPen(QPen(self.interlude_outline_color, 2))
             # Create a semi-transparent background based on outline color
             bg_col = QColor(0, 0, 0, 160)
             painter.setBrush(QBrush(bg_col))
             painter.drawRoundedRect(QRectF(box_x, box_y, box_w, box_h), 15, 15)

             for i, line in enumerate(lines):
                 tw = fm.horizontalAdvance(line)
                 tx = (w - tw) / 2
                 ty = start_y + (i * line_h)

                 self._draw_text_with_outline(painter, tx, ty, line, self.interlude_font,
                                              self.interlude_text_color, self.interlude_outline_color,
                                              self.interlude_glow_enabled, self.interlude_glow_color, 10, 3)

    def draw_ruby_layer(self, painter, line, font, start_x, start_y):
        """Draws Furigana/Ruby text above the main text line."""
        if not line or not line.fragments: return

        # 1. Setup Ruby Font (Smaller, e.g., 45% of main font)
        ruby_font = QFont(font)
        if font.pointSizeF() > 0:
            ruby_font.setPointSizeF(max(8, font.pointSizeF() * 0.45))
        else:
            ruby_font.setPointSize(max(8, int(font.pointSize() * 0.45)))

        ruby_fm = QFontMetrics(ruby_font)
        main_fm = QFontMetrics(font)

        ruby_ascent = float(ruby_fm.ascent())

        # This tracks the X position as we traverse fragments
        current_x = start_x

        for frag in line.fragments:
            if hasattr(frag, 'ruby_data') and frag.ruby_data:
                for item in frag.ruby_data:
                    # Item is dict: {'index': char_index, 'text': ruby, 'kanji': kanji_str}

                    # 1. Calculate X offset of the Kanji within this fragment
                    # (Text before the Kanji in this fragment)
                    pre_text = frag.text[:item['index']]
                    pre_width = float(main_fm.horizontalAdvance(pre_text))

                    # Width of the Kanji itself
                    kanji_width = float(main_fm.horizontalAdvance(item['kanji']))

                    # 2. Calculate positions
                    kanji_center_x = current_x + pre_width + (kanji_width / 2.0)

                    ruby_text = item['text']
                    ruby_width = float(ruby_fm.horizontalAdvance(ruby_text))

                    # Center ruby over kanji
                    draw_x = kanji_center_x - (ruby_width / 2.0)

                    # Y Position: Above the Main Text Ascent
                    # start_y is the baseline of main text. We go up by main_ascent + padding
                    draw_y = start_y - float(main_fm.ascent()) - 2.0

                    # 3. Draw
                    # Use a distinct color (usually white or light pink/cyan)
                    ruby_color = QColor("#FFD700") # Gold/Yellow for visibility

                    self._draw_text_with_outline(painter, draw_x, draw_y, ruby_text,
                                                 ruby_font, ruby_color, self.outline_base_color,
                                                 False, outline_thickness=2)

            # Advance X by full fragment width for next fragment
            # (Use cached width if available, otherwise calculate)
            if hasattr(frag, 'width_px') and frag.width_px > 0:
                current_x += frag.width_px
            else:
                current_x += float(main_fm.horizontalAdvance(frag.text))
    
    def set_ruby_enabled(self, enabled: bool):
        self.ruby_enabled = enabled
        self.update()
        
    def draw_lyrics_screen(self, painter: QPainter, w: float, h: float):
        padding_left = float(self.lyric_margin_left)
        padding_right = float(self.lyric_margin_right)
        lyrics_padding_top = 80.0

        if self.show_metadata:
            # Metadata (singer/composer) screen uses its own fixed padding,
            # independent of the lyric display's left/right margin settings.
            padding = 60.0
            target_banner = None

            # Priority 1: Folder Animation
            if self.metadata_bg_type == "Image Folder" and self.metadata_bg_folder_images:
                try:
                    img_path = self.metadata_bg_folder_images[self.metadata_bg_folder_index]
                    # Cache the pixmap — never reload from disk on every paint frame
                    if (not hasattr(self, '_meta_folder_cached_path') or
                            self._meta_folder_cached_path != img_path):
                        self._meta_folder_cached_path = img_path
                        self._meta_folder_cached_pixmap = QPixmap(img_path)
                    target_banner = self._meta_folder_cached_pixmap
                except: pass
            
            # Priority 2: Check for Movie (GIF)
            elif self.metadata_bg_movie and self.metadata_bg_movie.isValid():
                target_banner = self.metadata_bg_movie.currentPixmap()
            
            # Priority 3: Fallback to static image
            elif self.metadata_bg_pixmap:
                target_banner = self.metadata_bg_pixmap

            if target_banner and not target_banner.isNull():
                 # Scale logic (width fits screen, height maintains aspect ratio, capped at 40% screen height)
                 bg_h = target_banner.height() * (w / target_banner.width())
                 target_h = min(h * 0.4, bg_h)
                 painter.drawPixmap(QRectF(0, h - target_h, w, target_h), target_banner, QRectF(target_banner.rect()))

            title_font = self.metadata_title_font
            fm_title = QFontMetrics(title_font)
            spacing = 6.0
            avail_w = w - (padding * 2)

            # --- REVISED TITLE LOGIC (FIXED COLOR & SUBTITLE) ---
            raw_lines = self.metadata_title_lines if self.metadata_title_lines else []

            main_title_str = raw_lines[0] if raw_lines else ""

            # Detect if we should actually treat the 2nd part as a Subtitle/Romanization.
            is_cjk_title = False
            try:
                if main_title_str and romanizer.is_cjk(main_title_str):
                    is_cjk_title = True
            except: pass

            # ONLY split if Romanization is enabled AND the title is CJK
            should_show_subtitle = (len(raw_lines) > 1 and self.romanization_enabled and is_cjk_title)

            main_lines = []
            sub_lines = []

            # Setup Subtitle Font
            sub_font = QFont(title_font)
            sub_font.setPointSizeF(max(20, title_font.pointSizeF() * 0.6))
            fm_sub = QFontMetrics(sub_font)

            if should_show_subtitle:
                # --- MODE A: CJK Title with Romanization ---
                # Line 1 is Main Title, subsequent lines are Subtitle
                sub_title_str = " ".join(raw_lines[1:])

                main_lines = self._wrap_text_to_lines(main_title_str, title_font, avail_w, max_lines=2)
                sub_lines = self._wrap_text_to_lines(sub_title_str, sub_font, avail_w, max_lines=1)
            else:
                # --- MODE B: Standard Multi-line Title ---
                # Treat '/' as a hard return for the Main Title.
                # No subtitle generated.
                for segment in raw_lines:
                    wrapped_segment = self._wrap_text_to_lines(segment, title_font, avail_w, max_lines=2)
                    main_lines.extend(wrapped_segment)

                # Cap at 3 lines to prevent overflow
                main_lines = main_lines[:3]

            # 5. Calculate Total Height for Vertical Centering
            total_title_h = (float(fm_title.height()) * len(main_lines))
            if sub_lines:
                total_title_h += float(fm_sub.height()) + 15.0 # 15px Gap

            # [Calculate Singer/Info Height logic stays same...]
            singer_text = f"Singer: {self.metadata_singer}" if self.metadata_singer else ""
            singer_fm = QFontMetrics(self.metadata_singer_font)
            singer_h = float(singer_fm.height()) if singer_text else 0.0

            info_lines = []
            if self.show_metadata_info:
                if self.metadata_m: info_lines.append(f"Music: {self.metadata_m}")
                if self.metadata_l: info_lines.append(f"Lyrics: {self.metadata_l}")
            info_fm = QFontMetrics(self.metadata_info_font)
            total_info_h = sum([float(info_fm.height()) for _ in info_lines]) + max(0, len(info_lines)-1)*spacing

            singer_is_bottom = "Bottom" in self.metadata_singer_align
            info_is_bottom = "Bottom" in self.metadata_info_align

            avail_h = h - (padding * 2)
            main_content_h = total_title_h

            if singer_text and not singer_is_bottom:
                main_content_h += 20 + singer_h

            if info_lines and not info_is_bottom:
                main_content_h += 20 + total_info_h

            start_y = padding + (avail_h - main_content_h) / 2.0
            curr_y = start_y + self.metadata_title_pos_y

            # Determine Title Color
            title_color = self.metadata_title_color
            if self.metadata_title_random_colors:
                 # [Random color logic kept same...]
                 color_pool = ["#00d5d5", "#ff0000", "#ef9f00", "#00d300", "#0000ff", "#aa00ff"]
                 try:
                     idx = abs(hash(main_title_str)) % len(color_pool)
                     title_color = QColor(color_pool[idx])
                 except: pass

            # --- DRAW MAIN TITLE ---
            for line in main_lines:
                line_w = float(fm_title.horizontalAdvance(line))
                curr_y += float(fm_title.ascent())
                x = self._calculate_align_x(w, line_w, self.metadata_title_align, padding) + self.metadata_title_pos_x

                self._draw_text_with_outline(painter, x, curr_y, line, title_font,
                                             title_color, self.metadata_title_outline_color,
                                             self.metadata_title_glow, title_color,
                                             self.metadata_title_glow_strength,
                                             self.metadata_title_outline_thickness)

                # Shiny Overlay
                self._draw_text_with_outline(painter, x, curr_y, line, title_font,
                                             title_color, self.metadata_title_outline_color,
                                             self.metadata_title_glow, QColor("white"),
                                             self.metadata_title_glow_strength,
                                             self.metadata_title_outline_thickness)
                curr_y += float(fm_title.descent()) + spacing

            # --- DRAW SUBTITLE (ROMANIZATION) ---
            if sub_lines:
                curr_y += 10 # Add Gap
                for line in sub_lines:
                    line_w = float(fm_sub.horizontalAdvance(line))
                    curr_y += float(fm_sub.ascent())
                    x = self._calculate_align_x(w, line_w, self.metadata_title_align, padding) + self.metadata_title_pos_x

                    # Draw sub text (Usually white/grey, thinner outline)
                    sub_color = QColor("#DDDDDD")
                    self._draw_text_with_outline(painter, x, curr_y, line, sub_font,
                                                 sub_color, QColor("black"),
                                                 False, outline_thickness=2)
                    curr_y += float(fm_sub.descent())

            if singer_text:
                singer_w = float(singer_fm.horizontalAdvance(singer_text))
                sx = self._calculate_align_x(w, singer_w, self.metadata_singer_align, padding) + self.metadata_singer_pos_x

                if singer_is_bottom:
                    bottom_offset = padding
                    if info_lines and info_is_bottom:
                        bottom_offset += total_info_h + 10

                    sy = h - bottom_offset - singer_h + float(singer_fm.ascent()) + self.metadata_singer_pos_y
                else:
                    curr_y += 20
                    sy = curr_y + float(singer_fm.ascent()) + self.metadata_singer_pos_y
                    curr_y += singer_h

                self._draw_text_with_outline(painter, sx, sy, singer_text, self.metadata_singer_font,
                                             self.metadata_singer_color, self.metadata_singer_outline_color,
                                             self.metadata_singer_glow, self.metadata_singer_color,
                                             self.metadata_singer_glow_strength, self.metadata_singer_outline_thickness)

            if info_lines:
                if info_is_bottom:
                    curr_info_y = h - padding - total_info_h
                    curr_info_y += float(info_fm.ascent())
                    draw_y = curr_info_y
                else:
                    curr_y += 40
                    draw_y = curr_y + float(info_fm.ascent())

                for line in info_lines:
                    iw = float(info_fm.horizontalAdvance(line))
                    ix = self._calculate_align_x(w, iw, self.metadata_info_align, padding)

                    self._draw_text_with_outline(painter, ix, draw_y, line, self.metadata_info_font,
                                                 self.metadata_info_color, self.metadata_info_outline_color,
                                                 self.metadata_info_glow, self.metadata_info_color,
                                                 self.metadata_info_glow_strength, self.metadata_info_outline_thickness)

                    draw_y += float(info_fm.height()) + spacing

            return

        # --- LYRICS DRAWING LOGIC START ---
        base_font = QFont(self.font)
        try:
            if self.font.pointSizeF() > 0:
                base_font.setPointSizeF(self.font.pointSizeF())
        except Exception:
            pass
        available_w = max(20.0, w - (padding_left + padding_right))

        painter.setFont(base_font)

        # 1. Calculate Main Fonts & Sizes
        top_font, fm_top, top_width = self.scaled_font_for_text(self.top_line, base_font, available_w)
        bottom_font, fm_bottom, bottom_width = self.scaled_font_for_text(self.bottom_line, base_font, available_w)

        fm_base = QFontMetrics(base_font)
        top_orig_width = float(fm_base.horizontalAdvance(self.top_line))
        bottom_orig_width = float(fm_base.horizontalAdvance(self.bottom_line))

        top_scale = top_width / top_orig_width if top_orig_width > 0 else 1.0
        bottom_scale = bottom_width / bottom_orig_width if bottom_orig_width > 0 else 1.0

        h_top_main = float(fm_top.height())
        h_bot_main = float(fm_bottom.height())

        # 2. Get Metrics for Sub-elements
        def get_roman_metrics(main_font_obj):
            r_font = QFont(main_font_obj)
            r_size = main_font_obj.pointSizeF() * self.roman_font_scale
            r_font.setPointSizeF(max(8.0, r_size))
            r_fm = QFontMetrics(r_font)
            return r_font, r_fm, float(r_fm.height()), float(r_fm.ascent())

        top_roman_font, top_roman_fm, h_top_roman, top_roman_asc = get_roman_metrics(top_font)
        bot_roman_font, bot_roman_fm, h_bot_roman, bot_roman_asc = get_roman_metrics(bottom_font)

        # 3. Calculate Layout Blocks (Stacking)
        # We reserve space based on ENABLED settings to prevent jumping between lines
        
        # Space reserved for Ruby (Always above Main text)
        # Only reserve if Ruby is GLOBALLY enabled
        h_ruby_res_top = (h_top_main * 0.5) if self.ruby_enabled else 0.0
        h_ruby_res_bot = (h_bot_main * 0.5) if self.ruby_enabled else 0.0
        
        gap = 4.0 # Gap between Main and Romanization

        # Helper to calculate total block height based on position
        def get_compound_height(h_main, h_ruby, h_roman, has_roman_text):
            total = h_main + h_ruby # Main + Ruby is core
            
            # Add Romanization space if enabled AND text exists (or just enabled if you want absolute stability)
            # Here we check self.romanization_enabled. 
            if self.romanization_enabled and has_roman_text:
                total += h_roman + gap
            return total

        h_top_compound = get_compound_height(h_top_main, h_ruby_res_top, h_top_roman, bool(self.top_roman))
        h_bot_compound = get_compound_height(h_bot_main, h_ruby_res_bot, h_bot_roman, bool(self.bottom_roman))

        # 4. Calculate Total Layout Height
        total_block_h = h_top_compound + self.line_gap + h_bot_compound

        # 5. Determine Starting Y
        if self.v_align == 'Center':
            start_y = (h - total_block_h) / 2.0 + self.lyric_vertical_offset
        else: # Bottom
            bottom_padding = 40.0
            start_y = h - total_block_h - bottom_padding + self.lyric_vertical_offset
            # Clamp to top to prevent going offscreen
            if start_y < lyrics_padding_top: start_y = lyrics_padding_top

        # 6. Helper to determine internal Y coordinates for a block
        def calculate_draw_pos(block_start_y, h_main, h_ruby, h_roman, main_asc, roman_asc, has_roman):
            # Returns tuple: (main_baseline_y, roman_baseline_y)
            # Logic depends on self.roman_position ("Top" or "Bottom")
            
            main_y_base = 0.0
            roman_y_base = 0.0
            
            if self.romanization_enabled and has_roman and self.roman_position == "Top":
                # Order: [Roman] -> [Gap] -> [Ruby Space] -> [Main]
                # Roman starts at block_start_y
                roman_y_base = block_start_y + roman_asc
                
                # Main box starts after Roman + Gap
                main_box_top = block_start_y + h_roman + gap
                
                # Main Baseline = Box Top + Ruby Space + Ascent
                main_y_base = main_box_top + h_ruby + main_asc
                
            else:
                # Order: [Ruby Space] -> [Main] -> [Gap] -> [Roman] (Default/Bottom)
                # Main box starts at block_start_y
                main_y_base = block_start_y + h_ruby + main_asc
                
                if self.romanization_enabled and has_roman:
                    # Roman starts after Main Box (h_ruby + h_main)
                    roman_box_top = block_start_y + h_ruby + h_main + gap
                    roman_y_base = roman_box_top + roman_asc

            return main_y_base, roman_y_base

        # Calculate Y coordinates
        top_y_start = start_y
        top_main_y, top_roman_y = calculate_draw_pos(top_y_start, h_top_main, h_ruby_res_top, h_top_roman, float(fm_top.ascent()), top_roman_asc, bool(self.top_roman))

        bot_y_start = start_y + h_top_compound + self.line_gap
        bot_main_y, bot_roman_y = calculate_draw_pos(bot_y_start, h_bot_main, h_ruby_res_bot, h_bot_roman, float(fm_bottom.ascent()), bot_roman_asc, bool(self.bottom_roman))

        # 7. Helper for X alignment
        def get_x(line_w, idx, is_top_line=True):
            if self.h_align_mode == 'Left/Right Split':
                if is_top_line: return padding_left
                else: return w - line_w - padding_right
            elif self.h_align_mode == 'Left': return padding_left
            elif self.h_align_mode == 'Right': return w - line_w - padding_right
            # Center: nudge by the difference between right/left margins so
            # unequal margins still visually center within the usable area
            return padding_left + ((w - padding_left - padding_right) - line_w) / 2.0

        top_x = get_x(top_width, self.top_line_index, is_top_line=True)
        bottom_x = get_x(bottom_width, self.bottom_line_index, is_top_line=False)

        # --- SHADOW BOX (Covers entire compound block) ---
        if self.lyric_shadow_enabled:
            painter.setPen(Qt.NoPen)
            shadow_col = QColor(self.lyric_shadow_color)
            painter.setBrush(QBrush(shadow_col))
            box_pad = self.manual_shadow_padding

            # Top Shadow
            if self.top_line and top_width > 0:
                 r = QRectF(top_x - box_pad, 
                            top_y_start - (box_pad * 0.35), 
                            top_width + (box_pad * 2), 
                            h_top_compound + box_pad)
                 painter.drawRoundedRect(r, self.lyric_shadow_radius, self.lyric_shadow_radius)

            # Bottom Shadow
            if self.bottom_line and bottom_width > 0:
                 r = QRectF(bottom_x - box_pad, 
                            bot_y_start - (box_pad * 0.35), 
                            bottom_width + (box_pad * 2), 
                            h_bot_compound + box_pad)
                 painter.drawRoundedRect(r, self.lyric_shadow_radius, self.lyric_shadow_radius)

        # --- COUNTDOWN (Fixed to sit above the Top Block) ---
        if self.countdown_state:
             # Anchor strictly above the top block Y start
             cd_anchor_y = top_y_start - 10.0
             
             if self.countdown_type == "Default (Color Text)":
                  cf = QFont(self.countdown_font)
                  cfm = QFontMetrics(cf)
                  cw = cfm.horizontalAdvance(self.countdown_text)
                  cx = max(padding_left, min(top_x, w - cw - padding_right))
                  self._draw_text_with_outline(painter, cx, cd_anchor_y, self.countdown_text, cf, self.countdown_color, self.outline_base_color, False)
             
             elif self.countdown_type in ("Sprites (Individual Images)", "Sprites (Stacked)"):
                target_h = self.countdown_image_height
                sprite_gap = 8.0
                cd_y_top = max(lyrics_padding_top, cd_anchor_y - target_h - sprite_gap)
                cd_x_base = top_x if self.top_line else padding_left
                
                if self.countdown_type == "Sprites (Individual Images)":
                    pixmap = self.countdown_sprites.get(self.countdown_state)
                    if pixmap and not pixmap.isNull():
                        aspect = pixmap.width() / pixmap.height()
                        target_w = target_h * aspect
                        target_rect = QRectF(cd_x_base, cd_y_top, target_w, target_h)
                        painter.drawPixmap(target_rect, pixmap, QRectF(pixmap.rect()))
                else: # Stacked
                    state_order = {"Go": 0, "1": 1, "2": 2, "3": 3, "4": 4}
                    current_state_value = state_order.get(self.countdown_state, -1)
                    current_x = cd_x_base
                    for image_state_value, (pixmap, target_w) in enumerate(self.countdown_stacked_cache):
                        if image_state_value <= current_state_value:
                            if pixmap and not pixmap.isNull():
                                target_rect = QRectF(current_x, cd_y_top, target_w, target_h)
                                painter.drawPixmap(target_rect, pixmap, QRectF(pixmap.rect()))
                                current_x += target_w + self.countdown_stacked_spacing

        # Helper to get colors
        def get_speaker_colors(tag):
            main_color = self._get_highlight_color(tag)
            inactive_fill = main_color.lighter(190)
            custom_outline = main_color.darker(260)
            return main_color, inactive_fill, custom_outline

        # Helper to draw main lyrics
        def draw_one_line(line_text, font, x, y_baseline, highlight_px, scale, speaker, height_for_clip):
             if not line_text: return
             if speaker and speaker in ['@m', '@w', '@c']:
                 active_fill, base_fill, base_outline = get_speaker_colors(speaker)
                 # Resolve speaker highlight outline color from setting
                 _spk_mode = self.speaker_hl_outline_mode
                 if _spk_mode == 'black':
                     active_outline = QColor('#000000')
                 elif _spk_mode == 'custom':
                     active_outline = QColor(self.speaker_hl_outline_custom_color)
                 elif _spk_mode == 'super_light':
                     active_outline = active_fill.lighter(220)
                     active_outline.setAlpha(180)
                 else:  # 'white' (default)
                     active_outline = QColor('#ffffff')
             else:
                 base_fill = self._get_base_color()
                 base_outline = self._get_base_outline()
                 active_fill = self._get_highlight_color(speaker, line_text)
                 active_outline = self.outline_highlight_color

             # Random highlight + "Darker Outline from Random Colors": darker shade of the highlight
             if self.random_highlight_enabled and self.random_outline_darker:
                 active_outline = active_fill.darker(200)

             # Draw Base
             self._draw_text_with_outline(painter, x, y_baseline, line_text, font,
                                          base_fill, base_outline,
                                          self.glow_enabled and self.glow_main_enabled,
                                          self.main_glow_color, self.glow_strength)

             # Draw Highlight (Clipped)
             if highlight_px > 0:
                 painter.save()
                 scaled_hi = highlight_px * scale
                 line_width = top_width if line_text == self.top_line else bottom_width
                 clip_y = y_baseline - height_for_clip - 20 
                 clip_h = height_for_clip + 100 
                 clip_w = line_width + 200 if scaled_hi >= line_width * 0.99 else scaled_hi
                 painter.setClipRect(QRectF(x - 20, clip_y, 20 + clip_w, clip_h), Qt.ReplaceClip)

                 self._draw_text_with_outline(painter, x, y_baseline, line_text, font,
                                              active_fill, active_outline,
                                              self.glow_enabled and self.glow_speaker_enabled,
                                              active_fill, self.glow_strength)
                 painter.restore()

        # Helper to draw Roman text
        def draw_roman_text(text, font, fm_obj, center_x_base, y_baseline):
            if not text: return
            r_w = fm_obj.horizontalAdvance(text)
            main_w = top_width if center_x_base == top_x else bottom_width
            r_x = center_x_base + (main_w - r_w) / 2

            # Clamp to screen
            if r_x < padding_left: r_x = padding_left
            if r_x + r_w > w - padding_right: r_x = w - padding_right - r_w

            self._draw_text_with_outline(painter, r_x, y_baseline, text, font,
                                         self._get_base_color(), self._get_base_outline(),
                                         False, outline_thickness=2)

        # --- EXECUTE DRAWING ---

        # Helper: apply transition save/restore around a line if it is the new one
        def _begin_line_transition(is_top):
            # Guard: no mode, or timer has stopped (animation finished)
            if self.lyric_transition_mode == 'Off':
                return False
            if not self._transition_timer.isActive() and self._transition_new_line == 'none':
                return False
            which = self._transition_new_line
            if which == 'none':
                return False
            if which == 'top'    and not is_top: return False
            if which == 'bottom' and is_top:     return False

            painter.save()
            m = self._active_transition_mode  # Use resolved mode (handles Random)

            # Modes that use alpha fading
            _ALPHA_MODES = ('Fade In', 'Slide Up', 'Crossfade', 'CRT TV',
                            'Left Right Slide', 'Wipe')
            if m in _ALPHA_MODES and self._transition_alpha < 255:
                painter.setOpacity(self._transition_alpha / 255.0)

            if m in ('Slide Up', 'Push Up'):
                painter.translate(0, self._transition_offset_y)

            elif m == 'Wipe':
                # Reveal text via an expanding clip rectangle, direction chosen
                # randomly each time this transition fires: left-to-right,
                # right-to-left, top-to-bottom, or bottom-to-top.
                # _transition_offset_x holds the revealed fraction (0.0 → 1.0).
                reveal = self._transition_offset_x  # 0.0 → 1.0
                direction = getattr(self, '_transition_wipe_dir', 'L2R')
                line_x     = top_x     if is_top else bottom_x
                line_w     = top_width if is_top else bottom_width
                if direction in ('L2R', 'R2L'):
                    clip_w = line_w * reveal
                    clip_x = line_x if direction == 'L2R' else (line_x + line_w - clip_w)
                    # Clip height: tall enough to cover either lyric line with padding
                    painter.setClipRect(QRectF(clip_x, 0, clip_w, float(self.height())))
                else:
                    # Vertical wipe: clip to a generous band around this line's own
                    # vertical position so it doesn't affect the other line.
                    line_center_y = (top_main_y - fm_top.ascent() / 2.0) if is_top \
                                    else (bot_main_y - fm_bottom.ascent() / 2.0)
                    band_h = (fm_top.height() if is_top else fm_bottom.height()) * 2.4
                    band_top = line_center_y - band_h / 2.0
                    clip_h = band_h * reveal
                    clip_y = band_top if direction == 'T2B' else (band_top + band_h - clip_h)
                    painter.setClipRect(QRectF(0, clip_y, float(self.width()), clip_h))

            elif m == 'Left Right Slide':
                painter.translate(self._transition_offset_x, 0)

            elif m in ('Flip', 'Squeeze', 'Pop Bounce'):
                # Scale around the LINE'S OWN vertical centre
                line_center_y = (top_main_y - fm_top.ascent() / 2.0) if is_top \
                                else (bot_main_y - fm_bottom.ascent() / 2.0)
                painter.translate(0, line_center_y)
                painter.scale(1.0, max(0.001, self._transition_scale_y))
                painter.translate(0, -line_center_y)

            elif m == 'CRT TV':
                line_cx = (top_x + top_width / 2.0) if is_top \
                          else (bottom_x + bottom_width / 2.0)
                painter.translate(line_cx, 0)
                painter.scale(max(0.001, self._transition_scale_x), 1.0)
                painter.translate(-line_cx, 0)
            return True

        def _draw_flip_line(is_top):
            """
            Draws one line for the standard (non-two-phase) transition path.
            Flip and Squeeze are both single-phase: the old line is cut out
            instantly and only the new line animates in (scaleY 0->1, handled
            by _begin_line_transition), same as Pop Bounce.
            """
            trans = _begin_line_transition(is_top)
            if is_top:
                draw_one_line(self.top_line, top_font, top_x, top_main_y,
                              self._top_highlight, top_scale,
                              self.top_speaker_tag, h_top_main)
                if self.ruby_enabled and hasattr(self, 'top_line_obj') and self.top_line_obj:
                    self.draw_ruby_layer(painter, self.top_line_obj, top_font, top_x, top_main_y)
                if self.romanization_enabled and self.top_roman:
                    draw_roman_text(self.top_roman, top_roman_font, top_roman_fm, top_x, top_roman_y)
            else:
                draw_one_line(self.bottom_line, bottom_font, bottom_x, bot_main_y,
                              self._bottom_highlight, bottom_scale,
                              self.bottom_speaker_tag, h_bot_main)
                if self.ruby_enabled and hasattr(self, 'bottom_line_obj') and self.bottom_line_obj:
                    self.draw_ruby_layer(painter, self.bottom_line_obj, bottom_font, bottom_x, bot_main_y)
                if self.romanization_enabled and self.bottom_roman:
                    draw_roman_text(self.bottom_roman, bot_roman_font, bot_roman_fm, bottom_x, bot_roman_y)
            if trans:
                painter.restore()

        # 1. Top Line
        _draw_flip_line(is_top=True)

        # 2. Bottom Line
        _draw_flip_line(is_top=False)

        # (Speaker Icons drawing code remains the same as previous)
        active_tag = None
        is_top_singing = (self._top_highlight > 1.0) and (self._top_highlight < top_orig_width - 2.0)
        is_bottom_singing = (self._bottom_highlight > 1.0) and (self._bottom_highlight < bottom_orig_width - 2.0)

        if is_bottom_singing: active_tag = self.bottom_speaker_tag
        elif is_top_singing: active_tag = self.top_speaker_tag
        else:
            if self.bottom_line_index > self.top_line_index:
                if self.top_line_index == 0 and self._top_highlight < 1.0: active_tag = self.top_speaker_tag
                else: active_tag = self.bottom_speaker_tag
            else: active_tag = self.top_speaker_tag

        target_icon = None
        if active_tag == '@m': target_icon = self.icon_man
        elif active_tag == '@w': target_icon = self.icon_woman
        elif active_tag == '@c': target_icon = self.icon_duet

        if target_icon and not target_icon.isNull():
            icon_size = 100
            margin_left = 60
            y_pos = (h - icon_size) / 2.5
            painter.setOpacity(0.6)
            painter.setBrush(QColor(0,0,0,150))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(margin_left + 5, int(y_pos) + 5, icon_size - 10, icon_size - 10)
            painter.setOpacity(1.0)
            scaled_icon = target_icon.scaled(icon_size, icon_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            painter.drawPixmap(margin_left, int(y_pos), scaled_icon)



    # --- Info Status Logic ---
    def _toggle_info_mode(self):
        self.info_mode_show_playing = not self.info_mode_show_playing
        self.update()

    def set_info_status(self, playing: str, next_song: str):
        self.info_text_playing = playing
        self.info_text_next = next_song
        if playing != self._playing_info_target:
            self._playing_info_target = playing
            if self._playing_info_anim is not None:
                self._playing_info_anim.stop()
                self._playing_info_anim = None

            if not self._playing_info_displayed:
                self._playing_info_displayed = playing
                if playing:
                    anim = QVariantAnimation(self)
                    anim.setDuration(240)
                    anim.setStartValue(0.0)
                    anim.setEndValue(1.0)
                    anim.setEasingCurve(QEasingCurve.OutCubic)
                    anim.valueChanged.connect(lambda v: (setattr(self, '_playing_info_alpha', float(v)), self.update()))
                    anim.finished.connect(lambda: setattr(self, '_playing_info_alpha', 1.0))
                    self._playing_info_anim = anim
                    anim.start()
                else:
                    self._playing_info_alpha = 1.0
            else:
                fade_out = QVariantAnimation(self)
                fade_out.setDuration(150)
                fade_out.setStartValue(self._playing_info_alpha)
                fade_out.setEndValue(0.0)
                fade_out.setEasingCurve(QEasingCurve.InCubic)
                fade_out.valueChanged.connect(lambda v: (setattr(self, '_playing_info_alpha', float(v)), self.update()))

                def _swap_and_fade_in():
                    if self._playing_info_anim is not fade_out:
                        return
                    self._playing_info_displayed = self._playing_info_target
                    if not self._playing_info_displayed:
                        self._playing_info_alpha = 1.0
                        self._playing_info_anim = None
                        self.update()
                        return
                    fade_in = QVariantAnimation(self)
                    fade_in.setDuration(240)
                    fade_in.setStartValue(0.0)
                    fade_in.setEndValue(1.0)
                    fade_in.setEasingCurve(QEasingCurve.OutCubic)
                    fade_in.valueChanged.connect(lambda v: (setattr(self, '_playing_info_alpha', float(v)), self.update()))
                    fade_in.finished.connect(lambda: (setattr(self, '_playing_info_alpha', 1.0), setattr(self, '_playing_info_anim', None)))
                    self._playing_info_anim = fade_in
                    fade_in.start()

                fade_out.finished.connect(_swap_and_fade_in)
                self._playing_info_anim = fade_out
                fade_out.start()
        self.update()

    # --- NEW: Mini Timer Methods with Progress Bar ---
    def set_mini_timer(self, current_ms, total_ms, visible):
        self.mini_timer_current_ms = current_ms
        self.mini_timer_total_ms = total_ms
        self.mini_timer_visible = visible
        self.update()

    def draw_mini_timer(self, painter: QPainter, w: float, h: float):
        if self.mini_timer_total_ms <= 0: return

        # 1. Format Time Text
        def fmt(ms):
            seconds = int(ms / 1000)
            m = seconds // 60
            s = seconds % 60
            return f"{m:02d}:{s:02d}"

        text = f"{fmt(self.mini_timer_current_ms)} / {fmt(self.mini_timer_total_ms)}"

        # 2. Setup Dimensions
        painter.setFont(self.mini_timer_font)
        fm = QFontMetrics(self.mini_timer_font)
        text_w = fm.horizontalAdvance(text)
        text_h = fm.height()

        padding_x = 15
        padding_y = 8
        bar_width = 200  # Fixed width for the side bar
        spacing = 15     # Space between text and bar
        bar_height = 8

        # Total Box Dimensions
        box_w = padding_x + text_w + spacing + bar_width + padding_x
        box_h = padding_y + text_h + padding_y

        x = (w - box_w) / 2
        y = 7 # Top margin

        # 3. Draw Background Container
        rect = QRectF(x, y, box_w, box_h)
        painter.setBrush(QColor(0, 0, 0, 160))
        painter.setPen(QPen(QColor(80, 80, 80), 1))
        painter.drawRoundedRect(rect, 8, 8)

        # 4. Draw Time Text (Left aligned inside box padding)
        text_rect = QRectF(x + padding_x, y, text_w, box_h)
        painter.setPen(Qt.white)
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, text)

        # 5. Draw Progress Bar (Right of text)
        bar_x = x + padding_x + text_w + spacing
        bar_y = y + (box_h - bar_height) / 2 # Vertically centered

        # Track (Background of bar)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(100, 100, 100))
        painter.drawRoundedRect(QRectF(bar_x, bar_y, bar_width, bar_height), 3, 3)

        # Fill (Foreground of bar)
        progress = self.mini_timer_current_ms / self.mini_timer_total_ms
        progress = max(0.0, min(1.0, progress))
        fill_w = bar_width * progress

        if self.pause_mode:
            fill_color = QColor("#ffeb3b") # Yellow
        else:
            fill_color = QColor("#00e676") # Green

        painter.setBrush(fill_color)
        painter.drawRoundedRect(QRectF(bar_x, bar_y, fill_w, bar_height), 3, 3)

    def set_show_smart_link(self, show: bool):
        self.show_smart_link = show
        self.update()

    def draw_overlay_info(self, painter):
        """Draws overlay information like IP address when idle."""
        if self.ui_state == 'IDLE' and self.remote_ip and self.remote_ip != '127.0.0.1' and self.show_smart_link:
            # Only draw if we have a real IP and the app is idle

            ip_text = f"SMART LINK: {self.remote_ip}"
            font = QFont("Arial", 16)
            font.setBold(True)
            painter.setFont(font)

            # Set up the box dimensions
            padding = 10
            metrics = QFontMetrics(font)
            text_w = metrics.horizontalAdvance(ip_text)
            text_h = metrics.height()

            box_w = text_w + padding * 2
            box_h = text_h + padding * 2

            # Position (Bottom Right Corner with 20px margin)
            x = self.width() - box_w - 20
            y = self.height() - box_h - 20

            rect = QRectF(x, y, box_w, box_h)

            # Draw Background Box (Semi-transparent dark grey/black)
            painter.setBrush(QColor(30, 30, 30, 180))
            painter.setPen(QPen(QColor(255, 255, 255, 100), 2))
            painter.drawRoundedRect(rect, 8, 8)

            # Draw Text (White)
            painter.setPen(Qt.white)
            painter.drawText(rect, Qt.AlignCenter, ip_text)

######################################
#######################################
#######################################
######################################

    def draw_shared_metadata(self, painter: QPainter, w: float, h: float):
        if not self.show_metadata: return

        # 1. Determine Banner Source
        target_banner = None

        # Priority 1: Folder Animation
        if self.metadata_bg_type == "Image Folder" and self.metadata_bg_folder_images:
            try:
                # Load current frame from path
                img_path = self.metadata_bg_folder_images[self.metadata_bg_folder_index]
                target_banner = QPixmap(img_path)
            except: pass

        # Priority 2: GIF Movie
        elif self.metadata_bg_movie and self.metadata_bg_movie.isValid():
            target_banner = self.metadata_bg_movie.currentPixmap()
            
        # Priority 3: Static Image
        elif self.metadata_bg_pixmap:
            target_banner = self.metadata_bg_pixmap

        if target_banner and not target_banner.isNull():
             # Scale logic (width fits screen, height maintains aspect ratio, capped at 40% screen height)
             bg_h = target_banner.height() * (w / target_banner.width())
             target_h = min(h * 0.4, bg_h)
             painter.drawPixmap(QRectF(0, h - target_h, w, target_h), target_banner, QRectF(target_banner.rect()))

        # 2. Setup Fonts & Metrics
        title_font = self.metadata_title_font
        fm_title = QFontMetrics(title_font)
        # Metadata screen uses its own fixed padding, independent of the
        # lyric display's left/right margin settings.
        padding = 60.0
        spacing = 6.0
        avail_w = w - (padding * 2)

        # 3. Process Title Lines (Handle Romanization/Subtitle)
        raw_lines = self.metadata_title_lines if self.metadata_title_lines else []
        main_title_str = raw_lines[0] if raw_lines else ""
        
        is_cjk_title = False
        try: 
            if main_title_str and romanizer.is_cjk(main_title_str): is_cjk_title = True
        except: pass

        should_show_subtitle = (len(raw_lines) > 1 and self.romanization_enabled and is_cjk_title)
        
        main_lines = []
        sub_lines = []
        
        sub_font = QFont(title_font)
        sub_font.setPointSizeF(max(20, title_font.pointSizeF() * 0.6))
        fm_sub = QFontMetrics(sub_font)

        if should_show_subtitle:
            sub_title_str = " ".join(raw_lines[1:])
            main_lines = self._wrap_text_to_lines(main_title_str, title_font, avail_w, max_lines=2)
            sub_lines = self._wrap_text_to_lines(sub_title_str, sub_font, avail_w, max_lines=1)
        else:
            for segment in raw_lines:
                main_lines.extend(self._wrap_text_to_lines(segment, title_font, avail_w, max_lines=2))
            main_lines = main_lines[:3]

        # 4. Calculate Heights
        total_title_h = (float(fm_title.height()) * len(main_lines))
        if sub_lines: total_title_h += float(fm_sub.height()) + 15.0

        singer_text = f"Singer: {self.metadata_singer}" if self.metadata_singer else ""
        singer_fm = QFontMetrics(self.metadata_singer_font)
        singer_h = float(singer_fm.height()) if singer_text else 0.0

        info_lines = []
        if self.show_metadata_info:
            if self.metadata_m: info_lines.append(f"Music: {self.metadata_m}")
            if self.metadata_l: info_lines.append(f"Lyrics: {self.metadata_l}")
        info_fm = QFontMetrics(self.metadata_info_font)
        total_info_h = sum([float(info_fm.height()) for _ in info_lines]) + max(0, len(info_lines)-1)*spacing

        # 5. Position Calculation
        singer_is_bottom = "Bottom" in self.metadata_singer_align
        info_is_bottom = "Bottom" in self.metadata_info_align
        avail_h = h - (padding * 2)
        main_content_h = total_title_h
        if singer_text and not singer_is_bottom: main_content_h += 20 + singer_h
        if info_lines and not info_is_bottom: main_content_h += 20 + total_info_h

        start_y = padding + (avail_h - main_content_h) / 2.0
        curr_y = start_y + self.metadata_title_pos_y

        # Determine Title Color
        title_color = self.metadata_title_color
        if self.metadata_title_random_colors:
             color_pool = ["#00d5d5", "#ff0000", "#ef9f00", "#00d300", "#0000ff", "#aa00ff"]
             try:
                 idx = abs(hash(main_title_str)) % len(color_pool)
                 title_color = QColor(color_pool[idx])
             except: pass

        # 6. Draw Title
        for line in main_lines:
            line_w = float(fm_title.horizontalAdvance(line))
            curr_y += float(fm_title.ascent())
            x = self._calculate_align_x(w, line_w, self.metadata_title_align, padding) + self.metadata_title_pos_x
            
            # Base + Glow
            self._draw_text_with_outline(painter, x, curr_y, line, title_font,
                                         title_color, self.metadata_title_outline_color,
                                         self.metadata_title_glow, title_color,
                                         self.metadata_title_glow_strength, self.metadata_title_outline_thickness)
            # Shiny Overlay
            self._draw_text_with_outline(painter, x, curr_y, line, title_font,
                                         title_color, self.metadata_title_outline_color,
                                         self.metadata_title_glow, QColor("white"),
                                         self.metadata_title_glow_strength, self.metadata_title_outline_thickness)
            curr_y += float(fm_title.descent()) + spacing

        # Draw Subtitle
        if sub_lines:
            curr_y += 10
            for line in sub_lines:
                line_w = float(fm_sub.horizontalAdvance(line))
                curr_y += float(fm_sub.ascent())
                x = self._calculate_align_x(w, line_w, self.metadata_title_align, padding) + self.metadata_title_pos_x
                self._draw_text_with_outline(painter, x, curr_y, line, sub_font,
                                             QColor("#DDDDDD"), QColor("black"), False, outline_thickness=2)
                curr_y += float(fm_sub.descent())

        # 7. Draw Singer
        if singer_text:
            singer_w = float(singer_fm.horizontalAdvance(singer_text))
            sx = self._calculate_align_x(w, singer_w, self.metadata_singer_align, padding) + self.metadata_singer_pos_x
            
            if singer_is_bottom:
                bottom_offset = padding
                if info_lines and info_is_bottom: bottom_offset += total_info_h + 10
                sy = h - bottom_offset - singer_h + float(singer_fm.ascent()) + self.metadata_singer_pos_y
            else:
                curr_y += 20
                sy = curr_y + float(singer_fm.ascent()) + self.metadata_singer_pos_y
                curr_y += singer_h

            self._draw_text_with_outline(painter, sx, sy, singer_text, self.metadata_singer_font,
                                         self.metadata_singer_color, self.metadata_singer_outline_color,
                                         self.metadata_singer_glow, self.metadata_singer_color,
                                         self.metadata_singer_glow_strength, self.metadata_singer_outline_thickness)

        # 8. Draw Info
        if info_lines:
            if info_is_bottom:
                curr_info_y = h - padding - total_info_h + float(info_fm.ascent())
                draw_y = curr_info_y
            else:
                curr_y += 40
                draw_y = curr_y + float(info_fm.ascent())

            for line in info_lines:
                iw = float(info_fm.horizontalAdvance(line))
                ix = self._calculate_align_x(w, iw, self.metadata_info_align, padding)
                self._draw_text_with_outline(painter, ix, draw_y, line, self.metadata_info_font,
                                             self.metadata_info_color, self.metadata_info_outline_color,
                                             self.metadata_info_glow, self.metadata_info_color,
                                             self.metadata_info_glow_strength, self.metadata_info_outline_thickness)
                draw_y += float(info_fm.height()) + spacing

    def draw_shared_countdown(self, painter: QPainter, w: float, h: float, y_anchor: float, x_anchor: float = None):
        """Helper to draw countdown. If x_anchor is provided, it centers/aligns there."""
        if not self.countdown_state: return

        # Default Left Margin if no X provided
        default_x = 80.0 
        
        # 1. Text Mode
        if self.countdown_type == "Default (Color Text)":
             cf = QFont(self.countdown_font)
             cfm = QFontMetrics(cf)
             cw = cfm.horizontalAdvance(self.countdown_text)
             
             # Calculate X
             if x_anchor is not None:
                 # Center on the anchor
                 cx = x_anchor - (cw / 2)
             else:
                 cx = default_x

             self._draw_text_with_outline(painter, cx, y_anchor, self.countdown_text, cf, self.countdown_color, self.outline_base_color, False)
        
        # 2. Sprite Modes
        elif self.countdown_type in ("Sprites (Individual Images)", "Sprites (Stacked)"):
            target_h = self.countdown_image_height
            
            if x_anchor is not None:
                # In-Line / Top of the Lyrics Mode
                cd_y_top = y_anchor - target_h + 10 
                cd_x_base = x_anchor - (target_h / 2) 
            else:
                # Default Mode
                cd_y_top = y_anchor - target_h 
                cd_x_base = 80.0 # Default Left Margin

            if self.countdown_type == "Sprites (Individual Images)":
                pixmap = self.countdown_sprites.get(self.countdown_state)
                if pixmap and not pixmap.isNull():
                    aspect = pixmap.width() / pixmap.height()
                    target_w = target_h * aspect
                    if x_anchor is not None:
                        cd_x_base = x_anchor - (target_w / 2)
                    target_rect = QRectF(cd_x_base, cd_y_top, target_w, target_h)
                    painter.drawPixmap(target_rect, pixmap, QRectF(pixmap.rect()))

            else: # Stacked
                state_order = {"Go": 0, "1": 1, "2": 2, "3": 3, "4": 4}
                current_state_value = state_order.get(self.countdown_state, -1)
                
                # --- LOGIC BRANCHING ---
                is_top_middle = (self.countdown_4lines_placement == "Top of Lyrics") and (x_anchor is not None)
                
                # A. TOP OF THE LYRICS (Fixed Width + Centered)
                if is_top_middle:
                    # [FIX START] Filter strictly for EXISTING sprites only
                    valid_layout_items = []
                    for idx, (pixmap, target_w) in enumerate(self.countdown_stacked_cache):
                        if pixmap and not pixmap.isNull():
                            # Store original index to check against current_state_value later
                            valid_layout_items.append((idx, pixmap, target_w))

                    # 1. Calculate Width of ONLY the existing sprites (Collapse missing ones)
                    full_stack_width = 0
                    if valid_layout_items:
                        full_stack_width = sum(item[2] for item in valid_layout_items) + \
                                           (len(valid_layout_items) - 1) * self.countdown_stacked_spacing
                    
                    # 2. Set Fixed Start X (Centered based on collapsed width)
                    current_x = x_anchor - (full_stack_width / 2.0)
                    
                    # 3. Draw items
                    for idx, pixmap, target_w in valid_layout_items:
                        # Only draw if the item is active in the current state (e.g. 4, 3, 2...)
                        if idx <= current_state_value:
                            target_rect = QRectF(current_x, cd_y_top, target_w, target_h)
                            painter.drawPixmap(target_rect, pixmap, QRectF(pixmap.rect()))
                        
                        # Increment X based on this item's width (so next item sits right next to it)
                        current_x += target_w + self.countdown_stacked_spacing

                # B. IN-LINE MODE (Reverse Order: 4 -> 3 -> 2... + Right Aligned to Anchor)
                elif x_anchor is not None:
                    valid_items_to_draw = []
                    for idx in range(current_state_value, -1, -1):
                        if 0 <= idx < len(self.countdown_stacked_cache):
                            pixmap, target_w = self.countdown_stacked_cache[idx]
                            if pixmap and not pixmap.isNull():
                                valid_items_to_draw.append((pixmap, target_w))
                    
                    total_stack_width = 0
                    if valid_items_to_draw:
                        total_stack_width = sum(item[1] for item in valid_items_to_draw)
                        total_stack_width += (len(valid_items_to_draw) - 1) * self.countdown_stacked_spacing

                    current_x = x_anchor - total_stack_width 

                    for pixmap, target_w in valid_items_to_draw:
                        target_rect = QRectF(current_x, cd_y_top, target_w, target_h)
                        painter.drawPixmap(target_rect, pixmap, QRectF(pixmap.rect()))
                        current_x += target_w + self.countdown_stacked_spacing

                # C. DEFAULT MODE (Standard Order: Go -> 1 -> 2...)
                else:
                    current_x = cd_x_base 
                    for image_state_value, (pixmap, target_w) in enumerate(self.countdown_stacked_cache):
                        if image_state_value <= current_state_value:
                            if pixmap and not pixmap.isNull():
                                target_rect = QRectF(current_x, cd_y_top, target_w, target_h)
                                painter.drawPixmap(target_rect, pixmap, QRectF(pixmap.rect()))
                                current_x += target_w + self.countdown_stacked_spacing
