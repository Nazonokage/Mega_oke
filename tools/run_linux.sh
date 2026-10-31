#!/bin/sh
# Launch from the isolated Linux environment prepared for compatibility testing.
set -eu
task_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
task_env=${MEGAOKE_LINUX_ENV:-"$HOME/megaoke-linux-test"}
task_python=${MEGAOKE_PYTHON:-"$task_env/venv/bin/python"}
if [ ! -x "$task_python" ]; then
    echo 'Set MEGAOKE_PYTHON to the Python executable in your Linux virtual environment.' >&2
    exit 1
fi
export MEGAOKE_BASS_LIBRARY_DIR=${MEGAOKE_BASS_LIBRARY_DIR:-"$task_env/native"}
export LD_LIBRARY_PATH="$MEGAOKE_BASS_LIBRARY_DIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
if [ -n "${WSL_DISTRO_NAME:-}" ]; then
    export ALSA_CONFIG_PATH=${ALSA_CONFIG_PATH:-"$task_root/tools/wsl_alsa.conf"}
    export QT_QPA_PLATFORM=${QT_QPA_PLATFORM:-xcb}
fi
cd "$task_root"
exec "$task_python" -m megaoke "$@"
