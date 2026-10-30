#!/usr/bin/env bash
# Configure the venue Wi-Fi join QR shown on the kiosk.
#
# The kiosk displays only a QR. The SSID and password are encoded inside it,
# exactly like Android's "Share Wi-Fi" sheet, and are never printed on screen
# or returned by the API as text.
#
#   ./scripts/wifi-share.sh                       # detect the SSID, prompt for the password
#   ./scripts/wifi-share.sh --ssid Cafe-Guest
#   ./scripts/wifi-share.sh --open                # passwordless venue network
#   ./scripts/wifi-share.sh --password-stdin      # read the password from stdin
#   ./scripts/wifi-share.sh --disable             # hide the join QR
#   ./scripts/wifi-share.sh --restart             # apply and restart the service
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

SSID=""
OPEN=0
PASSWORD_STDIN=0
DISABLE=0
RESTART=0
CHECK=0

usage() {
  cat <<'EOF'
Usage: ./scripts/wifi-share.sh [options]

Options:
  --ssid NAME        Venue Wi-Fi name (default: the network this host is on)
  --open             Passwordless venue network (no password prompt)
  --password-stdin   Read the WPA password from stdin instead of prompting
  --disable          Set PRINT_HOST_WIFI_SHARE=0 and hide the join QR
  --restart          Restart the service after saving
  --check            Verify the running service publishes a join QR only
  -h, --help         Show this help

The password is written to .env with mode 0600. It is encoded in the QR and is
never displayed by the kiosk, returned as text by the API, or written to logs.
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --ssid)
      [[ $# -ge 2 ]] || ph_die "--ssid needs a value"
      SSID="$2"
      shift 2
      ;;
    --open)
      OPEN=1
      shift
      ;;
    --password-stdin)
      PASSWORD_STDIN=1
      shift
      ;;
    --disable)
      DISABLE=1
      shift
      ;;
    --restart)
      RESTART=1
      shift
      ;;
    --check)
      CHECK=1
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

ph_load_server

if [[ "$CHECK" -eq 1 ]]; then
  SSID="${PRINT_HOST_WIFI_SSID:-}"
  PASSWORD="${PRINT_HOST_WIFI_PASSWORD:-}"
  SSID="$SSID" PASSWORD="$PASSWORD" "$PH_PYTHON" - "$PH_PUBLIC_BASE_URL" <<'PY'
import json
import os
import sys
import urllib.request

base = sys.argv[1].rstrip("/")
ssid = os.environ.get("SSID", "")
password = os.environ.get("PASSWORD", "")
try:
    with urllib.request.urlopen(base + "/api/v1/public-info", timeout=5) as response:
        body = response.read().decode("utf-8")
except Exception as exc:
    raise SystemExit(f"FAIL: cannot reach {base}: {exc}")
venue = json.loads(body).get("venueWifi")
if not venue or not venue.get("joinQrImageDataUrl"):
    raise SystemExit("FAIL: no venue Wi-Fi join QR is published (set it with ./scripts/wifi-share.sh --restart).")
if ssid and ssid in body:
    raise SystemExit("FAIL: the SSID is returned as text.")
if password and password in body:
    raise SystemExit("FAIL: the Wi-Fi password is returned as text.")
print("PASS: venue Wi-Fi join QR published; no SSID or password returned as text.")
PY
  exit $?
fi

if [[ "$DISABLE" -eq 1 ]]; then
  "$PH_PYTHON" - "$PH_ROOT/.env" <<'PY'
import pathlib
import shlex
import sys

path = pathlib.Path(sys.argv[1])
lines = path.read_text().splitlines() if path.exists() else []
keys = {"PRINT_HOST_WIFI_SHARE"}
kept = [
    line for line in lines
    if not any(line.strip().startswith(key + "=") for key in keys)
]
kept.append("PRINT_HOST_WIFI_SHARE=0")
path.write_text("\n".join(kept).rstrip() + "\n", encoding="utf-8")
path.chmod(0o600)
PY
  ph_info "Venue Wi-Fi QR disabled in $PH_ROOT/.env."
  if [[ "$RESTART" -eq 1 ]]; then "$SCRIPT_DIR/restart.sh"; fi
  exit 0
fi

if [[ -z "$SSID" ]]; then
  SSID="$("$PH_PYTHON" - <<'PY'
from print_host.config import detect_wifi_ssid
print(detect_wifi_ssid())
PY
)"
fi
if [[ -z "$SSID" ]]; then
  ph_die "No Wi-Fi network detected. Pass --ssid \"Your Network\"."
fi
if [[ "${#SSID}" -gt 32 ]]; then
  ph_die "The SSID must be at most 32 characters."
fi

PASSWORD=""
if [[ "$OPEN" -eq 0 ]]; then
  if [[ "$PASSWORD_STDIN" -eq 1 ]]; then
    IFS= read -r PASSWORD || true
  else
    printf 'Password for "%s" (hidden): ' "$SSID" >&2
    IFS= read -r -s PASSWORD || true
    printf '\n' >&2
  fi
  if [[ "${#PASSWORD}" -lt 8 || "${#PASSWORD}" -gt 63 ]]; then
    ph_die "A WPA password must be 8-63 characters. Use --open for a public network."
  fi
  if [[ "$PASSWORD" == *$'\n'* ]]; then
    ph_die "The password must be a single line."
  fi
fi

WIFI_PASSWORD="$PASSWORD" "$PH_PYTHON" - "$PH_ROOT/.env" "$SSID" "$([[ "$OPEN" -eq 1 ]] && echo open || echo wpa)" <<'PY'
import os
import pathlib
import shlex
import sys

path = pathlib.Path(sys.argv[1])
ssid, security = sys.argv[2], sys.argv[3]
password = os.environ.get("WIFI_PASSWORD", "")
values = {
    "PRINT_HOST_WIFI_SSID": ssid,
    "PRINT_HOST_WIFI_SECURITY": security,
    "PRINT_HOST_WIFI_SHARE": "1",
}
if security == "wpa":
    values["PRINT_HOST_WIFI_PASSWORD"] = password

lines = path.read_text().splitlines() if path.exists() else []
keys = set(values) | {"PRINT_HOST_WIFI_PASSWORD"}
kept = [
    line for line in lines
    if not any(line.strip().startswith(key + "=") for key in keys)
]
for key, value in values.items():
    kept.append(f"{key}={shlex.quote(value)}")
path.write_text("\n".join(kept).rstrip() + "\n", encoding="utf-8")
path.chmod(0o600)
PY

ph_info "Saved the venue Wi-Fi join QR settings to $PH_ROOT/.env (mode 0600)."
ph_info "The kiosk will show only the QR; the SSID and password are not rendered."

if [[ "$RESTART" -eq 1 ]]; then
  "$SCRIPT_DIR/restart.sh"
  SSID="$SSID" PASSWORD="$PASSWORD" "$PH_PYTHON" - "$PH_PUBLIC_BASE_URL" <<'PY'
import json
import os
import sys
import urllib.request

base = sys.argv[1].rstrip("/")
ssid = os.environ.get("SSID", "")
password = os.environ.get("PASSWORD", "")
with urllib.request.urlopen(base + "/api/v1/public-info", timeout=5) as response:
    body = response.read().decode("utf-8")
venue = json.loads(body).get("venueWifi")
if not venue or not venue.get("joinQrImageDataUrl"):
    raise SystemExit("FAIL: the service did not publish a venue Wi-Fi join QR.")
if ssid and ssid in body:
    raise SystemExit("FAIL: the SSID was returned as text.")
if password and password in body:
    raise SystemExit("FAIL: the Wi-Fi password was returned as text.")
print("PASS: venue Wi-Fi join QR published; no SSID or password returned as text.")
PY
else
  ph_info "Restart to apply: ./scripts/restart.sh"
  ph_info "Verify:          ./scripts/wifi-share.sh --check"
fi
