#!/usr/bin/env bash
# Stop Print Host started by scripts/start.sh.
#
#   ./scripts/stop.sh
#   ./scripts/stop.sh --force        # SIGKILL after the graceful timeout
#
# The script refuses to signal a process that does not look like Print Host, so
# a recycled pid cannot take down an unrelated program.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

usage() {
  cat <<'EOF'
Usage: ./scripts/stop.sh [--force] [--quiet]

Options:
  --force    Send SIGKILL if SIGTERM does not stop the process in time
  --quiet    Print nothing on success
  -h, --help Show this help
EOF
}

FORCE=0
QUIET=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --force)
      FORCE=1
      shift
      ;;
    --quiet)
      QUIET=1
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

info() {
  if [[ "$QUIET" -eq 0 ]]; then
    ph_info "$@"
  fi
}

pid="$(ph_read_pid || true)"
if [[ -z "$pid" ]]; then
  rm -f "$PH_PID_FILE"
  if ph_load_server 2>/dev/null && ph_health_ok; then
    ph_warn "a Print Host service is responding at $PH_HEALTH_URL but was not started by these scripts."
    if [[ "$FORCE" -eq 1 ]]; then
      pkill -f "print_host.main" 2>/dev/null || true
    else
      ph_warn "Stop it through systemd/launchd, or rerun with --force to terminate it."
      exit 1
    fi
  fi
  ph_stop_tunnel
  info "Print Host is not running (no pid file at $PH_PID_FILE)."
  if [[ "$QUIET" -eq 0 ]]; then
    ph_run_stop_health_check
  fi
  exit 0
fi

if ! ph_pid_alive "$pid"; then
  rm -f "$PH_PID_FILE"
  ph_stop_tunnel
  info "Print Host is not running (removed stale pid file for pid $pid)."
  if [[ "$QUIET" -eq 0 ]]; then
    ph_run_stop_health_check
  fi
  exit 0
fi

if ! ph_is_print_host_process "$pid"; then
  ph_die "refusing to signal pid $pid: it does not look like Print Host. Remove $PH_PID_FILE if it is stale."
fi

info "Stopping Print Host (pid $pid)..."
kill -TERM "$pid" 2>/dev/null || true

attempts=$((PH_STOP_TIMEOUT * 5))
i=0
while ph_pid_alive "$pid" && [[ "$i" -lt "$attempts" ]]; do
  sleep 0.2
  i=$((i + 1))
done

if ph_pid_alive "$pid"; then
  if [[ "$FORCE" -eq 1 ]]; then
    ph_warn "graceful shutdown timed out after ${PH_STOP_TIMEOUT}s; sending SIGKILL."
    kill -KILL "$pid" 2>/dev/null || true
    sleep 0.5
  else
    ph_die "pid $pid is still running after ${PH_STOP_TIMEOUT}s; rerun with --force to SIGKILL."
  fi
fi

if ph_pid_alive "$pid"; then
  ph_die "pid $pid did not exit even after SIGKILL."
fi

rm -f "$PH_PID_FILE"
ph_stop_tunnel

# Terminate any stray print_host.main processes if present
if pgrep -f "print_host.main" >/dev/null 2>&1; then
  pkill -f "print_host.main" 2>/dev/null || true
fi

if [[ "$QUIET" -eq 0 ]]; then
  ph_run_stop_health_check
fi
