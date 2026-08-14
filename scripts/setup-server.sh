#!/usr/bin/env sh
set -eu

ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
ENV_PATH="$ROOT_DIR/.env"
if [ -e "$ENV_PATH" ]; then
  echo ".env already exists; refusing to overwrite it." >&2
  exit 1
fi
printf "Viewer password (10+ characters): "
stty -echo
IFS= read -r VIEWER_PASSWORD
stty echo
printf "\n"
if [ "${#VIEWER_PASSWORD}" -lt 10 ]; then
  echo "Password must be at least 10 characters." >&2
  exit 1
fi
PASSWORD_B64=$(printf %s "$VIEWER_PASSWORD" | base64 | tr -d '\r\n')
AGENT_KEY=$(openssl rand -base64 36 | tr '+/' '-_' | tr -d '=\r\n')
SESSION_SECRET=$(openssl rand -base64 48 | tr '+/' '-_' | tr -d '=\r\n')
umask 077
{
  echo "PCSCOPE_VIEWER_PASSWORD_B64=$PASSWORD_B64"
  echo "PCSCOPE_AGENT_KEY=$AGENT_KEY"
  echo "PCSCOPE_SESSION_SECRET=$SESSION_SECRET"
  echo "PCSCOPE_COOKIE_SECURE=false"
  echo "PCSCOPE_RETENTION_DAYS=14"
} > "$ENV_PATH"
echo "Server configuration created. AgentKey:"
echo "$AGENT_KEY"
