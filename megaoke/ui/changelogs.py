"""
changelogs.py
--------------
Standalone "Changelogs" viewer dialog for MegaOke.

Purpose
-------
Reads the app's `Changelogs.md` file and renders it (read-only, scrollable)
in a QDialog, opened from Settings via the "Changelogs" button next to
"About MegaOke".

This module has no dependency on an external markdown library -- it ships
a small, purpose-built converter (`markdown_to_html`) that only needs to
understand the handful of constructs actually used in Changelogs.md:

    # Heading           -> section title
    **Bold**             -> inline bold, and ALSO used bare on its own
                            line as a version-number header (e.g. "**23.16.67**")
    * bullet / - bullet  -> bullet list
    blank line            -> paragraph break
    bare https:// URLs    -> clickable links

Note: Changelogs.md already contains a few legacy numeric HTML entities
(e.g. "&#x09;", "&#x20;") left over from a copy/paste out of a rich-text
editor. `markdown_to_html` is careful not to double-escape those --
only bare '&' characters that are NOT already part of an entity get
escaped to '&amp;'.
"""

import os
import re

from PyQt5.QtWidgets import QDialog, QVBoxLayout, QTextBrowser, QDialogButtonBox

from megaoke.core.config import APP_ROOT
from megaoke.core.paths import resource_path

CHANGELOG_FILENAME = "Changelogs.md"

_URL_RE = re.compile(r'(https?://[^\s<>"\')]+)')
# Matches a bare '&' that is NOT already the start of an entity reference
# (numeric decimal, numeric hex, or named), so pre-existing entities in the
# source file (e.g. "&#x09;") are left alone instead of becoming "&amp;#x09;".
_BARE_AMP_RE = re.compile(r'&(?!#\d+;|#x[0-9a-fA-F]+;|\w+;)')

# Inline emphasis. Order matters: bold-italic (***text***) must be matched
# and consumed BEFORE bold (**text**) or italic (*text*), otherwise the
# greedy "**" bold pattern eats two of the three leading/trailing asterisks
# and leaves stray "*" characters in the output (seen in Changelogs.md,
# e.g. "***\* Paano gumagana:***").
_BOLD_ITALIC_RE = re.compile(r'\*\*\*(.+?)\*\*\*')
_BOLD_RE = re.compile(r'\*\*(.+?)\*\*')
# Single-asterisk italic. Requires non-whitespace immediately inside the
# asterisks so it won't misfire on stray/lone asterisks used elsewhere.
_ITALIC_RE = re.compile(r'(?<!\*)\*(?!\*)(\S(?:.*?\S)?|\S)\*(?!\*)')


def _apply_emphasis(text: str) -> str:
    """Applies bold-italic, bold, and italic markdown emphasis, in that
    order, so overlapping '*' runs don't get mis-split."""
    text = _BOLD_ITALIC_RE.sub(r'<b><i>\1</i></b>', text)
    text = _BOLD_RE.sub(r'<b>\1</b>', text)
    text = _ITALIC_RE.sub(r'<i>\1</i>', text)
    return text


def _find_changelog_path():
    """
    Locates Changelogs.md. Tries the PyInstaller-bundled resource location
    first (resource_path -- for a one-file/one-folder build), then falls
    back to APP_ROOT (in case it's shipped as a loose, easily-editable
    file next to the exe, the way Changelogs.md was provided).
    """
    bundled = resource_path(CHANGELOG_FILENAME)
    if os.path.isfile(bundled):
        return bundled
    loose = os.path.join(APP_ROOT, CHANGELOG_FILENAME)
    if os.path.isfile(loose):
        return loose
    return None


def _escape_preserving_entities(text: str) -> str:
    """Escapes '<'/'>' always; escapes bare '&' but leaves existing HTML
    entities already present in the source text untouched."""
    text = text.replace('<', '&lt;').replace('>', '&gt;')
    text = _BARE_AMP_RE.sub('&amp;', text)
    return text


def _linkify(text: str) -> str:
    return _URL_RE.sub(lambda m: f'<a href="{m.group(1)}">{m.group(1)}</a>', text)


def markdown_to_html(md_text: str) -> str:
    """
    Converts Changelogs.md's specific markdown subset into HTML suitable
    for QTextBrowser.setHtml(). See module docstring for the supported
    constructs.
    """
    lines = md_text.replace('\r\n', '\n').split('\n')
    out = []
    in_list = False

    def close_list():
        nonlocal in_list
        if in_list:
            out.append('</ul>')
            in_list = False

    for raw_line in lines:
        line = raw_line.rstrip()
        stripped = line.strip()

        if not stripped:
            close_list()
            out.append('<div style="height:8px;"></div>')
            continue

        # "# Heading" (H1-style title lines, e.g. the top "Megaoke Public Beta ..." line)
        if stripped.startswith('# '):
            close_list()
            content = _escape_preserving_entities(stripped[2:].strip())
            # Already bold via <h2>; strip bold/bold-italic markers but keep
            # italic if the source specifically asked for italic-within-bold.
            content = _BOLD_ITALIC_RE.sub(r'<i>\1</i>', content)
            content = _BOLD_RE.sub(r'\1', content)
            content = _ITALIC_RE.sub(r'<i>\1</i>', content)
            out.append(f'<h2 style="margin:6px 0 4px 0;">{content}</h2>')
            continue

        # Bullet list item: "* text" or "- text"
        if stripped.startswith('* ') or stripped.startswith('- '):
            content = _escape_preserving_entities(stripped[2:].strip())
            content = _apply_emphasis(content)
            content = _linkify(content)
            if not in_list:
                out.append('<ul style="margin:2px 0 8px 0;">')
                in_list = True
            out.append(f'<li>{content}</li>')
            continue

        close_list()

        escaped = _escape_preserving_entities(stripped)
        # A line that is ENTIRELY "**...**" (e.g. "**23.16.67**") is a
        # version/section header, not just an emphasized word in a sentence.
        # (Checked against the raw '**' form before any entity-leading
        # prefix like "&#x09;" is considered, since those lines are
        # italic/bold-italic asides, not version headers.)
        is_version_header = bool(re.fullmatch(r'\*\*.+\*\*', stripped))
        escaped = _apply_emphasis(escaped)
        escaped = _linkify(escaped)

        if is_version_header:
            out.append(
                '<p style="margin:16px 0 4px 0;">'
                f'<span style="font-size:14px; color:#5dade2;">{escaped}</span></p>'
            )
        else:
            out.append(f'<p style="margin:2px 0;">{escaped}</p>')

    close_list()
    return '\n'.join(out)


class ChangelogDialog(QDialog):
    """
    Read-only "Changelogs" viewer. Opened from SettingsDialog via the
    "Changelogs" button (next to "About MegaOke").
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("MegaOke Changelogs")
        self.resize(640, 640)

        layout = QVBoxLayout(self)

        self.browser = QTextBrowser()
        self.browser.setOpenExternalLinks(True)
        self.browser.setReadOnly(True)

        path = _find_changelog_path()
        if path is None:
            self.browser.setPlainText(
                "Changelogs.md could not be found.\n\n"
                "It should be located next to the application, or bundled "
                "as an application resource."
            )
        else:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    raw = f.read()
                self.browser.setHtml(markdown_to_html(raw))
            except Exception as e:
                self.browser.setPlainText(f"Could not read Changelogs.md:\n{e}")

        layout.addWidget(self.browser)

        btns = QDialogButtonBox(QDialogButtonBox.Ok)
        btns.accepted.connect(self.accept)
        layout.addWidget(btns)