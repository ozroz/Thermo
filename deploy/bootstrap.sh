#!/usr/bin/env bash
# One-time provisioning for a bare Raspberry Pi: install Docker Engine + the
# Compose plugin and add the user to the docker group.
#
# Usage: ./deploy/bootstrap.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${SCRIPT_DIR}/.env"

if [[ ! -f "${ENV_FILE}" ]]; then
  echo "ERROR: ${ENV_FILE} not found. Copy deploy/.env.example to deploy/.env and edit it." >&2
  exit 1
fi
# shellcheck disable=SC1090
source "${ENV_FILE}"

: "${PI_USER:?PI_USER must be set in deploy/.env}"
: "${PI_HOST:?PI_HOST must be set in deploy/.env}"

TARGET="${PI_USER}@${PI_HOST}"
echo ">> Bootstrapping Docker on ${TARGET} ..."

ssh "${TARGET}" 'bash -s' <<'REMOTE'
set -euo pipefail
if command -v docker >/dev/null 2>&1; then
  echo "Docker already installed: $(docker --version)"
else
  echo "Installing Docker Engine ..."
  curl -fsSL https://get.docker.com | sh
fi

if ! docker compose version >/dev/null 2>&1; then
  echo "Installing docker compose plugin ..."
  sudo apt-get update
  sudo apt-get install -y docker-compose-plugin
fi

if ! id -nG "$USER" | tr ' ' '\n' | grep -qx docker; then
  echo "Adding $USER to the docker group ..."
  sudo usermod -aG docker "$USER"
  echo "NOTE: log out and back in (or reboot) for the docker group to take effect."
fi

docker --version
docker compose version
REMOTE

echo ">> Bootstrap complete. If your user was just added to the docker group,"
echo ">> log out/in on the Pi (or reboot) before running ./deploy/deploy.sh"
