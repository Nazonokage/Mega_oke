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

_verification_root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.pir_tmp', 'verification')
os.makedirs(_verification_root, exist_ok=True)
tempfile.tempdir = _verification_root
_PROFILE = tempfile.mkdtemp(prefix="megaoke_tests_")
os.environ['MEGAOKE_CACHE_ROOT'] = os.path.join(_PROFILE, 'cache')
os.environ["USERPROFILE"] = _PROFILE
os.environ["HOME"] = _PROFILE
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

_created = os.path.join(_PROFILE, "Documents", "MegaOke")
os.makedirs(_created, exist_ok=True)

atexit.register(shutil.rmtree, _PROFILE, True)
