# AttenuatorFM Home Bridge

[![License: MIT](https://img.shields.io/badge/License-MIT-orange.svg)](./LICENSE)
[![Protocol: Open Home Bridge v1.0](https://img.shields.io/badge/Protocol-Open%20Home%20Bridge%20v1.0-1f6feb.svg)](./SPEC.md)
[![Python: 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776ab.svg)](./pyproject.toml)

**Self-hosted multi-room home audio bridge for [AttenuatorFM](https://attenuator.fm) (iOS & iPadOS).**

Out of the box, AttenuatorFM runs **100% standalone** on your iPhone and iPad with local live radio playback, hardware FFT spectrum metering, and native AirPlay & Bluetooth output.

When you want **true multi-room home speaker control** — casting radio directly to Google Cast / Nest speaker groups, Sonos rooms, or any Home Assistant `media_player` entity (HEOS, Denon, WiiM, Yamaha MusicCast, Bluesound, Bose, AirPlay 2 via Music Assistant) while your phone stays free and your presets stay synced across devices — run this lightweight open-source Home Bridge on any spare machine at home.

---

## Supported Speaker Ecosystems

| Ecosystem | Backend (`BRIDGE_BACKENDS`) | Discovery | Multi-Room Groups | External Playback Sync |
| :--- | :--- | :--- | :--- | :--- |
| **Google Cast / Nest / Chromecast Audio** | `chromecast` (default) | Automatic mDNS (`pychromecast`) | Yes (Google Home speaker groups) | Yes |
| **Home Assistant / Music Assistant** | `homeassistant` | REST API (`media_player.*`) | Yes (HA groups & Music Assistant) | Yes |
| **Sonos** | `sonos` | Automatic local SSDP (`SoCo`) | Yes (Sonos zone coordinators) | Yes |
| **Mix & Match** | `chromecast,sonos,homeassistant` | Combined seamlessly | Yes | Yes |
| **Custom (Snapcast, MPD, WiiM, etc.)** | Implement [`SpeakerBackend`](./docs/writing-a-backend.md) | Your choice | Optional | Optional |

> **Hardware Tip — Already own Home Assistant?**
> Enabling `BRIDGE_BACKENDS=homeassistant` turns **every** `media_player.*` in your Home Assistant instance (Sonos, AirPlay 2, HEOS, Bluesound, WiiM, Yamaha, Cast, Snapcast, Kodi) into a controllable AttenuatorFM speaker with zero extra multicast setup.

---

## Platform & Networking Quickstart

Multicast speaker discovery (`mDNS` / `SSDP`) works natively on Linux Docker (`network_mode: host`), whereas Docker Desktop on macOS and Windows isolates containers inside a virtual machine that blocks LAN multicast. Choose the recommended install path for your OS:

| Host OS | Recommended Install | Cast / Sonos Local Discovery | Home Assistant Backend |
| :--- | :--- | :--- | :--- |
| **Linux / Raspberry Pi / NAS / Synology** | **Docker Compose (`network_mode: host`)** | Full native mDNS/SSDP | Full |
| **Home Assistant OS** | **[HA Add-on](./homeassistant-addon/)** | Full (`host_network: true`) | Auto-wired via Supervisor |
| **macOS (Mac Mini / Mac Studio)** | **Native Python (`uv` / `pip`)** | Full native Bonjour/SSDP | Full (Docker also works) |
| **Windows 10 / 11** | **Native Python (`uv` / `pip` + Waitress)** | Full native mDNS/SSDP | Full (Docker also works) |

---

### Option 1 — Linux / Raspberry Pi / NAS (Docker Compose — Fastest)

```bash
git clone https://github.com/AttenuatorFM/attenuatorfm-bridge.git
cd attenuatorfm-bridge
cp .env.example .env
# Edit .env and change BRIDGE_PIN and SESSION_SECRET!
docker compose up -d
```

Verify the bridge is healthy:

```bash
curl http://localhost:5005/api/health
```

---

### Option 2 — macOS (Native Python on Mac Mini / MacBook)

```bash
git clone https://github.com/AttenuatorFM/attenuatorfm-bridge.git
cd attenuatorfm-bridge
cp .env.example .env

python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[all]"   # or .[cast], .[sonos], .[eq]
attenuatorfm-bridge
```

<details>
<summary>Optional: Auto-start on macOS login via launchd</summary>

Create `~/Library/LaunchAgents/com.attenuatorfm.bridge.plist` pointing `ProgramArguments` to `<repo>/.venv/bin/attenuatorfm-bridge`, set `WorkingDirectory` to `<repo>`, and run:

```bash
launchctl load -w ~/Library/LaunchAgents/com.attenuatorfm.bridge.plist
```

</details>

---

### Option 3 — Windows 10 / 11 (Native Python via Waitress)

```powershell
git clone https://github.com/AttenuatorFM/attenuatorfm-bridge.git
cd attenuatorfm-bridge
copy .env.example .env

py -3 -m venv .venv
.\.venv\Scripts\activate
pip install -e ".[all]"
attenuatorfm-bridge
```

When prompted by Windows Defender Firewall, allow **Private networks** so your iPhone/iPad can reach port `5005` and local `mDNS`/`SSDP` speaker discovery works.

---

### Option 4 — Home Assistant OS Add-on

1. In Home Assistant, go to **Settings → Add-ons → Add-on Store → ⋮ (top right) → Repositories**.
2. Add this repository URL (pointing to the `homeassistant-addon` folder or top-level repo).
3. Install **AttenuatorFM Home Bridge**, set your `bridge_pin` in the **Configuration** tab, and click **Start**.
4. The add-on automatically connects to Home Assistant's Supervisor API (`homeassistant_api: true`) and enables `host_network: true` for instant Google Cast & Sonos discovery.

---

## Connecting from AttenuatorFM (iOS & iPadOS)

1. Open **AttenuatorFM** on your iPhone or iPad.
2. Tap the **Settings (`⚙`)** button in the top-right corner.
3. Under **Home Bridge**, enter your bridge address — for example:
   - Local LAN: `http://192.168.1.50:5005` or `http://raspberrypi.local:5005`
   - Tailscale MagicDNS: `https://my-bridge.tail1234.ts.net`
   - Custom reverse proxy / Cloudflare Tunnel: `https://radio.example.com`
4. Tap **Connect to Bridge** — AttenuatorFM automatically detects your bridge's auth mode:
   - **`AUTH_MODE=none` (LAN / Tailscale):** Connects instantly with zero popup.
   - **`AUTH_MODE=pin` / Passkey / Custom Web Login:** Opens the secure sign-in sheet (even if `/api/health` returns `401` behind a reverse proxy or SSO gateway) and stores the returned token in Apple Keychain.
   - **`AUTH_MODE=token`:** Reveals the **Access Token (Bearer)** field (also available anytime under *Advanced: Paste Bearer Token*).
5. Tap the **Speakers** selector to see your home speaker groups and rooms alongside **LOCAL (This Device)**.

> **Works immediately with AttenuatorFM v1.0.0:** Every endpoint is dual-mounted on both `/api/*` and `/radio/api/*` (as well as `/auth/*` and `/radio/auth/*`), so you never have to worry about URL path prefixes.

---

## Configuration Reference (`.env`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `HOST` | `0.0.0.0` | Interface to bind (`0.0.0.0` for LAN access). |
| `PORT` | `5005` | HTTP listening port. |
| `BRIDGE_BACKENDS` | `chromecast` | Comma-separated active backends: `chromecast`, `homeassistant`, `sonos`. |
| `AUTH_MODE` | `pin` | `pin` (recommended), `token` (static bearer token), or `none` (private LAN/Tailscale only). |
| `BRIDGE_PIN` | `1989` | Numeric or text PIN used when `AUTH_MODE=pin`. **Change before deploying.** |
| `BRIDGE_TOKEN` | *(empty)* | Static bearer token when `AUTH_MODE=token` (or API automation). |
| `SESSION_SECRET` | *(ephemeral)* | Random hex secret (`openssl rand -hex 32`) for signing 30-day HMAC session tokens. |
| `HA_URL` | *(empty)* | Home Assistant base URL (e.g. `http://homeassistant.local:8123`). |
| `HA_TOKEN` | *(empty)* | Home Assistant Long-Lived Access Token. |
| `HA_ENTITIES` | *(all)* | Optional comma-separated allowlist of `media_player.*` entity IDs. |
| `IGNORE_LOCAL_AUDIO_INPUTS` | `true` | Ignore wired/local-input pseudo-Cast apps (`BDC14BAC` / `Local Audio` / `AUX` / `Line-In` / `Optical` / `Bluetooth` / `HDMI`) during status scans while keeping those speakers available to cast to. |
| `IGNORE_SPEAKERS` | *(empty)* | Optional comma-separated speaker names to completely hide from discovery and playback status across all backends (e.g. `TV Speaker Left,TV Speaker Right`). |
| `CAST_SELF_HEAL` | `true` | Automatically re-cast a bridge-started Cast stream if the receiver crashes unexpectedly mid-stream (bounded to 3 retries / 15 min). Never restarts after voice/app stops. |
| `RELAY_ENABLED` | `true` | Enable the lazy, LAN-only HTTP/1.1 chunked `StreamRelay` to protect Cast speakers from bogus huge `Content-Length` headers (e.g. `2147483647` on Nest Audio firmware `1.68`). |
| `RELAY_PORT` | `5006` | Local listening port for `StreamRelay` (bound lazily only when needed; serves **only** random UUID tokens `/relay/<token>`). |
| `ENABLE_LIVE_EQ` | `true` | Optional 30 fps server-side FFT analyzer (`PyAV` + `NumPy`) for live Cast VFD metering. |
| `MAX_CONCURRENT_EQ_STREAMS` | `4` | Upper limit of simultaneous SSE FFT subscribers to protect low-power hosts. |
| `AI_PROVIDER` | `none` | Optional Mood/Vibe station concierge: `none`, `gemini`, `openai`, or `ollama`. |
| `DEFAULT_VOLUME` | `35` | Default startup speaker volume (`0–100`). |
| `ENABLE_SCHEDULER` | `true` | Enable the local Program Timer (`/api/schedules`) for automatic morning/recurring radio starts. |
| `BRIDGE_TIMEZONE` | *(system)* | Optional IANA timezone for Program Timer schedules (e.g. `Europe/Berlin`, `America/New_York`). |
| `DATA_DIR` | `./data` | Persistent directory for `presets.json` and `schedules.json`. |

### TV / AUX Speakers & Multi-Room Tuning (Choose Your Mode)

If you have Cast-enabled speakers wired to a TV or turntable via AUX/Optical (e.g., Google Home Max, Bang & Olufsen, JBL, Marshall), choose whichever mode fits your household best in `.env` or the Home Assistant Add-on **Configuration** tab:

- **Keep speakers castable, ignore wired TV/AUX status *(Default)*:** `IGNORE_LOCAL_AUDIO_INPUTS=true` — your TV speakers stay in the speaker picker if you ever want to cast radio to them, but wired `AUX` / `Local Audio` sessions never hijack AttenuatorFM's active playback view.
- **Hide dedicated TV/room speakers completely:** Set `IGNORE_SPEAKERS=TV Speaker Left,TV Speaker Right` (works across Chromecast, Home Assistant, and Sonos) to exclude specific speakers from both the picker and status scans.
- **Combine both** (or set `IGNORE_LOCAL_AUDIO_INPUTS=false` if you explicitly want wired AUX inputs reported in `/api/status`).

---

## Security & Remote Access Guides

- **Built-in SSRF Protection:** All stream probing and ICY metadata requests block `localhost`, RFC1918 LAN IPs, link-local, multicast, and cloud metadata endpoints (`169.254.169.254`).
- **Private LAN Guard:** `AUTH_MODE=none` is strictly enforced to loopback, RFC1918 LAN, and Tailscale CGNAT (`100.64.0.0/10`) clients; public requests are rejected with `HTTP 403`/`401`.
- **Remote Access Guides:**
  - [Remote Access with Tailscale (Recommended — Zero Port Forwarding)](./docs/remote-access-tailscale.md)
  - [Remote Access with Cloudflare Tunnel & Access / Passkeys](./docs/remote-access-cloudflare.md)

---

## Open Protocol & Extensibility

AttenuatorFM's Home Bridge API is **100% open and vendor-neutral**. You can write a bridge in Python, Go, Rust, Node.js, or Swift as long as it implements the contract below:

- [Open Home Bridge Protocol Specification v1.0 (`SPEC.md`)](./SPEC.md)
- [OpenAPI 3.1 Schema (`openapi.yaml`)](./openapi.yaml)
- [Writing a Custom Speaker Backend (`docs/writing-a-backend.md`)](./docs/writing-a-backend.md)

---

## Development & Tests

```bash
python3 -m unittest discover -s tests -v
```

## License

MIT License — see [LICENSE](./LICENSE).
