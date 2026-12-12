"""Sonos (S1 & S2) pure-local UPnP speaker backend powered by SoCo."""

from __future__ import annotations

import threading
from typing import Any

from bridge.backends.base import NowPlayingInfo, SpeakerBackend, SpeakerInfo

try:
    import soco  # type: ignore
except ImportError:
    soco = None


class SonosBackend(SpeakerBackend):
    name = "sonos"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._zones: dict[str, Any] = {}
        self._now_playing: dict[str, NowPlayingInfo] = {}

    @property
    def available(self) -> bool:
        return soco is not None

    def discover_speakers(self, refresh: bool = False) -> list[SpeakerInfo]:
        if soco is None:
            return []
        with self._lock:
            if not self._zones or refresh:
                found = soco.discover(timeout=5) or set()
                self._zones = {z.player_name: z for z in found if getattr(z, "player_name", None)}
            result: list[SpeakerInfo] = []
            for name, zone in self._zones.items():
                is_group = len(getattr(zone.group, "members", [])) > 1 if getattr(zone, "group", None) else False
                result.append(SpeakerInfo(name=name, is_group=is_group, backend=self.name, model="Sonos"))
            return result

    def _coordinator(self, speaker: str) -> Any:
        with self._lock:
            zone = self._zones.get(speaker)
        if zone is None:
            self.discover_speakers(refresh=True)
            with self._lock:
                zone = self._zones.get(speaker)
        if zone is None:
            raise ValueError(f"Sonos speaker '{speaker}' not found on LAN.")
        return zone.group.coordinator if getattr(zone, "group", None) else zone

    def play_stream(self, speaker: str, station: dict[str, Any], volume: int | None = None) -> NowPlayingInfo:
        coord = self._coordinator(speaker)
        if volume is not None:
            coord.volume = max(0, min(100, int(volume)))
        stream_url = str(station["url"])
        # Sonos prefers x-rincon-mp3radio:// for live Icecast/HTTP MP3/AAC streams
        sonos_uri = stream_url
        if stream_url.startswith("http://") and ".m3u8" not in stream_url.lower():
            sonos_uri = "x-rincon-mp3radio://" + stream_url[len("http://") :]
        coord.play_uri(sonos_uri, title=str(station.get("title") or "Live Radio"))
        entry = NowPlayingInfo(
            speaker=speaker,
            title=str(station.get("title") or "Live Radio"),
            url=stream_url,
            slug=station.get("slug"),
            country=str(station.get("country") or ""),
            codec=str(station.get("codec") or ""),
            bitrate=int(station.get("bitrate") or 0),
            favicon=str(station.get("favicon") or ""),
            volume=int(coord.volume),
        )
        with self._lock:
            self._now_playing[speaker] = entry
        return entry

    def stop(self, speaker: str | None = None) -> list[str]:
        targets = [speaker] if speaker else list(self._zones.keys())
        stopped: list[str] = []
        for name in targets:
            try:
                self._coordinator(name).stop()
                stopped.append(name)
            except Exception:
                pass
            with self._lock:
                self._now_playing.pop(name, None)
        return stopped

    def set_volume(self, speaker: str, volume: int) -> int:
        clamped = max(0, min(100, int(volume)))
        coord = self._coordinator(speaker)
        coord.volume = clamped
        with self._lock:
            if speaker in self._now_playing:
                self._now_playing[speaker].volume = clamped
        return clamped

    def get_status(self, scan: bool = False) -> dict[str, NowPlayingInfo]:
        if scan and soco is not None:
            self.discover_speakers(refresh=not bool(self._zones))
            for name in list(self._zones.keys()):
                try:
                    coord = self._coordinator(name)
                    t_info = coord.get_current_transport_info()
                    if t_info.get("current_transport_state") == "PLAYING":
                        track_info = coord.get_current_track_info()
                        vol = int(coord.volume)
                        with self._lock:
                            existing = self._now_playing.get(name)
                            if existing:
                                existing.volume = vol
                                if track_info.get("title"):
                                    existing.track = str(track_info["title"])
                            else:
                                uri = str(track_info.get("uri") or "")
                                self._now_playing[name] = NowPlayingInfo(
                                    speaker=name,
                                    title=str(track_info.get("title") or "Sonos Stream"),
                                    url=uri,
                                    volume=vol,
                                    external=True,
                                )
                    else:
                        with self._lock:
                            self._now_playing.pop(name, None)
                except Exception:
                    continue
        with self._lock:
            return dict(self._now_playing)
