"""Where MegaOke keeps its settings, and how to save them when the profile is read-only.

Historically everything lived in ``~/megaoke.json``. That breaks on locked-down
or migrated Windows profiles (the file can exist but not be writable), and
``save_config()`` used to swallow the error — so a chosen song-database folder
silently failed to persist.

Policy:
  * candidate 1 - ``~/megaoke.json``                     (backwards compatible)
  * candidate 2 - ``%LOCALAPPDATA%/MegaOke/settings.json`` (always writable per user)

Reading picks the **newest** existing candidate, so a fallback file written
later is not shadowed by a stale primary one. Writing tries candidates in order
and reports which one succeeded.
"""
import json
import os
import sys

PRIMARY_FILENAME = "megaoke.json"
FALLBACK_FILENAME = "settings.json"
PORTABLE_FILENAME = "megaoke_settings.json"


def user_data_dir() -> str:
    """Per-user writable folder for settings/logs/credits."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "MegaOke")
    return os.path.join(os.path.expanduser("~"), ".megaoke")


def candidate_paths() -> list:
    """Settings locations, most-preferred first.

    1. ``~/megaoke.json`` — historical location, survives reinstalls.
    2. ``%LOCALAPPDATA%/MegaOke/settings.json`` — writable per-user data folder.
    3. ``<app root>/megaoke_settings.json`` — last resort for portable installs,
       a locked-down profile, or a sandboxed shell where both above are denied.
    """
    from megaoke.core.paths import app_root

    home = os.path.expanduser("~")
    return [
        os.path.join(home, PRIMARY_FILENAME),
        os.path.join(user_data_dir(), FALLBACK_FILENAME),
        os.path.join(app_root(), PORTABLE_FILENAME),
    ]


def read_settings(paths=None):
    """Return ``(data_or_None, path)`` from the newest readable candidate."""
    paths = paths or candidate_paths()
    newest = None
    for path in paths:
        try:
            if not os.path.isfile(path):
                continue
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if newest is None or mtime > newest[0]:
            newest = (mtime, path)
    if newest is None:
        return None, ""

    try:
        with open(newest[1], "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None, newest[1]
    return (data if isinstance(data, dict) else None), newest[1]


def write_settings(data, paths=None):
    """Write ``data`` to the first writable candidate.

    Returns ``(path, error)`` - ``path`` is None when every candidate failed and
    ``error`` then carries the per-path reasons.
    """
    paths = paths or candidate_paths()
    errors = []
    for path in paths:
        try:
            directory = os.path.dirname(path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            temp = path + ".tmp"
            with open(temp, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2)
            os.replace(temp, path)
            return path, None
        except OSError as exc:
            errors.append(f"{path}: {exc}")
    return None, "; ".join(errors)
