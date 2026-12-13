"""Home Assistant (media_player.* / Music Assistant) speaker backend.

Unlocks 50+ smart-speaker and Hi-Fi brands (Sonos, Google Cast, WiiM, Denon HEOS,
Yamaha MusicCast, Bluesound, KEF, Bose, Squeezebox, AirPlay) with zero extra dependencies.
"""

from __future__ import annotations

import threading
from typing import Any

import requests

from bridge.backends.base import NowPlayingInfo, SpeakerBackend, SpeakerInfo


class HomeAssistantBackend(SpeakerBackend):
    name = "homeassistant"

    def __init__(self, base_url: str, token: str, entity_allowlist: list[str] | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token.strip()
        self.allowlist = {e.strip().lower() for e in (entity_allowlist or []) if e.strip()}
        self._lock = threading.Lock()
        self._name_to_entity: dict[str, str] = {}
        self._now_playing: dict[str, NowPlayingInfo] = {}

    @property
    def available(self) -> bool:
        return bool(self.base_url and self.token)

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    def discover_speakers(self, refresh: bool = False) -> list[SpeakerInfo]:
        if not self.available:
            return []
        resp = requests.get(f"{self.base_url}/api/states", headers=self._headers(), timeout=10)
        resp.raise_for_status()
        speakers: list[SpeakerInfo] = []
        mapping: dict[str, str] = {}
        for item in resp.json():
            entity_id = str(item.get("entity_id") or "")
            if not entity_id.startswith("media_player."):
                continue
            if self.allowlist and entity_id.lower() not in self.allowlist:
                continue
            if item.get("state") == "unavailable":
                continue
            attrs = item.get("attributes") or {}
            friendly = str(attrs.get("friendly_name") or entity_id.replace("media_player.", ""))
            is_group = bool(attrs.get("group_members")) or "group" in friendly.lower()
            mapping[friendly] = entity_id
            speakers.append(
                SpeakerInfo(
                    name=friendly,
                    is_group=is_group,
                    backend=self.name,
                    model="Home Assistant",
                )
            )
        with self._lock:
            self._name_to_entity = mapping
        return speakers

    def _entity_for(self, speaker: str) -> str:
        with self._lock:
            ent = self._name_to_entity.get(speaker)
        if not ent:
            self.discover_speakers(refresh=True)
            with self._lock:
                ent = self._name_to_entity.get(speaker)
        if not ent:
            raise ValueError(f"Home Assistant media_player '{speaker}' not found.")
        return ent

    def play_stream(self, speaker: str, station: dict[str, Any], volume: int | None = None) -> NowPlayingInfo:
        entity_id = self._entity_for(speaker)
        if volume is not None:
            self.set_volume(speaker, volume)
        url_str = str(station["url"])
        is_hls = ".m3u8" in url_str.lower() or str(station.get("codec") or "").lower() == "hls"
        extra: dict[str, Any] = {
            "title": station.get("title") or "Live Radio",
            "thumb": station.get("favicon") or "",
        }
        if is_hls:
            extra["media_info"] = {"hlsSegmentFormat": "ts", "hlsVideoSegmentFormat": "mpeg2_ts"}
        payload = {
            "entity_id": entity_id,
            "media_content_id": url_str,
            "media_content_type": "application/vnd.apple.mpegurl" if is_hls else "music",
            "extra": extra,
        }
        resp = requests.post(
            f"{self.base_url}/api/services/media_player/play_media",
            headers=self._headers(),
            json=payload,
            timeout=15,
        )
        resp.raise_for_status()
        entry = NowPlayingInfo(
            speaker=speaker,
            title=str(station.get("title") or "Live Radio"),
            url=str(station["url"]),
            slug=station.get("slug"),
            country=str(station.get("country") or ""),
            codec=str(station.get("codec") or ""),
            bitrate=int(station.get("bitrate") or 0),
            favicon=str(station.get("favicon") or ""),
            volume=volume,
        )
        with self._lock:
            self._now_playing[speaker] = entry
        return entry

    def stop(self, speaker: str | None = None) -> list[str]:
        targets = [speaker] if speaker else list(self._name_to_entity.keys())
        stopped: list[str] = []
        for name in targets:
            try:
                entity_id = self._entity_for(name)
                requests.post(
                    f"{self.base_url}/api/services/media_player/media_stop",
                    headers=self._headers(),
                    json={"entity_id": entity_id},
                    timeout=10,
                )
                stopped.append(name)
            except Exception:
                pass
            with self._lock:
                self._now_playing.pop(name, None)
        return stopped

    def set_volume(self, speaker: str, volume: int) -> int:
        clamped = max(0, min(100, int(volume)))
        entity_id = self._entity_for(speaker)
        requests.post(
            f"{self.base_url}/api/services/media_player/volume_set",
            headers=self._headers(),
            json={"entity_id": entity_id, "volume_level": clamped / 100.0},
            timeout=10,
        ).raise_for_status()
        with self._lock:
            if speaker in self._now_playing:
                self._now_playing[speaker].volume = clamped
        return clamped

    def get_status(self, scan: bool = False) -> dict[str, NowPlayingInfo]:
        if scan and self.available:
            try:
                resp = requests.get(f"{self.base_url}/api/states", headers=self._headers(), timeout=8)
                if resp.ok:
                    for item in resp.json():
                        entity_id = str(item.get("entity_id") or "")
                        if not entity_id.startswith("media_player."):
                            continue
                        if self.allowlist and entity_id.lower() not in self.allowlist:
                            continue
                        attrs = item.get("attributes") or {}
                        friendly = str(attrs.get("friendly_name") or entity_id.replace("media_player.", ""))
                        if item.get("state") == "playing":
                            vol_f = attrs.get("volume_level")
                            vol = int(round(float(vol_f) * 100)) if vol_f is not None else None
                            url = str(attrs.get("media_content_id") or "")
                            title = str(attrs.get("media_title") or attrs.get("media_channel") or "Playing")
                            with self._lock:
                                existing = self._now_playing.get(friendly)
                                if existing:
                                    existing.volume = vol
                                    if attrs.get("media_title"):
                                        existing.track = str(attrs["media_title"])
                                elif url.startswith("http"):
                                    self._now_playing[friendly] = NowPlayingInfo(
                                        speaker=friendly,
                                        title=title,
                                        url=url,
                                        volume=vol,
                                        external=True,
                                    )
                        elif item.get("state") in {"idle", "off", "standby", "unavailable", "unknown"}:
                            with self._lock:
                                self._now_playing.pop(friendly, None)
            except Exception:
                pass
        with self._lock:
            return dict(self._now_playing)
