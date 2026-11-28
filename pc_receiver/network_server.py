"""
WifiMic Network Server (WiFi + Bluetooth)
-----------------------------------------
Runs all receivers simultaneously so the user only clicks START RECEIVER once:
1. UDP LAN Auto-Discovery (port 5556): Android app finds the PC automatically on WiFi.
2. UDP Low-Latency Audio Receiver (port 5555): Raw 16-bit PCM packets over WiFi (~15ms).
3. Bluetooth RFCOMM/SPP Audio Receiver (channels 4-6): Wireless 24kHz HD voice with NO WiFi & NO cable.
4. Built-in HTTPS + RFC 6455 WebSocket Server (port 8443): Optional browser fallback via QR code.
"""

import base64
import datetime
import hashlib
import ipaddress
import json
import os
import socket
import ssl
import struct
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional, Tuple


UDP_AUDIO_PORT = 5555
UDP_DISCOVERY_PORT = 5556
WEB_HTTPS_PORT = 8443
BT_CHANNELS = (4, 5, 6)
DISCOVERY_MAGIC = b"WIFIMIC_DISCOVER_V1"
AUDIO_MAGIC = b"WMIC"
BT_AUDIO_MAGIC = b"WMBT"
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def get_bundle_dir() -> Path:
    """Resolve resource folder both in normal Python and PyInstaller --onefile EXE."""
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def get_writable_cert_dir() -> Path:
    """Use a writable user directory for local TLS certificates (safe for PyInstaller EXE)."""
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home())
    return base / "WifiMic" / "certs"


def get_local_lan_ip() -> str:
    """Detect the PC's active WiFi/LAN IPv4 address without needing internet access."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.2)
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass

    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254."):
                return ip
    except Exception:
        pass
    return "127.0.0.1"


def ensure_self_signed_cert(cert_dir: Path, lan_ip: str) -> Tuple[Path, Path]:
    """Generate a fast ECDSA P-256 self-signed TLS certificate for local HTTPS Web Mic mode."""
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path = cert_dir / "wifimic_cert.pem"
    key_path = cert_dir / "wifimic_key.pem"
    ip_stamp = cert_dir / "cert_ip.txt"

    if cert_path.exists() and key_path.exists() and ip_stamp.exists():
        if ip_stamp.read_text(encoding="utf-8").strip() == lan_ip:
            return cert_path, key_path

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, f"WifiMic ({lan_ip})"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "WifiMic Local"),
        ]
    )

    san_entries = [
        x509.DNSName("localhost"),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
    ]
    try:
        san_entries.append(x509.IPAddress(ipaddress.ip_address(lan_ip)))
    except ValueError:
        pass

    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=825))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .sign(key, hashes.SHA256())
    )

    key_path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    ip_stamp.write_text(lan_ip, encoding="utf-8")
    return cert_path, key_path


def _recv_exact(conn: socket.socket, n: int) -> Optional[bytes]:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def compute_ws_accept_key(sec_websocket_key: str) -> str:
    digest = hashlib.sha1((sec_websocket_key.strip() + WS_GUID).encode("utf-8")).digest()
    return base64.b64encode(digest).decode("ascii")


def parse_udp_audio_packet(data: bytes) -> Optional[Tuple[int, int, bytes]]:
    """Parse a WifiMic UDP packet -> (seq, sample_rate, pcm_bytes) or None."""
    if len(data) < 14 or data[:4] != AUDIO_MAGIC:
        return None
    seq, sample_rate = struct.unpack("<II", data[4:12])
    pcm_bytes = data[12:]
    return seq, sample_rate, pcm_bytes


def read_bt_audio_frame(conn: socket.socket) -> Optional[Tuple[int, bytes]]:
    """
    Read one framed Bluetooth PCM chunk from a stream socket:
      4B magic 'WMBT' | 4B uint32 sample_rate | 2B uint16 payload_len | PCM bytes
    Returns (sample_rate, pcm_bytes) or None on EOF/disconnect.
    """
    # Sync to 'WMBT' magic
    magic = _recv_exact(conn, 4)
    if not magic:
        return None
    while magic != BT_AUDIO_MAGIC:
        nxt = _recv_exact(conn, 1)
        if not nxt:
            return None
        magic = magic[1:] + nxt

    meta = _recv_exact(conn, 6)
    if not meta:
        return None
    sample_rate, payload_len = struct.unpack("<IH", meta)
    if payload_len == 0 or payload_len > 32768:
        return None

    pcm = _recv_exact(conn, payload_len)
    if not pcm:
        return None
    return sample_rate, pcm


class WifiMicNetworkServer:
    """Runs WiFi UDP discovery, WiFi UDP audio, Bluetooth RFCOMM audio, and HTTPS/WSS web mic."""

    def __init__(
        self,
        on_audio: Callable[[bytes, int], None],
        on_client_change: Optional[Callable[[bool, str], None]] = None,
        udp_audio_port: int = UDP_AUDIO_PORT,
        udp_discovery_port: int = UDP_DISCOVERY_PORT,
        web_port: int = WEB_HTTPS_PORT,
        web_dir: Optional[Path] = None,
        cert_dir: Optional[Path] = None,
        use_tls: bool = True,
        enable_bluetooth: bool = True,
    ) -> None:
        self.on_audio = on_audio
        self.on_client_change = on_client_change
        self.udp_audio_port = udp_audio_port
        self.udp_discovery_port = udp_discovery_port
        self.web_port = web_port
        self.web_dir = web_dir or (get_bundle_dir() / "web_mic")
        self.cert_dir = cert_dir or get_writable_cert_dir()
        self.use_tls = use_tls
        self.enable_bluetooth = enable_bluetooth

        self.lan_ip = get_local_lan_ip()
        self.pc_name = socket.gethostname()

        self._stop_event = threading.Event()
        self._threads: list[threading.Thread] = []
        self._sockets: list[socket.socket] = []

        self._client_connected = False
        self._client_label = ""
        self._last_audio_time = 0.0
        self._last_udp_seq: Optional[int] = None
        self.packets_received = 0
        self.packets_dropped = 0

        self.web_enabled = False
        self.web_error: Optional[str] = None
        self.bt_enabled = False
        self.bt_channel: Optional[int] = None
        self.bt_status = "Starting..."

    @property
    def web_url(self) -> str:
        scheme = "https" if self.use_tls else "http"
        return f"{scheme}://{self.lan_ip}:{self.web_port}"

    def start(self) -> None:
        self._stop_event.clear()
        self.lan_ip = get_local_lan_ip()
        self.packets_received = 0
        self.packets_dropped = 0
        self._last_udp_seq = None

        self._start_thread(self._run_discovery_server, "WifiMic-Discovery")
        self._start_thread(self._run_udp_audio_server, "WifiMic-UDP-Audio")
        self._start_thread(self._run_web_server, "WifiMic-WebMic")
        if self.enable_bluetooth:
            self._start_thread(self._run_bluetooth_server, "WifiMic-Bluetooth")
        else:
            self.bt_enabled = False
            self.bt_status = "Disabled"
        self._start_thread(self._run_watchdog, "WifiMic-Watchdog")

    def stop(self) -> None:
        self._stop_event.set()
        for s in list(self._sockets):
            try:
                s.close()
            except Exception:
                pass
        self._sockets.clear()
        for t in self._threads:
            t.join(timeout=1.0)
        self._threads.clear()
        self.bt_enabled = False
        self.bt_channel = None
        self.bt_status = "Stopped"
        self._set_client_state(False, "")

    def _start_thread(self, target, name: str) -> None:
        t = threading.Thread(target=target, name=name, daemon=True)
        t.start()
        self._threads.append(t)

    def _set_client_state(self, connected: bool, label: str) -> None:
        if connected != self._client_connected or label != self._client_label:
            self._client_connected = connected
            self._client_label = label
            if self.on_client_change:
                try:
                    self.on_client_change(connected, label)
                except Exception:
                    pass

    def _run_watchdog(self) -> None:
        while not self._stop_event.is_set():
            if self._client_connected and (time.monotonic() - self._last_audio_time) > 2.5:
                self._set_client_state(False, "")
                self._last_udp_seq = None
            self._stop_event.wait(0.5)

    def _run_bluetooth_server(self) -> None:
        """Native Windows/Linux Bluetooth RFCOMM audio receiver (no extra drivers needed)."""
        if not hasattr(socket, "AF_BLUETOOTH") or not hasattr(socket, "BTPROTO_RFCOMM"):
            self.bt_enabled = False
            self.bt_status = "Not supported on this Python build"
            return

        srv = None
        bound_channel = None
        last_err = None

        for ch in BT_CHANNELS:
            try:
                s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
                s.bind(("00:00:00:00:00:00", ch))
                s.listen(1)
                srv = s
                bound_channel = ch
                break
            except OSError as exc:
                last_err = exc
                try:
                    s.close()
                except Exception:
                    pass

        if srv is None:
            self.bt_enabled = False
            self.bt_status = f"Bluetooth off/unavailable ({last_err})"
            return

        srv.settimeout(0.6)
        self._sockets.append(srv)
        self.bt_enabled = True
        self.bt_channel = bound_channel
        self.bt_status = f"Ready (RFCOMM Ch {bound_channel})"

        while not self._stop_event.is_set():
            try:
                client, addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            peer = str(addr[0]) if isinstance(addr, tuple) and addr else "Phone"
            self._handle_bt_client(client, peer)

    def _handle_bt_client(self, conn: socket.socket, peer: str) -> None:
        try:
            conn.settimeout(1.5)
            self._last_audio_time = time.monotonic()
            self._set_client_state(True, f"Android Bluetooth ({peer})")

            while not self._stop_event.is_set():
                try:
                    frame = read_bt_audio_frame(conn)
                except socket.timeout:
                    continue
                except OSError:
                    break

                if frame is None:
                    break

                sample_rate, pcm_bytes = frame
                self.packets_received += 1
                self._last_audio_time = time.monotonic()
                self._set_client_state(True, f"Android Bluetooth ({peer})")
                self.on_audio(pcm_bytes, sample_rate)
        finally:
            try:
                conn.close()
            except Exception:
                pass
            self._set_client_state(False, "")

    def _run_discovery_server(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except Exception:
            pass
        sock.bind(("0.0.0.0", self.udp_discovery_port))
        sock.settimeout(0.5)
        self._sockets.append(sock)

        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                break

            if data.strip() == DISCOVERY_MAGIC:
                payload = json.dumps(
                    {
                        "app": "WifiMic",
                        "version": 3,
                        "name": self.pc_name,
                        "ip": self.lan_ip,
                        "udp_port": self.udp_audio_port,
                        "web_port": self.web_port,
                        "bt_channel": self.bt_channel or 4,
                        "sample_rate": 48000,
                    }
                ).encode("utf-8")
                try:
                    sock.sendto(payload, addr)
                except OSError:
                    pass

    def _run_udp_audio_server(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262144)
        except Exception:
            pass
        sock.bind(("0.0.0.0", self.udp_audio_port))
        sock.settimeout(0.5)
        self._sockets.append(sock)

        while not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(8192)
            except socket.timeout:
                continue
            except OSError:
                break

            parsed = parse_udp_audio_packet(data)
            if parsed is None:
                continue
            seq, sample_rate, pcm_bytes = parsed

            if self._last_udp_seq is not None:
                if seq <= self._last_udp_seq and (self._last_udp_seq - seq) < 1000:
                    continue
                if seq > self._last_udp_seq + 1:
                    self.packets_dropped += seq - self._last_udp_seq - 1
            self._last_udp_seq = seq
            self.packets_received += 1
            self._last_audio_time = time.monotonic()
            self._set_client_state(True, f"Android WiFi ({addr[0]})")
            self.on_audio(pcm_bytes, sample_rate)

    def _run_web_server(self) -> None:
        ssl_ctx = None
        if self.use_tls:
            try:
                cert_path, key_path = ensure_self_signed_cert(self.cert_dir, self.lan_ip)
                ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ssl_ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
            except Exception as exc:
                self.web_error = f"TLS setup failed: {exc}"
                self.web_enabled = False
                return

        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            srv.bind(("0.0.0.0", self.web_port))
            srv.listen(8)
        except OSError as exc:
            self.web_error = f"Port {self.web_port} unavailable: {exc}"
            self.web_enabled = False
            return

        srv.settimeout(0.5)
        self._sockets.append(srv)
        self.web_enabled = True
        self.web_error = None

        while not self._stop_event.is_set():
            try:
                raw_conn, addr = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            t = threading.Thread(
                target=self._handle_web_client,
                args=(raw_conn, addr, ssl_ctx),
                daemon=True,
            )
            t.start()

    def _handle_web_client(
        self,
        raw_conn: socket.socket,
        addr: Tuple[str, int],
        ssl_ctx: Optional[ssl.SSLContext],
    ) -> None:
        conn: socket.socket = raw_conn
        try:
            conn.settimeout(5.0)
            if ssl_ctx is not None:
                conn = ssl_ctx.wrap_socket(raw_conn, server_side=True)

            req_data = b""
            while b"\r\n\r\n" not in req_data and len(req_data) < 16384:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                req_data += chunk

            header_text = req_data.split(b"\r\n\r\n", 1)[0].decode("utf-8", errors="replace")
            lines = header_text.split("\r\n")
            if not lines:
                return

            parts = lines[0].split(" ")
            path = parts[1].split("?", 1)[0] if len(parts) >= 2 else "/"
            headers = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if headers.get("upgrade", "").lower() == "websocket" and "sec-websocket-key" in headers:
                self._serve_websocket(conn, addr, headers["sec-websocket-key"])
            else:
                self._serve_static_file(conn, path)
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def _serve_static_file(self, conn: socket.socket, path: str) -> None:
        routes = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/index.html": ("index.html", "text/html; charset=utf-8"),
            "/app.js": ("app.js", "application/javascript; charset=utf-8"),
            "/pcm-worklet.js": ("pcm-worklet.js", "application/javascript; charset=utf-8"),
        }
        if path == "/health":
            body = json.dumps({"ok": True, "pc": self.pc_name}).encode("utf-8")
            resp = (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json\r\n"
                + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                + body
            )
            conn.sendall(resp)
            return

        if path not in routes:
            conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\nConnection: close\r\n\r\nNot Found")
            return

        filename, content_type = routes[path]
        file_path = self.web_dir / filename
        if not file_path.exists():
            conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\nConnection: close\r\n\r\nNot Found")
            return

        body = file_path.read_bytes()
        resp = (
            b"HTTP/1.1 200 OK\r\n"
            + f"Content-Type: {content_type}\r\n".encode("ascii")
            + f"Content-Length: {len(body)}\r\n".encode("ascii")
            + b"Cache-Control: no-store\r\nConnection: close\r\n\r\n"
            + body
        )
        conn.sendall(resp)

    def _serve_websocket(self, conn: socket.socket, addr: Tuple[str, int], ws_key: str) -> None:
        accept = compute_ws_accept_key(ws_key)
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii")
        conn.sendall(handshake)
        conn.settimeout(1.0)

        client_sample_rate = 48000
        self._last_audio_time = time.monotonic()
        self._set_client_state(True, f"Phone Browser ({addr[0]})")

        while not self._stop_event.is_set():
            try:
                head = _recv_exact(conn, 2)
            except socket.timeout:
                continue
            except OSError:
                break

            if not head:
                break

            b1, b2 = head[0], head[1]
            opcode = b1 & 0x0F
            masked = (b2 & 0x80) != 0
            length = b2 & 0x7F

            if length == 126:
                ext = _recv_exact(conn, 2)
                if not ext:
                    break
                length = struct.unpack("!H", ext)[0]
            elif length == 127:
                ext = _recv_exact(conn, 8)
                if not ext:
                    break
                length = struct.unpack("!Q", ext)[0]

            if length > 1_048_576:
                break

            mask_key = _recv_exact(conn, 4) if masked else None
            if masked and not mask_key:
                break

            payload = _recv_exact(conn, length) if length > 0 else b""
            if payload is None:
                break

            if masked and mask_key:
                unmasked = bytearray(payload)
                for i in range(len(unmasked)):
                    unmasked[i] ^= mask_key[i & 3]
                payload = bytes(unmasked)

            if opcode == 0x8:
                break
            elif opcode == 0x9:
                try:
                    conn.sendall(bytes([0x8A, len(payload)]) + payload)
                except OSError:
                    break
            elif opcode == 0x1:
                try:
                    msg = json.loads(payload.decode("utf-8"))
                    if "sampleRate" in msg:
                        client_sample_rate = int(msg["sampleRate"])
                except Exception:
                    pass
            elif opcode == 0x2:
                self.packets_received += 1
                self._last_audio_time = time.monotonic()
                self._set_client_state(True, f"Phone Browser ({addr[0]})")
                self.on_audio(payload, client_sample_rate)

        self._set_client_state(False, "")
