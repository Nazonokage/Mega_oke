"""Song database loading, user-content scanning, and song CRUD mixin for KaraokeApp."""

import os
import re
from typing import Dict, Optional

from PyQt5.QtWidgets import QDialog, QFileDialog, QMessageBox

from megaoke.core.config import (
    NEW_SONGS_PATH,
    USER_AUDIO_EXTENSIONS,
    USER_MIDI_EXTENSIONS,
    USER_VIDEO_EXTENSIONS,
)
from megaoke.db.parsers import (
    CryptoError,
    MegDataImporter,
    MegidxFile,
    decrypt_mgd_payload,
    is_mgd_path,
    load_and_parse_megidx,
)
from megaoke.ui.dialogs import (
    AddSongDialog,
    BatchImportDialog,
    EditSongDialog,
    SongMenuDialog,
)


class SongLibraryMixin:
    """Encapsulates MEGIDX/MGD database loading, user content scan, and song editing."""

    def scan_user_content(self):
        """Scans configured folder for User MTV/MP3/MIDI files and adds to database."""
        folder = self.settings.get('user_content_path', '')
        if not folder or not os.path.exists(folder):
            return

        self.log_to_status(f"Scanning User Content: {folder}...")

        # [MODIFIED] Include user_midi in cleanup
        self.song_database = [s for s in self.song_database if
                              s.get('type') not in ('user_mtv', 'user_mp3', 'user_midi')]

        count = 0
        pattern = re.compile(r'^(\d+)\s*-\s*(.+?)\s*-\s*(.+?)\.(.+)$')

        try:
            for fname in os.listdir(folder):
                match = pattern.match(fname)
                if match:
                    code_str, title, artist, ext = match.groups()
                    ext = '.' + ext.lower()
                    full_path = os.path.join(folder, fname)

                    s_type = 'unknown'
                    if ext in USER_VIDEO_EXTENSIONS:
                        s_type = 'user_mtv'
                    elif ext in USER_AUDIO_EXTENSIONS:
                        s_type = 'user_mp3'
                    # [NEW] Detect User MIDI
                    elif ext in USER_MIDI_EXTENSIONS:
                        s_type = 'user_midi'
                    else:
                        continue

                    # [MODIFIED] Determine target language name
                    if s_type == 'user_mtv':
                        target_lang = "MTV"
                    elif s_type == 'user_mp3':
                        target_lang = "MP3"
                    elif s_type == 'user_midi':
                        target_lang = "User MIDI"  # This triggers UTF-8 in parsers.py

                    found_id = None
                    # Search for existing ID
                    for lid, name in self.language_map.items():
                        if name == target_lang:
                            found_id = lid
                            break

                    # Create new ID if missing
                    if found_id is None:
                        new_id = max(
                            self.language_map.keys()) + 1 if self.language_map else 1
                        self.language_map[new_id] = target_lang
                        found_id = new_id

                    lang_id = found_id

                    song_entry = {
                        "code": int(code_str),
                        "name": title.strip(),
                        "artistName": artist.strip(),
                        "lang_id": lang_id,
                        "langName": target_lang,
                        "type": s_type,
                        "file_path": full_path,
                        "sort_char": title.strip()[0].upper() if title else '?'
                    }

                    self.song_database.append(song_entry)
                    count += 1

            self.log_to_status(f"Added {count} user files to database.")
            self.initialize_search_engine()

        except Exception as e:
            print(f"User Content Scan Error: {e}")

    # --- Add helper for New Songs Path ---
    def _get_newsongs_path(self):
        folder = self.settings.get('idx_folder_path', '')
        if folder and os.path.isdir(folder):
            return os.path.join(folder, "newsong.lst")
        return NEW_SONGS_PATH

    def load_new_songs(self):
        path = self._get_newsongs_path()
        self.painter.new_songs_list = []
        loaded_from_file = False

        # 1. Try file
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                    for line in f:
                        if not line.strip(): continue
                        parts = line.strip().split('|')
                        if len(parts) >= 3:
                            self.painter.new_songs_list.append(
                                (parts[0].strip(), parts[1].strip(), parts[2].strip()))
                        elif len(parts) == 2:
                            self.painter.new_songs_list.append(
                                ("", parts[0].strip(), parts[1].strip()))
                if self.painter.new_songs_list:
                    loaded_from_file = True
            except Exception:
                pass

        # 2. Auto-generate from Database (Top 50 highest codes)
        if not loaded_from_file and self.song_database:
            try:
                # Sort by Code Descending
                sorted_songs = sorted(self.song_database,
                                      key=lambda x: int(x.get('code', 0)), reverse=True)
                for s in sorted_songs[:50]:
                    code = str(s.get('code', '')).zfill(6)
                    title = s.get('name', 'Unknown')
                    artist = s.get('artistName', 'Unknown')
                    self.painter.new_songs_list.append((code, title, artist))
                self.log_to_status(
                    f"Generated New Songs list ({len(self.painter.new_songs_list)} items).")
            except Exception as e:
                print(f"Error generating new songs: {e}")

        # Reset paging
        self.painter.new_songs_page = 0
        self.painter.update()


    def _save_megidx_safely(self, mega, idx_path):
        temp_idx = idx_path + ".tmp"
        if os.path.exists(temp_idx):
            os.remove(temp_idx)
        mega.save(temp_idx)
        os.replace(temp_idx, idx_path)

    def try_auto_load_idx_folder(self):
        folder_path = self.settings.get('idx_folder_path', '')
        if not folder_path or not os.path.isdir(folder_path):
            self.log_to_status("No valid IDX folder set in settings.")
            return

        idx_path = self._find_song_index_path(folder_path)
        mid_path = ""
        vol_map = {}

        self.log_to_status(f"Scanning folder: {folder_path}...")
        try:
            files = os.listdir(folder_path)
            for f in files:
                lower_f = f.lower()
                full_path = os.path.join(folder_path, f)

                if lower_f.startswith('megidx') or lower_f.endswith(
                        '.idx') or lower_f.startswith('songindex') or lower_f.endswith(
                        '.mgd'):
                    pass

                # --- FIX: Smarter MIDI file detection ---
                elif lower_f.startswith('megmid') or lower_f.endswith(
                        '.dat') or lower_f.startswith('songdata'):
                    # If we haven't found a midi file yet, take this one
                    if not mid_path:
                        mid_path = full_path
                    else:
                        # If we already have a file, but this new one is 'megmid',
                        # PREFER 'megmid' over 'songdata.dat' to fix legacy conflicts.
                        if 'megmid' in lower_f and 'megmid' not in os.path.basename(
                                mid_path).lower():
                            mid_path = full_path
                # ----------------------------------------

                elif lower_f.startswith('megvol') or lower_f.startswith('songmp3'):
                    # (MP3 volume logic remains the same)
                    if lower_f.startswith('megvol'):
                        suffix = lower_f.replace('megvol', '', 1)
                    else:
                        suffix = lower_f.replace('songmp3', '', 1)

                    if '.' in suffix:
                        suffix = suffix.split('.')[0]

                    if suffix == '':
                        vol_map[0] = full_path
                    elif suffix.isdigit():
                        vol_map[int(suffix)] = full_path

            if idx_path:
                self.log_to_status(
                    f"Loading Song Song Index: {os.path.basename(idx_path)}...")
                with open(idx_path, 'rb') as f:
                    buffer = f.read()

                self.db_is_encrypted = is_mgd_path(idx_path)
                if self.db_is_encrypted:
                    try:
                        buffer = decrypt_mgd_payload(buffer)
                        self.log_to_status(
                            "Encrypted database (.mgd) decrypted. Adding/editing songs is disabled for this database.")
                    except CryptoError as e:
                        self.log_to_status(f"Failed to decrypt encrypted database: {e}")
                        self.song_database = []
                        self.language_map = {}
                        return

                db_result = load_and_parse_megidx(buffer, self.log_to_status)
                self.song_database = db_result.get("songs", [])
                self.language_map = db_result.get("languages", {})
                self.log_to_status(f"Index Loaded: {len(self.song_database)} songs.")
                self.initialize_search_engine()
            else:
                self.db_is_encrypted = False
                self.log_to_status("No Song Index file found in folder.")

            if mid_path:
                self.log_to_status(
                    f"Loading MIDI pack: {os.path.basename(mid_path)}...")

                if hasattr(self, 'megmid_handle') and self.megmid_handle:
                    self.megmid_handle.close()
                self.megmid_handle = open(mid_path, 'rb')
                self.megmid_buffer = True  # Just a flag to say it exists
            else:
                self.log_to_status("No midi pack binary file found in folder.")

            if vol_map:
                max_index = max(vol_map.keys())
                self.megvol_files = [None] * (max_index + 1)
                found_count = 0
                for idx, path in vol_map.items():
                    self.megvol_files[idx] = path
                    found_count += 1
                self.log_to_status(
                    f"Loaded {found_count} MP3 pack files (Max Index: {max_index}).")
            else:
                self.megvol_files = []
                self.log_to_status("No MP3 pack files found (MP3s might not play).")

            self.load_new_songs()
            self.scan_user_content()
            self.check_files_loaded()
        except Exception as e:
            self.log_to_status(f"Auto-load failed: {e}")
            import traceback
            traceback.print_exc()

    def on_load_megidx(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open Song Index File", "",
                                              "Song index files (*.megidx *megidx *.idx *.mgd);;Encrypted database (*.mgd);;All files (*.*)")
        if not path: return
        self.on_stop()
        try:
            with open(path, 'rb') as f:
                buffer = f.read()

            self.db_is_encrypted = is_mgd_path(path)
            if self.db_is_encrypted:
                try:
                    buffer = decrypt_mgd_payload(buffer)
                except CryptoError as e:
                    QMessageBox.critical(self, "Decryption Failed",
                                         f"Could not open encrypted database:\n{e}")
                    self.log_to_status(f"Encrypted database decrypt failed: {e}")
                    return
                self.log_to_status(
                    "Encrypted database (.mgd) decrypted. Adding/editing songs is disabled for this database.")

            db_result = load_and_parse_megidx(buffer, self.log_to_status)
            self.song_database = db_result.get("songs", [])
            self.language_map = db_result.get("languages", {})
            self.log_to_status(
                f"Song index loaded. {len(self.song_database)} songs found.")
            self.initialize_search_engine()
            self.check_files_loaded()
        except Exception as e:
            self.log_to_status(f"Song index Parse Error: {e}")

    def check_files_loaded(self):
        has_songs = bool(self.song_database)
        has_midi = bool(self.megmid_buffer)
        has_vols = bool(self.megvol_files)

        # --- REMOTE UPGRADE: SYNC RAM DB ---
        # Forces the remote server to grab the newest database reference
        if self.remote_thread:
            self.remote_thread.worker.set_song_database(self.song_database)
        # -----------------------------------

        if has_songs and (has_midi or has_vols):
            self.log_to_status("Ready. Enter a song code.")
            self.play_btn.setEnabled(True)
        elif has_songs:
            self.log_to_status("MEGIDX loaded. Now load MEGMID or MEGVOL files.")
        elif has_midi or has_vols:
            self.log_to_status("MEGMID/MEGVOL loaded. Now load MEGIDX.")
        else:
            self.log_to_status("Load MEGIDX and MEGMID/MEGVOL files to start.")

        if has_songs and not self.song_queue.is_empty():
            self.update_queue_ui()

    def on_open_song_menu(self):
        if not self.song_database:
            self.log_to_status("Song database empty. Load MEGIDX first.")
            return

        if self.search_active:
            self.toggle_search()

        # 1. Store as self.song_menu_dialog to prevent garbage collection
        # 2. Check if it already exists so we don't open multiple copies
        if hasattr(self, 'song_menu_dialog') and self.song_menu_dialog.isVisible():
            self.song_menu_dialog.raise_()
            self.song_menu_dialog.activateWindow()
            return

        # Use 'self' as parent instead of 'None' to keep it linked to the main window
        self.song_menu_dialog = SongMenuDialog(self.song_database, self.language_map,
                                               parent=self)
        self.song_menu_dialog.main_window = self
        self.song_menu_dialog.set_font(self.song_menu_font)

        # ⭐ Force dialog to keep its large size
        self.song_menu_dialog.setMinimumSize(1000, 650)
        self.song_menu_dialog.resize(1000, 650)

        if self.is_projector_mode:
            screens = QApplication.screens()
            primary_screen = screens[0] if screens else QApplication.primaryScreen()

            if primary_screen:
                geo = primary_screen.availableGeometry()
                dlg_w = self.song_menu_dialog.width()
                dlg_h = self.song_menu_dialog.height()

                x = geo.x() + (geo.width() - dlg_w) // 2
                y = geo.y() + (geo.height() - dlg_h) // 2
                self.song_menu_dialog.move(x, y)

                # CHANGE: Use NonModal instead of ApplicationModal
                self.song_menu_dialog.setWindowModality(Qt.NonModal)
                self.song_menu_dialog.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        else:
            # Ensure it is NonModal even in normal mode
            self.song_menu_dialog.setWindowModality(Qt.NonModal)

        # CHANGE: Use .show() instead of .exec_()
        self.song_menu_dialog.show()

    def on_add_midi(self):
        # LICENSE CHECK
        status, _ = LicenseManager.check_license_status()
        if status not in ['VALID', 'TRIAL']:
            QMessageBox.warning(self, "Limited Mode",
                                "Adding new songs is disabled in Limited Mode.\nPlease activate your license to unlock this feature.")
            return
        """
        Handler for F10: Add MIDI to Database
        Restores ability to create a new database if one doesn't exist.
        """
        folder_path = self.settings.get('idx_folder_path', '')
        if not folder_path or not os.path.isdir(folder_path):
            QMessageBox.critical(self, "Error",
                                 "IDX folder path not set or invalid.\nPlease set it in Settings (F9).")
            return

        idx_path = self._find_song_index_path(folder_path)
        idx_files = [idx_path] if idx_path else []
        mega = None

        if idx_path and self._refuse_if_encrypted_db(None, idx_path):
            return

        # --- RESTORED LOGIC: Create Database if missing ---
        if not idx_files:
            reply = QMessageBox.question(self, "No Database Found",
                                         "No .idx file found in the selected folder.\nDo you want to create a NEW database here?",
                                         QMessageBox.Yes | QMessageBox.No)
            if reply == QMessageBox.Yes:
                # Create Name
                new_name, ok = QInputDialog.getText(self, "New Database",
                                                    "Enter database name (e.g. Songlist):",
                                                    text="Songlist")
                if ok and new_name:
                    if not new_name.lower().endswith(".idx"):
                        new_name += ".idx"
                    idx_path = os.path.join(folder_path, new_name)

                    # Initialize Empty DB
                    mega = MegidxFile()
                    mega.initialize_defaults()
                    try:
                        # Save initial file
                        mega.save(idx_path)
                        self.log_to_status(f"Created new database: {new_name}")
                        # Important: Update idx_files list so logic proceeds
                        idx_files = [idx_path]
                    except Exception as e:
                        QMessageBox.critical(self, "Error",
                                             f"Failed to create database:\n{e}")
                        return
                else:
                    return  # User cancelled name input
            else:
                return  # User cancelled creation
        # --------------------------------------------------

        # Load the database (either existing or just created)
        if not mega:
            idx_path = idx_files[0]
            mega = MegidxFile()
            try:
                mega.load(idx_path)
            except Exception as e:
                QMessageBox.critical(self, "Error", f"Failed to load database:\n{e}")
                return

        if self._refuse_if_encrypted_db(mega, idx_path):
            return

        # 1. Open Add Song Dialog
        dialog = AddSongDialog(mega, self)
        if dialog.exec_() != QDialog.Accepted or not dialog.result: return

        data = dialog.result

        # 2. Check if user selected "Batch Import..." inside the dialog
        if data.get('mode') == 'batch' and 'items' not in data:
            # Open the actual Batch Import Dialog now
            batch_dialog = BatchImportDialog(mega, self)
            if batch_dialog.exec_() != QDialog.Accepted or not batch_dialog.result:
                return  # User cancelled batch import

            # Update 'data' with the result from BatchImportDialog
            data = batch_dialog.result

        # 3. Process the data
        self._process_import_logic(mega, idx_path, folder_path, data)

    def _process_import_logic(self, mega, idx_path, folder_path, data):
        # 1. Permission Check
        if not os.access(folder_path, os.W_OK):
            QMessageBox.critical(self, "Permission Error",
                                 f"Cannot write to folder:\n{folder_path}\n\nPlease run the app as Administrator or move your song folder to Documents.")
            return

        # 1. Gather all candidates
        all_mid_candidates = sorted(glob.glob(os.path.join(folder_path, "megmid*")) +
                                    glob.glob(os.path.join(folder_path, "songdata*")) +
                                    glob.glob(os.path.join(folder_path, "*.dat")))

        # 2. Prefer 'megmid' if present, otherwise fallback to whatever exists
        megmid_only = [f for f in all_mid_candidates if
                       "megmid" in os.path.basename(f).lower()]

        if megmid_only:
            mid_files = megmid_only
        else:
            # Remove duplicates and use whatever is there (e.g. songdata.dat)
            mid_files = sorted(list(set(all_mid_candidates)))

        vol_files = sorted(glob.glob(os.path.join(folder_path, "megvol*")))

        importer = MegDataImporter(mid_files, vol_files, folder_path)

        items_to_process = []
        # Normalize Input Data
        if data['mode'] == 'single':
            items_to_process.append({
                'code': data['code'], 'title': data['title'], 'singer': data['artist'],
                'midi_path': data['midi_path'], 'mp3_path': data.get('mp3_path'),
                'type': data['type']
            })
            lang_name = data['lang']
            style_name = data['style']
        else:  # Batch
            items_to_process = data['items']
            lang_name = data['lang']
            style_name = data['style']
            batch_type = data['type']
            for it in items_to_process: it['type'] = batch_type

        # Resolve IDs
        lang_obj = next(
            (l for l in mega.languages if l.name.lower() == lang_name.lower()), None)

        if lang_obj:
            # Language exists (e.g., English), use its ID
            lang_id = mega.languages.index(lang_obj)
        else:
            # Language does not exist (e.g., Bisaya), create it!
            new_lang = SongLanguage()  # This class comes from parsers.py
            new_lang.name = lang_name  # Set name (e.g., "Bisaya")

            # Append to database
            mega.languages.append(new_lang)

            # The ID is the index of the newly added item
            lang_id = len(mega.languages) - 1

            self.log_to_status(f"Created new Language category: {lang_name}")

        style_obj = next((s for s in mega.styles if s.name == style_name), None)
        style_id = style_obj.code if style_obj else 1
        enc = get_encoding_for_language(lang_name)

        # Setup Progress
        progress = QProgressDialog("Importing Songs...", "Cancel", 0,
                                   len(items_to_process), self)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)
        progress.show()

        QApplication.processEvents()

        success_count = 0

        try:
            for i, item in enumerate(items_to_process):
                progress.setValue(i)
                if progress.wasCanceled(): break

                try:
                    # 1. Import MIDI Data
                    if not os.path.exists(item['midi_path']):
                        print(f"Skipping {item['title']}: MIDI file not found.")
                        continue

                    midi_pos, midi_size, created_mid = importer.import_midi(
                        item['midi_path'])

                    if created_mid:
                        # Refresh list immediately if a new volume was created
                        mid_files = sorted(
                            glob.glob(os.path.join(folder_path, "megmid*")) + glob.glob(
                                os.path.join(folder_path, "songdata*")))
                        importer.megmid_files = mid_files

                    # 2. Import MP3 Data
                    mp3_pos, mp3_size, mp3_vol = 0, 0, 0
                    is_mp3 = (item['type'] == 'MP3')

                    if is_mp3 and item['mp3_path'] and os.path.exists(item['mp3_path']):
                        mp3_pos, mp3_size, created_vol, mp3_vol = importer.import_mp3(
                            item['mp3_path'])
                        if created_vol:
                            vol_files = sorted(
                                glob.glob(os.path.join(folder_path, "megvol*")))
                            importer.megvol_files = vol_files

                    # 3. Create Song Object
                    song = Song()
                    song.code = int(item['code'])
                    song.set_encoding_from_lang(lang_name)
                    song.name = item['title']
                    song.lang_id = lang_id
                    song.style = style_id

                    # File Pointers
                    song.midi_pos = midi_pos
                    song.midi_size = midi_size
                    if is_mp3:
                        song.lang_type = 2  # MP3
                        song.mp3_pos = mp3_pos
                        song.mp3_size = mp3_size
                        song.mp3_vol = mp3_vol
                    else:
                        song.lang_type = 1  # MIDI

                    # Singer Handling
                    artist = item['singer']
                    singer = next(
                        (s for s in mega.singers if s.name.lower() == artist.lower()),
                        None)
                    if not singer:
                        singer = SingerName()
                        singer.preferred_encoding = enc
                        singer.name = artist
                        mega.singers.append(singer)
                    song.singer_idx = mega.singers.index(singer)

                    # Add to DB
                    mega.songs.append(song)
                    success_count += 1

                except Exception as e:
                    print(f"Error importing {item.get('title')}: {e}")

            try:
                self._save_megidx_safely(mega, idx_path)
            except Exception as e:
                QMessageBox.critical(self, "Save Error",
                                     f"Failed to save database index:\n{e}")
                return

            # --- UPDATE newsong.lst ---
            # Single add → append new entries to existing list.
            # Batch import → replace the entire list with the new batch.
            is_batch = (data['mode'] == 'batch')
            self._save_newsong_lst(items_to_process, replace=is_batch)

            self.try_auto_load_idx_folder()
            QMessageBox.information(self, "Import Complete",
                                    f"Successfully registered {success_count} songs.")

        except Exception as global_e:
            QMessageBox.critical(self, "Critical Error",
                                 f"Import process failed:\n{global_e}")
        finally:
            progress.close()

    def _save_newsong_lst(self, items, replace=False):
        """
        Write imported songs to newsong.lst.

        replace=False (single add)  → read existing entries, prepend the new
                                       one(s), then write back.  Keeps the
                                       previously added songs intact.
        replace=True  (batch import) → overwrite the file with only the batch
                                        entries so the list reflects exactly
                                        what was just imported.

        Each line is written as:  CODE|TITLE|ARTIST
        """
        path = self._get_newsongs_path()
        try:
            new_lines = []
            for item in items:
                code = str(item.get('code', '')).zfill(6)
                title = str(item.get('title', item.get('name', 'Unknown')))
                artist = str(item.get('singer', item.get('artist', 'Unknown')))
                new_lines.append(f"{code}|{title}|{artist}\n")

            if replace:
                # Batch import: replace the whole file
                with open(path, 'w', encoding='utf-8') as f:
                    f.writelines(new_lines)
            else:
                # Single add: prepend to whatever is already there
                existing_lines = []
                if os.path.exists(path):
                    with open(path, 'r', encoding='utf-8', errors='ignore') as f:
                        existing_lines = f.readlines()
                with open(path, 'w', encoding='utf-8') as f:
                    f.writelines(new_lines + existing_lines)

            self.load_new_songs()
        except Exception as e:
            print(f"[newsong.lst] Failed to save: {e}")

    def on_edit_song(self, code_str):
        # LICENSE CHECK
        status, _ = LicenseManager.check_license_status()
        if status not in ['VALID', 'TRIAL']:
            QMessageBox.warning(self, "Limited Mode",
                                "Editing songs is disabled in Limited Mode.\nPlease activate your license to unlock this feature.")
            return
        # 1. Load Database
        folder_path = self.settings.get('idx_folder_path', '')
        idx_path = self._find_song_index_path(folder_path)
        if not idx_path:
            QMessageBox.warning(self, "Database Not Found",
                                "No song database file was found in the selected IDX folder.")
            return
        mega = MegidxFile()
        try:
            mega.load(idx_path)
        except Exception as e:
            QMessageBox.critical(self, "Load Error", f"Failed to load database:\n{e}")
            return

        if self._refuse_if_encrypted_db(mega, idx_path):
            return

        # 2. Find Song Index
        code = int(code_str)
        song_idx = next((i for i, s in enumerate(mega.songs) if s.code == code), -1)
        if song_idx == -1:
            QMessageBox.warning(self, "Song Not Found",
                                f"Song code {code_str} was not found in the active database.")
            return

        # 3. Show Dialog
        dlg = EditSongDialog(mega, song_idx, self)
        if dlg.exec_() == QDialog.Accepted and dlg.result:
            data = dlg.result
            song = mega.songs[song_idx]

            # Update Meta
            song.code = data['code']
            song.set_encoding_from_lang(data['lang'])  # Update encoding
            song.name = data['title']
            style_obj = next(
                (s for s in mega.styles if s.name.lower() == data['style'].lower()),
                None)
            if style_obj:
                song.style = style_obj.code

            # --- FIX START: Resolve Language (Create if new) ---
            lang_name = data['lang'].strip()
            # Try to find existing language (case-insensitive)
            lang_obj = next(
                (l for l in mega.languages if l.name.lower() == lang_name.lower()),
                None)

            if lang_obj:
                song.lang_id = mega.languages.index(lang_obj)
            else:
                # Language doesn't exist? Create it!
                new_lang = SongLanguage()
                new_lang.name = lang_name
                mega.languages.append(new_lang)
                song.lang_id = len(mega.languages) - 1
                self.log_to_status(f"Created new Language category: {lang_name}")
            # --- FIX END ---

            # Resolve Singer
            singer = next(
                (s for s in mega.singers if s.name.lower() == data['artist'].lower()),
                None)
            if not singer:
                singer = SingerName()
                singer.preferred_encoding = song.current_encoding
                singer.name = data['artist']
                mega.singers.append(singer)
            song.singer_idx = mega.singers.index(singer)

            # Update Files?
            if data['replace']:
                mid_files = sorted(glob.glob(os.path.join(folder_path, "megmid*")))
                vol_files = sorted(glob.glob(os.path.join(folder_path, "megvol*")))
                importer = MegDataImporter(mid_files, vol_files, folder_path)

                if data['midi_path']:
                    pos, size, _ = importer.import_midi(data['midi_path'])
                    song.midi_pos = pos
                    song.midi_size = size

                if data['mp3_path']:
                    pos, size, _, vol = importer.import_mp3(data['mp3_path'])
                    song.mp3_pos = pos
                    song.mp3_size = size
                    song.mp3_vol = vol
                    song.lang_type = 2  # Ensure marked as MP3

            try:
                self._save_megidx_safely(mega, idx_path)
                self.try_auto_load_idx_folder()
                QMessageBox.information(self, "Success", "Song updated.")
            except Exception as e:
                QMessageBox.critical(self, "Save Error",
                                     f"Failed to save song changes:\n{e}")

    def on_delete_song(self, code_str):
        # LICENSE CHECK
        status, _ = LicenseManager.check_license_status()
        if status not in ['VALID', 'TRIAL']:
            QMessageBox.warning(self, "Limited Mode",
                                "Deleting songs is disabled in Limited Mode.")
            return

        if QMessageBox.question(self, "Confirm",
                                f"Delete song {code_str}?") != QMessageBox.Yes:
            return

        folder_path = self.settings.get('idx_folder_path', '')
        idx_path = self._find_song_index_path(folder_path)
        if not idx_path:
            QMessageBox.warning(self, "Database Not Found",
                                "No song database file was found in the selected IDX folder.")
            return

        mega = MegidxFile()
        try:
            mega.load(idx_path)
        except Exception as e:
            QMessageBox.critical(self, "Load Error", f"Failed to load database:\n{e}")
            return

        if self._refuse_if_encrypted_db(mega, idx_path):
            return

        code = int(code_str)
        # Filter out the song
        initial_len = len(mega.songs)
        mega.songs = [s for s in mega.songs if s.code != code]

        if len(mega.songs) < initial_len:
            try:
                self._save_megidx_safely(mega, idx_path)
                self.try_auto_load_idx_folder()
                QMessageBox.information(self, "Success", "Song deleted.")
            except Exception as e:
                QMessageBox.critical(self, "Save Error", f"Failed to delete song:\n{e}")

    def find_song_by_code(self, code_str: str) -> Optional[Dict]:
        if not code_str: return None
        try:
            code_int = int(code_str)
        except ValueError:
            return None
        return next(
            (song for song in self.song_database if song.get("code") == code_int), None)

    # --- SEARCH OVERLAY INTEGRATION ---
