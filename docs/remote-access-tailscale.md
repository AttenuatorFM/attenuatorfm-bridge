# Remote Access with Tailscale (Recommended)

[Tailscale](https://tailscale.com) is the easiest and most secure way to control your AttenuatorFM Home Bridge from anywhere in the world — **without** opening ports on your home router, configuring dynamic DNS, or exposing your bridge to the public internet.

Because Tailscale automatically provisions trusted Let's Encrypt HTTPS certificates (`*.ts.net`) for your private tailnet, iOS and iPadOS connect over native TLS with zero certificate warnings.

---

## Step 1 — Install Tailscale on Your Bridge Host & iOS Devices

1. Install Tailscale on the machine running `attenuatorfm-bridge` (Linux, Raspberry Pi, macOS, Windows, or Home Assistant OS Tailscale add-on).
2. Install the **Tailscale** app on your iPhone / iPad and sign into the same tailnet.
3. In the [Tailscale Admin Console → DNS](https://login.tailscale.com/admin/dns), ensure **MagicDNS** and **HTTPS Certificates** are enabled.

---

## Step 2 — Expose Your Bridge Privately Over HTTPS

On your bridge host, run a single command to proxy Tailscale HTTPS to local port `5005`:

```bash
tailscale serve --bg http://127.0.0.1:5005
```

Tailscale will print your private HTTPS address, for example:

```text
https://home-bridge.tail12345.ts.net
```

Verify from another device on your tailnet:

```bash
curl https://home-bridge.tail12345.ts.net/api/health
```

---

## Step 3 — Connect AttenuatorFM

1. Open **AttenuatorFM → Settings (`⚙`) → Home Bridge**.
2. Enter your MagicDNS URL: `https://home-bridge.tail12345.ts.net`
3. Tap **Sign In / Connect Home Bridge**:
   - With `AUTH_MODE=pin` (default): enter your `BRIDGE_PIN` once — AttenuatorFM stores a 30-day signed bearer token in Apple Keychain.
   - With `AUTH_MODE=none`: because Tailscale uses CGNAT range `100.64.0.0/10`, the bridge recognizes your tailnet IP as private and performs an automatic zero-tap token handoff!

---

## Security Notes

- Your bridge is **never reachable from the public internet** — only devices signed into your Tailscale network can reach it.
- Keep `HOST=127.0.0.1` if you only want access via Tailscale, or `HOST=0.0.0.0` if you also want local LAN access when Tailscale is disconnected.
