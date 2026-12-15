#!/usr/bin/env bash
# ARAL startup script with a small watchdog loop.
set -u

cd "$(dirname "$0")"
export ARAL_DATA_DIR="${ARAL_DATA_DIR:-/data}"
export PORT="${PORT:-8000}"
export HOST="${HOST:-0.0.0.0}"
mkdir -p "$ARAL_DATA_DIR"
PYTHON_BIN="${PYTHON_BIN:-$(command -v python || command -v python3)}"
if [ -z "$PYTHON_BIN" ]; then
    echo "[aral] python is required" >&2
    exit 1
fi

if [ "${1:-}" = "agent" ]; then
    exec "$PYTHON_BIN" -m aral.agent
fi

child=""
shutdown() {
    if [ -n "$child" ]; then
        kill -TERM "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
    fi
    exit 0
}
trap shutdown TERM INT

proxy_args=()
if [ "${TRUSTED_PROXY_HEADERS:-false}" = "true" ]; then
    proxy_args+=(--proxy-headers "--forwarded-allow-ips=*")
fi

while true; do
    echo "[aral] $(date -u '+%Y-%m-%dT%H:%M:%SZ') starting web process on ${HOST}:${PORT}"
    "$PYTHON_BIN" -m uvicorn aral.main:app --host "$HOST" --port "$PORT" --no-server-header "${proxy_args[@]}" &
    child=$!
    wait "$child"
    code=$?
    child=""
    echo "[aral] $(date -u '+%Y-%m-%dT%H:%M:%SZ') process exited with code ${code}; restarting in 3s"
    sleep 3
done
