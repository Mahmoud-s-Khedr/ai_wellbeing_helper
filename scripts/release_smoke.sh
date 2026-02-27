#!/usr/bin/env bash
set -euo pipefail

BACKEND_URL="${BACKEND_URL:-}"
FIREBASE_ID_TOKEN="${FIREBASE_ID_TOKEN:-}"
PYTHON_BIN="${PYTHON_BIN:-./venv/bin/python}"

if [[ -z "${BACKEND_URL}" ]]; then
  echo "ERROR: BACKEND_URL is required (e.g. https://service-xyz-uc.a.run.app)." >&2
  exit 1
fi
if [[ -z "${FIREBASE_ID_TOKEN}" ]]; then
  echo "ERROR: FIREBASE_ID_TOKEN is required for websocket setup smoke test." >&2
  exit 1
fi
if [[ ! -x "${PYTHON_BIN}" ]]; then
  echo "ERROR: PYTHON_BIN not executable: ${PYTHON_BIN}" >&2
  exit 1
fi

echo "==> Health check"
curl -fsS "${BACKEND_URL}/health" | tee /tmp/ai_wh_health.json >/dev/null
grep -q '"status":"healthy"\|"status": "healthy"' /tmp/ai_wh_health.json
echo "health: ok"

echo "==> WebSocket smoke checks"
"${PYTHON_BIN}" ./scripts/smoke_ws.py \
  --ws-url "${BACKEND_URL/https/wss}/ws" \
  --token "${FIREBASE_ID_TOKEN}"

cat <<'EOF'
==> Manual UI checklist (not automated)
- Open frontend hosting URL and connect successfully.
- Start Talking -> verify audible AI response stream.
- Interrupt while AI is speaking -> verify barge-in behavior.
- Enable See Mode -> verify no websocket/image errors in logs.
- End Session with consent=false and consent=true in separate sessions.
EOF
