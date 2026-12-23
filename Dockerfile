# Production image: API, scheduled-job worker and encrypted backups.
FROM python:3.11-slim-bookworm AS builder

WORKDIR /app
COPY requirements.lock .
RUN python -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r requirements.lock

FROM python:3.11-slim-bookworm

# pg_dump must not be older than the PostgreSQL 16 server, and Debian 12 ships 15.
RUN apt-get update \
    && apt-get install -y --no-install-recommends age ca-certificates curl postgresql-common \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install -y --no-install-recommends postgresql-client-16 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

ARG GIT_SHA
ARG BUILD_TIMESTAMP
ARG APP_VERSION=0.2.0
RUN test "${#GIT_SHA}" -eq 40 && test -n "$BUILD_TIMESTAMP"
ENV COMPOUNDOS_GIT_SHA=$GIT_SHA COMPOUNDOS_BUILD_TIMESTAMP=$BUILD_TIMESTAMP COMPOUNDOS_APP_VERSION=$APP_VERSION
LABEL org.opencontainers.image.revision=$GIT_SHA org.opencontainers.image.created=$BUILD_TIMESTAMP org.opencontainers.image.version=$APP_VERSION
COPY apps ./apps
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini
COPY scripts/entrypoint.sh ./scripts/entrypoint.sh

# The backups folder is created here so a new volume belongs to this user.
RUN useradd --create-home --uid 10001 app && install -d -o app -g app -m 0700 /app/backups
USER app

# Production defaults
ENV ENVIRONMENT=production
ENV HOST=0.0.0.0
ENV PORT=8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

EXPOSE 8000

# Starts uvicorn. Migrates first only with COMPOUNDOS_RUN_MIGRATIONS=1.
ENTRYPOINT ["/bin/sh", "scripts/entrypoint.sh"]
