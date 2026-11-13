#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REPO_ROOT="$(cd "$APP_PROJECT_DIR/.." && pwd)"
APP_NAME="HP1020 Printer.app"
DEFAULT_DEST="$HOME/Applications"
DEST_DIR="$DEFAULT_DEST"
OPEN_AFTER_INSTALL=1

usage() {
  cat <<'USAGE'
Usage: ./HP1020PrinterApp/Scripts/install.sh [--system] [--dest PATH] [--no-open]

Builds HP1020 Printer.app and installs it for the current Mac user.

Options:
  --system       Install to /Applications instead of ~/Applications.
  --dest PATH    Install to a custom directory.
  --no-open      Do not launch the app after installing.
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --system)
      DEST_DIR="/Applications"
      shift
      ;;
    --dest)
      DEST_DIR="${2:-}"
      [[ -n "$DEST_DIR" ]] || { echo "Missing value for --dest" >&2; exit 2; }
      shift 2
      ;;
    --no-open)
      OPEN_AFTER_INSTALL=0
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage
      exit 2
      ;;
  esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This installer is for macOS only." >&2
  exit 1
fi

if ! command -v swift >/dev/null 2>&1; then
  echo "Swift is required. Install Apple's Command Line Tools with: xcode-select --install" >&2
  exit 1
fi

DRIVER_ASSETS=(
  "$APP_PROJECT_DIR/Resources/Drivers/HP LaserJet 1022.gz"
  "$REPO_ROOT/rasterToHPZJS"
  "$REPO_ROOT/commandToHPZJS"
  "$REPO_ROOT/hp1020.acl"
)

for asset in "${DRIVER_ASSETS[@]}"; do
  if [[ ! -f "$asset" ]]; then
    echo "Missing driver asset: $asset" >&2
    echo "Make sure all driver assets are included in the repository checkout." >&2
    exit 1
  fi
done

echo "Building $APP_NAME..."
APP_PATH="$("$APP_PROJECT_DIR/build_app.sh")"

mkdir -p "$DEST_DIR"
echo "Installing to $DEST_DIR/$APP_NAME..."
/usr/bin/ditto "$APP_PATH" "$DEST_DIR/$APP_NAME"
/usr/bin/xattr -cr "$DEST_DIR/$APP_NAME" 2>/dev/null || true

echo "Installed: $DEST_DIR/$APP_NAME"

if [[ "$OPEN_AFTER_INSTALL" -eq 1 ]]; then
  /usr/bin/open "$DEST_DIR/$APP_NAME"
fi
