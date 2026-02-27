#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_DIR="${REPO_ROOT}/venv"
REQ_FILE="${REPO_ROOT}/backend/requirements.txt"
PYTHON_BIN="${VENV_DIR}/bin/python"

PIP_PRIMARY_INDEX_URL="${PIP_PRIMARY_INDEX_URL:-https://pypi.org/simple}"
PIP_FALLBACK_INDEX_URL="${PIP_FALLBACK_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
PIP_RETRIES="${PIP_RETRIES:-3}"
PIP_TIMEOUT="${PIP_TIMEOUT:-20}"
TOOLING_REQUIREMENTS="${TOOLING_REQUIREMENTS:-}"

TOOLING_PACKAGES=("ruff==0.15.2" "black==26.1.0")
if [[ -n "${TOOLING_REQUIREMENTS}" ]]; then
  read -r -a TOOLING_PACKAGES <<< "${TOOLING_REQUIREMENTS}"
fi

log() {
  printf "==> %s\n" "$*"
}

die() {
  printf "ERROR: %s\n" "$*" >&2
  exit 1
}

ensure_python_target() {
  local py_version
  py_version="$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
  if [[ "${py_version}" != "3.14" ]]; then
    die "python3 resolved to ${py_version}; this bootstrap requires Python 3.14."
  fi
}

hard_delete_venv() {
  python3 - "${VENV_DIR}" <<'PY'
import os
import shutil
import sys

target = sys.argv[1]
if os.path.isdir(target):
    shutil.rmtree(target)
PY
}

rebuild_venv() {
  ensure_python_target
  log "Removing existing venv at ${VENV_DIR}"
  hard_delete_venv

  log "Creating venv with python3"
  (cd "${REPO_ROOT}" && python3 -m venv venv)

  [[ -x "${PYTHON_BIN}" ]] || die "venv creation failed; missing ${PYTHON_BIN}"
  log "Created venv: $("${PYTHON_BIN}" --version)"
}

install_with_index() {
  local index_url="$1"
  local pip_common_args=(
    --disable-pip-version-check
    --retries "${PIP_RETRIES}"
    --timeout "${PIP_TIMEOUT}"
    --index-url "${index_url}"
  )

  "${PYTHON_BIN}" -m pip install "${pip_common_args[@]}" --upgrade pip setuptools wheel
  "${PYTHON_BIN}" -m pip install "${pip_common_args[@]}" -r "${REQ_FILE}"
  # Keep lint/format tooling aligned with CI so bootstrap-backend can run end-to-end.
  "${PYTHON_BIN}" -m pip install "${pip_common_args[@]}" "${TOOLING_PACKAGES[@]}"
}

install_deps() {
  [[ -x "${PYTHON_BIN}" ]] || die "venv not found. Run './scripts/bootstrap_backend_env.sh rebuild' first."
  [[ -f "${REQ_FILE}" ]] || die "requirements file not found at ${REQ_FILE}"

  log "Installing backend dependencies from ${REQ_FILE}"
  log "Primary index: ${PIP_PRIMARY_INDEX_URL}"
  if install_with_index "${PIP_PRIMARY_INDEX_URL}"; then
    log "Dependency install succeeded via primary index."
  else
    log "Primary index failed. Retrying with fallback index: ${PIP_FALLBACK_INDEX_URL}"
    if install_with_index "${PIP_FALLBACK_INDEX_URL}"; then
      log "Dependency install succeeded via fallback index."
    else
      die "Failed to install dependencies from both indexes. Check DNS/network and optionally override PIP_PRIMARY_INDEX_URL or PIP_FALLBACK_INDEX_URL."
    fi
  fi

  log "Running pip check"
  "${PYTHON_BIN}" -m pip check
}

usage() {
  cat <<'EOF'
Usage:
  ./scripts/bootstrap_backend_env.sh rebuild
  ./scripts/bootstrap_backend_env.sh install
EOF
}

main() {
  local command="${1:-}"
  case "${command}" in
    rebuild)
      rebuild_venv
      ;;
    install)
      install_deps
      ;;
    *)
      usage
      exit 1
      ;;
  esac
}

main "$@"
