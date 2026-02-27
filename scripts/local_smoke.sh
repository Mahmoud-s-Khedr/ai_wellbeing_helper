#!/usr/bin/env bash
set -euo pipefail

BACKEND_URL="${BACKEND_URL:-http://127.0.0.1:8000}"
PYTHON_BIN="${PYTHON_BIN:-./venv/bin/python}"
LOCAL_USER_ID="${LOCAL_USER_ID:-local-user}"

if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "ERROR: PYTHON_BIN not executable: ${PYTHON_BIN}" >&2
  exit 1
fi

echo "==> Health check (${BACKEND_URL}/health)"
curl -fsS "${BACKEND_URL}/health" | tee /tmp/ai_wh_local_health.json >/dev/null
grep -q '"status":"healthy"\|"status": "healthy"' /tmp/ai_wh_local_health.json
echo "health: ok"

WS_URL="${BACKEND_URL/https/wss}"
WS_URL="${WS_URL/http/ws}/ws"

echo "==> WebSocket smoke checks (local auth + local calm card)"
SMOKE_OUTPUT="$("${PYTHON_BIN}" ./scripts/smoke_ws.py \
  --ws-url "${WS_URL}" \
  --auth-mode local \
  --local-user-id "${LOCAL_USER_ID}" \
  --consent \
  --expect-calm-card-prefix /calm-cards/)"
printf '%s\n' "${SMOKE_OUTPUT}"

CALM_CARD_PATH="$(printf '%s\n' "${SMOKE_OUTPUT}" | awk -F= '/^calm_card_url=/{print $2; exit}')"
if [[ -z "${CALM_CARD_PATH}" ]]; then
  echo "ERROR: calm_card_url was not emitted by smoke test." >&2
  exit 1
fi

echo "==> Verifying calm card fetch (${CALM_CARD_PATH})"
curl -fsS "${BACKEND_URL}${CALM_CARD_PATH}" | tee /tmp/ai_wh_local_calm_card.html >/dev/null
grep -q "Your Calm Plan Card" /tmp/ai_wh_local_calm_card.html
echo "calm_card_fetch: ok"
