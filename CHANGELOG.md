# Changelog

All notable changes to **AttenuatorFM Open Home Bridge** are documented here.
The HTTP/SSE wire protocol remains **100% backward-compatible** across all `1.0.x` releases — no configuration changes are required when upgrading.

## [Unreleased]

### BBC RMS Live Track Metadata & 320 kbps BBC Radio 1 Starter Preset
- **BBC HLS Now-Playing Ticker (`bridge/directory.py`):** Added `extract_bbc_service_id()` and `fetch_bbc_rms_track()` (with a 15-second cache matching BBC's CDN `Cache-Control`) so `/api/track` returns live `Artist — Song` metadata for BBC HLS stations (`bbc_radio_one`, `bbc_6music`, etc.) that omit in-band ICY `StreamTitle`.
- **Upgraded Starter Preset (`bridge/presets_store.py`):** Switched the default `bbc-radio-1` starter preset from the `96 kbps` feed to BBC's worldwide **`320 kbps` AAC** Akamai HLS stream (`bbc_radio_one-audio=320000.norewind.m3u8`).
- **Tests:** Expanded unit test suite (`16 / 16` passing).

## [1.1.1] - 2027-01-02

### Nest Audio Anti-Wedge Guard & On-Demand LAN Stream Relay
- **Fix for Google Nest Audio `1.68` Receiver Freeze (`content-length: 2147483647`):** Some HTTP/2 Icecast/Kestrel relays advertise a bogus `2.15 GB` `Content-Length` on live streams, permanently freezing Cast's Default Media Receiver (`CC1AD845`) until the speaker is rebooted (note: unauthenticated LAN `POST /setup/reboot` returns `403` on Cast `1.56`/`1.68`).
- **On-Demand LAN-Only `StreamRelay` (`bridge/stream_relay.py`):** Lazily binds to `RELAY_PORT` (default `5006`, toggle via `RELAY_ENABLED`), serves **only** random per-stream UUID tokens (`/relay/<token>`), enforces anti-SSRF validation, strips `Content-Length` and inline `Icy-MetaData`, and downgrades to clean HTTP/1.1 chunked audio. Returns `"proxied": true` and `"proxy_reason": "invalid_content_length"` on `NowPlayingInfo` so AttenuatorFM displays a `RELAY` badge & toast.
- **Bad MIME & FLV Container Protection:** Rejects real Flash Video (`FLV\x01`) streams before they ever reach Cast speakers, sanitizes bogus `application/flv` / `video/*` MIME headers, and validates first-chunk audio sync bytes (`MP3`, `ADTS AAC`, `OggS`, `fLaC`, `ID3`, `#EXTM3U`).
- **Home Assistant Add-on `1.1.1`:** Added `relay_enabled` and `relay_port` options and expanded unit test suite (`15 / 15` passing).

## [1.1.0] - 2027-01-01

### Local Program Timer / Radio Start Scheduler (`/api/schedules`)
- **Multiple Concurrent Schedules Across All Backends:** Built-in DST-safe local scheduler (`bridge/scheduler.py`, persisted in `data/schedules.json`) working seamlessly with **Google Cast**, **Home Assistant `media_player.*`**, and **Sonos** — using any of the 48,000+ stations in AttenuatorFM or custom stream URLs with zero cloud voice-routine flakiness.
- **Gentle Wake-Up Fade-In & Vacation Pause:** Optional smooth `8% → target` 24-second volume ramp (aborts immediately if you stop or switch stations), global **Vacation Pause All** (`POST /api/schedules/pause_all`), one-shot auto-disable, duplicate-fire protection, SSRF stream URL validation, and **`POST /api/schedules/{id}/run`** (`Test Now`).
- **Open Protocol & Spec Updated:** Documented `/api/schedules*` (dual-mounted on `/*` and `/radio/*`) in `SPEC.md`, `openapi.yaml`, `README.md`, and `.env.example` (`BRIDGE_TIMEZONE`, `ENABLE_SCHEDULER`).
- **Home Assistant Add-on `1.1.0`:** Added `bridge_timezone` config option and expanded unit test suite (`14 / 14` passing).

## [1.0.4] - 2027-01-01

### Strict Crash-Only Cast Self-Healing (Voice / Nest / Gemini Compatibility)
- **Respect Google Assistant / Gemini voice stops & Google Home app controls:** Restricted `CAST_SELF_HEAL` strictly to genuine `CC1AD845` stream faults (`IDLE` with `ERROR` / `FINISHED`, or a blank OOM crash-relaunch with a new `session_id` and empty media). Saying *"Hey Google, stop / turn off the radio"*, *"pause"*, or switching to another Cast app now clears `now_playing` immediately and **never** auto-restarts playback.
- **Home Assistant Add-on `1.0.4`:** Bumped add-on release with the strict crash-only Chromecast fix and expanded unit test suite (`13 / 13` tests).

## [1.0.3] - 2026-12-13

### Configurable Speaker Filtering & Cast Watchdog Options
- **`IGNORE_LOCAL_AUDIO_INPUTS` *(default: `true`)*:** Toggle filtering of hardware local-input pseudo-Cast sessions (`BDC14BAC` / `Local Audio` / `AUX` / `Line-In` / `Optical` / `Bluetooth` / `HDMI`).
- **`IGNORE_SPEAKERS` *(default: empty)*:** Comma-separated speaker denylist applied across **all** backends (`chromecast`, `homeassistant`, `sonos`) to completely hide dedicated TV or unwanted speakers from discovery and status.
- **`CAST_SELF_HEAL` *(default: `true`)*:** Toggle automatic bounded Cast crash recovery on or off.
- **Home Assistant Add-on `1.0.3`:** Exposed `ignore_local_audio_inputs`, `ignore_speakers`, and `cast_self_heal` directly in the Home Assistant Add-on Configuration UI and documented all modes in `README.md` & `.env.example`.

## [1.0.2] - 2026-12-13

### Chromecast Local-Input / AUX Filtering
- **Ignore hardware local-input pseudo-Cast apps (`BDC14BAC` / `Local Audio` / `AUX` / `Line-In` / `Optical` / `Bluetooth` / `HDMI`):** Speakers with wired TV/AUX inputs no longer pollute `now_playing` as active radio streams while remaining available as selectable Cast targets.

## [1.0.1] - 2026-12-13

### Reliability & HLS Stability (Google Cast & Home Assistant)
- **Chromecast HLS MPEG-TS hints:** Pass `media_info={"hlsSegmentFormat": "ts", "hlsVideoSegmentFormat": "mpeg2_ts"}` when casting `.m3u8` live radio streams so Default Media Receiver (`CC1AD845`) properly handles audio-only MPEG-TS streams.
- **Blank `CC1AD845` crash detection:** Track receiver `session_id` and `player_state` (`PLAYING` / `BUFFERING`) in `get_status()` so if a speaker or multi-room Cast group crashes and auto-relaunches blank, AttenuatorFM never stays falsely stuck showing "Playing".
- **Self-healing Cast recovery:** Automatically re-cast bridge-initiated sessions that drop unexpectedly without an explicit `/api/stop` (bounded to 3 retries per 15 minutes).
- **Home Assistant backend improvements:** Send `application/vnd.apple.mpegurl` + `media_info` HLS hints for `.m3u8` streams and prune `media_player.*` entities that transition to `unavailable` or `unknown`.
- **Official BBC Radio 1 Master HLS starter preset:** Switched Preset 1 (`bbc-radio-1`) from the unofficial raw 320 kbps Akamai media playlist to BBC's official worldwide CloudFront Master HLS manifest (`nonuk/pc_hd_abr_v2/cf/bbc_radio_one.m3u8`), preventing ~5-minute OOM drops on Cast speaker groups.
- **Home Assistant Add-on:** Bumped to `1.0.1` so Home Assistant Supervisor offers a 1-click update with zero breaking config changes.

## [1.0.0] - 2026-12-12

- Initial open-source release (MIT): Open Bridge Protocol v1.0 (`SPEC.md`, `openapi.yaml`), Google Cast / Home Assistant / Sonos backends, PIN/Token/LAN auth, 30 fps live server-side FFT SSE, Docker & Home Assistant Add-on.
