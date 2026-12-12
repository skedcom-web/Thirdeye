# Third Eye — Stage 1 discovery and Turso migration preparation report

_11 December 2026. Prepared on Sitha's PC in `D:\Projects\Thirdeye`. This stage was read-only: no file in the repository was edited or deleted, nothing was committed or pushed, no branch was changed, no database was opened for writing, and no connection was made to Turso._

## 1. Decisions recorded

- **Documentation:** every report, plan, blueprint, audit, test, certification and release document is saved in `D:\Projects\Thirdeye\Docs`, as Markdown, and checked after saving.
- **Stage 1:** Option A was approved: move to Docker and **carry the production Turso data across**. Turso is not changed or deleted. Turso code stays until the migrated local app passes data reconciliation and functional tests. Only read-only credentials are used.

## 2. Docs folder and inventory of missing documents

`D:\Projects\Thirdeye\Docs` already existed but was **empty**. It was created at 11:59 today and is not tracked by git yet.

| Document | Where it was | Status now |
|---|---|---|
| `ThirdEye_Stage1_Docker_Infrastructure_Migration_Blueprint.md` (18,451 B) | `C:\Users\Sithanandham\Downloads` only | **Copied** to Docs; SHA-256 `4df8a4b7…f7336` matches the original |
| `Third-Eye-Discovery-Analysis.md` (4,029 B) | `C:\Users\Sithanandham\Downloads` only | **Copied** to Docs; SHA-256 `c2592922…cad5` matches the original |
| This report | new | Saved in Docs |
| Coordinator's Stage 1 document (expected SHA-256 `e894e40b…4393`) | its full text never reached this machine | **Pending**: send the text and it will be saved byte-for-byte |

The originals in Downloads were left in place. There are no other `.md`, `.docx` or `.pdf` reports in the repository apart from `README.md`. `D:\Projects\Thirdeye - Old Backup` is a code-only copy: it has no data, no reports and no `.git` history of its own beyond the copy.

## 3. Repository baseline

- Branch `main`, up to date with `origin/main` (`https://github.com/skedcom-web/Thirdeye.git`). The working tree is clean.
- HEAD `785bef4` fix: tolerate a Turso write-block so the app can still boot read-only. Before it: `b8d1ff2`, `9ef0e11`, `5fdc113`, `b126cf3` (deploy to FastAPI Cloud).
- Top level: `.claude/`, `goengine/` (1.33 MB), `tests/` (0.50 MB), `Docs/`, `main.py`, `Procfile`, `render.yaml`, `pyproject.toml`, `requirements.txt`, `README.md`, `.gitignore`, `.gitattributes`.
- `.gitignore` excludes `.venv/`, `__pycache__/`, `data/` (except `.gitkeep`), `vendor/tessdata/` and `.netlify/`.
- Present: `render.yaml`, `Procfile`, `main.py` (FastAPI Cloud entry point), `goengine/turso_db.py`, `goengine/seed_tn.py`.
- Missing: `data/`, `vendor/tessdata/`, `.env`, any Dockerfile or compose file, `.dockerignore`, `.github/`, and any `.bat`, `.ps1`, `.cmd` or `.sh` script.
- `.claude/launch.json` defines a `workbench` server: `.venv` Python, `goengine.cli --data-dir data/demo serve --port 8077`. Neither `.venv` nor `data/demo` exists.

### Hosting and remote dependencies found

| Item | Kind | Where |
|---|---|---|
| Render web service and 1 GB disk | Deployment only | `render.yaml`, `Procfile` |
| FastAPI Cloud | Deployment only (the latest deploy target) | `main.py`, `pyproject.toml` |
| Turso/libSQL | **Active runtime dependency** when `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are set | `goengine/db.py:194-236`, `goengine/turso_db.py`, `libsql-client` in both manifests; also referenced in `cli.py`, `repository.py`, `intelligence.py`, `operations/ocr_recovery.py`, `operations_routes.py`, 2 templates and 2 test files |
| `document_blobs` table | Stores PDF bytes **inside the database** (Turso in production) | `schema_document_blobs.sql`, `repository.py` |
| Agent sync to a hosted portal | Optional integration (`--server-url`, `THIRDEYE_AGENT_KEY`) | `cli.py` (`sync`, `agent-daemon`), `/api/agent/*` |
| Example Render URL `thirdeye-xyz.onrender.com` | Help text only | `cli.py:1645,1665` |
| Firebase/Firestore | **Not present**. The README mentions it only as a possible future activity | `README.md:27,629,679` |
| tn.gov.in portals | External public source the product needs | must stay reachable |

### Tools on this PC

Python 3.12.10 (only version installed). Docker Desktop 4.100.1 with Engine 29.9.3 (running, `desktop-linux` context) and Compose v5.7.1. **Tesseract is not installed** on Windows; it will be installed inside the image. The **Turso CLI is not installed**. Other projects' containers (the omg-* stacks) are running in Docker, so the Third Eye port must not clash with them.

## 4. Baseline tests

These ran in a throwaway virtualenv at `%TEMP%\thirdeye-baseline-venv`, with `THIRDEYE_DATA_DIR` pointing to a new empty `%TEMP%` folder and the `TURSO_*` variables unset.

**815 passed, 1 failed, 1 skipped, 0 errors** (5 min 35 s).

- FAILED `tests/test_operations_health.py::test_healthy_system_has_no_alerts`: an alert fires because Tesseract is not installed. This is a gap on this PC, not a code bug, and it should pass inside the Docker image.
- SKIPPED `tests/test_ocr_and_language.py:118`: Tesseract is not installed.
- 1 warning: Starlette's deprecation notice about the `httpx` test client.

## 5. Local extraction agent data: not found on this PC

What was searched:

- `THIRDEYE_DATA_DIR`, `THIRDEYE_AGENT_KEY`, and any `THIRDEYE*`, `TURSO*`, `LIBSQL*`, `RENDER*` or `FIREBASE*` variable, in the Process, User and Machine environments: **none set**.
- `D:\Projects\Thirdeye\data`: does not exist. `data/demo` does not exist either.
- Windows Scheduled Tasks mentioning thirdeye, goengine or agent-daemon: **none**. The Startup folder and HKCU Run key have no entries either.
- Running processes: no Third Eye agent is running.
- Files named `thirdeye.db*` on all of `D:\` and all of `C:\` (all user profiles; Windows, Program Files and ProgramData skipped): **none**. There is no `*.db` or `*.sqlite` file anywhere under `D:\Projects`.
- PowerShell and bash history: no `thirdeye run`, `sync` or `agent-daemon` command has ever been run here.
- Docker: no Third Eye container, image or volume.
- WSL: only Docker's own `docker-desktop` distribution.

**Conclusion:** the local agent has never run on this PC, or its data was removed before today. If it ran on another computer, that computer holds the agent's `thirdeye.db` and `documents\` folder in whatever `--data-dir` was used (the README's example is `localdata`).

**This is less critical than it sounds.** Every PDF the agent synced was also written into the `document_blobs` table on the server, and that table lives in Turso. A full Turso export therefore contains the document bytes for every synced document. Section 7 checks this: each `documents` row must have a matching blob whose SHA-256 equals `documents.sha256`.

## 6. Turso identification (no connection made)

- No `TURSO_*` variable exists on this PC, and there is no `.env` file.
- The repository contains no Turso host, `libsql://` URL or token. The only `libsql://` match is the URL-rewrite logic in `turso_db.py:205`.
- The production URL and token live in the hosting platform's environment settings: FastAPI Cloud (latest deploy) and possibly Render.
- **Still needed from you:** the Turso **database name** and its **host** (for example `thirdeye-<org>.turso.io`). Both are visible in the Turso dashboard or the FastAPI Cloud environment settings. These are not secrets.

### Expected schema

The code defines **44 tables**: agent_keys, agent_sync_log, audit_log, backlog_campaigns, calibration_snapshots, certification_benchmark_runs, certification_jobs, citizen_sessions, citizen_users, crawl_evidences, crawl_runs, departments, diagnostic_reports, discovered_documents, districts, document_blobs, document_categories, documents, download_log, engagement_events, escalations, extraction_failures, extraction_pages, extraction_requests, extractions, go_field_candidates, go_fields, go_record_revisions, go_records, golden_annotations, golden_documents, network_connectivity_tests, network_diagnostic_runs, ocr_pages, ocr_runs, saved_records, saved_searches, sessions, source_certifications, source_versions, sources, states, system_settings, users.

Protective triggers: `audit_log_no_update/no_delete`, `documents_immutable/no_delete`, `golden_*_no_delete`, `source_versions_no_update/no_delete`.

The live schema may differ. The export reads `sqlite_master` from Turso itself rather than assuming this list.

## 7. Migration procedure (prepared, not run)

**Important safety point:** the app's own `db.connect()` switches to Turso whenever `TURSO_DATABASE_URL` is set, and `init_db()` then **writes** (CREATE TABLE, ALTER TABLE, seed rows). The export must therefore **never** go through the app's connection code. It will be a separate script that only issues `SELECT` statements. It will also use different variable names, `TURSO_RO_DATABASE_URL` and `TURSO_RO_AUTH_TOKEN`, so the app can never pick them up by accident. A read-only token adds a second layer: Turso itself refuses any write.

1. **Snapshot the schema.** Copy every `sqlite_master` row (tables, indexes, triggers) verbatim into `schema_snapshot.sql`.
2. **Export.** Read each table with paged `SELECT * … ORDER BY rowid` and write it into a new local SQLite file, `turso_export_<UTC timestamp>.db`. Rows keep their original `id` and `rowid`, and timestamps are kept as stored text. Triggers are created **after** the data is loaded, so the immutability triggers do not block the import. `document_blobs` is read in small batches because of its size.
3. **Write a manifest** (`export_manifest.json` and `.md`) with, per table: the row count, MIN/MAX id, the SHA-256 of an ordered row dump, the earliest and latest timestamp columns, and foreign-key orphan counts (`documents`→`sources`, `go_records`→`documents`, `extractions`→`documents`, `document_blobs`→`documents`, `audit_log` coverage).
4. **Check the documents.** For every `documents` row, confirm a blob exists in `document_blobs`, that `byte_size` matches, and that `sha256(blob)` equals `documents.sha256`. Then write each blob to `documents\` at the row's `stored_path`, so the local file repository matches the database.
5. **Back up before use.** Copy the export `.db`, the manifest and the documents folder to a dated backup folder outside the repository, and take a SHA-256 of each. The working copy is a separate copy; the backup is never opened for writing.
6. **Reconcile.** Point the Docker app at a copy of the export (its `THIRDEYE_DATA_DIR` volume) and let `init_db()` run against **local SQLite** (it is idempotent). Then compare against the manifest: per-table counts and IDs, row hashes for immutable tables, all blob hashes, `PRAGMA integrity_check`, `PRAGMA foreign_key_check`, and spot checks through the UI (order pages, review queue, audit log, users and roles log in).
7. **Run the functional tests:** the full pytest suite inside the image (target 817/817 with Tesseract present), OCR checks in English and Tamil, a persistence test (restart, recreate, `down`/`up`), and your manual acceptance.
8. **Clean up only after steps 6–7 pass** and you approve. The final cleanup inventory would then be: `render.yaml`, `Procfile`, `main.py` (if FastAPI Cloud is retired), `turso_db.py`, the Turso branch in `db.py`, `libsql-client` in both manifests, `test_turso_db.py`, the Turso parts of `test_db_write_blocked_recovery.py`, the Render example URLs in `cli.py`, and the Turso and Render passages in the README and templates. Production Turso itself is never touched by this plan.

**Pending decision:** while the hosted app keeps running on Turso, new data can arrive after the export. Before the final switch, either freeze the hosted app (read-only or maintenance mode) or re-run the export and reconcile again.

## 8. Credentials needed, and how to supply them securely

**Required:** one **read-only** Turso database token for the production database, plus that database's URL. Nothing else: no write token, no platform API token, and no Turso account login for me.

**How to create it** (you do this yourself):

- In the Turso dashboard, open the database → *Create Token* → choose **Read-Only** and an expiry of about 7 days.
- Or, with the Turso CLI: `turso db tokens create <db-name> --read-only --expiration 7d`

**How to store it locally** (do not paste it into chat):

1. Create the folder `C:\Users\Sithanandham\.thirdeye-secrets` (outside the repository, so git can never see it).
2. In Notepad, create `turso-readonly.env` in that folder with two lines:
   ```
   TURSO_RO_DATABASE_URL=libsql://<db-name>-<org>.turso.io
   TURSO_RO_AUTH_TOKEN=<paste the read-only token here>
   ```
3. Restrict the file to your account:
   ```powershell
   icacls "$env:USERPROFILE\.thirdeye-secrets\turso-readonly.env" /inheritance:r /grant:r "$($env:USERNAME):(R,W)"
   ```
4. Tell me only that the file is in place. The export script reads it at runtime and never prints the token. Only the host name appears in logs and reports.
5. After the migration is accepted, revoke or let the token expire, and delete the file.

## 9. Still open

| Open item | Why it is open | What resolves it |
|---|---|---|
| Turso database name and host | Not stored anywhere on this PC | You give the name and host (not secret) |
| Live Turso schema, tables, counts and hashes | Needs a read-only connection | The token file in section 8 |
| Local agent data directory | Not on this PC (section 5) | Tell me if the agent ever ran on another computer, and where |
| Coordinator Stage 1 document | Text not received | Send the full text |
| Hosted app freeze during cutover | Your decision | Choose a freeze or a re-export |

## 10. Next steps, once the token file exists

1. Write the read-only export script outside the app's connection code, and show it to you before running it.
2. Run the export, the manifest and the blob checks, and save the export report to Docs.
3. Build the Docker image and compose file (Python 3.12, Tesseract with eng and tam, a persistent `/data` volume, a health check) and reconcile the data inside the container.
4. Run the tests, give you the local URL for manual acceptance, then present the final cleanup inventory for approval.
