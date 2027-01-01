#!/usr/bin/env bash
set -euo pipefail

OPTIONS_FILE="/data/options.json"
SECRET_FILE="/data/.session_secret"

if [ ! -f "${SECRET_FILE}" ]; then
  python3 -c "import secrets; print(secrets.token_hex(32))" > "${SECRET_FILE}"
  chmod 600 "${SECRET_FILE}"
fi

export HOST="0.0.0.0"
export PORT="$(jq -r '.port // 5005' "${OPTIONS_FILE}")"
export BRIDGE_BACKENDS="$(jq -r '.backends // "homeassistant,chromecast"' "${OPTIONS_FILE}")"
export AUTH_MODE="$(jq -r '.auth_mode // "pin"' "${OPTIONS_FILE}")"
export BRIDGE_PIN="$(jq -r '.bridge_pin // "1989"' "${OPTIONS_FILE}")"
export BRIDGE_TOKEN="$(jq -r '.bridge_token // ""' "${OPTIONS_FILE}")"
export HA_ENTITIES="$(jq -r '.ha_entities // ""' "${OPTIONS_FILE}")"
export IGNORE_LOCAL_AUDIO_INPUTS="$(jq -r 'if .ignore_local_audio_inputs == null then true else .ignore_local_audio_inputs end' "${OPTIONS_FILE}")"
export IGNORE_SPEAKERS="$(jq -r '.ignore_speakers // ""' "${OPTIONS_FILE}")"
export CAST_SELF_HEAL="$(jq -r 'if .cast_self_heal == null then true else .cast_self_heal end' "${OPTIONS_FILE}")"
export BRIDGE_TIMEZONE="$(jq -r '.bridge_timezone // ""' "${OPTIONS_FILE}")"
export ENABLE_LIVE_EQ="$(jq -r '.enable_live_eq // true' "${OPTIONS_FILE}")"
export DEFAULT_VOLUME="$(jq -r '.default_volume // 35' "${OPTIONS_FILE}")"
export AI_PROVIDER="$(jq -r '.ai_provider // "none"' "${OPTIONS_FILE}")"
export GEMINI_API_KEY="$(jq -r '.gemini_api_key // ""' "${OPTIONS_FILE}")"
export OPENAI_API_KEY="$(jq -r '.openai_api_key // ""' "${OPTIONS_FILE}")"
export SESSION_SECRET="$(cat "${SECRET_FILE}")"
export DATA_DIR="/data"

# Automatically wire Home Assistant Supervisor Core API when running inside HA OS
if [ -n "${SUPERVISOR_TOKEN:-}" ]; then
  export HA_URL="http://supervisor/core"
  export HA_TOKEN="${SUPERVISOR_TOKEN}"
fi

echo "Starting AttenuatorFM Home Bridge on port ${PORT} (backends: ${BRIDGE_BACKENDS}, auth: ${AUTH_MODE})..."
exec gunicorn -w 1 --threads 16 -b "0.0.0.0:${PORT}" --timeout 180 bridge.server:app
