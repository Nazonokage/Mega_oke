"""Exercise real active MIDI/BASS + video shutdown in an isolated process."""
import os
import sys
import tempfile
from pathlib import Path
if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt5.QtWidgets import QApplication
from PyQt5.QtCore import QTimer
from PyQt5.QtTest import QTest
import mido
import wave
from PyQt5.QtCore import QUrl
from PyQt5.QtMultimedia import QMediaContent
from unittest.mock import patch
from megaoke.app import KaraokeApp
from megaoke.media.audio import MidiPlayerThread
from megaoke.media.video_cv import CvVideoWorker
from megaoke.media.bassmidi import bassmidi_driver
import cv2
import numpy as np


def main():
    verification_root = Path(__file__).resolve().parents[1] / '.pir_tmp' / 'verification'
    verification_root.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(verification_root)
    with tempfile.TemporaryDirectory(prefix='shutdown_stress_') as folder:
        with patch('megaoke.core.settings_store.candidate_paths', return_value=[os.path.join(folder, 'settings.json')]), patch('megaoke.core.session_cache.QStandardPaths.writableLocation', return_value=folder):
            app = QApplication([])
            window = KaraokeApp()
            window.save_rankings = lambda: None
            sound = os.path.join(folder, 'playing.wav')
            with wave.open(sound, 'wb') as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(8000)
                wav.writeframes(b'\0\0' * 24000)
            window.sound_bank.media_cache['1'] = QMediaContent(QUrl.fromLocalFile(sound))
            window.sound_bank.play_digit('1')
            window.sfx_player.setVolume(0)
            window.sfx_player.play(sound)
            window.show()
            path = os.path.join(folder, 'playing.mid')
            midi = mido.MidiFile()
            track = mido.MidiTrack()
            midi.tracks.append(track)
            track.append(mido.Message('note_on', note=60, velocity=1, time=0))
            track.append(mido.Message('note_off', note=60, time=4800))
            midi.save(path)
            worker = MidiPlayerThread(path, use_mido=True, output_name='Default', output_name_sec='Soundfont (BASSMIDI) Port 1', dual_mode=True)
            window.player_thread = worker
            worker.start()
            worker.set_volume(0)
            worker.resume()
            video = os.path.join(folder, 'playing.avi')
            writer = cv2.VideoWriter(video, cv2.VideoWriter_fourcc(*'MJPG'), 20, (96,64))
            assert writer.isOpened()
            for i in range(20): writer.write(np.zeros((64,96,3), dtype=np.uint8))
            writer.release()
            window.video_thread = CvVideoWorker(video, loop=True)
            window.video_thread.frame_ready.connect(window.painter.on_video_frame_ready)
            window.video_thread.start()
            active = []
            def close_while_playing():
                if (worker.outport is None or worker.outport_sec is None) and worker.is_alive():
                    QTimer.singleShot(50, close_while_playing)
                    return
                active.append(bool(bassmidi_driver._bass_inited and any(bassmidi_driver._stream) and worker.outport is not None))
                window.close()
            QTimer.singleShot(500, close_while_playing)
            def timeout():
                print('Shutdown pending flags:', {name: getattr(getattr(window,name,None),'release_pending',None) for name in ('sound_bank','sfx_player','intro_player','mp3_player')})
                from PyQt5 import sip
                print('Player deletion:', sip.isdeleted(window.sound_bank.player), sip.isdeleted(window.sfx_player._player))
                print('Workers:', [(type(w).__name__,w.isRunning()) for w in window._shutdown_workers])
                app.exit(2)
            QTimer.singleShot(10000, timeout)
            result = app.exec_()
            assert result == 0, 'shutdown timed out'
            assert active == [True], 'BASS playback did not start; shutdown test is inconclusive'
            assert window._shutdown_complete
            assert not worker.is_alive()
            assert not bassmidi_driver._bass_inited
            assert not any(bassmidi_driver._stream)
            assert window.sound_bank.player is None
            assert window.sfx_player._player is None
            print('[shutdown-stress] Dual MIDI, video, digit audio and scoring audio stopped; native resources freed.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
