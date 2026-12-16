#!/usr/bin/env bash
# Start Print Host in the background (default) or the foreground.
#
#   ./scripts/start.sh
#   ./scripts/start.sh --foreground
#   ./scripts/start.sh --config /etc/print-host/config.toml
#   ./scripts/start.sh --config packaging/config.hardware-test.toml --no-wait
#
# The script validates the configuration, refuses to start a second instance,
# waits for /healthz, and prints the customer, display, and operator URLs.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

usage() {
  cat <<'EOF'
Usage: ./scripts/start.sh [options]

Options:
  --config PATH        Configuration file (default: PRINT_HOST_CONFIG or
                       packaging/config.dev.toml)
  --foreground, -f     Run attached to this terminal instead of background
  --no-wait            Do not wait for /healthz after background start
  --host HOST          Override the bind address for this process
  --port PORT          Override the port for this process
  --log-level LEVEL    Log level (default: INFO)
  -h, --help           Show this help

Environment:
  PRINT_HOST_CONFIG, PRINT_HOST_RUN_DIR, PRINT_HOST_LOG_DIR, PRINT_HOST_PID_FILE,
  PRINT_HOST_PYTHON, PRINT_HOST_HOTSPOT_PASSWORD (or a local .env file).
EOF
}

FOREGROUND=0
WAIT=1
HOST_OVERRIDE=""
PORT_OVERRIDE=""
LOG_LEVEL="INFO"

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
    --foreground|--fg|-f)
      FOREGROUND=1
      shift
      ;;
    --no-wait)
      WAIT=0
      shift
      ;;
    --host)
      [[ $# -ge 2 ]] || ph_die "--host needs an address"
      HOST_OVERRIDE="$2"
      shift 2
      ;;
    --port)
      [[ $# -ge 2 ]] || ph_die "--port needs a number"
      PORT_OVERRIDE="$2"
      shift 2
      ;;
    --log-level)
      [[ $# -ge 2 ]] || ph_die "--log-level needs a level"
      LOG_LEVEL="$2"
      shift 2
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

ph_load_server
if [[ -n "$HOST_OVERRIDE" ]]; then
  PH_BIND_HOST="$HOST_OVERRIDE"
fi
if [[ -n "$PORT_OVERRIDE" ]]; then
  PH_PORT="$PORT_OVERRIDE"
fi
if [[ "$PH_BIND_HOST" == "0.0.0.0" ]]; then
  PH_PROBE_HOST="127.0.0.1"
elif [[ "$PH_BIND_HOST" == "::" ]]; then
  PH_PROBE_HOST="[::1]"
else
  PH_PROBE_HOST="$PH_BIND_HOST"
fi
PH_HEALTH_URL="http://$PH_PROBE_HOST:$PH_PORT/healthz"

# Check for an existing instance.
existing_pid="$(ph_read_pid || true)"
if [[ -n "$existing_pid" ]] && ph_pid_alive "$existing_pid"; then
  if ph_health_ok; then
    ph_info "Print Host is already running with pid $existing_pid."
    ph_start_tunnel
    ph_run_full_health_check
    exit 0
  else
    ph_die "Print Host is running with pid $existing_pid but is unresponsive (try ./scripts/restart.sh)."
  fi
fi
if [[ -f "$PH_PID_FILE" ]]; then
  ph_warn "removing stale pid file $PH_PID_FILE"
  rm -f "$PH_PID_FILE"
fi
if ph_port_in_use; then
  if ph_health_ok; then
    ph_info "Print Host is already answering on $PH_HEALTH_URL."
    ph_start_tunnel
    ph_run_full_health_check
    exit 0
  fi
  ph_die "port $PH_PORT is already in use by an unrecognized process; stop it or specify another --port."
fi

if ! ph_validate_config; then
  ph_warn "configuration: $PH_CONFIG"
  ph_warn "If this is a new checkout, run ./scripts/setup.sh to create the local environment and validate configuration."
  exit 2
fi

if [[ -z "${PRINT_HOST_HOTSPOT_PASSWORD:-}" ]] && grep -Eq '^[[:space:]]*hotspot_ssid[[:space:]]*=[[:space:]]*"[^"]+"' "$PH_CONFIG"; then
  ph_warn "hotspot_ssid is configured but PRINT_HOST_HOTSPOT_PASSWORD is empty; startup will fail."
fi

CMD=("$PH_PYTHON" -m print_host.main --config "$PH_CONFIG" --log-level "$LOG_LEVEL")
if [[ -n "$HOST_OVERRIDE" ]]; then
  CMD+=(--host "$HOST_OVERRIDE")
fi
if [[ -n "$PORT_OVERRIDE" ]]; then
  CMD+=(--port "$PORT_OVERRIDE")
fi
if [[ -n "$HOST_OVERRIDE$PORT_OVERRIDE" ]]; then
  ph_warn "public_base_url remains $PH_PUBLIC_BASE_URL; QR codes and printed URLs use the config value, not this temporary override."
fi

if [[ "$FOREGROUND" -eq 1 ]]; then
  ph_info "Starting Print Host in the foreground (Ctrl-C stops it)."
  ph_info "  config: $PH_CONFIG"
  ph_start_tunnel
  ph_print_urls
  cd "$PH_ROOT"
  "${CMD[@]}" &
  child_pid=$!
  printf '%s\n' "$child_pid" > "$PH_PID_FILE"
  forward_term() {
    ph_stop_tunnel
    kill -TERM "$child_pid" 2>/dev/null || true
  }
  trap forward_term INT TERM
  wait "$child_pid"
  status=$?
  if kill -0 "$child_pid" 2>/dev/null; then
    wait "$child_pid" || status=$?
  fi
  ph_stop_tunnel
  rm -f "$PH_PID_FILE"
  exit "$status"
fi

{
  printf '\n=== %s start ===\n' "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
  printf 'config: %s\n' "$PH_CONFIG"
} >> "$PH_LOG_FILE"

(
  cd "$PH_ROOT"
  exec "${CMD[@]}"
) >> "$PH_LOG_FILE" 2>&1 &
child_pid=$!
printf '%s\n' "$child_pid" > "$PH_PID_FILE"

if [[ "$WAIT" -eq 1 ]]; then
  if ! ph_wait_health 30; then
    ph_warn "service did not become healthy within 30 seconds."
    if ! ph_pid_alive "$child_pid"; then
      ph_warn "process exited; last log lines:"
      tail -n 30 "$PH_LOG_FILE" >&2 || true
      rm -f "$PH_PID_FILE"
      exit 1
    fi
    ph_warn "process $child_pid is still running; check the log: $PH_LOG_FILE"
    tail -n 20 "$PH_LOG_FILE" >&2 || true
    exit 1
  fi
fi

ph_start_tunnel

ph_run_full_health_check
ph_info "Stop with ./scripts/stop.sh; restart with ./scripts/restart.sh."
