"""Abstract SpeakerBackend interface and MultiBackendManager router."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class SpeakerInfo:
    name: str
    is_group: bool = False
    backend: str = "generic"
    model: str = ""
    address: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "is_group": self.is_group,
            "backend": self.backend,
            "model": self.model,
        }


@dataclass
class NowPlayingInfo:
    speaker: str
    title: str
    url: str
    slug: str | None = None
    country: str = ""
    codec: str = ""
    bitrate: int = 0
    favicon: str = ""
    volume: int | None = None
    track: str | None = None
    external: bool = False
    proxied: bool = False
    proxy_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "speaker": self.speaker,
            "title": self.title,
            "url": self.url,
            "country": self.country,
            "codec": self.codec,
            "bitrate": self.bitrate,
            "favicon": self.favicon,
            "external": self.external,
            "proxied": self.proxied,
        }
        if self.proxy_reason:
            out["proxy_reason"] = self.proxy_reason
        if self.slug:
            out["slug"] = self.slug
        if self.volume is not None:
            out["volume"] = self.volume
        if self.track:
            out["track"] = self.track
        return out


class SpeakerBackend(ABC):
    """Implement these 5 methods to connect any speaker ecosystem to AttenuatorFM."""

    name: str = "generic"

    @property
    def available(self) -> bool:
        return True

    @abstractmethod
    def discover_speakers(self, refresh: bool = False) -> list[SpeakerInfo]:
        """Return all controllable speakers and multi-room speaker groups."""

    @abstractmethod
    def play_stream(self, speaker: str, station: dict[str, Any], volume: int | None = None) -> NowPlayingInfo:
        """Start live stream playback on the named speaker or speaker group."""

    @abstractmethod
    def stop(self, speaker: str | None = None) -> list[str]:
        """Stop playback on `speaker` (or all speakers when `speaker` is None)."""

    @abstractmethod
    def set_volume(self, speaker: str, volume: int) -> int:
        """Set speaker volume (0-100) and return the clamped volume."""

    @abstractmethod
    def get_status(self, scan: bool = False) -> dict[str, NowPlayingInfo]:
        """Return active playback keyed by speaker name (including external sessions when scan=True)."""


class MultiBackendManager:
    """Combines multiple SpeakerBackend instances (e.g. Cast + Sonos + Home Assistant)."""

    def __init__(
        self,
        backends: list[SpeakerBackend],
        *,
        ignore_speakers: list[str] | None = None,
    ) -> None:
        self.backends = [b for b in backends if b.available]
        self._speaker_owner: dict[str, SpeakerBackend] = {}
        self._ignored_speakers: set[str] = {
            name.strip().lower() for name in (ignore_speakers or []) if name.strip()
        }

    def _is_ignored(self, speaker_name: str) -> bool:
        return speaker_name.strip().lower() in self._ignored_speakers

    @property
    def is_available(self) -> bool:
        return bool(self.backends)

    def discover_speakers(self, refresh: bool = False) -> list[SpeakerInfo]:
        found: list[SpeakerInfo] = []
        seen: set[str] = set()
        for backend in self.backends:
            try:
                for spk in backend.discover_speakers(refresh=refresh):
                    if self._is_ignored(spk.name):
                        continue
                    if spk.name not in seen:
                        seen.add(spk.name)
                        self._speaker_owner[spk.name] = backend
                        found.append(spk)
            except Exception:
                continue
        found.sort(key=lambda s: (not s.is_group, s.name.lower()))
        return found

    def _resolve_backend(self, speaker: str) -> SpeakerBackend:
        if speaker in self._speaker_owner:
            return self._speaker_owner[speaker]
        self.discover_speakers(refresh=False)
        if speaker in self._speaker_owner:
            return self._speaker_owner[speaker]
        if self.backends:
            return self.backends[0]
        raise RuntimeError(f"No active speaker backend found for '{speaker}'.")

    def play_stream(self, speaker: str, station: dict[str, Any], volume: int | None = None) -> NowPlayingInfo:
        backend = self._resolve_backend(speaker)
        return backend.play_stream(speaker=speaker, station=station, volume=volume)

    def stop(self, speaker: str | None = None) -> list[str]:
        stopped: list[str] = []
        if speaker:
            backend = self._resolve_backend(speaker)
            return backend.stop(speaker=speaker)
        for backend in self.backends:
            try:
                stopped.extend(backend.stop(speaker=None))
            except Exception:
                continue
        return stopped

    def set_volume(self, speaker: str, volume: int) -> int:
        backend = self._resolve_backend(speaker)
        return backend.set_volume(speaker=speaker, volume=max(0, min(100, int(volume))))

    def get_status(self, scan: bool = False) -> dict[str, NowPlayingInfo]:
        merged: dict[str, NowPlayingInfo] = {}
        for backend in self.backends:
            try:
                for name, entry in backend.get_status(scan=scan).items():
                    if self._is_ignored(name):
                        continue
                    merged[name] = entry
                    self._speaker_owner.setdefault(name, backend)
            except Exception:
                continue
        return merged
