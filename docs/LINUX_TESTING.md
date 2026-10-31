# Linux and Kali WSL testing

Verified on 2026-11-01 with Kali WSL2, WSLg display/audio, Linux x86-64,
CPython 3.11.18, and a separate virtual environment. Playback runs inside the
Python app; no separate media player, synthesizer application, or virtual MIDI
router was installed.

## Launch the prepared Kali environment

From PowerShell, in this project directory:

```powershell
wsl -d kali-linux -- bash tools/run_linux.sh
```

The launcher uses `~/megaoke-linux-test/venv` and `~/megaoke-linux-test/native`.
Override `MEGAOKE_LINUX_ENV`, `MEGAOKE_PYTHON`, or `MEGAOKE_BASS_LIBRARY_DIR` if
you keep them elsewhere. Linux has its own `~/megaoke.json` and
`~/bassmidi_config.json`; Windows settings are preserved.

The prepared profile points to `/mnt/e/Documents/karaoke_data/xts deluxe` and
uses `/usr/share/sounds/sf2/TimGM6mb.sf2`. Keep the complete song database,
including both its index and MIDI pack.

## Reproduce on a minimal Kali installation

Use a Linux CPython 3.11 virtual environment. Do not reuse the Windows `.venv`.
On rolling Kali, the default system Python can be newer than the supported app
interpreter; keep the app interpreter isolated.

Standard OS GUI/audio libraries are needed on a minimal installation:

```sh
sudo apt-get update
sudo apt-get install --no-install-recommends \
  python3-venv libgl1 libegl1 libglib2.0-0t64 libdbus-1-3 \
  libpulse0 libpulse-mainloop-glib0 libasound2t64 libasound2-plugins \
  libxcb-xinerama0 libxcb-shape0 libxkbcommon-x11-0 libxcb-icccm4 \
  libxcb-image0 libxcb-keysyms1 libxcb-render-util0 libxcb-xfixes0 libxcb-randr0 \
  fonts-dejavu-core libgstreamer1.0-0 libgstreamer-plugins-base1.0-0 \
  gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-libav \
  gstreamer1.0-pulseaudio timgm6mb-soundfont
```

Install `requirements.txt` in the Linux virtual environment. Platform markers
exclude Windows camera packages and choose OpenCV's headless distribution on
Linux. Headless OpenCV still decodes video and captures cameras; PyQt owns the GUI.

For built-in MIDI, place the x86-64 `libbass.so` and `libbassmidi.so` in the
native directory, or beside the app. Obtain the Linux engine libraries from the
[engine vendor](https://www.un4seen.com/bass.html). Select a General MIDI SoundFont
in Setup. The launcher sets the runtime search path and, under WSL only, routes
ALSA through WSLg's existing PulseAudio server using `tools/wsl_alsa.conf`.

## Verification and results

- 270 unit/regression tests passed in native Linux Python, including native WAV
  playback, generated AVI decoding, queue interactions, and shutdown.
- WSLg GUI render/input/close and the real first-use startup checks passed.
- A real 35,157-song index and `megmid` loaded. Song 23131 played on both built-in
  MIDI ports. The probe measured nonzero synthesized audio, an advancing playback
  clock, parsed lyrics, decoded background-video frames, and clean shutdown.
- The same 270 tests passed on Windows after the portability changes.

Run the real-song check with the library environment from `tools/run_linux.sh`:

```sh
python tools/smoke_linux_playback.py /path/to/database --code 23131 \
  --soundfont /usr/share/sounds/sf2/TimGM6mb.sf2
```

This check uses an isolated profile, low synth volume, and a generated background
clip, then exits automatically. It writes its preview under `.pir_tmp/`.

The verified media samples and one library do not establish support for every
encoding. Physical Linux audio hardware, microphone scoring, and external MIDI
devices still need their own checks; this run used WSLg audio/display.
