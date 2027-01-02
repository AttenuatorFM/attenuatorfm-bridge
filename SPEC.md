# AttenuatorFM Open Home Bridge Protocol Specification (v1.0)

This document defines the open HTTP + Server-Sent Events (SSE) protocol used by **AttenuatorFM** (iOS & iPadOS) to communicate with a self-hosted Home Bridge.

Any server implementing this specification — whether this reference Python bridge or a custom implementation in Go, Rust, Node.js, or Home Assistant — will work seamlessly with AttenuatorFM.

---

## 1. Base URL & Dual-Mount Path Convention

AttenuatorFM normalizes user-entered bridge hosts so that a bare host like `https://radio.example.com` or `http://192.168.1.50:5005` resolves against `/radio` by default, while explicit paths are respected.

To guarantee zero-configuration compatibility with **AttenuatorFM v1.0.0+**, compliant bridges **SHOULD** mount every route under **both** prefixes:

- Root prefix: `/auth/*` and `/api/*`
- App-normalized prefix: `/radio/auth/*` and `/radio/api/*`

All JSON requests and responses use `Content-Type: application/json; charset=utf-8`.

---

## 2. Authentication & Deep-Link Session Handoff

AttenuatorFM (`Build 1.0.0 (11)+`) supports **automatic authentication detection** via a single **`CONNECT TO BRIDGE`** button — allowing any self-hosted bridge to choose its own auth model:

1. **Pre-flight probe:** The app sends an unauthenticated `GET /api/health` and inspects `auth_mode`:
   - **`"none"`** *(private LAN / Tailscale)* → connects immediately with zero login popup.
   - **`"token"`** → reveals an inline **Access Token (Bearer)** field saved to Keychain.
   - **`"pin"`, `"passkey"`, `"oauth"`, custom web login, or omitted (`null`)** → launches `ASWebAuthenticationSession` at `/auth/app-login?redirect=attenuator://auth-callback`.
2. **Gateway-protected `/api/health` (`401` / `403`):** If `/api/health` itself sits behind a Passkey, Cloudflare Access, Authelia, or Authentik gateway, AttenuatorFM probes `GET /auth/app-login?redirect=attenuator://auth-callback`:
   - **`200–399`** → launches the interactive web/Passkey sign-in sheet immediately.
   - Otherwise → reveals the **Access Token (Bearer)** field.
3. Users can also expand **Advanced: Paste Bearer Token** manually for headless bridges.

### 2.1 `GET /auth/app-login?redirect=attenuator://auth-callback`

1. Validate that the `redirect` query parameter **strictly equals** `attenuator://auth-callback`. Reject any other redirect URI with `400 Bad Request` to prevent open-redirect token theft.
2. Depending on the bridge's authentication policy:
   - **Interactive (`pin`, `token`, passkey, OIDC, Cloudflare Access):** Render an HTML sign-in screen (or redirect to an IdP). On successful authentication, respond with `302 Found`:
     ```http
     Location: attenuator://auth-callback#token=<URL_ENCODED_BEARER_TOKEN>
     ```
   - **Private LAN / Tailscale (`none`):** If the client IP is verified to be loopback, RFC1918 LAN, or Tailscale CGNAT (`100.64.0.0/10`), the bridge may immediately return the `302 Found` redirect with a signed token. Public IPs **MUST** be rejected (`403 Forbidden`).
3. Passing `#token=` in the URL fragment ensures the token is never written to intermediate HTTP proxy access logs.

### 2.2 Bearer Token Usage

All protected `/api/*` and `/auth/me` endpoints accept:

```http
Authorization: Bearer <token>
```

(Browser clients may additionally present an `HttpOnly` session cookie.)

### 2.3 `GET /auth/me`

Validates the current bearer token.

- **200 OK:**
  ```json
  {
    "authenticated": true,
    "auth_mode": "pin",
    "version": "1.0.0"
  }
  ```
- **401 Unauthorized:**
  ```json
  {
    "authenticated": false
  }
  ```

---

## 3. Core Endpoints (Required)

### 3.1 `GET /api/health` *(Unauthenticated)*

Quick reachability and capability probe called before sign-in.

```json
{
  "status": "ok",
  "version": "1.0.0",
  "catt_available": true,
  "backends": ["chromecast", "sonos"],
  "ai_enabled": false,
  "live_eq_enabled": true,
  "relay_enabled": true,
  "auth_mode": "pin",
  "default_volume": 35
}
```

> Note: `catt_available` is retained as a boolean indicator (`true` when at least one speaker backend is active) for v1.0.0 client compatibility.

### 3.2 `GET /api/speakers`

Query params:
- `refresh=1` *(optional)* — force a fresh mDNS / SSDP / HA discovery scan.

Response (`200 OK`):
```json
{
  "speakers": [
    {
      "name": "Downstairs Group",
      "is_group": true,
      "backend": "chromecast",
      "model": "Google Cast Group"
    },
    {
      "name": "Living Room",
      "is_group": false,
      "backend": "sonos",
      "model": "Sonos Era 300"
    }
  ]
}
```

Speaker groups (`"is_group": true`) should be sorted ahead of individual rooms.

### 3.3 `GET /api/status`

Query params:
- `scan=1` *(optional)* — actively poll speakers to detect external playback started outside AttenuatorFM.

Response (`200 OK`):
```json
{
  "now_playing": {
    "Living Room": {
      "speaker": "Living Room",
      "title": "BBC Radio 1",
      "url": "https://a.files.bbci.co.uk/ms6/live/3441A116-B12E-4D2F-ACA8-C1984642FA4B/audio/simulcast/hls/nonuk/pc_hd_abr_v2/cf/bbc_radio_one.m3u8",
      "slug": "bbc-radio-1",
      "country": "United Kingdom",
      "codec": "HLS",
      "bitrate": 96,
      "favicon": "https://...",
      "volume": 35,
      "track": "Artist - Song Title",
      "external": false,
      "proxied": false,
      "proxy_reason": ""
    }
  }
}
```

### 3.3b Safe Stream Relay (`proxied` & `proxy_reason`, `v1.1.1+`)

Google Nest Audio firmware (e.g. Cast `1.68`) permanently freezes its Default Media Receiver (`CC1AD845`) until reboot when fed HTTP/2 live streams advertising a bogus huge `Content-Length` header (such as Kestrel's `2147483647`). Unauthenticated LAN `POST /setup/reboot` returns `403` on Cast `1.56` / `1.68`.

Bridges **SHOULD** inspect upstream headers and first-chunk magic bytes before sending a URL to Cast speakers:
- Reject Flash Video (`FLV\x01`) containers and non-audio responses before invoking `LOAD`.
- Sanitize bogus `application/flv` / `video/*` MIME headers to audio MIME types.
- For live streams with `Content-Length >= 100 MB`, optionally serve the stream through a lazy, LAN-only HTTP/1.1 chunked relay (`/relay/<random_uuid_token>`, zero `/api/*` exposed) with `Content-Length` and inline `Icy-MetaData` stripped, and report `"proxied": true` and `"proxy_reason": "invalid_content_length"` in `NowPlayingInfo` so AttenuatorFM displays an amber `RELAY` badge & toast.

### 3.4 Presets Sync (`GET / POST / DELETE`)

- **`GET /api/presets`** → `{ "presets": [ Preset, ... ] }`
- **`POST /api/presets`** → Upsert a preset (`title` and `url` required; optional `slug`, `country`, `codec`, `bitrate`, `favicon`, `homepage`, `tags`). Returns `201 Created`:
  ```json
  { "status": "saved", "preset": { ... } }
  ```
- **`DELETE /api/presets/{slug}`** → Removes the matching preset. Returns `200 OK` `{ "status": "deleted", "slug": "..." }` or `404 Not Found`.

### 3.4b Program Timer / Radio Schedules (`v1.1+`)

Local persistent radio start scheduler supporting multiple concurrent schedules across any speaker/group backend and any station URL (including all 48,000+ directory stations):

- **`GET /api/schedules`** → `{ "paused_all": false, "timezone": "Europe/Berlin", "server_time": "06:45", "schedules": [ Schedule, ... ] }`
- **`POST /api/schedules`** → Create or update a schedule (`time` in 24h `HH:MM`, `speaker`, and `station: { title, url, ... }` required; optional `id`, `name`, `days` array of `mon`..`sun` or empty `[]` for one-shot, `volume` `5..100`, `fade_in` boolean, `enabled` boolean). Returns `201 Created`.
- **`PATCH /api/schedules/{id}`** → Partial update (e.g. `{ "enabled": false }`, `{ "time": "07:00" }`). Returns `200 OK` or `404`.
- **`DELETE /api/schedules/{id}`** → Delete a schedule. Returns `200 OK` or `404`.
- **`POST /api/schedules/{id}/run`** → Trigger immediately (**Test Now**). Returns `200 OK` `{ "status": "triggered", "schedule": ..., "cast": ... }`.
- **`POST /api/schedules/pause_all`** → Toggle global **Vacation Pause** (`{ "paused_all": true | false }`) without deleting saved schedules.

### 3.5 Playback & Volume Control

- **`POST /api/cast`** — Play a saved preset by slug:
  ```json
  { "preset": "bbc-radio-1", "speaker": "Living Room", "volume": 35 }
  ```
- **`POST /api/cast_raw`** — Play any direct stream URL:
  ```json
  {
    "speaker": "Living Room",
    "url": "https://stream.example.org/radio.mp3",
    "title": "Example FM",
    "country": "Germany",
    "codec": "MP3",
    "bitrate": 192,
    "favicon": "",
    "volume": 35
  }
  ```
- **`POST /api/cast_search`** — Search the radio directory by station `name` and immediately cast the top match:
  ```json
  { "name": "FIP", "speaker": "Living Room", "volume": 35 }
  ```
- **`POST /api/stop`** — Stop a specific speaker or all active speakers (omit `speaker` to stop all):
  ```json
  { "speaker": "Living Room" }
  ```
  Response: `{ "stopped": ["Living Room"] }`
- **`POST /api/volume`** — Set speaker volume (`0`–`100`):
  ```json
  { "speaker": "Living Room", "volume": 42 }
  ```
  Response: `{ "speaker": "Living Room", "volume": 42 }`

All playback endpoints return:
```json
{
  "status": "playing",
  "cast": { /* NowPlayingInfo object */ }
}
```

---

## 4. Optional Enhanced Endpoints

Bridges may omit or stub these features; AttenuatorFM gracefully falls back when optional features are disabled (`ai_enabled: false`, `live_eq_enabled: false`).

### 4.1 Global Directory & Probing

- **`GET /api/discover`** — Query params: `mode` (`top|search|country|tag`), `q`, `country`, `tag`, `sort` (`votes|clickcount|bitrate`), `limit`. Returns `{ "stations": [ Station, ... ] }`.
- **`POST /api/probe_batch`** — Body: `{ "urls": ["https://...", ...] }`. Returns `{ "results": { "<url>": { "alive": true, "status": 200, "content_type": "audio/mpeg", "bitrate": 192, "codec": "MP3", "latency_ms": 140 } } }`.
- **`GET /api/track?url=<encoded_url>`** — Reads Shoutcast/Icecast `Icy-MetaData` (`StreamTitle`). Returns `{ "track": "Artist - Title" }`.

> **Security Requirement (SSRF):** Implementations **MUST** validate that URLs passed to `/api/probe_batch`, `/api/track`, and `/api/eq_stream` resolve strictly to public routable `http://` or `https://` addresses (blocking loopback, RFC1918 LAN, link-local, and cloud metadata IPs).

### 4.2 AI Mood Concierge

- **`POST /api/ai_discover`** — Body: `{ "prompt": "late night Tokyo jazz", "limit": 18 }`. Returns `{ "summary": "...", "stations": [ ... ] }`.
- **`POST /api/ai_cast`** — Body: `{ "prompt": "morning classical", "speaker": "Kitchen", "volume": 30 }`. Casts the best match and returns `{ "status": "playing", "cast": { ... }, "summary": "..." }`.

### 4.3 Live 16-Band Server-Side FFT Spectrum (SSE + Polling)

When casting to network speakers, the mobile device does not decode the audio stream locally. Bridges with `ENABLE_LIVE_EQ=true` decode the active stream on the bridge host and stream 16 logarithmic FFT frequency bands (`0.0`–`1.0`) synchronized to speaker buffer latency (`delay` seconds, typically `1.8`).

- **`GET /api/eq_stream?speaker=<name>&delay=1.8`** (`text/event-stream`):
  Emits SSE data events at ~30 fps:
  ```text
  data: {"seq": 142, "ts": 1734012345.678, "bands": [0.42, 0.58, ... 16 floats ...], "rms": 0.34, "peak": 0.71}

  ```
  When the speaker is idle:
  ```text
  event: idle
  data: {"live": false}

  ```
  Returns `503 Service Unavailable` if disabled, or `429 Too Many Requests` when `MAX_CONCURRENT_EQ_STREAMS` is reached.

- **`GET /api/eq_frames?speaker=<name>&since=<seq>&delay=1.8`** (`application/json`):
  Polling fallback returning `{ "live": true, "frames": [ ... ] }`.

---

## 5. Stream Reliability & HLS Best Practices (v1.0.1+)

Live internet radio streams — especially MPEG-TS HLS (`.m3u8`) feeds from public broadcasters (BBC, Al Jazeera, ORF, SRF, NHK) — expose two common failure modes on smart speakers and multi-room groups:

1. **Google Cast `CC1AD845` HLS MPEG-TS hints:** When casting `.m3u8` URLs to Google Cast or Home Assistant Cast entities, backends **SHOULD** pass `content_type: "application/vnd.apple.mpegurl"` alongside `media_info: {"hlsSegmentFormat": "ts", "hlsVideoSegmentFormat": "mpeg2_ts"}`, and prefer official **Master HLS manifests** (`#EXT-X-STREAM-INF`) over bare `.norewind.m3u8` media playlists to avoid receiver buffer/RAM crashes on multi-room group leaders.
2. **Blank Receiver Crash Detection & Self-Healing Recovery:** When `CC1AD845` OOM-crashes on a speaker group, it often auto-relaunches blank with the same `app_id` (`CC1AD845`) but a new `session_id` and `player_state: UNKNOWN` / empty `content_id`. Bridges **SHOULD** check both `session_id` and `player_state` (`PLAYING`/`BUFFERING`) in `GET /api/status` — never relying solely on `app_id` — and MAY implement bounded self-healing recovery (e.g., max 3 automatic re-casts per 15 minutes for bridge-initiated streams when `POST /api/stop` was not called).
3. **Home Assistant `unavailable` / `unknown` Pruning:** When a `media_player.*` entity transitions to `idle`, `off`, `standby`, `unavailable`, or `unknown`, prune it from `now_playing` so AttenuatorFM immediately reflects Standby.
4. **Ignore Hardware Local-Input Pseudo-Cast Apps:** Cast-enabled speakers with physical inputs (e.g., wired `AUX`, `Line-In`, `Optical`, `HDMI`, `Bluetooth`) report pseudo-Cast apps such as `BDC14BAC` (`Local Audio`) with no HTTP stream URL. Bridges **SHOULD** exclude these from `now_playing` so TV/AUX audio never interferes with multi-room radio sessions while keeping those speakers available for casting.
