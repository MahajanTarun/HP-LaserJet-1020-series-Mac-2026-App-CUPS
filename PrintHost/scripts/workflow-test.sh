#!/usr/bin/env bash
# End-to-end PrintSpot workflow test against a running (or local) service.
#
#   ./scripts/workflow-test.sh
#   ./scripts/workflow-test.sh http://<printer-host-lan-ip>:8090
#   BASE_URL=http://printer-host:8090 ./scripts/workflow-test.sh
#
# It verifies kiosk/phone separation, upload, settings, quote, mock payment,
# release to the mock CUPS gateway, completion, and token-free screen output.
# It refuses to run against a non-mock payment provider.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

ph_load_server
BASE_URL="${1:-${BASE_URL:-$PH_PUBLIC_BASE_URL}}"
BASE_URL="${BASE_URL%/}"
STARTED=0

stop_if_started() {
  if [[ "$STARTED" -eq 1 ]]; then
    "$SCRIPT_DIR/stop.sh" --quiet || true
  fi
}
trap stop_if_started EXIT INT TERM

if ! curl -fsS --max-time 3 "$BASE_URL/healthz" >/dev/null 2>&1; then
  case "$BASE_URL" in
    http://127.0.0.1:*|http://localhost:*|"$PH_PUBLIC_BASE_URL")
      ph_info "Print Host is not running; starting it for the workflow test..."
      "$SCRIPT_DIR/start.sh" --no-wait
      STARTED=1
      if ! ph_wait_health 30; then
        ph_die "Print Host did not become healthy at $BASE_URL (log: $PH_LOG_FILE)."
      fi
      ;;
    *)
      ph_die "Print Host is not reachable at $BASE_URL."
      ;;
  esac
fi

ph_require_python
PRINTSPOT_BASE_URL="$BASE_URL" "$PH_PYTHON" "$SCRIPT_DIR/workflow_test.py"
