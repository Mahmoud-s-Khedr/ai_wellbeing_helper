#!/usr/bin/env bash
set -euo pipefail

PROJECT_ID="${GOOGLE_CLOUD_PROJECT:-}"
REGION="${REGION:-us-central1}"
SERVICE_NAME="${SERVICE_NAME:-ai-wellbeing-helper}"

if [[ -z "${PROJECT_ID}" ]]; then
  echo "ERROR: GOOGLE_CLOUD_PROJECT is required." >&2
  exit 1
fi

command -v gcloud >/dev/null || {
  echo "ERROR: gcloud is required." >&2
  exit 1
}
command -v firebase >/dev/null || {
  echo "ERROR: firebase CLI is required." >&2
  exit 1
}

echo "==> Backend revisions"
gcloud run revisions list \
  --service "${SERVICE_NAME}" \
  --region "${REGION}" \
  --project "${PROJECT_ID}" \
  --format="table(name,service,traffic[0].percent,createTime)"

echo ""
echo "==> Frontend releases"
firebase hosting:releases:list --project "${PROJECT_ID}"

cat <<EOF

==> Dry-run complete. Use these rollback commands during incident response:

gcloud run services update-traffic "${SERVICE_NAME}" \\
  --region "${REGION}" \\
  --project "${PROJECT_ID}" \\
  --to-revisions PREVIOUS_STABLE_REVISION=100

firebase hosting:rollback --project "${PROJECT_ID}"
EOF
