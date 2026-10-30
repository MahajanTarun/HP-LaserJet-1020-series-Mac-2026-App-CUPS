#!/usr/bin/env bash
# Restart Print Host: graceful stop, then start with the given start options.
#
#   ./scripts/restart.sh
#   ./scripts/restart.sh --config /etc/print-host/config.toml
#   ./scripts/restart.sh --force
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

usage() {
  cat <<'EOF'
Usage: ./scripts/restart.sh [--force] [start options]

--force is passed to stop.sh; all other options are passed to start.sh.
Run ./scripts/start.sh --help for start options.
EOF
}

FORCE=0
START_ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --force)
      FORCE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      START_ARGS+=("$1")
      shift
      ;;
  esac
done

STOP_ARGS=(--quiet)
if [[ "$FORCE" -eq 1 ]]; then
  STOP_ARGS+=(--force)
fi

ph_info "Stopping existing Print Host services..."
"$SCRIPT_DIR/stop.sh" "${STOP_ARGS[@]}"
ph_info "Starting fresh Print Host instance with health verification..."
if [[ "${#START_ARGS[@]}" -gt 0 ]]; then
  "$SCRIPT_DIR/start.sh" "${START_ARGS[@]}"
else
  "$SCRIPT_DIR/start.sh"
fi
