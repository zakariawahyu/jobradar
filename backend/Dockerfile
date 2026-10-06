# JobRadar platform backend — FastAPI + crawler (jobradar).
#
# The build context is the REPOSITORY ROOT (not this folder), because the API
# imports the shared ``jobradar`` package and seeds per-user workspaces from
# ``config/``:
#
#   docker build -f backend/Dockerfile -t jobradar-api .
#
# Run it against a database with:
#
#   docker run --rm -p 8000:8000 \
#     -e DATABASE_URL="postgresql+asyncpg://user:pass@host:5432/db" \
#     -e JWT_SECRET="<long-random-string>" \
#     -v jobradar_data:/app/data \
#     jobradar-api

FROM python:3.11-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first, so code edits do not invalidate the pip layer.
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

# Application code: the API, the shared crawler package, and the config seeds
# (profile.yaml + sources.yaml) that each user's workspace is created from.
COPY backend/ backend/
COPY jobradar/ jobradar/
COPY config/ config/

# Per-user workspaces / HTTP cache / SQLite fallback live here. Kept as a
# directory (mounted as a volume in production) so data survives restarts.
RUN mkdir -p /app/data

ENV DATABASE_URL="sqlite+aiosqlite:////app/data/platform.db" \
    DATA_DIR=/app/data \
    CONFIG_DIR=/app/config \
    WORKER_ENABLED=true

# Run as a non-root user; make the writable data dir belong to it.
RUN useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8000"]
