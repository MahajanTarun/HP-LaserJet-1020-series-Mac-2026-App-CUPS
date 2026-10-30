#!/usr/bin/env bash
# Run from a guest-network client, NOT from the printer host.
#
# Required:
#   APP_URL=http://10.42.0.10:8090
#   OPERATOR_URL=http://10.42.0.10:8090/operator/api/session
#   OTHER_LAN_URL=http://192.168.1.1
#   PRINTER_IP=10.42.0.10
set -u

APP_URL="${APP_URL:-}"
OPERATOR_URL="${OPERATOR_URL:-}"
OTHER_LAN_URL="${OTHER_LAN_URL:-}"
PRINTER_IP="${PRINTER_IP:-}"
failures=0

if [[ -z "${APP_URL}" || -z "${OPERATOR_URL}" || -z "${OTHER_LAN_URL}" || -z "${PRINTER_IP}" ]]; then
  echo "Set APP_URL, OPERATOR_URL, OTHER_LAN_URL, and PRINTER_IP." >&2
  exit 2
fi

pass() { echo "PASS: $*"; }
fail() { echo "FAIL: $*" >&2; failures=$((failures + 1)); }

# 1. Customer site must be reachable.
if curl -fsS --max-time 4 "${APP_URL}/healthz" >/dev/null 2>&1; then
  pass "customer health endpoint reachable"
else
  fail "customer health endpoint is NOT reachable from this guest client"
fi

# 2. Operator API must not be reachable with operator privileges. A 401/403 is
# acceptable; a connection timeout/reset is also acceptable. A 5xx is not.
code=$(curl -sS -o /dev/null --max-time 4 -w '%{http_code}' "${OPERATOR_URL}" 2>/dev/null || true)
case "${code}" in
  401|403|000) pass "operator API blocked (HTTP ${code:-network})" ;;
  *) fail "operator API returned HTTP ${code}; expected 401/403/network block" ;;
esac

# 3. Another LAN device must not be reachable.
if curl -fsS --max-time 3 "${OTHER_LAN_URL}" >/dev/null 2>&1; then
  fail "another LAN address is reachable from the guest network"
else
  pass "other LAN address blocked"
fi

# 4. CUPS/IPP must not be reachable.
if command -v nc >/dev/null 2>&1; then
  if nc -z -w 3 "${PRINTER_IP}" 631 >/dev/null 2>&1; then
    fail "CUPS port 631 is reachable from the guest network"
  else
    pass "CUPS port 631 blocked"
  fi
elif command -v timeout >/dev/null 2>&1; then
  if timeout 3 bash -c "cat < /dev/null > /dev/tcp/${PRINTER_IP}/631" 2>/dev/null; then
    fail "CUPS port 631 is reachable from the guest network"
  else
    pass "CUPS port 631 blocked"
  fi
else
  echo "INFO: install nc or timeout to test CUPS port 631."
fi

# 5. Gateway DNS should work; app-only means DNS must not be broken.
if command -v dig >/dev/null 2>&1; then
  if dig +short +time=2 +tries=1 @10.42.0.1 example.com >/dev/null 2>&1; then
    pass "guest DNS responds"
  else
    echo "INFO: DNS check did not get an answer; verify DHCP/DNS separately."
  fi
fi

if [[ "${failures}" -ne 0 ]]; then
  echo
  echo "${failures} guest-network check(s) failed." >&2
  exit 1
fi
echo
echo "All guest-network checks passed."
