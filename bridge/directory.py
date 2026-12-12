"""Global station discovery (Radio-Browser + SSRF-safe stream probing & ICY RDS)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import requests

from bridge.config import is_safe_public_stream_url

RADIO_BROWSER_MIRRORS = [
    "https://de1.api.radio-browser.info",
    "https://de2.api.radio-browser.info",
    "https://at1.api.radio-browser.info",
    "https://nl1.api.radio-browser.info",
]
USER_AGENT = "AttenuatorFM-Bridge/1.0 (+https://github.com/attenuatorfm-bridge)"


def _normalize_rb_station(raw: dict[str, Any]) -> dict[str, Any]:
    url = str(raw.get("url_resolved") or raw.get("url") or "").strip()
    tags_raw = raw.get("tags") or ""
    tags = [t.strip() for t in tags_raw.split(",") if t.strip()][:6] if isinstance(tags_raw, str) else list(tags_raw)
    return {
        "title": str(raw.get("name") or "Live Radio").strip(),
        "url": url,
        "country": str(raw.get("country") or ""),
        "countrycode": str(raw.get("countrycode") or ""),
        "tags": tags,
        "codec": str(raw.get("codec") or ""),
        "bitrate": int(raw.get("bitrate") or 0),
        "favicon": str(raw.get("favicon") or ""),
        "votes": int(raw.get("votes") or 0),
        "clickcount": int(raw.get("clickcount") or 0),
    }


def discover_stations(
    mode: str = "top",
    query: str = "",
    country: str = "",
    tag: str = "",
    sort: str = "votes",
    limit: int = 30,
) -> list[dict[str, Any]]:
    limit = max(1, min(60, int(limit)))
    params: dict[str, Any] = {
        "limit": limit,
        "hidebroken": "true",
        "order": "clickcount" if sort == "clicks" else "votes",
        "reverse": "true",
    }
    if mode == "search":
        path = "/json/stations/search"
        if query:
            params["name"] = query
        if country:
            params["countrycode"] = country.upper()
        if tag:
            params["tag"] = tag.lower()
    else:
        path = "/json/stations/search" if country else f"/json/stations/{'topclick' if sort == 'clicks' else 'topvote'}/{limit}"
        if country:
            params["countrycode"] = country.upper()

    for mirror in RADIO_BROWSER_MIRRORS:
        try:
            resp = requests.get(f"{mirror}{path}", params=params, headers={"User-Agent": USER_AGENT}, timeout=8)
            if resp.ok:
                items = resp.json()
                if isinstance(items, list):
                    return [_normalize_rb_station(s) for s in items if s.get("url_resolved") or s.get("url")]
        except Exception:
            continue
    return []


def probe_single_stream(url: str) -> dict[str, Any]:
    if not is_safe_public_stream_url(url):
        return {"online": False, "status": 0, "error": "Blocked non-public URL"}
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Icy-MetaData": "1"},
            timeout=5,
            stream=True,
            allow_redirects=True,
        )
        ok = 200 <= resp.status_code < 400
        ct = resp.headers.get("Content-Type", "")
        resp.close()
        return {"online": ok, "status": resp.status_code, "content_type": ct}
    except Exception as exc:
        return {"online": False, "status": 0, "error": str(exc)[:80]}


def probe_batch(urls: list[str]) -> dict[str, dict[str, Any]]:
    unique = [u for u in dict.fromkeys(urls) if isinstance(u, str) and u.strip()][:30]
    results: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(probe_single_stream, u): u for u in unique}
        for fut, url in futures.items():
            try:
                results[url] = fut.result(timeout=7)
            except Exception:
                results[url] = {"online": False, "status": 0}
    return results


def fetch_icy_track(url: str) -> str:
    if not is_safe_public_stream_url(url):
        return ""
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": USER_AGENT, "Icy-MetaData": "1"},
            timeout=5,
            stream=True,
            allow_redirects=True,
        )
        metaint = int(resp.headers.get("icy-metaint") or "0")
        if metaint <= 0 or metaint > 262_144:
            resp.close()
            return ""
        raw = resp.raw.read(metaint + 4096)
        resp.close()
        if len(raw) <= metaint:
            return ""
        length = raw[metaint] * 16
        meta = raw[metaint + 1 : metaint + 1 + length].decode("utf-8", errors="ignore")
        marker = "StreamTitle='"
        idx = meta.find(marker)
        if idx < 0:
            return ""
        rest = meta[idx + len(marker) :]
        end = rest.find("';")
        return (rest[:end] if end >= 0 else rest).strip()
    except Exception:
        return ""
