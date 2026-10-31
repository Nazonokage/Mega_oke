"""One-off migration: flat source tree -> megaoke/ package.

Moves every project module into its package, rewrites intra-project imports,
and leaves a thin launcher at the old entry point. Intentionally mechanical:
no logic changes here.
"""
import os
import re
import shutil

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PKG_DOCS = {
    "megaoke": "MegaOke karaoke player package.",
    "megaoke/core": "Configuration, paths, encoding, licensing and credits.",
    "megaoke/db": "Song database formats (MEGIDX / encrypted .mgd) and MIDI parsing.",
    "megaoke/karaoke": "Playback-domain models: queue, lyrics, tempo, chords.",
    "megaoke/media": "Audio/video engines (VLC audio, BASS/BASSMIDI synth).",
    "megaoke/services": "Long-running services: remote control, IPC, diagnostics.",
    "megaoke/services/remote": "Smart Link remote: websocket server, protocol, actions.",
    "megaoke/ui": "Qt widgets, painters, overlays and dialogs.",
    "megaoke/resources": "Generated Qt resources (icons, splash, Cursor assets).",
}

# source -> (destination, dotted module path, leaf name)
MOVES = [
    ("config.py", "megaoke/core/config.py", "megaoke.core.config", "config"),
    ("utils.py", "megaoke/core/utils.py", "megaoke.core.utils", "utils"),
    ("licensing.py", "megaoke/core/licensing.py", "megaoke.core.licensing", "licensing"),
    ("credits.py", "megaoke/core/credits.py", "megaoke.core.credits", "credits"),
    ("romanizer.py", "megaoke/core/romanizer.py", "megaoke.core.romanizer", "romanizer"),
    ("anti_emulator.py", "megaoke/core/anti_emulator.py", "megaoke.core.anti_emulator", "anti_emulator"),

    ("diagnostics.py", "megaoke/services/diagnostics.py", "megaoke.services.diagnostics", "diagnostics"),
    ("cli_args.py", "megaoke/services/cli_args.py", "megaoke.services.cli_args", "cli_args"),
    ("remote_server.py", "megaoke/services/remote/server.py", "megaoke.services.remote.server", "server"),
    ("remote_protocol.py", "megaoke/services/remote/protocol.py", "megaoke.services.remote.protocol", "protocol"),
    ("remote_actions.py", "megaoke/services/remote/actions.py", "megaoke.services.remote.actions", "actions"),

    ("audio.py", "megaoke/media/audio.py", "megaoke.media.audio", "audio"),
    ("bassmidi.py", "megaoke/media/bassmidi.py", "megaoke.media.bassmidi", "bassmidi"),

    ("parsers.py", "megaoke/db/parsers.py", "megaoke.db.parsers", "parsers"),

    ("queue_manager.py", "megaoke/karaoke/queue.py", "megaoke.karaoke.queue", "queue"),
    ("lyrics_sync.py", "megaoke/karaoke/lyrics_sync.py", "megaoke.karaoke.lyrics_sync", "lyrics_sync"),
    ("tempo_utils.py", "megaoke/karaoke/tempo_utils.py", "megaoke.karaoke.tempo_utils", "tempo_utils"),
    ("chord_detector.py", "megaoke/karaoke/chord_detector.py", "megaoke.karaoke.chord_detector", "chord_detector"),

    ("scoring.py", "megaoke/ui/scoring.py", "megaoke.ui.scoring", "scoring"),
    ("ui_painter.py", "megaoke/ui/painter.py", "megaoke.ui.painter", "painter"),
    ("ui_painter_4lines.py", "megaoke/ui/painter_4lines.py", "megaoke.ui.painter_4lines", "painter_4lines"),
    ("ui_overlays.py", "megaoke/ui/overlays.py", "megaoke.ui.overlays", "overlays"),
    ("ui_dialogs.py", "megaoke/ui/dialogs.py", "megaoke.ui.dialogs", "dialogs"),
    ("k_setup.py", "megaoke/ui/setup_screen.py", "megaoke.ui.setup_screen", "setup_screen"),
    ("dotmatrix_display.py", "megaoke/ui/dotmatrix_display.py", "megaoke.ui.dotmatrix_display", "dotmatrix_display"),
    ("dotmatrix_marquee.py", "megaoke/ui/dotmatrix_marquee.py", "megaoke.ui.dotmatrix_marquee", "dotmatrix_marquee"),
    ("marquee_overlay.py", "megaoke/ui/marquee_overlay.py", "megaoke.ui.marquee_overlay", "marquee_overlay"),
    ("changelogs.py", "megaoke/ui/changelogs.py", "megaoke.ui.changelogs", "changelogs"),

    ("resources_rc.py", "megaoke/resources/resources_rc.py", "megaoke.resources.resources_rc", "resources_rc"),

    ("megaoke.pyw", "megaoke/app.py", "megaoke.app", "app"),
]

LAUNCHER = '''"""MegaOke launcher.

Keeps double-click / pythonw behaviour: the real application lives in
megaoke.app.  Use ``python -m megaoke`` or this file - same thing.
"""
from megaoke.app import main

if __name__ == "__main__":
    main()
'''

MAIN = '''"""``python -m megaoke`` entry point."""
from megaoke.app import main

if __name__ == "__main__":
    main()
'''

SKIP_DIRS = {"__pycache__", ".git", ".venv", "venv", "dist", "build", "docs"}


def write_packages():
    for pkg, doc in PKG_DOCS.items():
        path = os.path.join(ROOT, *pkg.split("/"))
        os.makedirs(path, exist_ok=True)
        init = os.path.join(path, "__init__.py")
        if not os.path.exists(init):
            with open(init, "w", encoding="utf-8") as fh:
                fh.write(f'"""{doc}"""\n')


def move_files():
    for src, dst, _dotted, _leaf in MOVES:
        src_path = os.path.join(ROOT, src)
        dst_path = os.path.join(ROOT, *dst.split("/"))
        if not os.path.exists(src_path):
            print(f"  skip (missing): {src}")
            continue
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        os.replace(src_path, dst_path)
        print(f"  moved {src} -> {dst}")


def build_rules():
    rules = []
    for src, _dst, dotted, leaf in MOVES:
        old = os.path.splitext(os.path.basename(src))[0]
        pkg = dotted.rsplit(".", 1)[0]
        rules.append({
            "old": old,
            "pkg": pkg,
            "dotted": dotted,
            "leaf": leaf,
            "import_re": re.compile(rf"^(\s*)import\s+{re.escape(old)}\s*$"),
            "import_as_re": re.compile(rf"^(\s*)import\s+{re.escape(old)}\s+as\s+(\w+)\s*$"),
            "from_re": re.compile(rf"^(\s*)from\s+{re.escape(old)}\s+import\s+(.+)$"),
        })
    return rules


def rewrite_module_text(text, rules):
    lines = text.splitlines(keepends=True)
    out = []
    for line in lines:
        stripped = line.rstrip("\r\n")
        newline = line[len(stripped):]
        replaced = None
        for rule in rules:
            m = rule["import_as_re"].match(stripped)
            if m:
                indent, alias = m.groups()
                replaced = f"{indent}from {rule['pkg']} import {rule['leaf']} as {alias}"
                break
            m = rule["import_re"].match(stripped)
            if m:
                indent = m.group(1)
                if rule["leaf"] == rule["old"]:
                    replaced = f"{indent}from {rule['pkg']} import {rule['leaf']}"
                else:
                    replaced = f"{indent}from {rule['pkg']} import {rule['leaf']} as {rule['old']}"
                break
            m = rule["from_re"].match(stripped)
            if m:
                indent, names = m.groups()
                replaced = f"{indent}from {rule['dotted']} import {names}"
                break
        out.append((replaced if replaced is not None else stripped) + newline)
    return "".join(out)


def rewrite_tree(rules):
    changed = 0
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if not name.endswith((".py", ".pyw")):
                continue
            path = os.path.join(dirpath, name)
            with open(path, "r", encoding="utf-8", newline="") as fh:
                text = fh.read()
            new = rewrite_module_text(text, rules)
            if new != text:
                with open(path, "w", encoding="utf-8", newline="") as fh:
                    fh.write(new)
                changed += 1
                print(f"  rewrote imports: {os.path.relpath(path, ROOT)}")
    return changed


def main():
    os.chdir(ROOT)
    print("1) packages")
    write_packages()
    print("2) moves")
    move_files()
    rules = build_rules()
    print("3) import rewrite")
    changed = rewrite_tree(rules)
    print(f"   {changed} files rewritten")
    print("4) entry points")
    with open(os.path.join(ROOT, "megaoke.pyw"), "w", encoding="utf-8") as fh:
        fh.write(LAUNCHER)
    with open(os.path.join(ROOT, "megaoke", "__main__.py"), "w", encoding="utf-8") as fh:
        fh.write(MAIN)
    print("done")


if __name__ == "__main__":
    main()
