"""F1 — the in-app keyboard shortcut guide.

Content is generated from the live bindings, so a rebind made in Settings shows
up here immediately (no duplicated table to fall out of date).
"""
from html import escape

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog, QDialogButtonBox, QTextBrowser, QVBoxLayout, QWidget,
)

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
  body { color: #e6e6e6; font-family: 'Segoe UI', Arial; font-size: 12px; }
  h2 { color: #ffd700; font-size: 15px; margin: 14px 0 6px 0; }
  p.hint { color: #9aa0a6; margin: 0 0 8px 0; }
  table { border-collapse: collapse; width: 100%; }
  td { padding: 3px 8px; border-bottom: 1px solid #26262e; vertical-align: top; }
  td.k { color: #7fd1ff; font-family: Consolas, monospace; white-space: nowrap; width: 150px; }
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
        self.setWindowTitle("Keyboard Shortcuts")
        self.resize(640, 720)
        self.setStyleSheet("QDialog { background: #121218; }")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)

        self.browser = QTextBrowser(self)
        self.browser.setOpenExternalLinks(False)
        self.browser.setStyleSheet(
            "QTextBrowser { background: #121218; border: 1px solid #2a2a36; "
            "border-radius: 6px; padding: 4px; }")
        self.browser.setHtml(build_guide_html(actions, bindings))
        layout.addWidget(self.browser, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.Close, Qt.Horizontal, self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @classmethod
    def show_guide(cls, parent, actions, bindings) -> "ShortcutGuideDialog":
        dialog = cls(actions, bindings, parent)
        dialog.setModal(True)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        return dialog
