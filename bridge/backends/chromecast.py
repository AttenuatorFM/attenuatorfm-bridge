"""Google Cast / Nest / Chromecast Audio backend powered by pychromecast."""

from __future__ import annotations

import threading
from typing import Any

from bridge.backends.base import NowPlayingInfo, SpeakerBackend, SpeakerInfo

try:
    import pychromecast  # type: ignore
except ImportError:
    pychromecast = None


def _guess_mime(station: dict[str, Any]) -> str:
    url = str(station.get("url") or "").lower()
    codec = str(station.get("codec") or "").lower()
    if ".m3u8" in url or codec == "hls":
        return "application/vnd.apple.mpegurl"
    if "aac" in codec or url.endswith(".aac"):
        return "audio/aac"
    return "audio/mpeg"


class ChromecastBackend(SpeakerBackend):
    name = "chromecast"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._devices: dict[str, Any] = {}
        self._now_playing: dict[str, NowPlayingInfo] = {}

    @property
    def available(self) -> bool:
        return pychromecast is not None

    def discover_speakers(self, refresh: bool = False) -> list[SpeakerInfo]:
        if pychromecast is None:
            return []
        with self._lock:
            if not self._devices or refresh:
                casts, browser = pychromecast.get_chromecasts(timeout=6)
                try:
                    self._devices = {c.cast_info.friendly_name: c for c in casts if c.cast_info.friendly_name}
                finally:
                    browser.stop_discovery()
            result: list[SpeakerInfo] = []
            for name, cast in self._devices.items():
                cast_type = str(getattr(cast.cast_info, "cast_type", "") or "").lower()
                is_group = cast_type == "group" or "group" in str(getattr(cast.cast_info, "model_name", "") or "").lower()
                result.append(
                    SpeakerInfo(
                        name=name,
                        is_group=is_group,
                        backend=self.name,
                        model=str(getattr(cast.cast_info, "model_name", "") or "Chromecast"),
                    )
                )
            return result

    def _get_cast(self, speaker: str) -> Any:
        with self._lock:
            cast = self._devices.get(speaker)
        if cast is None:
            self.discover_speakers(refresh=True)
            with self._lock:
                cast = self._devices.get(speaker)
        if cast is None:
            raise ValueError(f"Cast speaker '{speaker}' not found on LAN.")
        cast.wait(timeout=8)
        return cast

    def play_stream(self, speaker: str, station: dict[str, Any], volume: int | None = None) -> NowPlayingInfo:
        cast = self._get_cast(speaker)
        if volume is not None:
            cast.set_volume(max(0.0, min(1.0, volume / 100.0)))
        mc = cast.media_controller
        mc.play_media(
            station["url"],
            _guess_mime(station),
            title=station.get("title") or "Live Radio",
            thumb=station.get("favicon") or None,
            stream_type="LIVE",
        )
        mc.block_until_active(timeout=10)
        entry = NowPlayingInfo(
            speaker=speaker,
            title=str(station.get("title") or "Live Radio"),
            url=str(station["url"]),
            slug=station.get("slug"),
            country=str(station.get("country") or ""),
            codec=str(station.get("codec") or ""),
            bitrate=int(station.get("bitrate") or 0),
            favicon=str(station.get("favicon") or ""),
            volume=volume if volume is not None else int(round((cast.status.volume_level or 0.35) * 100)),
        )
        with self._lock:
            self._now_playing[speaker] = entry
        return entry

    def stop(self, speaker: str | None = None) -> list[str]:
        stopped: list[str] = []
        targets = [speaker] if speaker else list(self._devices.keys())
        for name in targets:
            try:
                cast = self._get_cast(name)
                cast.quit_app()
                stopped.append(name)
            except Exception:
                pass
            with self._lock:
                self._now_playing.pop(name, None)
        return stopped

    def set_volume(self, speaker: str, volume: int) -> int:
        clamped = max(0, min(100, int(volume)))
        cast = self._get_cast(speaker)
        cast.set_volume(clamped / 100.0)
        with self._lock:
            if speaker in self._now_playing:
                self._now_playing[speaker].volume = clamped
        return clamped

    def get_status(self, scan: bool = False) -> dict[str, NowPlayingInfo]:
        if scan:
            self.discover_speakers(refresh=not bool(self._devices))
            for name, cast in list(self._devices.items()):
                try:
                    cast.wait(timeout=3)
                    mc = cast.media_controller
                    st = mc.status
                    if st and st.player_is_playing and st.content_id:
                        vol = int(round((cast.status.volume_level or 0.35) * 100)) if cast.status else None
                        with self._lock:
                            existing = self._now_playing.get(name)
                            if existing and existing.url == st.content_id:
                                existing.volume = vol
                            else:
                                self._now_playing[name] = NowPlayingInfo(
                                    speaker=name,
                                    title=str(st.title or "External Cast"),
                                    url=str(st.content_id),
                                    volume=vol,
                                    external=True,
                                )
                    elif st and st.player_is_idle:
                        with self._lock:
                            self._now_playing.pop(name, None)
                except Exception:
                    continue
        with self._lock:
            return dict(self._now_playing)
