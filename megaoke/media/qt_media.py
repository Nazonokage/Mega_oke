"""Native Qt audio/video playback; no external VLC installation required."""
import os
from PyQt5.QtCore import QObject, QUrl, Qt, QTimer, QCoreApplication, pyqtSignal
from PyQt5.QtGui import QImage
from PyQt5.QtMultimedia import (QMediaPlayer, QMediaContent, QAbstractVideoSurface,
                               QAbstractVideoBuffer, QVideoFrame)


class QtAudioPlayer(QObject):
    def __init__(self):
        super().__init__(QCoreApplication.instance())
        self.player = QMediaPlayer(self)
        self.current_volume = 100
        self.playback_rate = 1.0
        self.channel_mode = 'STEREO'

    @property
    def media_player(self):
        return self

    def load(self, path):
        self.stop()
        self.player.setMedia(QMediaContent(QUrl.fromLocalFile(os.path.abspath(path))))

    def play(self):
        self.player.play()

    def pause(self):
        self.player.pause()

    def stop(self):
        if not getattr(self, '_release_requested', False):
            self.player.stop()

    def release(self):
        if getattr(self, '_release_requested', False):
            return
        self._release_requested = True
        self.release_pending = True
        self.player.destroyed.connect(self._released)
        self.player.blockSignals(True)
        self.player.stop()
        self.player.deleteLater()

    def _released(self):
        self.release_pending = False
        self.deleteLater()

    def setVolume(self, volume):
        self.current_volume = max(0, min(100, int(volume)))
        self.player.setVolume(self.current_volume)

    def set_channel_mode(self, mode):
        # Qt5's standard player API has no left/right channel routing control.
        self.channel_mode = mode
        if mode not in ('STEREO', 'MIXED'):
            import warnings
            warnings.warn('Left/right vocal routing is unavailable in Qt; using stereo.', RuntimeWarning)

    def set_rate(self, rate):
        self.playback_rate = float(rate)
        self.player.setPlaybackRate(self.playback_rate)

    def set_transpose(self, semitones):
        # Same interface as the existing backend, which does not pitch-shift MP3.
        pass

    def get_interpolated_ms(self):
        return float(self.player.position())

    def mediaStatus(self):
        return self.player.mediaStatus()

    def is_playing(self):
        return self.player.state() == QMediaPlayer.PlayingState

    def is_finished(self):
        return self.player.mediaStatus() in (QMediaPlayer.EndOfMedia, QMediaPlayer.InvalidMedia)

    def duration(self):
        return self.player.duration()

    def position(self):
        return self.player.position()

    def set_position(self, position):
        self.player.setPosition(max(0, int(position)))


class _FrameSurface(QAbstractVideoSurface):
    frame_ready = pyqtSignal(QImage)

    def supportedPixelFormats(self, handleType=QAbstractVideoBuffer.NoHandle):
        if handleType != QAbstractVideoBuffer.NoHandle:
            return []
        return [QVideoFrame.Format_RGB32, QVideoFrame.Format_ARGB32,
                QVideoFrame.Format_RGB24, QVideoFrame.Format_RGB565]

    def present(self, frame):
        frame = QVideoFrame(frame)
        if not frame.map(QAbstractVideoBuffer.ReadOnly):
            return False
        try:
            fmt = QVideoFrame.imageFormatFromPixelFormat(frame.pixelFormat())
            if fmt == QImage.Format_Invalid:
                return False
            bits = frame.bits()
            bits.setsize(frame.mappedBytes())
            image = QImage(bits, frame.width(), frame.height(), frame.bytesPerLine(), fmt).copy()
            if self.surfaceFormat().scanLineDirection() == self.surfaceFormat().BottomToTop:
                image = image.mirrored(False, True)
            self.frame_ready.emit(image)
            return True
        finally:
            frame.unmap()


class QtVideoWorker(QObject):
    """GUI-owned native player with the existing video-worker lifecycle API.

    Qt owns decoder threads; no Python QThread or second audio clock is needed.
    """
    frame_ready = pyqtSignal(QImage)
    finished = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, video_path, loop=True, max_height=0, mute=True, audio_channel=1, volume=100):
        super().__init__()
        self.video_path, self.loop, self.max_height = video_path, loop, max_height
        self.active = False
        self.hold_paused = False
        self.frame_pending = False
        self.player = QMediaPlayer(self)
        self.surface = _FrameSurface(self)
        self.surface.frame_ready.connect(self._frame)
        self.player.setVideoOutput(self.surface)
        self.player.setMuted(mute)
        self.set_volume(volume)
        self.set_channel(audio_channel)
        self.player.mediaStatusChanged.connect(self._status)
        self.player.error.connect(self._error)

    def _frame(self, image):
        if not self.active:
            return
        if self.max_height and image.height() > self.max_height:
            image = image.scaledToHeight(self.max_height, Qt.SmoothTransformation)
        self.frame_ready.emit(image)

    def _status(self, status):
        if not self.active:
            return
        if status == QMediaPlayer.EndOfMedia:
            if self.loop:
                self.player.setPosition(0)
                self.player.play()
            else:
                QTimer.singleShot(0, self.request_stop)

    def _error(self, _error):
        if self.active:
            self.failed.emit(self.player.errorString())
            QTimer.singleShot(0, self.request_stop)

    def start(self):
        if self.active:
            return
        self.active = True
        self.player.setMedia(QMediaContent(QUrl.fromLocalFile(os.path.abspath(self.video_path))))
        self.player.play()
        if self.hold_paused:
            self.player.pause()

    def request_stop(self):
        if getattr(self, '_native_stopped', False):
            return
        self._native_stopped = True
        running, self.active = self.active, False
        self.player.stop()
        if running:
            self.finished.emit()

    def release(self):
        if getattr(self, '_release_requested', False):
            return
        self._release_requested = True
        self.release_pending = True
        self.player.destroyed.connect(self._released)
        self.request_stop()
        self.player.blockSignals(True)
        self.player.deleteLater()

    def _released(self):
        self.release_pending = False

    def stop(self):
        self.request_stop()

    def requestInterruption(self):
        self.request_stop()

    def quit(self):
        self.request_stop()

    def isRunning(self):
        return self.active

    def wait(self, timeout=None):
        return not self.active

    def set_volume(self, volume):
        self.player.setVolume(max(0, min(100, int(volume))))

    def set_channel(self, channel):
        if channel in (3, 4):
            import warnings
            warnings.warn('Left/right vocal routing is unavailable in Qt; using stereo.', RuntimeWarning)

    def set_paused(self, paused):
        self.hold_paused = bool(paused)
        if self.active:
            self.player.pause() if paused else self.player.play()

    def seek_relative_ms(self, delta):
        self.player.setPosition(max(0, self.player.position() + int(delta)))
