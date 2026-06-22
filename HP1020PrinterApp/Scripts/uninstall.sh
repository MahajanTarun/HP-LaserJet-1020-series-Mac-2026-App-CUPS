#!/usr/bin/env bash
set -euo pipefail

APP_NAME="HP1020 Printer.app"
TARGETS=(
  "$HOME/Applications/$APP_NAME"
  "/Applications/$APP_NAME"
)

removed=0
for target in "${TARGETS[@]}"; do
  if [[ -d "$target" ]]; then
    echo "Removing $target"
    /bin/rm -rf "$target"
    removed=1
  fi
done

if [[ "$removed" -eq 0 ]]; then
  echo "$APP_NAME is not installed in ~/Applications or /Applications."
fi
