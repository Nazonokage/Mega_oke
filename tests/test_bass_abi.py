"""BASS uses 32-bit DWORD fields even on Linux where C long is 64-bit."""
import ctypes
import unittest
from unittest.mock import patch
import os
import tempfile
from megaoke.media.bassmidi import BASS_DX8_CHORUS, BASS_DX8_FLANGER, BASS_DX8_ECHO


class TestBassABI(unittest.TestCase):
    def test_effect_structures_match_native_header_sizes(self):
        self.assertEqual(ctypes.sizeof(BASS_DX8_CHORUS), 28)
        self.assertEqual(ctypes.sizeof(BASS_DX8_FLANGER), 28)
        self.assertEqual(ctypes.sizeof(BASS_DX8_ECHO), 20)
        self.assertEqual(BASS_DX8_CHORUS.fDelay.offset, 20)
        self.assertEqual(BASS_DX8_CHORUS.lPhase.offset, 24)

    def test_native_library_directory_override(self):
        from megaoke.media.bassmidi import _find_lib
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'libbass.so')
            with open(path, 'wb'):
                pass
            with patch.dict(os.environ, {'MEGAOKE_BASS_LIBRARY_DIR': folder}):
                self.assertEqual(_find_lib(['libbass.so']), path)

    def test_linux_system_library_lookup_uses_stem_and_accepts_soname(self):
        from megaoke.media.bassmidi import _find_lib
        with patch('megaoke.media.bassmidi.sys.platform', 'linux'), patch(
                'megaoke.media.bassmidi.os.path.exists', return_value=False), patch(
                'megaoke.media.bassmidi.ctypes.util.find_library', return_value='libbass.so.1') as find:
            self.assertEqual(_find_lib(['libbass.so']), 'libbass.so.1')
            find.assert_called_once_with('bass')
