"""Background video, MTV BGV, and camera background mixin for KaraokeApp."""

import os
import random

from PyQt5.QtCore import QThread, QTimer, pyqtSignal
from PyQt5.QtGui import QImage

from megaoke.core.config import RESOLUTION_PRESETS, filter_adult_bg_folders
from megaoke.media.capabilities import video_available
from megaoke.media.video import create_video_worker

try:
    import cv2
    HAVE_CV2 = True
except ImportError:
    cv2 = None
    HAVE_CV2 = False


class CameraWorker(QThread):
    frame_ready = pyqtSignal(QImage)
    # Emitted once the device is confirmed open (or failed).
    # payload: (success: bool, actual_w: int, actual_h: int)
    opened = pyqtSignal(bool, int, int)

    # Resolution presets: label -> (width, height).  (0, 0) = native / don't set.
    RESOLUTIONS = {
        "Native":  (0,    0),
        "360p":    (640,  360),
        "480p":    (854,  480),
        "720p":    (1280, 720),
        "1080p":   (1920, 1080),
    }

    def __init__(self, device_index=0, cap_width=0, cap_height=0):
        super().__init__()
        self.device_index = device_index
        self.cap_width  = cap_width
        self.cap_height = cap_height
        self.active = False
        self._cap = None
        # Target inter-frame delay; ~30 fps is plenty for a background feed
        self._frame_delay_ms = 33

    def run(self):
        if not HAVE_CV2:
            print("[Camera] OpenCV (cv2) not available.  pip install opencv-python")
            self.opened.emit(False, 0, 0)
            return

        self.active = True
        try:
            # Use CAP_DSHOW on Windows for much faster open times
            backend = _cv2.CAP_DSHOW if hasattr(_cv2, 'CAP_DSHOW') else _cv2.CAP_ANY
            self._cap = _cv2.VideoCapture(self.device_index, backend)

            if not self._cap.isOpened():
                print(f"[Camera] Could not open device {self.device_index}")
                self.opened.emit(False, 0, 0)
                self.active = False
                return

            # Request resolution before the first read so the driver configures
            # the mode upfront — avoids a mid-stream format change stall.
            if self.cap_width > 0 and self.cap_height > 0:
                self._cap.set(_cv2.CAP_PROP_FRAME_WIDTH,  self.cap_width)
                self._cap.set(_cv2.CAP_PROP_FRAME_HEIGHT, self.cap_height)

            actual_w = int(self._cap.get(_cv2.CAP_PROP_FRAME_WIDTH))
            actual_h = int(self._cap.get(_cv2.CAP_PROP_FRAME_HEIGHT))
            self.opened.emit(True, actual_w, actual_h)

            while self.active:
                ret, frame = self._cap.read()
                if not ret:
                    self.msleep(30)
                    continue
                # BGR -> RGB for Qt
                rgb = _cv2.cvtColor(frame, _cv2.COLOR_BGR2RGB)
                h, w, ch = rgb.shape
                bytes_per_line = w * ch
                img = QImage(rgb.data, w, h, bytes_per_line, QImage.Format_RGB888).copy()
                self.frame_ready.emit(img)
                self.msleep(self._frame_delay_ms)

        except Exception as e:
            print(f"[Camera] Error: {e}")
            self.opened.emit(False, 0, 0)
        finally:
            if self._cap:
                self._cap.release()
                self._cap = None
            self.active = False

    def stop(self):
        """Signal the run loop to exit; release happens in the finally block."""
        self.active = False



class BackgroundMediaMixin:
    """Encapsulates background video playback, MTV BGV, camera feed, and folder scanning."""

    _BGV_VIDEO_EXTS = ('.mp4', '.mkv', '.avi', '.mov', '.mpg', '.divx',
                       '.vob', '.webm', '.plf', '.mpeg')

    def _build_mixed_video_pool(self):
        """
        Auto (Mixed) pool = individually-added clips + EVERY clip from EVERY
        configured folder (adult-filtered the same way as F7 cycling).
        Rebuilt each time Auto mode (re)starts so it can never be left holding
        the single-folder list that 'By Folders' mode / folder switching puts
        into painter.bg_video_paths.
        """
        pool = []
        seen = set()
        for p in (self.settings.get('background_videos', []) or []):
            if p and p not in seen and os.path.exists(p):
                seen.add(p)
                pool.append(p)
        folders = filter_adult_bg_folders(
            self.settings.get('background_video_folders', []) or [],
            self.settings)
        for folder in folders:
            for full in self._scan_media_files_recursive(folder, self._BGV_VIDEO_EXTS):
                if full not in seen:
                    seen.add(full)
                    pool.append(full)
        return pool

    def start_video_playback(self, force_restart: bool = False,
                             max_height: int = 0, show_overlay: bool = False):
        if getattr(self, '_closing', False):
            return
        if not force_restart and self.video_thread and self.video_thread.isRunning():
            if self.painter.bg_type in ("Background Video (Mixed)",
                                        "Background Video (By Folders)"):
                return

        if self.video_thread:
            try:
                self.video_thread.frame_ready.disconnect()
                self.video_thread.finished.disconnect()
            except:
                pass

            # Non-blocking teardown: this runs on (almost) every song start
            # because bg_video_continuous_play defaults to True. Blocking the
            # UI thread here (old .stop()/.wait(2000) + a synchronous
            # gc.collect()) was exactly what caused the stutter right at the
            # start of each song. The old worker cleans up libVLC itself on
            # its own thread and reaps itself via deleteLater() once done.
            self.video_thread.finished.connect(self.video_thread.deleteLater)
            self._retain_worker(self.video_thread)
            self.video_thread.request_stop()
            self.video_thread = None

        self.painter.bg_timer.stop()
        self.painter.current_video_frame = None

        if (self.painter.bg_type in ("Background Video (Mixed)",
                                     "Background Video (By Folders)")) and video_available():
            if self.painter.bg_type == "Background Video (By Folders)":
                folder_list = getattr(self.painter, 'bg_video_folders',
                                      []) or []
                if folder_list:
                    folder_idx = getattr(self.painter,
                                         'bg_video_current_folder_index',
                                         0) or 0
                    folder_idx = max(0, min(folder_idx, len(folder_list) - 1))
                    sel_folder = folder_list[folder_idx]
                    files = self._scan_media_files_recursive(
                        sel_folder,
                        ('.mp4', '.mkv', '.avi', '.mov', '.mpg', '.vob', '.webm', '.plf', '.mpeg'),
                    )
                    self.painter.bg_video_paths = files
                    self.painter.bg_video_current_folder_name = os.path.basename(
                        sel_folder) or sel_folder
                else:
                    self.painter.bg_video_paths = []
                    try:
                        if show_overlay: self.painter.trigger_overlay("BGV",
                                                                      "No videos",
                                                                      0, 0)
                    except:
                        pass
                    self.log_to_status(
                        "No videos found in configured video folder.")

            elif self.painter.bg_type == "Background Video (Mixed)":
                # AUTO: always draw from ALL folders (+ individual clips), never
                # from whichever single folder was last selected.
                self.painter.bg_video_paths = self._build_mixed_video_pool()
                self.painter.bg_video_current_folder_name = ''

            if self.painter.bg_video_paths:
                next_index = 0
                _n = len(self.painter.bg_video_paths)
                _cur = getattr(self.painter, 'bg_video_current_index', 0) or 0
                if self.painter.bg_video_random and _n > 0:
                    next_index = random.randint(0, _n - 1)
                    # avoid replaying the same clip back-to-back
                    if _n > 1 and next_index == _cur:
                        next_index = (next_index + 1 + random.randint(0, _n - 2)) % _n
                else:
                    next_index = _cur if 0 <= _cur < _n else 0
                path = self.painter.bg_video_paths[next_index]
                self.painter.bg_video_current_index = next_index
                log_bgv(f"BGV started: {os.path.basename(path)}")
                try:
                    if show_overlay:
                        folder_name = getattr(self.painter,
                                              'bg_video_current_folder_name',
                                              '') if self.painter.bg_type == "Background Video (By Folders)" else os.path.basename(
                            path) or path
                        self.painter.trigger_overlay("BGV", folder_name, 0, 0)
                except:
                    pass

                self._bg_video_max_height = max_height
                # Only use VLC's native loop (input-repeat) when there is exactly
                # 1 clip in the playlist. With multiple clips we always set loop=False
                # so VLC fires the 'finished' signal at the end of each clip and
                # on_bg_video_finished() can advance to the next one.
                _has_multiple = len(self.painter.bg_video_paths) > 1
                _vlc_loop = False if _has_multiple else bool(self.bg_video_loop)
                self.video_thread = create_video_worker(path, loop=_vlc_loop,
                                                max_height=max_height)
                self.video_thread.frame_ready.connect(self.on_video_frame_ready)
                self.video_thread.finished.connect(self.on_bg_video_finished)
                self.video_thread.hold_paused = getattr(self, '_voucher_bgv_hold', False)
                self.video_thread.start()
        else:
            if self.painter.bg_type in ("Background Video (Mixed)",
                                        "Background Video (By Folders)") and not video_available():
                try:
                    if show_overlay: self.painter.trigger_overlay("BGV",
                                                                  "No video decoder",
                                                                  0, 0)
                except:
                    pass
                self.log_to_status(
                    "Background video disabled: no video decoder available.")
            elif self.painter.bg_type == "Background Image" and self.painter.bg_slideshow \
                    and not getattr(self, '_voucher_bgv_hold', False):
                self.painter.bg_timer.start(
                    self.painter.bg_slideshow_interval_ms)

    def _pause_bg_video(self):
        """Freeze the idle-screen background video (used for Loading / Next Song)."""
        if self.video_thread:
            try:
                self.video_thread.set_paused(True)
            except Exception as e:
                print(f"[BGV] Pause error: {e}")

    def _set_voucher_bgv_hold(self, hold: bool):
        """Freeze / unfreeze the idle background (video AND image slideshow)
        for the whole time a voucher is being typed. Survives the video
        worker being restarted meanwhile (start_video_playback re-applies it)."""
        self._voucher_bgv_hold = bool(hold)
        t = self.video_thread
        if t is not None:
            try:
                t.set_paused(self._voucher_bgv_hold)
            except Exception as e:
                print(f"[BGV] voucher hold error: {e}")
        if hold:
            self.painter.bg_timer.stop()
        elif self.painter.bg_type == "Background Image" and self.painter.bg_slideshow:
            self.painter.bg_timer.start(self.painter.bg_slideshow_interval_ms)

    def _resume_bg_video(self):
        """Unfreeze the idle-screen background video after leaving Loading / Next Song."""
        if getattr(self, '_voucher_bgv_hold', False):
            return  # still typing a voucher — stay frozen
        if self.video_thread:
            try:
                self.video_thread.set_paused(False)
            except Exception as e:
                print(f"[BGV] Resume error: {e}")

    def stop_bg_video(self):
        """Helper to safely stop the background video thread."""
        if self.video_thread:
            try:
                self.video_thread.frame_ready.disconnect()
                self.video_thread.finished.disconnect()
            except:
                pass

            # Non-blocking teardown — see request_stop() docstring. This is
            # called at the start of every song (via _start_mtv_bgv /
            # _play_user_content), so a blocking wait here was a direct
            # source of the start-of-song stutter.
            self.video_thread.finished.connect(self.video_thread.deleteLater)
            self._retain_worker(self.video_thread)
            self.video_thread.request_stop()
            self.video_thread = None

        # Clear the last frame from painter so it doesn't freeze
        self.painter.current_video_frame = None

        # ------------------------------------------------------------------
        # MTV BGV — per-song synced background video
        # ------------------------------------------------------------------

    MTV_BGV_EXTENSIONS = ('.mp4', '.avi', '.mkv', '.mov', '.mpg', '.mpeg',
                          '.wmv',
                          '.webm', '.vob', '.flv', '.dat')

    def _find_mtv_bgv(self, code_str: str) -> str:
        idx_folder = self.settings.get('idx_folder_path', '') or IDX_DIR
        bgv_dir = os.path.join(idx_folder, "mtvbgv")
        if not os.path.isdir(bgv_dir):
            return ""
        # Try both zero-padded (e.g. 001234) and stripped (e.g. 1234) filenames.
        # str(code_str) when code_str is already "008527" would still be "008527",
        # so we must explicitly lstrip zeros for the unpadded variant.
        padded = str(code_str).zfill(6)
        stripped = str(int(code_str)) if str(code_str).isdigit() else str(
            code_str)
        names_to_try = [padded, stripped] if padded != stripped else [padded]
        for name in names_to_try:
            for ext in self.MTV_BGV_EXTENSIONS:
                candidate = os.path.join(bgv_dir, f"{name}{ext}")
                if os.path.exists(candidate):
                    return candidate
        return ""

    def _start_mtv_bgv(self, code_str: str) -> bool:
        path = self._find_mtv_bgv(code_str)
        if not path:
            return False

        # Stop any normal BGV that may be running.
        self.stop_bg_video()

        res_key = self.settings.get('video_resolution', '720p')
        max_height = RESOLUTION_PRESETS.get(res_key, 720)

        self.mtv_bgv_thread = create_video_worker(
            path,
            loop=False,
            max_height=max_height,
            mute=True,
        )
        # *** FIX: Use dedicated slot so frame_pending is reset on the correct thread ***
        self.mtv_bgv_thread.frame_ready.connect(self.on_mtv_bgv_frame_ready)
        self.mtv_bgv_thread.start()

        self.log_to_status(f"MTV BGV: {os.path.basename(path)}")
        return True

    def on_mtv_bgv_frame_ready(self, q_image):
        """Handles frames from the synced MTV background video (mtvbgv/)."""
        try:
            if q_image is None or q_image.isNull():
                if self.mtv_bgv_thread:
                    self.mtv_bgv_thread.frame_pending = False
                return
            img = q_image
            try:
                if img.format() != QImage.Format_ARGB32:
                    img = img.convertToFormat(QImage.Format_ARGB32)
            except:
                pass
            self.painter.on_video_frame_ready(img)
        except Exception as e:
            self.log_to_status(f"MTV BGV frame error: {e}")
        finally:
            # *** CRITICAL: reset frame_pending on the correct worker ***
            if self.mtv_bgv_thread:
                self.mtv_bgv_thread.frame_pending = False

    def stop_mtv_bgv(self):
        if self.mtv_bgv_thread:
            try:
                self.mtv_bgv_thread.frame_ready.disconnect()  # disconnects all slots
            except Exception:
                pass
            try:
                self.mtv_bgv_thread.finished.disconnect()
            except Exception:
                pass
            # Non-blocking teardown — this runs on EVERY song start (called
            # from on_stop()), so blocking here was a direct source of the
            # start-of-song stutter whenever the previous song had a synced
            # MTV BGV playing.
            self.mtv_bgv_thread.finished.connect(self.mtv_bgv_thread.deleteLater)
            self._retain_worker(self.mtv_bgv_thread)
            self.mtv_bgv_thread.request_stop()
            self.mtv_bgv_thread = None

    # ------------------------------------------------------------------
    # Camera background helpers
    # ------------------------------------------------------------------

    def start_camera_background(self):
        """Start the camera capture worker and wire its frames to the painter."""
        self.stop_camera_background(_restarting=True)
        if not HAVE_CV2:
            self.log_to_status(
                "Camera background requires OpenCV (pip install opencv-python).")
            self.painter.trigger_overlay("BGV", "Camera: cv2 not found", 0, 0)
            return
        device_idx = int(self.settings.get('camera_device_index', 0))
        res_label = self.settings.get('camera_resolution', 'Native')
        cap_w, cap_h = CameraWorker.RESOLUTIONS.get(res_label, (0, 0))
        self.camera_thread = CameraWorker(device_index=device_idx,
                                          cap_width=cap_w, cap_height=cap_h)
        # Store the resolution label so apply_settings can detect changes
        # without needing to stop/restart the worker unnecessarily.
        self.camera_thread._res_label = res_label
        self.camera_thread.frame_ready.connect(self._on_camera_frame_ready)
        self.camera_thread.opened.connect(self._on_camera_opened)
        self.camera_thread.start()
        self.painter.trigger_overlay("BGV", f"Camera {device_idx}…", 0, 0)

    def stop_camera_background(self, _restarting=False):
        """
        Safely stop the camera worker.
        _restarting=True  → called from start_camera_background() before it
                            creates a new worker; keep the last frame visible
                            during the brief gap so the display doesn't flash black.
        _restarting=False → genuine stop (user switched away from Camera BGV);
                            clear the stale frame so the painter falls back to
                            the configured background.
        """
        if self.camera_thread:
            try:
                self.camera_thread.frame_ready.disconnect()
            except Exception:
                pass
            try:
                self.camera_thread.opened.disconnect()
            except Exception:
                pass
            self.camera_thread.stop()
            self.camera_thread.wait(1500)  # let run() exit its loop
            self.camera_thread.deleteLater()
            self.camera_thread = None
        # Only wipe the cached frame on a genuine stop, not during a restart.
        # On restart start_camera_background() will supply fresh frames shortly.
        if not _restarting:
            self.painter.bg_camera_frame = None

    def _on_camera_frame_ready(self, q_image: QImage):
        """Receive a camera frame and push it to the painter."""
        try:
            if q_image and not q_image.isNull():
                self.painter.bg_camera_frame = QPixmap.fromImage(q_image)
                self.painter.update()
        except Exception as e:
            print(f"[Camera] Frame error: {e}")

    def _on_camera_opened(self, success: bool, actual_w: int, actual_h: int):
        """Called once the camera device is confirmed open (or failed)."""
        if success:
            self.log_to_status(f"Camera open: {actual_w}×{actual_h}")
        else:
            device_idx = int(self.settings.get('camera_device_index', 0))
            self.log_to_status(f"Camera {device_idx}: could not open device.")
            self.painter.trigger_overlay("BGV", "Camera: open failed", 0, 0)

    # ------------------------------------------------------------------
    # F7 background-mode cycling
    # ------------------------------------------------------------------

    def _build_bg_cycle_list(self):
        """
        Build the ordered list of background modes that F7 cycles through:
          Auto (Mixed) → <each folder name> → Camera → Solid Color → Background Image → (repeat)

        Camera / Solid Color / Background Image can each be individually
        excluded from this cycle via Settings > Display > Background >
        "BGV Toggle Exclusion (F7 only)" (settings keys: bgv_f7_include_camera,
        bgv_f7_include_solid_color, bgv_f7_include_image). Excluding a mode
        here only removes it from F7 cycling — it remains selectable from
        the "Background Type" dropdown in Settings.
        Returns list of (bg_type_string, optional_folder_index).
        """
        modes = [("Background Video (Mixed)", None)]
        # Safety filter: hide folders whose names indicate adult/explicit
        # content (sexy, adult, macho, porn, bold) unless the user has
        # explicitly enabled "Sexy Background Video" in Settings.
        # NOTE: this must match the same filtering applied to
        # self.painter.bg_video_folders (see apply_settings) so that the
        # folder indices line up between F7 cycling and folder switching.
        folders = self.settings.get('background_video_folders', []) or []
        folders = filter_adult_bg_folders(folders, self.settings)
        for i, folder in enumerate(folders):
            label = os.path.basename(folder) or folder
            modes.append(("Background Video (By Folders)", i, label))
        if HAVE_CV2 and self.settings.get('bgv_f7_include_camera', True):
            modes.append(("Camera", None))
        if self.settings.get('bgv_f7_include_solid_color', True):
            modes.append(("Solid Color", None))
        if self.settings.get('bgv_f7_include_image',
                             True) and self.settings.get('background_images'):
            modes.append(("Background Image", None))
        return modes

    def cycle_background_mode(self):
        """
        Called by F7 (when not in search mode).
        Steps through: Auto → Folder(s) → Camera → Solid Color → Image → Auto…
        """
        modes = self._build_bg_cycle_list()
        if not modes:
            return

        self._bg_cycle_index = (self._bg_cycle_index + 1) % len(modes)
        entry = modes[self._bg_cycle_index]
        new_type = entry[0]

        # --- tear down whichever background is currently active ---
        self.stop_bg_video()
        self.stop_camera_background()
        self.painter.bg_camera_frame = None
        self.painter.current_video_frame = None

        # --- apply new mode ---
        self.painter.bg_type = new_type
        self.settings['bg_type'] = new_type

        if new_type == "Background Video (Mixed)":
            self.painter.trigger_overlay("BGV", "AUTO", 0, 0)
            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            self.start_video_playback(force_restart=True, max_height=max_height)

        elif new_type == "Background Video (By Folders)":
            folder_idx = entry[1]
            folder_label = entry[2] if len(entry) > 2 else ""
            self.painter.bg_video_current_folder_index = folder_idx
            self.painter.trigger_overlay("BGV", folder_label, 0, 0)
            res_key = self.settings.get('video_resolution', '720p')
            max_height = RESOLUTION_PRESETS.get(res_key, 720)
            self.start_video_playback(force_restart=True, max_height=max_height)

        elif new_type == "Camera":
            self.painter.trigger_overlay("BGV", "Camera", 0, 0)
            self.start_camera_background()

        elif new_type == "Solid Color":
            self.painter.trigger_overlay("BGV", "Solid Color", 0, 0)

        elif new_type == "Background Image":
            self.painter.trigger_overlay("BGV", "Image", 0, 0)
            if self.painter.bg_slideshow:
                self.painter.bg_timer.start(
                    self.painter.bg_slideshow_interval_ms)

    def on_video_frame_ready(self, q_image):
        try:
            if q_image is None or q_image.isNull():
                if not self._video_frame_seen:
                    self.log_to_status("No video frames received (null image).")
                if self.video_thread: self.video_thread.frame_pending = False
                return

            img = q_image
            try:
                if img.format() != QImage.Format_ARGB32:
                    img = img.convertToFormat(QImage.Format_ARGB32)
            except:
                pass

            self.painter.on_video_frame_ready(img)
            if not self._video_frame_seen:
                self._video_frame_seen = True
                try:
                    self.log_to_status(
                        f"Video frame received: {img.width()}x{img.height()}")
                except:
                    pass

        except Exception as e:
            self.log_to_status(f"Video frame processing error: {e}")
        finally:
            if self.video_thread:
                self.video_thread.frame_pending = False

    def on_bg_video_finished(self):
        try:
            paths = getattr(self.painter, 'bg_video_paths', []) or []
            if not paths: return

            # If there is only 1 clip AND looping is on, VLC already handles
            # the repeat internally (input-repeat=65535) — nothing to do here.
            if len(paths) == 1 and bool(self.bg_video_loop):
                return

            if getattr(self.painter, 'bg_video_random', False) and len(
                    paths) > 0:
                next_index = random.randint(0, len(paths) - 1)
                _cur = getattr(self.painter, 'bg_video_current_index', 0)
                if len(paths) > 1 and next_index == _cur:
                    next_index = (next_index + 1 + random.randint(0, len(paths) - 2)) % len(paths)
            else:
                next_index = (getattr(self.painter, 'bg_video_current_index',
                                      0) + 1) % len(paths)

            self.painter.bg_video_current_index = next_index
            next_path = paths[next_index]
            max_h = getattr(self, '_bg_video_max_height', 0)

            if self.video_thread:
                try:
                    self.video_thread.frame_ready.disconnect()
                    self.video_thread.finished.disconnect()
                except:
                    pass
                self.video_thread.stop()
                self.video_thread.wait()
                self.video_thread.deleteLater()

            # Same logic: single clip -> let VLC loop natively; multiple -> advance manually
            _has_multiple = len(paths) > 1
            _vlc_loop = False if _has_multiple else bool(self.bg_video_loop)
            self.video_thread = create_video_worker(next_path, loop=_vlc_loop,
                                            max_height=max_h)
            self.video_thread.frame_ready.connect(self.on_video_frame_ready)
            self.video_thread.finished.connect(self.on_bg_video_finished)
            self.video_thread.start()
        except Exception as e:
            try:
                self.log_to_status(f"Error advancing BGV: {e}")
            except:
                pass

    @staticmethod
    def _scan_media_files_recursive(folder: str, extensions) -> list:
        """Recursively collect sorted media files matching ``extensions`` under ``folder``."""
        if not folder or not os.path.isdir(folder):
            return []
        exts = tuple(e.lower() for e in extensions)
        found = []
        try:
            for root, dirs, files in os.walk(folder):
                dirs.sort()
                for fname in sorted(files):
                    if os.path.splitext(fname)[1].lower() in exts:
                        found.append(os.path.join(root, fname))
        except OSError:
            pass
        return found

    def _get_videos_in_folder(self, folder_path: str):
        return self._scan_media_files_recursive(
            folder_path,
            ('.mp4', '.mkv', '.avi', '.mov', '.mpg', '.divx', '.vob', '.webm', '.plf', '.mpeg'),
        )

    def switch_video_folder(self):
        folder_list = getattr(self.painter, 'bg_video_folders', []) or []
        if not folder_list:
            self.log_to_status("No video folders configured.")
            return
        idx = getattr(self.painter, 'bg_video_current_folder_index', 0) or 0
        idx = (idx + 1) % len(folder_list)
        self.painter.bg_video_current_folder_index = idx
        # Explicitly leave Auto (Mixed) — otherwise Auto would keep playing this
        # one folder's clips instead of the whole library.
        self.painter.bg_type = "Background Video (By Folders)"
        self.settings['bg_type'] = "Background Video (By Folders)"
        sel_folder = folder_list[idx]
        videos = self._get_videos_in_folder(sel_folder)
        self.painter.bg_video_paths = videos
        self.painter.bg_video_current_folder_name = os.path.basename(
            sel_folder) or sel_folder
        log_bgv(
            f"BGV folder switched to: {self.painter.bg_video_current_folder_name} ({len(videos)} videos)")
        try:
            folder_name = self.painter.bg_video_current_folder_name
            self.painter.trigger_overlay("BGV", folder_name, 0, 0)
        except:
            pass
        res_key = self.settings.get('video_resolution', '720p')
        max_height = RESOLUTION_PRESETS.get(res_key, 720)
        self.start_video_playback(force_restart=True, max_height=max_height,
                                  show_overlay=False)

