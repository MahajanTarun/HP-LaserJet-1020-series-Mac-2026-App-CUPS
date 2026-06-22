#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$APP_DIR"

export HP1020_WEB_HOST="${HP1020_WEB_HOST:-127.0.0.1}"
export HP1020_WEB_PORT="${HP1020_WEB_PORT:-8090}"

exec python3 app.py
