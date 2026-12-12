# Throwaway Turso -> PostgreSQL migrator image (thirdeye-turso-migrator).
# Not part of the application image. Build from the REPOSITORY ROOT:
#   docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile turso-migration build turso-migrator
# It contains: the read-only Turso exporter/inventory (libsql-client), the
# PostgreSQL loader/reconciler (psycopg), and goengine (only to check the
# destination schema version). It runs only after Sitha approves the exact command.
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
COPY tools/migration/requirements.migrator.lock /tmp/req.lock
RUN pip install -r /tmp/req.lock && rm /tmp/req.lock
RUN groupadd --system --gid 10001 migrator \
 && useradd --system --uid 10001 --gid migrator --create-home migrator \
 && mkdir -p /staging && chown migrator:migrator /staging
WORKDIR /tool
COPY goengine/__init__.py /tool/goengine/__init__.py
COPY goengine/migrations /tool/goengine/migrations
COPY tools/migration/turso_export.py tools/migration/pg_load.py /tool/
ENV PYTHONPATH=/tool
USER migrator
ENTRYPOINT ["python"]
CMD ["/tool/turso_export.py", "--help"]
