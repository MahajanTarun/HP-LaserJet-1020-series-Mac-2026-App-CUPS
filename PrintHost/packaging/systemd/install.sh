#!/usr/bin/env bash
# Install Print Host as a systemd service on a Linux CUPS host.
#
# Run from the PrintHost directory as root:
#   sudo packaging/systemd/install.sh
#
# The script never writes a token secret or payment credential. It creates a
# service account, copies the app, installs a config file if absent, and
# enables the unit. Review /etc/print-host/config.toml before starting.
set -euo pipefail

APP_DIR="/opt/print-host"
CONFIG_DIR="/etc/print-host"
DATA_DIR="/var/lib/print-host"
UNIT="/etc/systemd/system/print-host.service"
SERVICE_USER="printhost"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this installer as root (sudo)." >&2
  exit 1
fi

if ! command -v systemctl >/dev/null 2>&1; then
  echo "systemd is required." >&2
  exit 1
fi
if ! command -v lpstat >/dev/null 2>&1; then
  echo "CUPS client tools are required (install cups-client)." >&2
  exit 1
fi

if ! id "${SERVICE_USER}" >/dev/null 2>&1; then
  useradd --system --home-dir "${DATA_DIR}" --shell /usr/sbin/nologin "${SERVICE_USER}"
fi

install -d -m 0755 "${APP_DIR}"
install -d -m 0750 -o root -g "${SERVICE_USER}" "${CONFIG_DIR}"
install -d -m 0700 -o "${SERVICE_USER}" -g "${SERVICE_USER}" "${DATA_DIR}"
install -d -m 0700 -o "${SERVICE_USER}" -g "${SERVICE_USER}" "${DATA_DIR}/spool"
install -d -m 0700 -o "${SERVICE_USER}" -g "${SERVICE_USER}" "${DATA_DIR}/backups"

# Copy the application (excluding local caches and test artefacts).
tar -C "$(cd "$(dirname "$0")/../.." && pwd)" \
  --exclude='__pycache__' --exclude='.pytest_cache' --exclude='*.pyc' \
  -cf - . | tar -C "${APP_DIR}" -xf -

python3 -m venv "${APP_DIR}/.venv"
"${APP_DIR}/.venv/bin/pip" install --upgrade pip
"${APP_DIR}/.venv/bin/pip" install "${APP_DIR}"

if [[ ! -f "${CONFIG_DIR}/config.toml" ]]; then
  install -m 0640 -o root -g "${SERVICE_USER}" \
    "${APP_DIR}/packaging/config.example.toml" "${CONFIG_DIR}/config.toml"
  echo "Installed ${CONFIG_DIR}/config.toml from the example. Review it now."
fi
if [[ ! -f "${CONFIG_DIR}/print-host.env" ]]; then
  install -m 0640 -o root -g "${SERVICE_USER}" /dev/null "${CONFIG_DIR}/print-host.env"
fi

install -m 0644 "${APP_DIR}/packaging/systemd/print-host.service" "${UNIT}"
systemctl daemon-reload
systemctl enable print-host.service

cat <<EOF
Installed. Next steps:
  1. Review ${CONFIG_DIR}/config.toml (queues, paths, prices, public URL).
  2. Create the first operator:
       sudo -u ${SERVICE_USER} ${APP_DIR}/.venv/bin/print-host-bootstrap --username admin
  3. Start and inspect:
       sudo systemctl start print-host
       sudo systemctl status print-host
       journalctl -u print-host -f
EOF
