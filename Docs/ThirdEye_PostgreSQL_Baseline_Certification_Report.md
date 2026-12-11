# Third Eye — PostgreSQL baseline certification report

_11 December 2026 · laptop `D:\Projects\Thirdeye`, branch `stage1-postgres` · read-only and non-destructive checks only. Disposable checks ran on the tmpfs `test-db`; nothing was written to the dev `thirdeye` database by these checks._

## Verdict

**PostgreSQL 16.16 is the actual application database, and the baseline is certified for the fresh-data programme**, with the defects listed in `ThirdEye_Defect_Register.md` (none blocking).

| # | Check | Evidence | Result |
|---|---|---|---|
| 1 | The app runs on PostgreSQL only | App container environment has no `TURSO*`, `LIBSQL*`, `RENDER*` or `FIREBASE*` variables. After importing `goengine.workbench.app`, `goengine.cli` and `goengine.pipeline`: `libsql_client loaded: False`, `goengine.turso_db loaded: False`. Connection URL comes from `THIRDEYE_DATABASE_URL` (`secrets/dev/app.env`, role `thirdeye_app`). | PASS |
| 2 | Every module uses the PostgreSQL connection layer | `goengine/db.py: connect()` → `goengine/pg.py: connect_url()` (psycopg 3 + pool). The only other `sqlite3.connect` calls in `goengine/` are in `seed_tn.py`, which is dead code with no importer and is listed for cleanup. The `/healthz` probe uses `pg.connect_url(..., pooled=False)`. `sqlite3` remains only as type hints (no runtime effect) and in the migration tools. | PASS |
| 3 | All 44 tables, constraints, indexes and triggers match the code | Column-by-column comparison of live PostgreSQL `information_schema` against the code's SQLite-era schema (`tools/migration/fixtures/turso_era_schema.sql`):<br>• 44/44 tables and **469/469 columns**;<br>• **0 differences** in type mapping, nullability or defaults;<br>• **27/27** CHECK and **15/15** UNIQUE constraints;<br>• 45 primary keys;<br>• **51** foreign keys (deferrable, initially immediate);<br>• **95** indexes = 35 explicit + 45 PK + 15 unique;<br>• **8/8** immutability triggers;<br>• functions `te_raise_immutable` and `safe_real`. | PASS |
| 4 | Explicit migrations work, are idempotent, and record checksums | On a disposable DB, first `up` applied `[1]` and the second `up` applied `[]`. `schema_migrations` records V001 with its SHA-256. Dev: `migrate verify` → "schema at head V001; checksums match". The checksum-drift refusal is covered by `tests/test_healthz.py`. | PASS |
| 5 | Startup performs no DDL | A disposable DB had an **event trigger on `ddl_command_start`** logging every DDL. Over **3 cold app starts**, requests to `/healthz`, `/`, `/orders`, `/districts`, `/login` and `/setup` (18 requests, all 200/303), and an extra `init_db()`, **0 DDL statements** were logged. Code trace: `init_db()` (`goengine/db.py`) only calls `migrations.assert_at_head()`. Startup does perform DML: the existing agent-key bootstrap (`app._bootstrap_agent_key_from_env`, 1 `agent_keys` row and 1 audit row, idempotent) and the optional admin bootstrap (off unless `THIRDEYE_ADMIN_*` is set). | PASS (DML bootstrap noted, D-10) |
| 6 | App and agent databases are separate | `thirdeye_app` connects to `thirdeye` and is **refused** on `thirdeye_agent` (permission denied). `thirdeye_agent` connects to `thirdeye_agent` and is **refused** on `thirdeye`. Database ACLs: `thirdeye` = owner + `thirdeye_app=c`; `thirdeye_agent` = owner + `thirdeye_agent=c`; PUBLIC revoked. Both databases are at V001 (45 tables each, including `schema_migrations`). | PASS |
| 7 | App credentials have least privilege | `thirdeye_app`: CREATE TABLE, ALTER TABLE, DROP TABLE and CREATE FUNCTION are all refused (InsufficientPrivilege); read/write of data works (`tools/dev/check_db_privileges.py`). | PASS |
| 8 | Volumes persist | Earlier today: counts, migration record and a marker file were identical after `restart`, `up --force-recreate` and `down`/`up` (`ThirdEye_Stage1_PostgreSQL_Implementation_Progress_Report.md`). The current dev DB still holds the rows created since, so data has persisted across the day's operations. | PASS |
| 9 | The database is private | `docker port thirdeye-postgres-1` → no published ports (`5432/tcp` internal only). Only `app` is published, on `127.0.0.1:8000`. The disposable `test-db` is published on `127.0.0.1:55432` while running (dev overlay only). | PASS |
| 10 | Test suite on PostgreSQL | In the image: **820 passed, 0 failed, 1 skipped**. Migrator tests: 18/18. | PASS |

## Current dev database contents (no data seeded yet)

`users` 1 and `sessions` 1: Sitha created the first admin through `/setup`. Plus `audit_log` 3, `agent_keys` 1 (bootstrap), `engagement_events` 2 (from my page checks earlier). Database sizes: `thirdeye` 10 MB, `thirdeye_agent` 10 MB.

## Tools added for these checks (committed)

- `tools/dev/check_db_privileges.py`
- `tools/dev/check_db_separation.py`
- `tools/dev/certify_startup_and_seed.py`: disposable DB only; covers migration idempotence, the DDL event-trigger proof and the seed rehearsal.
