"""Denied Documents or stale overrides must not prevent startup."""
import os
import tempfile
import unittest
from unittest.mock import patch
from megaoke.core import session_cache


class TestCacheFallback(unittest.TestCase):
    def test_session_permission_failure_is_not_retried(self):
        with patch.object(session_cache.os, 'mkdir', side_effect=PermissionError('protected')) as mkdir:
            with self.assertRaises(PermissionError):
                session_cache._create_session('protected')
        mkdir.assert_called_once()

    def test_denied_documents_falls_back(self):
        with tempfile.TemporaryDirectory() as profile:
            blocked, writable = os.path.join(profile, 'blocked'), os.path.join(profile, 'appdata')
            original = os.makedirs
            def mkdir(path, *args, **kwargs):
                if path == blocked:
                    raise PermissionError('Documents is protected')
                return original(path, *args, **kwargs)
            with patch.object(session_cache, '_cache_roots', return_value=iter([blocked, writable])), patch.object(session_cache.os, 'makedirs', side_effect=mkdir):
                path = session_cache.create_session_cache()
            self.assertEqual(os.path.dirname(path), writable)
            self.assertTrue(os.path.isdir(path))

    def test_existing_read_only_directory_also_falls_back(self):
        with tempfile.TemporaryDirectory() as profile:
            first, second = os.path.join(profile, 'readonly'), os.path.join(profile, 'temp')
            original = session_cache._create_session
            def create(root):
                if root == first:
                    raise PermissionError('cannot create session')
                return original(root)
            with patch.object(session_cache, '_cache_roots', return_value=iter([first, second])), patch.object(session_cache, '_create_session', side_effect=create):
                path = session_cache.create_session_cache()
            self.assertEqual(os.path.dirname(path), second)

    def test_temp_fallback_does_not_choose_project(self):
        with patch.dict(os.environ, {'MEGAOKE_CACHE_ROOT': '', 'LOCALAPPDATA': '', 'TEMP': session_cache.app_root(), 'TMP': session_cache.app_root()}), patch.object(session_cache.QStandardPaths, 'writableLocation', return_value=''), patch.object(session_cache.tempfile, 'gettempdir', return_value=session_cache.app_root()):
            self.assertEqual(list(session_cache._cache_roots()), [])

    def test_all_denied_reports_clear_error(self):
        with patch.object(session_cache, '_cache_roots', return_value=iter(['blocked'])), patch.object(session_cache.os, 'makedirs', side_effect=PermissionError('denied')):
            with self.assertRaisesRegex(OSError, 'No writable session-cache location'):
                session_cache.create_session_cache()
