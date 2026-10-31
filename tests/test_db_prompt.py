"""The first-run 'where is the database?' dialog.

Constructed headless (Qt offscreen) so a change to it cannot break startup
without a test noticing.
"""
import unittest

from PyQt5.QtWidgets import QApplication, QWidget

from megaoke.ui.database_prompt import (
    ACTION_BROWSE,
    ACTION_IMPORT,
    ACTION_SKIP,
    DatabasePromptDialog,
    open_non_modal,
)

_app = None


def qapp():
    global _app
    _app = QApplication.instance() or QApplication([])
    return _app


class TestDatabasePromptDialog(unittest.TestCase):
    def setUp(self):
        qapp()

    def test_default_action_is_skip(self):
        dialog = DatabasePromptDialog()
        self.assertEqual(dialog.action, ACTION_SKIP)

    def test_shows_current_folder(self):
        dialog = DatabasePromptDialog(r"E:\karaoke_data\xts deluxe")
        self.assertIn("xts deluxe", dialog.path_label.text())

    def test_shows_placeholder_without_folder(self):
        dialog = DatabasePromptDialog("")
        self.assertIn("(no folder selected yet)", dialog.path_label.text())

    def test_mentions_expected_file_names(self):
        dialog = DatabasePromptDialog()
        labels = " ".join(
            widget.text() for widget in dialog.findChildren(type(dialog.path_label))
            if hasattr(widget, "text")
        )
        self.assertIn("megidx.idx", labels)
        self.assertIn("megmid", labels)

    def test_browse_sets_action(self):
        dialog = DatabasePromptDialog()
        dialog.btn_browse.click()
        self.assertEqual(dialog.action, ACTION_BROWSE)
        self.assertEqual(dialog.result(), dialog.Accepted)

    def test_import_sets_action(self):
        dialog = DatabasePromptDialog()
        dialog.btn_import.click()
        self.assertEqual(dialog.action, ACTION_IMPORT)

    def test_skip_sets_action(self):
        dialog = DatabasePromptDialog()
        dialog.btn_skip.click()
        self.assertEqual(dialog.action, ACTION_SKIP)

    def test_set_current_folder_updates_label(self):
        dialog = DatabasePromptDialog()
        dialog.set_current_folder(r"D:\songs")
        self.assertIn(r"D:\songs", dialog.path_label.text())

    def test_missing_folder_is_flagged(self):
        dialog = DatabasePromptDialog(r"C:\definitely\not\here")
        self.assertIn("folder not found", dialog.path_label.text())

    def test_reason_is_shown(self):
        dialog = DatabasePromptDialog("", None, "No song folder has been chosen yet.")
        texts = " ".join(w.text() for w in dialog.findChildren(type(dialog.path_label))
                         if hasattr(w, "text"))
        self.assertIn("No song folder has been chosen yet.", texts)


class TestNonModalOpen(unittest.TestCase):
    """The first-run prompt must never block startup (regression: it did)."""

    def setUp(self):
        qapp()
        self.parent = QWidget()
        self.received = []

    def tearDown(self):
        self.parent.deleteLater()

    def test_returns_immediately_and_is_not_modal(self):
        dialog = open_non_modal(self.parent, "", self.received.append)
        self.assertFalse(dialog.isModal())
        self.assertTrue(dialog.isVisible())
        dialog.reject()

    def test_action_is_delivered_to_callback(self):
        dialog = open_non_modal(self.parent, "", self.received.append)
        dialog.btn_browse.click()
        self.assertEqual(self.received, [ACTION_BROWSE])

    def test_closing_the_window_reports_skip(self):
        dialog = open_non_modal(self.parent, "", self.received.append)
        dialog.reject()
        self.assertEqual(self.received, [ACTION_SKIP])


if __name__ == "__main__":
    unittest.main()
