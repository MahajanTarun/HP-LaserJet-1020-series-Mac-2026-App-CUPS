#!/usr/bin/env bash
# Runs the unit tests. The Command Line Tools ship the Swift Testing macro plugin in a
# folder SwiftPM doesn't search, so point the compiler at it.
set -euo pipefail
cd "$(dirname "$0")/.."
PLUGINS="$(dirname "$(xcrun --find swift)")/../lib/swift/host/plugins/testing"
exec swift test -Xswiftc -plugin-path -Xswiftc "$PLUGINS" "$@"
