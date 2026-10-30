#!/usr/bin/env bash
# First-time developer setup: virtual environment, dependencies, and .env.
#
#   ./scripts/setup.sh            # development extras (pytest)
#   ./scripts/setup.sh --prod     # runtime dependencies only
#   ./scripts/setup.sh --no-env   # do not create or modify .env
#
# This does not install CUPS, a printer driver, or a service unit. Run it once
# per checkout, then use start.sh / stop.sh / status.sh.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
# shellcheck source=_common.sh
. "$SCRIPT_DIR/_common.sh"

usage() {
  cat <<'EOF'
Usage: ./scripts/setup.sh [--prod] [--no-env]

Options:
  --prod     Install runtime dependencies only (no pytest extras)
  --no-env   Do not create or edit .env
  -h, --help Show this help
EOF
}

PROD=0
MAKE_ENV=1
while [[ $# -gt 0 ]]; do
  case "$1" in
    --prod)
      PROD=1
      shift
      ;;
    --no-env)
      MAKE_ENV=0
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

bootstrap_python="$(ph_system_python)" || ph_die "Python 3 not found; install Python 3.11 or newer."
"$bootstrap_python" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
  || ph_die "Python 3.11+ is required; $bootstrap_python is older."

if [[ ! -x "$PH_ROOT/.venv/bin/python" ]]; then
  ph_info "Creating virtual environment at $PH_ROOT/.venv"
  "$bootstrap_python" -m venv "$PH_ROOT/.venv"
fi

VENV_PY="$PH_ROOT/.venv/bin/python"
if [[ "$PROD" -eq 1 ]]; then
  INSTALL_KIND="runtime"
else
  INSTALL_KIND="development"
fi
ph_info "Installing Print Host ($INSTALL_KIND) dependencies..."
"$VENV_PY" -m pip install --upgrade pip >/dev/null

if [[ "$PROD" -eq 1 ]]; then
  ( cd "$PH_ROOT" && "$VENV_PY" -m pip install -e . )
else
  ( cd "$PH_ROOT" && "$VENV_PY" -m pip install -e '.[dev]' )
fi

ENV_FILE="$PH_ROOT/.env"
if [[ "$MAKE_ENV" -eq 1 ]]; then
  if [[ ! -f "$ENV_FILE" ]]; then
    ph_info "Creating $ENV_FILE for local Print Host overrides."
    "$VENV_PY" - "$ENV_FILE" <<'PY'
import pathlib
import sys

path = pathlib.Path(sys.argv[1])
path.write_text(
    "# Local Print Host environment. Loaded by scripts/*.sh.\n"
    "# Keep this file private (0600) and out of version control.\n"
    "# Add secret values here only when the selected config requires them.\n"
    "# Venue Wi-Fi join QR (QR only; the kiosk never shows the SSID/password):\n"
    "#   ./scripts/wifi-share.sh\n"
    "# Optional overrides:\n"
    "# PRINT_HOST_CONFIG=packaging/config.dev.toml\n"
    "# PRINT_HOST_BIND_HOST=0.0.0.0\n"
    "# PRINT_HOST_PORT=8090\n"
    "# PRINT_HOST_PUBLIC_BASE_URL=http://192.168.1.10:8090\n"
    "# PRINT_HOST_TOKEN_SECRET=\n"
)
PY
  else
    "$VENV_PY" - "$ENV_FILE" <<'PY'
import pathlib
import secrets
import sys

path = pathlib.Path(sys.argv[1])
text = path.read_text()
if "replace-with-a-long-passphrase" in text:
    text = text.replace("replace-with-a-long-passphrase", secrets.token_urlsafe(18))
    path.write_text(text)
    print("Replaced the placeholder hotspot password in .env.")
PY
  fi
  chmod 600 "$ENV_FILE"
  set -a
  # shellcheck disable=SC1090,SC1091
  . "$ENV_FILE"
  set +a
fi

ph_info "Validating configuration: $PH_CONFIG"
if ! ph_validate_config; then
  ph_warn "The configuration was rejected. Check paths, queues, and required secrets."
  ph_warn "Check the selected config and any required environment secrets."
  exit 2
fi

ph_info ""
ph_info "Setup complete."
ph_info "Next:"
ph_info "  ./scripts/start.sh             # background start, waits for health"
ph_info "  ./scripts/status.sh            # pid, health, and URLs"
ph_info "  ./scripts/kiosk.sh             # full-screen kiosk home"
ph_info "  tail -f var/log/print-host.log # follow logs"
ph_info ""
ph_info "Operator: http://127.0.0.1:8090/operator (development credentials in README.md)"
ph_info "  ./scripts/stop.sh              # graceful stop"
ph_info ""
if ! command -v lpstat >/dev/null 2>&1; then
  ph_warn "lpstat was not found; install CUPS client tools before using a real queue."
fi
