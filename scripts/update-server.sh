#!/usr/bin/env sh
set -eu
ROOT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$ROOT_DIR"
test -f .env || { echo ".env is missing." >&2; exit 1; }
git pull --ff-only
docker compose up -d --build
echo "PCScope Server updated; configuration and database were preserved."

