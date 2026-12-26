# TSC Mod Manager central hub — standalone image.
#
# Build from the repository root:
#   docker build -f hub/Dockerfile -t tscmod-hub:local-test .
#
# The image contains only the hub package, its static UI and the two manager
# files the hub is allowed to import. It never contains a database, uploaded
# package, inspect/, key or .env file.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TSCMM_HUB_DATA_DIR=/data \
    TSCMM_HUB_HOST=0.0.0.0 \
    TSCMM_HUB_PORT=8080

# TrueNAS/HexOS apps user/group is 568:568. The compose file can override the
# runtime identity with PUID/PGID; the data volume must be writable by it.
RUN groupadd --gid 568 hub \
    && useradd --uid 568 --gid 568 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin hub \
    && mkdir -p /data \
    && chown 568:568 /data \
    && chmod 770 /data

WORKDIR /app

# Explicit copy: only the hub package plus the shared parser and version file.
COPY --chown=568:568 tscmod/__init__.py tscmod/localisation.py tscmod/
COPY --chown=568:568 hub/ hub/

USER hub

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3).status == 200 else 1)"]

CMD ["python", "-m", "hub.server"]
