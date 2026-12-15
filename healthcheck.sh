#!/usr/bin/env bash
set -u
URL="http://127.0.0.1:${PORT:-8080}/health"
if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 4 "$URL" >/dev/null
else
    "${PYTHON_BIN:-$(command -v python || command -v python3)}" - "$URL" <<'PY'
import sys, urllib.request
urllib.request.urlopen(sys.argv[1], timeout=4).read()
PY
fi
