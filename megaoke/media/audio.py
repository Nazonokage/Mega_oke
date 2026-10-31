import os
import sys
import ctypes
import threading
import time
import io
from typing import Optional

from megaoke.media.midi_devices import resolve_output_name

# Ensure mido and its components are available if installed
try:
    import mido
    from mido import Message, MidiFile

    HAVE_MIDO = True
except ImportError:
    HAVE_MIDO = False


# --- PATCH 1: BASSMIDI-aware get_output_names ---
def get_output_names():
    """Returns all MIDI outputs including BASSMIDI virtual ports (Port 0 & 1)."""
    try:
        from mido import get_output_names as _mido_get_output_names
        names = list(_mido_get_output_names())
    except Exception:
        names = []
    try:
        from megaoke.media.bassmidi import inject_bassmidi_into_device_list
        names = inject_bassmidi_into_device_list(names)
    except Exception:
        pass
    return names


# Keep Qt imports for Signals, Timers, and Constants (used by SFXPlayer and Enums)
from PyQt5.QtCore import QCoreApplication, QObject, QUrl, QTimer, pyqtSignal, pyqtSlot, Qt
from PyQt5.QtMultimedia import QMediaPlayer, QMediaContent


# --- VLC runtime setup (must happen BEFORE 'import vlc') ---
# The bundled-vlc layout lives in megaoke.media.vlc_runtime; prepare() is
# idempotent, so calling it here covers direct imports of this module while the
# app entry point still does it first.
from megaoke.media.vlc_runtime import prepare as prepare_vlc_runtime

prepare_vlc_runtime()

# Import VLC
try:
    import vlc

    HAVE_VLC = True
except ImportError:
    HAVE_VLC = False
    print("Warning: python-vlc not found. MP3 playback will not work.")


# -----------------------
# SFX Player (For Scoring & Number Sounds)
# -----------------------
class SFXPlayer:
    def __init__(self):
        self._player = None
        self._volume = 100
        self.release_pending = False

    @property
    def player(self):
        return self._player

    def play(self, file_path):
        if not os.path.exists(file_path) or getattr(self, '_release_requested', False):
            return
        if self._player is None:
            self._player = QMediaPlayer(QCoreApplication.instance())
            self._player.setVolume(self._volume)
        self._player.stop()
        self._player.setMedia(QMediaContent(QUrl.fromLocalFile(file_path)))
        self._player.play()

    def stop(self):
        if self._player is not None and not getattr(self, '_release_requested', False):
            self._player.stop()

    def release(self):
        if self._player is None or getattr(self, '_release_requested', False):
            return
        self._release_requested = True
        self.release_pending = True
        self._player.destroyed.connect(self._released)
        self._player.blockSignals(True)
        self._player.stop()
        self._player.deleteLater()

    def _released(self):
        self.release_pending = False
        self._player = None

    def setVolume(self, vol):
        self._volume = max(0, min(100, int(vol)))
        if self._player is not None and not getattr(self, '_release_requested', False):
            self._player.setVolume(self._volume)


# -----------------------
# MIDI Player Thread
# -----------------------
class MidiPlayerThread(threading.Thread):
    def __init__(self, midi_path, parsed=None, use_mido=False,
                 output_name: Optional[str] = None,
                 output_name_sec: Optional[str] = None,
                 dual_mode: bool = False,
                 melody_channel_idx=0,
                 midi_bytes: Optional[bytes] = None):
        super().__init__(daemon=True)
        self.midi_path = midi_path
        self.midi_bytes = midi_bytes
        self.parsed = parsed
        self.use_mido = use_mido and HAVE_MIDO

        self.output_name = output_name
        self.output_name_sec = output_name_sec
        self.dual_mode = dual_mode
        self.bassmidi_mode = (output_name == "Soundfont (BASSMIDI) Port 0")

        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._natural_end = False
        self._skip_tail_wait = False
        # When True, a Roland GS Reset SysEx is sent to the output right after
        # playback ends (used by MidiSFXPlayer for the score fanfare so the
        # synth is returned to a clean GS state for whatever plays next).
        self._gs_reset_on_finish = False

        self.outport = None
        self.outport_sec = None

        self.playback_time_ms = 0.0

        self.current_tick = 0
        self.display_tick = 0

        self._playback_lock = threading.Lock()

        self.active_notes = {ch: set() for ch in range(32)}
        self._safe_transpose = 0
        self._safe_muted = [False] * 32
        self._safe_is_drum = [False] * 32

        # Default Drums: Ch 10 (Idx 9) and Ch 26 (Idx 25)
        self._safe_is_drum[9] = True
        self._safe_is_drum[25] = True

        self._speed_factor = 1.0
        self.start_time_anchor = 0.0

        self.melody_channel_idx = melody_channel_idx
        self.melody_level = 8
        self.current_master_vol = 100

        self.current_programs = [0] * 32
        self.channel_real_volumes = [100] * 32
        # GM default for Expression (CC11) is 127 (max). "Reset All Controllers"
        # (CC121) resets Expression back to this value, so we must remember the
        # song's actual last-sent Expression per channel and restore it after any
        # reset (e.g. on pause), the same way we already do for Channel Volume.
        self.channel_real_expression = [127] * 32

    def switch_output_port(self, new_output_name):
        if not self.use_mido: return
        with self._playback_lock:
            try:
                print(f"[MIDI] Switching device to: {new_output_name}")
                self.bassmidi_mode = (new_output_name == "Soundfont (BASSMIDI) Port 0")
                ch_count = 16
                if self.outport:
                    try:
                        for ch in range(ch_count):
                            self.outport.send(Message('control_change', channel=ch, control=123, value=0))
                    except:
                        pass
                    self.outport.close()
                    self.outport = None
                try:
                    self.outport = self._open_port_by_name(new_output_name)
                except RuntimeError as e:
                    print(f"[MIDI SWITCH] Device not found on first try, retrying: {e}")
                    time.sleep(0.5)
                    try:
                        self.outport = self._open_port_by_name(new_output_name)
                    except RuntimeError as e2:
                        print(f"[MIDI SWITCH] Abort switch — device unavailable: {e2}")
                        return

                # Restore State
                if self.outport:
                    try:
                        master_scale = self.current_master_vol / 100.0
                        base_midi_vol = int(master_scale * 127)
                        for ch in range(16):
                            if ch == self.melody_channel_idx: continue
                            self.outport.send(Message('control_change', channel=ch, control=7, value=base_midi_vol))
                        for ch in range(16):
                            prog = self.current_programs[ch] if ch < len(self.current_programs) else 0
                            self.outport.send(Message('program_change', channel=ch, program=prog))
                    except:
                        pass
            except Exception as e:
                print(f"[MIDI SWITCH ERROR] {e}")

    def set_volume(self, volume_percent):
        self.current_master_vol = max(0, min(100, volume_percent))
        master_scale = self.current_master_vol / 100.0
        for i, port in enumerate([self.outport, self.outport_sec]):
            if not port: continue
            offset = 16 * i
            for ch in range(16):
                global_ch = offset + ch
                if global_ch == self.melody_channel_idx: continue
                original_vol = self.channel_real_volumes[global_ch]
                scaled_vol = int(original_vol * master_scale)
                try:
                    port.send(Message('control_change', channel=ch, control=7, value=scaled_vol))
                except:
                    pass
        self.set_melody_level(self.melody_level)

    def set_melody_level(self, level):
        with self._playback_lock:
            self.melody_level = max(0, min(8, level))
            master_scale = self.current_master_vol / 100.0
            melody_scale = self.melody_level / 8.0
            midi_vol = int(melody_scale * master_scale * 127)

        target_ch = self.melody_channel_idx
        if self.melody_channel_idx >= 16:
            target_port = self.outport_sec
            target_ch = self.melody_channel_idx - 16
        else:
            target_port = self.outport

        if target_port:
            try:
                target_port.send(Message('control_change', channel=target_ch, control=7, value=midi_vol))
            except:
                pass

    def set_tempo_ratio(self, ratio):
        with self._playback_lock:
            if self.is_alive() and not self._pause_event.is_set():
                now = time.perf_counter()
                current_song_pos = (now - self.start_time_anchor) * self._speed_factor
                self._speed_factor = ratio
                if self._speed_factor > 0:
                    self.start_time_anchor = now - (current_song_pos / self._speed_factor)
            else:
                self._speed_factor = ratio

    def reset_midi_output(self, skip_volume_restore=False):
        for i, port in enumerate([self.outport, self.outport_sec]):
            if port and not port.closed:
                offset = 16 * i
                ch_count = 16
                with self._playback_lock:
                    current_active = {}
                    for ch in range(offset, offset + ch_count):
                        if ch in self.active_notes:
                            current_active[ch] = list(self.active_notes[ch])
                            self.active_notes[ch] = set()

                for ch, notes in current_active.items():
                    local_ch = ch - offset
                    for note in notes:
                        try:
                            port.send(Message('note_off', channel=local_ch, note=note, velocity=0))
                        except:
                            pass

                for ch in range(ch_count):
                    try:
                        port.send(Message('control_change', channel=ch, control=7, value=0))
                    except:
                        pass

                for ch in range(ch_count):
                    try:
                        port.send(Message('control_change', channel=ch, control=123, value=0))
                        port.send(Message('control_change', channel=ch, control=121, value=0))
                        port.send(Message('pitchwheel', channel=ch, pitch=0))
                    except:
                        pass

                port.reset()

                if not skip_volume_restore:
                    master_scale = self.current_master_vol / 100.0
                    for ch in range(ch_count):
                        global_ch = offset + ch
                        if global_ch < 32:
                            original_vol = self.channel_real_volumes[global_ch]
                            if global_ch == self.melody_channel_idx:
                                melody_scale = self.melody_level / 8.0
                                final_vol = int(melody_scale * master_scale * 127)
                            else:
                                final_vol = int(original_vol * master_scale)
                            try:
                                port.send(Message('control_change', channel=ch, control=7, value=final_vol))
                            except:
                                pass
                            # CC121 (Reset All Controllers, sent above / by port.reset())
                            # resets Expression back to the GM default of 127. Restore
                            # the song's actual last Expression value here too, or the
                            # channel will sound louder than before the pause.
                            try:
                                port.send(Message('control_change', channel=ch, control=11,
                                                   value=self.channel_real_expression[global_ch]))
                            except:
                                pass

    def _send_message_safe(self, msg, port_idx=0):
        target = self.outport if port_idx == 0 else self.outport_sec
        try:
            if target and not target.closed: target.send(msg)
        except:
            pass

    def _register_note_on(self, ch, note):
        with self._playback_lock: self.active_notes[ch].add(note)

    def _register_note_off(self, ch, note):
        with self._playback_lock: self.active_notes[ch].discard(note)

    def send_channel_notes_off(self, ch):
        with self._playback_lock:
            notes = list(self.active_notes.get(ch, set()))
        for note in notes:
            try:
                note_to_send = note
                if not self._safe_is_drum[ch]:
                    note_to_send = note + self._safe_transpose
                    note_to_send = max(0, min(127, note_to_send))
                if ch >= 16:
                    msg = Message('note_off', channel=ch - 16, note=note_to_send, velocity=0)
                    self._send_message_safe(msg, port_idx=1)
                else:
                    msg = Message('note_off', channel=ch, note=note_to_send, velocity=0)
                    self._send_message_safe(msg, port_idx=0)
                self._register_note_off(ch, note)
            except:
                pass

    def send_all_notes_off(self):
        with self._playback_lock:
            all_notes = {ch: list(notes) for ch, notes in self.active_notes.items()}
            current_transpose = self._safe_transpose
            current_is_drum = self._safe_is_drum[:]
        for ch, notes in all_notes.items():
            is_drum = current_is_drum[ch]
            for note in notes:
                note_to_send = note
                if not is_drum:
                    note_to_send = note + current_transpose
                    note_to_send = max(0, min(127, note_to_send))
                try:
                    msg = Message('note_off', channel=ch, note=note_to_send, velocity=0)
                    self._send_message_safe(msg)
                except Exception:
                    pass
                self._register_note_off(ch, note)

    def sync_to_time(self, target_ms):
        with self._playback_lock:
            if self._speed_factor > 0:
                now = time.perf_counter()
                target_sec = target_ms / 1000.0
                self.start_time_anchor = now - (target_sec / self._speed_factor)
                self.playback_time_ms = target_ms

    def _send_gm_reset(self):
        for port in (self.outport, self.outport_sec):
            if not port:
                continue
            try:
                port.send(mido.Message.from_bytes([0xF0, 0x7E, 0x7F, 0x09, 0x01, 0xF7]))
            except Exception:
                for ch in range(16):
                    try:
                        port.send(Message('control_change', channel=ch, control=121, value=0))
                        port.send(Message('control_change', channel=ch, control=0, value=0))
                        port.send(Message('control_change', channel=ch, control=32, value=0))
                        port.send(Message('control_change', channel=ch, control=7, value=100))
                        port.send(Message('control_change', channel=ch, control=10, value=64))
                        port.send(Message('control_change', channel=ch, control=11, value=127))
                        port.send(Message('control_change', channel=ch, control=64, value=0))
                        port.send(Message('pitchwheel', channel=ch, pitch=0))
                        port.send(Message('program_change', channel=ch, program=0))
                    except Exception:
                        pass
        time.sleep(0.05)

    # Roland GS Reset: F0 41 10 42 12 40 00 7F 00 41 F7
    _GS_RESET_DATA = (0x41, 0x10, 0x42, 0x12, 0x40, 0x00, 0x7F, 0x00, 0x41)

    def _send_gs_reset(self):
        """Send a GS Reset to every open port (also handled by BASSMIDI)."""
        for port in (self.outport, self.outport_sec):
            if not port or getattr(port, 'closed', False):
                continue
            try:
                port.send(mido.Message('sysex', data=self._GS_RESET_DATA))
            except Exception as e:
                print(f"[MIDI] GS reset error: {e}")
        # Hardware GS modules need ~50 ms to finish a reset before new data.
        time.sleep(0.06)

    def send_gm_gs_reset(self):
        """GM System On followed by GS Reset on every open port."""
        try:
            self._send_gm_reset()
        except Exception as e:
            print(f"[MIDI] GM reset error: {e}")
        try:
            self._send_gs_reset()
        except Exception as e:
            print(f"[MIDI] GS reset error: {e}")

    @staticmethod
    def _set_win32_thread_priority(priority_level: int):
        if sys.platform != 'win32':
            return
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.GetCurrentThread.restype = ctypes.c_void_p
            kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
            kernel32.SetThreadPriority.restype = ctypes.c_bool
            kernel32.GetLastError.restype = ctypes.c_uint

            handle = kernel32.GetCurrentThread()
            result = kernel32.SetThreadPriority(handle, priority_level)
            if not result:
                err = kernel32.GetLastError()
                print(f"[MidiPlayerThread] SetThreadPriority failed (error {err})")
        except Exception as e:
            print(f"[MidiPlayerThread] Could not set thread priority: {e}")

    def run(self):
        self._set_win32_thread_priority(2)

        if self.use_mido:
            try:
                try:
                    self.outport = self._open_port_by_name(self.output_name)
                except RuntimeError as _port_err:
                    print(f"[MIDI] Port busy/missing: {_port_err}\n       Retrying in 1 s...")
                    time.sleep(1.0)
                    try:
                        self.outport = self._open_port_by_name(self.output_name)
                    except RuntimeError as _port_err2:
                        print(f"[MIDI] Abort — device still unavailable after retry: {_port_err2}")
                        self.use_mido = False
                        return

                if self.dual_mode:
                    try:
                        self.outport_sec = self._open_port_by_name(self.output_name_sec, port_index=1)
                    except:
                        self.outport_sec = None

                if not self.outport:
                    self.use_mido = False
                    return

                self._send_gm_reset()

                midi = MidiFile(self.midi_path, clip=True) if not self.midi_bytes \
                    else MidiFile(file=io.BytesIO(self.midi_bytes), clip=True)
                ticks_per_beat = getattr(midi, 'ticks_per_beat', 480)
                all_events = []
                for track in midi.tracks:
                    abs_tick = 0
                    current_track_port = 0
                    for msg in track:
                        abs_tick += msg.time
                        if msg.type == 'midi_port': current_track_port = msg.port
                        if self.dual_mode or self.bassmidi_mode:
                            target_port = current_track_port % 2
                        else:
                            target_port = 0
                        all_events.append((abs_tick, msg, target_port))

                all_events.sort(key=lambda x: x[0])

                real_time_events = []
                current_tempo = 500000
                current_abs_time_sec = 0.0
                last_abs_tick = 0

                for abs_tick, msg, port_idx in all_events:
                    delta_ticks = abs_tick - last_abs_tick
                    if delta_ticks > 0:
                        delta_sec = mido.tick2second(delta_ticks, ticks_per_beat, current_tempo)
                        current_abs_time_sec += delta_sec
                        last_abs_tick = abs_tick
                    if msg.type == 'set_tempo': current_tempo = msg.tempo

                    real_time_events.append((current_abs_time_sec, abs_tick, msg, port_idx))

                scheduled = real_time_events

                if scheduled:
                    idx = 0
                    count = len(scheduled)
                    self.set_volume(self.current_master_vol)

                    self.ticks_per_beat = ticks_per_beat
                    self._last_tempo_event = (0.0, 0, 500000)

                    with self._playback_lock:
                        self.start_time_anchor = time.perf_counter()
                        self.playback_time_ms = 0.0

                    while idx < count and not self._stop_event.is_set():
                        if self._pause_event.is_set():
                            pause_start_sys_time = time.perf_counter()
                            while self._pause_event.is_set() and not self._stop_event.is_set():
                                time.sleep(0.01)
                            pause_duration = time.perf_counter() - pause_start_sys_time
                            with self._playback_lock:
                                self.start_time_anchor += pause_duration
                            continue

                        now = time.perf_counter()
                        with self._playback_lock:
                            elapsed_real = now - self.start_time_anchor
                            target_song_time = elapsed_real * self._speed_factor
                            self.playback_time_ms = max(0.0, target_song_time * 1000.0)

                            last_t, last_tk, last_tmp = self._last_tempo_event
                            if target_song_time >= last_t:
                                d_sec = target_song_time - last_t
                                tps = getattr(self, 'ticks_per_beat', 480) * 1000000.0 / last_tmp
                                extrapolated_tick = int(last_tk + (d_sec * tps))

                                if not hasattr(self, 'display_tick'):
                                    self.display_tick = 0

                                if extrapolated_tick < self.display_tick and abs(
                                        self.display_tick - extrapolated_tick) < (
                                        getattr(self, 'ticks_per_beat', 480) * 2):
                                    self.current_tick = self.display_tick
                                else:
                                    self.display_tick = extrapolated_tick
                                    self.current_tick = extrapolated_tick

                            current_transpose = self._safe_transpose
                            current_muted = self._safe_muted
                            current_is_drum = self._safe_is_drum
                            current_speed = self._speed_factor
                            current_melody_lvl = self.melody_level

                        event_time, event_tick, msg_original, target_port_idx = scheduled[idx]

                        if target_song_time < event_time:
                            diff = event_time - target_song_time
                            sleep_duration = diff / current_speed if current_speed > 0 else 0.01
                            time.sleep(min(0.01, max(0.0, sleep_duration)))
                            continue

                        if target_port_idx == 1 and not self.outport_sec:
                            target_port_idx = 0

                        should_send = True
                        msg_to_send = msg_original

                        if not getattr(msg_original, 'is_meta', False):
                            ch = getattr(msg_original, 'channel', None)
                            if ch is not None:
                                global_idx = (target_port_idx * 16) + ch
                                global_idx = max(0, min(31, global_idx))
                                if current_muted[global_idx]: should_send = False

                                if should_send:
                                    is_drum = current_is_drum[global_idx]
                                    if msg_original.type in ('note_on', 'note_off') and not is_drum:
                                        try:
                                            note = msg_original.note + current_transpose
                                            note = max(0, min(127, note))
                                            msg_to_send = msg_original.copy(note=note)
                                        except:
                                            pass

                                if should_send and msg_original.type == 'control_change' and msg_original.control == 7:
                                    self.channel_real_volumes[global_idx] = msg_original.value
                                    master_scale = self.current_master_vol / 100.0
                                    if global_idx == self.melody_channel_idx:
                                        melody_scale = current_melody_lvl / 8.0
                                        final_vol = int(melody_scale * master_scale * 127)
                                        msg_to_send = msg_original.copy(value=final_vol)
                                    else:
                                        original_vol = msg_original.value
                                        final_vol = int(original_vol * master_scale)
                                        msg_to_send = msg_original.copy(value=final_vol)

                                if should_send and msg_original.type == 'control_change' and msg_original.control == 11:
                                    self.channel_real_expression[global_idx] = msg_original.value

                            if should_send:
                                if msg_to_send.type == 'program_change':
                                    try:
                                        self.current_programs[global_idx] = msg_to_send.program
                                    except:
                                        pass

                                self._send_message_safe(msg_to_send, target_port_idx)

                                if hasattr(msg_to_send, 'note'):
                                    if msg_to_send.type == 'note_on' and msg_to_send.velocity > 0:
                                        self._register_note_on(global_idx, msg_to_send.note)
                                    elif msg_to_send.type == 'note_off' or (
                                            msg_to_send.type == 'note_on' and msg_to_send.velocity == 0):
                                        self._register_note_off(global_idx, msg_to_send.note)

                        # --- FIX: THESE MUST BE OUTSIDE THE MESSAGE CHECKS ---
                        # --- REMOTE UPGRADE: STORE CUMULATIVE TICK & TEMPO ---
                        if getattr(msg_original, 'type', '') == 'set_tempo':
                            self._last_tempo_event = (event_time, event_tick, msg_original.tempo)

                        # Fallback store, but extrapolation above overrides this seamlessly
                        self.current_tick = event_tick

                        # --- FIX: THIS WAS PREVIOUSLY INDENTED TOO FAR, CAUSING AN INFINITE LOOP ---
                        idx += 1

                    if not self._stop_event.is_set():
                        self._natural_end = True

            except Exception as e:
                print(f"MIDI Playback Error: {e}")
            finally:
                if self._natural_end and not self._skip_tail_wait:
                    time.sleep(1.5)
                _was_faded = self._stop_event.is_set() and not self._natural_end
                self.reset_midi_output(skip_volume_restore=_was_faded)
                if self._gs_reset_on_finish:
                    self._send_gs_reset()
                elif self._stop_event.is_set():
                    # User hit Stop / Next: put the synth back to a clean
                    # GM + GS state (volumes, reverb/chorus, patches, drum
                    # maps). Done here, on the playback thread, right before
                    # the port closes, so no late note/CC can land after it.
                    self.send_gm_gs_reset()
                if self.outport: self.outport.close()
                if self.outport_sec: self.outport_sec.close()
                self.outport = None
                self.outport_sec = None

    def update_safe_state(self, muted, is_drum):
        with self._playback_lock:
            self._safe_muted = list(muted) + [False] * (32 - len(muted))
            self._safe_is_drum = list(is_drum) + [False] * (32 - len(is_drum))

    def update_safe_transpose(self, transpose, send_notes_off):
        transpose_changed = False
        with self._playback_lock:
            if self._safe_transpose != transpose:
                self._safe_transpose = transpose
                transpose_changed = True
        if transpose_changed and send_notes_off:
            self.reset_midi_output()

    def _open_port_by_name(self, name, port_index=0, _allow_fallback=True):
        if name == "Soundfont (BASSMIDI) Port 0":
            try:
                from megaoke.media.bassmidi import open_bassmidi_port
                port = open_bassmidi_port(port_index=0)
                print("[MIDI] Using BASSMIDI Port 0 (stream 0, ch 1-16).")
                return port
            except Exception as e:
                print(f"[MIDI] BASSMIDI Port 0 open failed: {e}")
                return mido.open_output()

        if name == "Soundfont (BASSMIDI) Port 1":
            try:
                from megaoke.media.bassmidi import open_bassmidi_port
                port = open_bassmidi_port(port_index=1)
                print("[MIDI] Using BASSMIDI Port 1 (stream 1, ch 17-32).")
                return port
            except Exception as e:
                print(f"[MIDI] BASSMIDI Port 1 open failed: {e}")
                return mido.open_output()

        if name in ("BASSMIDI", "Soundfont (BASSMIDI)"):
            try:
                from megaoke.media.bassmidi import open_bassmidi_port
                port = open_bassmidi_port(port_index=0)
                print("[MIDI] Using BASSMIDI (legacy name → Port 0).")
                return port
            except Exception as e:
                print(f"[MIDI] BASSMIDI open failed: {e}")
                return mido.open_output()

        if not name or name == "Default":
            return mido.open_output()
        try:
            available = mido.get_output_names()
            exact = next((n for n in available if n == name), None)
            if exact: return mido.open_output(exact)
            partial = next((n for n in available if name in n), None)
            if partial: return mido.open_output(partial)
        except Exception:
            pass
        try:
            return mido.open_output(name)
        except Exception:
            pass
        try:
            available_names = mido.get_output_names()
        except Exception:
            available_names = []

        # The saved device may be gone: a loopMIDI port removed with its driver,
        # an 88emu input on a machine where the emulator is not running, or a
        # settings file copied from another PC. Fall back to the built-in
        # soundfont synth instead of failing the song.
        if _allow_fallback:
            fallback, changed = resolve_output_name(name, available_names, port_index)
            if changed and fallback:
                print(f"[MIDI] '{name}' is unavailable - falling back to '{fallback}'")
                try:
                    return self._open_port_by_name(fallback, port_index, _allow_fallback=False)
                except Exception as exc:
                    print(f"[MIDI] Fallback '{fallback}' failed too: {exc}")

        raise RuntimeError(
            f"[MIDI] Device '{name}' not found. Available: {available_names}"
        )

    def pause(self):
        self._pause_event.set()
        try:
            if self.use_mido and self.outport: self.reset_midi_output()
        except Exception:
            pass

    def resume(self):
        self._pause_event.clear()

    def stop(self):
        self._stop_event.set()
        self._pause_event.clear()

    def stop_and_join(self, timeout: float = 2.0):
        self.stop()
        if self.is_alive():
            self.join(timeout=timeout)

    def is_paused(self) -> bool:
        return self._pause_event.is_set()

    def fade_out(self, duration_ms=800, steps=16):
        if not self.is_alive():
            return

        def _do_fade():
            step_sleep = (duration_ms / 1000.0) / steps
            start_vol = self.current_master_vol
            for i in range(steps, 0, -1):
                if self._stop_event.is_set():
                    break
                fade_vol = int(start_vol * (i / steps))
                master_scale = fade_vol / 100.0
                with self._playback_lock:
                    melody_ch_idx = self.melody_channel_idx
                    melody_scale = self.melody_level / 8.0
                for port_idx, port in enumerate([self.outport, self.outport_sec]):
                    if not port: continue
                    offset = 16 * port_idx
                    for ch in range(16):
                        global_ch = offset + ch
                        if global_ch == melody_ch_idx:
                            scaled_vol = int(melody_scale * master_scale * 127)
                        else:
                            original_vol = self.channel_real_volumes[global_ch]
                            scaled_vol = int(original_vol * master_scale)
                        try:
                            port.send(Message('control_change', channel=ch, control=7, value=scaled_vol))
                        except:
                            pass
                time.sleep(step_sleep)

        t = threading.Thread(target=_do_fade, daemon=True, name="MidiFadeOut")
        t.start()


# -----------------------
# MP3 Player (VLC Based)
# -----------------------
class MP3Player(QObject):
    def __new__(cls):
        from megaoke.media.capabilities import vlc_usable
        if not vlc_usable():
            from megaoke.media.qt_media import QtAudioPlayer
            return QtAudioPlayer()
        return super().__new__(cls)

    def __init__(self):
        super().__init__()
        args = [
            "--audio-time-stretch",
            "--audio-filter=scaletempo"
        ]
        self.vlc_instance = vlc.Instance(" ".join(args))
        self.player = self.vlc_instance.media_player_new()

        self.player.audio_set_mute(False)
        self.player.audio_set_volume(100)

        self.playback_time_ms = 0.0
        self.last_sys_time = 0.0
        self.last_reported_time = 0.0
        self._playback_lock = threading.Lock()

        self.position_timer = QTimer()
        self.position_timer.setInterval(15)
        self.position_timer.timeout.connect(self._update_position)

        self.channel_mode = "STEREO"
        self.current_volume = 100
        self.playback_rate = 1.0

    def set_rate(self, rate):
        with self._playback_lock:
            now = time.perf_counter()
            elapsed_ms = (now - self.last_sys_time) * 1000.0 * self.playback_rate
            self.playback_time_ms += elapsed_ms
            self.last_sys_time = now

            self.playback_rate = rate
            self.player.set_rate(rate)

    def set_transpose(self, semitones):
        self.player.set_rate(self.playback_rate)

    def _update_position(self):
        if self.player.is_playing():
            t = self.player.get_time()
            if t >= 0:
                with self._playback_lock:
                    if float(t) > self.playback_time_ms:
                        self.playback_time_ms = float(t)
                        self.last_sys_time = time.perf_counter()

    def get_interpolated_ms(self):
        with self._playback_lock:
            state = self.player.get_state()
            if state not in [vlc.State.Playing]:
                return self.playback_time_ms

            now = time.perf_counter()
            elapsed_ms = (now - self.last_sys_time) * 1000.0 * self.playback_rate

            if elapsed_ms > 600: elapsed_ms = 600

            calculated_time = self.playback_time_ms + elapsed_ms

            if calculated_time < self.last_reported_time:
                calculated_time = self.last_reported_time + 1.0

            self.last_reported_time = calculated_time
            return calculated_time

    def load(self, file_path):
        self.stop()
        if not os.path.exists(file_path): return
        media = self.vlc_instance.media_new(file_path)
        self.player.set_media(media)
        self.player.audio_set_mute(False)
        self.setVolume(self.current_volume)
        self.set_channel_mode(self.channel_mode)

    def play(self):
        self.player.audio_set_mute(False)
        self.player.play()
        self.setVolume(self.current_volume)
        self.last_sys_time = time.perf_counter()
        self.position_timer.start()

    def setVolume(self, vol):
        self.current_volume = vol
        self.player.audio_set_mute(False)
        self.player.audio_set_volume(int(vol))

    def pause(self):
        self.player.set_pause(1)
        self.position_timer.stop()

    def stop(self):
        self.player.stop()
        self.position_timer.stop()
        with self._playback_lock:
            self.playback_time_ms = 0.0
            self.last_reported_time = 0.0

    def release(self):
        if getattr(self, '_released_native', False):
            return
        self._released_native = True
        self.position_timer.stop()
        self.player.stop()
        self.player.release()
        self.vlc_instance.release()

    def set_channel_mode(self, mode):
        self.channel_mode = mode
        val = 1
        if mode == "LEFT":
            val = 3
        elif mode == "RIGHT":
            val = 4
        elif mode == "STEREO":
            val = 1
        elif mode == "MIXED":
            val = 2

        if hasattr(self.player, 'audio_output_set_channel'):
            try:
                self.player.audio_output_set_channel(val)
                return
            except Exception:
                pass

        if hasattr(vlc, 'libvlc_audio_output_set_channel'):
            try:
                vlc.libvlc_audio_output_set_channel(self.player, val)
                return
            except Exception:
                pass

        if hasattr(self.player, 'audio_set_channel'):
            try:
                self.player.audio_set_channel(val)
                return
            except Exception:
                pass

        print(f"Warning: Could not set channel mode '{mode}' - Function not found in VLC binding.")

    def mediaStatus(self):
        state = self.player.get_state()
        if state == vlc.State.Ended:
            return QMediaPlayer.EndOfMedia
        elif state == vlc.State.Playing or state == vlc.State.Paused:
            return QMediaPlayer.BufferedMedia
        return QMediaPlayer.NoMedia

    def is_playing(self) -> bool:
        """True while media is actually playing.

        KaraokeApp._is_song_playing() has always called this; it was missing
        here and raised AttributeError whenever an MP3 was loaded.
        """
        try:
            return self.player.get_state() == vlc.State.Playing
        except Exception:
            return False

    def is_finished(self) -> bool:
        """True once playback has ended, been stopped, or failed.

        Used by polling call sites (music box) so they do not have to import
        the VLC binding just to inspect a state enum.
        """
        try:
            return self.player.get_state() in (
                vlc.State.Ended, vlc.State.Stopped, vlc.State.Error,
            )
        except Exception:
            return True

    @property
    def media_player(self):
        return self

    def duration(self):
        return self.player.get_length()

    def position(self):
        return self.player.get_time()

    def set_position(self, pos_ms):
        self.player.set_time(int(pos_ms))
        with self._playback_lock:
            self.playback_time_ms = float(pos_ms)


# -----------------------
# MIDI SFX Player
# -----------------------
class MidiSFXPlayer(QObject):
    _finished_requested = pyqtSignal(object)

    def __init__(self):
        super().__init__()
        self._thread: Optional[MidiPlayerThread] = None
        self._watchers = []
        self._lock = threading.Lock()
        self._finished_requested.connect(self._invoke_finished_callback, Qt.QueuedConnection)

    @pyqtSlot(object)
    def _invoke_finished_callback(self, callback):
        if callback:
            callback()

    def play(self, midi_path: str = None, output_name: str = "Default",
             volume: int = 100, on_finished=None, midi_bytes: bytes = None,
             main_player_thread=None, gs_reset_after: bool = False):
        self.stop()

        if not HAVE_MIDO:
            print("[MidiSFXPlayer] mido not available, skipping.")
            if on_finished:
                on_finished()
            return

        if midi_bytes:
            t = MidiPlayerThread(
                midi_path=None,
                parsed=None,
                use_mido=True,
                output_name=output_name,
                midi_bytes=midi_bytes,
            )
        else:
            if not midi_path or not os.path.exists(midi_path):
                print(f"[MidiSFXPlayer] File not found: {midi_path}")
                if on_finished:
                    on_finished()
                return
            t = MidiPlayerThread(
                midi_path,
                parsed=None,
                use_mido=True,
                output_name=output_name,
            )
        t.set_volume(volume)
        t._skip_tail_wait = True
        t._gs_reset_on_finish = bool(gs_reset_after)

        with self._lock:
            self._thread = t

        t.start()
        t.resume()

        import weakref
        t_ref = weakref.ref(t)
        main_ref = weakref.ref(main_player_thread) if main_player_thread else None

        def _watcher():
            obj = t_ref()
            if obj:
                try:
                    obj.join()
                except RuntimeError:
                    pass

            if main_ref:
                main = main_ref()
                if main and main.is_alive() and main.outport and not main.outport.closed:
                    try:
                        master_scale = main.current_master_vol / 100.0
                        for ch in range(16):
                            if ch == main.melody_channel_idx:
                                continue
                            real_vol = main.channel_real_volumes[ch] if ch < len(main.channel_real_volumes) else 100
                            scaled_vol = int(real_vol * master_scale)
                            main.outport.send(Message('control_change', channel=ch, control=7, value=scaled_vol))
                        for ch in range(16):
                            prog = main.current_programs[ch] if ch < len(main.current_programs) else 0
                            main.outport.send(Message('program_change', channel=ch, program=prog))
                    except Exception as e:
                        print(f"[MidiSFXPlayer] Post-SFX restore error: {e}")

            if on_finished:
                try:
                    self._finished_requested.emit(on_finished)
                except Exception:
                    on_finished()

        watcher = threading.Thread(target=_watcher, daemon=True, name="MidiSFX-Watcher")
        self._watchers = [w for w in self._watchers if w.is_alive()]
        self._watchers.append(watcher)
        watcher.start()

    def stop(self):
        with self._lock:
            t = self._thread
            self._thread = None
        if t and t.is_alive():
            t.stop_and_join(timeout=2.0)

    def is_playing(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()