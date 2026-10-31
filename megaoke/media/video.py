"""Video frame sources: VLC -> QImage frames, with an OpenCV fallback.

Kept in megaoke.media so the VLC binding stays inside one package; the rest of
the app only asks ``create_video_worker()`` for a worker and receives whatever
backend is actually usable on the machine (see megaoke.media.capabilities).
"""
import ctypes
import time

from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtGui import QImage

from megaoke.core.config import HAVE_VLC

try:
    import vlc
except ImportError:  # environment without python-vlc
    vlc = None


def create_video_worker(video_path, loop=True, max_height=0, mute=True,
                        audio_channel=1, volume=100):
    """Return the best available video worker.

    VLC when libvlc can really start (it can also play the video's audio), else
    OpenCV, which decodes the same files without any external install but is
    silent. Both implement the same interface, so callers do not care.
    """
    from megaoke.media import capabilities

    if capabilities.video_backend() == "vlc":
        return VideoWorker(video_path, loop=loop, max_height=max_height,
                           mute=mute, audio_channel=audio_channel,
                           volume=volume)

    from megaoke.media.video_cv import CvVideoWorker

    if not mute:
        from megaoke.media.qt_media import QtVideoWorker
        return QtVideoWorker(video_path, loop=loop, max_height=max_height,
                             mute=mute, audio_channel=audio_channel, volume=volume)
    return CvVideoWorker(video_path, loop=loop, max_height=max_height,
                         mute=mute, audio_channel=audio_channel,
                         volume=volume)


class VideoWorker(QThread):
    frame_ready = pyqtSignal(QImage)

    def __init__(self, video_path, loop=True, max_height=0, mute=True, audio_channel=1, volume=100):
        super().__init__()
        self.video_path = video_path
        self.loop = loop
        self.max_height = max_height
        self.active = True
        self.mute = mute
        self.audio_channel = audio_channel
        self.current_volume = max(0, min(100, volume))

        self.vlc_instance = None
        self.player = None
        self.buffer = None
        self.buffer_ptr = None
        self._cb_lock = None
        self._cb_unlock = None
        self._cb_display = None
        self.frame_pending = False
        # Set from the main thread (voucher entry). Applied inside the run
        # loop so it still takes effect if the VLC player isn't up yet.
        self.hold_paused = False

    def _cleanup_vlc(self):
        self.active = False
        if self.player:
            try: self.player.video_set_callbacks(None, None, None, None)
            except: pass
            try:
                self.player.stop()
                self.player.release()
            except: pass
            self.player = None
        if self.vlc_instance:
            try: self.vlc_instance.release()
            except: pass
            self.vlc_instance = None
        self.buffer = None
        self.buffer_ptr = None

    def run(self):
        if not HAVE_VLC or vlc is None:
            print("[Video] VLC backend unavailable; no frames produced.")
            return
        self.setPriority(QThread.NormalPriority)

        try:
            # 1. Setup VLC
            args = [
                "--no-video-title-show", "--quiet", "--no-stats", "--no-osd",
                "--avcodec-hw=any", "--no-keyboard-events", "--no-mouse-events",
                "--no-snapshot-preview", "--screen-fps=60", "--swscale-mode=3",
            ]
            if self.mute: args.append("--no-audio")

            self.vlc_instance = vlc.Instance(args)
            self.player = self.vlc_instance.media_player_new()

            # 2. Load Media
            media = self.vlc_instance.media_new(self.video_path)
            if self.loop: media.add_option("input-repeat=65535")
            self.player.set_media(media)
            media.parse()

            # 3. Calculate Dimensions
            w, h = 0, 0
            try:
                tracks = media.tracks_get()
                if tracks:
                    for t in tracks:
                        if t.type == vlc.TrackType.video:
                            w, h = t.video.width, t.video.height
                            break
            except Exception: pass
            if w <= 0 or h <= 0: w, h = 1920, 1080

            if self.max_height > 0 and h > self.max_height:
                aspect_ratio = w / float(h)
                h = self.max_height
                w = int(h * aspect_ratio)
            w, h = w - (w % 2), h - (h % 2)

            # 4. Allocate Buffer
            pitch = w * 4
            self.buffer = ctypes.create_string_buffer(pitch * h)
            self.buffer_ptr = ctypes.cast(self.buffer, ctypes.c_void_p)

            # 5. Callbacks
            @vlc.CallbackDecorators.VideoLockCb
            def _lock_cb(opaque, planes): planes[0] = self.buffer_ptr

            @vlc.CallbackDecorators.VideoUnlockCb
            def _unlock_cb(opaque, picture, planes): pass

            @vlc.CallbackDecorators.VideoDisplayCb
            def _display_cb(opaque, picture):
                if self.frame_pending or not self.active: return
                try:
                    img = QImage(self.buffer, w, h, pitch, QImage.Format_RGB32)
                    self.frame_pending = True
                    self.frame_ready.emit(img.copy())
                except: self.frame_pending = False

            self._cb_lock = _lock_cb
            self._cb_unlock = _unlock_cb
            self._cb_display = _display_cb

            self.player.video_set_callbacks(self._cb_lock, self._cb_unlock, self._cb_display, None)
            self.player.video_set_format("RV32", w, h, pitch)

            if not self.mute:
                self.player.audio_set_mute(False)
                self.player.audio_set_volume(self.current_volume)

            # 1. Start Playback FIRST
            self.player.play()

            if not self.mute:
                # Wait briefly for audio output to initialize (50ms is usually
                time.sleep(0)
                self._apply_audio_channel()

                # Double check / Retry after a short moment to be sure
                time.sleep(0)
                self._apply_audio_channel()

            # 6. Event Loop
            _hold_applied = False
            while self.active:
                if not self.player: break
                if self.hold_paused != _hold_applied:
                    try:
                        self.player.set_pause(1 if self.hold_paused else 0)
                        _hold_applied = self.hold_paused
                    except Exception:
                        pass
                state = self.player.get_state()
                if state == vlc.State.Error: break
                if not self.loop and state == vlc.State.Ended: break
                time.sleep(0.01)

        except Exception as e:
            print(f"BGV Error: {e}")
        finally:
            self._cleanup_vlc()

    def set_channel(self, val):
        """Called from Main Thread to change audio channel dynamically."""
        self.audio_channel = val
        # Tumawag ng apply agad para sa live switching
        self._apply_audio_channel()

    def set_paused(self, paused: bool) -> None:
        """Freeze/unfreeze playback (the run loop also honours hold_paused)."""
        self.hold_paused = bool(paused)
        if self.player:
            try:
                self.player.set_pause(1 if paused else 0)
            except Exception:
                pass

    def seek_relative_ms(self, delta_ms: int) -> None:
        """Skip forward/back in the current clip."""
        if not self.player:
            return
        try:
            self.player.set_time(max(0, self.player.get_time() + int(delta_ms)))
        except Exception:
            pass

    def set_volume(self, vol):
        """Called from Main Thread to change MTV audio volume dynamically."""
        self.current_volume = max(0, min(100, vol))
        if self.player:
            try:
                self.player.audio_set_mute(False)
                self.player.audio_set_volume(self.current_volume)
            except Exception as e:
                print(f"[VideoWorker] set_volume error: {e}")

    def _apply_audio_channel(self):
        """Robust method to apply VLC audio channel."""
        if not self.player: return

        try:
            # Constants for VLC Audio Channel
            # 1=Stereo, 2=ReverseStereo (Mixed), 3=Left, 4=Right

            # Tantryahin natin ang multiple methods dahil nag-iiba ito dep

            # Method 1: Standard Object-Oriented call (Pinaka-common)
            if hasattr(self.player, 'audio_output_set_channel'):
                self.player.audio_output_set_channel(self.audio_channel)

            # Method 2: Direct LibVLC call (Fallback)
            elif hasattr(vlc, 'libvlc_audio_output_set_channel'):
                vlc.libvlc_audio_output_set_channel(self.player, self.audio_channel)

            # Method 3: Fallback sa lumang 'audio_set_channel'
            elif hasattr(self.player, 'audio_set_channel'):
                self.player.audio_set_channel(self.audio_channel)

        except Exception as e:
            print(f"Error setting MTV audio channel to {self.audio_channel}: {e}")

    def stop(self):
        self.active = False
        if self.player:
            try: self.player.video_set_callbacks(None, None, None, None)
            except: pass
        self.quit()
        self.wait()

    def request_stop(self):
        """
        Non-blocking stop: just flags the worker loop to exit on its own.
        Do NOT call _cleanup_vlc() or .wait() here — that must stay inside
        run()'s own 'finally' block, executed on the worker thread itself.
        Calling stop()/.wait()/_cleanup_vlc() from the UI thread was blocking
        it for the time it takes libVLC to tear down (player.stop()/release()),
        which caused a visible stutter right when a new song started (every
        song start tears down the previous BGV thread). Callers should
        connect thread.finished -> thread.deleteLater() instead of waiting.
        """
        self.active = False
        if self.player:
            try: self.player.video_set_callbacks(None, None, None, None)
            except: pass

