"""Environment configuration and SSRF safety helpers for AttenuatorFM Home Bridge."""

from __future__ import annotations

import ipaddress
import os
import secrets
import socket
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv

load_dotenv()


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_csv(raw: str | None, default: list[str] | None = None) -> list[str]:
    if not raw:
        return list(default or [])
    return [part.strip() for part in raw.split(",") if part.strip()]


@dataclass(frozen=True)
class BridgeConfig:
    host: str = field(default_factory=lambda: os.getenv("HOST", "0.0.0.0"))
    port: int = field(default_factory=lambda: int(os.getenv("PORT", "5005")))
    backends: list[str] = field(
        default_factory=lambda: [b.lower() for b in _parse_csv(os.getenv("BRIDGE_BACKENDS"), ["chromecast"])]
    )
    auth_mode: str = field(default_factory=lambda: os.getenv("AUTH_MODE", "pin").strip().lower())
    bridge_pin: str = field(default_factory=lambda: os.getenv("BRIDGE_PIN", "1989").strip())
    bridge_token: str = field(default_factory=lambda: os.getenv("BRIDGE_TOKEN", "").strip())
    session_secret: str = field(
        default_factory=lambda: os.getenv("SESSION_SECRET", "").strip() or secrets.token_hex(32)
    )
    allow_insecure_public: bool = field(
        default_factory=lambda: _parse_bool(os.getenv("ALLOW_INSECURE_PUBLIC"), False)
    )

    # Home Assistant backend
    ha_url: str = field(default_factory=lambda: os.getenv("HA_URL", "").strip().rstrip("/"))
    ha_token: str = field(default_factory=lambda: os.getenv("HA_TOKEN", "").strip())
    ha_entities: list[str] = field(default_factory=lambda: _parse_csv(os.getenv("HA_ENTITIES")))

    # Speaker filtering & Cast reliability options
    ignore_local_audio_inputs: bool = field(
        default_factory=lambda: _parse_bool(os.getenv("IGNORE_LOCAL_AUDIO_INPUTS"), True)
    )
    ignore_speakers: list[str] = field(default_factory=lambda: _parse_csv(os.getenv("IGNORE_SPEAKERS")))
    cast_self_heal: bool = field(
        default_factory=lambda: _parse_bool(os.getenv("CAST_SELF_HEAL"), True)
    )
    relay_enabled: bool = field(
        default_factory=lambda: _parse_bool(os.getenv("RELAY_ENABLED"), True)
    )
    relay_port: int = field(
        default_factory=lambda: int(os.getenv("RELAY_PORT", "5006"))
    )

    # Optional server-side 30fps FFT EQ streaming
    enable_live_eq: bool = field(default_factory=lambda: _parse_bool(os.getenv("ENABLE_LIVE_EQ"), True))
    max_concurrent_eq_streams: int = field(
        default_factory=lambda: max(1, int(os.getenv("MAX_CONCURRENT_EQ_STREAMS", "4")))
    )

    # Optional pluggable AI Concierge
    ai_provider: str = field(default_factory=lambda: os.getenv("AI_PROVIDER", "none").strip().lower())
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip())
    openai_api_key: str = field(default_factory=lambda: os.getenv("OPENAI_API_KEY", "").strip())
    ollama_url: str = field(default_factory=lambda: os.getenv("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/"))
    ollama_model: str = field(default_factory=lambda: os.getenv("OLLAMA_MODEL", "llama3.2").strip())

    # Defaults & storage
    default_volume: int = field(default_factory=lambda: max(0, min(100, int(os.getenv("DEFAULT_VOLUME", "35")))))
    bridge_timezone: str = field(default_factory=lambda: (os.getenv("BRIDGE_TIMEZONE") or os.getenv("TZ") or "").strip())
    enable_scheduler: bool = field(default_factory=lambda: _parse_bool(os.getenv("ENABLE_SCHEDULER"), True))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", "./data")).resolve())

    @property
    def ai_enabled(self) -> bool:
        if self.ai_provider == "gemini":
            return bool(self.gemini_api_key)
        if self.ai_provider == "openai":
            return bool(self.openai_api_key)
        if self.ai_provider == "ollama":
            return bool(self.ollama_url and self.ollama_model)
        return False


def is_private_client_ip(ip_str: str | None) -> bool:
    """Return True if the connecting client IP is loopback, RFC1918 LAN, or Tailscale CGNAT."""
    if not ip_str:
        return False
    raw = ip_str.split(",")[0].strip()
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if ip.is_loopback or ip.is_private or ip.is_link_local:
        return True
    # Tailscale CGNAT 100.64.0.0/10
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.ip_network("100.64.0.0/10"):
        return True
    return False


def is_safe_public_stream_url(raw_url: str) -> bool:
    """Block SSRF against loopback, LAN, link-local, or cloud metadata endpoints."""
    try:
        parsed = urlparse(raw_url.strip())
    except Exception:
        return False
    if parsed.scheme.lower() not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "metadata.google.internal"} or host.endswith(".local"):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                return False
    except OSError:
        return False
    return True
