"""Local persistent Program Timer (radio start scheduler) for AttenuatorFM Open Home Bridge.

Supports multiple concurrent schedules across any speaker/group backend (Google Cast,
Home Assistant media_player, Sonos), DST-safe local timezone evaluation, Gentle Wake-Up
Fade-In, Vacation Pause All, one-shot auto-disable, and manual 'Test Now' execution.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from bridge.config import is_safe_public_stream_url

logger = logging.getLogger(__name__)

VALID_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_TO_KEY = {idx: key for idx, key in enumerate(VALID_DAYS)}
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _detect_timezone(explicit_tz: str = "") -> tuple[str, Any]:
    candidate = (explicit_tz or os.getenv("BRIDGE_TIMEZONE") or os.getenv("TZ") or "").strip()
    if candidate:
        try:
            return candidate, ZoneInfo(candidate)
        except Exception:
            logger.warning("Invalid BRIDGE_TIMEZONE '%s'; falling back to system timezone", candidate)

    try:
        localtime_path = Path("/etc/localtime").resolve()
        parts = localtime_path.parts
        if "zoneinfo" in parts:
            idx = parts.index("zoneinfo")
            tz_name = "/".join(parts[idx + 1 :])
            if tz_name:
                return tz_name, ZoneInfo(tz_name)
    except Exception:
        pass

    local_tz = datetime.now().astimezone().tzinfo or timezone.utc
    return str(local_tz), local_tz


def _normalize_days(raw_days: Any) -> list[str]:
    if not isinstance(raw_days, list):
        return []
    seen: set[str] = set()
    for item in raw_days:
        key = str(item or "").strip().lower()[:3]
        if key in VALID_DAYS:
            seen.add(key)
    return [d for d in VALID_DAYS if d in seen]


def _normalize_time(raw_time: Any) -> str:
    val = str(raw_time or "").strip()
    m = TIME_RE.match(val)
    if not m:
        raise ValueError("Time must be in 24-hour HH:MM format (e.g. '06:45').")
    return f"{m.group(1)}:{m.group(2)}"


def _normalize_station(raw: Any, *, validate_ssrf: bool = True) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Missing 'station' object.")
    url = str(raw.get("url") or "").strip()
    title = str(raw.get("title") or "").strip()
    if not url or not url.startswith(("https://", "http://")):
        raise ValueError("Station 'url' must start with https:// or http://.")
    if validate_ssrf and not is_safe_public_stream_url(url):
        raise ValueError("Station URL must point to a public radio stream.")
    return {
        "title": (title or url)[:120],
        "url": url,
        "slug": (str(raw.get("slug") or "").strip() or None),
        "country": str(raw.get("country") or "").strip()[:60],
        "countrycode": str(raw.get("countrycode") or "").strip().upper()[:4],
        "codec": str(raw.get("codec") or "").strip().upper()[:16],
        "bitrate": max(0, int(raw.get("bitrate") or 0)),
        "favicon": str(raw.get("favicon") or "").strip(),
    }


class RadioScheduler:
    """Thread-safe local Program Timer operating across any AttenuatorFM SpeakerBackend."""

    def __init__(
        self,
        *,
        data_file: Path,
        backend_manager: Any,
        eq_hub: Any | None = None,
        timezone_name: str = "",
        check_interval: float = 15.0,
        validate_ssrf: bool = True,
    ) -> None:
        self.data_file = data_file
        self.backend_manager = backend_manager
        self.eq_hub = eq_hub
        self.check_interval = max(5.0, float(check_interval))
        self.validate_ssrf = validate_ssrf
        self.tz_name, self.tz_info = _detect_timezone(timezone_name)

        self._lock = threading.RLock()
        self._paused_all: bool = False
        self._schedules: list[dict[str, Any]] = []
        self._fired_minute: dict[str, str] = {}
        self._started = False
        self._stop_event = threading.Event()
        self._load()

    def _now_local(self) -> datetime:
        return datetime.now(self.tz_info)

    def _load(self) -> None:
        self.data_file.parent.mkdir(parents=True, exist_ok=True)
        if not self.data_file.is_file():
            self._save_locked()
            return
        try:
            raw = json.loads(self.data_file.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._paused_all = bool(raw.get("paused_all", False))
                items = raw.get("schedules", [])
                if isinstance(items, list):
                    self._schedules = [item for item in items if isinstance(item, dict) and item.get("id")]
        except Exception as exc:
            logger.warning("Failed to load schedules from %s: %s", self.data_file, exc)

    def _save_locked(self) -> None:
        self.data_file.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "paused_all": self._paused_all,
            "timezone": self.tz_name,
            "schedules": self._schedules,
        }
        tmp = self.data_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.data_file)

    def compute_next_run(self, schedule: dict[str, Any], now: datetime | None = None) -> tuple[str | None, str]:
        if self._paused_all:
            return None, "Paused (Vacation)"
        if not schedule.get("enabled", True):
            return None, "Off"
        raw_time = str(schedule.get("time") or "")
        m = TIME_RE.match(raw_time)
        if not m:
            return None, "Invalid time"
        hour, minute = int(m.group(1)), int(m.group(2))
        days = _normalize_days(schedule.get("days"))
        ref = now or self._now_local()

        for offset in range(0, 8):
            cand_date = (ref + timedelta(days=offset)).date()
            cand_dt = datetime(
                cand_date.year, cand_date.month, cand_date.day, hour, minute, 0, tzinfo=self.tz_info
            )
            if cand_dt <= ref:
                continue
            day_key = WEEKDAY_TO_KEY[cand_dt.weekday()]
            if not days or day_key in days:
                if cand_date == ref.date():
                    label = f"Today {raw_time}"
                elif cand_date == (ref + timedelta(days=1)).date():
                    label = f"Tomorrow {raw_time}"
                else:
                    label = f"{cand_dt.strftime('%a')} {raw_time}"
                return cand_dt.isoformat(), label
        return None, "Scheduled"

    def _serialize(self, schedule: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
        item = dict(schedule)
        next_iso, next_label = self.compute_next_run(item, now=now)
        item["next_run_at"] = next_iso
        item["next_run_label"] = next_label
        return item

    def list_payload(self) -> dict[str, Any]:
        now = self._now_local()
        with self._lock:
            ordered = sorted(
                self._schedules,
                key=lambda s: (not bool(s.get("enabled", True)), str(s.get("time") or "99:99"), str(s.get("name") or "")),
            )
            return {
                "paused_all": self._paused_all,
                "timezone": self.tz_name,
                "server_time": now.strftime("%H:%M"),
                "schedules": [self._serialize(s, now=now) for s in ordered],
            }

    def set_paused_all(self, paused: bool) -> dict[str, Any]:
        with self._lock:
            self._paused_all = bool(paused)
            self._save_locked()
        return self.list_payload()

    def upsert_schedule(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValueError("Invalid JSON payload.")
        sched_id = str(payload.get("id") or "").strip()
        time_str = _normalize_time(payload.get("time"))
        days = _normalize_days(payload.get("days"))
        speaker = str(payload.get("speaker") or "").strip()
        if not speaker:
            raise ValueError("Target 'speaker' is required.")
        station = _normalize_station(payload.get("station"), validate_ssrf=self.validate_ssrf)
        name = (str(payload.get("name") or "").strip() or station["title"])[:80]
        volume = max(5, min(100, int(payload.get("volume", 28) or 28)))
        fade_in = bool(payload.get("fade_in", True))
        enabled = bool(payload.get("enabled", True))
        now_iso = datetime.now(timezone.utc).isoformat()

        with self._lock:
            existing_idx = next(
                (idx for idx, item in enumerate(self._schedules) if sched_id and item.get("id") == sched_id),
                None,
            )
            if existing_idx is not None:
                prev = self._schedules[existing_idx]
                record = {
                    **prev,
                    "name": name,
                    "enabled": enabled,
                    "time": time_str,
                    "days": days,
                    "speaker": speaker,
                    "volume": volume,
                    "fade_in": fade_in,
                    "duration_minutes": 0,
                    "station": station,
                    "updated_at": now_iso,
                }
                self._schedules[existing_idx] = record
                self._fired_minute.pop(record["id"], None)
            else:
                record = {
                    "id": sched_id or f"sched-{uuid.uuid4().hex[:10]}",
                    "name": name,
                    "enabled": enabled,
                    "time": time_str,
                    "days": days,
                    "speaker": speaker,
                    "volume": volume,
                    "fade_in": fade_in,
                    "duration_minutes": 0,
                    "station": station,
                    "last_run_at": None,
                    "last_status": "",
                    "last_error": "",
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
                self._schedules.append(record)
            self._save_locked()
            return self._serialize(record)

    def patch_schedule(self, sched_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(payload, dict):
            raise ValueError("Invalid JSON payload.")
        with self._lock:
            target = next((item for item in self._schedules if item.get("id") == sched_id), None)
            if target is None:
                return None
            if "name" in payload:
                n = str(payload.get("name") or "").strip()[:80]
                if n:
                    target["name"] = n
            if "enabled" in payload:
                target["enabled"] = bool(payload["enabled"])
                if target["enabled"]:
                    self._fired_minute.pop(sched_id, None)
            if "time" in payload:
                target["time"] = _normalize_time(payload["time"])
                self._fired_minute.pop(sched_id, None)
            if "days" in payload:
                target["days"] = _normalize_days(payload["days"])
            if "speaker" in payload:
                spk = str(payload.get("speaker") or "").strip()
                if not spk:
                    raise ValueError("Target 'speaker' cannot be empty.")
                target["speaker"] = spk
            if "volume" in payload:
                target["volume"] = max(5, min(100, int(payload["volume"])))
            if "fade_in" in payload:
                target["fade_in"] = bool(payload["fade_in"])
            if "station" in payload:
                target["station"] = _normalize_station(payload["station"], validate_ssrf=self.validate_ssrf)
            target["updated_at"] = datetime.now(timezone.utc).isoformat()
            self._save_locked()
            return self._serialize(target)

    def delete_schedule(self, sched_id: str) -> bool:
        with self._lock:
            before = len(self._schedules)
            self._schedules = [s for s in self._schedules if s.get("id") != sched_id]
            if len(self._schedules) == before:
                return False
            self._fired_minute.pop(sched_id, None)
            self._save_locked()
            return True

    def _run_gentle_fade_in(self, speaker: str, start_vol: int, target_vol: int, expected_url: str) -> None:
        if target_vol <= start_vol:
            return
        steps = 6
        step_delay = 4.0

        def _ramp() -> None:
            for i in range(1, steps + 1):
                time.sleep(step_delay)
                try:
                    status = self.backend_manager.get_status(scan=False)
                    active = status.get(speaker)
                    if not active or str(getattr(active, "url", "") or "").strip().lower() != expected_url.strip().lower():
                        return
                    next_vol = round(start_vol + (target_vol - start_vol) * (i / steps))
                    self.backend_manager.set_volume(speaker, next_vol)
                except Exception as exc:
                    logger.debug("Fade-in step skipped on %s: %s", speaker, exc)
                    return

        threading.Thread(target=_ramp, name=f"sched-fade-{speaker[:14]}", daemon=True).start()

    def execute_schedule(self, sched_id: str, *, manual: bool = False) -> dict[str, Any]:
        with self._lock:
            snap = next((dict(s) for s in self._schedules if s.get("id") == sched_id), None)
        if snap is None:
            raise KeyError(f"Schedule '{sched_id}' not found.")

        station = snap["station"]
        speaker = str(snap["speaker"])
        target_vol = max(5, min(100, int(snap.get("volume", 28))))
        fade_in = bool(snap.get("fade_in", True))
        initial_vol = min(target_vol, 8) if (fade_in and target_vol > 10) else target_vol

        run_ts = datetime.now(timezone.utc).isoformat()
        error_msg = ""
        cast_dict: dict[str, Any] | None = None
        try:
            entry = self.backend_manager.play_stream(speaker=speaker, station=station, volume=initial_vol)
            if self.eq_hub is not None:
                self.eq_hub.ensure_analyzer(entry.speaker, entry.url)
            cast_dict = entry.to_dict()
            if fade_in and target_vol > initial_vol:
                self._run_gentle_fade_in(entry.speaker, initial_vol, target_vol, entry.url)
        except Exception as exc:
            error_msg = str(exc)[:180]
            logger.warning("Schedule '%s' (%s) failed: %s", snap.get("name"), sched_id, error_msg)

        with self._lock:
            updated: dict[str, Any] | None = None
            for item in self._schedules:
                if item.get("id") == sched_id:
                    item["last_run_at"] = run_ts
                    item["last_status"] = "error" if error_msg else "ok"
                    item["last_error"] = error_msg
                    if not manual and not _normalize_days(item.get("days")):
                        item["enabled"] = False
                    updated = self._serialize(item)
                    break
            self._save_locked()

        if error_msg:
            raise RuntimeError(error_msg)
        return {"status": "triggered", "schedule": updated, "cast": cast_dict}

    def check_due_schedules(self, now: datetime | None = None) -> list[str]:
        ref = now or self._now_local()
        minute_key = ref.strftime("%Y-%m-%d %H:%M")
        hhmm = ref.strftime("%H:%M")
        today_key = WEEKDAY_TO_KEY[ref.weekday()]

        due_ids: list[str] = []
        with self._lock:
            if self._paused_all:
                return []
            for item in self._schedules:
                if not item.get("enabled", True):
                    continue
                if str(item.get("time") or "") != hhmm:
                    continue
                days = _normalize_days(item.get("days"))
                if days and today_key not in days:
                    continue
                sid = str(item["id"])
                if self._fired_minute.get(sid) == minute_key:
                    continue
                self._fired_minute[sid] = minute_key
                due_ids.append(sid)

        for sid in due_ids:
            threading.Thread(
                target=self._safe_execute_async,
                args=(sid,),
                name=f"sched-run-{sid[:14]}",
                daemon=True,
            ).start()
        return due_ids

    def _safe_execute_async(self, sched_id: str) -> None:
        try:
            self.execute_schedule(sched_id, manual=False)
        except Exception:
            pass

    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True

        def _loop() -> None:
            while not self._stop_event.is_set():
                try:
                    self.check_due_schedules()
                except Exception as exc:
                    logger.warning("RadioScheduler tick error: %s", exc)
                self._stop_event.wait(self.check_interval)

        threading.Thread(target=_loop, name="radio-scheduler", daemon=True).start()

    def stop(self) -> None:
        self._stop_event.set()
