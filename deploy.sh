#!/bin/sh
set -eu

export DATABASE_PATH="${DATABASE_PATH:-${RAILWAY_VOLUME_MOUNT_PATH:-/data}/campusfest.sqlite3}"
export COOKIE_SECURE="${COOKIE_SECURE:-1}"
export GEMINI_MODEL="${GEMINI_MODEL:-gemini-3.1-flash-lite}"

python -m campusfest seed
exec python -m uvicorn campusfest.app:create_app --factory --host "${HOST:-0.0.0.0}" --port "${PORT:-8080}" --proxy-headers --forwarded-allow-ips="*"
