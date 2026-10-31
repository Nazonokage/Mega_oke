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
_usable = None


def is_usable() -> bool:
    """True when libvlc can actually create an instance.

    ``import vlc`` succeeding only means the *binding* loaded. A VLC install
    without its ``plugins`` folder (or a stale portable copy) makes
    ``libvlc_new`` return NULL, and then every video/MP3 fails silently. This
    check makes that condition detectable at startup.
    """
    global _usable
    if _usable is None:
        prepare()
        try:
            import vlc

            instance = vlc.Instance("--quiet")
            if instance is None:
                _usable = False
                print("[VLC] libvlc cannot start: VLC's 'plugins' folder is missing or "
                      "incomplete. Video and MP3 playback are unavailable - reinstall "
                      "VLC, or put a complete 'vlc' folder next to the app.")
            else:
                _usable = True
                instance.release()
        except Exception:
            _usable = False
    return bool(_usable)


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

    if not bundled:
        # System VLC: leave the environment completely alone. python-vlc finds
        # libvlc through the registry/PATH, and pointing VLC_PLUGIN_PATH at a
        # folder that does not exist makes libvlc_new() return NULL - i.e. no
        # video and no MP3 at all. (That is what broke this machine.)
        _prepared = True
        os.environ.pop("VLC_PLUGIN_PATH", None)
        os.environ.pop("PYTHON_VLC_LIB_PATH", None)
        os.environ[_BASE_ENV] = base
        print(f"[VLC] No bundled VLC folder; using the system VLC install ({base})")
        return base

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
    if os.path.isdir(plugin_dir):
        os.environ["VLC_PLUGIN_PATH"] = plugin_dir
    _prepend_path(base)

    _prepared = True
    os.environ[_BASE_ENV] = base
    print(f"[VLC] Using bundled VLC from {base}")
    return base
