FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ARAL_DATA_DIR=/data \
    PORT=8080

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 aral \
    && mkdir -p /data \
    && chown aral:aral /data

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY . .
RUN chmod +x start.sh healthcheck.sh

USER aral
EXPOSE 8080 8000

# Note: no docker VOLUME here. Railway rejects it; mount a Railway Volume at /data instead.
# For plain Docker, use: docker run -v aral_data:/data ...

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 CMD ["/app/healthcheck.sh"]

ENTRYPOINT ["/app/start.sh"]
