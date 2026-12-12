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

AttenuatorFM authenticates via an interactive browser session (`ASWebAuthenticationSession`) that returns a bearer token through the custom URL scheme `attenuator://auth-callback`.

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
      "url": "https://lstn.lv/bbcradio.m3u8?station=bbc_radio_one&bitrate=320000",
      "slug": "bbc-radio-1",
      "country": "United Kingdom",
      "codec": "AAC",
      "bitrate": 320,
      "favicon": "https://...",
      "volume": 35,
      "track": "Artist - Song Title",
      "external": false
    }
  }
}
```

### 3.4 Presets Sync (`GET / POST / DELETE`)

- **`GET /api/presets`** → `{ "presets": [ Preset, ... ] }`
- **`POST /api/presets`** → Upsert a preset (`title` and `url` required; optional `slug`, `country`, `codec`, `bitrate`, `favicon`, `homepage`, `tags`). Returns `201 Created`:
  ```json
  { "status": "saved", "preset": { ... } }
  ```
- **`DELETE /api/presets/{slug}`** → Removes the matching preset. Returns `200 OK` `{ "status": "deleted", "slug": "..." }` or `404 Not Found`.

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
