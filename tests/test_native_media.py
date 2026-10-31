import os
import tempfile
import unittest
import wave
import sys
import subprocess
import functools


def native_process(test):
    @functools.wraps(test)
    def run(self):
        if os.environ.get('MEGAOKE_NATIVE_TEST_CHILD') == '1':
            return test(self)
        environment = dict(os.environ, MEGAOKE_NATIVE_TEST_CHILD='1')
        result = subprocess.run(
            [sys.executable, '-X', 'faulthandler', '-m', 'unittest',
             f'tests.test_native_media.TestNativeMedia.{test.__name__}'],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=environment, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode,0,result.stdout + result.stderr)
    return run
from unittest.mock import patch
from PyQt5.QtWidgets import QApplication
from PyQt5.QtTest import QTest
from PyQt5.QtMultimedia import QMediaPlayer
from megaoke.media.qt_media import QtAudioPlayer, QtVideoWorker
from megaoke.media.ports import AudioSource, VideoSource
from megaoke.core.session_cache import create_session_cache


class TestNativeMedia(unittest.TestCase):
    def test_native_audio_capability_is_reported_without_vlc(self):
        from megaoke.media.capabilities import audio_available, video_has_audio
        from PyQt5.QtMultimedia import QMultimedia
        with patch('megaoke.media.capabilities.vlc_usable', return_value=False), patch(
                'PyQt5.QtMultimedia.QMediaPlayer.hasSupport', return_value=QMultimedia.ProbablySupported):
            self.assertTrue(audio_available())
            self.assertTrue(video_has_audio())

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        override = patch.dict(os.environ, {'MEGAOKE_CACHE_ROOT': ''})
        override.start()
        self.addCleanup(override.stop)

    def test_native_backends_implement_contracts(self):
        for implementation, contract in ((QtAudioPlayer, AudioSource), (QtVideoWorker, VideoSource)):
            self.assertEqual([name for name in dir(contract) if not name.startswith('_')
                              and not hasattr(implementation, name)], [])

    @native_process
    def test_no_vlc_factory_uses_native_audio_and_sounding_video(self):
        from megaoke.media.audio import MP3Player
        from megaoke.media.video import create_video_worker
        with patch('megaoke.media.capabilities.vlc_usable', return_value=False), patch('megaoke.media.capabilities.video_backend', return_value='opencv'):
            audio = MP3Player()
            video = create_video_worker('example.mp4', mute=False)
        self.assertIsInstance(audio, QtAudioPlayer)
        self.assertIsInstance(video, QtVideoWorker)
        audio.release()
        video.release()
        QTest.qWait(200)

    @native_process
    def test_native_audio_really_loads_and_plays_without_vlc(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'silence.wav')
            with wave.open(path, 'wb') as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(8000)
                wav.writeframes(b'\0\0' * 4000)
            audio = QtAudioPlayer()
            audio.setVolume(0)
            audio.load(path)
            audio.play()
            for _ in range(100):
                QTest.qWait(20)
                if audio.duration() > 0 or audio.mediaStatus() == QMediaPlayer.InvalidMedia:
                    break
            try:
                self.assertGreater(audio.duration(), 0, audio.player.errorString())
                self.assertNotEqual(audio.mediaStatus(), QMediaPlayer.InvalidMedia)
            finally:
                audio.stop()
                audio.release()
                QTest.qWait(200)

    def test_cache_uses_documents_not_working_directory(self):
        with tempfile.TemporaryDirectory() as home:
            with patch('megaoke.core.session_cache.QStandardPaths.writableLocation', return_value=os.path.join(home, 'Documents')):
                path = create_session_cache()
            self.assertEqual(os.path.dirname(path), os.path.join(home, 'Documents', 'MegaOke', 'cache'))
            self.assertTrue(os.path.isdir(path))

    @native_process
    def test_native_video_decodes_frames_without_vlc(self):
        import cv2
        import numpy as np
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'clip.avi')
            writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*'MJPG'), 20, (96, 64))
            self.assertTrue(writer.isOpened())
            for index in range(20):
                frame = np.zeros((64, 96, 3), dtype=np.uint8)
                frame[:, :, 1] = index * 10
                writer.write(frame)
            writer.release()
            worker = QtVideoWorker(path, loop=False, mute=False)
            frames, failures, finished = [], [], []
            worker.frame_ready.connect(frames.append)
            worker.failed.connect(failures.append)
            worker.finished.connect(lambda: finished.append(True))
            worker.set_volume(0)
            worker.start()
            try:
                for _ in range(200):
                    QTest.qWait(20)
                    if finished:
                        break
                self.assertFalse(failures)
                self.assertGreater(len(frames), 0, 'Native player produced no video frames')
                self.assertEqual(frames[0].width(), 96)
                self.assertEqual(finished, [True])
            finally:
                worker.release()
                QTest.qWait(200)

    def test_cli_cache_reset_also_uses_documents_cache(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from megaoke.services.cli_args import _do_clear_cache
        app = SimpleNamespace(session_temp_dir=None, log_to_status=Mock())
        with tempfile.TemporaryDirectory() as home:
            with patch('megaoke.core.session_cache.QStandardPaths.writableLocation', return_value=os.path.join(home, 'Documents')):
                _do_clear_cache(app)
            self.assertEqual(os.path.dirname(app.session_temp_dir), os.path.join(home, 'Documents', 'MegaOke', 'cache'))
