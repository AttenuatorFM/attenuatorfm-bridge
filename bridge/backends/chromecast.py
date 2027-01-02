"""Google Cast / Nest / Chromecast Audio backend powered by pychromecast."""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from bridge.backends.base import NowPlayingInfo, SpeakerBackend, SpeakerInfo
from bridge.stream_relay import (
    BAD_CAST_MIMES,
    LARGE_CONTENT_LENGTH_THRESHOLD,
    StreamRelay,
    looks_like_audio_or_hls,
)

try:
    import pychromecast  # type: ignore
except ImportError:
    pychromecast = None

try:
    import requests
except ImportError:
    requests = None  # type: ignore

logger = logging.getLogger(__name__)

IDLE_CAST_APP_IDS = {"", "E8C28D3C"}
LOCAL_INPUT_CAST_APP_IDS = {"BDC14BAC"}
LOCAL_INPUT_LABELS = {"local audio", "aux", "aux in", "line-in", "line in", "optical", "bluetooth", "hdmi"}


def _guess_mime(station: dict[str, Any]) -> str:
    url = str(station.get("url") or "").lower()
    codec = str(station.get("codec") or "").lower()
    if ".m3u8" in url or codec == "hls":
        return "application/vnd.apple.mpegurl"
    if "aac" in codec or url.endswith(".aac"):
        return "audio/aac"
    return "audio/mpeg"


def _hls_media_info(station: dict[str, Any], mime: str) -> dict[str, Any] | None:
    """Explicit MPEG-TS hints prevent Default Media Receiver (CC1AD845) from misclassifying audio-only HLS."""
    url = str(station.get("url") or "").lower()
    if mime == "application/vnd.apple.mpegurl" or ".m3u8" in url:
        return {"hlsSegmentFormat": "ts", "hlsVideoSegmentFormat": "mpeg2_ts"}
    return None


def inspect_stream_for_cast(url: str, station: dict[str, Any], timeout: float = 4.5) -> dict[str, Any]:
    """Probe a stream for bad MIME types, Flash FLV containers, or fake huge Content-Length."""
    fallback_mime = _guess_mime(station)
    result = {
        "final_url": url,
        "content_type": fallback_mime,
        "needs_relay": False,
        "relay_reason": "",
    }
    if requests is None:
        return result
    try:
        resp = requests.get(url, stream=True, allow_redirects=True, timeout=(timeout, timeout))
    except Exception:
        return result
    try:
        if resp.status_code >= 400:
            raise RuntimeError(f"HTTP {resp.status_code} (offline or geo-blocked)")
        final_url = resp.url or url
        raw_ct = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
        is_hls = ".m3u8" in final_url.lower() or ("mpegurl" in raw_ct and "apple" in raw_ct)
        if raw_ct in BAD_CAST_MIMES or raw_ct.startswith("video/"):
            content_type = fallback_mime
        elif raw_ct and raw_ct not in {"application/octet-stream", "binary/octet-stream", "text/plain"}:
            content_type = raw_ct
        else:
            content_type = fallback_mime

        if content_type in {"audio/x-mpegurl", "application/x-mpegurl"} and ".m3u8" in final_url.lower():
            content_type = "application/vnd.apple.mpegurl"
        elif content_type == "audio/x-mpeg":
            content_type = "audio/mpeg"

        raw_cl = (resp.headers.get("content-length") or "").strip()
        if not is_hls and raw_cl.isdigit() and int(raw_cl) >= LARGE_CONTENT_LENGTH_THRESHOLD:
            result["needs_relay"] = True
            result["relay_reason"] = "invalid_content_length"

        first = b""
        for chunk in resp.iter_content(chunk_size=2048):
            if chunk:
                first = chunk
                break
        if first and first.lstrip().startswith(b"FLV\x01"):
            raise RuntimeError("Stream uses unsupported Flash Video (FLV) container — pick another stream.")
        if first and not looks_like_audio_or_hls(first, is_hls=is_hls):
            raise RuntimeError("Stream returned invalid or non-audio data.")

        result["final_url"] = final_url
        result["content_type"] = content_type
        return result
    finally:
        resp.close()


class ChromecastBackend(SpeakerBackend):
    name = "chromecast"

    def __init__(
        self,
        *,
        ignore_local_audio_inputs: bool = True,
        cast_self_heal: bool = True,
        relay_enabled: bool = True,
        relay_port: int = 5006,
    ) -> None:
        self.ignore_local_audio_inputs = ignore_local_audio_inputs
        self.cast_self_heal = cast_self_heal
        self.relay = StreamRelay(enabled=relay_enabled, port=relay_port, max_streams=6)
        self._lock = threading.Lock()
        self._devices: dict[str, Any] = {}
        self._now_playing: dict[str, NowPlayingInfo] = {}
        self._session_ids: dict[str, str] = {}
        self._started_at: dict[str, float] = {}
        self._last_station: dict[str, dict[str, Any]] = {}
        self._recovery_history: dict[str, list[float]] = {}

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
        probe = inspect_stream_for_cast(str(station["url"]), station)
        final_url = str(probe["final_url"])
        mime = str(probe["content_type"])
        cast_url = final_url
        proxied = False
        proxy_reason = ""
        if probe.get("needs_relay"):
            if not self.relay.enabled:
                raise RuntimeError(
                    f"Stream uses a dangerous live Content-Length ({probe['relay_reason']}) "
                    "that can freeze Cast speakers, and local relay is disabled."
                )
            host_ip = str(getattr(cast.cast_info, "host", "") or "")
            _tok, cast_url = self.relay.register(
                upstream_url=final_url,
                content_type=mime,
                speaker=speaker,
                speaker_ip=host_ip,
                reason=str(probe.get("relay_reason") or "invalid_content_length"),
            )
            proxied = True
            proxy_reason = str(probe.get("relay_reason") or "invalid_content_length")
        else:
            self.relay.release_speaker(speaker)

        mc = cast.media_controller
        mc.play_media(
            cast_url,
            mime,
            title=station.get("title") or "Live Radio",
            thumb=station.get("favicon") or None,
            stream_type="LIVE",
            media_info=_hls_media_info({"url": final_url}, mime),
        )
        mc.block_until_active(timeout=10)
        vol_level = getattr(getattr(cast, "status", None), "volume_level", None)
        resolved_vol = volume if volume is not None else int(round((vol_level if vol_level is not None else 0.35) * 100))
        sid = str(getattr(getattr(cast, "status", None), "session_id", "") or "").strip()
        entry = NowPlayingInfo(
            speaker=speaker,
            title=str(station.get("title") or "Live Radio"),
            url=final_url,
            slug=station.get("slug"),
            country=str(station.get("country") or ""),
            codec=str(station.get("codec") or ""),
            bitrate=int(station.get("bitrate") or 0),
            favicon=str(station.get("favicon") or ""),
            volume=resolved_vol,
            proxied=proxied,
            proxy_reason=proxy_reason,
        )
        with self._lock:
            self._now_playing[speaker] = entry
            self._session_ids[speaker] = sid
            self._started_at[speaker] = time.time()
            self._last_station[speaker] = dict(station)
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
            self.relay.release_speaker(name)
            with self._lock:
                self._now_playing.pop(name, None)
                self._session_ids.pop(name, None)
                self._started_at.pop(name, None)
                self._last_station.pop(name, None)
                self._recovery_history.pop(name, None)
        return stopped

    def set_volume(self, speaker: str, volume: int) -> int:
        clamped = max(0, min(100, int(volume)))
        cast = self._get_cast(speaker)
        cast.set_volume(clamped / 100.0)
        with self._lock:
            if speaker in self._now_playing:
                self._now_playing[speaker].volume = clamped
        return clamped

    def _is_local_hardware_input(self, cast: Any) -> bool:
        """Ignore wired/local-input pseudo-Cast apps (e.g. AUX, Line-In, Optical, Bluetooth) when enabled."""
        if not self.ignore_local_audio_inputs:
            return False
        cur_app = str(getattr(cast, "app_id", "") or "").strip()
        if cur_app in LOCAL_INPUT_CAST_APP_IDS:
            return True
        st = getattr(getattr(cast, "media_controller", None), "status", None)
        c_id = str(getattr(st, "content_id", "") or "").strip() if st else ""
        if c_id.startswith(("http://", "https://")):
            return False
        app_name = str(getattr(cast, "app_display_name", "") or "").strip().lower()
        status_text = str(getattr(getattr(cast, "status", None), "status_text", "") or "").strip().lower()
        ms_title = str(getattr(st, "title", "") or "").strip().lower() if st else ""
        return (
            app_name in LOCAL_INPUT_LABELS
            or status_text in LOCAL_INPUT_LABELS
            or ms_title in LOCAL_INPUT_LABELS
        )

    def _classify_receiver_state(self, name: str, cast: Any) -> str:
        """
        Classify a tracked Cast receiver as:
          - 'active'  : playing or buffering normally
          - 'stopped' : deliberate user/voice stop, pause, cancel, or app takeover -> NEVER auto-restart
          - 'crashed' : genuine CC1AD845 stream fault (IDLE:ERROR / IDLE:FINISHED) or blank OOM relaunch
                        (CC1AD845 still active with new session_id + UNKNOWN/empty media) -> eligible for self-heal
        """
        cur_app = str(getattr(cast, "app_id", "") or "").strip()
        if cur_app != "CC1AD845":
            # Receiver exited CC1AD845 (voice "stop"/"turn off", Backdrop, AUX, or another app took over)
            return "stopped"
        with self._lock:
            expected_sid = self._session_ids.get(name, "")
        cur_sid = str(getattr(getattr(cast, "status", None), "session_id", "") or "").strip()
        st = getattr(getattr(cast, "media_controller", None), "status", None)
        p_state = str(getattr(st, "player_state", "") or "UNKNOWN").upper() if st else "UNKNOWN"
        idle_reason = str(getattr(st, "idle_reason", "") or "").upper() if st else ""
        c_id = str(getattr(st, "content_id", "") or "").strip() if st else ""

        if p_state in {"PLAYING", "BUFFERING"}:
            return "active"
        if p_state == "PAUSED":
            return "stopped"
        if p_state == "IDLE":
            if idle_reason in {"ERROR", "FINISHED"}:
                return "crashed"
            return "stopped"
        if p_state == "UNKNOWN" and not c_id and expected_sid and cur_sid and cur_sid != expected_sid:
            return "crashed"
        return "stopped"

    def _is_cast_receiver_dropped(self, name: str, cast: Any) -> bool:
        """Return True if a tracked Cast receiver is no longer actively playing."""
        return self._classify_receiver_state(name, cast) != "active"

    def _try_self_heal(self, name: str) -> bool:
        """Bounded self-healing recovery (max 3 retries per 15 min) when a bridge-started Cast stream crashes."""
        if not self.cast_self_heal:
            return False
        now = time.time()
        with self._lock:
            existing = self._now_playing.get(name)
            station = self._last_station.get(name)
            started = self._started_at.get(name, 0.0)
            if not existing or existing.external or not station or (now - started) < 12.0:
                return False
            history = [t for t in self._recovery_history.get(name, []) if (now - t) < 900.0]
            self._recovery_history[name] = history
            if len(history) >= 3:
                return False
            history.append(now)
            vol = existing.volume
            attempt = len(history)

        try:
            logger.warning("Cast session on %s ('%s') crashed; auto-recovering (%d/3)", name, station.get("title"), attempt)
            self.play_stream(name, station, volume=vol)
            return True
        except Exception as exc:
            logger.warning("Cast auto-recovery failed on %s: %s", name, exc)
            return False

    def _clear_speaker_state(self, name: str) -> None:
        self.relay.release_speaker(name)
        with self._lock:
            self._now_playing.pop(name, None)
            self._session_ids.pop(name, None)
            self._recovery_history.pop(name, None)

    def get_status(self, scan: bool = False) -> dict[str, NowPlayingInfo]:
        now = time.time()
        # Lightweight liveness check on already-known active Cast sockets:
        # - 'stopped' (voice/app stop, pause, takeover) -> prune immediately, NEVER restart
        # - 'crashed' (CC1AD845 ERROR/FINISHED/blank OOM relaunch) -> bounded self-heal
        for name in list(self._now_playing.keys()):
            with self._lock:
                cast = self._devices.get(name)
                started = self._started_at.get(name, 0.0)
                existing = self._now_playing.get(name)
            if cast is None or not existing or (not existing.external and (now - started) < 12.0):
                continue
            try:
                state_kind = self._classify_receiver_state(name, cast)
                if state_kind == "stopped":
                    self._clear_speaker_state(name)
                elif state_kind == "crashed":
                    if not self._try_self_heal(name):
                        self._clear_speaker_state(name)
            except Exception:
                continue

        if scan and pychromecast is not None:
            self.discover_speakers(refresh=not bool(self._devices))
            for name, cast in list(self._devices.items()):
                try:
                    cast.wait(timeout=3)
                    if self._is_local_hardware_input(cast):
                        self._clear_speaker_state(name)
                        continue
                    mc = cast.media_controller
                    st = mc.status
                    p_state = str(getattr(st, "player_state", "") or "").upper() if st else "UNKNOWN"
                    c_id = str(getattr(st, "content_id", "") or "").strip() if st else ""
                    if st and p_state in {"PLAYING", "BUFFERING"} and c_id:
                        vol = int(round((cast.status.volume_level or 0.35) * 100)) if cast.status else None
                        cur_sid = str(getattr(getattr(cast, "status", None), "session_id", "") or "").strip()
                        with self._lock:
                            existing = self._now_playing.get(name)
                            if existing and existing.url == c_id:
                                existing.volume = vol
                                if cur_sid:
                                    self._session_ids[name] = cur_sid
                            else:
                                self._now_playing[name] = NowPlayingInfo(
                                    speaker=name,
                                    title=str(st.title or "External Cast"),
                                    url=c_id,
                                    volume=vol,
                                    external=True,
                                )
                                self._session_ids[name] = cur_sid
                    else:
                        state_kind = self._classify_receiver_state(name, cast)
                        if state_kind == "stopped":
                            self._clear_speaker_state(name)
                        elif state_kind == "crashed":
                            if not self._try_self_heal(name):
                                self._clear_speaker_state(name)
                except Exception:
                    continue
        with self._lock:
            return dict(self._now_playing)
