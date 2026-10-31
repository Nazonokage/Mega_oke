"""Filesystem locations, resolved in exactly one place.

Dependency-free on purpose (os/sys only): every layer may import this, and no
module needs to re-derive the frozen / compiled / source layout. Before this
existed, four modules each had their own copy and they disagreed.
"""
import os
import sys


def app_root() -> str:
    """The folder that holds ``assets`` - the exe directory, or the repo root."""
    # 1. Nuitka (onefile or standalone): __compiled__.containing_dir is the
    #    documented API for the directory holding the real .exe on disk.
    try:
        candidate = __compiled__.containing_dir  # type: ignore[name-defined]
        if os.path.isdir(os.path.join(candidate, "assets")):
            return candidate
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        if os.path.isdir(os.path.join(exe_dir, "assets")):
            return exe_dir
        # Neither has assets yet (first run / assets not deployed)
        return exe_dir
    except NameError:
        pass

    # 2. PyInstaller (onefile or onefolder):
    #    sys._MEIPASS is set; sys.executable is the real .exe next to 'assets'.
    if getattr(sys, "_MEIPASS", None) is not None or getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))

    # 3. Plain Python (dev / source run):
    #    __file__ is <repo>/megaoke/core/paths.py -> app root is two levels up.
    return os.path.abspath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir)
    )


def asset_path(*parts: str) -> str:
    """Absolute path inside the app's ``assets`` folder."""
    return os.path.join(app_root(), "assets", *parts)


def resource_path(relative_path: str) -> str:
    """Resolve a bundled read-only resource (PyInstaller-aware).

    Do NOT use this for the ``assets`` data folder - that always lives next to
    the exe so operators can edit it freely.
    """
    if hasattr(sys, "_MEIPASS"):  # PyInstaller one-file extracted temp dir
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.join(app_root(), relative_path)
