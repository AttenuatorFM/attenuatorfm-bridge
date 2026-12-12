# Remote Access with Cloudflare Tunnel

If you want to access your AttenuatorFM Home Bridge over a custom domain (`https://radio.example.com`) without keeping a VPN enabled on your iPhone or iPad, **Cloudflare Tunnel (`cloudflared`)** lets you expose your bridge safely over HTTPS with zero inbound router port-forwarding.

---

## Prerequisites

- A domain managed by Cloudflare (free plan works).
- `AUTH_MODE=pin` (with a strong PIN) or `AUTH_MODE=token` (with a high-entropy random token) configured in `.env`.
- A persistent random `SESSION_SECRET` in `.env` (`openssl rand -hex 32`).

> **Important:** Never use `AUTH_MODE=none` behind a public Cloudflare Tunnel. By default, `attenuatorfm-bridge` inspects `X-Forwarded-For` and blocks `AUTH_MODE=none` for non-private IPs.

---

## Step 1 — Create a Cloudflare Tunnel

1. Open the [Cloudflare Zero Trust Dashboard](https://one.dash.cloudflare.com/) → **Networks → Tunnels → Create a tunnel**.
2. Choose **Cloudflared**, name it `attenuatorfm-bridge`, and install the connector on your Linux / macOS / Windows host (or run it as a Docker container alongside `attenuatorfm-bridge`).
3. Add a **Public Hostname**:
   - **Subdomain / Domain:** `radio.example.com`
   - **Service Type:** `HTTP`
   - **URL:** `localhost:5005`

---

## Step 2 — Preserve SSE Streaming for Live Cast EQ

If you have `ENABLE_LIVE_EQ=true`, `/api/eq_stream` uses Server-Sent Events (`text/event-stream`). Cloudflare Tunnel supports SSE natively — ensure you do **not** enable response buffering on `/api/eq_stream` if you also sit behind Nginx or Caddy:

```nginx
location ~ ^(/radio)?/api/eq_stream$ {
    proxy_pass http://127.0.0.1:5005;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_cache off;
}
```

---

## Step 3 — Optional Extra Layer: Passkeys / Cloudflare Access

You can place an edge auth layer (such as a Cloudflare Worker with WebAuthn Passkeys or Cloudflare Access) in front of your tunnel:

- Let `GET /radio/auth/app-login?redirect=attenuator://auth-callback` (or `/auth/app-login`) authenticate the user at the edge and redirect to `attenuator://auth-callback#token=<signed_token>`.
- Forward authenticated `Authorization: Bearer <token>` requests to `attenuatorfm-bridge` (or validate the edge token at the Worker and attach your `BRIDGE_TOKEN` header when forwarding to the origin).

---

## Step 4 — Connect AttenuatorFM

1. Open **AttenuatorFM → Settings (`⚙`) → Home Bridge**.
2. Enter `https://radio.example.com`.
3. Tap **Sign In / Connect Home Bridge** and complete your PIN / token / Passkey prompt.
