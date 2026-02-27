# Release Runbook

## Ownership

- Release owner: `TBD` (assign before go-live)
- Backup owner: `TBD` (assign before go-live)
- Incident channel: `TBD` (Slack/Teams room)

## 1. Pre-Deploy Gate

Run from repo root:

```bash
./venv/bin/ruff check backend
./venv/bin/python -m pytest backend/tests -q
cd frontend && npm run build && cd ..
```

Validate configuration:

```bash
make release-preflight
# Optional cloud checks (requires gcloud auth):
make release-preflight-cloud
```

## 2. Deploy Steps

Backend deploy:

```bash
export GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID
export REGION=us-central1
export SERVICE_NAME=ai-wellbeing-helper
export CALM_CARD_BUCKET=YOUR_BUCKET
export ALLOWED_ORIGINS=https://YOUR_PROJECT.web.app,https://YOUR_PROJECT.firebaseapp.com
export GEMINI_API_SECRET_NAME=GEMINI_API_KEY
./infra/deploy.sh
```

Capture URL:

```bash
BACKEND_URL="$(gcloud run services describe "$SERVICE_NAME" \
  --region "$REGION" \
  --project "$GOOGLE_CLOUD_PROJECT" \
  --format 'value(status.url)')"
echo "$BACKEND_URL"
```

Frontend deploy:

```bash
cd frontend
export VITE_WS_URL="${BACKEND_URL}/ws"
export VITE_FIREBASE_API_KEY=...
export VITE_FIREBASE_AUTH_DOMAIN=...
export VITE_FIREBASE_PROJECT_ID=...
export VITE_FIREBASE_STORAGE_BUCKET=...
export VITE_FIREBASE_MESSAGING_SENDER_ID=...
export VITE_FIREBASE_APP_ID=...
npm ci
npm run build
cd ..
firebase deploy --only hosting --project "$GOOGLE_CLOUD_PROJECT"
```

## 3. Smoke Validation

Automated checks:

```bash
export BACKEND_URL=https://YOUR_BACKEND_URL
export FIREBASE_ID_TOKEN=YOUR_FIREBASE_ID_TOKEN
make release-smoke
```

Manual checks:

- Start Talking and verify audible AI response stream.
- Interrupt while AI is speaking and confirm barge-in behavior.
- Enable See Mode and verify no repeated websocket errors.
- End session with consent disabled and enabled in separate runs.

## 4. Observability Checks

Verify these log signals appear and are actionable:

- `setup_timeout`
- `auth_failed` / `auth_missing`
- `payload_too_large`
- `Persistence suppressed for session`

Cloud Logging query starter:

```text
resource.type="cloud_run_revision"
resource.labels.service_name="ai-wellbeing-helper"
severity>=DEFAULT
("setup_timeout" OR "auth_failed" OR "payload_too_large" OR "Persistence suppressed")
```

## 5. Rollback

Dry-run rehearsal:

```bash
make release-rollback-dry-run
```

Identify previous stable revision:

```bash
gcloud run revisions list \
  --service "$SERVICE_NAME" \
  --region "$REGION" \
  --project "$GOOGLE_CLOUD_PROJECT"
```

Roll back backend traffic:

```bash
gcloud run services update-traffic "$SERVICE_NAME" \
  --region "$REGION" \
  --project "$GOOGLE_CLOUD_PROJECT" \
  --to-revisions PREVIOUS_STABLE_REVISION=100
```

Roll back frontend Hosting:

```bash
firebase hosting:releases:list --project "$GOOGLE_CLOUD_PROJECT"
firebase hosting:rollback --project "$GOOGLE_CLOUD_PROJECT"
```

## 6. Top Incident Cases

### A) Auth setup failures (`auth_missing` / `auth_failed`)

- Confirm Firebase Anonymous Auth is enabled.
- Confirm frontend Firebase env values at build time.
- Confirm backend service account can verify Firebase tokens.

### B) WebSocket disconnect loops

- Confirm `VITE_WS_URL` points to `wss://.../ws`.
- Confirm `ALLOWED_ORIGINS` includes both hosting domains.
- Confirm Cloud Run URL and TLS endpoint are reachable.

### C) Storage/Firestore failures

- Confirm `CALM_CARD_BUCKET` exists and IAM allows write/sign.
- Confirm Firestore database exists in native mode.
- Confirm `GOOGLE_CLOUD_PROJECT` is set correctly in Cloud Run env vars.
