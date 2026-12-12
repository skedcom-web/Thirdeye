# Third Eye Stage 1: PostgreSQL architecture and migration plan, revision 4

_11 December 2026 · prepared on Sitha's laptop in `D:\Projects\Thirdeye` · status: **confirmed; implementation in progress on local branch `stage1-postgres`** · supersedes `ThirdEye_Stage1_Migration_Plan_rev3.md` (rev 3.1) and the SQLite parts of `ThirdEye_Stage1_Docker_Build_Progress_Report.md`_

## 0. Decision record

**11 Dec 2026, 16:17 IST: PostgreSQL now (Sitha's own message, section 2).** Sitha wrote: "Adopt PostgreSQL as the standard database for Third Eye now. Do not continue with SQLite as the intended production database and defer PostgreSQL conversion until deployment." This reached this session as a verbatim copy relayed by the project coordinator. Section 13 of the same message authorizes:
- inspecting the repository;
- preparing the PostgreSQL architecture;
- implementing the local Docker baseline;
- developing the migration utilities;
- testing the migration on disposable fixtures.

It replaces the SQLite-now decision recorded at 14:01 IST (rev 3.1, section 0).

Third Eye moves to PostgreSQL in Stage 1, following the MilesWeb Docker architecture used for Enterprise OMG and OrchestrAI Academy.

**Conditions carried over from rev 3.1:**
- Turso is a temporary **read-only** source. It is never modified or decommissioned by this work.
- There is no permanent laptop backup or PDF archive.
- MilesWeb receives its data directly from Turso at the future cutover.
- Turso code is removed from the application only after migration and reconciliation pass and Sitha approves the cleanup.
- No UI modernization.

**New conditions from the 16:17 direction:**
- A properly designed PostgreSQL data layer.
- Explicit schema migrations. No schema mutation at application startup.
- Separate dev and prod databases, credentials, volumes and env files.
- Immutable images built and certified on the laptop.
- No crawling or fresh downloads during the migration.
- **The first real migration runs only after Sitha approves the exact command.**

**Not authorized:**
- modifying or deleting Turso;
- crawling;
- touching the MilesWeb VPS, its Nginx, DNS, TLS or firewall, or any other product's containers;
- deploying;
- deleting persistent data or Docker volumes;
- removing functionality;
- pushing or merging.

## 1. Reference standards and how they apply

The three manuals Sitha supplied were found in `D:\Vthink Laptop\Milesweb` and copied, byte-identical, into `Docs`:

| Manual | Size | SHA-256 |
|---|---|---|
| `MILESWEB_MULTI_PRODUCT_DEPLOYMENT_MANUAL.md` | 60,117 B | `1ab43736…a17b2` |
| `OrchestrAI_Academy_MilesWeb_Production_Deployment_Manual.md` | 42,951 B | `6a5480af…c8c36` |
| `OrchestrAI_Enterprise_OMG_Docker_DevOps_and_MilesWeb_Deployment_Manual.md` | 31,791 B | `0af4378f…596e2` |

| Standard (manual section) | Third Eye implementation |
|---|---|
| Product slug and fixed Compose project (multi-product §3.1–3.2) | Slug `thirdeye`. Compose top-level `name: thirdeye`, and every documented command also passes `-p thirdeye`. The VPS path will be `/opt/thirdeye` (later stage). |
| Private network per product; only the public-facing service joins `gateway` (§2.3) | Network `thirdeye-private` (bridge). Sitha's rule is: "Do not connect Third Eye's database or backend to the shared MilesWeb gateway network." Because Third Eye has no separate frontend, production adds a small product-specific **nginx service `thirdeye-web`**. It is the **only** service on the external `gateway` network (alias `thirdeye-web`) and proxies to `app` over `thirdeye-private`. `app`, `postgres`, `migrate`, `agent` and `turso-migrator` never join `gateway`. `thirdeye-web` exists only in the `compose.prod.yaml` skeleton and does not run in Stage 1. Its final configuration is an owner decision for the MilesWeb stage. Dev publishes `app` directly on `127.0.0.1:8000`. |
| No public database port (§5.2) | `postgres` publishes no port in any environment. Dev publishes only the app on `127.0.0.1:8000`. |
| PostgreSQL image (OMG manual §5.1, §7.1) | `postgres:16-alpine`, the same major as OMG (`omg-postgres`), **pinned by digest**. The same digest is used in dev and future prod. |
| Immutable image tags; no `latest`; no VPS builds (§7) | `thirdeye-app:<git-sha>` and `thirdeye-migrate:<git-sha>`, both built from the same Dockerfile (separate targets). The migrator image is `thirdeye-turso-migrator:<git-sha>`. The prod compose has no `build:` and is used with `--no-build`. Images move by `docker save` with an archive SHA-256 and image ID check (§7.5). |
| One-off migrations; never on every start (§8.1–8.4) | A `migrate` one-off service runs versioned SQL migrations. The app checks at startup that the schema version matches; it never changes the schema. |
| Admin bootstrap is a separate one-time task (§8.6) | The existing `/setup` page, or a one-off `bootstrap-admin` command that reuses the existing `auth.create_user`. Auto-bootstrap from `THIRDEYE_ADMIN_*` stays available but is off by default in prod compose. |
| Secrets in env files outside git, mode 600 (§6.3) | Dev uses `.env` (git-ignored, already present) plus `secrets/dev/*.env`. Prod uses `/opt/thirdeye/.env.production` (later). Dev and prod credentials are distinct. The Turso read-only file stays outside the repo. |
| Health checks test real readiness (§6.2) | `/healthz` checks: a direct (unpooled, short-timeout) connection; `SELECT 1`; the schema version equals the expected head; the document folder is writable. Postgres uses `pg_isready` plus a `SELECT 1` as the app role. |
| Bounded logs, restart policies, resource limits (§6.2, §6.5, §10.2) | json-file logs, 10 MB × 5, on every service. `restart: unless-stopped` for app and postgres; `no` for one-off services. Memory and CPU limits are set after measuring the migrated dataset (§6.5 says measure first). |
| Backups per product, restore-tested (§9) | `pg_dump -Fc` of the Third Eye DB plus a tar of the document volume, run by a one-off `backup` service. Restore is tested into a disposable DB. On the laptop backups are an on-demand tool only, so no permanent backup collection is created (Sitha's condition). Off-server strategy is a MilesWeb-stage owner decision. |
| Non-root app (OMG §5.1) | The app, migrate and agent images run as uid 10001. |

## 2. Service topology

| Service | Image | Profile | Networks | Volumes | Lifecycle |
|---|---|---|---|---|---|
| `postgres` | `postgres:16-alpine@sha256:…` | default | `thirdeye-private` | `thirdeye-pgdata` → `/var/lib/postgresql/data` | long-running, healthcheck |
| `thirdeye-web` (nginx reverse proxy) | `nginx:1.27-alpine@sha256:…` | prod skeleton only (not run in Stage 1) | `thirdeye-private` + external `gateway` | none | long-running in prod; the only gateway member |
| `app` (FastAPI + Jinja2) | `thirdeye-app:<sha>` | default | `thirdeye-private` only | `thirdeye-documents` → `/data/documents` | long-running, `depends_on: postgres healthy`, healthcheck `/healthz` |
| `migrate` | `thirdeye-migrate:<sha>` | `migrate` | `thirdeye-private` | none | one-off: `migrate status | up | verify` |
| `agent` | `thirdeye-app:<sha>` | `agent` | `thirdeye-private` | `thirdeye-agent-data` → `/data` | started manually by Sitha only |
| `turso-migrator` | `thirdeye-turso-migrator:<sha>` | `turso-migration` | `thirdeye-private`, plus a separate egress network for Turso HTTPS only | `thirdeye-migration-staging` → `/staging` | one-off; reads Turso, writes only to local PG; run only after Sitha approves the command |
| `backup` | `postgres:16-alpine@sha256:…` | `backup` | `thirdeye-private` | target folder given at run time | one-off |
| `test-db` | `postgres:16-alpine@sha256:…` | `test` | `thirdeye-test` | tmpfs (disposable) | test runs only |

**Agent working database.** The agent keeps its own working archive and syncs to the app over `/api/agent/*`, exactly as today. Its working database moves from a local SQLite file to its **own PostgreSQL database `thirdeye_agent`** in the same `postgres` container, with its own role. This keeps one SQL dialect to certify; the agent shares the same code base as the app. The agent database is separate from the product database `thirdeye`, so the agent never writes product data directly. It is prepared by one-off `agent-migrate` and `agent-seed` steps and is started only manually.

**Networks.** `thirdeye-private` is a bridge network. The app needs outbound access for crawling TN portals when Sitha operates acquisition. Only the `turso-migrator` and `agent` need egress, and the app keeps today's behaviour. Postgres has no reason to make outbound calls; it sits only on the private network and publishes nothing.

**Env files:**
- `.env` holds Compose variables: port, image tag, data root and the agent key.
- `secrets/dev/postgres.env` holds `POSTGRES_PASSWORD` for the superuser, used only for initial cluster creation.
- `secrets/dev/app.env` holds `THIRDEYE_DATABASE_URL` for the `thirdeye_app` role.
- `secrets/dev/migrate.env` holds `THIRDEYE_MIGRATION_DATABASE_URL` for the `thirdeye_owner` role.
- All of these are git-ignored and generated locally with random passwords that are never printed.
- `.env.example` and `secrets/*.env.example` document the variable names only.

**Roles** (separate privileges, as the brief asks):
- `thirdeye_owner` owns the schema and runs migrations (DDL).
- `thirdeye_app` gets DML only: SELECT, INSERT, UPDATE and DELETE on tables, and USAGE on sequences. It has no DDL.
- The superuser is used only by the container's first-run init script, which creates the two roles and the database.

## 3. Data-layer design

### 3.1 What the code does today (measured on branch `stage1-docker`)

| Pattern | Count | Where |
|---|---|---|
| `conn.execute(...)` with `?` placeholders | ~511–517 | 53 modules |
| `sqlite3.Connection` type hints / `sqlite3.Row` | 306 / 58 | everywhere |
| `cursor.lastrowid` | 35–36 | inserts that need the new id |
| `AUTOINCREMENT` keys | 38 | schema |
| `RAISE(ABORT)` immutability triggers | 8 | `audit_log`, `documents`, `golden_annotations`, `golden_documents`, `source_versions` |
| `INSERT OR IGNORE` / `INSERT OR REPLACE` | 3 / 2 | seeds, `system_settings` |
| `PRAGMA` | 3 runtime | `foreign_keys`, `journal_mode`, `table_info` (column migrations) |
| `executescript` | 1 | `init_db` loads 11 schema files |
| SQLite date functions | 6 | `strftime('%Y-%m', …)`, `strftime('%Y', …)`, `date('now')` |
| `GROUP_CONCAT` | 1 | `operations/dedup.py` |
| `CAST(x AS REAL)` on text | 4 | `intelligence.py` (SQLite returns 0 for non-numeric text; PostgreSQL raises) |
| `LIKE` | 5 | case-insensitive for ASCII in SQLite, case-sensitive in PostgreSQL |
| Explicit transactions | `db.transaction()` plus autocommit (`isolation_level=None`) | |
| `sqlite3.IntegrityError` in tests / code | 8 / 2 | trigger and unique-constraint tests |
| Schema bootstrap at import time | `create_app()` → `init_db()` | runs `executescript`, `ALTER TABLE ADD COLUMN`, seeds |
| Background threads opening their own connections | network diagnostics, jobs | |

### 3.2 Approach: a PostgreSQL connection layer that keeps the existing call shape, plus explicit dialect rewrites

**Chosen design:**

1. **`goengine/db.py` gets a psycopg 3 backend.** `connect()` returns a thin `PgConnection` wrapper over a pooled psycopg connection (`psycopg_pool.ConnectionPool`). It exposes exactly the API the code already uses:
   - `execute`, `executemany`, `fetchone`/`fetchall` on the returned cursor, `lastrowid`, `rowcount`, `close()`.
   - Rows support both `row["name"]` and `row[0]`, like `sqlite3.Row`.
   - `?` placeholders are converted to `%s`, ignoring `?` inside string literals, and literal `%` is escaped.
   - `lastrowid` is provided by appending `RETURNING id` to INSERTs into tables that have an `id` identity column. A table/primary-key map is read once from the catalog.
   - The connection runs in autocommit mode. `db.transaction()` keeps its `BEGIN`/`COMMIT`/`ROLLBACK` semantics.
   - psycopg integrity errors, including trigger exceptions raised with SQLSTATE 23xxx, surface as `goengine.db.IntegrityError`.
   
   This is the same adapter pattern `turso_db.py` already proved works for this codebase.
2. **Explicit SQL rewrites wherever the dialects really differ.** No regex translation of business SQL happens at runtime. The 6 date expressions, `GROUP_CONCAT`, the unsafe casts, `INSERT OR IGNORE/REPLACE` and the 5 `LIKE`s are rewritten in the source once and reviewed (`ON CONFLICT`, `string_agg`, `substr` on ISO text, a `safe_real()` SQL function, and `ILIKE` where the current results are case-insensitive).
3. **Type hints.** `sqlite3.Connection` hints become `db.Connection` (a Protocol). This is mechanical and has no behaviour change.
4. **No schema work at startup.** `init_db()` is split:
   - `migrations/` holds versioned SQL files (`V001__baseline.sql` …) with checksums, applied by `python -m goengine.migrations up` in the `migrate` container. It uses a `schema_migrations` table, a PostgreSQL advisory lock, and one transaction per migration.
   - App startup only verifies that the schema version equals the expected head, and refuses to serve (`/healthz` 503) otherwise.
   - Seeds (TN state and districts, default `system_settings`) become a separate one-off `seed` command for **fresh** installs only. It is never run before a Turso import, because the import brings the real rows and ids.
5. **Immutability triggers become PL/pgSQL.** Each `BEFORE UPDATE/DELETE` trigger function raises `EXCEPTION … USING ERRCODE = 'integrity_constraint_violation'` with the same messages. Optionally `UPDATE`/`DELETE` are also revoked from `thirdeye_app` on those tables, as defence in depth.
6. **Pooling and lifecycle.**
   - One pool per process: min 1, max 10 for the app, configurable.
   - Each request borrows a connection, and returning it rolls back any open transaction.
   - Background threads use the same pool.
   - uvicorn may now run more than one worker. It stays at 1 in Stage 1 until load is measured, because the in-process background jobs assume a single process.

**Why not an ORM (SQLAlchemy models, etc.):**
- It would rewrite ~515 hand-written statements across 53 modules.
- The 815-test regression baseline could no longer show that behaviour is unchanged, because the query layer itself would be new.
- It conflicts with "change only what is needed".
- The adapter route changes the transport and the few dialect-specific statements, and leaves the business SQL and its results intact. That is the least-invasive correct option.

**Why not keep a SQLite fallback.** Tests and dev run on PostgreSQL too, so there is one dialect to certify. SQLite remains only as the format of the migrator's staging copy, which is a one-time tool.

### 3.3 libSQL/SQLite → PostgreSQL type and SQL mapping

| SQLite / libSQL | PostgreSQL | Notes / decision |
|---|---|---|
| `INTEGER PRIMARY KEY AUTOINCREMENT` | `BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY` | BY DEFAULT allows the import to keep original ids. Afterwards each sequence is set to `max(id, sqlite_sequence.seq)`. |
| `INTEGER` | `BIGINT` | SQLite integers are 64-bit |
| `INTEGER` used as boolean (0/1) | `BIGINT` (kept as 0/1) with the existing CHECKs | Keeping integers avoids changing every `= 1` comparison and template. A move to `BOOLEAN` is a later decision. |
| `REAL` | `DOUBLE PRECISION` | PostgreSQL `REAL` is 4-byte; SQLite `REAL` is 8-byte |
| `TEXT` | `TEXT` | **NUL characters** (`\x00`) are not allowed in PostgreSQL text; the inventory checks for them |
| `TEXT` holding ISO-8601 timestamps | `TEXT` (unchanged) | Keeps string ordering and comparisons and the existing formatting exactly. A move to `timestamptz` is a later decision. |
| `TEXT` holding JSON (6 columns) | `TEXT` (unchanged) | The app parses with `json.loads`; no SQL JSON functions are used today. A move to `jsonb` is a later decision. |
| `BLOB` (`document_blobs.data`, 1 other) | `BYTEA` | bytes copied verbatim; SHA-256 checked after the load |
| `TIMESTAMP` (3 declared) | `TEXT` | SQLite stored the text as written |
| `UNIQUE`, `CHECK`, `NOT NULL`, `DEFAULT` | same | defaults such as `'NEW'`, `0`, `1` carry over |
| `REFERENCES … ` (FKs) | Named `FOREIGN KEY` constraints, `DEFERRABLE INITIALLY IMMEDIATE` (per-statement checks, as with SQLite's `foreign_keys=ON`); the loader defers them to commit | Turso may not have enforced FKs, so the production data may contain orphans. The loader pre-scans for them and stops with a report; they are never silently dropped or "fixed" (section 4). |
| Indexes | same definitions | |
| `RAISE(ABORT, msg)` triggers | PL/pgSQL trigger functions | same messages, SQLSTATE 23000 |
| `INSERT OR IGNORE` | `INSERT … ON CONFLICT DO NOTHING` | |
| `INSERT OR REPLACE` (`system_settings`) | `INSERT … ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value` | |
| `strftime('%Y-%m', col)` | `substr(col, 1, 7)` | col is ISO text |
| `strftime('%Y-%m','now')`, `date('now')` | `to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM')`, `(now() AT TIME ZONE 'UTC')::date::text` | |
| `GROUP_CONCAT(x)` | `string_agg(x::text, ',')` | |
| `CAST(text AS REAL)` | `safe_real(text)`, an immutable SQL function that returns 0 for non-numeric text | preserves SQLite's result |
| `LIKE` (ASCII case-insensitive) | `ILIKE` where existing behaviour depends on it | each of the 5 is reviewed |
| `ORDER BY` with NULLs | `NULLS FIRST` added where ascending order over nullable columns is used | SQLite puts NULLs first, PostgreSQL last; each `ORDER BY` on a nullable column is reviewed |
| Loose type affinity (for example text in an `INTEGER` column) | rejected by PostgreSQL | the inventory runs `typeof()` per column; any mismatch is a migration blocker for Sitha's decision, never coerced silently |
| `rowid` | not used by the app; the export keeps it for hashing only | |
| `sqlite_sequence` | sequence `setval` | |
| `PRAGMA table_info` migrations | folded into `V001__baseline.sql` | the baseline equals the schema after all existing column migrations |

## 4. Turso → PostgreSQL migration and reconciliation

**Two hops, both verified.** Turso is read once into an exact SQLite staging copy, and PostgreSQL is loaded from that copy.

- **Hop 1 (exists and is tested):** `tools/migration/turso_export.py`, extended with an `inventory` command.
  - SELECT-only and read-only-token enforced. The token's `"a":"ro"` claim is decoded locally before any request.
  - Exact copy with rowids, triggers and sequence values.
  - Per-table hashes, plus per-document SHA-256 of the blob checked against `documents.sha256`.
  - Rerunning the PostgreSQL load never touches Turso again.
- **Hop 2 (new):** `pg-load`, run with the migration role.
  1. **Pre-checks.** The destination must be at the expected schema head and **every application table must be empty**, otherwise it refuses. The staging manifest must be `PASS`. Type, NUL and orphan pre-scan results must be accepted.
  2. Load in FK dependency order (`COPY`). Original ids are kept, and BLOB becomes BYTEA.
  3. Set identity sequences.
  4. Validate the deferred FK constraints and report orphans per relationship.
  5. **Reconcile:**
     - per table: source vs destination row counts, min/max id, and a normalised row hash (canonical form identical for SQLite and PostgreSQL values);
     - per PDF: the record exists, the blob exists, the byte size matches, the recalculated SHA-256 equals the stored hash, and **the bytes read back from PostgreSQL match**.
  6. Write the manifest, the logs and `reconciliation_report.md` into `Docs` (counts and hashes only, with no secrets, PDF bytes or personal data). The report gives a verdict: **COMPLETE / DATA-EQUIVALENT** or **FAILED** with the exact items.
  7. Clear sessions in the dev copy only. This is documented as the only intentional difference.
- **Recovery and rerun.** The load runs in one transaction per table group, inside a fresh database. On failure the destination database is dropped and recreated, which affects only the dev Third Eye database and only with the empty-destination rule. The load is then rerun from the same staging copy. Deterministic ordering makes reruns produce identical hashes.
- **Source inventory before the migration** (`inventory` command, read-only), saved to `Docs`:
  - all tables, row counts, primary and foreign keys, indexes, constraints and triggers;
  - BLOB columns with blob count and total bytes;
  - documents without blobs;
  - per-column `typeof()` mismatches and NUL characters;
  - orphan counts per FK;
  - the schema fingerprint (there is no migration-version table in today's schema, so the fingerprint of `sqlite_master` is used);
  - key relationships.
- **Approval gate.** Before the first real run, Sitha receives:
  - the exact commands;
  - the source access method (the read-only token file);
  - the destination (the dev `thirdeye` DB in the `thirdeye-pgdata` volume);
  - the affected tables;
  - the storage paths;
  - the expected outputs and the safeguards.
  
  **Nothing runs until Sitha explicitly approves.**
- **Production cutover (later):** the same images run on MilesWeb, from Turso directly into the production PostgreSQL, so the laptop is not involved.

### 4.1 Designed for a ~5.35 GB source

The September 2026 incident reports measured the Turso database at about **5.35 GB** (1,305,171 pages × 4,096 B), almost all of it PDF bytes in `document_blobs`. At that time Turso was **blocking writes** while reads still worked. The tools and procedure are built for that size (implemented in `tools/migration`, migrator tests 18/18 passing):

- **Read-only checks first** (`turso_export.py check`): the token's `"a":"ro"` claim is decoded locally; only the claim, the expiry and the URL host are printed, never the token. A `SELECT 1` then confirms connectivity.
- **Two-step inventory, quota-aware.** Turso bills rows read.
  - `inventory --quick` reads a handful of rows per table: the schema, `MIN`/`MAX(rowid)` per table (an upper bound on row counts), `pragma_page_count`/`pragma_page_size` (database size; reported as not determinable if libSQL refuses) and `sqlite_sequence`. Sitha can compare the row estimate with the plan's monthly rows-read allowance before anything large is read.
  - The full `inventory` then makes **one pass per table**, which computes the exact count, every column's value-type distribution and the NUL checks together. It adds blob statistics computed from metadata (`COUNT`, `SUM(length(data))`, largest blob, documents without a blob, size mismatches), the FK orphan check, and a **sample** SHA-256 check of 20 blobs spread over the id range. The sample is labelled as a sample; **every** blob is hashed during the export.
  - Expected rows read: quick ≈ a few hundred; full inventory ≈ 2–3 × total rows; export ≈ 1 × total rows, plus 1 row per table for the drift check.
- **Export (hop 1).**
  - Keyset paging (`rowid > last`): 500 rows per request for ordinary tables.
  - `document_blobs` is fetched in batches of at most 5 rows **and** at most 32 MB. Blob sizes are read first with `length()`, which does not load the blob content, so memory stays bounded whatever the PDF size.
  - Every request is retried with exponential backoff (8 attempts, 2 s doubling to 60 s), reconnecting after a dropped HTTPS connection. SQL errors are not retried.
  - **Checkpoints:** after every committed batch, `export.db.state.json` in the staging volume records, per table, the last rowid and the running fingerprint. After an interruption, `export --resume` continues from that point instead of re-reading from the start (saving time and quota), after checking that the staging rows still match the checkpoint. A resumed export produces the same manifest as an uninterrupted one (tested).
  - The table fingerprint is an order-independent sum of row SHA-256s, so it can be checkpointed.
  - Progress is logged every 30 s: table, rows, MB and MB/s, never secrets.
  - Source drift is checked by `MAX(rowid)` per table (one row each). It cannot detect in-place updates, so the hosted app should be frozen for the final export.
- **Disk.** Docker Desktop's VM reports ~897 GB free, but that disk is a sparse file on `C:`, which had **44.6 GB free** on 11 Dec. The real limit is therefore `C:`.
  - Needed: staging copy ≈ 5.4 GB + PostgreSQL ≈ 5.4 GB (BYTEA/TOAST) + indexes + WAL during the load (≈ data size) + headroom, so **≈ 20 GB**.
  - The exporter refuses to start below `--min-free-gb` (default **25 GB**) at the staging volume. Before the run, `C:` free space is checked on the host and the run does not start below 25 GB.
  - The staging volume `thirdeye-migration-staging` is temporary. It is removed after reconciliation, with Sitha's OK (section 4a of rev 3.1 still applies).
- **Load (hop 2).**
  - One transaction, with `SET LOCAL maintenance_work_mem = '1GB'`, `SET LOCAL synchronous_commit = off` and FKs deferred to commit.
  - Every table is streamed by `COPY` from keyset-paged staging reads; blob tables use 5-row pages.
  - Indexes exist from V001; FK validation happens at commit.
  - Reconciliation then streams every table and **every PDF** from both sides: record present, blob present, size equal, recalculated SHA-256 equals the stored hash, and PostgreSQL bytes equal staging bytes. Server-side cursors keep memory flat.
  - A failure rolls everything back, leaving the destination empty and the run repeatable.
- **Estimated duration.** This depends on Turso's throughput to the laptop, which is not yet measured; the quick inventory measures request latency.
  - Export: about **1–3 hours**, for 5.35 GB at roughly 0.5–1.5 MB/s, plus the small tables.
  - Load into PostgreSQL: about **15–30 min**.
  - Reconciliation: about **15–30 min**.
  - The measured rate is reported during the run.

## 5. Document storage

`document_blobs.data` (BYTEA) remains the durable copy of every original PDF in PostgreSQL, so the data model is unchanged. The app writes working files to `thirdeye-documents` only when OCR or reprocessing needs them (`repository.ensure_file_on_disk`). No separate PDF archive is created.

**Size note:** at the expected ~5.35 GB, the PDFs make up nearly the whole database. PostgreSQL stores them as BYTEA via TOAST; PDFs are already compressed, so expect roughly 5.5–6 GB on disk plus indexes. Backups (`pg_dump -Fc`) will be of similar size, because PDFs do not compress further. Moving PDFs to file or object storage is a later, separately approved change.

## 6. Test strategy

- **Suite on PostgreSQL.**
  - `tests/conftest.py` connects to a disposable PostgreSQL (`test` profile, tmpfs).
  - It builds a template database once per session by running the real migrations, then gives each test a fresh `CREATE DATABASE … TEMPLATE …` (fast and isolated).
  - The 8 `sqlite3.IntegrityError` assertions become `db.IntegrityError`.
  - The target is all existing tests passing, with every difference explained.
- **New tests:**
  - migrations apply on an empty DB; they are idempotent and refuse checksum drift;
  - fresh init and seed;
  - app startup refuses an un-migrated DB;
  - `/healthz` reports readiness;
  - the adapter (placeholders, `lastrowid`, row access, transactions, error mapping);
  - each rewritten dialect statement against a known SQLite result;
  - trigger immutability;
  - role privileges (the app role cannot run DDL);
  - the migrator (hop 1 and hop 2 on fixtures, tamper detection, empty-destination refusal, deterministic reruns).
- **After the real migration**, data-dependent tests run on the migrated dataset:
  - startup and health;
  - login and admin;
  - GO registry and search;
  - district views;
  - PDF download from BYTEA;
  - extraction and OCR in English and Tamil on migrated PDFs;
  - source registry;
  - review and approval;
  - provenance and audit;
  - the CLI and controlled agent operation;
  - integrity;
  - persistence across restart and recreate;
  - operation with no Turso credentials or connectivity.

## 7. Dependency audit (six classes)

| Item | Class | Action |
|---|---|---|
| FastAPI, Starlette, uvicorn, Jinja2, python-multipart | active runtime | keep |
| httpx, beautifulsoup4 | active runtime (acquisition) | keep |
| pypdf, pymupdf, pdfplumber | active runtime (PDF text) | keep; pymupdf's heavy transitive packages are noted (image size), and trimming them is a later decision |
| pytesseract, Pillow, Tesseract 5 with `eng` + `tam` | active runtime (OCR) | keep, in the image |
| **psycopg 3 + psycopg_pool** | active runtime (new) | add |
| **PostgreSQL 16 (alpine, pinned)** | active runtime (new) | add |
| Docker Engine and Compose | active runtime platform | keep |
| pytest, pluggy, iniconfig | dev/build-time | test target only |
| `libsql-client`, aiohttp (its transport) | one-time migration | migrator image only; removed from the app after the cleanup approval |
| Turso database | one-time migration source | read-only, never modified |
| `goengine/turso_db.py`, the Turso branch in `db.py`, `tests/test_turso_db.py`, the Turso parts of `test_db_write_blocked_recovery.py` | obsolete after migration | removed only after reconciliation and Sitha's cleanup approval |
| `render.yaml`, `Procfile` | obsolete (Render) | removed at cleanup approval |
| `main.py`, the `fastapi[standard]` extra | obsolete (FastAPI Cloud) | removed at cleanup approval |
| Render example URL in `cli.py` help | documentation-only | replace with `http://localhost:8000` at cleanup |
| `.netlify/` in `.gitignore` | documentation-only / obsolete | remove at cleanup |
| Firebase/Firestore | documentation-only (README future note; no code) | README wording at cleanup |
| EmailJS (`api.emailjs.com`) | optional integration (off until an admin enters keys) | keep |
| Google Fonts (`fonts.googleapis.com`, `fonts.gstatic.com`, 13 templates) | optional integration (browser-side, falls back offline) | keep; vendoring the fonts is UI work, deferred |
| google.com / wikipedia.org control targets | optional integration (network diagnostics) | keep |
| `THIRDEYE_PROXY` | optional integration | keep |
| tn.gov.in, cms.tn.gov.in, stationeryprinting.tn.gov.in | product sources (not infrastructure) | keep; allowlist, redirect checks, crawl delay, timeouts and 100 MB cap unchanged |
| `goengine/seed_tn.py` | obsolete/dead (no importer; duplicates the seed) | removal is listed for cleanup approval; its logic is kept in the seed command |
| SQLite (`sqlite3` stdlib) | one-time migration (staging format) and agent-local state | stays in the stdlib; the product DB no longer uses it |

## 8. Compose files (dev and prod compatible)

- `compose.yaml` is the shared base: services, networks, volumes, healthchecks, logging and restart. It contains no `build:` and no ports.
- `compose.local.yaml` (the dev overlay; the name is kept from the Docker foundation) adds `build:` targets for the laptop, `127.0.0.1:8000` for the app, `secrets/dev/*.env`, and the `test-db` service. `test-db` publishes `127.0.0.1:55432` only, uses tmpfs, and is started only for test runs.
- `compose.prod.yaml` is a skeleton, unused in Stage 1. It adds immutable `image:` tags, `/opt/thirdeye/secrets/*.env`, the `thirdeye-web` nginx service as the only member of the external `gateway` network, resource limits, and no ports for the database.
- The existing SQLite dev stack is stopped with plain `docker compose down` (never `-v`), and `D:\Projects\Thirdeye\data\server` is left untouched. Its removal follows the documented removal procedure, only on Sitha's instruction.

## 9. Implementation steps (local branch `stage1-postgres` from `stage1-docker`, no push; commits in reviewable steps)

1. PostgreSQL service, roles init script, networks, volumes, env-file templates, local secret generation.
2. Migrations package and runner, plus `V001__baseline.sql` (the full current schema in PostgreSQL, triggers and `safe_real`). Fresh-DB tests.
3. Connection adapter and pool; `init_db` split into migrate, seed and verify. Startup no longer changes the schema.
4. Dialect rewrites (section 3.3) with targeted tests.
5. Test suite on disposable PostgreSQL; exact counts are reported.
6. Migrator: `inventory` and `pg-load` with reconciliation, rehearsed on disposable fixtures only.
7. `/healthz` on real readiness; the backup and restore tool tested on a disposable DB.
8. Build images, run the in-image test run, bring up the dev stack on an empty PostgreSQL, and run persistence checks.
9. When the token file exists: run the read-only inventory and save it to Docs.
10. Present the exact migration command and **wait for Sitha's approval**. Then migrate, reconcile, run the data-dependent tests, give Sitha the URL for manual verification, and wait.

## 10. Acceptance gates mapped to Sitha's completion criteria

Sitha's message of 16:17 states that "Stage 1 can be presented for acceptance only when:" the 12 criteria below are met. Each criterion is reported with evidence; none is marked done by assumption.

| # | Sitha's criterion | Evidence that will be presented |
|---|---|---|
| 1 | The application runs entirely in the local Docker environment. | `docker compose -p thirdeye ps`: `postgres` and `app` healthy. The URL is opened from the host. No host Python process is serving. |
| 2 | PostgreSQL is the actual application database. | The app's connection URL scheme (name only, no secret); `SELECT version()` through the app role; `/healthz` schema-head check; no SQLite product-database file in the app volume. |
| 3 | The existing test GO dataset is migrated and reconciled. | The read-only source inventory, the Sitha-approved migration command and output, and `reconciliation_report.md` with per-table counts, ids and row hashes. Verdict: COMPLETE / DATA-EQUIVALENT. |
| 4 | Original PDF files and hashes are verified. | Per document: record present, blob present, byte size matches, recalculated SHA-256 equals the stored hash, and bytes read back from PostgreSQL match. Totals and any failures are listed by document id. |
| 5 | Existing application workflows remain functional. | Functional checks on the migrated data (section 6): login and roles, registry and search, district views, PDF access, extraction and OCR, source registry, review and approval, provenance and audit, citizen pages, diagnostics, CLI. |
| 6 | The extraction agent is retained and controlled. | The `agent` profile is started only manually; its migrate and seed steps are one-offs; a controlled agent run is shown against the local app (no crawling without Sitha's go-ahead). |
| 7 | Turso is no longer needed by the running application. | The app runs with no `TURSO_*` variables and no Turso network access. Grep and import scan show Turso only in the migrator image and in the legacy files listed for cleanup approval. |
| 8 | Other managed hosting, database or storage services are not required for application runtime. | The dependency audit (section 7) re-verified on the final branch. Render, FastAPI Cloud, Turso, Firebase, Netlify and object stores are absent from runtime. |
| 9 | Data persists across Docker restarts and container recreation. | Counts and per-PDF hashes are identical after `restart`, `up --force-recreate`, and `down` then `up` (never `-v`). |
| 10 | Comprehensive automated testing is completed. | The full suite on PostgreSQL inside the image, plus new migration, adapter, dialect, trigger, privilege and migrator tests. Exact passed, failed and skipped counts; every difference from the 819/0/0 SQLite baseline is explained. |
| 11 | Manual UI verification is completed by Sitha. | The URL is kept running, admin login and setup status are reported without credentials, and Sitha's own observations and explicit acceptance are recorded. |
| 12 | The final architecture, migration and certification reports are saved and verified. | Each report is in `D:\Projects\Thirdeye\Docs` and re-read, with size and SHA-256 listed. The full text goes in the reply. |

**The final completion report will show:**
- the actual architecture implemented;
- the PostgreSQL version and schema/migration status;
- Docker services, networks and volumes;
- source and destination data reconciliation;
- PDF integrity results;
- tests passed, failed and skipped;
- the third-party runtime dependency audit;
- manual verification status;
- git branch and commit;
- outstanding defects and owner decisions;
- confirmation that MilesWeb deployment has not been performed.

**Additional rules from the same message:**
- Data-dependent tests use the actual migrated test GO dataset, never synthetic seed records.
- Third Eye's database and backend are never connected to the shared MilesWeb gateway network.

## 11. Risks and open points

- **tn.gov.in reachability from MilesWeb** is unverified. It must be checked before production go-live (carried over from rev 3.1).
- **Legacy data shape in Turso** (type mismatches, NUL characters, FK orphans, documents without blobs) is unknown until the inventory. Each finding is presented to Sitha, never coerced.
- **Hosted app writes during the export:** cutover freeze vs final re-export is still Sitha's decision.
- **Image size:** the pymupdf 2.2 transitive dependencies make the image 1.37 GB.
- **Source size and quota (~5.35 GB).**
  - A full export reads every row and may approach the Turso plan's monthly rows-read limit. The quick inventory shows the row estimate first, so Sitha can check the quota.
  - Turso was write-blocked in September; reads are expected to work but are confirmed by `check`.
- **Laptop disk.** `C:` had 44.6 GB free; the run needs about 20 GB and refuses below 25 GB. Other projects' Docker build cache (≈ 39 GB, about half reclaimable) is not touched.
- **MilesWeb production sizing (later stage).**
  - Plan the PostgreSQL volume at **≥ 15 GB** for Third Eye (≈ 6 GB data, indexes, WAL and growth).
  - Each `pg_dump` is ≈ 5.5–6 GB, so retained backups need **≈ 6 GB × copies kept**, plus off-server space.
  - The 2 vCPU / 7.8 GB RAM VPS also hosts OMG and Academy, so capacity must be re-measured (MilesWeb manual §6.5, §10.4).
- **Effort:** this is a full data-layer port. The adapter design keeps it contained, but the test run on PostgreSQL is the real measure. Progress is reported with exact counts at each step.

## 12. Superseded documents

`ThirdEye_Stage1_Migration_Plan_rev3.md` and `ThirdEye_Stage1_Docker_Build_Progress_Report.md` each get a one-line "superseded" header and are otherwise unchanged, kept for history. The Docker foundation itself (Dockerfile, OCR, non-root, `/healthz`, read-only exporter) is reused.

## 13. Needed from Sitha

1. ~~Confirm the PostgreSQL-now decision~~: confirmed by Sitha's own 16:17 message, section 2 (see section 0). Implementation has started.
2. The Turso database name and host, and the read-only token file at `C:\Users\Sithanandham\.thirdeye-secrets\turso-readonly.env`. It is **not present yet** (checked 11 Dec; contents never read).
3. ~~Completion criteria~~: received (12 criteria plus the report contents); mapped in section 10.
4. Still open: cutover freeze or final re-export.
