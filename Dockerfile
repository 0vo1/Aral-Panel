# ARAL Panel: FastAPI panel behind nginx in one Railway service (port 8080)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARAL_DATA_DIR=/data \
    PORT=8080 \
    ARAL_LISTEN_EXTRA_PORTS=""

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        nginx ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* /etc/nginx/sites-enabled/default /etc/nginx/conf.d/default.conf \
    && mkdir -p /data /run/aral

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN sed -i 's/\r$//' entrypoint.sh healthcheck.sh start.sh nginx.conf.template \
    && chmod +x entrypoint.sh healthcheck.sh start.sh

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 CMD ["/app/healthcheck.sh"]

ENTRYPOINT ["/app/entrypoint.sh"]
