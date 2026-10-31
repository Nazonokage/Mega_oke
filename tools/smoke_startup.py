"""Startup smoke test: run the real entry point, offscreen, and check the window.

`smoke_ui.py` constructs KaraokeApp directly, which is why a bug inside
_main_inner (a shadowed QTimer -> UnboundLocalError) shipped unnoticed. This
test runs the *actual* startup path: splash, database load attempt, intro, IPC
server, show, event loop.

Run:  python tools\\smoke_startup.py      (exit 0 = window came up)
"""
import os
import sys
import tempfile
import threading
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


# Throwaway profile: no database configured, so the first-run prompt is exercised
# and nothing is written to the developer's real settings/logs.
_verification_root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.pir_tmp', 'verification')
os.makedirs(_verification_root, exist_ok=True)
tempfile.tempdir = _verification_root
_PROFILE = tempfile.mkdtemp(prefix="megaoke_startup_")
os.environ['MEGAOKE_CACHE_ROOT'] = os.path.join(_PROFILE, 'cache')
os.environ["USERPROFILE"] = _PROFILE
os.environ["HOME"] = _PROFILE


def _abort(reason: str, code: int) -> None:
    print(f"[startup-smoke] {reason}", flush=True)
    os._exit(code)


def main() -> int:
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication

    from megaoke import app as app_module
    from megaoke.core import settings_store

    # Hermetic: ignore the developer's real settings and any portable
    # megaoke_settings.json next to the app, so "no database" is guaranteed and
    # the first-run prompt is what we test.
    settings_store.candidate_paths = lambda: [
        os.path.join(_PROFILE, "megaoke.json"),
        os.path.join(_PROFILE, "LocalAppData", "MegaOke", "settings.json"),
    ]

    # Backstop: if startup never reaches the event loop, fail instead of hanging.
    # daemon=True matters: a live non-daemon thread keeps the interpreter alive
    # after the check passes, which would hang this smoke test (and did once).
    watchdog = threading.Timer(20.0, lambda: _abort("FAILED: startup blocked for 20s", 2))
    watchdog.daemon = True
    watchdog.start()

    def inspect_and_quit(window):
        titles = [
            (type(w).__name__, w.windowTitle())
            for w in QApplication.topLevelWidgets()
            if w.isVisible()
        ]
        print("[startup-smoke] visible windows:", titles, flush=True)
        if not any(name == "KaraokeApp" and title.startswith("MegaOke")
                   for name, title in titles):
            _abort(f"FAILED: main window not visible ({titles})", 1)
        if not any(name == "DatabasePromptDialog" for name, _ in titles):
            _abort("FAILED: first-run prompt not shown", 1)
        print("[startup-smoke] OK", flush=True)
        QApplication.instance().quit()

    original_guide = app_module.KaraokeApp.show_shortcut_guide
    def guided(self):
        guide = original_guide(self)
        assert guide.isVisible(), 'first-use guide missing'
        print('[startup-smoke] First-use guide visible', flush=True)
        QTimer.singleShot(250, guide.reject)
        return guide
    app_module.KaraokeApp.show_shortcut_guide = guided

    original = app_module.KaraokeApp.maybe_prompt_for_database

    def wrapped(self):
        original(self)
        # Safe here: we are inside the running event loop, on the GUI thread.
        QTimer.singleShot(400, lambda: inspect_and_quit(self))

    app_module.KaraokeApp.maybe_prompt_for_database = wrapped

    try:
        app_module._main_inner()          # ends with sys.exit(app.exec_())
    except SystemExit:
        pass
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        print("[startup-smoke] FAILED", flush=True)
        sys.exit(1)
