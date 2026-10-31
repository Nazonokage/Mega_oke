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
_PROFILE = tempfile.mkdtemp(prefix="megaoke_smoke_")
os.environ["USERPROFILE"] = _PROFILE
os.environ["HOME"] = _PROFILE
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_MULTIMEDIA_PREFERRED_PLUGINS", "windowsmediafoundation")

with open(os.path.join(_PROFILE, "megaoke.json"), "w", encoding="utf-8") as fh:
    fh.write('{"midi_device": "Default", "enable_remote_server": false}')


def main() -> int:
    import importlib.machinery
    import importlib.util

    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication

    path = os.path.join(ROOT, "megaoke.pyw")
    loader = importlib.machinery.SourceFileLoader("megaoke_entry", path)
    spec = importlib.util.spec_from_loader("megaoke_entry", loader)
    entry = importlib.util.module_from_spec(spec)
    loader.exec_module(entry)
    print("[smoke] entry module loaded")

    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    window = entry.KaraokeApp()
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

    # Let queued signals settle briefly, then stop without firing closeEvent.
    QTimer.singleShot(250, app.quit)
    app.exec_()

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
