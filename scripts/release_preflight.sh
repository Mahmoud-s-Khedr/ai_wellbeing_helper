#!/usr/bin/env bash
set -euo pipefail

CHECK_CLOUD=0
if [[ "${1:-}" == "--check-cloud" ]]; then
  CHECK_CLOUD=1
fi

REGION="${REGION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-ai-wellbeing-helper}"
GEMINI_API_SECRET_NAME="${GEMINI_API_SECRET_NAME:-GEMINI_API_KEY}"
CALM_CARD_BUCKET="${CALM_CARD_BUCKET:-${SERVICE_NAME}-calm-cards}"

fail() {
  echo "ERROR: $*" >&2
  exit 1
}

note() {
  echo "==> $*"
}

check_var() {
  local var_name="$1"
  if [[ -z "${!var_name:-}" ]]; then
    fail "Missing required env var: ${var_name}"
  fi
}

check_var GOOGLE_CLOUD_PROJECT
check_var ALLOWED_ORIGINS
check_var VITE_FIREBASE_API_KEY
check_var VITE_FIREBASE_AUTH_DOMAIN
check_var VITE_FIREBASE_PROJECT_ID
check_var VITE_FIREBASE_APP_ID

note "Validated required local env vars."

if [[ -n "${VITE_WS_URL:-}" ]]; then
  if [[ "${VITE_WS_URL}" != wss://*"/ws" && "${VITE_WS_URL}" != ws://*"/ws" ]]; then
    fail "VITE_WS_URL must end with /ws (current: ${VITE_WS_URL})"
  fi
  note "VITE_WS_URL format looks valid."
else
  note "VITE_WS_URL is not set locally (acceptable if set by CI deploy workflow)."
fi

if [[ "${CHECK_CLOUD}" -eq 0 ]]; then
  note "Cloud validation skipped. Re-run with --check-cloud to verify GCP resources."
  exit 0
fi

command -v gcloud >/dev/null || fail "gcloud is required for --check-cloud mode"

ACTIVE_ACCOUNT="$(gcloud auth list --filter=status:ACTIVE --format='value(account)' || true)"
[[ -n "${ACTIVE_ACCOUNT}" ]] || fail "No active gcloud account found"
note "Active gcloud account: ${ACTIVE_ACCOUNT}"

note "Checking required GCP APIs..."
for api in run.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com firestore.googleapis.com storage.googleapis.com; do
  gcloud services list \
    --enabled \
    --project "${GOOGLE_CLOUD_PROJECT}" \
    --filter="name:${api}" \
    --format='value(name)' | grep -q "${api}" || fail "API not enabled: ${api}"
done

note "Checking Secret Manager secret..."
gcloud secrets describe "${GEMINI_API_SECRET_NAME}" --project "${GOOGLE_CLOUD_PROJECT}" >/dev/null

note "Checking Firestore default database..."
gcloud firestore databases describe \
  --project "${GOOGLE_CLOUD_PROJECT}" \
  --database="(default)" >/dev/null

note "Checking Storage bucket..."
gcloud storage buckets describe "gs://${CALM_CARD_BUCKET}" \
  --project "${GOOGLE_CLOUD_PROJECT}" >/dev/null

note "Checking Cloud Run service (if already deployed)..."
if gcloud run services describe "${SERVICE_NAME}" \
  --region "${REGION}" \
  --project "${GOOGLE_CLOUD_PROJECT}" >/dev/null 2>&1; then
  note "Cloud Run service exists: ${SERVICE_NAME}"
else
  note "Cloud Run service not found yet: ${SERVICE_NAME} (expected before first deployment)."
fi

if [[ -n "${FRONTEND_ORIGIN:-}" ]]; then
  if [[ "${ALLOWED_ORIGINS}" != *"${FRONTEND_ORIGIN}"* ]]; then
    fail "ALLOWED_ORIGINS does not include FRONTEND_ORIGIN (${FRONTEND_ORIGIN})"
  fi
  note "ALLOWED_ORIGINS includes FRONTEND_ORIGIN."
fi

note "Preflight checks completed."
