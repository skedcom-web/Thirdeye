#!/bin/sh
# usage: run_replay.sh <output-name> [code-dir]   (no code-dir = code baked into thirdeye-app:local)
cd /d/Projects/Thirdeye
PW=$(grep '^POSTGRES_PASSWORD=' secrets/dev/test-db.env | cut -d= -f2-)
B="${RAW:-D:/Projects/Thirdeye/Docs/modernisation/BP05-core-intelligence-hardening/raw}"
if [ -n "$2" ]; then CODE="-v $2:/app/goengine:ro"; else CODE=""; fi
MSYS_NO_PATHCONV=1 docker run --rm --network thirdeye-test -e THIRDEYE_TEST_ADMIN_DATABASE_URL="postgresql://postgres:${PW}@test-db:5432/postgres" \
  -e PYTHONPATH=/app $CODE -v "D:/Projects/Thirdeye/tools:/tools:ro" -v "$B:/raw" --entrypoint python thirdeye-app:local \
  /tools/replay/replay.py /raw/${CORPUS:-corpus} /raw/$1 2>&1 | grep -v -i -E 'warn|postgresql://'
