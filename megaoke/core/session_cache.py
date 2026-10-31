"""Create disposable sessions in writable user storage, outside the app root."""
import os
import tempfile
import uuid
from PyQt5.QtCore import QStandardPaths
from megaoke.core.paths import app_root


def _cache_roots():
    override = os.environ.get('MEGAOKE_CACHE_ROOT')
    if override:
        yield override
    documents = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
    if documents:
        yield os.path.join(documents, 'MegaOke', 'cache')
    local = os.environ.get('LOCALAPPDATA')
    if local:
        yield os.path.join(local, 'MegaOke', 'cache')
    qt_cache = QStandardPaths.writableLocation(QStandardPaths.CacheLocation)
    if qt_cache:
        yield os.path.join(qt_cache, 'MegaOke', 'sessions')
    # tempfile can silently choose the current directory if TEMP is blocked.
    # Do not reintroduce project-root caches through that fallback.
    project = os.path.normcase(os.path.abspath(app_root()))
    for base in (os.environ.get('TEMP'), os.environ.get('TMP'),
                 QStandardPaths.writableLocation(QStandardPaths.TempLocation),
                 tempfile.gettempdir()):
        if not base:
            continue
        absolute = os.path.normcase(os.path.abspath(base))
        try:
            if os.path.commonpath((absolute, project)) == project:
                continue
        except ValueError:
            pass  # Different drives cannot be inside the project.
        yield os.path.join(base, 'MegaOke', 'cache')


def _create_session(root):
    # Windows mkdtemp can retry PermissionError hundreds of thousands of times
    # when ACL probing claims that a protected directory is writable.
    for _ in range(3):
        path = os.path.join(root, 'mgcache_' + uuid.uuid4().hex)
        try:
            os.mkdir(path, 0o700)
            return path
        except FileExistsError:
            continue
    raise FileExistsError('Cannot allocate a unique session directory')


def create_session_cache():
    failures, seen = [], set()
    for root in _cache_roots():
        root = os.path.abspath(root)
        key = os.path.normcase(root)
        if key in seen:
            continue
        seen.add(key)
        try:
            os.makedirs(root, exist_ok=True)
            # An existing directory can still deny file creation: test by
            # creating the session itself, and fall back on either failure.
            return _create_session(root)
        except OSError as exc:
            failures.append(f'{root}: {exc}')
    raise OSError('No writable session-cache location. Tried: ' + '; '.join(failures))
