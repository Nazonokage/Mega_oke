"""Package layout + import hygiene.

Every module must import cleanly (the cheapest regression net we have), the old
flat layout must be gone, and modules must not reach into private package
internals from the wrong direction.
"""
import importlib
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MODULES = [
    "megaoke",
    "megaoke.__main__",
    "megaoke.app",
    "megaoke.core.anti_emulator",
    "megaoke.core.config",
    "megaoke.core.credits",
    "megaoke.core.licensing",
    "megaoke.core.paths",
    "megaoke.core.romanizer",
    "megaoke.core.utils",
    "megaoke.db.locate",
    "megaoke.db.parsers",
    "megaoke.karaoke.chord_detector",
    "megaoke.karaoke.lyrics_sync",
    "megaoke.karaoke.queue",
    "megaoke.karaoke.tempo_utils",
    "megaoke.media.audio",
    "megaoke.media.bassmidi",
    "megaoke.media.midi_devices",
    "megaoke.media.ports",
    "megaoke.media.video",
    "megaoke.media.vlc_runtime",
    "megaoke.resources.resources_rc",
    "megaoke.services.cli_args",
    "megaoke.services.diagnostics",
    "megaoke.services.remote.actions",
    "megaoke.services.remote.protocol",
    "megaoke.services.remote.server",
    "megaoke.ui.changelogs",
    "megaoke.ui.dialogs",
    "megaoke.ui.database_prompt",
    "megaoke.ui.dotmatrix_display",
    "megaoke.ui.dotmatrix_marquee",
    "megaoke.ui.marquee_overlay",
    "megaoke.ui.overlays",
    "megaoke.ui.painter",
    "megaoke.ui.painter_4lines",
    "megaoke.ui.scoring",
    "megaoke.ui.setup_screen",
]

# Every module that used to sit at the repo root; all of them must be gone now.
OLD_FLAT_MODULES = [
    "config.py", "utils.py", "audio.py", "bassmidi.py", "parsers.py",
    "credits.py", "licensing.py", "diagnostics.py", "cli_args.py",
    "remote_server.py", "remote_protocol.py", "remote_actions.py",
    "queue_manager.py", "lyrics_sync.py", "tempo_utils.py",
    "chord_detector.py", "romanizer.py", "anti_emulator.py",
    "scoring.py", "ui_painter.py", "ui_painter_4lines.py", "ui_overlays.py",
    "ui_dialogs.py", "k_setup.py", "dotmatrix_display.py",
    "dotmatrix_marquee.py", "marquee_overlay.py", "changelogs.py",
    "resources_rc.py",
]


class TestImports(unittest.TestCase):
    def test_modules_import(self):
        for name in MODULES:
            with self.subTest(module=name):
                self.assertIsNotNone(importlib.import_module(name))

    def test_launcher_still_works(self):
        self.assertTrue(os.path.exists(os.path.join(ROOT, "megaoke.pyw")))


class TestLayout(unittest.TestCase):
    def test_no_flat_modules_left_at_root(self):
        leftovers = [name for name in OLD_FLAT_MODULES
                     if os.path.exists(os.path.join(ROOT, name))]
        self.assertEqual(leftovers, [], f"old flat modules still at repo root: {leftovers}")

    def test_package_has_version(self):
        import megaoke

        self.assertRegex(megaoke.__version__, r"^\d+\.\d+\.\d+$")

    def test_core_config_is_qt_free(self):
        """core/ must stay UI-free so db/media can be tested without a display."""
        path = os.path.join(ROOT, "megaoke", "core", "config.py")
        with open(path, "r", encoding="utf-8") as fh:
            lines = fh.readlines()
        qt_imports = [
            line.strip() for line in lines
            if line.strip().startswith(("import PyQt5", "from PyQt5"))
        ]
        self.assertEqual(qt_imports, [], "core/config.py must not import Qt")


class TestImportHygiene(unittest.TestCase):
    # The VLC binding may only appear inside the media package (plus the single
    # availability probe in config, which only answers "is it installed?").
    VLC_ALLOWED = {
        "megaoke/core/config.py",
        "megaoke/media/audio.py",
        "megaoke/media/video.py",
        "megaoke/media/vlc_runtime.py",
    }

    def test_no_star_imports(self):
        """`from x import *` hides the real dependency graph; keep it banned."""
        offenders = []
        for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, "megaoke")):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for name in filenames:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, "r", encoding="utf-8") as fh:
                    for lineno, line in enumerate(fh, 1):
                        code = line.split("#", 1)[0]
                        if code.strip().startswith("from ") and code.strip().endswith("import *"):
                            offenders.append(f"{os.path.relpath(path, ROOT)}:{lineno}")
        self.assertEqual(offenders, [], f"star imports found: {offenders}")

    def test_no_duplicate_module_trees(self):
        """Nothing may shadow a package module from the repo root."""
        self.assertFalse(os.path.exists(os.path.join(ROOT, "megaoke", "megaoke")))

    def test_vlc_is_confined_to_the_media_package(self):
        offenders = []
        for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, "megaoke")):
            dirnames[:] = [d for d in dirnames if d != "__pycache__"]
            for name in filenames:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
                if rel in self.VLC_ALLOWED:
                    continue
                with open(path, "r", encoding="utf-8") as fh:
                    for lineno, line in enumerate(fh, 1):
                        code = line.split("#", 1)[0].strip()
                        if code.startswith(("import vlc", "from vlc import")):
                            offenders.append(f"{rel}:{lineno}")
        self.assertEqual(offenders, [], f"vlc imported outside media/: {offenders}")


if __name__ == "__main__":
    unittest.main()
