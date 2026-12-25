"""F1 — the in-app keyboard shortcut guide.

Content is generated from the live bindings, so a rebind made in Settings shows
up here immediately (no duplicated table to fall out of date).
"""
from html import escape

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout, QWidget, QTabWidget, QLabel,
)

from megaoke.core.config import get_default_ui_font_family
from megaoke.ui.panel_theme import PLAYBACK_PANEL_HEIGHT

# Things the operator cannot rebind. Keep this list honest: every entry is a key
# handled directly in KaraokeApp.keyPressEvent or the setup screen.
FIXED_SHORTCUTS = [
    ("F1", "Show this guide"),
    ("Esc", "Settings — or cancel the search, voucher entry or setup screen"),
    ("Space", "Play / pause"),
    ("Ctrl+F", "Song search"),
    ("Enter", "Play or reserve the typed song code"),
    ("0–9", "Type a song code"),
    ("F3", "Multiplex: stereo / left / right / mixed"),
    ("F7 or Ctrl+B", "Next background video / background mode"),
    ("F9", "Settings (same as Esc)"),
    ("Ctrl+F9", "Soundfont / BASS audio settings"),
    ("Ctrl+Alt+F9", "Force Settings while the coin-mode voucher screen is up"),
    ("Ctrl+Alt+D", "Diagnostics (library status, logs, crash report)"),
    ("Ctrl+F2", "Coin mode / Free mode"),
    ("Ctrl+F4", "Mini progress bar on / off"),
    ("Ctrl+R", "Replay the current song"),
    ("Ctrl+O", "Ranking screen"),
    ("Ctrl+P", "Projector mode"),
    ("Ctrl+S", "Setup screen (Esc closes it)"),
    ("Ctrl+V", "Enter a voucher code (coin mode)"),
    ("Ctrl+T", "Next voucher ticket"),
    ("Ctrl+I", "Smart Link (phone remote)"),
    ("F10", "Add / import songs"),
    ("F11", "Fullscreen"),
    ("F12", "Legacy song list"),
    ("← / →", "Move the queue selection"),
]

STYLE = """
<style>
  body { color: #f0f4fc; font-family: 'Segoe UI', Arial; font-size: 21px; line-height: 1.4; }
  h2 { color: #82e7e3; font-size: 28px; margin: 18px 0 10px 0; }
  p.hint { color: #c5d2e4; margin: 0 0 12px 0; }
  table { border-collapse: collapse; width: 100%; }
  td { padding: 5px 10px; border-bottom: 1px solid #26262e; vertical-align: top; }
  td.k { color: #7fd1ff; font-family: Consolas, monospace; white-space: nowrap; width: 175px; }
  td.l { color: #e6e6e6; }
</style>
"""


def build_guide_html(actions, bindings) -> str:
    """HTML for the guide. ``bindings`` maps action id -> QKeySequence."""
    rows = []
    for action in actions:
        sequence = bindings.get(action["id"])
        text = sequence.toString() if sequence is not None and not sequence.isEmpty() \
            else action.get("default", "")
        rows.append(f"<tr><td class='k'>{escape(str(text))}</td>"
                    f"<td class='l'>{escape(action.get('label', ''))}</td></tr>")

    fixed = "".join(
        f"<tr><td class='k'>{escape(key)}</td><td class='l'>{escape(label)}</td></tr>"
        for key, label in FIXED_SHORTCUTS
    )

    return f"""{STYLE}
<h2>Everyday keys</h2>
<p class="hint">These come from your saved bindings — change them in
Settings → Key Shortcuts.</p>
<table>{''.join(rows)}</table>
<h2>Fixed keys</h2>
<table>{fixed}</table>
<p class="hint">In coin mode with no credits the function keys are locked;
Ctrl+Alt+F9 (or F9 + password) still reaches Settings.</p>
"""


class ShortcutGuideDialog(QDialog):
    """Dark, scrollable shortcut reference."""

    def __init__(self, actions, bindings, parent: QWidget = None):
        super().__init__(parent)
        self.setWindowTitle("MegaOke — Keyboard Shortcuts & Getting started")
        self.resize(820, 650)
        if parent is not None:
            compact = bool(getattr(getattr(parent, 'painter', None), 'show_lyrics', False))
            target_w = min(820, max(320, parent.width() - 40))
            if compact:
                target_h = min(650, max(200, int(parent.height() * PLAYBACK_PANEL_HEIGHT) - 36))
            else:
                target_h = min(650, max(260, parent.height() - 60))
            self.resize(target_w, target_h)
            origin = parent.mapToGlobal(parent.rect().topLeft())
            x = origin.x() + max(0, (parent.width() - target_w) // 2)
            y = origin.y() + (int(parent.height() * 0.06) if compact else max(20, (parent.height() - target_h) // 2))
            self.move(x, y)
        ui_font = get_default_ui_font_family()
        self.setStyleSheet(f"""
            QDialog {{ background: #101b2d; color: #f0f4fc; }}
            QLabel {{ color: #f0f4fc; font: bold 28px '{ui_font}'; }}
            QTabWidget::pane {{ border: 1px solid #426478; }}
            QTabBar::tab {{ background: #1a3045; color: #f0f4fc; padding: 10px 22px; font: 19px '{ui_font}'; }}
            QTabBar::tab:selected {{ background: #285169; }}
            QPushButton {{ background: #254154; color: white; padding: 9px 24px; font: 18px '{ui_font}'; }}
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.addWidget(QLabel('Welcome to MegaOke', self))
        self.tabs = QTabWidget(self)
        tab_bar = self.tabs.tabBar()
        tab_bar.setFont(QFont(ui_font, 14))
        tab_bar.setUsesScrollButtons(False)
        tab_bar.setElideMode(Qt.ElideNone)
        tab_bar.setExpanding(False)
        self.learn_browser = QTextBrowser(self)
        self.learn_browser.setHtml(STYLE + """
            <h2>Find your next song</h2>
            <p>Click Search, press Enter with no song code, or use Ctrl+F.
            Type a title, artist, or song number. Letters and spaces work normally here.</p>
            <h2>Play, pause, and skip</h2>
            <p>Tap Space to pause or play, or press N to play the next queued song.
            Open Up next (Tab) to see upcoming titles, use Play / Pause,
            or click Play next (N) / Skip (N) to move to the next song.</p>
            <p>On the keyboard, hold Space for 3 seconds to skip one song.
            A countdown appears and Search closes. Release early to cancel;
            release fully before skipping again.</p>
            <h2>Settings and closing windows</h2>
            <p>Click the gear or press Esc for Setup. In a window, Esc closes
            or cancels it. Click Search, Settings, or Up next to switch directly.</p>
            <p>Press F1 anytime to open this guide again.</p>
        """)
        self.tabs.addTab(self.learn_browser, 'Getting started')

        self.browser = QTextBrowser(self)
        self.browser.setOpenExternalLinks(False)
        for browser in (self.browser, self.learn_browser):
            browser.setStyleSheet(
                "QTextBrowser { background: #101b2d; color: #f0f4fc; "
                "border: none; padding: 12px; selection-background-color: #285169; }")
        self.browser.setHtml(build_guide_html(actions, bindings))
        self.tabs.addTab(self.browser, 'All shortcuts')
        layout.addWidget(self.tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, Qt.Horizontal, self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @classmethod
    def show_guide(cls, parent, actions, bindings) -> "ShortcutGuideDialog":
        dialog = cls(actions, bindings, parent)
        dialog.setModal(False)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog
