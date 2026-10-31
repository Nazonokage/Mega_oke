"""Offscreen UI smoke test.

Builds the real KaraokeApp with the Qt "offscreen" platform plugin and tears it
down. This is the gate that proves a refactor did not break window construction
(imports alone do not cover build_ui/apply_settings).

Run:  python tools/smoke_ui.py
Exit: 0 = window constructed and painted once, 1 = failure with traceback.
"""
import os
import sys
import tempfile
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

# Isolate every user-writable path (settings, logs, credits, BASS config) in a
# throwaway profile so a smoke run never touches the developer's real files.
_verification_root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.pir_tmp', 'verification')
os.makedirs(_verification_root, exist_ok=True)
tempfile.tempdir = _verification_root
_PROFILE = tempfile.mkdtemp(prefix="megaoke_smoke_")
os.environ['MEGAOKE_CACHE_ROOT'] = os.path.join(_PROFILE, 'cache')
os.environ["USERPROFILE"] = _PROFILE
os.environ["HOME"] = _PROFILE
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


with open(os.path.join(_PROFILE, "megaoke.json"), "w", encoding="utf-8") as fh:
    fh.write('{"midi_device": "Default", "enable_remote_server": false}')


def _isolate_settings() -> None:
    """Never read the developer's settings or a portable file next to the app."""
    from megaoke.core import settings_store

    settings_store.candidate_paths = lambda: [
        os.path.join(_PROFILE, "megaoke.json"),
        os.path.join(_PROFILE, "LocalAppData", "MegaOke", "settings.json"),
    ]


def main() -> int:
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication

    from megaoke.app import KaraokeApp

    _isolate_settings()
    print("[smoke] package import OK (megaoke.app)")

    app = QApplication.instance() or QApplication(sys.argv)
    from PyQt5.QtGui import QFontDatabase, QFont
    for font in ('segoeui.ttf', 'arial.ttf', 'arialbd.ttf'):
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/' + font)
    app.setFont(QFont('Segoe UI', 10))
    app.setQuitOnLastWindowClosed(False)

    window = KaraokeApp()
    print("[smoke] KaraokeApp constructed")

    window.resize(1280, 720)
    window.show()
    app.processEvents()
    print("[smoke] shown; painter=%r settings_keys=%d"
          % (type(window.painter).__name__, len(window.settings)))

    assert window.painter is not None, "painter missing"
    assert len(window.settings) > 50, "settings defaults did not load"
    assert window.song_queue is not None, "queue not wired"

    # One real paint pass through the offscreen surface.
    probe = window.grab()
    assert not probe.isNull(), "window failed to render"
    probe.save(os.path.join(ROOT, '.pir_tmp', 'restored_window_preview.png'))

    # Exercise the actual controls with the application's global event filter.
    from PyQt5.QtTest import QTest
    from PyQt5.QtCore import Qt
    def click(button):
        QTest.mouseClick(window.windowHandle(), Qt.LeftButton,
                         pos=button.mapTo(window, button.rect().center()))
        app.processEvents()
    click(window.mouse_controls.settings)
    assert window.setup_screen.is_visible()
    click(window.mouse_controls.search)
    assert window.search_active and not window.setup_screen.is_visible()
    click(window.mouse_controls.queue)
    assert window.mouse_controls.panel.isVisible() and not window.search_active
    click(window.mouse_controls.settings)
    assert window.setup_screen.is_visible() and not window.mouse_controls.panel.isVisible()

    click(window.mouse_controls.search)
    window.search_filtered_results = [('23131', '#Selfie', 'The Chainsmokers')] + [
        (str(i), f'Song {i}', 'Artist') for i in range(1, 20)]
    window.sync_search_ui()
    app.processEvents()
    row, rect = window.painter.overlay_renderer._renderer()._search_row_rects[-1]
    point = window.painter.mapTo(window, rect.center().toPoint())
    QTest.mouseClick(window.windowHandle(), Qt.LeftButton, pos=point)
    assert window.search_selection_index == row and row > 0
    assert window.painter.overlay_renderer._touch_popup_song['code'] == str(row)
    QTest.keyClick(window.windowHandle(), Qt.Key_Escape)
    assert not window.painter.overlay_renderer.touch_popup_active and window.search_active
    QTest.keyClick(window.windowHandle(), Qt.Key_Escape)
    assert not window.search_active

    # Exercise normal close and retain the event loop until cleanup completes.
    app.setQuitOnLastWindowClosed(True)
    app.aboutToQuit.connect(window.shutdown)
    QTimer.singleShot(250, window.close)
    QTimer.singleShot(5000, app.quit)
    app.exec_()
    assert window._shutdown_complete, 'normal close did not finish'

    window.hide()
    window.deleteLater()
    app.processEvents()
    print("[smoke] OK")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        print("[smoke] FAILED")
        sys.exit(1)
