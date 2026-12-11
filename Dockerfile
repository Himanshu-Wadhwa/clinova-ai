# Clinova AI - Phase 0 container definition.
#
# This file is NOT built or run during Phase 0 verification (no image pulls).
# It exists so the release path in Phase 4 has a reviewed artifact to start from,
# and so onboarding docs can describe one runtime instead of two.
#
# Build (later, when you want it):
#   docker build -t clinova-ai:phase0 .
#   docker run --rm -p 8000:8000 --env-file .env clinova-ai:phase0
#
# Phase 0 is `APP_MODE=fixture`, so the image needs no DATABASE_URL and no
# provider credentials. The pgvector service lives in compose.yaml for Phase 1.

FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/clinova

# Install dependencies from the exported lockfile first so the layer is reused
# whenever only application code changes.
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Only the runtime surface is copied; tests, docs, evals and scripts stay out of
# the image (see .dockerignore).
COPY pyproject.toml README.md ./
COPY app ./app
COPY fixtures ./fixtures
COPY migrations ./migrations

# Never run as root inside the container.
RUN useradd --create-home --uid 10001 clinova && chown -R clinova:clinova /srv/clinova
USER clinova

EXPOSE 8000

# /health/live is the container healthcheck; it must stay cheap and dependency-free.
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health/live',timeout=2).status==200 else 1)"]

CMD ["python", "-m", "uvicorn", "app.api:app", "--host", "0.0.0.0", "--port", "8000"]
