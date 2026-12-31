"""Tests for overlay auto-dismiss/fade, transition cleanup, click-outside,
crash-safe queue persistence, duplicate queue dialog, and HUD swap-fade."""
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QEvent, QPoint, QRect, Qt
from PyQt5.QtGui import QKeyEvent, QMouseEvent
from PyQt5.QtWidgets import QApplication, QDialog, QPushButton, QWidget

from megaoke.karaoke.queue import QueueManager, load_queue_safe, save_queue_atomic
from megaoke.ui.dialogs import DuplicateQueueDialog, SettingsDialog
from megaoke.ui.help_dialog import ShortcutGuideDialog
from megaoke.ui.overlay_manager import DEFAULT_AUTO_DISMISS_SEC, SecondaryWindowManager
from megaoke.ui.painter import VanbascoPainter


def _ensure_app():
    return QApplication.instance() or QApplication([])


class TestCrashSafeQueuePersistence(unittest.TestCase):
    def test_atomic_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "queue.json")
            qm = QueueManager()
            e1 = qm.add("5338")
            e2 = qm.add("12045")
            qm.add_priority("99")

            ok = save_queue_atomic(qm, path=path, current_song_code="1001")
            self.assertTrue(ok)
            self.assertTrue(os.path.isfile(path))
            # No leftover temp files
            self.assertEqual(os.listdir(tmp), ["queue.json"])

            qm2 = QueueManager()
            current = load_queue_safe(qm2, path=path)
            self.assertEqual(current, "1001")
            self.assertEqual(qm2.codes(), ["99", "5338", "12045"])
            e_new = qm2.add("777")
            self.assertGreater(e_new.slot_id, max(e1.slot_id, e2.slot_id))

    def test_corrupt_and_missing_files_fallback_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing = os.path.join(tmp, "missing.json")
            qm = QueueManager()
            self.assertEqual(load_queue_safe(qm, path=missing), "")
            self.assertTrue(qm.is_empty())

            corrupt = os.path.join(tmp, "corrupt.json")
            with open(corrupt, "w", encoding="utf-8") as f:
                f.write("{not valid json")
            self.assertEqual(load_queue_safe(qm, path=corrupt), "")
            self.assertTrue(qm.is_empty())

            malformed = os.path.join(tmp, "malformed.json")
            with open(malformed, "w", encoding="utf-8") as f:
                f.write('{"entries": ["bad", {"code": ""}, {"code": "42", "slot_id": "x"}]}')
            load_queue_safe(qm, path=malformed)
            self.assertEqual(qm.codes(), ["42"])


class TestOverlayManagerAndDialogs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_app()

    def test_default_10s_and_transition_dismiss(self):
        main = QWidget()
        main.resize(800, 600)
        mgr = SecondaryWindowManager(main)
        self.assertEqual(mgr.auto_dismiss_seconds(), DEFAULT_AUTO_DISMISS_SEC)
        self.assertEqual(mgr.auto_dismiss_seconds(), 10)

        state = {"queue": True, "search": True, "setup": True}
        mgr.register(
            "queue",
            is_open=lambda: state["queue"],
            close_fn=lambda: state.__setitem__("queue", False),
        )
        mgr.register(
            "search",
            is_open=lambda: state["search"],
            close_fn=lambda: state.__setitem__("search", False),
        )
        mgr.register(
            "setup",
            is_open=lambda: state["setup"],
            close_fn=lambda: state.__setitem__("setup", False),
        )

        mgr.notify_opened("queue", animated=False)
        mgr.notify_opened("search", animated=False)
        mgr.notify_opened("setup", animated=False)
        mgr.dismiss_all_on_transition()

        self.assertFalse(any(state.values()))
        mgr.shutdown()

    def test_click_outside_dismisses_non_modal_overlay(self):
        main = QWidget()
        main.resize(800, 600)
        mgr = SecondaryWindowManager(main)
        mgr.install()

        state = {"search": True}
        mgr.register(
            "search",
            is_open=lambda: state["search"],
            close_fn=lambda: state.__setitem__("search", False),
            rect_fn=lambda: QRect(100, 100, 300, 200),
            click_outside_dismiss=True,
        )
        mgr.notify_opened("search", animated=False)

        # Simulate click outside (10, 10)
        ev = QMouseEvent(
            QEvent.MouseButtonPress,
            QPoint(10, 10),
            QPoint(10, 10),
            Qt.LeftButton,
            Qt.LeftButton,
            Qt.NoModifier,
        )
        mgr.eventFilter(main, ev)
        # Animated dismiss starts; verify fading_out is active and force non-animated close check
        self.assertTrue(mgr._entries["search"].fading_out)
        mgr.dismiss("search", animated=False)
        self.assertFalse(state["search"])
        mgr.shutdown()

    def test_keypress_resets_idle_timer_on_painted_overlay(self):
        main = QWidget()
        main.resize(800, 600)
        mgr = SecondaryWindowManager(main, auto_dismiss_sec=10)
        mgr.register(
            "search",
            is_open=lambda: True,
            close_fn=lambda: None,
            rect_fn=lambda: QRect(100, 100, 300, 200),
        )
        mgr.notify_opened("search", animated=False)
        timer = mgr._entries["search"].idle_timer
        timer.stop()
        self.assertFalse(timer.isActive())

        key_ev = QKeyEvent(QEvent.KeyPress, Qt.Key_A, Qt.NoModifier, "a")
        mgr.eventFilter(main, key_ev)
        self.assertTrue(timer.isActive())
        mgr.shutdown()

    def test_duplicate_dialog_and_non_modal_help(self):
        parent = QWidget()
        dlg = DuplicateQueueDialog("A Tale of Two Cities - Singer", code_str="005338", position_text="Position #1", parent=parent)
        buttons = [b.text() for b in dlg.findChildren(QPushButton)]
        self.assertIn("Reserve anyway", buttons)
        self.assertIn("Cancel", buttons)
        dlg.close()

        help_dlg = ShortcutGuideDialog.show_guide(parent, [], {})
        self.assertFalse(help_dlg.isModal())
        help_dlg.close()

        # During playback (show_lyrics=True), F1 stays above the bottom lyrics area
        parent.resize(1280, 720)
        parent.painter = type("P", (), {"show_lyrics": True})()
        help_playing = ShortcutGuideDialog.show_guide(parent, [], {})
        self.assertLessEqual(help_playing.geometry().bottom(), int(720 * 0.62))
        help_playing.close()


class TestPainterHudSwapFade(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_app()

    def test_queue_swap_preview_and_empty_reset(self):
        painter = VanbascoPainter()
        self.assertEqual(painter._queue_chip_preview("5338", "A TALE OF LOVE"), "A TALE")
        self.assertEqual(painter._queue_chip_preview("5338", ""), "005338")

        painter.set_queue(["5338", "12"], total_count=2, titles=["A TALE OF LOVE", "HELLO"])
        self.assertTrue(painter._queue_swap_hold_timer.isActive())

        painter.set_queue([], total_count=0, titles=[])
        self.assertFalse(painter._queue_swap_hold_timer.isActive())
        self.assertFalse(painter._queue_swap_show_title)
        self.assertEqual(painter._queue_swap_alpha, 1.0)

        painter.set_info_status("My Song - Artist", "Next - Artist")
        self.assertEqual(painter.info_text_playing, "My Song - Artist")
        self.assertEqual(painter._playing_info_displayed, "My Song - Artist")


class TestSettingsCascadingAndVolumes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _ensure_app()

    def test_cascading_disable_and_volume_settings(self):
        dlg = SettingsDialog(current_settings={
            "score_mode": "OFF (scoring off)",
            "score_volume": 65,
            "startup_sound_enabled": False,
            "intro_volume": 40,
            "romanization_enabled": False,
            "interlude_hiding_enabled": False,
            "idle_glow_enabled": False,
        })
        self.assertFalse(dlg.score_diff_combo.isEnabled())
        self.assertFalse(dlg.show_ranking_check.isEnabled())
        self.assertFalse(dlg.score_volume_spin.isEnabled())
        self.assertFalse(dlg._scoring_custom_content.isEnabled())
        self.assertFalse(dlg.intro_volume_spin.isEnabled())
        self.assertFalse(dlg.roman_size_spin.isEnabled())
        self.assertFalse(dlg.roman_pos_combo.isEnabled())
        self.assertFalse(dlg.lyric_lookahead_spin.isEnabled())
        self.assertFalse(dlg.idle_glow_color_btn.isEnabled())

        # Re-enable scoring and startup sound
        dlg.score_mode_combo.setCurrentIndex(1)
        dlg.startup_sound_check.setChecked(True)
        self.assertTrue(dlg.score_volume_spin.isEnabled())
        self.assertTrue(dlg.intro_volume_spin.isEnabled())

        out = dlg.get_settings()
        self.assertEqual(out["score_volume"], 65)
        self.assertEqual(out["intro_volume"], 40)
        dlg.close()

    def test_recursive_bg_media_scan_includes_child_folders(self):
        from megaoke.app import KaraokeApp

        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, "nested", "deeper")
            os.makedirs(sub)
            top_vid = os.path.join(tmp, "top.mp4")
            child_vid = os.path.join(sub, "child.mkv")
            ignored = os.path.join(sub, "notes.txt")
            for p in (top_vid, child_vid, ignored):
                with open(p, "wb") as f:
                    f.write(b"x")

            found = KaraokeApp._scan_media_files_recursive(tmp, (".mp4", ".mkv"))
            self.assertEqual(found, [top_vid, child_vid])


if __name__ == "__main__":
    unittest.main()
