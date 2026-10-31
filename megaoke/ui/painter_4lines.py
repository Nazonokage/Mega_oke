# ui_painter_4lines.py
import os
from megaoke.core.config import FONT_DIR
from PyQt5.QtGui import QFont, QFontMetrics, QColor, QPainter, QBrush, QPen, QMovie
from PyQt5.QtCore import Qt, QRectF

def draw_4lines_mode(painter_obj, painter, w, h):
    """
    Custom painting logic for 4-Lines Lyric Mode.
    Includes Smart Arrow Logic, Conditional Countdown Placement, and Romanization Support.
    """
    
    # 1. DRAW METADATA (Highest Priority)
    if painter_obj.show_metadata:
        painter_obj.draw_shared_metadata(painter, w, h)
        return 

    # 2. DRAW INTERLUDE (The Clean Break Switch)
    if painter_obj.interlude_active:
        painter_obj.draw_interlude(painter, w, h)
        return 

    # 3. Setup Data
    lines_data = getattr(painter_obj, 'four_lines_data', [])
    if not lines_data:
        return
        
    # --- CONFIGURATION & ROMANIZATION CHECK ---
    config_roman_enabled = painter_obj.romanization_enabled

    # [FIX] Check if there is ACTUAL romanization text to display in the current lines.
    # We strictly check using .strip() to ensure no empty spaces trigger the gap.
    has_actual_roman_content = False
    if config_roman_enabled:
        for item in lines_data:
            # item structure is (text, highlight, tag, roman_text)
            if len(item) >= 4 and item[3] and item[3].strip(): 
                has_actual_roman_content = True
                break
    
    # Effective state: Only enable layout reservation if enabled globally AND content exists
    has_romanization = config_roman_enabled and has_actual_roman_content
    
    # [LOGIC] Disable user Line Gap if Romanization is enabled to make space
    # Use a fixed small padding (12px) instead
    line_spacing = 12.0 if has_romanization else painter_obj.line_gap
    
    font = painter_obj.font
    
    # Scale Factor Logic (for very large fonts)
    scale_factor = 1.0
    if font.pointSize() > 40:
        scale_factor = 0.85
        font = QFont(font)
        font.setPointSizeF(font.pointSizeF() * scale_factor)
    
    # Main Font Metrics
    painter.setFont(font)
    fm = QFontMetrics(font)
    line_height = fm.height()
    main_ascent = fm.ascent()
    
    # Romanization Font Metrics
    roman_font = QFont(font)
    roman_height = 0.0
    roman_ascent = 0.0
    roman_gap = 2.0 # Gap between Roman text and Main text
    
    if has_romanization:
        r_scale = painter_obj.roman_font_scale # e.g., 0.5
        if font.pointSizeF() > 0:
            roman_font.setPointSizeF(max(8.0, font.pointSizeF() * r_scale))
        else:
            roman_font.setPointSize(max(8, int(font.pointSize() * r_scale)))
            
        rfm = QFontMetrics(roman_font)
        roman_height = float(rfm.height())
        roman_ascent = float(rfm.ascent())

    # Calculate Block Height (Main + Romanization if enabled)
    block_height = line_height
    if has_romanization:
        block_height += roman_height + roman_gap
    
    # Calculate Total Height
    num_lines = 4
    total_h = (block_height * num_lines) + (line_spacing * (num_lines - 1))
    
    # Start Y (Centered vertically)
    start_y = (h - total_h) / 2.0 

    # Shadow Settings
    shadow_enabled = painter_obj.lyric_shadow_enabled
    if shadow_enabled:
        shadow_color = QColor(painter_obj.lyric_shadow_color)
        shadow_radius = painter_obj.lyric_shadow_radius
        shadow_padding = painter_obj.manual_shadow_padding

    # --- ARROW ASSET LOADING ---
    if not hasattr(painter_obj, 'arrow_movie'):
        arrow_path = os.path.join(FONT_DIR, "arrow.gif")
        if os.path.exists(arrow_path):
            painter_obj.arrow_movie = QMovie(arrow_path)
            painter_obj.arrow_movie.setCacheMode(QMovie.CacheAll)
            painter_obj.arrow_movie.frameChanged.connect(lambda: painter_obj.update())
            painter_obj.arrow_movie.start()
        else:
            painter_obj.arrow_movie = None
    
    if getattr(painter_obj, 'arrow_movie', None):
        if painter_obj.arrow_movie.state() == QMovie.NotRunning:
            painter_obj.arrow_movie.start()

    active_icon_tag = None
    target_index = getattr(painter_obj, 'active_line_index', -1)
    
    # Countdown Placement Check
    is_inline_countdown = (painter_obj.countdown_4lines_placement == "In Line (Active Row)")
    countdown_drawn = False

    # 4. Draw Lyrics Loop
    for i in range(num_lines):
        if i >= len(lines_data):
            break
            
        # Unpack safely (handle 3 or 4 items)
        item = lines_data[i]
        if len(item) >= 4:
            text, raw_highlight_px, speaker_tag, roman_text = item[:4]
        else:
            text, raw_highlight_px, speaker_tag = item[:3]
            roman_text = ""
        
        # Calculate Base Y for the current Block
        block_y = start_y + (i * (block_height + line_spacing))
        
        # [FIX] Determine Y Positions based on Setting (Top vs Bottom)
        if has_romanization:
            roman_pos = getattr(painter_obj, 'roman_position', 'Top')
            
            if roman_pos == 'Bottom':
                # Block structure: [Main Text] -> [Gap] -> [Romanization]
                main_y_pos = block_y + main_ascent
                # Roman text sits below the main line height
                roman_y_pos = block_y + line_height + roman_gap + roman_ascent
            else:
                # Block structure: [Romanization] -> [Gap] -> [Main Text] (Default Top)
                # Main text is pushed down by roman height
                main_y_pos = block_y + roman_height + roman_gap + main_ascent
                roman_y_pos = block_y + roman_ascent
        else:
            main_y_pos = block_y + main_ascent
        
        # Only process valid text
        if text:
            highlight_px = raw_highlight_px * scale_factor
            
            # --- Transition: wrap this slot if it's newly changed ---
            _slot_changed = (i in getattr(painter_obj, '_transition_changed_slots', set()))
            _run_transition = (
                _slot_changed and
                getattr(painter_obj, 'lyric_transition_mode', 'Off') != 'Off' and
                getattr(painter_obj, '_transition_timer', None) is not None and
                painter_obj._transition_timer.isActive()
            )
            if _run_transition:
                m = getattr(painter_obj, '_active_transition_mode', painter_obj.lyric_transition_mode)

                painter.save()
                _ALPHA_MODES = ('Fade In', 'Slide Up', 'Crossfade', 'CRT TV',
                                'Left Right Slide', 'Wipe')
                if m in _ALPHA_MODES:
                    painter.setOpacity(painter_obj._transition_alpha / 255.0)
                if m == 'Slide Up':
                    painter.translate(0, painter_obj._transition_offset_y)
                elif m == 'Push Up':
                    painter.translate(0, painter_obj._transition_offset_y)
                elif m == 'Wipe':
                    reveal = painter_obj._transition_offset_x  # 0.0 → 1.0
                    direction = getattr(painter_obj, '_transition_wipe_dir', 'L2R')
                    if direction in ('L2R', 'R2L'):
                        clip_w = float(w) * reveal
                        clip_x = 0.0 if direction == 'L2R' else (float(w) - clip_w)
                        painter.setClipRect(QRectF(clip_x, 0, clip_w, float(h)))
                    else:
                        # Vertical wipe: clip to a band around this slot's own row
                        band_top = block_y - 10.0
                        band_h = block_height + 20.0
                        clip_h = band_h * reveal
                        clip_y = band_top if direction == 'T2B' else (band_top + band_h - clip_h)
                        painter.setClipRect(QRectF(0, clip_y, float(w), clip_h))
                elif m == 'Left Right Slide':
                    painter.translate(painter_obj._transition_offset_x, 0)
                elif m in ('Flip', 'Squeeze', 'Pop Bounce'):
                    # Old slot text is cut out instantly; only the new text
                    # animates in, scaling up from a thin horizontal line.
                    cy = block_y + block_height / 2.0
                    painter.translate(0, cy)
                    painter.scale(1.0, max(0.001, painter_obj._transition_scale_y))
                    painter.translate(0, -cy)
                elif m == 'CRT TV':
                    avail_w2 = w - (painter_obj.lyric_margin_left + painter_obj.lyric_margin_right)
                    _, _, tw2 = painter_obj.scaled_font_for_text(text, font, avail_w2)
                    cx = (w - tw2) / 2.0 + tw2 / 2.0
                    painter.translate(cx, 0)
                    painter.scale(max(0.001, painter_obj._transition_scale_x), 1.0)
                    painter.translate(-cx, 0)
                # Crossfade & Fade In are opacity-only (already set above)

            # --- Auto-Scaling Logic for Main Text ---
            avail_w = w - (painter_obj.lyric_margin_left + painter_obj.lyric_margin_right)
            used_font, used_fm, text_w = painter_obj.scaled_font_for_text(text, font, avail_w)
            
            x_pos = (w - text_w) / 2.0

            # Determine Active Singer for Icons
            if highlight_px > 1.0 and highlight_px < (text_w - 5.0):
                active_icon_tag = speaker_tag

            # --- TARGET INDICATOR LOGIC (ARROW or COUNTDOWN) ---
            if i == target_index:
                
                should_draw_inline_cd = (
                    is_inline_countdown and 
                    painter_obj.countdown_state and 
                    highlight_px <= 0
                )

                if should_draw_inline_cd:
                    gap_from_text = 15.0 
                    
                    # [FIX 1] Vertical Centering for Sprites
                    if painter_obj.countdown_type == "Default (Color Text)":
                        indicator_y_anchor = main_y_pos
                        # Text draws correctly from baseline, simple X offset
                        cd_x = x_pos - gap_from_text
                    else:
                        # Sprites draw Top-Left usually, but 'draw_shared_countdown' applies specific offsets.
                        # It applies (y - h + 10). We counteract this to center it.
                        cd_h = painter_obj.countdown_image_height
                        
                        # Geometric vertical center of the text line
                        text_top = main_y_pos - main_ascent
                        text_center_y = text_top + (line_height / 2.0)
                        
                        # We pass a Y that results in the sprite being centered
                        indicator_y_anchor = text_center_y + (cd_h / 2.0) - 10.0
                        
                        # [FIX 2] Horizontal Overlap Fix
                        # draw_shared_countdown CENTERS the sprite on the X we pass.
                        # So we shift X left by half the sprite width (approximated by cd_h)
                        # so the Right Edge touches (x_pos - gap).
                        cd_x = x_pos - gap_from_text - (cd_h / 2.0)

                    painter_obj.draw_shared_countdown(painter, w, h, indicator_y_anchor, x_anchor=cd_x)
                    countdown_drawn = True
                    
                elif getattr(painter_obj, 'show_4lines_arrow', True) and highlight_px <= 0 and painter_obj.countdown_state:
                    
                    if getattr(painter_obj, 'arrow_movie', None) and painter_obj.arrow_movie.isValid():
                        current_frame = painter_obj.arrow_movie.currentPixmap()
                        if not current_frame.isNull():
                            target_arrow_h = line_height * 0.8
                            scaled_arrow = current_frame.scaledToHeight(int(target_arrow_h), Qt.SmoothTransformation)
                            
                            arrow_margin = 25
                            arrow_x = x_pos - scaled_arrow.width() - arrow_margin
                            
                            text_top = main_y_pos - main_ascent
                            text_center_y = text_top + (line_height / 2)
                            arrow_y = text_center_y - (scaled_arrow.height() / 2)
                            
                            painter.drawPixmap(int(arrow_x), int(arrow_y), scaled_arrow)

            # --- A. Draw Shadow Box (Covers whole block) ---
            if shadow_enabled:
                painter.save()
                painter.setPen(Qt.NoPen)
                painter.setBrush(QBrush(shadow_color))
                
                # Shadow covers block_y to block_y + block_height
                rect_x = x_pos - shadow_padding
                rect_w = text_w + (shadow_padding * 2)
                
                # Calculate shadow rect
                s_rect_y = block_y - (shadow_padding * 0.35)
                s_rect_h = block_height + shadow_padding
                
                painter.drawRoundedRect(QRectF(rect_x, s_rect_y, rect_w, s_rect_h), shadow_radius, shadow_radius)
                painter.restore()

            # --- B. Determine Colors ---
            if speaker_tag and speaker_tag in ['@m', '@w', '@c']:
                main_color = painter_obj._get_highlight_color(speaker_tag, text)
                active_fill = main_color
                base_fill = main_color.lighter(190)
                base_outline = main_color.darker(170)
                active_outline = QColor(Qt.white)
            else:
                base_fill = painter_obj._get_base_color()
                base_outline = painter_obj._get_base_outline()
                active_fill = painter_obj._get_highlight_color(speaker_tag, text)
                active_outline = painter_obj.outline_highlight_color

            # Random highlight + "Darker Outline from Random Colors"
            if painter_obj.random_highlight_enabled and painter_obj.random_outline_darker:
                active_outline = active_fill.darker(200)
            
            # --- C. Draw Romanization (If Enabled) ---
            if has_romanization and roman_text and roman_text.strip():
                # Center roman text relative to main text
                r_w = rfm.horizontalAdvance(roman_text)
                r_x = x_pos + (text_w - r_w) / 2.0
                
                # Use base colors for Romanization (white/black usually)
                painter_obj._draw_text_with_outline(
                    painter, r_x, roman_y_pos, roman_text, roman_font,
                    painter_obj._get_base_color(), painter_obj._get_base_outline(),
                    False, outline_thickness=2
                )

            # --- D. Draw Base Main Text ---
            painter_obj._draw_text_with_outline(
                painter, x_pos, main_y_pos, text, used_font, 
                base_fill, base_outline,
                painter_obj.glow_enabled and painter_obj.glow_main_enabled,
                painter_obj.main_glow_color, painter_obj.glow_strength,
                painter_obj.outline_thickness
            )

            # --- E. Draw Highlight (Clipped) ---
            if highlight_px > 0:
                painter.save()
                # Clip rect focuses on the Main Text line
                clip_rect = QRectF(x_pos - 10, main_y_pos - line_height, highlight_px + 20, line_height * 2)
                painter.setClipRect(clip_rect)
                
                painter_obj._draw_text_with_outline(
                    painter, x_pos, main_y_pos, text, used_font, 
                    active_fill, active_outline,
                    painter_obj.glow_enabled and painter_obj.glow_speaker_enabled,
                    active_fill, painter_obj.glow_strength,
                    painter_obj.outline_thickness
                )
                painter.restore()

            # Close per-slot transition (painter.save() above always has a matching restore now
            # that Flip/Squeeze/Pop Bounce are all single-phase, cut-old/animate-new)
            if _run_transition:
                painter.restore()

    # 5. Draw Countdown (Only if NOT drawn inline)
    if painter_obj.countdown_state and not countdown_drawn:
        placement = getattr(painter_obj, 'countdown_4lines_placement', 'Default').strip()
        
        if placement == "Top of Lyrics":
            cd_y_anchor = start_y - 20.0
            if cd_y_anchor < 50: cd_y_anchor = 50
            painter_obj.draw_shared_countdown(painter, w, h, cd_y_anchor, x_anchor=(w / 2.0))
        else:
            # Default Left
            cd_y_anchor = start_y + 150.0 
            painter_obj.draw_shared_countdown(painter, w, h, cd_y_anchor)

    # 6. Draw Singer Icons
    if active_icon_tag:
        target_icon = None
        if active_icon_tag == '@m': target_icon = painter_obj.icon_man
        elif active_icon_tag == '@w': target_icon = painter_obj.icon_woman
        elif active_icon_tag == '@c': target_icon = painter_obj.icon_duet

        if target_icon and not target_icon.isNull():
            icon_size = 100
            margin_left = 60
            y_pos = (h - icon_size) / 2.5
            
            painter.save()
            painter.setOpacity(0.6)
            painter.setBrush(QColor(0,0,0,150))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(margin_left + 5, int(y_pos) + 5, icon_size - 10, icon_size - 10)
            painter.setOpacity(1.0)
            
            scaled_icon = target_icon.scaled(icon_size, icon_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            painter.drawPixmap(margin_left, int(y_pos), scaled_icon)
            painter.restore()