#!/usr/bin/env bash
# Deploy the repo to the Raspberry Pi over SSH and (re)start the stack.
#
# Copies the repo with rsync (preserving the data/ volume), then builds and
# runs the containers ON the Pi (logger=native armhf, host=native arm64).
#
# Usage: ./deploy/deploy.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
ENV_FILE="${SCRIPT_DIR}/.env"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: ${ENV_FILE} not found. Copy deploy/.env.example to deploy/.env and edit it." >&2
  exit 1
fi
# shellcheck disable=SC1090
source "${ENV_FILE}"

: "${PI_USER:?PI_USER must be set in deploy/.env}"
: "${PI_HOST:?PI_HOST must be set in deploy/.env}"
: "${PI_DIR:?PI_DIR must be set in deploy/.env}"

TARGET="${PI_USER}@${PI_HOST}"

echo ">> Preflight: checking SSH and Docker on ${TARGET} ..."
if ! ssh -o ConnectTimeout=8 "${TARGET}" 'docker compose version >/dev/null 2>&1'; then
  echo "ERROR: cannot reach ${TARGET} over SSH, or docker compose is missing." >&2
  echo "       Run ./deploy/bootstrap.sh first (and ensure SSH keys are set up)." >&2
  exit 1
fi

echo ">> Ensuring remote directory ${PI_DIR} exists ..."
ssh "${TARGET}" "mkdir -p ${PI_DIR}"

echo ">> Syncing repo to ${TARGET}:${PI_DIR} ..."
rsync -az --delete \
  --exclude '.git/' \
  --exclude 'data/' \
  --exclude '.venv/' \
  --exclude '__pycache__/' \
  --exclude '*.pyc' \
  --exclude '.env' \
  --exclude 'deploy/.env' \
  "${REPO_DIR}/" "${TARGET}:${PI_DIR}/"

echo ">> Building and starting the stack on ${TARGET} ..."
ssh "${TARGET}" "cd ${PI_DIR} && docker compose build && docker compose up -d"

echo ">> Status:"
ssh "${TARGET}" "cd ${PI_DIR} && docker compose ps && docker compose logs --tail=30"

echo ">> Done. Dashboard: http://${PI_HOST}:${HOST_PORT:-8000}"
