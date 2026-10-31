"""Every project module must import cleanly — the cheapest regression net we have.

This catches syntax errors, broken imports and accidental top-level side effects
after any refactor step, without needing audio hardware or a display.
"""
import importlib
import importlib.machinery
import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Imported by name; the GUI entry point is loaded by path because of its .pyw suffix.
MODULES = [
    "anti_emulator",
    "audio",
    "bassmidi",
    "changelogs",
    "chord_detector",
    "cli_args",
    "config",
    "credits",
    "diagnostics",
    "dotmatrix_display",
    "dotmatrix_marquee",
    "k_setup",
    "licensing",
    "lyrics_sync",
    "marquee_overlay",
    "parsers",
    "queue_manager",
    "remote_actions",
    "remote_protocol",
    "remote_server",
    "resources_rc",
    "romanizer",
    "scoring",
    "tempo_utils",
    "ui_dialogs",
    "ui_overlays",
    "ui_painter",
    "ui_painter_4lines",
    "utils",
]

ENTRY_POINTS = ["megaoke.pyw", "code_generator_gui.pyw"]


def load_by_path(filename, module_name):
    path = os.path.join(ROOT, filename)
    loader = importlib.machinery.SourceFileLoader(module_name, path)
    spec = importlib.util.spec_from_loader(module_name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class TestImports(unittest.TestCase):
    def test_modules_import(self):
        for name in MODULES:
            with self.subTest(module=name):
                self.assertIsNotNone(importlib.import_module(name))

    def test_entry_points_load(self):
        for filename in ENTRY_POINTS:
            with self.subTest(entry=filename):
                module_name = "entry_" + filename.replace(".", "_")
                self.assertIsNotNone(load_by_path(filename, module_name))


if __name__ == "__main__":
    unittest.main()
