#!/usr/bin/env bash
# Install Print Host as a LaunchDaemon on macOS.
#
# Prerequisites:
#   * The HP LaserJet 1020 CUPS queue already exists (see README).
#   * A dedicated non-admin local account exists, for example "printhost".
#
# Run as root from the PrintHost directory:
#   sudo PRINT_HOST_USER=printhost packaging/launchd/install.sh
set -euo pipefail

APP_DIR="/usr/local/print-host"
CONFIG_DIR="/usr/local/etc/print-host"
DATA_DIR="/usr/local/var/print-host"
PLIST="/Library/LaunchDaemons/com.print-host.service"
SERVICE_USER="${PRINT_HOST_USER:-printhost}"

if [[ "${EUID}" -ne 0 ]]; then
  echo "Run this installer as root (sudo)." >&2
  exit 1
fi
if ! id "${SERVICE_USER}" >/dev/null 2>&1; then
  echo "User ${SERVICE_USER} does not exist." >&2
  echo "Create a dedicated non-admin account first, then re-run with PRINT_HOST_USER=<name>." >&2
  exit 1
fi
if ! command -v lpstat >/dev/null 2>&1; then
  echo "CUPS client tools are missing." >&2
  exit 1
fi

install -d -m 0755 "${APP_DIR}"
install -d -m 0750 -o root -g staff "${CONFIG_DIR}"
install -d -m 0700 -o "${SERVICE_USER}" -g staff "${DATA_DIR}"
install -d -m 0700 -o "${SERVICE_USER}" -g staff "${DATA_DIR}/spool"
install -d -m 0700 -o "${SERVICE_USER}" -g staff "${DATA_DIR}/backups"
install -d -m 0700 -o "${SERVICE_USER}" -g staff "${DATA_DIR}/log"

tar -C "$(cd "$(dirname "$0")/../.." && pwd)" \
  --exclude='__pycache__' --exclude='.pytest_cache' --exclude='*.pyc' \
  -cf - . | tar -C "${APP_DIR}" -xf -

python3 -m venv "${APP_DIR}/.venv"
"${APP_DIR}/.venv/bin/pip" install --upgrade pip
"${APP_DIR}/.venv/bin/pip" install "${APP_DIR}"

if [[ ! -f "${CONFIG_DIR}/config.toml" ]]; then
  install -m 0640 -o root -g staff \
    "${APP_DIR}/packaging/config.example.toml" "${CONFIG_DIR}/config.toml"
  sed -i '' 's#/var/lib/print-host#/usr/local/var/print-host#g' "${CONFIG_DIR}/config.toml"
  echo "Installed ${CONFIG_DIR}/config.toml. Review queues, paths, and prices."
fi
chown -R root:wheel "${APP_DIR}"
chmod -R go-w "${APP_DIR}"
chown -R "${SERVICE_USER}:staff" "${DATA_DIR}"
chmod -R u+rwX,go-w "${DATA_DIR}"

install -m 0644 "${APP_DIR}/packaging/launchd/com.print-host.service.plist" "${PLIST}"
if [[ "$(uname)" == "Darwin" ]]; then
  sed -i '' "s/__PRINT_HOST_USER__/${SERVICE_USER}/g" "${PLIST}"
fi
chown root:wheel "${PLIST}"
chmod 0600 "${PLIST}"

launchctl bootout system "${PLIST}" >/dev/null 2>&1 || true
launchctl bootstrap system "${PLIST}"
launchctl enable system/com.print-host.service
launchctl kickstart -k system/com.print-host.service

cat <<EOF
Installed com.print-host.service running as ${SERVICE_USER}.
Next steps:
  1. Review ${CONFIG_DIR}/config.toml.
  2. Create the first operator:
       sudo -u ${SERVICE_USER} ${APP_DIR}/.venv/bin/print-host-bootstrap --username admin
  3. Inspect logs:
       tail -f ${DATA_DIR}/log/print-host.err.log
       sudo launchctl print system/com.print-host.service
EOF
