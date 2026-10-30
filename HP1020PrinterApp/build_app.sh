#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WORKSPACE_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
APP_NAME="HP1020 Printer.app"
APP_DIR="$WORKSPACE_DIR/$APP_NAME"

cd "$SCRIPT_DIR"

/bin/mkdir -p "$SCRIPT_DIR/.build/home" "$SCRIPT_DIR/.build/tmp" "$SCRIPT_DIR/.build/module-cache"

export HOME="$SCRIPT_DIR/.build/home"
export TMPDIR="$SCRIPT_DIR/.build/tmp"
export CLANG_MODULE_CACHE_PATH="$SCRIPT_DIR/.build/module-cache"

/usr/bin/swift Tools/make_icon.swift "$SCRIPT_DIR/Resources/AppIcon.iconset"
if ! /usr/bin/iconutil -c icns "$SCRIPT_DIR/Resources/AppIcon.iconset" -o "$SCRIPT_DIR/Resources/AppIcon.icns" 2>/dev/null; then
  /usr/bin/sips -s format tiff "$SCRIPT_DIR/Resources/AppIcon.iconset/icon_512x512@2x.png" --out "$SCRIPT_DIR/.build/AppIcon.tiff" >/dev/null
  /usr/bin/tiff2icns "$SCRIPT_DIR/.build/AppIcon.tiff" "$SCRIPT_DIR/Resources/AppIcon.icns"
fi
/usr/bin/swift build --disable-sandbox --scratch-path "$SCRIPT_DIR/.build" -c release >&2

/bin/rm -rf "$APP_DIR"
/bin/mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources/Drivers"
/bin/cp ".build/release/HP1020PrinterApp" "$APP_DIR/Contents/MacOS/"
/bin/cp "Info.plist" "$APP_DIR/Contents/"
/usr/bin/printf "APPL????" > "$APP_DIR/Contents/PkgInfo"
/bin/cp "Resources/AppIcon.icns" "$APP_DIR/Contents/Resources/"
/bin/cp "Resources/Drivers/HP LaserJet 1022.gz" "$APP_DIR/Contents/Resources/Drivers/"
/bin/cp "$WORKSPACE_DIR/rasterToHPZJS" "$APP_DIR/Contents/Resources/Drivers/"
/bin/cp "$WORKSPACE_DIR/commandToHPZJS" "$APP_DIR/Contents/Resources/Drivers/"
/bin/cp "$WORKSPACE_DIR/hp1020.acl" "$APP_DIR/Contents/Resources/Drivers/"
/bin/chmod 755 \
  "$APP_DIR/Contents/Resources/Drivers/rasterToHPZJS" \
  "$APP_DIR/Contents/Resources/Drivers/commandToHPZJS"
/usr/bin/xattr -cr "$APP_DIR"
/usr/bin/codesign --force --deep --sign - "$APP_DIR" >/dev/null

printf '%s\n' "$APP_DIR"
