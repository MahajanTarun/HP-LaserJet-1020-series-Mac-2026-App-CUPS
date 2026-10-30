#!/usr/bin/env bash
# Host-side preflight for the guest/print Wi-Fi QR. This cannot verify router
# ACLs; run packaging/guest-network/verify-guest-access.sh from a real guest
# client after the router is configured.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

usage() {
  cat <<'USAGE'
Usage: ./scripts/guest-network-check.sh [--config PATH]

Checks that this host is configured to serve the guest QR:
- hotspot_ssid / hotspot_url / hotspot_security are set
- the app is not loopback-only
- the hotspot URL host is an address on this host and answers /healthz
- open mode is called out as requiring a captive portal
Then prints the router ACL checklist and the guest-side verification command.
USAGE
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

case "$PH_CONFIG" in /*) ;; *) PH_CONFIG="$PWD/$PH_CONFIG" ;; esac
ph_load_server
ph_require_python

HOTSPOT_INFO="$("$PH_PYTHON" - "$PH_CONFIG" <<'PY'
import sys
from print_host.config import load_config

c = load_config(sys.argv[1])
print("|".join((c.server.hotspot_ssid, c.server.hotspot_security, c.server.hotspot_url)))
PY
)"
IFS='|' read -r SSID SECURITY HOTSPOT_URL <<< "$HOTSPOT_INFO"

URL_HOST=""
if [[ -n "$HOTSPOT_URL" ]]; then
  URL_HOST="$("$PH_PYTHON" - "$HOTSPOT_URL" <<'PY'
import sys
from urllib.parse import urlparse
print(urlparse(sys.argv[1]).hostname or "")
PY
)"
fi

failures=0
warn() { printf 'WARN: %s\n' "$*" >&2; }
fail() { printf 'FAIL: %s\n' "$*" >&2; failures=$((failures + 1)); }
pass() { printf 'PASS: %s\n' "$*"; }

echo "PrintSpot dedicated guest-AP preflight (deferred feature)"
echo "  config:        $PH_CONFIG"
echo "  service bind:  $PH_BIND_HOST:$PH_PORT"
echo "  public URL:    $PH_PUBLIC_BASE_URL"
echo "  guest SSID:    ${SSID:-<not configured>}"
echo "  guest mode:    ${SECURITY:-<not configured>}"
echo "  guest URL:     ${HOTSPOT_URL:-<not configured>}"
echo

if [[ -z "$SSID" || -z "$HOTSPOT_URL" ]]; then
  fail "dedicated guest AP is not configured (expected until that stage); use ./scripts/wifi-share.sh for the venue Wi-Fi QR"
else
  pass "guest SSID and guest app URL are configured"
fi

case "$PH_BIND_HOST" in
  127.0.0.1|localhost|::1)
    fail "bind_host is loopback-only; a phone on the guest network cannot reach it"
    ;;
  *)
    pass "service is configured to bind beyond loopback ($PH_BIND_HOST)"
    ;;
esac

if [[ -n "$URL_HOST" ]]; then
  local_host=0
  if command -v ifconfig >/dev/null 2>&1; then
    if ifconfig 2>/dev/null | grep -q "inet $URL_HOST " || ifconfig 2>/dev/null | grep -q "inet6 $URL_HOST "; then
      local_host=1
    fi
  elif command -v ip >/dev/null 2>&1; then
    if ip -o addr show 2>/dev/null | grep -q " $URL_HOST/"; then
      local_host=1
    fi
  fi
  if [[ "$local_host" -eq 1 ]]; then
    pass "guest URL host $URL_HOST is assigned to this host"
  else
    warn "guest URL host $URL_HOST is not assigned to this host; it may be a router/NAT address. Confirm routing."
  fi
fi

if curl -fsS --max-time 3 "$HOTSPOT_URL/healthz" >/dev/null 2>&1; then
  pass "guest URL answers /healthz from this host"
else
  warn "guest URL does not answer /healthz from this host; check static address, bind, and firewall"
fi

if curl -fsS --max-time 3 "$HOTSPOT_URL/api/v1/public-info" >/dev/null 2>&1; then
  pass "public-info is reachable through the guest URL"
else
  warn "public-info is not reachable through the guest URL"
fi

if [[ "$SECURITY" == "open" ]]; then
  warn "open mode is passwordless; do not use it without a captive portal and guest isolation"
elif [[ "$SECURITY" == "wpa" ]]; then
  pass "WPA guest mode; the QR carries a separate guest password (not the venue LAN password)"
else
  fail "hotspot_security must be 'wpa' or 'open'"
fi

cat <<CHECKLIST

Router/controller checklist (cannot be verified from this host):
  1. Guest SSID is on a dedicated VLAN/guest network.
  2. Guest-to-guest/client isolation is enabled.
  3. Guest -> print-host TCP 8090 is allowed.
  4. Guest -> venue LAN, router admin, CUPS 631, and /operator is denied.
  5. DHCP/DNS are available to guests; optional WAN access is controlled.
  6. WPA password is separate from the venue LAN password, or open mode has a portal.
  7. Vouchers/PPSK (if used) have the intended expiry.

Then run from a real guest client:
  APP_URL='${HOTSPOT_URL}' \\
  OPERATOR_URL='${HOTSPOT_URL}/operator/api/session' \\
  OTHER_LAN_URL='http://<venue-gateway>' \\
  PRINTER_IP='${URL_HOST}' \\
  ./packaging/guest-network/verify-guest-access.sh
CHECKLIST

if [[ "$failures" -ne 0 ]]; then
  echo "$failures host-side guest-network check(s) failed." >&2
  exit 1
fi
echo "Host-side guest-network checks passed; router ACLs and a real guest client remain the external gate."
