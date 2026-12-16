#!/usr/bin/env bash
# ARAL entrypoint: nginx edge (443/2053/2058/2083/8443/8080/8000) + panel (127.0.0.1:18000),
# each kept alive by a small supervisor.
set -uo pipefail
ulimit -n 65535 2>/dev/null || ulimit -n 16384 2>/dev/null || true

DATA="${ARAL_DATA_DIR:-/data}"
RUN=/run/aral
PANEL_PORT=18000
mkdir -p "$DATA" "$RUN" /etc/nginx
rm -f "$RUN"/*.pid "$RUN/fatal"

# Railway may inject its own PORT and health-check that port: nginx answers on
# that PORT too. The panel itself always runs on 127.0.0.1:18000.
RPORT="${PORT:-8080}"; case "$RPORT" in ''|*[!0-9]*) RPORT=8080;; esac
if [ "$RPORT" -eq "$PANEL_PORT" ] || [ "$RPORT" -lt 1 ] || [ "$RPORT" -gt 65535 ]; then RPORT=8080; fi
export ARAL_DATA_DIR="$DATA"
export ARAL_RPORT="$RPORT"

echo "[aral] starting | domain: ${PUBLIC_DOMAIN:-${RAILWAY_PUBLIC_DOMAIN:-${RENDER_EXTERNAL_HOSTNAME:-${KOYEB_PUBLIC_DOMAIN:-not set yet}}}}"

# Public proxy ports: the five default models are published on each of them.
PORTS="443 2053 2058 2083 8443 8080 8000"
case " $PORTS " in *" $RPORT "*) ;; *) PORTS="$PORTS $RPORT" ;; esac
: > /etc/nginx/listen.inc
for p in $PORTS; do
    echo "listen ${p}; listen [::]:${p} ipv6only=on;" >> /etc/nginx/listen.inc
done
# Drop IPv6 listeners when the container has no IPv6
[ -s /proc/net/if_inet6 ] || sed -i 's/listen \[::\]:[0-9]* ipv6only=on;//g' /etc/nginx/listen.inc

# the include file must exist before nginx starts; the panel fills it and reloads nginx
touch "$DATA/inbounds.inc"
sed -e "s#__INBOUNDS_INC__#${DATA}/inbounds.inc#g" /app/nginx.conf.template > /etc/nginx/nginx.conf
nginx -t 2>&1 || { sed -i 's/listen \[::\]:[0-9]* ipv6only=on;//g' /etc/nginx/listen.inc; nginx -t 2>&1 || exit 1; }

supervise() {
    local name="$1"; shift
    while [ ! -f "$RUN/fatal" ]; do
        "$@" &
        echo $! > "$RUN/$name.pid"
        wait $!
        echo "[aral] $name stopped, starting again in 3s"
        sleep 3
    done
}

run_nginx() { exec nginx -g 'daemon off;' 2>&1; }
run_panel() {
    # a crashed panel may leave its Xray child behind; free the local ports first
    pkill -f "xray run -c" 2>/dev/null || true
    sleep 0.2
    HOST=127.0.0.1 PORT=${PANEL_PORT} ARAL_LISTEN_EXTRA_PORTS="" exec python -m aral.main 2>&1
}

# nginx first: Railway's health check answers within seconds
supervise nginx run_nginx &
supervise panel run_panel &

# Last line of defence: full service restart only when nothing answers for ~3 minutes
sleep 60; fails=0
while true; do
    if [ -f "$RUN/fatal" ]; then echo "[aral] full restart requested"; break; fi
    if /app/healthcheck.sh; then fails=0; else fails=$((fails+1)); fi
    if [ "$fails" -ge 6 ]; then echo "[aral] watchdog: service not answering, restarting"; break; fi
    sleep 30
done
touch "$RUN/fatal"
for f in "$RUN"/*.pid; do kill "$(cat "$f")" 2>/dev/null; done
exit 1
