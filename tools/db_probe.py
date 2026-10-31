"""Check a song-database folder the same way MegaOke does.

Usage:
    python tools\\db_probe.py "E:\\Documents\\karaoke_data\\xts deluxe"

Prints which index / MIDI pack the app would pick, then actually parses the
index and reports the song count. Useful when the app says "no database" but
the operator is sure the files are there.
Exit code 0 when a database was loaded, 1 otherwise.
"""
import argparse
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_MULTIMEDIA_PREFERRED_PLUGINS", "windowsmediafoundation")

_PROFILE = tempfile.mkdtemp(prefix="megaoke_dbprobe_")
os.environ["USERPROFILE"] = _PROFILE
os.environ["HOME"] = _PROFILE


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect a MegaOke song database folder.")
    parser.add_argument("folder", help="folder containing megidx.idx and megmid")
    args = parser.parse_args()

    from megaoke.db.locate import inspect_database_folder

    info = inspect_database_folder(args.folder)
    print(f"folder        : {args.folder}")
    print(f"index         : {info.index_path or '(none found)'}")
    print(f"MIDI pack     : {info.midi_pack_path or '(none found)'}")
    print(f"has index     : {info.has_index}")
    print(f"needs import  : {info.needs_import}")

    if not info.is_usable:
        print("\nThe app would not load this folder; it would offer to import instead.")
        return 1

    from PyQt5.QtWidgets import QApplication

    from megaoke import app as app_module

    application = QApplication.instance() or QApplication([])
    window = app_module.KaraokeApp()
    window.settings["idx_folder_path"] = args.folder
    window.try_auto_load_idx_folder()

    count = len(window.song_database)
    print(f"\nsongs loaded  : {count}")
    if count:
        first = window.song_database[0]
        print(f"first song    : {first.get('code')} | {first.get('name')} | {first.get('artistName')}")
    print(f"MIDI pack open: {bool(getattr(window, 'megmid_handle', None))}")

    window.hide()
    window.deleteLater()
    application.processEvents()
    return 0 if count else 1


if __name__ == "__main__":
    raise SystemExit(main())
