# AI Wellbeing Helper

An AI-powered voice wellbeing companion built for the Egyptian market. Uses **Gemini Live API** for real-time voice conversation with barge-in support, camera-based grounding exercises, crisis detection, and session calm-plan card generation.

## Architecture

```
Client (React + Vite PWA)
  ├── Mic → 16kHz PCM → WebSocket → Backend
  ├── Camera JPEG (1 FPS) → WebSocket → Backend
  └── Receives 24kHz PCM audio ← WebSocket ← Backend

Backend (FastAPI / Cloud Run)
  ├── /ws  WebSocket endpoint
  ├── → Gemini Live API (Vertex / Gemini API)   [audio + vision]
  ├── → Firestore                                [user profile / sessions]
  └── → Cloud Storage                            [calm card HTML]
```

## Features

| Feature | Status |
|---|---|
| Real-time voice conversation (Gemini Live API) | ✅ |
| Barge-in / Interruption | ✅ |
| Camera "See Mode" grounding exercises | ✅ |
| Safety system instruction (non-clinical) | ✅ |
| Crisis detection + Egypt emergency numbers | ✅ |
| Opt-in memory (Firestore) | ✅ |
| Session summary + Calm Plan Card | ✅ |
| Cloud Run deployment + WebSocket support | ✅ |
| Local Docker deployment (local auth + SQLite + file cards) | ✅ |
| Auto-reconnect with exponential backoff | ✅ |

## WebSocket Compatibility Notes

- `type: "text"` accepts optional fields:
  - `source` (example: `"speech_transcript"`)
  - `is_final` (boolean)
- These are backward-compatible extensions. Older clients can continue sending
  `{ "type": "text", "text": "..." }`.

## Local Development

### Requirements

- Python 3.14
- Node.js 20+
- A [Gemini API key](https://aistudio.google.com/) or Google Cloud credentials (for Vertex AI)
- Firebase project credentials for anonymous auth when using `VITE_AUTH_MODE=firebase`

### Setup

```bash
# 1. Clone the repo
git clone <repo-url> && cd ai_wellbeing_helper

# 2. Bootstrap backend environment (canonical path)
make bootstrap-backend

# 3. Configure backend environment
cp backend/.env.example backend/.env
# Fill in GEMINI_API_KEY in backend/.env
# Optionally override GEMINI_LIVE_MODEL; default is:
# models/gemini-2.5-flash-native-audio-preview-12-2025
# Optional resilience defaults:
# CRISIS_QUOTA_COOLDOWN_SECONDS=60
# GEMINI_LIVE_RECONNECT_ATTEMPTS=2
# GEMINI_LIVE_RECONNECT_BACKOFF_MS=750

# 4. Run backend from repo root
make dev
# backend/.env is loaded automatically by backend settings

# 5. Configure frontend auth/ws env
cp frontend/.env.example frontend/.env
# For cloud-style local dev, fill in VITE_FIREBASE_* values.
# For local auth mode, set VITE_AUTH_MODE=local and (optionally) VITE_LOCAL_USER_ID.

# 6. Run frontend
cd frontend
npm install
npm run dev
```

### Troubleshooting Bootstrap / Network

- This project expects dependency installation through the venv interpreter (`./venv/bin/python -m pip ...`) or an activated venv shell.
- Backend runtime configuration is loaded from `backend/.env` (fallback `.env` at repo root).
- If network or DNS is flaky, rerun bootstrap with explicit index URLs:

```bash
PIP_PRIMARY_INDEX_URL=https://pypi.org/simple \
PIP_FALLBACK_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple \
make bootstrap-backend
```

- You can run stages independently:

```bash
make venv-rebuild
make deps-install
make deps-verify
```

### Troubleshooting Local Live Model Errors

If websocket setup returns `gemini_model_unsupported` or mentions
`bidiGenerateContent`, configure a supported live model and restart:

```bash
# backend/.env.local
GEMINI_LIVE_MODEL=models/gemini-2.5-flash-native-audio-preview-12-2025

make local-down
make local-up
```

### Troubleshooting Crisis Quota / Stream Disconnects

- If logs show repeated `429 RESOURCE_EXHAUSTED` for crisis analysis, backend now
  enters degraded mode and emits one websocket warning:
  - `warning.code = crisis_analysis_degraded`
  - During cooldown, crisis detection uses local keyword fallback.
- Tune cooldown and reconnect behavior in `backend/.env.local`:

```bash
CRISIS_QUOTA_COOLDOWN_SECONDS=60
GEMINI_LIVE_RECONNECT_ATTEMPTS=2
GEMINI_LIVE_RECONNECT_BACKOFF_MS=750
```

- If provider reconnect retries fail, backend emits:
  - `error.code = gemini_stream_unavailable`
  - websocket closes cleanly so frontend reconnect flow can recover.

### Testing the Gemini Live API connection

```bash
cd backend
export GEMINI_API_KEY="your-key-here"
python cli_test.py
# Output: "Connected to Gemini Live API..." + audio saved to output.pcm
```

## Local Deployment (Docker Compose)

This path runs backend + frontend locally with:
- local auth mode (no Firebase token verification)
- SQLite persistence (`backend/data/local.db`)
- local calm-card files (`backend/data/calm_cards`)

It still requires `GEMINI_API_KEY` and internet access for Gemini API calls.

```bash
# 1. Configure local backend env
cp backend/.env.local.example backend/.env.local
# Set GEMINI_API_KEY in backend/.env.local
# Default live model is already set via GEMINI_LIVE_MODEL in the template.

# 2. Build and start local stack
make local-up

# 3. Validate local runtime
make local-smoke

# 4. Open frontend
# http://localhost:5173

# 5. Stop local stack
make local-down
```

Detailed local deployment docs:
[docs/local_deployment_guide.md](docs/local_deployment_guide.md).

## Deployment

```bash
# Prerequisites: gcloud CLI installed and authenticated
export GOOGLE_CLOUD_PROJECT=your-project-id
export ALLOWED_ORIGINS=https://your-frontend.web.app

# Backend deploy
chmod +x infra/deploy.sh
./infra/deploy.sh
```

Full deployment instructions are maintained in
[docs/deployment_guide.md](docs/deployment_guide.md).

For local deployment instructions, use
[docs/local_deployment_guide.md](docs/local_deployment_guide.md).

Release operations references:

- [docs/release_runbook.md](docs/release_runbook.md)
- [CHANGELOG.md](CHANGELOG.md)

The guide includes:
1. Manual production deployment (Cloud Run backend + Firebase Hosting frontend)
2. CI/CD deployment with GitHub Actions + OIDC/WIF
3. Smoke tests, rollback commands, and troubleshooting

## Demo Script (for judges)

1. Open the app → Connect → say *"I'm overwhelmed and can't sleep."*
2. While AI is responding, click **Start Recording** again → barge-in stops the AI.
3. Check **See Mode** → point camera at desk → AI leads a 5-4-3-2-1 grounding exercise.
4. Click **End Session & Get Summary** → Calm Plan Card appears.
5. Pre-planned trigger phrase → crisis panel with Egypt emergency numbers (122/123/180) appears.

## Project Structure

```text
ai_wellbeing_helper/
|- .github/workflows/
|  |- ci.yml                # Lint/test/build checks
|  '- deploy.yml            # OIDC-based backend + frontend deploy
|- firebase.json             # Firebase Hosting config
|- .firebaserc.template      # Firebase project alias template
|- docker-compose.local.yml  # Local backend+frontend stack
|- backend/
|  |- main.py               # FastAPI app + /ws WebSocket endpoint
|  |- Dockerfile            # Cloud Run container
|  |- requirements.txt
|  |- cli_test.py           # CLI test for Gemini Live API
|  '- core/
|     |- config.py         # Settings / env vars
|     |- gemini_live.py    # Gemini Live session wrapper
|     |- db.py             # Firestore utilities
|     |- crisis.py         # Crisis text classifier
|     |- summary.py        # Session summary generator
|     '- calm_card.py      # Calm Plan Card renderer + Cloud Storage uploader
|- frontend/
|  |- src/
|  |  |- App.jsx           # React app + WebAudio/WebSocket client
|  |  |- main.jsx          # React entrypoint
|  |  '- styles.css        # App styling
|  |- public/
|  |  |- processor.js      # AudioWorklet PCM encoder
|  |  |- sw.js             # Service worker
|  |  '- manifest.webmanifest
|  |- index.html            # Vite entry
|  |- Dockerfile.local      # Local container build for static frontend
|  '- vite.config.js        # Vite config + /ws proxy
|- infra/
|  '- deploy.sh             # Cloud Run deploy script
|- scripts/
|  |- bootstrap_backend_env.sh
|  |- local_smoke.sh         # Local stack smoke checks
|  |- release_preflight.sh  # Env/resource readiness checks
|  |- release_smoke.sh      # Health + WebSocket smoke wrapper
|  '- smoke_ws.py           # Scripted /ws smoke checks
'- docs/
   |- deployment_guide.md       # Production deployment source of truth
   |- local_deployment_guide.md # Local deployment source of truth
   '- release_runbook.md        # Release/incident runbook
```

## GCP Services Used

- **Cloud Run** – Backend hosting with WebSocket support
- **Vertex AI / Gemini API** – Live API for real-time audio + vision
- **Firestore** – Opt-in user profiles and session logs
- **Cloud Storage** – Calm Plan Card storage
- **Cloud Build** – Container builds
- **Cloud Logging** – Session lifecycle traces
