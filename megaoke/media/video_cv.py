"""Video frame source backed by OpenCV — no VLC required.

Implements the same contract as the VLC ``VideoWorker`` in ``video.py``: it runs
in a QThread, emits ``QImage`` frames, supports looping, downscaling and a
non-blocking stop. Background videos are muted anyway, and OpenCV has no audio
output, so audio is simply not reproduced here; the factory in ``video.py``
prefers the VLC backend whenever libvlc is actually usable.
"""
import time

from PyQt5.QtCore import QThread, pyqtSignal
from PyQt5.QtGui import QImage

try:
    import cv2
except ImportError:  # pragma: no cover - video backend simply unavailable
    cv2 = None


class CvVideoWorker(QThread):
    """Decode a video file with OpenCV and emit frames as QImage."""

    frame_ready = pyqtSignal(QImage)
    failed = pyqtSignal(str)

    def __init__(self, video_path, loop=True, max_height=0, mute=True,
                 audio_channel=1, volume=100):
        super().__init__()
        self.video_path = video_path
        self.loop = loop
        self.max_height = max_height
        self.mute = mute                  # accepted for interface parity
        self.audio_channel = audio_channel
        self.current_volume = max(0, min(100, volume))
        self.active = True
        self.hold_paused = False
        self.frame_pending = False
        self._seek_request = None          # (mode, value) applied on the decode thread

    # -- interface parity with the VLC worker --------------------------------
    def set_channel(self, val):
        self.audio_channel = val

    def set_volume(self, vol):
        self.current_volume = max(0, min(100, vol))

    def set_paused(self, paused: bool) -> None:
        """Freeze/unfreeze decoding; safe from the UI thread."""
        self.hold_paused = bool(paused)

    def seek_relative_ms(self, delta_ms: int) -> None:
        """Skip forward/back. Applied on the decode thread, not here."""
        self._seek_request = ("relative", int(delta_ms))

    def request_stop(self):
        """Non-blocking stop - safe from the UI thread."""
        self.active = False

    def stop(self):
        self.active = False
        self.wait()

    # -- decoding ------------------------------------------------------------
    def _scaled(self, frame):
        height = frame.shape[0]
        if self.max_height and height > self.max_height:
            scale = self.max_height / float(height)
            width = int(frame.shape[1] * scale)
            frame = cv2.resize(frame, (max(2, width), max(2, self.max_height)),
                               interpolation=cv2.INTER_AREA)
        return frame

    def run(self):
        if cv2 is None:
            self.failed.emit("OpenCV (cv2) is not installed")
            return

        capture = cv2.VideoCapture(self.video_path)
        if not capture.isOpened():
            capture.release()
            self.failed.emit(f"cannot open video: {self.video_path}")
            print(f"[Video] OpenCV cannot open {self.video_path}")
            return

        fps = capture.get(cv2.CAP_PROP_FPS) or 25.0
        if not (1.0 <= fps <= 240.0):
            fps = 25.0
        interval = 1.0 / fps
        next_at = time.perf_counter()

        try:
            while self.active:
                seek = self._seek_request
                if seek is not None:
                    self._seek_request = None
                    try:
                        mode, value = seek
                        position = capture.get(cv2.CAP_PROP_POS_MSEC)
                        target = position + value if mode == "relative" else value
                        capture.set(cv2.CAP_PROP_POS_MSEC, max(0.0, target))
                        next_at = time.perf_counter()
                    except Exception as exc:
                        print(f"[Video] seek failed: {exc}")

                if self.hold_paused:
                    self.msleep(30)
                    next_at = time.perf_counter()
                    continue

                ok, frame = capture.read()
                if not ok:
                    if self.loop:
                        capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        next_at = time.perf_counter()
                        continue
                    break

                frame = self._scaled(frame)
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                height, width = rgb.shape[:2]
                image = QImage(rgb.data, width, height, rgb.strides[0],
                               QImage.Format_RGB888).copy()
                self.frame_ready.emit(image)

                # Pace to the file's frame rate instead of spinning as fast as
                # the decoder allows (that used to pin a CPU core).
                next_at += interval
                delay = next_at - time.perf_counter()
                if delay > 0:
                    self.msleep(int(delay * 1000))
                else:
                    next_at = time.perf_counter()
        except Exception as exc:  # never kill the app from a worker thread
            self.failed.emit(f"{type(exc).__name__}: {exc}")
            print(f"[Video] OpenCV decode error: {exc}")
        finally:
            capture.release()
