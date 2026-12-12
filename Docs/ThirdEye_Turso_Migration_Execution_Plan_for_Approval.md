> Not executed — superseded 11 Dec 18:25 IST (fresh acquisition direction).

# Third Eye — Turso → PostgreSQL migration: execution plan for approval

_11 December 2026 · prepared after the read-only inventory (`ThirdEye_Turso_ReadOnly_Inventory_Report.md`) · **NOT EXECUTED. Waiting for Sitha's explicit approval.**_

## 1. Source and destination

| | |
|---|---|
| Source | Turso `libsql://third-eye-skedcom-web.aws-ap-south-1.turso.io`: 5.35 GB, 44 tables, 217,405 rows, 3,162 PDFs (5.19 GB). Read with `SELECT` only. The token comes from `C:\Users\Sithanandham\.thirdeye-secrets\turso-readonly.env`. It is read-write and used under Sitha's override of 18:07 IST; the code guard keeps every statement SELECT-only. |
| Staging (temporary) | Docker volume `thirdeye-migration-staging`, mounted at `/staging` in the migrator container: `export.db` (≈ 5.35 GB), `export.db.state.json` (checkpoint), `export_manifest.json`. Removed after reconciliation, with Sitha's OK. |
| Destination | Dev PostgreSQL 16.16, database `thirdeye` in volume `thirdeye-pgdata` (container `thirdeye-postgres-1`). Written by the schema-owner role `thirdeye_owner` from `secrets/dev/migrate.env`. |
| Reports | `D:\Projects\Thirdeye\Docs\turso_migration\` (bind-mounted at `/reports`): manifest summary, reconciliation JSON and Markdown, execution log. Counts and hashes only. |
| Affected tables | All 44 application tables, in full. 16 are empty in the source and stay empty. |

## 2. Preconditions (checked immediately before step A)

1. `C:` has at least 25 GB free. It had 44.6 GB; about 15 GB is needed. The exporter also refuses below 25 GB free inside Docker.
2. Sitha has confirmed in the Turso dashboard that the plan's rows-read usage leaves room for about 0.25 M rows.
3. **Dev destination reset (approval needed).** Since the empty database was created, it gained 1 `agent_keys` row and 1 `audit_log` row from the app's start-up bootstrap, plus 2 `engagement_events` rows from my page checks. The loader refuses a non-empty destination. Steps:
   - stop the app: `docker compose -p thirdeye -f compose.yaml -f compose.local.yaml stop app`;
   - **drop and recreate only the dev database `thirdeye`**, owned by `thirdeye_owner` with C collation; the volume, the roles and the agent database are untouched;
   - re-run `migrate up`.
   
   The deleted content is those 4 dev rows only; there is no production data in it. The app stays stopped until reconciliation passes.

## 3. Exact commands (PowerShell, from `D:\Projects\Thirdeye`)

```powershell
$env:THIRDEYE_TURSO_RO_ENV_FILE = "$env:USERPROFILE\.thirdeye-secrets\turso-readonly.env"
$dc = "docker compose -p thirdeye -f compose.yaml -f compose.local.yaml"

# Precondition 3 (dev destination reset), only after approval
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml stop app
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml exec -T postgres psql -U postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE thirdeye WITH (FORCE)" -c "CREATE DATABASE thirdeye OWNER thirdeye_owner ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0"
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml exec -T postgres psql -U postgres -d thirdeye -v ON_ERROR_STOP=1 -c "REVOKE CREATE ON SCHEMA public FROM PUBLIC" -c "GRANT USAGE ON SCHEMA public TO thirdeye_app" -c "ALTER DEFAULT PRIVILEGES FOR ROLE thirdeye_owner IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO thirdeye_app" -c "ALTER DEFAULT PRIVILEGES FOR ROLE thirdeye_owner IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO thirdeye_app" -c "GRANT CONNECT ON DATABASE thirdeye TO thirdeye_app" -c "REVOKE ALL ON DATABASE thirdeye FROM PUBLIC"
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile migrate run --rm migrate up

# Step A: export Turso -> staging (resumable; every PDF hashed against documents.sha256)
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile turso-migration run --rm turso-migrator /tool/turso_export.py export --allow-read-write-token --out /staging/export.db --manifest /staging/export_manifest.json
#   if interrupted: the same command with --resume added

# Step B: load staging -> PostgreSQL, reconcile, clear dev sessions
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile turso-migration run --rm -v "D:\Projects\Thirdeye\Docs\turso_migration:/reports" turso-migrator /tool/pg_load.py load --staging /staging/export.db --manifest /staging/export_manifest.json --report-dir /reports --clear-sessions

# Step C: start the app on the migrated data
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml up -d app
```

(`$dc` is shown for readability; the full commands are written out.)

## 4. What each step guarantees

- **Step A (export):**
  - refuses a token without the explicit override, refuses an existing output, and refuses to start under 25 GB free;
  - checkpoints after every batch;
  - retries transient errors 8 times with backoff;
  - fetches at most 5 PDFs or 32 MB per request;
  - at the end, creates the indexes and triggers, writes the manifest (per-table counts, rowid ranges, fingerprints) and verifies the staging file;
  - status PASS requires `PRAGMA integrity_check` ok, every PDF's SHA-256 equal to `documents.sha256`, and no growth in the source during the run.
- **Step B (load):**
  - re-verifies staging against the manifest;
  - requires the schema at head and every table empty;
  - pre-scans for type mismatches, NUL characters, FK orphans and column differences, and stops with a report if it finds any;
  - loads everything in **one transaction** (COPY; original ids; FKs checked at commit; bulk settings `maintenance_work_mem = 1GB`, `synchronous_commit = off` for that transaction only) and sets the sequences above the Turso high-water marks;
  - **reconciles** every table (count, key range, row fingerprint) and every PDF: record present, blob present, size equal, recalculated SHA-256 equal to the stored hash, and **bytes read back from PostgreSQL equal to the staging bytes**;
  - verdict: **COMPLETE / DATA-EQUIVALENT** or FAILED, listed by table and document id.
- **Step C:** `/healthz` must return 200 and the app must start. The functional checks (login, registry, GO pages, PDF download, review, audit, OCR on migrated PDFs, persistence) follow, then Sitha's manual verification.

## 5. Intentional differences (all reported)

1. `sessions` (15 rows) are cleared in the dev copy, so everyone signs in again. `citizen_sessions` is already empty.
2. `extraction_pages.normalized_text` exists only in PostgreSQL (added after Turso's write block) and is NULL for every migrated row, which means "unchanged from `text`".
3. After step C, the app's start-up bootstrap adds the dev agent key to `agent_keys` (1 row) and 1 `audit_log` row. This happens after reconciliation.

## 6. Recovery and restart

- **Step A interrupted** (network, laptop sleep): re-run the same command with `--resume`. It continues from the checkpoint after checking that staging still matches it.
- **Step A fails** (FAIL status, or the source schema changed): nothing has been written to PostgreSQL. Remove the staging volume (with OK) and start step A again.
- **Step B fails at any point:** the single transaction rolls back and the destination is left empty. Fix the cause, then re-run step B from the same staging copy; Turso is not read again.
- **Destination partly modified** (should not happen): reset it as in precondition 3 and re-run step B.
- Turso is never changed in any of these cases.

## 7. Size, time, reads

| | |
|---|---|
| Disk | ≈ 5.35 GB staging + ≈ 5.4 GB PostgreSQL + ≈ 1–2 GB WAL peak + headroom ≈ **15 GB** (threshold 25 GB; 44.6 GB available) |
| Turso reads | ≈ **0.22 M rows** (one per row) + 44 drift checks; ≈ 5.2 GB transferred |
| Duration | export 45 min – 2 h; load 10–20 min; reconciliation 10–20 min; **≈ 1.5–3 h in total** |

## 8. After a successful migration (separate approvals)

- Remove the staging volume `thirdeye-migration-staging`.
- Run the functional and persistence checks, then Sitha's manual verification.
- The Turso cleanup in code, and invalidating the Turso tokens at cutover, are later, separately approved steps.
