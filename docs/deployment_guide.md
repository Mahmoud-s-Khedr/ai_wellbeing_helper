# Deployment Guide (Production)

This guide is the source of truth for deploying:
- Backend: FastAPI WebSocket service on Cloud Run
- Frontend: React/Vite static bundle on Firebase Hosting

For local Docker-based deployment, use
[docs/local_deployment_guide.md](local_deployment_guide.md).

## 1. Architecture and Trust Boundaries

- Browser app (Firebase Hosting) authenticates users with Firebase Anonymous Auth.
- Browser opens a WebSocket to Cloud Run using `VITE_WS_URL` (`wss://.../ws`).
- Backend verifies Firebase ID tokens before starting a Gemini session.
- Backend accesses:
  - Gemini API (`GEMINI_API_KEY` from Secret Manager)
  - Firestore (`GOOGLE_CLOUD_PROJECT`)
  - Cloud Storage (`CALM_CARD_BUCKET`)

Trust boundaries:
- Public internet to Cloud Run is allowed, but application access is controlled by token verification in `/ws` setup flow.
- CORS is restricted by `ALLOWED_ORIGINS`.

## 2. Prerequisites

Tools:
- `gcloud` CLI
- `firebase` CLI
- `node` 20+
- `python` 3.14 (for local validation)

Enable APIs in GCP project:
- Cloud Run API
- Cloud Build API
- Artifact Registry API
- Secret Manager API
- Firestore API
- Cloud Storage API
- Identity Toolkit API (Firebase Auth)

Required infrastructure:
- Firestore database created in native mode
- Cloud Storage bucket for calm cards
- Secret `GEMINI_API_KEY` created in Secret Manager

## 3. Required Configuration Matrix

### Backend runtime env vars (Cloud Run)

| Variable | Required | Example | Notes |
|---|---|---|---|
| `GOOGLE_CLOUD_PROJECT` | Yes | `my-project` | Used by Firestore/Storage clients |
| `CALM_CARD_BUCKET` | Yes | `ai-wellbeing-helper-calm-cards` | Bucket for calm-card HTML |
| `ALLOWED_ORIGINS` | Yes | `https://my-app.web.app,https://my-app.firebaseapp.com` | Comma-separated CORS allowlist |
| `GEMINI_API_KEY` | Yes (secret) | Secret Manager | Injected via `--set-secrets` |

### Frontend build env vars (Vite)

| Variable | Required | Example | Notes |
|---|---|---|---|
| `VITE_WS_URL` | Yes | `wss://ai-wellbeing-helper-xyz-uc.a.run.app/ws` | Required in production |
| `VITE_FIREBASE_API_KEY` | Yes | `AIza...` | Firebase web config |
| `VITE_FIREBASE_AUTH_DOMAIN` | Yes | `my-project.firebaseapp.com` | Firebase web config |
| `VITE_FIREBASE_PROJECT_ID` | Yes | `my-project` | Firebase web config |
| `VITE_FIREBASE_STORAGE_BUCKET` | Recommended | `my-project.appspot.com` | Firebase web config |
| `VITE_FIREBASE_MESSAGING_SENDER_ID` | Recommended | `123456789` | Firebase web config |
| `VITE_FIREBASE_APP_ID` | Yes | `1:123:web:abc` | Firebase web config |

## 4. Manual Deployment Track

### 4.1 Backend (Cloud Run)

1. Authenticate and select project:

```bash
gcloud auth login
gcloud config set project YOUR_PROJECT_ID
```

2. Ensure secret exists:

```bash
gcloud secrets describe GEMINI_API_KEY --project YOUR_PROJECT_ID
```

3. Deploy backend:

```bash
export GOOGLE_CLOUD_PROJECT=YOUR_PROJECT_ID
export REGION=us-central1
export SERVICE_NAME=ai-wellbeing-helper
export CALM_CARD_BUCKET=YOUR_BUCKET_NAME
export ALLOWED_ORIGINS=https://YOUR_PROJECT_ID.web.app,https://YOUR_PROJECT_ID.firebaseapp.com
export GEMINI_API_SECRET_NAME=GEMINI_API_KEY

./infra/deploy.sh
```

4. Capture backend URL:

```bash
BACKEND_URL="$(gcloud run services describe "$SERVICE_NAME" \
  --region "$REGION" \
  --project "$GOOGLE_CLOUD_PROJECT" \
  --format 'value(status.url)')"
echo "$BACKEND_URL"
```

### 4.2 Frontend (Firebase Hosting)

1. Set Firebase project alias:

```bash
cp .firebaserc.template .firebaserc
# Edit .firebaserc and replace "your-project-id" with your project id
```

2. Build frontend with deployment env:

```bash
cd frontend
npm ci

export VITE_WS_URL="${BACKEND_URL}/ws"
export VITE_FIREBASE_API_KEY=YOUR_FIREBASE_API_KEY
export VITE_FIREBASE_AUTH_DOMAIN=YOUR_PROJECT_ID.firebaseapp.com
export VITE_FIREBASE_PROJECT_ID=YOUR_PROJECT_ID
export VITE_FIREBASE_STORAGE_BUCKET=YOUR_FIREBASE_STORAGE_BUCKET
export VITE_FIREBASE_MESSAGING_SENDER_ID=YOUR_SENDER_ID
export VITE_FIREBASE_APP_ID=YOUR_FIREBASE_APP_ID

npm run build
cd ..
```

3. Deploy Hosting:

```bash
firebase login
firebase deploy --only hosting --project "$GOOGLE_CLOUD_PROJECT"
```

## 5. CI/CD Deployment Track (GitHub Actions + OIDC/WIF)

This repo includes [.github/workflows/deploy.yml](../.github/workflows/deploy.yml).

### 5.1 Required GitHub Secrets

- `GCP_WORKLOAD_IDENTITY_PROVIDER`
- `GCP_SERVICE_ACCOUNT_EMAIL`

### 5.2 Required GitHub Repository Variables

- `GCP_PROJECT_ID`
- `GCP_REGION` (recommended: `us-central1`)
- `CLOUD_RUN_SERVICE` (recommended: `ai-wellbeing-helper`)
- `FRONTEND_ORIGIN` (for backend `ALLOWED_ORIGINS`)
- `GEMINI_API_SECRET_NAME` (recommended: `GEMINI_API_KEY`)
- `VITE_FIREBASE_API_KEY`
- `VITE_FIREBASE_AUTH_DOMAIN`
- `VITE_FIREBASE_PROJECT_ID`
- `VITE_FIREBASE_STORAGE_BUCKET`
- `VITE_FIREBASE_MESSAGING_SENDER_ID`
- `VITE_FIREBASE_APP_ID`

### 5.3 Pipeline Behavior

1. `deploy-backend` job:
   - Authenticates to GCP with OIDC.
   - Runs `infra/deploy.sh`.
   - Exposes deployed Cloud Run URL as output.
2. `deploy-frontend` job:
   - Builds frontend with `VITE_WS_URL=<cloud_run_url>/ws`.
   - Deploys to Firebase Hosting.

### 5.4 Running the Pipeline

- Trigger the `Deploy` workflow via GitHub Actions `workflow_dispatch`.

## 6. Post-Deploy Smoke Tests

1. Health endpoint:

```bash
curl -sS "${BACKEND_URL}/health"
```

Expected: JSON with `"status": "healthy"`.

2. Frontend loads on Hosting URL and can connect.
3. Start a session and confirm:
   - `session_started` received
   - streaming audio/text works
   - `end_session` returns summary payload
4. Calm card URL is present (or valid data URI fallback if storage upload unavailable).

## 7. Rollback

### Backend rollback (Cloud Run revision)

```bash
gcloud run revisions list \
  --service "$SERVICE_NAME" \
  --region "$REGION" \
  --project "$GOOGLE_CLOUD_PROJECT"

gcloud run services update-traffic "$SERVICE_NAME" \
  --region "$REGION" \
  --project "$GOOGLE_CLOUD_PROJECT" \
  --to-revisions REVISION_NAME=100
```

### Frontend rollback (Firebase Hosting)

```bash
firebase hosting:releases:list --project "$GOOGLE_CLOUD_PROJECT"
firebase hosting:rollback --project "$GOOGLE_CLOUD_PROJECT"
```

## 8. Troubleshooting

### `auth_missing` / `auth_failed` in websocket logs
- Confirm frontend Firebase config values are set.
- Confirm Anonymous Auth is enabled in Firebase project.
- Confirm backend service account can verify Firebase tokens.

### WebSocket fails to connect from Hosting
- Confirm `VITE_WS_URL` points to `wss://<cloud-run-url>/ws`.
- Confirm `ALLOWED_ORIGINS` includes both Hosting domains:
  - `https://<project>.web.app`
  - `https://<project>.firebaseapp.com`

### Deploy script fails with secret errors
- Verify secret exists:
  - `gcloud secrets describe GEMINI_API_KEY --project <project>`
- Verify Cloud Run runtime service account can access latest secret version.

### Calm card upload fails
- Confirm `CALM_CARD_BUCKET` exists.
- Confirm runtime service account has `storage.objectAdmin` (or minimum required write/sign permissions).
- If upload fails, app returns base64 HTML fallback; this is expected behavior.

## 9. Recommended Pre-Deploy Checks

```bash
make bootstrap-backend
make doctor
make lint
make test
cd frontend && npm ci && npm run build
```

Release-specific validators:

```bash
make release-preflight
# Optional cloud-resource checks (requires active gcloud auth):
make release-preflight-cloud
```

## 10. Scripted Smoke Validation

After deployment, run:

```bash
export BACKEND_URL=https://YOUR_BACKEND_URL
export FIREBASE_ID_TOKEN=YOUR_FIREBASE_ID_TOKEN
make release-smoke
```

This validates:

- `/health` status check
- authenticated websocket setup (`session_started`)
- crisis signaling from transcript stream (`crisis_detected`)
- payload limit guard (`payload_too_large`)
- session summary generation (`session_summary`)

Manual checks still required:

- audible AI stream quality
- barge-in behavior under live audio
- camera See Mode behavior in browser

## 11. Known Warnings (Non-Blocking for This Release)

Current backend test run may emit deprecation warnings under Python 3.14 from transitive dependencies:

- `google-genai` (`_UnionGenericAlias` deprecation path)
- `starlette` (`asyncio.iscoroutinefunction` deprecation path)
- `fastapi` (`asyncio.iscoroutinefunction` deprecation path)

These warnings are currently informational and do not fail lint/tests/build.
Track upstream fixes before Python 3.16/3.17 upgrade windows.

## 12. Rollback Rehearsal Checklist (Dry-Run)

Before release window:

1. List backend revisions and identify previous stable target.
2. Confirm rollback command renders correctly with current env vars.
3. List frontend hosting releases and confirm rollback target exists.
4. Validate incident communication path and release owner assignment.

Command:

```bash
make release-rollback-dry-run
```

Runbook source: [docs/release_runbook.md](release_runbook.md).
