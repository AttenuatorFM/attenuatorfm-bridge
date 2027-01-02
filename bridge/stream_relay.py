"""On-demand LAN-only HTTP/1.1 chunked audio relay for incompatible live radio streams.

Google Nest Audio firmware (e.g. Cast 1.68) permanently wedges its Default Media
Receiver (CC1AD845) when loading live streams that advertise a bogus huge
``Content-Length`` header (such as Kestrel's ``content-length: 2147483647`` on
HTTP/2 Icecast relays).

This relay binds lazily to a dedicated local port (default ``5006``) and serves
ONLY random per-stream UUID tokens (``/relay/<token>``) — zero ``/api/*`` routes
are exposed to the LAN. Each response downgrades to clean HTTP/1.1 chunked audio
with ``Content-Length`` and inline ``Icy-MetaData`` stripped.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

# Anything >= 100 MB on a live radio stream is almost certainly a fake INT32_MAX
# sentinel (e.g. 2147483647) rather than a finite downloadable audio clip.
LARGE_CONTENT_LENGTH_THRESHOLD = 100 * 1024 * 1024

BAD_CAST_MIMES = {
    "application/flv",
    "video/x-flv",
    "audio/x-flv",
    "video/flv",
    "application/x-shockwave-flash",
}

RELAY_USER_AGENT = "AttenuatorFM-BridgeRelay/1.0"


def is_public_stream_url(url: str) -> bool:
    """Return True iff ``url`` is HTTP(S) and resolves strictly to public IPs (anti-SSRF)."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            addr = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            return False
    return True


def looks_like_audio_or_hls(first_chunk: bytes, *, is_hls: bool = False) -> bool:
    """Validate that initial stream bytes look like real audio or an HLS manifest."""
    if not first_chunk:
        return False
    trimmed = first_chunk.lstrip()
    lower = trimmed[:32].lower()
    if lower.startswith((b"<!doctype html", b"<html", b'{"error', b"<?xml")):
        return False
    if is_hls:
        return lower.startswith(b"#extm3u")
    if trimmed.startswith(b"FLV\x01"):
        return False
    if trimmed.startswith((b"ID3", b"OggS", b"fLaC", b"RIFF", b"#EXTM3U", b"ICY ")):
        return True
    if len(trimmed) >= 8 and trimmed[4:8] in {b"ftyp", b"moov", b"moof"}:
        return True
    scan = trimmed[:2048]
    for i in range(max(0, len(scan) - 1)):
        if scan[i] == 0xFF and (scan[i + 1] & 0xE0) == 0xE0:
            return True
    return len(trimmed) >= 256


def detect_lan_ip(target_ip: str | None = None) -> str | None:
    """Detect the host's outbound RFC-1918 LAN IP facing ``target_ip``."""
    probe_host = (target_ip or "").strip() or "192.168.1.1"
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect((probe_host, 8009))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127.") and ip != "0.0.0.0":
            return ip
    except OSError:
        return None
    finally:
        sock.close()
    return None


@dataclass
class RelayEntry:
    token: str
    upstream_url: str
    content_type: str
    speaker: str
    reason: str
    created_at: float
    last_access_at: float


class _RelayHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, server_address: tuple[str, int], relay: "StreamRelay") -> None:
        self.relay = relay
        super().__init__(server_address, _RelayRequestHandler)


class _RelayRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        logger.debug("StreamRelay: " + format, *args)

    def _reject(self, code: int, message: str) -> None:
        body = message.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self) -> None:  # noqa: N802
        self._serve(send_body=False)

    def do_GET(self) -> None:  # noqa: N802
        self._serve(send_body=True)

    def _serve(self, *, send_body: bool) -> None:
        path = (self.path or "").split("?", 1)[0].strip("/")
        parts = path.split("/")
        if len(parts) != 2 or parts[0] != "relay" or not parts[1]:
            self._reject(404, "Not found")
            return
        token = parts[1]
        relay: StreamRelay = self.server.relay  # type: ignore[attr-defined]
        entry = relay.get_entry(token)
        if entry is None:
            self._reject(404, "Relay token expired or unknown")
            return

        if not is_public_stream_url(entry.upstream_url):
            self._reject(403, "Blocked non-public upstream URL")
            return

        try:
            upstream = requests.get(
                entry.upstream_url,
                headers={"User-Agent": RELAY_USER_AGENT},
                stream=True,
                allow_redirects=True,
                timeout=(6.0, 15.0),
            )
        except requests.RequestException as exc:
            self._reject(502, f"Upstream unreachable: {exc}")
            return

        try:
            if upstream.url and upstream.url != entry.upstream_url and not is_public_stream_url(upstream.url):
                self._reject(403, "Blocked redirect to non-public address")
                return
            if upstream.status_code >= 400:
                self._reject(502, f"Upstream HTTP {upstream.status_code}")
                return

            self.send_response(200)
            self.send_header("Content-Type", entry.content_type or "audio/mpeg")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Pragma", "no-cache")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.end_headers()

            if not send_body:
                return

            for chunk in upstream.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                if not relay.is_token_active(token):
                    break
                relay.touch_entry(token)
                self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii"))
                self.wfile.write(chunk)
                self.wfile.write(b"\r\n")
                self.wfile.flush()

            try:
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
            except OSError:
                pass
        except (BrokenPipeError, ConnectionResetError, OSError):
            logger.debug("StreamRelay client disconnected for token %s (%s)", token[:8], entry.speaker)
        except Exception as exc:
            logger.warning("StreamRelay error for token %s (%s): %s", token[:8], entry.speaker, exc)
        finally:
            upstream.close()


class StreamRelay:
    """Lazy, token-scoped HTTP/1.1 chunked LAN relay for incompatible live streams."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        port: int = 5006,
        max_streams: int = 6,
        token_ttl_seconds: int = 43200,
    ) -> None:
        self.enabled = enabled
        self.port = int(port)
        self.max_streams = max(1, int(max_streams))
        self.token_ttl_seconds = max(300, int(token_ttl_seconds))
        self._lock = threading.Lock()
        self._entries: dict[str, RelayEntry] = {}
        self._speaker_tokens: dict[str, str] = {}
        self._server: _RelayHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    def ensure_started(self) -> int:
        with self._lock:
            if self.is_running and self._server is not None:
                return int(self._server.server_address[1])
            try:
                srv = _RelayHTTPServer(("0.0.0.0", self.port), self)
            except OSError:
                srv = _RelayHTTPServer(("0.0.0.0", 0), self)
            bound_port = int(srv.server_address[1])
            thread = threading.Thread(target=srv.serve_forever, name="StreamRelayHTTP", daemon=True)
            thread.start()
            self._server = srv
            self._thread = thread
            logger.info("Started LAN StreamRelay on 0.0.0.0:%d", bound_port)
            return bound_port

    def _prune_expired_locked(self) -> None:
        now = time.time()
        expired = [tok for tok, e in self._entries.items() if (now - e.last_access_at) > self.token_ttl_seconds]
        for tok in expired:
            entry = self._entries.pop(tok, None)
            if entry:
                sp_key = entry.speaker.strip().lower()
                if self._speaker_tokens.get(sp_key) == tok:
                    self._speaker_tokens.pop(sp_key, None)

    def register(
        self,
        *,
        upstream_url: str,
        content_type: str,
        speaker: str,
        speaker_ip: str | None = None,
        reason: str = "invalid_content_length",
    ) -> tuple[str, str]:
        if not self.enabled:
            raise RuntimeError("Local StreamRelay is disabled (RELAY_ENABLED=0).")
        if not is_public_stream_url(upstream_url):
            raise ValueError("Relay only accepts public HTTP/HTTPS stream URLs.")
        lan_ip = detect_lan_ip(speaker_ip)
        if not lan_ip:
            raise RuntimeError("Could not detect host LAN IP for local Cast relay.")

        bound_port = self.ensure_started()
        token = uuid.uuid4().hex
        now = time.time()
        sp_key = speaker.strip().lower()

        with self._lock:
            self._prune_expired_locked()
            old_tok = self._speaker_tokens.pop(sp_key, None)
            if old_tok:
                self._entries.pop(old_tok, None)
            while len(self._entries) >= self.max_streams:
                oldest_tok = min(self._entries, key=lambda k: self._entries[k].last_access_at)
                old_e = self._entries.pop(oldest_tok, None)
                if old_e:
                    old_sp = old_e.speaker.strip().lower()
                    if self._speaker_tokens.get(old_sp) == oldest_tok:
                        self._speaker_tokens.pop(old_sp, None)

            self._entries[token] = RelayEntry(
                token=token,
                upstream_url=upstream_url,
                content_type=content_type or "audio/mpeg",
                speaker=speaker,
                reason=reason,
                created_at=now,
                last_access_at=now,
            )
            self._speaker_tokens[sp_key] = token

        return token, f"http://{lan_ip}:{bound_port}/relay/{token}"

    def release_speaker(self, speaker: str | None) -> None:
        with self._lock:
            if not speaker:
                self._entries.clear()
                self._speaker_tokens.clear()
                return
            sp_key = speaker.strip().lower()
            tok = self._speaker_tokens.pop(sp_key, None)
            if tok:
                self._entries.pop(tok, None)

    def get_entry(self, token: str) -> RelayEntry | None:
        with self._lock:
            self._prune_expired_locked()
            entry = self._entries.get(token)
            if entry is not None:
                entry.last_access_at = time.time()
            return entry

    def touch_entry(self, token: str) -> None:
        with self._lock:
            entry = self._entries.get(token)
            if entry is not None:
                entry.last_access_at = time.time()

    def is_token_active(self, token: str) -> bool:
        with self._lock:
            return token in self._entries

    def shutdown(self) -> None:
        with self._lock:
            srv = self._server
            self._server = None
            self._entries.clear()
            self._speaker_tokens.clear()
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:
                pass
