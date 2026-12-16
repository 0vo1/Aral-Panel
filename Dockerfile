# ARAL Panel: FastAPI panel + Xray core behind nginx in one Railway service
FROM python:3.12-slim

ARG TARGETARCH=amd64
ARG XRAY_VERSION=v26.11.9

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARAL_DATA_DIR=/data \
    PORT=8080 \
    ARAL_LISTEN_EXTRA_PORTS="" \
    XRAY_BINARY=/usr/local/bin/xray

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        nginx ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled/default /etc/nginx/conf.d/default.conf \
    && mkdir -p /data /run/aral /usr/local/share/xray

# Xray core (VLESS / VMess / Trojan), static Go binary
RUN set -eux; \
    case "$TARGETARCH" in \
        arm64|aarch64) asset="Xray-linux-arm64-v8a.zip" ;; \
        *) asset="Xray-linux-64.zip" ;; \
    esac; \
    curl -fsSL --retry 3 -o /tmp/xray.zip \
        "https://github.com/XTLS/Xray-core/releases/download/${XRAY_VERSION}/${asset}"; \
    unzip -q -o /tmp/xray.zip -d /tmp/xray-extract; \
    install -m 0755 /tmp/xray-extract/xray /usr/local/bin/xray; \
    for f in geoip.dat geosite.dat; do \
        [ -f "/tmp/xray-extract/$f" ] && install -m 0644 "/tmp/xray-extract/$f" "/usr/local/share/xray/$f" || true; \
    done; \
    rm -rf /tmp/xray.zip /tmp/xray-extract; \
    xray version

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN sed -i 's/\r$//' entrypoint.sh healthcheck.sh start.sh nginx.conf.template ws.inc \
    && chmod +x entrypoint.sh healthcheck.sh start.sh \
    && cp ws.inc /etc/nginx/ws.inc

EXPOSE 443 2053 2058 2083 8443 8080 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD ["/app/healthcheck.sh"]

ENTRYPOINT ["/app/entrypoint.sh"]
