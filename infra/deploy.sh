#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────────
#  deploy.sh — one-command deploy of the AI Wellbeing Helper backend to Cloud Run
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:-$(gcloud config get-value project 2>/dev/null || true)}"
REGION="${REGION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-ai-wellbeing-helper}"
CALM_CARD_BUCKET="${CALM_CARD_BUCKET:-${SERVICE_NAME}-calm-cards}"
ALLOWED_ORIGINS="${ALLOWED_ORIGINS:-}"
GEMINI_API_SECRET_NAME="${GEMINI_API_SECRET_NAME:-GEMINI_API_KEY}"
IMAGE="gcr.io/${PROJECT_ID}/${SERVICE_NAME}"
ENV_VARS="^@^GOOGLE_CLOUD_PROJECT=${PROJECT_ID}@CALM_CARD_BUCKET=${CALM_CARD_BUCKET}@ALLOWED_ORIGINS=${ALLOWED_ORIGINS}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "ERROR: GOOGLE_CLOUD_PROJECT is not set and gcloud has no default project." >&2
  exit 1
fi

if [[ -z "${ALLOWED_ORIGINS}" ]]; then
  echo "ERROR: ALLOWED_ORIGINS is required (example: https://your-frontend.web.app)." >&2
  exit 1
fi

echo "==> Using project: ${PROJECT_ID}"
echo "==> Using region: ${REGION}"
echo "==> Service name: ${SERVICE_NAME}"

echo "==> Verifying Secret Manager secret: ${GEMINI_API_SECRET_NAME}"
gcloud secrets describe "${GEMINI_API_SECRET_NAME}" --project "${PROJECT_ID}" >/dev/null

echo "==> Building container image..."
gcloud builds submit ./backend \
  --tag "${IMAGE}" \
  --project "${PROJECT_ID}"

echo "==> Deploying to Cloud Run (WebSocket-compatible)..."
gcloud run deploy "${SERVICE_NAME}" \
  --image "${IMAGE}" \
  --region "${REGION}" \
  --allow-unauthenticated \
  --timeout 3600 \
  --concurrency 20 \
  --min-instances 0 \
  --max-instances 10 \
  --set-env-vars "${ENV_VARS}" \
  --set-secrets "GEMINI_API_KEY=${GEMINI_API_SECRET_NAME}:latest" \
  --project "${PROJECT_ID}"

echo "==> Done! Service URL:"
gcloud run services describe "${SERVICE_NAME}" \
  --region "${REGION}" \
  --project "${PROJECT_ID}" \
  --format "value(status.url)"
