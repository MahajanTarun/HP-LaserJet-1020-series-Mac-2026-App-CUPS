#!/usr/bin/env bash
# Builds the Ubuntu/Debian package and a portable tarball of the Linux web app.
# Run on Debian/Ubuntu (needs dpkg-deb), or anywhere with Docker via build_in_docker.sh.
#   OUT_DIR=/path ./build_packages.sh
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
APP_SRC="$(cd "$HERE/.." && pwd)"
REPO_ROOT="$(cd "$APP_SRC/.." && pwd)"
OUT_DIR="${OUT_DIR:-$REPO_ROOT/dist}"
NAME="hp1020-web-printer"
VERSION="$(sed -n 's/^APP_VERSION = "\(.*\)"/\1/p' "$APP_SRC/workspace.py")"
ICON="$REPO_ROOT/HP1020PrinterApp/Resources/AppIcon.iconset/icon_256x256.png"

[[ -n "$VERSION" ]] || { echo "Couldn't read APP_VERSION from workspace.py" >&2; exit 1; }
command -v dpkg-deb >/dev/null || { echo "dpkg-deb is needed (Debian/Ubuntu), or use build_in_docker.sh" >&2; exit 1; }

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
mkdir -p "$OUT_DIR"

# ---- .deb -----------------------------------------------------------------
ROOT="$WORK/deb"
install -d "$ROOT/DEBIAN" "$ROOT/opt/$NAME/static" "$ROOT/usr/bin" \
  "$ROOT/usr/share/applications" "$ROOT/usr/lib/systemd/user" \
  "$ROOT/usr/share/doc/$NAME" "$ROOT/usr/share/icons/hicolor/256x256/apps"
install -m 644 "$APP_SRC/app.py" "$APP_SRC/cups_service.py" "$APP_SRC/printing.py" "$APP_SRC/workspace.py" "$ROOT/opt/$NAME/"
install -m 644 "$APP_SRC"/static/index.html "$APP_SRC"/static/app.js "$APP_SRC"/static/styles.css "$ROOT/opt/$NAME/static/"
for f in "$APP_SRC"/static/*.png; do [[ -e "$f" ]] && install -m 644 "$f" "$ROOT/opt/$NAME/static/"; done
install -m 755 "$HERE/hp1020-printer" "$ROOT/usr/bin/hp1020-printer"
install -m 644 "$HERE/hp1020-printer.desktop" "$ROOT/usr/share/applications/"
install -m 644 "$HERE/hp1020-web-printer.service" "$ROOT/usr/lib/systemd/user/"
install -m 644 "$APP_SRC/README.md" "$ROOT/usr/share/doc/$NAME/README.md"
[[ -f "$ICON" ]] && install -m 644 "$ICON" "$ROOT/usr/share/icons/hicolor/256x256/apps/hp1020-printer.png"

SIZE_KB="$(du -sk "$ROOT" | cut -f1)"
cat > "$ROOT/DEBIAN/control" <<CONTROL
Package: $NAME
Version: $VERSION
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.9), cups-client, poppler-utils, qpdf
Recommends: cups, printer-driver-foo2zjs, img2pdf, xdg-utils
Suggests: libreoffice-writer
Installed-Size: $SIZE_KB
Maintainer: Tarun Mahajan <MahajanTarun@users.noreply.github.com>
Homepage: https://github.com/MahajanTarun/HP-LaserJet-1020-series-Mac-2026-App-CUPS
Description: Web UI for printing on an HP LaserJet 1020 through CUPS
 The print workspace of the HP1020 Printer Mac app, as a local web app for
 the HP LaserJet 1020/1020 Plus (or any CUPS printer): page previews with
 page picking, copies, page ranges, paper size and source, orientation,
 scaling, pages per sheet, odd/even, reverse order, manual two-sided
 printing and driver options, plus a print queue you can check, hold,
 release and cancel so old jobs never print by surprise.
 Runs on http://127.0.0.1:8090 using the Python standard library.
CONTROL
cat > "$ROOT/DEBIAN/postinst" <<'POSTINST'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -q -t /usr/share/icons/hicolor || true
cat <<'MSG'
HP1020 Web Printer is installed. Open "HP1020 Printer" from your apps,
or run: hp1020-printer
To start it at login: systemctl --user enable --now hp1020-web-printer
MSG
POSTINST
cat > "$ROOT/DEBIAN/postrm" <<'POSTRM'
#!/bin/sh
set -e
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
POSTRM
chmod 755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/postrm"
DEB="$OUT_DIR/${NAME}_${VERSION}_all.deb"
dpkg-deb --root-owner-group --build "$ROOT" "$DEB" >/dev/null
echo "$DEB"

# ---- portable tarball ------------------------------------------------------
TAR_DIR="$WORK/$NAME-$VERSION"
mkdir -p "$TAR_DIR/static"
cp "$APP_SRC"/app.py "$APP_SRC"/cups_service.py "$APP_SRC"/printing.py "$APP_SRC"/workspace.py "$APP_SRC"/run.sh "$APP_SRC"/install.sh "$APP_SRC"/README.md "$TAR_DIR/"
cp "$APP_SRC"/static/index.html "$APP_SRC"/static/app.js "$APP_SRC"/static/styles.css "$TAR_DIR/static/"
for f in "$APP_SRC"/static/*.png; do [[ -e "$f" ]] && cp "$f" "$TAR_DIR/static/"; done
chmod 755 "$TAR_DIR/run.sh" "$TAR_DIR/install.sh"
TAR="$OUT_DIR/$NAME-$VERSION-linux.tar.gz"
tar -C "$WORK" --owner=0 --group=0 -czf "$TAR" "$NAME-$VERSION"
echo "$TAR"
