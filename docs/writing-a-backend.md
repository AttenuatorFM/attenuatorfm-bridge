# Writing a Custom Speaker Backend

Want to control **Snapcast**, **MPD (Music Player Daemon)**, **WiiM / Linkplay**, **Lyrion (Squeezebox)**, **Bose SoundTouch**, **HEOS**, or **Roon** directly from AttenuatorFM?

Adding a new ecosystem requires implementing just **5 methods** on `bridge.backends.base.SpeakerBackend`.

---

## Minimal Example (`bridge/backends/my_speaker.py`)

```python
from __future__ import annotations

from typing import Any

from bridge.backends.base import NowPlayingInfo, SpeakerBackend, SpeakerInfo


class MySpeakerBackend(SpeakerBackend):
    """Minimal template for a custom AttenuatorFM speaker backend."""

    name = "myspeaker"

    def __init__(self, host: str = "192.168.1.40") -> None:
        self.host = host
        self._active: dict[str, NowPlayingInfo] = {}

    @property
    def available(self) -> bool:
        return bool(self.host)

    def discover_speakers(self, refresh: bool = False) -> list[SpeakerInfo]:
        return [
            SpeakerInfo(
                name="Studio Monitors",
                is_group=False,
                backend=self.name,
                model="Custom Hi-Fi Receiver",
                address=self.host,
            )
        ]

    def play_stream(
        self,
        speaker: str,
        station: dict[str, Any],
        volume: int | None = None,
    ) -> NowPlayingInfo:
        url = str(station["url"])
        # TODO: Send `url` (and optional `volume` 0-100) to your speaker API here.
        info = NowPlayingInfo(
            speaker=speaker,
            title=str(station.get("title") or "Live Radio"),
            url=url,
            slug=station.get("slug"),
            country=str(station.get("country") or ""),
            codec=str(station.get("codec") or ""),
            bitrate=int(station.get("bitrate") or 0),
            favicon=str(station.get("favicon") or ""),
            volume=volume if volume is not None else 35,
            external=False,
        )
        self._active[speaker] = info
        return info

    def stop(self, speaker: str | None = None) -> list[str]:
        targets = [speaker] if speaker else list(self._active.keys())
        for name in targets:
            # TODO: Stop playback on `name`.
            self._active.pop(name, None)
        return targets

    def set_volume(self, speaker: str, volume: int) -> int:
        clamped = max(0, min(100, int(volume)))
        # TODO: Send `clamped` (0-100) to `speaker`.
        if speaker in self._active:
            self._active[speaker].volume = clamped
        return clamped

    def get_status(self, scan: bool = False) -> dict[str, NowPlayingInfo]:
        # When `scan=True`, you can optionally poll your speaker hardware
        # and mark externally started streams with `external=True`.
        return dict(self._active)
```

---

## Registering Your Backend

1. Import your class in `bridge/server.py` inside `build_backend_manager(config)`.
2. Add your backend name (e.g. `myspeaker`) to `BRIDGE_BACKENDS` in `.env`:
   ```dotenv
   BRIDGE_BACKENDS=chromecast,myspeaker
   ```
3. `MultiBackendManager` automatically merges speakers from every enabled backend, sorts multi-room groups (`is_group=True`) first, and routes `/api/cast`, `/api/volume`, and `/api/stop` to whichever backend owns that speaker name.

---

## Tips for Great AttenuatorFM Integration

- **Volume Range:** Always accept and return integer volumes `0`–`100` (AttenuatorFM maps this to its stepped Master Attenuator dial and dB scale).
- **Multi-Room Groups:** Set `is_group=True` on zone groups so AttenuatorFM highlights them in the **Speaker Groups** section at the top of the speaker picker.
- **External Playback Sync:** When `scan=True`, report streams started by voice assistants or other apps with `external=True` so AttenuatorFM's VFD display automatically reflects what is playing in the room.
- **Live Cast FFT:** You do **not** need to implement FFT inside your backend — `bridge/server.py` automatically starts `EQHub` for any `NowPlayingInfo.url` returned by `play_stream()`.
