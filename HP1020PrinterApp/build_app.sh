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
# HP1020_ARCH picks the Mac the app runs on:
#   arm64 (default)  Apple Silicon (M-series)
#   x86_64           Intel Macs
#   universal        both, in one larger binary
HP1020_ARCH="${HP1020_ARCH:-arm64}"
build_arch() {
  /usr/bin/swift build --disable-sandbox --scratch-path "$SCRIPT_DIR/.build/$1" -c release \
    --triple "$1-apple-macosx13.0" >&2
}
case "$HP1020_ARCH" in
  arm64|x86_64)
    build_arch "$HP1020_ARCH"
    BINARY=".build/$HP1020_ARCH/release/HP1020PrinterApp"
    ;;
  universal)
    build_arch arm64
    build_arch x86_64
    /usr/bin/lipo -create -output ".build/HP1020PrinterApp-universal" \
      ".build/arm64/release/HP1020PrinterApp" ".build/x86_64/release/HP1020PrinterApp"
    BINARY=".build/HP1020PrinterApp-universal"
    ;;
  *)
    echo "HP1020_ARCH must be arm64, x86_64 or universal (got: $HP1020_ARCH)" >&2
    exit 1
    ;;
esac

/bin/rm -rf "$APP_DIR"
/bin/mkdir -p "$APP_DIR/Contents/MacOS" "$APP_DIR/Contents/Resources/Drivers"
/bin/cp "$BINARY" "$APP_DIR/Contents/MacOS/HP1020PrinterApp"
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
