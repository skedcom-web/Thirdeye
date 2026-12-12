# syntax=docker/dockerfile:1
#
# Third Eye application image. One image, two roles: the web app (default
# CMD) and the extraction agent (compose overrides the command).
#
# Base pinned by digest for reproducible rebuilds: python:3.12-slim-bookworm,
# matching the Python 3.12.10 the Stage 1 baseline tests ran on.
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# ---------------------------------------------------------------------------
# builder: resolve and build wheels from the pinned lock file only
# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
WORKDIR /build
COPY requirements.lock ./
RUN pip wheel --wheel-dir /wheels -r requirements.lock

# ---------------------------------------------------------------------------
# runtime: wheels + application code + Tesseract (English and Tamil)
# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
        tesseract-ocr tesseract-ocr-eng tesseract-ocr-tam \
 && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    THIRDEYE_DATA_DIR=/data \
    THIRDEYE_TESSDATA_DIR=/usr/share/tesseract-ocr/5/tessdata \
    THIRDEYE_ENV=development

COPY --from=builder /wheels /wheels
COPY requirements.lock /tmp/requirements.lock
# pytest is a test tool: kept out of the runtime image, added by the `test` target.
RUN grep -viE '^(pytest|pluggy|iniconfig)==' /tmp/requirements.lock > /tmp/runtime.lock \
 && pip install --no-index --find-links /wheels -r /tmp/runtime.lock \
 && rm -rf /wheels /tmp/requirements.lock /tmp/runtime.lock

# Non-root user. Code is owned by root (read-only to the app); only /data is
# writable, and that is where the persistent volume is mounted.
RUN groupadd --system --gid 10001 thirdeye \
 && useradd --system --uid 10001 --gid thirdeye --home-dir /home/thirdeye --create-home thirdeye \
 && mkdir -p /data && chown thirdeye:thirdeye /data

WORKDIR /app
COPY goengine ./goengine
COPY pyproject.toml README.md ./

USER thirdeye
VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"]

# Exec form so SIGTERM reaches uvicorn directly for a graceful shutdown.
# One worker on purpose: the in-process background jobs assume a single process.
CMD ["uvicorn", "goengine.workbench.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]

# ---------------------------------------------------------------------------
# migrate: the same code, run as a one-off schema-migration / seed step
# (MilesWeb manual 8.1: never on every app start). Image thirdeye-migrate.
# ---------------------------------------------------------------------------
FROM runtime AS migrate
ENTRYPOINT ["python", "-m", "goengine.migrations"]
CMD ["status"]

# ---------------------------------------------------------------------------
# test: runtime + pytest + the test suite (never shipped)
# ---------------------------------------------------------------------------
FROM runtime AS test
USER root
COPY requirements.lock /tmp/requirements.lock
RUN grep -iE '^(pytest|pluggy|iniconfig)==' /tmp/requirements.lock > /tmp/test.lock \
 && pip install -r /tmp/test.lock && rm -f /tmp/requirements.lock /tmp/test.lock
COPY tests ./tests
RUN chown -R thirdeye:thirdeye /app/tests
USER thirdeye
ENV THIRDEYE_DATA_DIR=/tmp/thirdeye-test-data
# Needs THIRDEYE_TEST_ADMIN_DATABASE_URL (a disposable PostgreSQL: compose test-db).
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rfEs"]

# Default build target is the runtime image.
FROM runtime AS default
