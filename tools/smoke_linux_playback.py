"""Play a real indexed MIDI song on Linux using built-in synthesis.

Usage: python tools/smoke_linux_playback.py /path/to/database --code 23131
Set MEGAOKE_BASS_LIBRARY_DIR to the folder containing the Linux BASS libraries.
Uses an isolated profile, low output volume, and closes after verification.
"""
import argparse
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database')
    parser.add_argument('--code', default='23131')
    parser.add_argument('--soundfont', default='/usr/share/sounds/sf2/TimGM6mb.sf2')
    args = parser.parse_args()
    if not sys.platform.startswith('linux'):
        raise RuntimeError('This verification tool is for native Linux Python.')
    assert importlib.util.find_spec('vlc') is None, 'Test requires a clean Python media environment'
    verification = ROOT / '.pir_tmp' / 'verification'
    verification.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='linux_playback_', dir=verification) as profile:
        os.environ['HOME'] = profile
        os.environ['USERPROFILE'] = profile
        os.environ['MEGAOKE_CACHE_ROOT'] = str(Path(profile) / 'cache')
        from PyQt5.QtCore import QTimer
        from PyQt5.QtWidgets import QApplication
        from megaoke.core import settings_store
        from megaoke.app import KaraokeApp
        from megaoke.media.bassmidi import bassmidi_driver
        import cv2
        import numpy as np
        video_path = str(Path(profile) / 'background.avi')
        writer = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*'MJPG'), 20, (160, 90))
        assert writer.isOpened(), 'Cannot generate the background-video fixture'
        for frame in range(40):
            pixels = np.zeros((90, 160, 3), dtype=np.uint8)
            pixels[:, :, 0] = 60 + frame
            pixels[:, :, 1] = 30
            writer.write(pixels)
        writer.release()
        settings_path = str(Path(profile) / 'settings.json')
        settings_store.candidate_paths = lambda: [settings_path]
        settings = {
            'idx_folder_path': str(Path(args.database).resolve()),
            'startup_sound_enabled': False, 'coin_mode_enabled': False,
            'midi_device': 'Soundfont (BASSMIDI) Port 0',
            'midi_device_2': 'Soundfont (BASSMIDI) Port 1', 'dual_midi_port': True,
            'bg_type': 'Background Video (Mixed)', 'background_video_folders': [],
            'background_videos': [video_path],
            'user_content_folders': [], 'startup_behavior': 'Windowed',
        }
        Path(settings_path).write_text(json.dumps(settings), encoding='utf-8')
        for key, value in {'soundfont': args.soundfont, 'allow_unsafe_buffer': False,
                           'buffer_ms': 150, 'master_volume': 12}.items():
            bassmidi_driver.set_config(key, value)
        app = QApplication([])
        app.setQuitOnLastWindowClosed(True)
        window = KaraokeApp()
        window.save_rankings = lambda: None
        app.aboutToQuit.connect(window.shutdown)
        window.resize(1280, 720)
        window.show()
        window.try_auto_load_idx_folder()
        assert window.song_database, 'Database did not load'
        print(f'[linux-playback] Indexed {len(window.song_database)} songs', flush=True)
        print('[linux-playback] Built-in MIDI synthesis active', flush=True)
        level = bassmidi_driver._bass.BASS_ChannelGetLevel
        level.argtypes, level.restype = [ctypes.c_uint32], ctypes.c_uint32
        evidence = {'audio': False, 'clock': False, 'render': False, 'background': False}
        errors = []
        started = time.monotonic()
        def failure(exc_type, value, tb):
            import traceback
            traceback.print_exception(exc_type, value, tb)
            errors.append(str(value))
            window.close()
        sys.excepthook = failure
        def poll():
            try:
                if window.player_thread is not None:
                    evidence['clock'] = window.current_play_time_ms() > 2500
                background = window.painter.current_video_frame
                if background is not None and not background.isNull():
                    evidence['background'] = True
                for stream in bassmidi_driver._stream:
                    if stream:
                        peak = level(stream)
                        if peak not in (0, 0xffffffff):
                            evidence['audio'] = True
                if evidence['clock'] and window.lines and not evidence['render']:
                    image = window.grab()
                    evidence['render'] = not image.isNull()
                    image.save(str(ROOT / '.pir_tmp' / 'linux_song_preview.png'))
                if all(evidence.values()) or time.monotonic()-started > 20:
                    print('[linux-playback] Evidence:', evidence, flush=True)
                    poller.stop()
                    window.close()
            except Exception as exc:
                errors.append(str(exc))
                poller.stop()
                window.close()
        poller = QTimer(window)
        poller.timeout.connect(poll)
        poller.start(100)
        QTimer.singleShot(100, lambda: window.play_song_by_code(args.code))
        QTimer.singleShot(30000, app.quit)
        app.exec_()
        assert not errors, errors
        assert all(evidence.values()), evidence
        assert window._shutdown_complete, 'Shutdown did not complete'
        assert not bassmidi_driver._bass_inited, 'Native synth device was not released'
        print('[linux-playback] PASS: real MIDI, nonzero audio, parsed lyrics, background video, window and shutdown', flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
