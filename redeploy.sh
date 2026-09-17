#!/bin/sh
# NAS deployment: pull main, rebuild images, and replace the Compose services.
set -eu

if [ "$(id -u)" -eq 0 ]; then
  echo "Run this script as the DSM administrator account, not root."
  exit 1
fi

APP_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
COMPOSE_DIR="$APP_ROOT/deploy/nas"
ENV_FILE="$COMPOSE_DIR/.env"
RUNTIME_DIR="$APP_ROOT/runtime"
DOCKER="sudo docker"

cd "$APP_ROOT"

if [ ! -d "$HOME/.ssh" ]; then
  echo "Missing $HOME/.ssh. Configure the NAS Git SSH key first."
  exit 1
fi

$DOCKER run --rm --network host \
  -v "$HOME/.ssh:/root/.ssh:ro" \
  -v "$APP_ROOT:/repo" -w /repo \
  -e GIT_SSH_COMMAND="ssh -o StrictHostKeyChecking=yes" \
  alpine/git -c safe.directory=/repo pull --ff-only

if [ ! -f "$ENV_FILE" ]; then
  cp "$COMPOSE_DIR/env.example" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  echo "Created $ENV_FILE. Replace its placeholder secrets, then run this script again."
  exit 1
fi

if grep -q "replace_with_" "$ENV_FILE"; then
  echo "Replace every replace_with_ value in $ENV_FILE before deployment."
  exit 1
fi

mkdir -p \
  "$RUNTIME_DIR/postgres" \
  "$RUNTIME_DIR/documents" \
  "$RUNTIME_DIR/ssh" \
  "$RUNTIME_DIR/backups"

if [ ! -s "$RUNTIME_DIR/ssh/id_ed25519" ] || [ ! -s "$RUNTIME_DIR/ssh/known_hosts" ]; then
  echo "Missing runtime/ssh/id_ed25519 or runtime/ssh/known_hosts. Configure the DGX SSH key first."
  exit 1
fi

$DOCKER compose \
  --env-file "$ENV_FILE" \
  -f "$COMPOSE_DIR/compose.yaml" \
  -f "$COMPOSE_DIR/compose.build.yaml" \
  build --pull

$DOCKER compose \
  --env-file "$ENV_FILE" \
  -f "$COMPOSE_DIR/compose.yaml" \
  -f "$COMPOSE_DIR/compose.build.yaml" \
  up -d --remove-orphans

$DOCKER compose \
  --env-file "$ENV_FILE" \
  -f "$COMPOSE_DIR/compose.yaml" \
  -f "$COMPOSE_DIR/compose.build.yaml" \
  ps

echo "Deployment complete. Open http://NAS_IP:8080"
