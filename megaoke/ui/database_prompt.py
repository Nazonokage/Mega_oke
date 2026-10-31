"""First-run prompt shown when the app cannot find a song database.

Kept deliberately plain (no painter, no theming): it is the one dialog a new
operator sees before anything else works, so it should read like a setup step,
not like part of the karaoke UI.
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget,
)

import os

ACTION_BROWSE = "browse"
ACTION_IMPORT = "import"
ACTION_SKIP = "skip"


class DatabasePromptDialog(QDialog):
    """Ask where the song database is, or offer to import one."""

    def __init__(self, current_folder: str = "", parent: QWidget = None, reason: str = ""):
        super().__init__(parent)
        self.action = ACTION_SKIP
        self.setWindowTitle("Find your song database")
        self.setMinimumWidth(560)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 16)
        layout.setSpacing(12)

        title = QLabel("No song database is set up yet")
        title.setStyleSheet("font-size: 16px; font-weight: bold;")
        layout.addWidget(title)

        if reason:
            why = QLabel(reason)
            why.setWordWrap(True)
            why.setStyleSheet("color: #d08b00; font-weight: bold;")
            layout.addWidget(why)

        body = QLabel(
            "MegaOke needs a folder that contains the song index and its MIDI pack.\n\n"
            "    megidx.idx   (or songindex*.idx / *.idx / encrypted *.mgd)\n"
            "    megmid       (the song data file, often 1 GB or more)\n\n"
            "Pick the folder that holds them — usually on a second drive, not next "
            "to the program. If you do not have a database yet, import your MIDI "
            "files and MegaOke will create one."
        )
        body.setWordWrap(True)
        layout.addWidget(body)

        path_text = current_folder.strip() or "(no folder selected yet)"
        if current_folder.strip() and not os.path.isdir(current_folder):
            path_text += "   [folder not found]"
        self.path_label = QLabel(f"Current folder: {path_text}")
        self.path_label.setWordWrap(True)
        self.path_label.setStyleSheet("color: #888;")
        layout.addWidget(self.path_label)

        buttons = QDialogButtonBox(QDialogButtonBox.NoButton, Qt.Horizontal, self)
        self.btn_browse = buttons.addButton("Browse for folder\u2026", QDialogButtonBox.ActionRole)
        self.btn_import = buttons.addButton("Import MIDI files\u2026", QDialogButtonBox.ActionRole)
        # ActionRole (not RejectRole) so closing the dialog and choosing "skip"
        # both end in the same place: accept() with self.action == ACTION_SKIP.
        self.btn_skip = buttons.addButton("Continue without songs", QDialogButtonBox.ActionRole)
        self.btn_browse.setDefault(True)

        self.btn_browse.clicked.connect(lambda: self._choose(ACTION_BROWSE))
        self.btn_import.clicked.connect(lambda: self._choose(ACTION_IMPORT))
        self.btn_skip.clicked.connect(lambda: self._choose(ACTION_SKIP))
        layout.addWidget(buttons)

        hint = QLabel(
            "You can reopen this later: Settings (F9) \u2192 Song Database, "
            "or press F10 to add/import songs."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #888; font-size: 11px;")
        layout.addWidget(hint)

    def _choose(self, action: str) -> None:
        self.action = action
        self.accept()

    def set_current_folder(self, folder: str) -> None:
        self.path_label.setText(f"Current folder: {folder.strip() or '(none)'}")

    @classmethod
    def ask(cls, parent: QWidget = None, current_folder: str = "") -> str:
        """Show the dialog modally; return ACTION_BROWSE / IMPORT / SKIP."""
        dialog = cls(current_folder, parent)
        dialog.exec_()
        return dialog.action


def open_non_modal(parent: QWidget, current_folder: str, on_action, reason: str = "") -> DatabasePromptDialog:
    """Show the prompt without blocking the caller.

    First-run safety: this used to be called with exec_() while the main window
    was still hidden (during splash.finish()), so the dialog was parented to an
    invisible window and the app never got to show itself. A non-modal window
    cannot block startup, and the operator can ignore it and use F9/F10 instead.
    """
    dialog = DatabasePromptDialog(current_folder, parent, reason)
    dialog.finished.connect(lambda _result=0: on_action(dialog.action))
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog
