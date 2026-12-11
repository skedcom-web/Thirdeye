# Throwaway migrator image: read-only Turso export + verification.
# Not part of the application image. Build and run from the repo root:
#   docker build -t thirdeye-migrator:local -f tools/migration/Dockerfile tools/migration
#   (see Docs/ThirdEye_Stage1_Migration_Plan_rev3.md, section 4, for the run command)
ARG PYTHON_IMAGE=python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
FROM ${PYTHON_IMAGE}
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
# Versions pinned to the same resolution as the app's requirements.lock.
RUN pip install \
      libsql-client==0.3.1 aiohttp==3.14.5 aiohappyeyeballs==2.7.1 aiosignal==1.4.0 \
      attrs==26.1.0 frozenlist==1.8.0 multidict==7.2.1 propcache==0.5.4 yarl==1.25.1 idna==3.22 \
      typing_extensions==4.16.0
RUN groupadd --system --gid 10001 migrator \
 && useradd --system --uid 10001 --gid migrator --create-home migrator \
 && mkdir -p /staging && chown migrator:migrator /staging
WORKDIR /tool
COPY turso_export.py ./
USER migrator
ENTRYPOINT ["python", "/tool/turso_export.py"]
