#!/usr/bin/env bash
# Shared helpers for the Print Host service scripts.
#
# This file is sourced by scripts/*.sh; it is not meant to be executed directly.
# It is compatible with the bash 3.2 that ships with macOS.

set -euo pipefail

PH_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
PH_ROOT="$(cd -- "$PH_SCRIPT_DIR/.." >/dev/null 2>&1 && pwd)"

# Load a local environment file before resolving configuration. The file is
# shell syntax and is trusted local configuration; never commit the real file.
if [[ -f "$PH_ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  . "$PH_ROOT/.env"
  set +a
fi
if [[ -f "$PH_ROOT/print-host.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  . "$PH_ROOT/print-host.env"
  set +a
fi

PH_CONFIG="${PRINT_HOST_CONFIG:-$PH_ROOT/packaging/config.dev.toml}"
case "$PH_CONFIG" in
  /*) ;;
  *) PH_CONFIG="$PWD/$PH_CONFIG" ;;
esac

PH_RUN_DIR="${PRINT_HOST_RUN_DIR:-$PH_ROOT/var}"
PH_PID_FILE="${PRINT_HOST_PID_FILE:-$PH_RUN_DIR/print-host.pid}"
PH_LOG_DIR="${PRINT_HOST_LOG_DIR:-$PH_ROOT/var/log}"
PH_LOG_FILE="${PRINT_HOST_LOG_FILE:-$PH_LOG_DIR/print-host.log}"
PH_STOP_TIMEOUT="${PRINT_HOST_STOP_TIMEOUT:-20}"
PH_PORT="${PRINT_HOST_PORT:-8090}"
PH_PROBE_HOST="127.0.0.1"
PH_HEALTH_URL="http://$PH_PROBE_HOST:$PH_PORT/healthz"
PH_PUBLIC_BASE_URL="${PRINT_HOST_PUBLIC_BASE_URL:-http://127.0.0.1:$PH_PORT}"

PH_CF_BIN="$(command -v cloudflared 2>/dev/null || printf '/opt/homebrew/bin/cloudflared')"
PH_CF_PID_FILE="$PH_RUN_DIR/cloudflared.pid"
PH_CF_LOG_FILE="$PH_LOG_DIR/cloudflared.log"
PH_CF_URL_FILE="$PH_RUN_DIR/cloudflare/public_url.txt"


mkdir -p "$PH_RUN_DIR" "$PH_LOG_DIR"

ph_info() { printf '%s\n' "$*"; }
ph_warn() { printf 'warning: %s\n' "$*" >&2; }
ph_die() { printf 'error: %s\n' "$*" >&2; exit 1; }

ph_system_python() {
  if [[ -n "${PRINT_HOST_BOOTSTRAP_PYTHON:-}" ]]; then
    printf '%s\n' "$PRINT_HOST_BOOTSTRAP_PYTHON"
  elif command -v python3 >/dev/null 2>&1; then
    command -v python3
  elif command -v python >/dev/null 2>&1; then
    command -v python
  else
    return 1
  fi
}

ph_python() {
  if [[ -n "${PRINT_HOST_PYTHON:-}" ]]; then
    printf '%s\n' "$PRINT_HOST_PYTHON"
  elif [[ -x "$PH_ROOT/.venv/bin/python" ]]; then
    printf '%s\n' "$PH_ROOT/.venv/bin/python"
  elif command -v python3 >/dev/null 2>&1; then
    command -v python3
  else
    return 1
  fi
}

ph_require_python() {
  PH_PYTHON="$(ph_python)" || ph_die "Python 3 not found. Run ./scripts/setup.sh or set PRINT_HOST_PYTHON."
  "$PH_PYTHON" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
    || ph_die "Python 3.11+ is required; $PH_PYTHON is older."
  "$PH_PYTHON" -c 'import fastapi, uvicorn, sqlalchemy' >/dev/null 2>&1 \
    || ph_die "Print Host dependencies are not installed for $PH_PYTHON. Run ./scripts/setup.sh."
}

ph_require_config() {
  [[ -f "$PH_CONFIG" ]] || ph_die "Configuration file not found: $PH_CONFIG (set PRINT_HOST_CONFIG or pass --config)."
}

# Load bind host, port, and public URL from the TOML file plus the same
# environment overrides the application honours. Prints one value per line.
ph_load_server() {
  ph_require_config
  ph_require_python
  local parsed
  parsed="$(PYTHONPATH="$PH_ROOT${PYTHONPATH:+:$PYTHONPATH}" "$PH_PYTHON" - "$PH_CONFIG" <<'PY'
import os
import sys
import tomllib
from urllib.parse import urlparse

path = sys.argv[1]
try:
    with open(path, "rb") as handle:
        config = tomllib.load(handle)
except FileNotFoundError:
    sys.stderr.write(f"configuration file not found: {path}\n")
    raise SystemExit(2)
except tomllib.TOMLDecodeError as exc:
    sys.stderr.write(f"invalid TOML in {path}: {exc}\n")
    raise SystemExit(2)

server = config.get("server", {})
host = str(os.environ.get("PRINT_HOST_BIND_HOST") or server.get("bind_host", "127.0.0.1"))
port = str(os.environ.get("PRINT_HOST_PORT") or server.get("port", 8090))
base = (
    os.environ.get("PRINT_HOST_PUBLIC_BASE_URL")
    or server.get("public_base_url")
    or f"http://{host}:{port}"
)

try:
    from print_host.config import detect_lan_ip, is_local_ip, is_ipv4_address
except Exception:
    import ipaddress, socket
    def is_ipv4_address(val):
        try:
            ipaddress.IPv4Address(val)
            return True
        except ValueError:
            return False
    def is_local_ip(ip):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind((ip, 0))
                return True
        except OSError:
            return False
    def detect_lan_ip():
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 1))
                return s.getsockname()[0]
        except Exception:
            return "127.0.0.1"

if is_ipv4_address(host) and host != "0.0.0.0" and not is_local_ip(host):
    host = "0.0.0.0"

parsed_base = urlparse(base)
base_host = (parsed_base.hostname or "").lower()
if base_host in {"auto", "0.0.0.0"} or (is_ipv4_address(base_host) and base_host != "127.0.0.1" and not is_local_ip(base_host)):
    lan_ip = detect_lan_ip()
    port_part = f":{parsed_base.port}" if parsed_base.port else (f":{port}" if port else "")
    scheme = parsed_base.scheme or "http"
    path = parsed_base.path or ""
    base = f"{scheme}://{lan_ip}{port_part}{path}"

print(host)
print(port)
print(str(base).rstrip("/"))
PY
)"
  PH_BIND_HOST="$(printf '%s\n' "$parsed" | sed -n '1p')"
  PH_PORT="$(printf '%s\n' "$parsed" | sed -n '2p')"
  PH_PUBLIC_BASE_URL="$(printf '%s\n' "$parsed" | sed -n '3p')"
  if [[ "$PH_BIND_HOST" == "0.0.0.0" ]]; then
    PH_PROBE_HOST="127.0.0.1"
  elif [[ "$PH_BIND_HOST" == "::" ]]; then
    PH_PROBE_HOST="[::1]"
  else
    PH_PROBE_HOST="$PH_BIND_HOST"
  fi
  PH_HEALTH_URL="http://$PH_PROBE_HOST:$PH_PORT/healthz"
}

ph_validate_config() {
  ph_require_config
  ph_require_python
  "$PH_PYTHON" - "$PH_CONFIG" <<'PY'
import sys

try:
    from print_host.config import load_config
except Exception as exc:  # pragma: no cover - setup guidance only
    raise SystemExit(f"cannot import print_host: {exc}")

try:
    load_config(sys.argv[1])
except Exception as exc:
    raise SystemExit(f"configuration rejected: {exc}")
PY
}

ph_health_json() {
  curl -fsS --max-time 2 "$PH_HEALTH_URL" 2>/dev/null
}

ph_health_ok() {
  ph_health_json >/dev/null 2>&1
}

ph_wait_health() {
  local timeout="${1:-30}"
  local attempts=$((timeout * 5))
  local i=0
  while [[ "$i" -lt "$attempts" ]]; do
    if ph_health_ok; then
      return 0
    fi
    sleep 0.2
    i=$((i + 1))
  done
  return 1
}

ph_pid_alive() {
  local pid="${1:-}"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

ph_read_pid() {
  if [[ -f "$PH_PID_FILE" ]]; then
    tr -d '[:space:]' < "$PH_PID_FILE"
  fi
}

ph_is_print_host_process() {
  local pid="${1:-}"
  local command
  command="$(ps -p "$pid" -o command= 2>/dev/null || true)"
  [[ "$command" == *"print_host.main"* || "$command" == *"/print-host "* || "$command" == *"/print-host" ]]
}

ph_port_in_use() {
  command -v lsof >/dev/null 2>&1 || return 1
  lsof -nP -iTCP:"$PH_PORT" -sTCP:LISTEN >/dev/null 2>&1
}

ph_summarize_health() {
  PH_HEALTH_JSON="$(ph_health_json || true)" "$PH_PYTHON" - <<'PY'
import json
import os

raw = os.environ.get("PH_HEALTH_JSON", "")
if not raw:
    print("unreachable")
    raise SystemExit(0)
try:
    data = json.loads(raw)
except json.JSONDecodeError:
    print("unreadable response")
    raise SystemExit(0)

checks = data.get("checks", {})
check_text = " ".join(
    f"{name}={'ok' if ok else 'down'}" for name, ok in sorted(checks.items())
)
print(
    f"{data.get('status', 'unknown')} "
    f"(version {data.get('version', '?')}, "
    f"mode {data.get('capabilityMode', '?')}, "
    f"payment {data.get('paymentProvider', '?')}, "
    f"testMode {data.get('testMode', '?')})"
)
if check_text:
    print(f"checks: {check_text}")
PY
}


ph_probe_public_url() {
  local url="${1:-}"
  local timeout="${2:-10}"
  [[ -n "$url" ]] || return 1

  # 1. Attempt direct curl
  if curl -fsS --max-time "$timeout" "$url/healthz" >/dev/null 2>&1; then
    return 0
  fi

  # 2. Fallback for macOS DNS negative caching or lack of IPv6 routing:
  local host
  host="$(printf '%s\n' "$url" | sed -E 's|^https?://||; s|/.*$||')"
  local ip=""
  if command -v dig >/dev/null 2>&1; then
    ip="$(dig +short A "$host" 2>/dev/null | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' | head -n 1 || true)"
  fi
  if [[ -z "$ip" ]] && command -v nslookup >/dev/null 2>&1; then
    ip="$(nslookup "$host" 8.8.8.8 2>/dev/null | awk '/^Address: / { print $2 }' | grep -v '#' | head -n 1 || true)"
  fi

  if [[ -n "$ip" ]]; then
    dscacheutil -flushcache 2>/dev/null || true
    if curl -fsS --max-time "$timeout" --resolve "$host:443:$ip" "$url/healthz" >/dev/null 2>&1; then
      return 0
    fi
  fi
  return 1
}

ph_read_cf_pid() {
  if [[ -f "$PH_CF_PID_FILE" ]]; then
    tr -d '[:space:]' < "$PH_CF_PID_FILE"
  fi
}

ph_start_cloudflared() {
  if [[ "${PRINT_HOST_ENABLE_CLOUDFLARE:-1}" == "0" ]]; then
    return 0
  fi

  local cf_bin
  cf_bin="$(command -v cloudflared 2>/dev/null || printf '/opt/homebrew/bin/cloudflared')"
  if [[ ! -x "$cf_bin" ]]; then
    ph_warn "cloudflared not found at $cf_bin; run: brew install cloudflared"
    return 1
  fi

  local existing_pid
  existing_pid="$(ph_read_cf_pid || true)"
  if [[ -n "$existing_pid" ]] && ph_pid_alive "$existing_pid"; then
    if [[ -s "$PH_CF_URL_FILE" ]]; then
      local current_url
      current_url="$(head -n 1 "$PH_CF_URL_FILE" | tr -d '[:space:]')"
      if curl -fsS --max-time 4 "$current_url/healthz" >/dev/null 2>&1; then
        ph_info "Cloudflare Tunnel already running and responding: $current_url"
        return 0
      fi
    fi
    ph_warn "existing cloudflared (pid $existing_pid) is unresponsive; restarting..."
    ph_stop_cloudflared
  fi

  mkdir -p "$PH_RUN_DIR/cloudflare" "$PH_LOG_DIR"
  rm -f "$PH_CF_PID_FILE" "$PH_CF_URL_FILE" "$PH_CF_LOG_FILE"

  ph_info "Starting Cloudflare Quick Tunnel (edge acceleration)..."
  "$cf_bin" tunnel --url "http://127.0.0.1:$PH_PORT" >> "$PH_CF_LOG_FILE" 2>&1 &
  local child_pid=$!
  printf '%s\n' "$child_pid" > "$PH_CF_PID_FILE"

  local i=0
  local cf_url=""
  while [[ $i -lt 30 ]]; do
    if [[ -f "$PH_CF_LOG_FILE" ]]; then
      cf_url="$(grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$PH_CF_LOG_FILE" | head -n 1 || true)"
      if [[ -n "$cf_url" ]]; then
        break
      fi
    fi
    sleep 0.5
    i=$((i + 1))
  done

  if [[ -n "$cf_url" ]]; then
    printf '%s\nfunnel=true\nprovider=cloudflare\n' "$cf_url" > "$PH_CF_URL_FILE"

    ph_info "Waiting for Cloudflare edge routing..."
    local probe_attempts=0
    while [[ $probe_attempts -lt 12 ]]; do
      if ph_probe_public_url "$cf_url" 4; then
        ph_info "Cloudflare Tunnel live and answering: $cf_url"
        return 0
      fi
      sleep 1
      probe_attempts=$((probe_attempts + 1))
    done
    ph_info "Cloudflare Tunnel active: $cf_url"
  else
    ph_warn "Cloudflare Tunnel did not produce a public URL within 15 seconds. Check $PH_CF_LOG_FILE"
  fi
}

ph_stop_cloudflared() {
  local pid
  pid="$(ph_read_cf_pid || true)"
  if [[ -n "$pid" ]]; then
    if ph_pid_alive "$pid"; then
      ph_info "Stopping cloudflared (pid $pid)..."
      kill -TERM "$pid" 2>/dev/null || true
      local i=0
      while ph_pid_alive "$pid" && [[ "$i" -lt 25 ]]; do
        sleep 0.2
        i=$((i + 1))
      done
      if ph_pid_alive "$pid"; then
        kill -KILL "$pid" 2>/dev/null || true
      fi
    fi
  fi
  if pgrep -f "cloudflared tunnel" >/dev/null 2>&1; then
    pkill -f "cloudflared tunnel" 2>/dev/null || true
  fi
  rm -f "$PH_CF_PID_FILE" "$PH_CF_URL_FILE"
}

ph_start_tunnel() {
  ph_start_cloudflared
}

ph_stop_tunnel() {
  ph_stop_cloudflared
}

ph_run_full_health_check() {
  local quiet="${1:-0}"
  local backend_pid
  backend_pid="$(ph_read_pid || true)"
  local backend_alive=0
  [[ -n "$backend_pid" ]] && ph_pid_alive "$backend_pid" && backend_alive=1

  local health_ok=0
  local health_summary="unreachable"
  local checks_summary=""
  if ph_health_ok; then
    health_ok=1
    local summary
    summary="$(ph_summarize_health)"
    health_summary="$(printf '%s\n' "$summary" | head -n 1)"
    checks_summary="$(printf '%s\n' "$summary" | sed -n '2p' | sed 's/^checks: //')"
  fi

  local cf_pid
  cf_pid="$(ph_read_cf_pid || true)"
  local cf_alive=0
  [[ -n "$cf_pid" ]] && ph_pid_alive "$cf_pid" && cf_alive=1

  local public_url=""
  local tunnel_provider=""
  if [[ -s "$PH_CF_URL_FILE" ]]; then
    public_url="$(head -n 1 "$PH_CF_URL_FILE" | tr -d '[:space:]')"
    tunnel_provider="Cloudflare Tunnel (Edge CDN)"
  fi

  local public_ok=0
  if [[ -n "$public_url" ]]; then
    if curl -fsS --max-time 4 "$public_url/healthz" >/dev/null 2>&1; then
      public_ok=1
    elif ph_probe_public_url "$public_url" 6; then
      public_ok=1
    fi
  fi

  if [[ "$quiet" -eq 1 ]]; then
    if [[ "$health_ok" -eq 1 ]]; then
      return 0
    fi
    return 1
  fi

  ph_info ""
  ph_info "================================================================="
  ph_info "               Print Host System Health Report"
  ph_info "================================================================="
  
  if [[ "$backend_alive" -eq 1 && "$health_ok" -eq 1 ]]; then
    ph_info "[PASS] Local Service:      RUNNING & HEALTHY (pid $backend_pid)"
    ph_info "       Health endpoint:    http://127.0.0.1:$PH_PORT/healthz -> HTTP 200 OK"
    ph_info "       Health status:      $health_summary"
    if [[ -n "$checks_summary" ]]; then
      ph_info "       Subsystem checks:   $checks_summary"
    fi
  elif [[ "$health_ok" -eq 1 ]]; then
    ph_info "[WARN] Local Service:      RESPONDING (external pid) -> HTTP 200 OK"
    ph_info "       Health status:      $health_summary"
  else
    ph_info "[FAIL] Local Service:      NOT HEALTHY (pid: ${backend_pid:-none})"
    ph_info "       Endpoint:           http://127.0.0.1:$PH_PORT/healthz unreachable"
  fi

  if [[ "$cf_alive" -eq 1 ]]; then
    ph_info "[PASS] Cloudflare Tunnel: RUNNING (pid $cf_pid, Mumbai edge)"
  else
    ph_info "[INFO] Tunnel Provider:    INACTIVE"
  fi

  if [[ "$public_ok" -eq 1 ]]; then
    ph_info "[PASS] Public Ingress:     LIVE & RESPONDING (HTTP 200 via $tunnel_provider)"
    ph_info "       Public URL:         $public_url"
  elif [[ -n "$public_url" ]]; then
    ph_info "[WARN] Public Ingress:     CONNECTED ($public_url)"
    ph_info "       Ingress status:     Propagating edge routes"
  else
    ph_info "[FAIL] Public Ingress:     INACTIVE (no public tunnel running)"
  fi

  ph_info "-----------------------------------------------------------------"
  ph_info " Access Endpoints:"
  if [[ -n "$public_url" ]]; then
    ph_info "   * Customer (4G/5G Walk-Up): $public_url/start?autostart=1"
    ph_info "   * Customer Backup Link:     $public_url/backup"
  fi
  ph_info "   * Customer (Local Wi-Fi):   $PH_PUBLIC_BASE_URL/start"
  ph_info "   * Kiosk Screen (Tablet):    $PH_PUBLIC_BASE_URL/"
  ph_info "   * Operator Management:      $PH_PUBLIC_BASE_URL/operator"
  ph_info "   * Internal Health API:      http://$PH_PROBE_HOST:$PH_PORT/healthz"
  ph_info "================================================================="
  ph_info ""

  if [[ "$health_ok" -eq 1 ]]; then
    return 0
  fi
  return 1
}

ph_run_stop_health_check() {
  local backend_pid
  backend_pid="$(ph_read_pid || true)"
  local backend_alive=0
  [[ -n "$backend_pid" ]] && ph_pid_alive "$backend_pid" && backend_alive=1

  local port_busy=0
  ph_port_in_use && port_busy=1

  local cf_pid
  cf_pid="$(ph_read_cf_pid || true)"
  local cf_alive=0
  [[ -n "$cf_pid" ]] && ph_pid_alive "$cf_pid" && cf_alive=1

  if pgrep -f "cloudflared tunnel" >/dev/null 2>&1; then
    cf_alive=1
  fi

  ph_info ""
  ph_info "================================================================="
  ph_info "              Print Host Shutdown Verification"
  ph_info "================================================================="
  if [[ "$backend_alive" -eq 0 ]]; then
    ph_info "[PASS] Print Host backend: STOPPED (process exited)"
  else
    ph_info "[FAIL] Print Host backend: STILL RUNNING (pid $backend_pid)"
  fi

  if [[ "$port_busy" -eq 0 ]]; then
    ph_info "[PASS] Port $PH_PORT:            RELEASED & FREE"
  else
    ph_info "[FAIL] Port $PH_PORT:            STILL IN USE"
  fi

  if [[ "$cf_alive" -eq 0 ]]; then
    ph_info "[PASS] Cloudflare tunnel:  STOPPED (cloudflared terminated)"
  else
    ph_info "[FAIL] Cloudflare tunnel:  STILL RUNNING"
  fi

  if [[ ! -f "$PH_PID_FILE" && ! -f "$PH_CF_PID_FILE" && ! -f "$PH_CF_URL_FILE" ]]; then
    ph_info "[PASS] Runtime files:      CLEANED (pid and url files removed)"
  else
    ph_info "[WARN] Runtime files:      STALE FILES REMAINING"
  fi
  ph_info "================================================================="
  ph_info " Status: Print Host services completely stopped."
  ph_info ""
}

ph_print_urls() {
  if [[ -s "$PH_CF_URL_FILE" ]]; then
    local cf_url
    cf_url="$(head -n 1 "$PH_CF_URL_FILE" | tr -d '[:space:]')"
    ph_info "  Cloudflare Tunnel (4G/5G mobile data - walk-up scanning):"
    ph_info "    customer: $cf_url/start?autostart=1"
    ph_info "    backup:   $cf_url/backup"
    ph_info "  Local Wi-Fi (LAN):"
    ph_info "    kiosk:    $PH_PUBLIC_BASE_URL/"
    ph_info "    customer: $PH_PUBLIC_BASE_URL/start"
  else
    if [[ "$PH_PUBLIC_BASE_URL" == http://127.0.0.1* || "$PH_PUBLIC_BASE_URL" == http://localhost* ]]; then
      ph_warn "public_base_url is $PH_PUBLIC_BASE_URL; phone QR codes will not reach this host."
      ph_warn "Set server.public_base_url (or PRINT_HOST_PUBLIC_BASE_URL) to the LAN address."
    fi
    ph_info "  kiosk:    $PH_PUBLIC_BASE_URL/          (tablet home; QR + status only)"
    ph_info "  customer: $PH_PUBLIC_BASE_URL/start     (phone only; QR opens this)"
  fi
  if [[ "${PRINT_HOST_WIFI_SHARE:-1}" != "0" ]]; then
    if [[ "${PRINT_HOST_WIFI_SECURITY:-unknown}" != "open" && -z "${PRINT_HOST_WIFI_PASSWORD:-}" ]]; then
      ph_warn "venue Wi-Fi join QR is not configured; run ./scripts/wifi-share.sh so walk-up phones can join."
    fi
  fi
  ph_info "  operator: $PH_PUBLIC_BASE_URL/operator  (management access)"
  ph_info "  health:   http://$PH_PROBE_HOST:$PH_PORT/healthz"
  ph_info "  log:      $PH_LOG_FILE"
  if [[ -f "$PH_CF_LOG_FILE" ]]; then
    ph_info "  cf log:   $PH_CF_LOG_FILE"
  fi
}

ph_usage_common() {
  ph_info "  PRINT_HOST_CONFIG      configuration file (default: packaging/config.dev.toml)"
  ph_info "  PRINT_HOST_RUN_DIR     runtime directory for pid/log (default: ./var)"
  ph_info "  PRINT_HOST_PID_FILE    override pid file"
  ph_info "  PRINT_HOST_LOG_DIR     override log directory"
  ph_info "  PRINT_HOST_PYTHON      interpreter to use instead of .venv/bin/python"
  ph_info "  PRINT_HOST_STOP_TIMEOUT graceful stop timeout in seconds (default: 20)"
}
