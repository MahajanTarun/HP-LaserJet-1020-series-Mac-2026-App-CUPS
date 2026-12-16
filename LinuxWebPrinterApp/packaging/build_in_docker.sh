#!/usr/bin/env bash
# Builds the Linux packages inside an Ubuntu container (for macOS or non-Debian hosts).
#   OUT_DIR=/path ./build_in_docker.sh
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$HERE/../.." && pwd)"
OUT_DIR="${OUT_DIR:-$REPO_ROOT/dist}"
mkdir -p "$OUT_DIR"
NAME="hp1020-linux-build-$$"
# Copy the results out with `docker cp`: Docker VMs (Colima, Docker Desktop) don't
# share every host folder, so a bind-mounted output folder can silently stay empty.
docker create --name "$NAME" -v "$REPO_ROOT:/src:ro" -e OUT_DIR=/out ubuntu:24.04 \
  bash /src/LinuxWebPrinterApp/packaging/build_packages.sh >/dev/null
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
docker start -a "$NAME"
docker cp "$NAME:/out/." "$OUT_DIR/"
