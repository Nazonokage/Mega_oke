"""Probe: import each third-party module in its own process with a timeout.

Some imports (Qt platform plugins, COM/WMI, libvlc) can hang in a headless
agent session, so each one gets an isolated interpreter and a hard timeout.
"""
import subprocess
import sys

MODULES = [
    "PyQt5.QtWidgets",
    "PyQt5.QtMultimedia",
    "vlc",
    "mido",
    "Crypto.Cipher.AES",
    "cv2",
    "websockets",
    "pygrabber.dshow_graph",
    "wmi",
    "pypinyin",
    "korean_romanizer.romanizer",
    "pykakasi",
    "pytest",
]

CODE = (
    "import sys, importlib\n"
    "m = importlib.import_module(sys.argv[1])\n"
    "print(getattr(m, '__version__', '') or '', flush=True)\n"
)

for mod in MODULES:
    try:
        r = subprocess.run(
            [sys.executable, "-c", CODE, mod],
            capture_output=True,
            text=True,
            timeout=25,
        )
        tail = (r.stderr.strip().splitlines() or [""])[-1][:90]
        status = "OK " if r.returncode == 0 else "ERR"
        print(f"{status} {mod:32} {r.stdout.strip()[:24]:24} {tail}")
    except subprocess.TimeoutExpired:
        print(f"TIMEOUT {mod:32} (no answer in 25s)")
