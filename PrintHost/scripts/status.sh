#!/usr/bin/env bash
# Show whether Print Host is running and what the service reports.
#
# Exit codes: 0 = running and healthy, 3 = running but unhealthy,
#             1 = not running.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

usage() {
  cat <<'EOF'
Usage: ./scripts/status.sh [--config PATH]

Shows the pid, health summary, URLs, and log path. Exit codes: 0 healthy,
3 running but unhealthy, 1 not running.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --config)
      [[ $# -ge 2 ]] || ph_die "--config needs a path"
      PH_CONFIG="$2"
      shift 2
      ;;
    --config=*)
      PH_CONFIG="${1#*=}"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      ph_die "unknown option: $1 (try --help)"
      ;;
  esac
done

case "$PH_CONFIG" in
  /*) ;;
  *) PH_CONFIG="$PWD/$PH_CONFIG" ;;
esac

pid="$(ph_read_pid || true)"
alive=0
if [[ -n "$pid" ]] && ph_pid_alive "$pid"; then
  alive=1
fi

config_ok=0
health_ok=0
if ph_load_server 2>/dev/null; then
  config_ok=1
  if ph_health_ok; then
    health_ok=1
  fi
fi

ph_info "Print Host status"
ph_info "  config:   $PH_CONFIG"
if [[ "$alive" -eq 1 ]]; then
  ph_info "  process:  running (pid $pid)"
elif [[ "$health_ok" -eq 1 ]]; then
  ph_info "  process:  responding without a script pid (systemd/launchd/manual start)"
elif [[ -f "$PH_PID_FILE" ]]; then
  ph_info "  process:  not running (stale pid file: $PH_PID_FILE)"
else
  ph_info "  process:  not running"
fi

if [[ "$health_ok" -eq 1 ]]; then
  summary="$(ph_summarize_health)"
  ph_info "  health:   $(printf '%s\n' "$summary" | head -n 1)"
  checks="$(printf '%s\n' "$summary" | sed -n '2p' | sed 's/^checks: //')"
  if [[ -n "$checks" ]]; then
    ph_info "  checks:   $checks"
  fi
  ph_print_urls
  exit 0
fi

if [[ "$config_ok" -eq 1 ]]; then
  ph_info "  health:   unreachable at $PH_HEALTH_URL"
else
  ph_info "  health:   not checked (configuration could not be loaded)"
fi
ph_info "  log:      $PH_LOG_FILE"
if [[ "$alive" -eq 1 ]]; then
  exit 3
fi
exit 1
