#!/usr/bin/env bash
# ARAL health check: nginx edge must answer and the panel API must be up.
set -u
curl -fsS -o /dev/null --max-time 4 http://127.0.0.1:8080/healthz || exit 1
curl -fsS -o /dev/null --max-time 4 http://127.0.0.1:18000/health || exit 1
exit 0
