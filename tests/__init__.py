"""Test package for MegaOke.

Run from the repo root:
    python -m unittest discover -s tests -t . -v

Importing this package redirects every user-writable path (settings, logs,
credits, BASS config) to a throwaway profile *before* any project module is
imported, so running the suite never touches the developer's real files.
"""
import atexit
import os
import shutil
import tempfile

_PROFILE = tempfile.mkdtemp(prefix="megaoke_tests_")
os.environ["USERPROFILE"] = _PROFILE
os.environ["HOME"] = _PROFILE
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_created = os.path.join(_PROFILE, "Documents", "MegaOke")
os.makedirs(_created, exist_ok=True)

atexit.register(shutil.rmtree, _PROFILE, True)
