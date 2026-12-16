#!/usr/bin/env bash
# End-to-end print tests that never touch paper.
#
# Creates a throwaway CUPS queue whose device is a socket on 127.0.0.1. A small listener
# saves everything CUPS sends to files, and the app's real print flow is tested against
# them. The queue and the listener are removed afterwards, even if the tests fail.
set -euo pipefail
cd "$(dirname "$0")/.."

QUEUE="HP1020_E2E_Test_Queue"
PORT="${HP1020_E2E_PORT:-9199}"
WORK="$(mktemp -d -t hp1020-e2e)"
SINK="$WORK/sink"
mkdir -p "$SINK"
GENERIC_PPD="/System/Library/Frameworks/ApplicationServices.framework/Versions/A/Frameworks/PrintCore.framework/Versions/A/Resources/Generic.ppd"

cat > "$WORK/sink.py" <<'PY'
import os, socket, sys
out, port = sys.argv[1], int(sys.argv[2])
server = socket.socket()
server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
server.bind(("127.0.0.1", port))
server.listen(5)
count = 0
while True:
    conn, _ = server.accept()
    count += 1
    with open(os.path.join(out, "job%03d.bin" % count), "wb") as f:
        while True:
            data = conn.recv(65536)
            if not data:
                break
            f.write(data)
    conn.close()
PY

python3 -I "$WORK/sink.py" "$SINK" "$PORT" &
SINK_PID=$!

cleanup() {
  # Cancel job by job: `cancel -a` is an operator request that waits for a password.
  local ids
  ids="$(/usr/bin/lpstat -o "$QUEUE" 2>/dev/null | awk '{print $1}')"
  [[ -n "$ids" ]] && /usr/bin/cancel $ids 2>/dev/null || true
  /usr/sbin/lpadmin -x "$QUEUE" 2>/dev/null || true
  kill "$SINK_PID" 2>/dev/null || true
  rm -rf "$WORK"
}
trap cleanup EXIT

sleep 1
/usr/sbin/lpadmin -p "$QUEUE" -E -v "socket://127.0.0.1:$PORT" -P "$GENERIC_PPD" \
  -D "HP1020 app test queue (no paper)" -o printer-is-shared=false 2>/dev/null

HP1020_TEST_QUEUE="$QUEUE" HP1020_TEST_SINK="$SINK" ./Scripts/test.sh --filter EndToEnd "$@"
