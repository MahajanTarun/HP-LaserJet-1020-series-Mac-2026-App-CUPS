#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
SERVICE_DIR="$HOME/.config/systemd/user"
SERVICE_FILE="$SERVICE_DIR/hp1020-web-printer.service"

need_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Missing: $1"
    return 1
  fi
}

echo "Checking requirements..."
missing=0
need_command python3 || missing=1
need_command lpstat || missing=1
need_command lp || missing=1
need_command cancel || missing=1
need_command qpdf || missing=1
need_command pdfinfo || missing=1
need_command pdftoppm || missing=1

if [[ "$missing" -ne 0 ]]; then
  cat <<'MSG'

Install the CUPS tools, poppler and qpdf first (img2pdf is optional, for images):
  Debian/Ubuntu: sudo apt install cups cups-client poppler-utils qpdf img2pdf
  Fedora:        sudo dnf install cups cups-client poppler-utils qpdf python3-img2pdf
  Arch:          sudo pacman -S cups poppler qpdf img2pdf

MSG
  exit 1
fi

chmod +x "$APP_DIR/run.sh"

if command -v systemctl >/dev/null 2>&1; then
  mkdir -p "$SERVICE_DIR"
  cat > "$SERVICE_FILE" <<EOF
[Unit]
Description=HP1020 Linux Web Printer

[Service]
Type=simple
WorkingDirectory=$APP_DIR
Environment=HP1020_WEB_HOST=127.0.0.1
Environment=HP1020_WEB_PORT=8090
ExecStart=$APP_DIR/run.sh
Restart=on-failure

[Install]
WantedBy=default.target
EOF

  systemctl --user daemon-reload
  echo "Created user service: $SERVICE_FILE"
  echo "Start it with: systemctl --user start hp1020-web-printer"
  echo "Enable at login: systemctl --user enable hp1020-web-printer"
else
  echo "systemctl not found; run manually with: $APP_DIR/run.sh"
fi

echo "Manual run: $APP_DIR/run.sh"
echo "Open: http://127.0.0.1:8090"
