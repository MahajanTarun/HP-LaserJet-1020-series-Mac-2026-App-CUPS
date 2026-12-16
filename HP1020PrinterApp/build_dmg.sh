#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORKSPACE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_NAME="HP1020 Printer.app"
APP_PATH="$WORKSPACE_DIR/$APP_NAME"
DIST_DIR="${HP1020_DIST_DIR:-$WORKSPACE_DIR/dist}"
DMG_STAGING="$DIST_DIR/dmg-root"
# Set HP1020_DMG_NAME for release files, e.g. HP1020-Printer-1.4.0-AppleSilicon.dmg.
DMG_NAME="${HP1020_DMG_NAME:-HP1020-Printer-Installer.dmg}"
DMG_PATH="$DIST_DIR/$DMG_NAME"
VOLUME_NAME="HP1020 Printer"

cd "$SCRIPT_DIR"

APP_PATH="$("$SCRIPT_DIR/build_app.sh")"

/bin/rm -rf "$DMG_STAGING"
/bin/mkdir -p "$DMG_STAGING" "$DIST_DIR"
/usr/bin/ditto "$APP_PATH" "$DMG_STAGING/$APP_NAME"
/bin/ln -s /Applications "$DMG_STAGING/Applications"

/bin/rm -f "$DMG_PATH"
/usr/bin/hdiutil create \
  -volname "$VOLUME_NAME" \
  -srcfolder "$DMG_STAGING" \
  -ov \
  -format UDZO \
  "$DMG_PATH" >/dev/null

/bin/rm -rf "$DMG_STAGING"

printf '%s\n' "$DMG_PATH"
