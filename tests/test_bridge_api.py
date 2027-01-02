"""Automated unit and HTTP API tests for AttenuatorFM Open Home Bridge."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from bridge.backends.base import MultiBackendManager, NowPlayingInfo, SpeakerBackend, SpeakerInfo
from bridge.config import BridgeConfig, is_private_client_ip, is_safe_public_stream_url
from bridge.server import create_app


class MockSpeakerBackend(SpeakerBackend):
    name = "mock"

    def __init__(self) -> None:
        self._speakers = [
            SpeakerInfo(name="Kitchen", is_group=False, backend="mock", model="Mock One"),
            SpeakerInfo(name="Downstairs Group", is_group=True, backend="mock", model="Mock Group"),
            SpeakerInfo(name="Living Room", is_group=False, backend="mock", model="Mock Five"),
        ]
        self._playing: dict[str, NowPlayingInfo] = {}

    def discover_speakers(self, refresh: bool = False) -> list[SpeakerInfo]:
        return list(self._speakers)

    def play_stream(self, speaker: str, station: dict[str, Any], volume: int | None = None) -> NowPlayingInfo:
        entry = NowPlayingInfo(
            speaker=speaker,
            title=str(station.get("title") or "Untitled"),
            url=str(station.get("url") or ""),
            slug=station.get("slug"),
            country=str(station.get("country") or ""),
            codec=str(station.get("codec") or ""),
            bitrate=int(station.get("bitrate") or 0),
            favicon=str(station.get("favicon") or ""),
            volume=volume if volume is not None else 35,
            external=False,
        )
        self._playing[speaker] = entry
        return entry

    def stop(self, speaker: str | None = None) -> list[str]:
        if speaker:
            if speaker in self._playing:
                del self._playing[speaker]
                return [speaker]
            return []
        stopped = list(self._playing.keys())
        self._playing.clear()
        return stopped

    def set_volume(self, speaker: str, volume: int) -> int:
        clamped = max(0, min(100, int(volume)))
        if speaker in self._playing:
            self._playing[speaker].volume = clamped
        return clamped

    def get_status(self, scan: bool = False) -> dict[str, NowPlayingInfo]:
        return dict(self._playing)


class BridgeAPITestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmpdir.name)
        self.backend = MockSpeakerBackend()
        self.manager = MultiBackendManager([self.backend])

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def _make_client(self, **cfg_overrides: Any):
        defaults: dict[str, Any] = {
            "auth_mode": "pin",
            "bridge_pin": "2026",
            "bridge_token": "",
            "session_secret": "test-session-secret-0123456789abcdef",
            "enable_live_eq": False,
            "data_dir": self.data_dir,
        }
        defaults.update(cfg_overrides)
        cfg = BridgeConfig(**defaults)
        app = create_app(config=cfg, backend_manager=self.manager, start_scheduler=False)
        app.testing = True
        return app.test_client()

    def _login_pin(self, client, pin: str = "2026", prefix: str = "/radio") -> str:
        resp = client.post(
            f"{prefix}/auth/app-login",
            data={"redirect": "attenuator://auth-callback", "credential": pin},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        loc = resp.headers["Location"]
        self.assertTrue(loc.startswith("attenuator://auth-callback#token="))
        return unquote(loc.split("#token=", 1)[1])

    def test_dual_mount_health(self) -> None:
        client = self._make_client()
        for path in ("/api/health", "/radio/api/health"):
            res = client.get(path)
            self.assertEqual(res.status_code, 200)
            data = res.get_json()
            self.assertEqual(data["status"], "ok")
            self.assertTrue(data["catt_available"])
            self.assertEqual(data["backends"], ["mock"])
            self.assertEqual(data["auth_mode"], "pin")

    def test_pin_auth_handoff_and_dual_routes(self) -> None:
        client = self._make_client()

        # Unauthenticated requests blocked
        self.assertEqual(client.get("/api/speakers").status_code, 401)
        self.assertEqual(client.get("/radio/auth/me").status_code, 401)

        # Invalid redirect rejected (open-redirect defense)
        bad = client.get("/radio/auth/app-login?redirect=https://evil.example/steal")
        self.assertEqual(bad.status_code, 400)

        # Login page renders
        page = client.get("/radio/auth/app-login?redirect=attenuator://auth-callback")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"HOME BRIDGE PIN", page.data)

        # Wrong PIN rejected
        wrong = client.post(
            "/radio/auth/app-login",
            data={"redirect": "attenuator://auth-callback", "credential": "0000"},
        )
        self.assertEqual(wrong.status_code, 401)

        # Correct PIN yields signed bearer token
        token = self._login_pin(client, pin="2026")
        headers = {"Authorization": f"Bearer {token}"}

        me = client.get("/radio/auth/me", headers=headers)
        self.assertEqual(me.status_code, 200)
        self.assertTrue(me.get_json()["authenticated"])

        # Same token works on both /api/* and /radio/api/*
        for path in ("/api/speakers", "/radio/api/speakers"):
            spks = client.get(path, headers=headers)
            self.assertEqual(spks.status_code, 200)
            names = [s["name"] for s in spks.get_json()["speakers"]]
            # Groups sorted first, then alphabetical rooms
            self.assertEqual(names, ["Downstairs Group", "Kitchen", "Living Room"])

    def test_static_token_auth(self) -> None:
        client = self._make_client(auth_mode="token", bridge_token="super-secret-static-token")
        self.assertEqual(client.get("/api/speakers").status_code, 401)

        ok = client.get("/api/speakers", headers={"Authorization": "Bearer super-secret-static-token"})
        self.assertEqual(ok.status_code, 200)

        # App login form also accepts static token
        resp = client.post(
            "/auth/app-login",
            data={"redirect": "attenuator://auth-callback", "credential": "super-secret-static-token"},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers["Location"].startswith("attenuator://auth-callback#token="))

    def test_none_auth_lan_and_public_guard(self) -> None:
        client = self._make_client(auth_mode="none", allow_insecure_public=False)

        # Loopback auto-handoff succeeds
        lan_login = client.get(
            "/radio/auth/app-login?redirect=attenuator://auth-callback",
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        )
        self.assertEqual(lan_login.status_code, 302)
        self.assertTrue(lan_login.headers["Location"].startswith("attenuator://auth-callback#token="))

        # Tailscale CGNAT IP succeeds
        ts_resp = client.get("/api/speakers", headers={"X-Forwarded-For": "100.100.12.34"})
        self.assertEqual(ts_resp.status_code, 200)

        # Public internet IP blocked
        pub_login = client.get(
            "/radio/auth/app-login?redirect=attenuator://auth-callback",
            headers={"X-Forwarded-For": "8.8.8.8"},
        )
        self.assertEqual(pub_login.status_code, 403)
        pub_api = client.get("/api/speakers", headers={"X-Forwarded-For": "8.8.8.8"})
        self.assertEqual(pub_api.status_code, 401)

    def test_presets_crud(self) -> None:
        client = self._make_client(auth_mode="none")

        # Starter preset present out of the box
        initial = client.get("/api/presets").get_json()["presets"]
        self.assertEqual(len(initial), 1)
        self.assertEqual(initial[0]["slug"], "bbc-radio-1")

        # Create custom preset
        created = client.post(
            "/api/presets",
            json={
                "title": "FIP Paris",
                "url": "https://icecast.radiofrance.fr/fip-hifi.aac",
                "country": "France",
                "codec": "AAC",
                "bitrate": 192,
            },
        )
        self.assertEqual(created.status_code, 201)
        slug = created.get_json()["preset"]["slug"]
        self.assertEqual(slug, "fip-paris")

        # Verify persisted via /radio/api/presets
        listed = client.get("/radio/api/presets").get_json()["presets"]
        self.assertEqual([p["slug"] for p in listed], ["bbc-radio-1", "fip-paris"])

        # Delete custom preset
        deleted = client.delete(f"/api/presets/{slug}")
        self.assertEqual(deleted.status_code, 200)

        # Deleting missing preset returns 404
        missing = client.delete("/api/presets/does-not-exist")
        self.assertEqual(missing.status_code, 404)

    def test_playback_volume_and_stop_lifecycle(self) -> None:
        client = self._make_client(auth_mode="none")

        # Cast starter preset
        cast = client.post(
            "/radio/api/cast",
            json={"preset": "bbc-radio-1", "speaker": "Downstairs Group", "volume": 40},
        )
        self.assertEqual(cast.status_code, 200)
        self.assertEqual(cast.get_json()["cast"]["title"], "BBC Radio 1")
        self.assertEqual(cast.get_json()["cast"]["volume"], 40)

        # Status reflects active speaker
        status = client.get("/api/status?scan=1").get_json()["now_playing"]
        self.assertIn("Downstairs Group", status)

        # Cast raw stream to second speaker
        raw = client.post(
            "/api/cast_raw",
            json={
                "speaker": "Kitchen",
                "url": "https://stream.example.org/jazz.mp3",
                "title": "Tokyo Late Jazz",
                "volume": 25,
            },
        )
        self.assertEqual(raw.status_code, 200)
        self.assertEqual(raw.get_json()["cast"]["title"], "Tokyo Late Jazz")

        # Volume updates and clamps to 0..100
        vol = client.post("/api/volume", json={"speaker": "Kitchen", "volume": 150})
        self.assertEqual(vol.status_code, 200)
        self.assertEqual(vol.get_json()["volume"], 100)

        # Stop single speaker
        stop_one = client.post("/api/stop", json={"speaker": "Kitchen"})
        self.assertEqual(stop_one.status_code, 200)
        self.assertEqual(stop_one.get_json()["stopped"], ["Kitchen"])

        # Stop remaining speakers
        stop_all = client.post("/api/stop", json={})
        self.assertEqual(stop_all.status_code, 200)
        self.assertEqual(stop_all.get_json()["stopped"], ["Downstairs Group"])

        # Status is now empty
        self.assertEqual(client.get("/api/status").get_json()["now_playing"], {})

    def test_live_eq_disabled_behavior(self) -> None:
        client = self._make_client(auth_mode="none", enable_live_eq=False)
        frames = client.get("/api/eq_frames?speaker=Kitchen")
        self.assertEqual(frames.status_code, 200)
        self.assertFalse(frames.get_json()["live"])

        stream = client.get("/api/eq_stream?speaker=Kitchen")
        self.assertEqual(stream.status_code, 503)

    def test_ssrf_and_private_ip_guards(self) -> None:
        # Private client IP checks
        self.assertTrue(is_private_client_ip("127.0.0.1"))
        self.assertTrue(is_private_client_ip("192.168.1.42"))
        self.assertTrue(is_private_client_ip("10.0.0.12"))
        self.assertTrue(is_private_client_ip("100.88.14.9"))  # Tailscale CGNAT
        self.assertFalse(is_private_client_ip("8.8.8.8"))
        self.assertFalse(is_private_client_ip("1.1.1.1"))

        # SSRF stream URL checks
        blocked_urls = [
            "http://127.0.0.1:5005/api/health",
            "http://localhost:8080/internal",
            "http://192.168.1.10/stream.mp3",
            "http://10.0.0.5/audio",
            "http://169.254.169.254/latest/meta-data/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://speaker.local/stream",
            "file:///etc/passwd",
            "ftp://1.1.1.1/file.mp3",
        ]
        for url in blocked_urls:
            self.assertFalse(is_safe_public_stream_url(url), f"Expected SSRF block for {url}")

        self.assertTrue(is_safe_public_stream_url("https://1.1.1.1/stream.mp3"))

    def test_chromecast_hls_hints_and_crash_self_heal(self) -> None:
        from types import SimpleNamespace
        from bridge.backends.chromecast import ChromecastBackend

        played_calls: list[dict[str, Any]] = []

        class FakeMediaController:
            def __init__(self) -> None:
                self.status = SimpleNamespace(player_state="PLAYING", content_id="", title="")

            def play_media(self, url: str, mime: str, **kwargs: Any) -> None:
                played_calls.append({"url": url, "mime": mime, **kwargs})
                self.status = SimpleNamespace(player_state="PLAYING", content_id=url, title=kwargs.get("title", ""))

            def block_until_active(self, timeout: float = 10) -> None:
                pass

        class FakeCast:
            def __init__(self) -> None:
                self.app_id = "CC1AD845"
                self.status = SimpleNamespace(volume_level=0.35, session_id="sess-1")
                self.media_controller = FakeMediaController()

            def wait(self, timeout: float = 8) -> None:
                pass

            def set_volume(self, level: float) -> None:
                self.status.volume_level = level

            def quit_app(self) -> None:
                self.app_id = ""

        backend = ChromecastBackend()
        fake = FakeCast()
        backend._devices["Downstairs"] = fake

        station = {
            "slug": "bbc-radio-1",
            "title": "BBC Radio 1",
            "url": "https://a.files.bbci.co.uk/ms6/live/3441A116-B12E-4D2F-ACA8-C1984642FA4B/audio/simulcast/hls/nonuk/pc_hd_abr_v2/cf/bbc_radio_one.m3u8",
            "codec": "HLS",
            "bitrate": 96,
        }
        backend.play_stream("Downstairs", station, volume=33)
        self.assertEqual(len(played_calls), 1)
        self.assertEqual(played_calls[0]["mime"], "application/vnd.apple.mpegurl")
        self.assertEqual(
            played_calls[0]["media_info"],
            {"hlsSegmentFormat": "ts", "hlsVideoSegmentFormat": "mpeg2_ts"},
        )

        # Simulate blank CC1AD845 OOM-crash & relaunch past 12s startup grace
        backend._started_at["Downstairs"] -= 60.0
        fake.status.session_id = "sess-2-blank"
        fake.media_controller.status = SimpleNamespace(player_state="UNKNOWN", content_id="", title="")

        # get_status() should detect the blank relaunch and auto-recover cleanly
        status = backend.get_status(scan=False)
        self.assertIn("Downstairs", status)
        self.assertEqual(len(played_calls), 2)

        # Exhaust recovery budget (3 retries in 15 min) -> should prune cleanly so app drops to Standby
        for _ in range(3):
            backend._started_at["Downstairs"] -= 60.0
            fake.status.session_id = f"sess-crash-{_}"
            fake.media_controller.status = SimpleNamespace(player_state="UNKNOWN", content_id="", title="")
            status = backend.get_status(scan=False)
        self.assertNotIn("Downstairs", status)

    def test_homeassistant_hls_payload_and_unavailable_pruning(self) -> None:
        from unittest.mock import MagicMock, patch
        from bridge.backends.homeassistant import HomeAssistantBackend

        ha = HomeAssistantBackend("http://ha.local:8123", "tok")
        ha._name_to_entity["Living Room"] = "media_player.living_room"

        mock_post = MagicMock()
        mock_post.raise_for_status.return_value = None
        with patch("bridge.backends.homeassistant.requests.post", return_value=mock_post) as patched_post:
            ha.play_stream(
                "Living Room",
                {
                    "title": "BBC Radio 1",
                    "url": "https://a.files.bbci.co.uk/ms6/live/test/bbc_radio_one.m3u8",
                    "codec": "HLS",
                },
            )
            sent_json = patched_post.call_args.kwargs["json"]
            self.assertEqual(sent_json["media_content_type"], "application/vnd.apple.mpegurl")
            self.assertEqual(
                sent_json["extra"]["media_info"],
                {"hlsSegmentFormat": "ts", "hlsVideoSegmentFormat": "mpeg2_ts"},
            )

        mock_get = MagicMock(ok=True)
        mock_get.json.return_value = [
            {
                "entity_id": "media_player.living_room",
                "state": "unavailable",
                "attributes": {"friendly_name": "Living Room"},
            }
        ]
        with patch("bridge.backends.homeassistant.requests.get", return_value=mock_get):
            st = ha.get_status(scan=True)
            self.assertNotIn("Living Room", st)

    def test_chromecast_ignores_wired_aux_local_audio(self) -> None:
        from types import SimpleNamespace
        from bridge.backends.chromecast import ChromecastBackend

        class FakeAuxCast:
            def __init__(self) -> None:
                self.app_id = "BDC14BAC"
                self.app_display_name = "Local Audio"
                self.status = SimpleNamespace(volume_level=0.4, session_id="aux-1", status_text="AUX")
                self.media_controller = SimpleNamespace(
                    status=SimpleNamespace(player_state="PLAYING", content_id="", title="AUX")
                )

            def wait(self, timeout: float = 3) -> None:
                pass

        backend = ChromecastBackend()
        aux_cast = FakeAuxCast()
        backend._devices["TV Speaker Left"] = aux_cast
        self.assertTrue(backend._is_local_hardware_input(aux_cast))
        # Even if scan runs, AUX local audio must never pollute now_playing
        self.assertNotIn("TV Speaker Left", backend.get_status(scan=False))

        # When opt-out is explicitly configured, local inputs are not filtered
        opt_out = ChromecastBackend(ignore_local_audio_inputs=False, cast_self_heal=False)
        self.assertFalse(opt_out._is_local_hardware_input(aux_cast))

    def test_ignore_speakers_denylist_filters_discovery_and_status(self) -> None:
        manager = MultiBackendManager([self.backend], ignore_speakers=["Kitchen", "  living room  "])
        names = [s.name for s in manager.discover_speakers()]
        self.assertEqual(names, ["Downstairs Group"])

        # Ignored speaker is also excluded from merged get_status()
        self.backend.play_stream("Kitchen", {"title": "AUX", "url": "cast://BDC14BAC/Kitchen"})
        self.backend.play_stream("Downstairs Group", {"title": "BBC Radio 1", "url": "https://example.org/r1.m3u8"})
        st = manager.get_status(scan=False)
        self.assertIn("Downstairs Group", st)
        self.assertNotIn("Kitchen", st)

    def test_chromecast_voice_stop_never_auto_restarts(self) -> None:
        from types import SimpleNamespace
        from bridge.backends.chromecast import ChromecastBackend

        played_calls: list[dict[str, Any]] = []

        class FakeMediaController:
            def __init__(self) -> None:
                self.status = SimpleNamespace(player_state="PLAYING", idle_reason=None, content_id="", title="")

            def play_media(self, url: str, mime: str, **kwargs: Any) -> None:
                played_calls.append({"url": url, "mime": mime, **kwargs})
                self.status = SimpleNamespace(
                    player_state="PLAYING", idle_reason=None, content_id=url, title=kwargs.get("title", "")
                )

            def block_until_active(self, timeout: float = 10) -> None:
                pass

        class FakeCast:
            def __init__(self) -> None:
                self.app_id = "CC1AD845"
                self.status = SimpleNamespace(volume_level=0.35, session_id="sess-1")
                self.media_controller = FakeMediaController()

            def wait(self, timeout: float = 8) -> None:
                pass

            def set_volume(self, level: float) -> None:
                self.status.volume_level = level

            def quit_app(self) -> None:
                self.app_id = ""

        station = {
            "slug": "mix-megapol",
            "title": "Mix Megapol",
            "url": "https://example.org/mixmegapol.mp3",
            "codec": "MP3",
            "bitrate": 128,
        }

        # Every deliberate user/voice/app stop must clear state WITHOUT auto-restarting
        from unittest.mock import patch as _patch
        deliberate_stop_cases = [
            ("voice_stop_exited_app", "", "UNKNOWN", None, ""),
            ("backdrop_idle", "E8C28D3C", "UNKNOWN", None, ""),
            ("voice_pause", "CC1AD845", "PAUSED", None, station["url"]),
            ("cast_idle_cancelled", "CC1AD845", "IDLE", "CANCELLED", station["url"]),
            ("spotify_takeover", "CC32E753", "PLAYING", None, "spotify:track:123"),
        ]
        mock_probe = {"final_url": station["url"], "content_type": "audio/mpeg", "needs_relay": False, "relay_reason": ""}
        with _patch("bridge.backends.chromecast.inspect_stream_for_cast", return_value=mock_probe):
            for label, app_id, p_state, idle_reason, content_id in deliberate_stop_cases:
                played_calls.clear()
                backend = ChromecastBackend(cast_self_heal=True)
                fake = FakeCast()
                backend._devices["Downstairs"] = fake
                backend.play_stream("Downstairs", station, volume=30)
                self.assertEqual(len(played_calls), 1)

                backend._started_at["Downstairs"] -= 60.0
                fake.app_id = app_id
                fake.media_controller.status = SimpleNamespace(
                    player_state=p_state, idle_reason=idle_reason, content_id=content_id, title=""
                )
                status = backend.get_status(scan=False)
                self.assertNotIn("Downstairs", status, f"{label}: speaker should clear to Standby")
                self.assertEqual(len(played_calls), 1, f"{label}: deliberate stop must NEVER auto-restart")

            # Genuine stream fault (CC1AD845 still active + IDLE:ERROR) MUST still auto-recover
            played_calls.clear()
            backend = ChromecastBackend(cast_self_heal=True)
            fake = FakeCast()
            backend._devices["Downstairs"] = fake
            backend.play_stream("Downstairs", station, volume=30)
        backend._started_at["Downstairs"] -= 60.0
        fake.media_controller.status = SimpleNamespace(
            player_state="IDLE", idle_reason="ERROR", content_id=station["url"], title=""
        )
        with _patch("bridge.backends.chromecast.inspect_stream_for_cast", return_value=mock_probe):
            status = backend.get_status(scan=False)
        self.assertIn("Downstairs", status)
        self.assertEqual(len(played_calls), 2)

    def test_program_timer_schedules_api_and_execution(self) -> None:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        cfg = BridgeConfig(
            auth_mode="none",
            data_dir=self.data_dir,
            enable_live_eq=False,
            bridge_timezone="Europe/Berlin",
        )
        app = create_app(config=cfg, backend_manager=MultiBackendManager([self.backend]), start_scheduler=False)
        scheduler = app.config["RADIO_SCHEDULER"]
        scheduler.validate_ssrf = False
        client = app.test_client()

        # 1. Create two concurrent schedules via dual-mounted routes
        r1 = client.post(
            "/api/schedules",
            json={
                "name": "Weekday Wake-Up",
                "time": "06:45",
                "days": ["mon", "tue", "wed", "thu", "fri"],
                "speaker": "Downstairs Group",
                "volume": 30,
                "fade_in": True,
                "station": {
                    "title": "BBC Radio 1",
                    "url": "https://a.files.bbci.co.uk/ms6/live/test/bbc_radio_one.m3u8",
                    "country": "United Kingdom",
                    "codec": "HLS",
                    "bitrate": 96,
                },
            },
        )
        self.assertEqual(r1.status_code, 201)
        s1_id = r1.get_json()["schedule"]["id"]

        r2 = client.post(
            "/radio/api/schedules",
            json={
                "name": "One-Shot Kitchen",
                "time": "06:45",
                "days": [],
                "speaker": "Kitchen",
                "volume": 22,
                "fade_in": False,
                "station": {
                    "title": "Radio Swiss Jazz",
                    "url": "https://stream.srg-ssr.ch/m/rsj/mp3_128",
                    "country": "Switzerland",
                    "codec": "MP3",
                    "bitrate": 128,
                },
            },
        )
        self.assertEqual(r2.status_code, 201)
        s2_id = r2.get_json()["schedule"]["id"]

        # 2. List returns both schedules + timezone
        listed = client.get("/radio/api/schedules").get_json()
        self.assertEqual(listed["timezone"], "Europe/Berlin")
        self.assertFalse(listed["paused_all"])
        self.assertEqual(len(listed["schedules"]), 2)

        # 3. Manual 'Test Now' triggers immediately & starts Gentle Fade-In at 8%
        run_resp = client.post(f"/api/schedules/{s1_id}/run", json={})
        self.assertEqual(run_resp.status_code, 200)
        self.assertEqual(run_resp.get_json()["cast"]["volume"], 8)
        self.assertEqual(run_resp.get_json()["schedule"]["last_status"], "ok")

        # 4. Due-check fires both schedules once at Mon 06:45, prevents double-fire, and auto-disables one-shot
        mon_0645 = datetime(2027, 1, 4, 6, 45, 10, tzinfo=ZoneInfo("Europe/Berlin"))
        due_1 = scheduler.check_due_schedules(now=mon_0645)
        due_2 = scheduler.check_due_schedules(now=mon_0645)
        self.assertEqual(set(due_1), {s1_id, s2_id})
        self.assertEqual(due_2, [])
        import time as _t
        _t.sleep(0.15)
        after = {s["id"]: s for s in client.get("/api/schedules").get_json()["schedules"]}
        self.assertTrue(after[s1_id]["enabled"])
        self.assertFalse(after[s2_id]["enabled"])

        # 5. Vacation Pause blocks due runs without deleting schedules
        paused = client.post("/api/schedules/pause_all", json={"paused_all": True}).get_json()
        self.assertTrue(paused["paused_all"])
        tue_0645 = datetime(2027, 1, 5, 6, 45, 10, tzinfo=ZoneInfo("Europe/Berlin"))
        self.assertEqual(scheduler.check_due_schedules(now=tue_0645), [])

        # 6. PATCH & DELETE lifecycle
        patch = client.patch(f"/radio/api/schedules/{s1_id}", json={"time": "07:00", "volume": 34})
        self.assertEqual(patch.status_code, 200)
        self.assertEqual(patch.get_json()["schedule"]["time"], "07:00")
        self.assertEqual(client.delete(f"/api/schedules/{s2_id}").status_code, 200)
        self.assertEqual(len(client.get("/api/schedules").get_json()["schedules"]), 1)

        # 7. SSRF guard rejects localhost/LAN stream URLs when enabled
        scheduler.validate_ssrf = True
        bad = client.post(
            "/api/schedules",
            json={
                "time": "08:00",
                "speaker": "Kitchen",
                "station": {"title": "Internal", "url": "http://127.0.0.1:5005/api/health"},
            },
        )
        self.assertEqual(bad.status_code, 400)

    def test_stream_relay_and_anti_wedge_guards(self) -> None:
        from unittest.mock import MagicMock, patch
        from bridge.backends.chromecast import inspect_stream_for_cast
        from bridge.stream_relay import StreamRelay, looks_like_audio_or_hls

        # 1. Magic-byte audio / FLV guard
        self.assertTrue(looks_like_audio_or_hls(b"\xff\xfb\x92\x64" + b"\x00" * 32))
        self.assertTrue(looks_like_audio_or_hls(b"#EXTM3U\n#EXT-X-VERSION:3\n", is_hls=True))
        self.assertFalse(looks_like_audio_or_hls(b"FLV\x01\x04\x00\x00\x00\x09"))
        self.assertFalse(looks_like_audio_or_hls(b"<!DOCTYPE html><html>err</html>"))

        # 2. Bogus INT32_MAX Content-Length triggers relay flag
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.url = "https://example.org/live.mp3"
        fake_resp.headers = {"content-type": "audio/mpeg", "content-length": "2147483647"}
        fake_resp.iter_content.return_value = iter([b"\xff\xfb\x92\x64" + b"\x00" * 64])
        with patch("bridge.backends.chromecast.requests.get", return_value=fake_resp):
            info = inspect_stream_for_cast("https://example.org/live.mp3", {"codec": "MP3"})
        self.assertTrue(info["needs_relay"])
        self.assertEqual(info["relay_reason"], "invalid_content_length")
        self.assertEqual(info["content_type"], "audio/mpeg")

        # 3. Flash Video (FLV\x01) container is rejected before reaching Cast
        flv_resp = MagicMock()
        flv_resp.status_code = 200
        flv_resp.url = "https://example.org/stream"
        flv_resp.headers = {"content-type": "application/flv"}
        flv_resp.iter_content.return_value = iter([b"FLV\x01\x04\x00\x00\x00\x09" + b"\x00" * 64])
        with patch("bridge.backends.chromecast.requests.get", return_value=flv_resp):
            with self.assertRaisesRegex(RuntimeError, "FLV"):
                inspect_stream_for_cast("https://example.org/stream", {"codec": "AAC"})

        # 4. Relay refuses non-public SSRF URLs and cleanly releases tokens
        relay = StreamRelay(enabled=True, port=0)
        try:
            with self.assertRaises(ValueError):
                relay.register(
                    upstream_url="http://127.0.0.1:5005/api/health",
                    content_type="audio/mpeg",
                    speaker="Kitchen",
                )
            with patch("bridge.stream_relay.is_public_stream_url", return_value=True), \
                 patch("bridge.stream_relay.detect_lan_ip", return_value="192.168.1.50"):
                tok, relay_url = relay.register(
                    upstream_url="https://example.org/live.mp3",
                    content_type="audio/mpeg",
                    speaker="Kitchen",
                    reason="invalid_content_length",
                )
                self.assertIn(f"/relay/{tok}", relay_url)
                self.assertTrue(relay.is_token_active(tok))
                relay.release_speaker("Kitchen")
                self.assertFalse(relay.is_token_active(tok))
        finally:
            relay.shutdown()

    def test_bbc_rms_track_metadata_and_320k_starter_preset(self) -> None:
        from unittest.mock import MagicMock, patch

        from bridge.directory import _bbc_track_cache, extract_bbc_service_id, fetch_bbc_rms_track
        from bridge.presets_store import STARTER_PRESETS

        bbc = STARTER_PRESETS[0]
        self.assertEqual(bbc["slug"], "bbc-radio-1")
        self.assertEqual(bbc["bitrate"], 320)
        self.assertEqual(extract_bbc_service_id(bbc["url"]), "bbc_radio_one")
        self.assertEqual(
            extract_bbc_service_id(
                "https://a.files.bbci.co.uk/ms6/live/3441A116/audio/simulcast/hls/nonuk/pc_hd_abr_v2/cf/bbc_6music.m3u8"
            ),
            "bbc_6music",
        )
        self.assertIsNone(extract_bbc_service_id("https://stream.radioparadise.com/aac-320"))

        _bbc_track_cache.clear()
        fresh_resp = MagicMock()
        fresh_resp.status_code = 200
        fresh_resp.json.return_value = {
            "data": [
                {
                    "segment_type": "music",
                    "titles": {"primary": "CHVRCHES", "secondary": "Overthinker"},
                    "offset": {"label": "1 Minute Ago", "now_playing": False},
                }
            ]
        }
        with patch("bridge.directory.requests.get", return_value=fresh_resp):
            self.assertEqual(fetch_bbc_rms_track("bbc_radio_one"), "CHVRCHES — Overthinker")

        _bbc_track_cache.clear()
        stale_resp = MagicMock()
        stale_resp.status_code = 200
        stale_resp.json.return_value = {
            "data": [
                {
                    "segment_type": "music",
                    "titles": {"primary": "Old Artist", "secondary": "Old Song"},
                    "offset": {"label": "3 Hours Ago", "now_playing": False},
                }
            ]
        }
        with patch("bridge.directory.requests.get", return_value=stale_resp):
            self.assertEqual(fetch_bbc_rms_track("bbc_radio_one"), "")


if __name__ == "__main__":
    unittest.main()
