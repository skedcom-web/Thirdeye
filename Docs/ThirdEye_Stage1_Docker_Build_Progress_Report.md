> Superseded on 11 Dec 2026 by ThirdEye_Stage1_PostgreSQL_Architecture_and_Migration_Plan_rev4.md: the SQLite target is replaced by PostgreSQL. Kept for history.

# Third Eye Stage 1 — Docker build progress report

_11 December 2026 · built on Sitha's laptop in `D:\Projects\Thirdeye`, local branch `stage1-docker` (not pushed) · authoritative plan: `ThirdEye_Stage1_Migration_Plan_rev3.md` (rev 3.1)_

## 1. Summary

The Docker foundation is in place and running at **http://127.0.0.1:8000**, on an **empty development database** that the app seeded itself. No production data has been loaded and nothing has connected to Turso.

- The full test suite passes inside the image: **819 passed, 0 failed, 0 skipped**.
- Tesseract English and Tamil OCR are installed and listed in the image.
- The persistence check passed: a container restart, a forced recreate, and `down`/`up`.

Everything added is additive. Nothing was deleted. Render, FastAPI Cloud and Turso files and code are untouched, and they stay until Sitha approves the cleanup.

## 2. What was added or changed

| File | Purpose |
|---|---|
| `Dockerfile` | Multi-stage build. Base is `python:3.12-slim-bookworm`, pinned by digest `sha256:44cf1793…3e8c64`. The builder makes wheels from `requirements.lock`. The runtime adds `tesseract-ocr`, `tesseract-ocr-eng` and `tesseract-ocr-tam`, and sets `THIRDEYE_TESSDATA_DIR=/usr/share/tesseract-ocr/5/tessdata` and `THIRDEYE_DATA_DIR=/data`. It runs as non-root uid 10001; only `/data` is writable. The command is exec-form `uvicorn goengine.workbench.app:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers`. A HEALTHCHECK calls `/healthz`. A separate `test` target adds pytest and the tests, and is never shipped. |
| `requirements.lock` | Fully pinned dependency set (78 packages), resolved from `requirements.txt` in a clean `python:3.12-slim-bookworm` container. pytest, pluggy and iniconfig are installed only in the `test` target. |
| `.dockerignore` | Keeps `.git`, `.env`, `data/`, `*.db`, `Docs/`, `tools/` and the hosting files out of images. |
| `compose.yaml` | Shared base. Service `thirdeye` (web) has a healthcheck on `/healthz`, `restart: unless-stopped`, `stop_grace_period: 30s`, and json-file logs rotated at 10 MB × 5. It mounts `${THIRDEYE_DATA_ROOT:-./data}/server` → `/data`. Service `agent` uses the same image and runs `python -m goengine.cli agent-daemon --daemon --idle-exit-after 0 --server-url http://thirdeye:8000` with `${THIRDEYE_DATA_ROOT}/agent` → `/data`. It is behind the compose profile **`agent`**, so it starts only on demand (Sitha operates the agent manually). The web app receives the same key as `THIRDEYE_BOOTSTRAP_AGENT_KEY`. |
| `compose.local.yaml` | Publishes `127.0.0.1:${THIRDEYE_PORT:-8000}:8000` only, so the app is not reachable from the LAN. Sets `THIRDEYE_ENV=development`. Port 8000 was free; the other projects' containers use 4200–9380, but not 8000. |
| `compose.prod.yaml` | Skeleton for the later MilesWeb stage; not used now. It runs a pre-built image tag, sets `THIRDEYE_ENV=production`, and binds to 127.0.0.1 behind a reverse proxy. |
| `.env.example` | Sanitized, documented settings: data root, port, image tag, the agent key (a secret, blank in the example), proxy, and optional first-run admin. |
| `.env` (local only, git-ignored) | Created from the example with a freshly generated random agent key. The key was never printed. |
| `.gitignore` | Added `.env`. `data/` was already ignored. |
| `goengine/workbench/app.py` | New unauthenticated `GET /healthz`. It opens the database **read-only** (so a missing or detached volume cannot "heal" into an empty database), checks that the schema exists, and checks the data folder is writable. It returns `{"status":"ok"}` with 200, or `{"status":"error"}` with 503 and no other detail. `/api/health` (login-only) is unchanged. |
| `tests/test_healthz.py` | Two tests: ok without login, and error without detail when the data folder is gone. |
| `tools/migration/turso_export.py`, `Dockerfile`, `test_turso_export.py` | The read-only Turso export, manifest and verification tool, in its own throwaway image (`thirdeye-migrator`). It has **not been run against Turso**. Details in section 6. |
| `Docs/` | All Stage 1 documents, now tracked in git on this branch. |

## 3. Build results

| Image | Size | Notes |
|---|---|---|
| `thirdeye:local` (runtime) | 1.37 GB | Python 3.12.16, Tesseract 5.3.0, user `thirdeye` (10001); `/app` holds only `goengine/`, `pyproject.toml` and `README.md`; pytest not installed |
| `thirdeye:local-test` | 1.38 GB | runtime + pytest + `tests/` |
| `thirdeye-migrator:local` | small | Python + `libsql-client==0.3.1` + the export script |

**About the image size:** `pymupdf>=1.24` currently resolves to pymupdf 2.2, which pulls in `pymupdf4llm`, `onnxruntime`, `numpy` and even Sphinx. That is where most of the 1.37 GB comes from. The resolved versions were kept as-is, because changing dependency versions is not part of Stage 1. Pinning pymupdf lower is an option for a later, separately approved change.

**Image hygiene:** `docker history` shows no build step that refers to Turso, tokens, `.env` or passwords.

## 4. Test results

| Run | Passed | Failed | Skipped | Notes |
|---|---|---|---|---|
| Baseline, Windows, Python 3.12.10, no Tesseract | 815 | 1 | 1 | The failure (`test_healthy_system_has_no_alerts`) and the skip were both caused by the missing Tesseract |
| **In the image (`thirdeye:local-test`), Python 3.12.16, Tesseract 5.3.0** | **819** | **0** | **0** | 13 min 45 s |

The difference from the baseline is fully explained:
- the previously failing Tesseract health test now passes (+1);
- the previously skipped OCR test now runs and passes (+1);
- the two new `/healthz` tests pass (+2).

The one warning is Starlette's existing deprecation notice about the httpx test client.

**Migration tool rehearsal tests** (`tools/migration/test_turso_export.py`, run on Windows against a local SQLite source built by the app's own offline pipeline): **9 passed**. They prove that:
- the export copies every table identically, including rowids, indexes, triggers and AUTOINCREMENT high-water marks;
- every document blob matches `documents.sha256`;
- the manifest contains no usernames or PDF bytes;
- outputs are never overwritten;
- two exports produce identical manifests;
- a tampered blob is detected and named by document ID;
- installing the copy clears login sessions as intended;
- the app's own startup `init_db()` on the installed copy changes no migrated row;
- only SELECT statements can reach the source;
- a Turso token without the read-only claim is refused.

## 5. OCR check

```
$ docker run --rm thirdeye:local tesseract --list-langs
List of available languages in "/usr/share/tesseract-ocr/5/tessdata/" (3):
eng
osd
tam
```

The OCR tests in the suite (including the previously skipped one) pass in the image.

## 6. Running app and persistence

- **URL:** http://127.0.0.1:8000. It is reachable from the laptop only.
- **Checks:**
  - `/healthz` returns 200 `{"status":"ok"}`.
  - `/` returns 200, `/setup` 200 and `/orders` 200.
  - `/login` and `/api/health` redirect (303), as expected before an admin exists.
- **Logs:** clean startup, no errors (`docker compose logs thirdeye`).
- **Container status:** `thirdeye-thirdeye-1 Up (healthy)`.
- **Data location:** `D:\Projects\Thirdeye\data\server` (`thirdeye.db` and `documents\`). Git ignores it.

The empty database holds only the app's own seed data. When Sitha opens `/setup`, the app asks for the first admin account. I did not create one.

**Persistence check.** I wrote a marker file into `/data`, then recorded a fingerprint of every table's row count:

| Step | Tables | Rows | Count fingerprint | Marker |
|---|---|---|---|---|
| Before | 44 | 125 | `d3f99fa873d83785` | present |
| `docker compose restart thirdeye` | 44 | 125 | `d3f99fa873d83785` | present |
| `up -d --force-recreate thirdeye` | 44 | 125 | `d3f99fa873d83785` | present |
| `down` then `up -d` (never `-v`) | 44 | 125 | `d3f99fa873d83785` | present |

**Migration tool safety.** Run without credentials, the migrator refuses: `ERROR: set TURSO_RO_DATABASE_URL and TURSO_RO_AUTH_TOKEN (read-only), or pass --source-sqlite`. It also refuses any token whose claim is not `"a":"ro"`. It needs the read-only token file before it can do anything.

## 7. Not done, and why

| Item | Status |
|---|---|
| Agent container start test | **Not run.** An attempt to start it briefly for a connection check was blocked by this session's permission safeguards, consistent with Sitha operating the agent manually. The service definition and the shared-key wiring are in place. Sitha can start it with `docker compose -f compose.yaml -f compose.local.yaml --profile agent up -d agent`. |
| Rebuild-then-up persistence step | Not repeated separately. The image was built once; the data folder is a host bind mount, which is independent of the image. |
| Production data | Not loaded. This waits for the Turso database name and host, and the read-only token file. |
| Cleanup (Render, FastAPI Cloud, Turso code, libsql-client in the app) | Not started. This waits for successful reconciliation and Sitha's approval. |
| Push | Not done. The `stage1-docker` branch is local only. |

## 8. Commands for Sitha

Start or update:
```powershell
docker compose -f compose.yaml -f compose.local.yaml up -d
```

Logs:
```powershell
docker compose -f compose.yaml -f compose.local.yaml logs -f thirdeye
```

Stop (data is kept):
```powershell
docker compose -f compose.yaml -f compose.local.yaml down
```

Run the agent when wanted:
```powershell
docker compose -f compose.yaml -f compose.local.yaml --profile agent up -d agent
```

Never use `down -v` as a routine command.

## 9. Next steps

1. Sitha provides the Turso database name and host, and saves the read-only token file (plan, section 4 step 1).
2. Before the first run, show Sitha the exact migrator command, which mounts the token file as an env file and writes to the `thirdeye-migration-staging` volume. Then run the export. The tool already contains the read-only checks.
3. Verify; install into a fresh `data/server` (the current empty development database would be moved aside first, with Sitha's OK); restart; reconcile again after the app's `init_db()`; run the functional checks; then Sitha's manual testing.
4. Present the cleanup inventory for approval.
