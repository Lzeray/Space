#!/usr/bin/env bash
# Run a CLI question in an isolated network namespace while the opaque gateway
# daemon runs outside it and communicates only through a Unix socket.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONFIG="${PRIVACY_CONFIG:-$ROOT/configs/models/gateway_test.json}"
RUN_ID="${RUN_ID:-isolated-$(date +%s)}"
TMPDIR_RUN="$(mktemp -d)"
SOCK="$TMPDIR_RUN/gateway.sock"

python3 "$ROOT/scripts/gateway_daemon.py" --config "$CONFIG" --socket "$SOCK" --run-id "$RUN_ID" >"$TMPDIR_RUN/daemon.out" 2>"$TMPDIR_RUN/daemon.err" &
DAEMON_PID=$!
cleanup() {
  kill "$DAEMON_PID" 2>/dev/null || true
  wait "$DAEMON_PID" 2>/dev/null || true
  rm -rf "$TMPDIR_RUN"
}
trap cleanup EXIT
for _ in $(seq 1 100); do
  [ -S "$SOCK" ] && break
  sleep 0.1
done
if [ ! -S "$SOCK" ]; then
  echo "gateway socket was not created" >&2
  cat "$TMPDIR_RUN/daemon.err" >&2 || true
  exit 2
fi

# The local process has only loopback inside a new network namespace; it
# cannot reach any external address even if compromised.  AF_UNIX sockets on
# the shared filesystem remain available.
cd "$ROOT"
export PRIVACY_GATEWAY_SOCKET="$SOCK"
unset AGNES_API_KEY
if unshare -Urn true 2>/dev/null; then
  unshare -Urn python3 -m src.cli.main --config "$CONFIG" --run-id "$RUN_ID" "$@"
else
  echo "unshare unavailable, enforcing Unix-only sockets with seccomp" >&2
  python3 -m src.cli.isolated --config "$CONFIG" --run-id "$RUN_ID" "$@"
fi
