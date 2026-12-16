#!/usr/bin/env bash
# Launch the PrintSpot kiosk home full-screen on the attached tablet/display.
#
#   ./scripts/kiosk.sh                  # start service if needed, landscape 1280x800
#   ./scripts/kiosk.sh --size 800x1280  # portrait test
#   ./scripts/kiosk.sh --no-start       # only launch the browser
#   ./scripts/kiosk.sh --dry-run        # print the browser command
#
# The kiosk home is the PrintSpot QR/status page. It never creates a customer
# session or opens a file picker.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

usage() {
  cat <<'EOF'
Usage: ./scripts/kiosk.sh [options]

Options:
  --url URL          Kiosk page (default: configured public_base_url)
  --size WxH         Browser window size (default: 1280x800, landscape)
  --browser PATH     Chromium/Chrome executable
  --no-start         Do not start Print Host if it is not running
  --dry-run          Print the browser command without launching it
  -h, --help         Show this help

Environment:
  PRINT_HOST_BROWSER  Browser executable override.
EOF
}

URL=""
SIZE="1280x800"
BROWSER_OVERRIDE="${PRINT_HOST_BROWSER:-}"
DO_START=1
DRY_RUN=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --url)
      [[ $# -ge 2 ]] || ph_die "--url needs a value"
      URL="$2"
      shift 2
      ;;
    --size)
      [[ $# -ge 2 ]] || ph_die "--size needs WxH"
      SIZE="$2"
      shift 2
      ;;
    --browser)
      [[ $# -ge 2 ]] || ph_die "--browser needs a path"
      BROWSER_OVERRIDE="$2"
      shift 2
      ;;
    --no-start)
      DO_START=0
      shift
      ;;
    --dry-run)
      DRY_RUN=1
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
if [[ -z "$URL" ]]; then
  URL="${PH_PUBLIC_BASE_URL%/}/screen"
fi
[[ "$URL" == */ ]] || URL="$URL/"

case "$PH_PUBLIC_BASE_URL" in
  http://127.0.0.1:*|http://localhost:*)
    ph_warn "public_base_url is $PH_PUBLIC_BASE_URL; the QR codes on this kiosk will not reach the host from a phone."
    ph_warn "Set server.public_base_url (or PRINT_HOST_PUBLIC_BASE_URL) to the LAN address before deployment."
    ;;
esac

if ! ph_health_ok; then
  if [[ "$DO_START" -eq 0 ]]; then
    ph_die "Print Host is not responding at $PH_HEALTH_URL and --no-start was given."
  fi
  ph_info "Print Host is not running; starting it..."
  "$SCRIPT_DIR/start.sh" --no-wait
  if ! ph_wait_health 30; then
    ph_die "Print Host did not become healthy; check $PH_LOG_FILE."
  fi
fi

find_browser() {
  if [[ -n "$BROWSER_OVERRIDE" ]]; then
    printf '%s\n' "$BROWSER_OVERRIDE"
    return 0
  fi
  local candidate
  for candidate in chromium chromium-browser google-chrome google-chrome-stable brave-browser; do
    if command -v "$candidate" >/dev/null 2>&1; then
      command -v "$candidate"
      return 0
    fi
  done
  for candidate in \
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
    "/Applications/Chromium.app/Contents/MacOS/Chromium"; do
    if [[ -x "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

BROWSER="$(find_browser)" || ph_die "no Chromium/Chrome found; install one or pass --browser PATH."

BROWSER_ARGS=(
  --kiosk
  --app="$URL"
  --window-size="$SIZE"
  --window-position=0,0
  --user-data-dir="$PH_RUN_DIR/kiosk-browser"
  --no-first-run
  --no-default-browser-check
  --disable-session-crashed-bubble
  --disable-infobars
  --overscroll-history-navigation=0
)

if [[ "$DRY_RUN" -eq 1 ]]; then
  printf '%q ' "$BROWSER" "${BROWSER_ARGS[@]}"
  printf '\n'
  exit 0
fi

ph_info "Opening PrintSpot kiosk: $URL (window $SIZE)"
ph_info "The service stays running after the browser closes; use ./scripts/stop.sh to stop it."
exec "$BROWSER" "${BROWSER_ARGS[@]}"
