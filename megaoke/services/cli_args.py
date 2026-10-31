from megaoke.core.session_cache import create_session_cache
"""
cli_args.py — MegaOke Command-Line Interface
=============================================
Parses sys.argv before the QApplication/GUI is created and either:
  a) dispatches a remote-control command to a running instance via a
     lightweight IPC socket (port 17171 by default), or
  b) returns the parsed args so main() can apply flags at startup.

Available arguments:
    -playsong <number>      Play the song with that code
    -pause                  Toggle pause
    -stop                   Stop playback
    -next                   Skip to next song
    -rsv <number>           Reserve (queue) a song
    -1rsv <number>          First-reserve (priority-queue) a song
    -logs --on              Enable in-app logging
    -logs --off             Disable in-app logging
    -clear                  Clear in-app RAM cache (session temp files)
    -keydn                  Transpose key down
    -keyup                  Transpose key up
    -temdn                  Tempo down
    -temup                  Tempo up
    -mel                    Toggle melody
    -link                   Toggle Smart Link server
    -kill                   Kill the running app session

IPC design
----------
The main app starts a tiny asyncio TCP server on 127.0.0.1:17171 when it
loads.  A second invocation with any of the above flags sends a JSON packet
to that server and exits immediately (the GUI is never created).

If no running instance is detected the flags are stored in `parsed_args`
and applied after the main window is created (useful for -logs --on at
startup, for example).
"""

import sys
import json
import socket
import os

IPC_HOST = "127.0.0.1"
IPC_PORT = 17171
IPC_TIMEOUT = 1.5          # seconds to wait for a running instance


# ---------------------------------------------------------------------------
# Argument Parser
# ---------------------------------------------------------------------------

def _parse_argv(argv):
    """
    Returns a dict of {command: value_or_True}.
    Unknown tokens are ignored so the caller can still launch normally.
    """
    args = {}
    i = 0
    while i < len(argv):
        tok = argv[i].lower()

        if tok == "-playsong" and i + 1 < len(argv):
            args["playsong"] = argv[i + 1]
            i += 2
        elif tok == "-pause":
            args["pause"] = True
            i += 1
        elif tok == "-stop":
            args["stop"] = True
            i += 1
        elif tok == "-next":
            args["next"] = True
            i += 1
        elif tok == "-rsv" and i + 1 < len(argv):
            args["rsv"] = argv[i + 1]
            i += 2
        elif tok == "-1rsv" and i + 1 < len(argv):
            args["1rsv"] = argv[i + 1]
            i += 2
        elif tok == "-logs" and i + 1 < len(argv):
            flag = argv[i + 1].lower()
            if flag in ("--on", "on"):
                args["logs"] = "on"
            elif flag in ("--off", "off"):
                args["logs"] = "off"
            i += 2
        elif tok == "-clear":
            args["clear"] = True
            i += 1
        elif tok == "-keydn":
            args["keydn"] = True
            i += 1
        elif tok == "-keyup":
            args["keyup"] = True
            i += 1
        elif tok == "-temdn":
            args["temdn"] = True
            i += 1
        elif tok == "-temup":
            args["temup"] = True
            i += 1
        elif tok == "-mel":
            args["mel"] = True
            i += 1
        elif tok == "-link":
            args["link"] = True
            i += 1
        elif tok == "-kill":
            args["kill"] = True
            i += 1
        else:
            i += 1

    return args


# ---------------------------------------------------------------------------
# IPC — send to running instance
# ---------------------------------------------------------------------------

def _send_ipc(command_dict: dict) -> bool:
    """
    Try to send a JSON command to the running MegaOke IPC server.
    Returns True if the server acknowledged, False if no instance found.
    """
    try:
        with socket.create_connection((IPC_HOST, IPC_PORT), timeout=IPC_TIMEOUT) as s:
            payload = json.dumps(command_dict).encode("utf-8")
            s.sendall(payload + b"\n")
            # Wait for a tiny ack (optional — keeps the socket open long enough)
            s.recv(64)
        return True
    except (ConnectionRefusedError, TimeoutError, OSError):
        return False


# ---------------------------------------------------------------------------
# IPC — server (runs inside the main app)
# ---------------------------------------------------------------------------

def start_ipc_server(main_window):
    """
    Starts a background IPC listener using a QThread so it integrates with
    the Qt event loop.  Call this once from KaraokeApp.__init__() or after
    the main window is created.
    """
    import threading
    from PyQt5.QtCore import QObject, pyqtSignal, Qt, pyqtSlot
    class Dispatcher(QObject):
        received = pyqtSignal(object)
        def __init__(self, parent):
            super().__init__(parent)
            self.received.connect(self.apply, Qt.QueuedConnection)
        @pyqtSlot(object)
        def apply(self, command):
            if not getattr(main_window, '_closing', False):
                apply_args_to_window(main_window, command)
    main_window._ipc_dispatcher = Dispatcher(main_window)

    def _server_loop():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
                srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                srv.bind((IPC_HOST, IPC_PORT))
                srv.listen(5)
                srv.settimeout(1.0)
                while getattr(main_window, "_ipc_running", True):
                    try:
                        conn, _ = srv.accept()
                    except socket.timeout:
                        continue
                    with conn:
                        conn.settimeout(1.0)
                        try:
                            data = b""
                            while not data.endswith(b"\n"):
                                chunk = conn.recv(4096)
                                if not chunk:
                                    break
                                data += chunk
                            cmd = json.loads(data.strip().decode("utf-8"))
                            conn.sendall(b"ok\n")
                        except Exception:
                            cmd = {}
                    if cmd:
                        _dispatch_ipc_on_main_thread(main_window, cmd)
        except Exception as e:
            print(f"[IPC] Server error: {e}")

    main_window._ipc_running = True
    t = threading.Thread(target=_server_loop, daemon=True, name="IPC-Server")
    main_window._ipc_thread = t
    t.start()


def _dispatch_ipc_on_main_thread(main_window, cmd: dict):
    """
    Route the IPC command back onto the Qt main thread via QTimer.singleShot.
    """
    dispatcher = getattr(main_window, '_ipc_dispatcher', None)
    if dispatcher is not None and not getattr(main_window, '_closing', False):
        dispatcher.received.emit(cmd)


# ---------------------------------------------------------------------------
# Apply parsed args to the main window (works for both IPC and startup)
# ---------------------------------------------------------------------------

def apply_args_to_window(win, args: dict):
    """
    Translate parsed CLI arguments into actual KaraokeApp method calls.
    `win` is the KaraokeApp instance.
    """
    from megaoke.services.diagnostics import app_logger

    if "kill" in args:
        app_logger.log("[CLI] -kill received → exiting")
        win.close()
        return

    if "playsong" in args:
        code = str(args["playsong"])
        app_logger.log(f"[CLI] -playsong {code}")
        win.play_song_by_code(code)

    if "pause" in args:
        app_logger.log("[CLI] -pause")
        win.on_play_pause()

    if "stop" in args:
        app_logger.log("[CLI] -stop")
        win.on_stop(reset_ui=True, with_fadeout=True)

    if "next" in args:
        app_logger.log("[CLI] -next")
        win._on_next_with_fadeout()

    if "rsv" in args:
        code = str(args["rsv"])
        app_logger.log(f"[CLI] -rsv {code}")
        win.reserve_song(code)

    if "1rsv" in args:
        code = str(args["1rsv"])
        app_logger.log(f"[CLI] -1rsv {code}")
        win.reserve_song_first(code)

    if "logs" in args:
        state = args["logs"] == "on"
        app_logger.set_enabled(state)
        app_logger.log(f"[CLI] -logs {'--on' if state else '--off'}")

    if "clear" in args:
        app_logger.log("[CLI] -clear → clearing session temp dir")
        _do_clear_cache(win)

    if "keydn" in args:
        app_logger.log("[CLI] -keydn")
        win.on_transpose_down()

    if "keyup" in args:
        app_logger.log("[CLI] -keyup")
        win.on_transpose_up()

    if "temdn" in args:
        app_logger.log("[CLI] -temdn")
        _change_tempo(win, -1)

    if "temup" in args:
        app_logger.log("[CLI] -temup")
        _change_tempo(win, +1)

    if "mel" in args:
        app_logger.log("[CLI] -mel")
        _toggle_melody(win)

    if "link" in args:
        app_logger.log("[CLI] -link")
        _toggle_smart_link(win)


# ---------------------------------------------------------------------------
# Helper sub-actions
# ---------------------------------------------------------------------------

def _do_clear_cache(win):
    import shutil, tempfile
    # Replace session_temp_dir with a fresh one
    old = getattr(win, "session_temp_dir", None)
    if old and os.path.exists(old):
        try:
            shutil.rmtree(old)
        except Exception as e:
            print(f"[CLI] Cache clear error: {e}")
    win.session_temp_dir = create_session_cache()
    win.temp_midi_path   = os.path.join(win.session_temp_dir, "mgoka.dat")
    win.temp_mp3_path    = os.path.join(win.session_temp_dir, "mgokb.dat")
    win.temp_guide_path  = os.path.join(win.session_temp_dir, "mgokc.dat")
    win.log_to_status("Cache cleared.")


def _change_tempo(win, direction: int):
    new_idx = win.current_tempo_idx + direction
    new_idx = max(-8, min(8, new_idx))
    win.current_tempo_idx = new_idx
    ratio = 1.0 + (new_idx * 0.05)
    ratio = max(0.05, ratio)
    if win.player_thread:
        win.player_thread.set_tempo_ratio(ratio)
    if win.mp3_player:
        win.mp3_player.set_rate(ratio)
    win.painter.trigger_overlay("TEMPO", new_idx, -8, 8)


def _toggle_melody(win):
    if win.current_melody_level >= 8:
        win.current_melody_level = 0
    else:
        win.current_melody_level += 1
    if win.player_thread:
        win.player_thread.set_melody_level(win.current_melody_level)
    win.painter.trigger_overlay("MELODY", win.current_melody_level, 0, 8)


def _toggle_smart_link(win):
    is_running = (win.remote_thread is not None and win.remote_thread.isRunning())
    if is_running:
        win.stop_remote_server()
        win.settings["enable_remote_server"] = False
        win.settings["show_smart_link"] = False
        win.painter.set_show_smart_link(False)
        win.painter.trigger_overlay("LINK", "SMART LINK OFF", 0, 0)
        win.log_to_status("Smart Link disabled.")
    else:
        win.settings["enable_remote_server"] = True
        win.settings["show_smart_link"] = True
        win.init_remote_server()
        win.painter.set_show_smart_link(True)
        win.painter.trigger_overlay("LINK", "SMART LINK ON", 0, 0)
        win.log_to_status("Smart Link enabled.")
    win.save_config()


# ---------------------------------------------------------------------------
# Entry point: call this early in main() before creating QApplication
# ---------------------------------------------------------------------------

def handle_cli():
    """
    Parse sys.argv[1:].
    • If CLI flags are present AND a running instance is found → send IPC, sys.exit(0).
    • Otherwise return the dict so the caller can apply flags after window creation.
    """
    argv = sys.argv[1:]
    args = _parse_argv(argv)

    if not args:
        return {}           # Normal startup — nothing to do

    # Try to forward to a running instance
    if _send_ipc(args):
        print(f"[CLI] Command forwarded to running instance: {args}")
        sys.exit(0)

    # No running instance → caller will apply args after window creation
    print(f"[CLI] No running instance. Args will apply at startup: {args}")
    return args
