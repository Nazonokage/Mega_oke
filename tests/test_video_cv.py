"""Video playback without VLC: the OpenCV fallback must really decode frames.

This is the path a machine without a working VLC uses, so it is tested by
generating a small clip, decoding it through the worker and checking the frames
that come out.
"""
import os
import tempfile
import unittest

from PyQt5.QtWidgets import QApplication

from megaoke.media import capabilities
from megaoke.media.video_cv import CvVideoWorker

_app = None


def qapp():
    global _app
    _app = QApplication.instance() or QApplication([])
    return _app


def make_video(path, frames=12, width=96, height=64, fps=60):
    """Write a tiny mp4; returns False when this build has no mp4v encoder."""
    import cv2
    import numpy as np

    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height))
    if not writer.isOpened():
        return False
    for index in range(frames):
        image = np.zeros((height, width, 3), dtype="uint8")
        image[:, :, 1] = (index * 20) % 256
        writer.write(image)
    writer.release()
    return os.path.getsize(path) > 0


class TestOpenCvVideo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qapp()

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self._tmp.name, "clip.mp4")
        if not make_video(self.path):
            self.skipTest("this OpenCV build cannot write mp4v")

    def tearDown(self):
        try:
            self._tmp.cleanup()
        except OSError:
            pass  # the decoder may still hold the file on Windows

    def _decode(self, **kwargs):
        frames = []
        worker = CvVideoWorker(self.path, **kwargs)
        worker.frame_ready.connect(frames.append)
        worker.start()
        self.assertTrue(worker.wait(8000), "decoder thread did not finish")
        qapp().processEvents()
        return frames

    def test_emits_frames(self):
        frames = self._decode(loop=False)
        self.assertGreater(len(frames), 0, "no frames decoded")
        self.assertFalse(frames[0].isNull())

    def test_respects_max_height(self):
        frames = self._decode(loop=False, max_height=32)
        self.assertGreater(len(frames), 0)
        self.assertEqual(frames[0].height(), 32)
        self.assertLessEqual(frames[0].width(), 96)

    def test_looping_keeps_going_until_stopped(self):
        import threading

        frames = []
        worker = CvVideoWorker(self.path, loop=True)
        worker.frame_ready.connect(frames.append)
        worker.start()
        # A plain thread, not a QTimer: wait() blocks the main thread, so a Qt
        # timer would never fire (that is how this test used to hang).
        threading.Timer(0.4, worker.request_stop).start()
        self.assertTrue(worker.wait(8000), "looping decoder did not stop")
        qapp().processEvents()
        self.assertGreater(len(frames), 12, "looping should replay frames")

    def test_missing_file_reports_failure(self):
        messages = []
        worker = CvVideoWorker(os.path.join(self._tmp.name, "nope.mp4"), loop=False)
        worker.failed.connect(messages.append)
        worker.start()
        self.assertTrue(worker.wait(5000))
        qapp().processEvents()
        self.assertTrue(messages, "a missing file must report a failure")


    def test_pausing_stops_frames_and_resuming_continues(self):
        import threading
        import time

        frames = []
        worker = CvVideoWorker(self.path, loop=True)
        worker.frame_ready.connect(frames.append)
        worker.start()

        worker.set_paused(True)
        time.sleep(0.2)
        while frames:
            frames.pop()                     # drop in-flight frames
        paused_before = len(frames)
        threading.Timer(0.4, lambda: worker.set_paused(False)).start()
        threading.Timer(0.9, worker.request_stop).start()
        self.assertTrue(worker.wait(8000))
        qapp().processEvents()
        self.assertEqual(paused_before, 0)
        self.assertGreater(len(frames), 0, "resume should produce frames again")


class TestAutoEnableVideo(unittest.TestCase):
    """A configured folder list should not sit on the inert Solid Color default."""

    def test_switches_solid_color_when_folders_exist(self):
        self.assertTrue(capabilities.should_auto_enable_video(
            "Solid Color", [r"E:\videos"], False, True))

    def test_does_not_switch_twice(self):
        self.assertFalse(capabilities.should_auto_enable_video(
            "Solid Color", [r"E:\videos"], True, True))

    def test_respects_an_explicit_video_choice(self):
        self.assertFalse(capabilities.should_auto_enable_video(
            "Background Video (Mixed)", [r"E:\videos"], False, True))

    def test_does_nothing_without_folders_or_decoder(self):
        self.assertFalse(capabilities.should_auto_enable_video("Solid Color", [], False, True))
        self.assertFalse(capabilities.should_auto_enable_video(
            "Solid Color", [r"E:\videos"], False, False))


class TestBackgroundTypeHint(unittest.TestCase):
    """'The MV won't load' was really 'Background Type is Solid Color'."""

    def test_no_hint_without_folders(self):
        self.assertEqual(capabilities.bgv_hint("Solid Color", []), "")

    def test_no_hint_when_video_mode_is_active(self):
        folders = [r"E:\videos"]
        for bg_type in capabilities.VIDEO_BG_TYPES:
            self.assertEqual(capabilities.bgv_hint(bg_type, folders), "")

    def test_no_hint_in_camera_mode(self):
        self.assertEqual(capabilities.bgv_hint("Camera", [r"E:\videos"]), "")

    def test_hint_explains_where_to_change_it(self):
        hint = capabilities.bgv_hint("Solid Color", [r"E:\videos"])
        self.assertIn("Settings (F9)", hint)
        self.assertIn("Background Video", hint)


class TestBackendSelection(unittest.TestCase):
    def test_video_available_with_opencv_only(self):
        original = capabilities.video_backend
        capabilities.video_backend = lambda: "opencv"
        try:
            self.assertTrue(capabilities.video_available())
        finally:
            capabilities.video_backend = original

    def test_video_unavailable_with_no_backend(self):
        original = capabilities.video_backend
        capabilities.video_backend = lambda: "none"
        try:
            self.assertFalse(capabilities.video_available())
        finally:
            capabilities.video_backend = original

    def test_factory_returns_the_opencv_worker_when_vlc_is_not_usable(self):
        from megaoke.media import video

        original = capabilities.video_backend
        capabilities.video_backend = lambda: "opencv"
        try:
            worker = video.create_video_worker("whatever.mp4", mute=True)
            self.assertEqual(type(worker).__name__, "CvVideoWorker")
        finally:
            capabilities.video_backend = original


if __name__ == "__main__":
    unittest.main()
