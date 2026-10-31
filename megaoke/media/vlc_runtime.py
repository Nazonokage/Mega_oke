"""Locate the libvlc runtime *before* python-vlc is imported.

This is the only module that knows the bundled-VLC layout. ``prepare()`` is
idempotent and cheap, so any entry point may call it; the rule is simply that
it must run before ``import vlc``.

Bundled layout (installer / frozen build):

    <app root>\\vlc\\libvlc.dll
    <app root>\\vlc\\libvlccore.dll
    <app root>\\vlc\\plugins\\...
    <app root>\\vlc\\plugins.zip   (optional - extracted on first run)

Without that folder, python-vlc falls back to a system-wide VLC install.
"""
import os
import sys
import zipfile

from megaoke.core.paths import app_root

_LIB_NAME = "libvlc.dll" if sys.platform == "win32" else "libvlc.so"
_BASE_ENV = "MEGAOKE_VLC_BASE"

_prepared = False


def _find_base() -> tuple[str, bool]:
    """Return (base_dir, is_bundled)."""
    root = app_root()
    bundled = os.path.join(root, "vlc")
    if os.path.isfile(os.path.join(bundled, _LIB_NAME)):
        return bundled, True
    return root, False


def _prepend_path(directory: str) -> None:
    entries = os.environ.get("PATH", "").split(os.pathsep)
    if directory not in entries:
        os.environ["PATH"] = directory + os.pathsep + os.environ.get("PATH", "")


def version() -> str:
    """Return the loaded libvlc version string, or "" if it cannot be loaded.

    Kept here so diagnostics (and any future health check) never imports the VLC
    binding directly.
    """
    try:
        import vlc

        return vlc.libvlc_get_version().decode(errors="replace")
    except Exception:
        return ""


def prepare(force: bool = False) -> str:
    """Make libvlc + its plugins discoverable. Returns the base directory used."""
    global _prepared
    if _prepared and not force:
        return os.environ.get(_BASE_ENV, "")

    base, bundled = _find_base()
    plugin_dir = os.path.join(base, "plugins")
    zip_path = os.path.join(base, "plugins.zip")

    if not os.path.isdir(plugin_dir) and os.path.isfile(zip_path):
        try:
            with zipfile.ZipFile(zip_path, "r") as archive:
                archive.extractall(base)
            print(f"[VLC] Extracted plugins from {zip_path}")
        except (OSError, zipfile.BadZipFile) as exc:
            print(f"[VLC] Could not extract plugins: {exc}")

    libvlc = os.path.join(base, _LIB_NAME)
    if os.path.isfile(libvlc):
        os.environ["PYTHON_VLC_LIB_PATH"] = libvlc
    os.environ["VLC_PLUGIN_PATH"] = plugin_dir
    _prepend_path(base)

    _prepared = True
    os.environ[_BASE_ENV] = base
    if bundled:
        print(f"[VLC] Using bundled VLC from {base}")
    else:
        print(f"[VLC] No bundled VLC folder, using {base}")
    return base
