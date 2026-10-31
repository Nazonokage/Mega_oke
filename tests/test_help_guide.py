"""F1 shortcut guide: content and window.

The guide is generated from the live bindings, so a rebind in Settings must show
up here (that is the only reason this content is code and not a static file).
"""
import unittest

from PyQt5.QtGui import QKeySequence
from PyQt5.QtWidgets import QApplication

from megaoke.ui.help_dialog import (
    FIXED_SHORTCUTS,
    ShortcutGuideDialog,
    build_guide_html,
)

ACTIONS = [
    {"id": "key_open_menu", "label": "Open Song Search", "default": "Ctrl+F"},
    {"id": "key_mute", "label": "Mute / Unmute Audio Volume", "default": "M"},
]


class TestGuideHtml(unittest.TestCase):
    def test_reflects_live_bindings(self):
        html = build_guide_html(ACTIONS, {"key_open_menu": QKeySequence("Ctrl+Shift+S")})
        self.assertIn("Ctrl+Shift+S", html)
        self.assertIn("Open Song Search", html)

    def test_falls_back_to_the_default(self):
        html = build_guide_html(ACTIONS, {})
        self.assertIn("Ctrl+F", html)
        self.assertIn("Mute / Unmute Audio Volume", html)

    def test_documents_help_settings_and_play_pause(self):
        html = build_guide_html([], {})
        self.assertIn("Show this guide", html)
        self.assertIn("Settings", html)
        self.assertIn("Space", html)
        self.assertIn("Esc", html)

    def test_escapes_user_labels(self):
        html = build_guide_html([{"id": "x", "label": "<b>bold</b>", "default": "X"}], {})
        self.assertNotIn("<b>bold</b>", html)
        self.assertIn("&lt;b&gt;", html)

    def test_fixed_table_has_no_duplicate_keys(self):
        keys = [key for key, _label in FIXED_SHORTCUTS]
        self.assertEqual(len(keys), len(set(keys)), "a key is documented twice")


class TestGuideDialog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_constructs_and_has_content(self):
        dialog = ShortcutGuideDialog(ACTIONS, {}, None)
        self.assertIn("Keyboard Shortcuts", dialog.windowTitle())
        self.assertTrue(dialog.browser.toPlainText().strip())


class TestDefaultBindings(unittest.TestCase):
    def test_search_is_ctrl_f_and_mute_is_m(self):
        from megaoke.app import KaraokeApp

        defaults = {item["id"]: item["default"] for item in KaraokeApp.KEY_BINDING_ACTIONS}
        self.assertEqual(defaults["key_open_menu"], "Ctrl+F")
        self.assertEqual(defaults["key_mute"], "M")

    def test_f1_is_not_bound_to_search(self):
        """F1 is the guide now; search moved to Ctrl+F."""
        from megaoke.app import KaraokeApp

        defaults = {item["id"]: item["default"] for item in KaraokeApp.KEY_BINDING_ACTIONS}
        self.assertNotIn("F1", defaults.values())


if __name__ == "__main__":
    unittest.main()
