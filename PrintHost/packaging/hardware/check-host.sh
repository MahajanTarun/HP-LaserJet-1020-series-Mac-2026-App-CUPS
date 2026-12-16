#!/usr/bin/env bash
# Hardware/CUPS preflight for a Print Host appliance.
#
# Usage:
#   ./check-host.sh [QUEUE]
#   ./check-host.sh HP_LaserJet_1020 --test-file /path/to/test.pdf
#
# This is an acceptance tool. It does not create a customer session and it does
# not bypass any payment logic in the service; the optional lp test is an
# explicit operator action.
set -euo pipefail

QUEUE="${1:-HP_LaserJet_1020}"
shift || true
TEST_FILE=""
if [[ "${1:-}" == "--test-file" ]]; then
  TEST_FILE="${2:-}"
  shift 2 || true
fi

need() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "MISSING: $1" >&2
    exit 2
  fi
}
for cmd in lpstat lp lpoptions; do need "${cmd}"; done

echo "== CUPS scheduler =="
lpstat -r
echo
echo "== Queue: ${QUEUE} =="
lpstat -p "${QUEUE}" -l || true
lpstat -a "${QUEUE}" || true
lpstat -v "${QUEUE}" || true
echo
echo "== Options (first 60 lines) =="
lpoptions -p "${QUEUE}" -l 2>/dev/null | head -60 || true
echo
echo "== Device URI =="
lpstat -v "${QUEUE}" | grep -F "device for ${QUEUE}" || true

if [[ -n "${TEST_FILE}" ]]; then
  if [[ ! -f "${TEST_FILE}" ]]; then
    echo "TEST FILE NOT FOUND: ${TEST_FILE}" >&2
    exit 2
  fi
  echo
  echo "== Explicit operator test print (bypasses customer flow) =="
  lp -d "${QUEUE}" -o media=A4 -o print-color-mode=monochrome "${TEST_FILE}"
  echo "Submitted. Check the physical output and: lpstat -p ${QUEUE} -l"
fi

echo
echo "Next: complete the hardware acceptance items in RELEASE_CHECKLIST.md."
