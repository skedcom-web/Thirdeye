# Third Eye Stage 1: discovery report and Docker change plan

Dec 11, 2026 · @Sitha

**Revision 2.** This version replaces the first draft. Sitha asked for a full infrastructure cleanup and a Docker-first transformation, not only a local Docker wrapper. Status: still read-only. Nothing has been deleted, edited, built, pushed or deployed. Execution waits for Sitha's approval of this revision.

## 1. Goal and boundaries

The end state is a clean, maintainable Third Eye whose **only** supported deployment and runtime is Docker Compose. The same versioned image runs locally now and on a MilesWeb Ubuntu VPS later. Every managed hosting or database integration is removed, along with code and configuration that only existed for those platforms. Product behaviour, routes, data model, UI, auth/RBAC and evidence safeguards stay as they are. No UI work, no MilesWeb deploy, no push.

## 2. Baseline

- **Source inspected:** the copy in the project's shared Thirdeye folder. It has **no .git folder**, no `data/` folder and no `vendor/` folder. The live repository (with git history and any local data) is presumably the Thirdeye folder on Sitha's computer, which was offline. Recording branch, HEAD and `git status` there is execution step 1.
- **Stack:** Python >= 3.11 (Render pinned 3.11.9), FastAPI + Jinja2, package `goengine`, CLI `thirdeye`. 136 route handlers (54 public/workbench, 77 operations, 5 agent API). 51 test files.
- **Tests:** 815 passed, 1 skipped, 1 failed earlier today on this copy (Python 3.13, no Tesseract; the failure is `test_healthy_system_has_no_alerts`, which needs Tesseract). To be re-recorded on the live repo before any change.
- **Firebase/Firestore:** **absent**. No SDK, import, config, credential or URL anywhere. Only three README lines describe it as a planned future step. Nothing to remove except those lines.

## 3. Cleanup inventory

### 3.1 Will be deleted

| Item | Why it is obsolete | Proof required before deletion |
| --- | --- | --- |
| `render.yaml` | Render web service + disk manifest | No other file reads it |
| `Procfile` | Render/Heroku-style start command | Same |
| `main.py` | FastAPI Cloud entry point (a second hosting platform). Unreachable from app and CLI | Import graph: no importer (verified on this copy) |
| `goengine/turso_db.py` | Turso/libSQL compatibility shim | No import remains after `db.py` change; full test run green |
| `tests/test_turso_db.py`, `tests/test_db_write_blocked_recovery.py` | Test only the removed shim and Turso's "writes blocked" error | Same |
| Turso branch in `db.connect()` and the `WriteBlocked` handling in `db._tolerate_write_blocked` | Remote DB selection; boot-time workaround for a Turso quota outage | `connect()` always opens SQLite; wrapper becomes a direct call |
| `goengine/seed_tn.py` | Stand-alone script, imported by nothing, duplicates `db._seed_tamil_nadu()` (which runs on every boot) and hard-codes `data/thirdeye.db` | Import graph: no importer; not mentioned in README or CLI |
| `libsql-client` (and its `aiohttp` use) | Only used by `turso_db.py` | `pip check` and import scan in the built image |
| `fastapi[standard]` extra | Only existed to give FastAPI Cloud its `fastapi` CLI | App starts with plain `fastapi` + `uvicorn[standard]` |
| `pytest` in runtime requirements | Test tool shipped to production | Moved to a dev group, not removed from testing |
| `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `PORT`, `PYTHON_VERSION` | Render/Turso-only variables | No reader left in code |
| Unreferenced helpers: `certification.sources.certified_count`, `db.transaction`, `operations.agent_auth.get_key`, `operations.auth.PermissionDenied` | Defined, never called anywhere (code or tests) | vulture + grep, then full test run |
| Hosted-runtime instructions in README (Render, FastAPI Cloud, Turso, Firebase "next step") | Inaccurate once Docker is the only runtime | Moved to a short history section, not left as instructions |

### 3.2 Will be replaced

| Current | Replacement |
| --- | --- |
| Render / FastAPI Cloud hosting | `Dockerfile` + `compose.yaml` (sole supported runtime) |
| Turso remote database | Local SQLite at `/data/thirdeye.db` on a persistent volume (existing data-access layer unchanged) |
| Render persistent disk at `/var/lib/thirdeye` | Persistent Docker storage mounted at the same in-container path |
| Two drifting dependency lists (`requirements.txt` vs `pyproject.toml`, which disagree on optional PDF/OCR packages) | `pyproject.toml` as the single source of truth + a pinned lock file (`requirements.lock`) used by the image. `requirements.txt` removed or generated from the lock |
| `vendor/tessdata` (referenced, never shipped) | Debian `tesseract-ocr-eng` + `tesseract-ocr-tam` packs in the image; `THIRDEYE_TESSDATA_DIR` points at them |
| Env vars scattered across Render settings, code and README | One documented `.env.example`; compose reads `.env`; nothing secret in the image |
| `--server-url` help text `https://thirdeye-xyz.onrender.com` | `http://localhost:8000` |
| Render-specific reasoning in docstrings (`agent_auth.ensure_key`, `app._bootstrap_*`, `repository.py`, `schema_document_blobs.sql`, `operations/jobs.py`, `network_diagnostics.py`) | Factual, platform-neutral comments. Behaviour unchanged |
| Login-only `/api/health` as the only health route | New unauthenticated `GET /healthz` (DB `SELECT 1` + data dir writable, returns ok/error only) for container health checks. `/api/health` stays |

### 3.3 Will be retained, and why

| Item | Reason |
| --- | --- |
| Local extraction agent (`agent-daemon`, `sync`, `/api/agent/*`, agent keys) | It is the **only** acquisition path today. It becomes a Compose service from the same image |
| `document_blobs` table (PDF bytes also stored in SQLite) | Was added for Render, but it is now part of the evidence-retention path and the data model. Removing it is a data-model change; listed as a decision for a later stage |
| EmailJS integration | Optional, off until an admin enters keys in the UI. Removing it would remove a feature |
| Google Fonts links in templates | Browser-side only, pages fall back to system fonts offline. Vendoring fonts is UI work, deferred |
| google.com / wikipedia.org control targets in network diagnostics | Part of a diagnostic feature |
| `THIRDEYE_PROXY` | Optional egress proxy, may be needed on a VPS |
| Approved-host allowlist, blocked hosts, redirect checks, crawl delay, timeouts, 100 MB cap | Product safeguards |
| Similarly named modules (`benchmark.py` vs `certification/benchmark.py`, `review.py` vs `operations/review.py`, `failures`, `sources`, `network_diagnosis` vs `network_diagnostics`) | Checked: each is a distinct layer that builds on the other, not a duplicate |
| Helpers used only by tests (`acquisition.redownload`, `calibration.calibration_for_run`, `auth.purge_expired_sessions`, `departments.get_department`) | Tested public API; removing them would drop test coverage, not dead weight |
| All 53 templates, `theme.css`, `theme.js` | Every template is referenced by a route |
| `goengine/benchmark.py`, `sampledata.py` | Phase 1 regression harness and test fixtures |
| Historical README content | Kept in a clearly labelled "Project history" section, separate from setup instructions |

Audit method: an AST import graph from the web app and CLI entry points, vulture (dead functions), deptry (declared vs imported packages), template-reference scan, and manual reading of every similarly named module. It will be re-run on the live repository, since that may differ from this copy.

## 4. Existing data: inventory and migration strategy

**What exists, as far as the code shows.** Production ran on Turso: a 2026-09-28 outage note in `db.py` describes Turso blocking writes on the live database, so a real production dataset almost certainly exists there. It holds all tables, including audit history and `document_blobs` (the durable PDF bytes). The Render disk only held scratch copies. The **local agent's data folder** on Sitha's computer is a second real dataset: the originally downloaded PDFs and the agent's own SQLite, including its `agent_synced_at` sync state.

**What could not be checked.** Whether that Turso database still exists, its size and row counts. That needs Sitha's authorization and a **read-only** Turso token. Nothing in this pass connected to it.

**Migration plan (only after authorization):**

1. Sitha creates a read-only token (`turso db tokens create <db> --read-only`) and shares the URL and token for this step only.
2. Inventory: per-table row counts, max IDs, count and total bytes of `document_blobs`, latest audit timestamp. Shared with Sitha before export.
3. Export with the Turso CLI (`turso db shell <db> .dump`) or a one-off export script that uses `libsql-client`, run **before** that dependency is removed, in a throwaway container, never in the app image. Output: one SQLite file built by the app's own schema, with original primary keys, timestamps, hashes, relationships and audit rows unchanged.
4. Verify: identical row counts and max IDs per table; `PRAGMA integrity_check` and `foreign_key_check` clean; SHA-256 of every `document_blobs` payload equals `documents.sha256`; every `documents` row has its bytes; audit log count and last entry match.
5. Materialize the document repository: write each blob to the content-addressed `documents/` path the app already uses, so disk and DB agree. Spot-check citizen PDF downloads.
6. Agent data: copy Sitha's existing agent data folder into the agent volume unchanged (after a backup), so the agent keeps its archive and sync state.
7. Keep the raw export and a backup outside the volume. Turso is never written to and stays as it is until Sitha decides to retire it.

**If Sitha says there is no production data to keep**, or does not authorize access, the report will say so plainly, the app starts on a fresh database seeded by its own `init_db()`, and verification uses a controlled dataset from `sampledata.py`. No migration evidence will be claimed.

## 5. Docker architecture

**Image** (one image, two roles):

- Base `python:3.11-slim-bookworm`, pinned by digest. Python 3.11 matches the previous production runtime; the full test suite runs inside the image to confirm it.
- Multi-stage build: wheels built in a builder stage from `requirements.lock`; the runtime stage gets only the wheels, the `goengine` package and apt packages `tesseract-ocr`, `tesseract-ocr-eng`, `tesseract-ocr-tam`.
- Non-root user (uid 10001). Writable only at `/data`. Code is read-only to that user.
- Labels and tags: `thirdeye:<version>-<git sha>` plus `thirdeye:<version>`. The same tag runs locally and on the VPS; it moves by `docker save`/`load` or a private registry later.
- `ENTRYPOINT` with exec form so signals reach the process; `CMD uvicorn goengine.workbench.app:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers`. One worker is deliberate: SQLite plus in-process background threads.
- No secrets, `.env`, data, tests or `.git` in the image (`.dockerignore`). A separate `test` build target adds pytest for in-image test runs.

**Compose:**

- `compose.yaml` (shared base): service `thirdeye` (web) and service `agent` (`thirdeye agent-daemon --daemon --idle-exit-after 0 --server-url http://thirdeye:8000`, starts after web is healthy). Health check calls `/healthz`. `restart: unless-stopped`, `stop_grace_period: 30s`, log rotation on the default json driver so `docker compose logs` works.
- Storage: `${THIRDEYE_DATA_ROOT:-./data}/server` mounted at `/data` for web, `.../agent` for the agent. Locally that is a folder next to the repo you can see and back up; on the VPS it becomes e.g. `/srv/thirdeye/data`. Never removed by `down`.
- `compose.local.yaml`: publishes `127.0.0.1:8000:8000` only (not on the LAN), `THIRDEYE_ENV=development`.
- `compose.prod.yaml` (written now, not used): image pulled by tag instead of built, `THIRDEYE_ENV=production` (Secure cookies), port bound for a reverse proxy, secrets file with 600 permissions outside the repo. TLS and the proxy are a MilesWeb-stage decision.
- Configuration: all settings through environment variables listed in `.env.example`; the only secret needed locally is the agent bootstrap key, generated once.

**Backups:** a documented `docker compose exec thirdeye thirdeye ...`-style procedure using SQLite's online backup API (safe with WAL) plus a copy of `documents/`, and a restore procedure tested on a disposable copy. No new backup service.

## 6. Execution order

1. On Sitha's machine: record git state, create branch `stage1-docker` (no push), baseline tests.
2. If authorized: Turso inventory, export and verification (section 4) while the export tooling still exists.
3. Add Docker files, `/healthz`, `.env.example`, lock file; build; run tests in the image.
4. Remove obsolete items in section 3.1 one group at a time, running the full test suite after each group.
5. Load migrated or controlled data into the volume; persistence and workflow checks.
6. README rewrite: Docker-only setup, operations, backup/restore, project history section.
7. Clean-clone rebuild, start, hand the verified URL to Sitha.

## 7. Test and acceptance gates

Each gate is reported pass/fail with evidence; none is marked done by assumption.

1. **Baseline recorded:** git state, exact test counts on the live repo.
2. **Regression:** full suite inside the image, exact counts; every difference from baseline explained as pre-existing or migration-caused. Expect the Tesseract-dependent test to pass now; tests removed with Turso are listed by name.
3. **No managed infrastructure:** grep shows no `turso`, `libsql`, `TURSO_`, `onrender`, `render.yaml`, `fastapi cloud`, `firebase` in active code or config; `pip list` in the image has no libsql; the app starts with networking limited to TN sources only.
4. **OCR:** `tesseract --list-langs` lists `eng` and `tam`; the app's OCR path reads an English and a Tamil page.
5. **Workflows:** login/logout and roles; source registry; crawler and acquisition through the agent container against an approved source; download, SHA-256 and dedup; extraction and canonical GO identity; review/approve/reject/correct; publication and citizen pages, PDF downloads; audit log; dashboards and diagnostics.
6. **Persistence:** a controlled record and document survive `restart`, `up --force-recreate`, rebuild + `up`, and `down` + `up` (never `down -v`); row counts and file hashes identical each time.
7. **Data migration (if authorized):** all checks in section 4 step 4 pass.
8. **Backup/restore:** restored copy matches source counts and hashes.
9. **Security:** no secrets in image layers (`docker history`, inspect); port bound to 127.0.0.1; cookies work over http locally; no reload/debug mode; access controls unchanged.
10. **Clean clone:** fresh clone + documented commands produces a working app.
11. **Owner acceptance:** Sitha logs in at the verified localhost URL and works through the checklist. Stage 1 is accepted only on Sitha's explicit yes.

## 8. What execution needs from Sitha

- Approval of this revised plan.
- Your computer online with the Claude desktop app open and **Docker Desktop installed and running**.
- Access to the Thirdeye folder with the live repository, approved when the prompt appears. Building and running happens there.
- **For production data:** a yes to read Turso, plus a read-only Turso URL and token, and the location of the local agent's data folder. Or a clear statement that there is no production data to keep.
- No new passwords: the existing `/setup` page creates the first admin, or a migrated database keeps your existing accounts.
