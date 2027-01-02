"""AttenuatorFM Open Home Bridge — Flask WSGI Server & CLI Entrypoint.

Mounts the full Open Home Bridge API on BOTH `/radio/*` and `/*` so AttenuatorFM v1.0.0
connects seamlessly whether users enter `http://host:5005` or `https://radio.example.com/radio`.
"""

from __future__ import annotations

import json
import platform
import time
from typing import Any

from flask import Flask, Response, jsonify, request, stream_with_context

from bridge import __version__
from bridge.ai_concierge import ai_discover
from bridge.audio_analyzer import EQHub
from bridge.auth import handle_app_login_get, handle_app_login_post, is_authorized
from bridge.backends.base import MultiBackendManager, SpeakerBackend
from bridge.backends.chromecast import ChromecastBackend
from bridge.backends.homeassistant import HomeAssistantBackend
from bridge.backends.sonos import SonosBackend
from bridge.config import BridgeConfig
from bridge.directory import discover_stations, fetch_icy_track, probe_batch
from bridge.presets_store import PresetsStore
from bridge.scheduler import RadioScheduler


def build_backend_manager(config: BridgeConfig) -> MultiBackendManager:
    instances: list[SpeakerBackend] = []
    for name in config.backends:
        if name in {"chromecast", "cast"}:
            instances.append(
                ChromecastBackend(
                    ignore_local_audio_inputs=config.ignore_local_audio_inputs,
                    cast_self_heal=config.cast_self_heal,
                    relay_enabled=config.relay_enabled,
                    relay_port=config.relay_port,
                )
            )
        elif name in {"homeassistant", "ha"}:
            instances.append(HomeAssistantBackend(config.ha_url, config.ha_token, config.ha_entities))
        elif name == "sonos":
            instances.append(SonosBackend())
    return MultiBackendManager(instances, ignore_speakers=config.ignore_speakers)


def create_app(
    config: BridgeConfig | None = None,
    backend_manager: MultiBackendManager | None = None,
    start_scheduler: bool = True,
) -> Flask:
    cfg = config or BridgeConfig()
    presets = PresetsStore(cfg.data_dir / "presets.json")
    manager = backend_manager or build_backend_manager(cfg)
    eq_hub = EQHub(enabled=cfg.enable_live_eq, max_streams=cfg.max_concurrent_eq_streams)
    scheduler = RadioScheduler(
        data_file=cfg.data_dir / "schedules.json",
        backend_manager=manager,
        eq_hub=eq_hub,
        timezone_name=cfg.bridge_timezone,
    )
    if start_scheduler and cfg.enable_scheduler:
        scheduler.start()

    flask_app = Flask(__name__)
    flask_app.config["RADIO_SCHEDULER"] = scheduler

    def require_auth() -> Response | None:
        if not is_authorized(request, cfg):
            return jsonify({"error": "Unauthorized — please sign into your Home Bridge."}), 401
        return None

    def register_dual(path: str, methods: list[str], func: Any) -> None:
        endpoint = f"ep_{path.strip('/').replace('/', '_').replace('<', '').replace('>', '')}_{'_'.join(methods)}"
        flask_app.add_url_rule(path, endpoint=f"{endpoint}_root", view_func=func, methods=methods)
        flask_app.add_url_rule(f"/radio{path}", endpoint=f"{endpoint}_radio", view_func=func, methods=methods)

    # --- Auth Endpoints ---
    def app_login() -> Response:
        if request.method == "POST":
            return handle_app_login_post(request, cfg)
        return handle_app_login_get(request, cfg)

    def auth_me() -> Response:
        if not is_authorized(request, cfg):
            return jsonify({"authenticated": False}), 401
        return jsonify({"authenticated": True, "auth_mode": cfg.auth_mode, "version": __version__})

    register_dual("/auth/app-login", ["GET", "POST"], app_login)
    register_dual("/auth/me", ["GET"], auth_me)

    # --- Health & Discovery ---
    def api_health() -> Response:
        return jsonify(
            {
                "status": "ok",
                "version": __version__,
                "catt_available": manager.is_available,
                "backends": [b.name for b in manager.backends],
                "ai_enabled": cfg.ai_enabled,
                "live_eq_enabled": eq_hub.enabled,
                "relay_enabled": cfg.relay_enabled,
                "schedules_enabled": cfg.enable_scheduler,
                "timezone": scheduler.tz_name,
                "auth_mode": cfg.auth_mode,
                "default_volume": cfg.default_volume,
            }
        )

    def api_speakers() -> Response:
        if err := require_auth():
            return err
        refresh = request.args.get("refresh", "").lower() in {"1", "true", "yes"}
        speakers = [s.to_dict() for s in manager.discover_speakers(refresh=refresh)]
        return jsonify({"speakers": speakers})

    def api_status() -> Response:
        if err := require_auth():
            return err
        scan = request.args.get("scan", "").lower() in {"1", "true", "yes"}
        np = {name: entry.to_dict() for name, entry in manager.get_status(scan=scan).items()}
        return jsonify({"now_playing": np})

    # --- Presets CRUD ---
    def api_presets() -> Response:
        if err := require_auth():
            return err
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            try:
                saved = presets.upsert_preset(body)
                return jsonify({"status": "saved", "preset": saved}), 201
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
        return jsonify({"presets": presets.list_presets()})

    def api_delete_preset(slug: str) -> Response:
        if err := require_auth():
            return err
        if not presets.delete_preset(slug):
            return jsonify({"error": f"Preset '{slug}' not found."}), 404
        return jsonify({"status": "deleted", "slug": slug})

    # --- Program Timer / Radio Schedules CRUD ---
    def api_schedules() -> Response:
        if err := require_auth():
            return err
        if request.method == "POST":
            body = request.get_json(silent=True) or {}
            try:
                saved = scheduler.upsert_schedule(body)
                return jsonify({"status": "saved", "schedule": saved}), 201
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
        return jsonify(scheduler.list_payload())

    def api_schedules_pause_all() -> Response:
        if err := require_auth():
            return err
        body = request.get_json(silent=True) or {}
        return jsonify(scheduler.set_paused_all(bool(body.get("paused_all", False))))

    def api_schedule_item(sched_id: str) -> Response:
        if err := require_auth():
            return err
        if request.method == "DELETE":
            if not scheduler.delete_schedule(sched_id):
                return jsonify({"error": f"Schedule '{sched_id}' not found."}), 404
            return jsonify({"status": "deleted", "id": sched_id})
        body = request.get_json(silent=True) or {}
        try:
            updated = scheduler.patch_schedule(sched_id, body)
            if updated is None:
                return jsonify({"error": f"Schedule '{sched_id}' not found."}), 404
            return jsonify({"status": "updated", "schedule": updated})
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

    def api_schedule_run(sched_id: str) -> Response:
        if err := require_auth():
            return err
        try:
            return jsonify(scheduler.execute_schedule(sched_id, manual=True))
        except KeyError as exc:
            return jsonify({"error": str(exc)}), 404
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500

    # --- Cast / Playback / Volume / Stop ---
    def api_cast() -> Response:
        if err := require_auth():
            return err
        body = request.get_json(silent=True) or {}
        slug = str(body.get("preset") or "").strip()
        speaker = str(body.get("speaker") or "").strip()
        volume = body.get("volume")
        station = presets.get_by_slug(slug)
        if not station:
            return jsonify({"error": f"Preset '{slug}' not found."}), 404
        if not speaker:
            return jsonify({"error": "Speaker name is required."}), 400
        try:
            entry = manager.play_stream(speaker=speaker, station=station, volume=volume)
            eq_hub.ensure_analyzer(speaker, entry.url)
            return jsonify({"status": "playing", "cast": entry.to_dict()})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500

    def api_cast_raw() -> Response:
        if err := require_auth():
            return err
        body = request.get_json(silent=True) or {}
        speaker = str(body.get("speaker") or "").strip()
        url = str(body.get("url") or "").strip()
        if not speaker or not url:
            return jsonify({"error": "Both 'speaker' and 'url' are required."}), 400
        try:
            entry = manager.play_stream(speaker=speaker, station=body, volume=body.get("volume"))
            eq_hub.ensure_analyzer(speaker, entry.url)
            return jsonify({"status": "playing", "cast": entry.to_dict()})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500

    def api_cast_search() -> Response:
        if err := require_auth():
            return err
        body = request.get_json(silent=True) or {}
        name = str(body.get("name") or "").strip()
        speaker = str(body.get("speaker") or "").strip()
        if not name:
            return jsonify({"error": "Station name is required."}), 400
        if not speaker:
            spks = manager.discover_speakers()
            if not spks:
                return jsonify({"error": "No speakers available."}), 404
            speaker = spks[0].name
        matches = discover_stations(mode="search", query=name, limit=5)
        if not matches:
            return jsonify({"error": f"No station found matching '{name}'."}), 404
        try:
            entry = manager.play_stream(speaker=speaker, station=matches[0], volume=body.get("volume"))
            eq_hub.ensure_analyzer(speaker, entry.url)
            return jsonify({"status": "playing", "cast": entry.to_dict()})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500

    def api_stop() -> Response:
        if err := require_auth():
            return err
        body = request.get_json(silent=True) or {}
        speaker = str(body.get("speaker") or "").strip() or None
        stopped = manager.stop(speaker=speaker)
        eq_hub.stop_speaker(speaker)
        return jsonify({"stopped": stopped})

    def api_volume() -> Response:
        if err := require_auth():
            return err
        body = request.get_json(silent=True) or {}
        speaker = str(body.get("speaker") or "").strip()
        if not speaker or "volume" not in body:
            return jsonify({"error": "Both 'speaker' and 'volume' are required."}), 400
        try:
            vol = manager.set_volume(speaker=speaker, volume=int(body["volume"]))
            return jsonify({"speaker": speaker, "volume": vol})
        except Exception as exc:
            return jsonify({"error": str(exc)}), 500

    # --- Global Discovery, Probing, AI Concierge, Track RDS ---
    def api_discover() -> Response:
        if err := require_auth():
            return err
        stations = discover_stations(
            mode=request.args.get("mode", "top"),
            query=request.args.get("q", ""),
            country=request.args.get("country", ""),
            tag=request.args.get("tag", ""),
            sort=request.args.get("sort", "votes"),
            limit=int(request.args.get("limit", "30")),
        )
        return jsonify({"stations": stations})

    def api_probe_batch() -> Response:
        if err := require_auth():
            return err
        body = request.get_json(silent=True) or {}
        urls = body.get("urls") or []
        return jsonify({"results": probe_batch(urls)})

    def api_ai_discover() -> Response:
        if err := require_auth():
            return err
        body = request.get_json(silent=True) or {}
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return jsonify({"error": "Prompt is required."}), 400
        return jsonify(ai_discover(cfg, prompt=prompt, limit=int(body.get("limit") or 18)))

    def api_ai_cast() -> Response:
        if err := require_auth():
            return err
        body = request.get_json(silent=True) or {}
        prompt = str(body.get("prompt") or "").strip()
        speaker = str(body.get("speaker") or "").strip()
        if not prompt:
            return jsonify({"error": "Prompt is required."}), 400
        if not speaker:
            spks = manager.discover_speakers()
            if not spks:
                return jsonify({"error": "No speakers available."}), 404
            speaker = spks[0].name
        res = ai_discover(cfg, prompt=prompt, limit=5)
        if not res["stations"]:
            return jsonify({"error": "No matching stations found."}), 404
        entry = manager.play_stream(speaker=speaker, station=res["stations"][0], volume=body.get("volume"))
        eq_hub.ensure_analyzer(speaker, entry.url)
        return jsonify({"status": "playing", "cast": entry.to_dict(), "summary": res["summary"]})

    def api_track() -> Response:
        if err := require_auth():
            return err
        url = str(request.args.get("url") or "").strip()
        return jsonify({"track": fetch_icy_track(url) if url else ""})

    # --- Optional 30fps Live Cast EQ SSE & Frame Polling ---
    def api_eq_frames() -> Response:
        if err := require_auth():
            return err
        speaker = str(request.args.get("speaker") or "").strip()
        since = int(request.args.get("since") or "0")
        delay = float(request.args.get("delay") or "1.8")
        status_map = manager.get_status(scan=False)
        entry = status_map.get(speaker)
        if not entry or not eq_hub.enabled:
            return jsonify({"live": False, "frames": []})
        analyzer = eq_hub.ensure_analyzer(speaker, entry.url)
        frames = analyzer.latest_since(since, delay=delay) if analyzer else []
        return jsonify({"live": bool(frames), "frames": frames})

    def api_eq_stream() -> Response:
        if err := require_auth():
            return err
        speaker = str(request.args.get("speaker") or "").strip()
        delay = float(request.args.get("delay") or "1.8")
        if not eq_hub.enabled:
            return jsonify({"error": "Live server-side EQ is disabled."}), 503
        if not eq_hub.semaphore.acquire(blocking=False):
            return jsonify({"error": "Too many active EQ streams."}), 429

        def generate():
            last_seq = 0
            started = time.time()
            try:
                while time.time() - started < 180:
                    entry = manager.get_status(scan=False).get(speaker)
                    if not entry:
                        yield f"event: idle\ndata: {json.dumps({'live': False})}\n\n"
                        time.sleep(1.0)
                        continue
                    analyzer = eq_hub.ensure_analyzer(speaker, entry.url)
                    if not analyzer:
                        time.sleep(1.0)
                        continue
                    frame = analyzer.wait_next_frame(last_seq, delay=delay, timeout=0.5)
                    if frame:
                        last_seq = frame["seq"]
                        yield f"data: {json.dumps(frame)}\n\n"
            finally:
                eq_hub.semaphore.release()

        return Response(
            stream_with_context(generate()),
            mimetype="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    register_dual("/api/health", ["GET"], api_health)
    register_dual("/api/speakers", ["GET"], api_speakers)
    register_dual("/api/status", ["GET"], api_status)
    register_dual("/api/presets", ["GET", "POST"], api_presets)
    register_dual("/api/presets/<slug>", ["DELETE"], api_delete_preset)
    register_dual("/api/schedules", ["GET", "POST"], api_schedules)
    register_dual("/api/schedules/pause_all", ["POST"], api_schedules_pause_all)
    register_dual("/api/schedules/<sched_id>", ["PATCH", "PUT", "DELETE"], api_schedule_item)
    register_dual("/api/schedules/<sched_id>/run", ["POST"], api_schedule_run)
    register_dual("/api/cast", ["POST"], api_cast)
    register_dual("/api/cast_raw", ["POST"], api_cast_raw)
    register_dual("/api/cast_search", ["POST"], api_cast_search)
    register_dual("/api/stop", ["POST"], api_stop)
    register_dual("/api/volume", ["POST"], api_volume)
    register_dual("/api/discover", ["GET"], api_discover)
    register_dual("/api/probe_batch", ["POST"], api_probe_batch)
    register_dual("/api/ai_discover", ["POST"], api_ai_discover)
    register_dual("/api/ai_cast", ["POST"], api_ai_cast)
    register_dual("/api/track", ["GET"], api_track)
    register_dual("/api/eq_frames", ["GET"], api_eq_frames)
    register_dual("/api/eq_stream", ["GET"], api_eq_stream)

    return flask_app


app = create_app()


def main() -> None:
    cfg = BridgeConfig()
    print(f"AttenuatorFM Home Bridge v{__version__} listening on http://{cfg.host}:{cfg.port}")
    print(f"Backends: {', '.join(cfg.backends)} | Auth: {cfg.auth_mode} | Live EQ: {cfg.enable_live_eq}")
    if platform.system() == "Windows":
        from waitress import serve  # type: ignore

        serve(app, host=cfg.host, port=cfg.port, threads=16)
    else:
        app.run(host=cfg.host, port=cfg.port, threaded=True)


if __name__ == "__main__":
    main()
