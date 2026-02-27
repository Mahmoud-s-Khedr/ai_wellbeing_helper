# Local Deployment Guide

This guide is the source of truth for local runtime deployment:
- Backend: FastAPI WebSocket service in Docker
- Frontend: static React/Vite bundle in Docker
- Auth: local development identity (no Firebase token requirement)
- Data: SQLite + local calm-card files

## 1. Prerequisites

- Docker Engine + Docker Compose plugin
- A valid `GEMINI_API_KEY`
- Internet access (Gemini API calls are still remote)

## 2. Local Environment Configuration

Create local backend env file:

```bash
cp backend/.env.local.example backend/.env.local
```

Required edits:
- Set `GEMINI_API_KEY` in `backend/.env.local`.

Default local settings in `.env.local.example`:
- `DEPLOYMENT_MODE=local`
- `AUTH_MODE=local_dev`
- `DATA_BACKEND=sqlite`
- `CALM_CARD_BACKEND=local_file`
- `GEMINI_LIVE_MODEL=models/gemini-2.5-flash-native-audio-preview-12-2025`
- `LOCAL_DB_PATH=/app/backend/data/local.db`
- `LOCAL_CALM_CARD_DIR=/app/backend/data/calm_cards`
- `CRISIS_QUOTA_COOLDOWN_SECONDS=60`
- `GEMINI_LIVE_RECONNECT_ATTEMPTS=2`
- `GEMINI_LIVE_RECONNECT_BACKOFF_MS=750`

## 3. Start and Stop

From repo root:

```bash
make local-up
```

This command:
- Copies `backend/.env.local.example` to `backend/.env.local` if missing
- Builds and starts backend (`http://localhost:8000`) and frontend (`http://localhost:5173`)
- Persists local state under `backend/data/`

Stop services:

```bash
make local-down
```

Stream logs:

```bash
make local-logs
```

## 4. Local Smoke Validation

Run:

```bash
make local-smoke
```

Checks performed:
- `GET /health` is healthy
- WebSocket setup using `auth-mode=local`
- Crisis signaling and payload limits
- `end_session` summary delivery
- Local calm-card file URL returned and fetchable

## 5. Runtime Behavior Notes

- In local mode, setup accepts `local_user_id` and does not require Firebase token verification.
- Session/profile persistence uses SQLite at `LOCAL_DB_PATH`.
- Calm-card HTML files are written to `LOCAL_CALM_CARD_DIR` and served at:
  - `/calm-cards/{session_id}.html`
- If persistence is disabled for a session (`consent=false`) or file write fails, calm-card fallback is a `data:` URL.

## 6. Troubleshooting

### Backend fails to start in local mode
- Confirm `backend/.env.local` exists.
- Confirm `GEMINI_API_KEY` is set.
- Inspect `make local-logs` for startup exceptions.

### Connect works but responses fail
- Verify internet connectivity and API key validity.
- Validate key with:

```bash
cd backend
GEMINI_API_KEY=... python cli_test.py
```

### Setup fails with model unsupported / bidiGenerateContent errors
- Ensure `backend/.env.local` contains:
  - `GEMINI_LIVE_MODEL=models/gemini-2.5-flash-native-audio-preview-12-2025`
- Restart local stack:

```bash
make local-down
make local-up
```

### Crisis analysis warning appears (`crisis_analysis_degraded`)
- This means Gemini quota was exhausted for crisis classifier calls.
- Backend temporarily uses local keyword fallback for safety checks during cooldown.
- Configure cooldown window in `backend/.env.local`:
  - `CRISIS_QUOTA_COOLDOWN_SECONDS=60`

### Session closes with `gemini_stream_unavailable`
- This means Gemini Live stream dropped and reconnect retries were exhausted.
- Increase reconnect tolerance in `backend/.env.local` if needed:
  - `GEMINI_LIVE_RECONNECT_ATTEMPTS=2`
  - `GEMINI_LIVE_RECONNECT_BACKOFF_MS=750`
- Restart local stack after env changes:

```bash
make local-down
make local-up
```

### Calm card URL returned but not fetchable
- Confirm `CALM_CARD_BACKEND=local_file`.
- Confirm container write access to `/app/backend/data`.
- Ensure volume mount exists: `./backend/data:/app/backend/data`.
