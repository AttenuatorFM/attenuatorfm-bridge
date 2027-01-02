"""Thread-safe atomic JSON persistence for AttenuatorFM Home Bridge presets."""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from pathlib import Path
from typing import Any

STARTER_PRESETS: list[dict[str, Any]] = [
    {
        "slug": "bbc-radio-1",
        "title": "BBC Radio 1",
        "url": "https://as-hls-ww-live.akamaized.net/pool_01505109/live/ww/bbc_radio_one/bbc_radio_one.isml/bbc_radio_one-audio=320000.norewind.m3u8",
        "country": "United Kingdom",
        "countrycode": "GB",
        "tags": ["pop", "dance", "hits"],
        "codec": "HLS",
        "bitrate": 320,
        "favicon": "https://www.bbc.co.uk/favicon.ico",
    }
]


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return cleaned[:64] or "station"


class PresetsStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if not self._path.exists():
            self._write_atomic(list(STARTER_PRESETS))

    def _read_unlocked(self) -> list[dict[str, Any]]:
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return data
        except Exception:
            pass
        return list(STARTER_PRESETS)

    def _write_atomic(self, items: list[dict[str, Any]]) -> None:
        fd, tmp = tempfile.mkstemp(prefix=".presets-", suffix=".json", dir=str(self._path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(items, handle, indent=2, ensure_ascii=False)
            os.replace(tmp, self._path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def list_presets(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._read_unlocked()

    def get_by_slug(self, slug: str) -> dict[str, Any] | None:
        target = slug.strip().lower()
        for item in self.list_presets():
            if (item.get("slug") or "").lower() == target:
                return item
        return None

    def upsert_preset(self, station: dict[str, Any]) -> dict[str, Any]:
        title = str(station.get("title") or "").strip()
        url = str(station.get("url") or "").strip()
        if not title or not url:
            raise ValueError("Both 'title' and 'url' are required.")
        slug = slugify(str(station.get("slug") or title))
        record = {
            "slug": slug,
            "title": title,
            "url": url,
            "country": str(station.get("country") or ""),
            "countrycode": str(station.get("countrycode") or ""),
            "tags": list(station.get("tags") or []),
            "codec": str(station.get("codec") or ""),
            "bitrate": int(station.get("bitrate") or 0),
            "favicon": str(station.get("favicon") or ""),
        }
        with self._lock:
            items = self._read_unlocked()
            updated = False
            for idx, existing in enumerate(items):
                if (existing.get("slug") or "").lower() == slug or (existing.get("url") or "").strip() == url:
                    items[idx] = record
                    updated = True
                    break
            if not updated:
                items.append(record)
            self._write_atomic(items)
        return record

    def delete_preset(self, slug: str) -> bool:
        target = slug.strip().lower()
        with self._lock:
            items = self._read_unlocked()
            kept = [item for item in items if (item.get("slug") or "").lower() != target]
            if len(kept) == len(items):
                return False
            self._write_atomic(kept)
            return True
