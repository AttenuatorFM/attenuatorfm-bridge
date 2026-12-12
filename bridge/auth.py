"""Authentication & AttenuatorFM app-login handoff (PIN, Static Token, or LAN-None)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import time
from urllib.parse import quote

from flask import Request, Response, redirect

from bridge.config import BridgeConfig, is_private_client_ip

SESSION_TTL_SECONDS = 60 * 60 * 24 * 30  # 30 days
ALLOWED_APP_REDIRECT = "attenuator://auth-callback"


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(encoded: str) -> bytes:
    pad = "=" * ((4 - len(encoded) % 4) % 4)
    return base64.urlsafe_b64decode(encoded + pad)


def issue_signed_token(config: BridgeConfig, subject: str = "owner") -> str:
    payload = {
        "sub": subject,
        "iat": int(time.time()),
        "exp": int(time.time()) + SESSION_TTL_SECONDS,
    }
    body = _b64url_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(config.session_secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    return f"{body}.{_b64url_encode(sig)}"


def verify_signed_token(config: BridgeConfig, token: str) -> dict | None:
    if not token:
        return None
    if config.bridge_token and hmac.compare_digest(token, config.bridge_token):
        return {"sub": "static-token", "role": "owner"}
    if "." not in token:
        return None
    body, sig_str = token.split(".", 1)
    expected = _b64url_encode(
        hmac.new(config.session_secret.encode("utf-8"), body.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig_str, expected):
        return None
    try:
        payload = json.loads(_b64url_decode(body).decode("utf-8"))
    except Exception:
        return None
    if int(payload.get("exp", 0)) < int(time.time()):
        return None
    return payload


def extract_bearer_token(req: Request) -> str:
    auth = (req.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return (req.cookies.get("attenuator_bridge_session") or "").strip()


def is_authorized(req: Request, config: BridgeConfig) -> bool:
    if config.auth_mode == "none":
        client_ip = req.headers.get("X-Forwarded-For") or req.remote_addr
        if config.allow_insecure_public or is_private_client_ip(client_ip):
            return True
        return False
    token = extract_bearer_token(req)
    return verify_signed_token(config, token) is not None


def handle_app_login_get(req: Request, config: BridgeConfig) -> Response:
    """Implements GET /radio/auth/app-login?redirect=attenuator://auth-callback."""
    app_redirect = (req.args.get("redirect") or "").strip()
    if app_redirect != ALLOWED_APP_REDIRECT:
        return Response(json.dumps({"error": "Invalid app redirect URI."}), status=400, mimetype="application/json")

    # Zero-friction LAN/Tailscale auto-handoff when AUTH_MODE=none on a private network
    if config.auth_mode == "none":
        client_ip = req.headers.get("X-Forwarded-For") or req.remote_addr
        if config.allow_insecure_public or is_private_client_ip(client_ip):
            token = issue_signed_token(config, subject="lan-client")
            return redirect(f"{app_redirect}#token={quote(token, safe='')}", code=302)
        return Response("AUTH_MODE=none is restricted to private LAN/Tailscale networks.", status=403)

    # Reuse existing valid browser session if present
    existing = extract_bearer_token(req)
    if existing and verify_signed_token(config, existing):
        return redirect(f"{app_redirect}#token={quote(existing, safe='')}", code=302)

    return Response(render_login_html(config.auth_mode, app_redirect), status=200, mimetype="text/html")


def handle_app_login_post(req: Request, config: BridgeConfig) -> Response:
    app_redirect = (req.form.get("redirect") or "").strip()
    if app_redirect != ALLOWED_APP_REDIRECT:
        return Response("Invalid redirect URI.", status=400)

    credential = (req.form.get("credential") or "").strip()
    valid = False
    if config.auth_mode == "pin":
        valid = bool(config.bridge_pin) and hmac.compare_digest(credential, config.bridge_pin)
    elif config.auth_mode == "token":
        valid = bool(config.bridge_token) and hmac.compare_digest(credential, config.bridge_token)

    if not valid:
        return Response(
            render_login_html(config.auth_mode, app_redirect, error="Invalid PIN or Bridge Token."),
            status=401,
            mimetype="text/html",
        )

    token = issue_signed_token(config, subject="owner")
    resp = redirect(f"{app_redirect}#token={quote(token, safe='')}", code=302)
    resp.set_cookie(
        "attenuator_bridge_session",
        token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="Lax",
        secure=req.is_secure,
    )
    return resp


def render_login_html(auth_mode: str, app_redirect: str, error: str = "") -> str:
    label = "HOME BRIDGE PIN" if auth_mode == "pin" else "BRIDGE ACCESS TOKEN"
    input_type = "password"
    input_mode = 'inputmode="numeric"' if auth_mode == "pin" else ""
    err_html = f'<div class="err">{html.escape(error)}</div>' if error else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AttenuatorFM Home Bridge</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0; min-height: 100vh; display: grid; place-items: center; padding: 20px;
      background: #0d0e11; color: #e8eaed; font-family: -apple-system, BlinkMacSystemFont, sans-serif;
    }}
    .card {{
      width: 100%; max-width: 360px; padding: 24px; border-radius: 8px;
      background: #16181c; border: 1px solid #2b2f38; box-shadow: 0 20px 50px rgba(0,0,0,0.65);
    }}
    .badge {{
      display: inline-block; padding: 3px 8px; border-radius: 3px; font-family: ui-monospace, monospace;
      font-size: 10px; font-weight: 700; letter-spacing: 0.12em; color: #ffb067;
      background: #0a0b0d; border: 1px solid rgba(255,106,26,0.45); margin-bottom: 12px;
    }}
    h1 {{ margin: 0 0 8px; font-size: 20px; font-weight: 700; }}
    p {{ margin: 0 0 18px; font-size: 14px; color: #9aa0ab; line-height: 1.45; }}
    label {{
      display: block; font-family: ui-monospace, monospace; font-size: 11px;
      font-weight: 700; letter-spacing: 0.1em; color: #9aa0ab; margin-bottom: 6px;
    }}
    input {{
      width: 100%; padding: 12px; border-radius: 4px; border: 1px solid #2f343f;
      background: #0a0b0d; color: #fff; font-family: ui-monospace, monospace; font-size: 16px;
      margin-bottom: 14px; outline: none;
    }}
    input:focus {{ border-color: #ff6a1a; }}
    button {{
      width: 100%; padding: 13px; border: 1px solid #9f3804; border-radius: 4px; cursor: pointer;
      background: linear-gradient(180deg, #ff7e36 0%, #dc5008 100%); color: #090a0c;
      font-family: ui-monospace, monospace; font-size: 13px; font-weight: 700; letter-spacing: 0.08em;
    }}
    .err {{
      margin-bottom: 14px; padding: 10px 12px; border-radius: 4px;
      background: #241212; border: 1px solid #ff4d4a; color: #ffd1d0; font-size: 13px;
    }}
  </style>
</head>
<body>
  <main class="card">
    <div class="badge">SELF-HOSTED BRIDGE</div>
    <h1>Connect AttenuatorFM</h1>
    <p>Enter your Home Bridge credentials to link this device for multi-room audio control and synced presets.</p>
    {err_html}
    <form method="POST">
      <input type="hidden" name="redirect" value="{html.escape(app_redirect)}" />
      <label for="cred">{label}</label>
      <input id="cred" name="credential" type="{input_type}" {input_mode} required autofocus autocomplete="current-password" />
      <button type="submit">CONNECT HOME BRIDGE</button>
    </form>
  </main>
</body>
</html>"""
