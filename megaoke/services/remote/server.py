import asyncio
import json
import socket
import os
import sys
from PyQt5.QtCore import QThread, pyqtSignal, QObject
from megaoke.core.config import IDX_DIR

# --- REMOTE UPGRADE: BINARY PROTOCOL IMPORT ---
try:
    from megaoke.services.remote import protocol as remote_protocol

    HAVE_REMOTE_PROTOCOL = True
except ImportError:
    HAVE_REMOTE_PROTOCOL = False
# ----------------------------------------------

try:
    import websockets

    HAVE_WEBSOCKETS = True
except ImportError:
    HAVE_WEBSOCKETS = False
    print("[Remote] 'websockets' library not found. Remote control disabled.")


class RemoteServerWorker(QObject):
    direct_command = pyqtSignal(str, object)
    log_msg = pyqtSignal(str)

    def __init__(self, host='0.0.0.0'):
        super().__init__()
        self.host = host
        self.port = 48080  # Hardcoded port 48080
        self.loop = None
        self.server = None
        self.clients = set()
        self.running = False
        self.last_state_payload = {}

        # We now store a reference to the parsed song database from RAM
        self.song_database = []

    def send_time_update(self, time_data):
        """
        Slot to handle time updates safely.
        Accepts int (ms) or float (seconds) and formats it for the remote.
        """
        payload = {
            "type": "time",
            "payload": time_data
        }
        self.broadcast_state(payload)

    def set_song_database(self, db_ref):
        """Accepts a reference to the parsed MegaOke song database in RAM."""
        if isinstance(db_ref, list):
            self.song_database = db_ref

    def get_local_ip(self):
        # 1. Standard OS routing approach
        primary_ip = "127.0.0.1"
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            primary_ip = s.getsockname()[0]
            s.close()
        except:
            pass

        # --- REMOTE UPGRADE: SMART IP RANKING (ZERO-DEPENDENCY) ---
        if sys.platform == 'win32':
            try:
                import subprocess
                output = subprocess.check_output("ipconfig", text=True, encoding='cp437', errors='ignore')
                current_adapter = ""
                scored_ips = []

                for line in output.splitlines():
                    line = line.strip()
                    if not line: continue

                    if line.endswith(":") and not ":" in line[:-1]:
                        current_adapter = line[:-1].lower()
                    elif "IPv4 Address" in line or "IP Address" in line:
                        ip = line.split(":")[-1].strip()
                        if ip.startswith("127.") or ip.startswith("169.254."):
                            continue

                        score = 0
                        if "wi-fi" in current_adapter or "wireless" in current_adapter:
                            score += 50
                        if "ethernet" in current_adapter or "local area connection" in current_adapter:
                            score += 40
                        if any(bad in current_adapter for bad in
                               ["virtual", "vmware", "vbox", "hyper-v", "pseudo", "tailscale", "zerotier", "vpn", "tap",
                                "tun"]):
                            score -= 100

                        if ip == primary_ip:
                            score += 100

                        scored_ips.append((score, ip))

                if scored_ips:
                    scored_ips.sort(key=lambda x: x[0], reverse=True)
                    return scored_ips[0][1]
            except Exception:
                pass
                # ----------------------------------------------------------
        return primary_ip

    def start_server(self):
        if not HAVE_WEBSOCKETS:
            return
        if sys.platform == 'win32':
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

        self.running = True
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        local_ip = self.get_local_ip()
        self.log_msg.emit(f"Remote Server: ws://{local_ip}:{self.port}")

        async def runner():
            async with websockets.serve(self.handler, self.host, self.port, ping_interval=10, ping_timeout=5) as server:
                self.server = server
                while self.running:
                    await asyncio.sleep(0.5)

        try:
            self.loop.run_until_complete(runner())
        except OSError as e:
            self.running = False
            self.log_msg.emit(
                f"Remote Server failed to bind port {self.port}: {e}. "
                f"Smart Link is disabled for this session."
            )
        except Exception as e:
            if self.running:
                self.log_msg.emit(f"Remote Server Error: {e}")
        finally:
            pending = asyncio.all_tasks(self.loop)
            self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            self.loop.close()

    async def handler(self, websocket):
        self.clients.add(websocket)
        try:
            await websocket.send(json.dumps({
                "type": "welcome",
                "server": "MegaOke 10.1.67",
                "ip": self.get_local_ip()
            }))

            if self.last_state_payload:
                await websocket.send(json.dumps(self.last_state_payload))

            # --- REMOTE UPGRADE: NOTIFY MAIN APP OF NEW CONNECTION ---
            self.direct_command.emit("client_connected", None)
            # ---------------------------------------------------------

            async for message in websocket:
                await self.process_message(websocket, message)
        except:
            pass
        finally:
            self.clients.remove(websocket)

    async def process_message(self, websocket, message):
        try:
            # --- REMOTE UPGRADE: BINARY OPCODE DECODING ---
            if isinstance(message, bytes):
                if not HAVE_REMOTE_PROTOCOL:
                    print("[Remote] Binary protocol not available; ignored message.")
                    return
                try:
                    decoded = remote_protocol.decode_message(message)
                    self.direct_command.emit(decoded.action, decoded.payload)
                except Exception as e:
                    print(f"[Remote] Binary decode error: {e}")
                return
            # ----------------------------------------------

            data = json.loads(message)
            action = data.get('action')
            payload = data.get('payload') or data.get('code')

            if action == 'get_database':
                await self.send_database_file(websocket)
                return

            self.direct_command.emit(action, payload)
        except Exception as e:
            print(f"[Remote] Process Error: {e}")

    async def send_database_file(self, websocket):
        """
        Translates the RAM song database into the lightweight JSON array
        expected by the JS client, prepends Opcode 9, and sends as binary.
        """
        if not self.song_database:
            self.log_msg.emit("Remote requested DB, but RAM database is empty.")
            await websocket.send(json.dumps({"type": "error", "message": "No DB Loaded"}))
            return

        try:
            mapped_db = []
            for s in self.song_database:
                # Determine display tag
                s_type = s.get('type', '').lower()
                if s_type == 'midi':
                    display_tag = 'MIDI'
                elif s_type in ['mp3', 'vocal', 'unknown', 'user_mp3', 'user_midi']:
                    display_tag = 'VOCAL'
                elif s_type == 'user_mtv':
                    display_tag = 'MTV'
                else:
                    display_tag = ''

                # Format to lightweight dictionary
                mapped_db.append({
                    'c': str(s.get('code', '')),
                    'n': str(s.get('name', 'Unknown')),
                    'a': str(s.get('artistName', '')),
                    't': display_tag
                })

            # Convert to JSON string
            json_str = json.dumps(mapped_db)

            # Encode to bytes and prepend Opcode 9 (\x09)
            binary_payload = b'\x09' + json_str.encode('utf-8')

            # Send the binary packet
            await websocket.send(binary_payload)
            self.log_msg.emit(f"Sent Database to Remote ({len(mapped_db)} songs).")

        except Exception as e:
            self.log_msg.emit(f"Failed to generate DB for remote: {e}")
            await websocket.send(json.dumps({"type": "error", "message": "DB Serialization Error"}))

    def broadcast_state(self, state_dict):
        if not isinstance(state_dict, dict):
            print(f"[Remote Warning] broadcast_state expected dict, got {type(state_dict)}")
            return

        if state_dict.get('type') == 'state_update':
            self.last_state_payload = state_dict

        if self.loop and self.running and self.clients:
            asyncio.run_coroutine_threadsafe(self._broadcast_async(state_dict), self.loop)

    def broadcast_binary(self, buffer: bytes):
        if self.loop and self.running and self.clients:
            asyncio.run_coroutine_threadsafe(self._broadcast_async(buffer), self.loop)

    async def _broadcast_async(self, data):
        if self.clients:
            try:
                if isinstance(data, bytes):
                    msg = data
                else:
                    msg = json.dumps(data)

                await asyncio.gather(*[c.send(msg) for c in self.clients], return_exceptions=True)
            except TypeError as e:
                print(f"[Remote Error] Serialization failed (Data type issue): {e}")
            except Exception as e:
                print(f"[Remote Error] Broadcast failed: {e}")

    def stop(self):
        self.running = False
        if self.loop and not self.loop.is_closed():
            try:
                self.loop.call_soon_threadsafe(self.loop.stop)
            except RuntimeError:
                pass


class RemoteThread(QThread):
    def __init__(self, song_database_ref=None):
        super().__init__()
        # We no longer pass port since it's hardcoded to 48080 inside the worker
        self.worker = RemoteServerWorker()
        if song_database_ref is not None:
            self.worker.set_song_database(song_database_ref)

    def run(self):
        self.worker.start_server()

    def request_stop(self):
        self.worker.stop()

    def stop(self):
        self.request_stop()
        self.wait()