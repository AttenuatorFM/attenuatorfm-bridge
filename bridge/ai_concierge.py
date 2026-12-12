"""Optional pluggable AI Radio Concierge (none | gemini | openai | ollama)."""

from __future__ import annotations

import json
from typing import Any

import requests

from bridge.config import BridgeConfig
from bridge.directory import discover_stations


def _extract_json_block(text: str) -> dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return json.loads(text[start : end + 1])
    return {}


def _ask_llm_for_filters(config: BridgeConfig, prompt: str) -> dict[str, Any]:
    system_prompt = (
        "Convert the user's radio mood request into a strict JSON object with keys: "
        '"summary" (short 1-sentence host intro), "tag" (single lowercase music genre word or empty), '
        '"country" (ISO-2 uppercase country code or empty), and "query" (short station keyword or empty).'
    )

    if config.ai_provider == "gemini" and config.gemini_api_key:
        resp = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={config.gemini_api_key}",
            json={
                "contents": [{"parts": [{"text": f"{system_prompt}\nUser request: {prompt}"}]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            timeout=15,
        )
        resp.raise_for_status()
        text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
        return _extract_json_block(text)

    if config.ai_provider == "openai" and config.openai_api_key:
        resp = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {config.openai_api_key}"},
            json={
                "model": "gpt-4o-mini",
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
            },
            timeout=15,
        )
        resp.raise_for_status()
        return _extract_json_block(resp.json()["choices"][0]["message"]["content"])

    if config.ai_provider == "ollama" and config.ollama_url:
        resp = requests.post(
            f"{config.ollama_url}/api/generate",
            json={
                "model": config.ollama_model,
                "prompt": f"{system_prompt}\nUser request: {prompt}",
                "format": "json",
                "stream": False,
            },
            timeout=25,
        )
        resp.raise_for_status()
        return _extract_json_block(resp.json().get("response", ""))

    return {}


def ai_discover(config: BridgeConfig, prompt: str, limit: int = 18) -> dict[str, Any]:
    plan: dict[str, Any] = {}
    if config.ai_enabled:
        try:
            plan = _ask_llm_for_filters(config, prompt)
        except Exception:
            plan = {}

    tag = str(plan.get("tag") or "").strip().lower()
    country = str(plan.get("country") or "").strip().upper()
    query = str(plan.get("query") or "").strip()
    if not (tag or country or query):
        query = prompt.strip()[:48]

    stations = discover_stations(mode="search", query=query, country=country, tag=tag, limit=limit)
    if not stations and query:
        stations = discover_stations(mode="search", tag=query.split()[0].lower(), limit=limit)

    summary = str(plan.get("summary") or f'Tuned stations matching "{prompt.strip()}".')
    return {
        "prompt": prompt,
        "summary": summary,
        "stations": stations,
    }
