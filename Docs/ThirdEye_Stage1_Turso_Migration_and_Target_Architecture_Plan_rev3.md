> Superseded on 11 Dec 2026 by ThirdEye_Stage1_Migration_Plan_rev3.md (authoritative). Kept for history.

# Third Eye — Stage 1 Turso migration and target architecture plan (revision 3)

_11 December 2026 · for Sitha's decision · nothing in this plan has been run_

This revision updates the migration parts of `ThirdEye_Stage1_Discovery_and_Docker_Plan_rev2.md` (section 4) and of the first discovery report (sections 7 and 8). The rest of rev2 still applies: the cleanup inventory, the Docker image design and the acceptance gates. The exception is anything that depends on the database decision in section 2 below. Findings are in `ThirdEye_Stage1_Discovery_Report_rev2.md`.

## 1. Fixed requirements (from Sitha, 11 Dec 07:58 UTC)

1. Migrate **all** production data from Turso: GO records, metadata, original PDFs, extraction results, provenance, audit history, users and relationships. No empty start, and no PDF is discarded.
2. Migrate every PDF in `document_blobs` and check each one against its original SHA-256.
3. Keep **no permanent backup or PDF archive on the laptop.**
4. The laptop runs the Docker app for development and manual testing only. Sitha runs the extraction agent by hand after the migration.
5. Production on **MilesWeb runs on its own.** The laptop is never needed for crawling, OCR, storage or availability.
6. Turso and its integration are **not deleted** until the full migration and reconciliation pass.
7. The database target is decided by Sitha, not chosen silently.

## 2. Decision needed: SQLite or PostgreSQL

The December 11 plans assumed SQLite. Sitha has now mentioned PostgreSQL. Both are workable. The facts below come from measurements of the code.

### Background

Turso runs **libSQL, which is SQLite**. The app already runs on SQLite in development and in all 815 tests. Its database code is SQLite-specific in these places (counts across `goengine/`):

| SQLite-specific item | Count | What PostgreSQL would need |
|---|---|---|
| `sqlite3.Connection` type hints / `sqlite3.Row` | 306 / 58 | A connection adapter or a type change in every module (53 files) |
| `execute()` calls using `?` placeholders | ~511 | An adapter that converts placeholders, or rewriting the statements |
| `cursor.lastrowid` | 36 | `INSERT … RETURNING id` |
| Write-protection triggers using `RAISE(ABORT)` | 8 | Rewriting as PL/pgSQL trigger functions |
| `AUTOINCREMENT` keys | 38 | Identity columns, with sequences reset after the data load |
| `INSERT OR IGNORE` / `OR REPLACE` | 5 | `ON CONFLICT DO NOTHING / DO UPDATE` |
| `PRAGMA table_info` column migrations | 9 | `information_schema` queries |
| `strftime` / `julianday` / `group_concat` | 6 | PostgreSQL date and string functions |
| `BLOB` (PDF bytes) | 1 table | `bytea` |
| Loose SQLite typing (for example, text stored in an integer column) | unknown until export | A type audit; rows may be rejected on load |

### Comparison

| | **Option S — SQLite** (on a persistent Docker volume) | **Option P — PostgreSQL** (a container on the same Docker network) |
|---|---|---|
| Migration accuracy | **Near byte-for-byte**: same dialect, same column types, rowids, triggers and timestamps. Per-row hashes can match Turso exactly. | Rows are converted between dialects. Types, sequences and triggers are translated. Reconciliation compares values, not bytes. |
| App code changes | **None to the data layer.** Only the removal of the Turso branch. | Port of the data layer (table above), plus a PostgreSQL test database for the 815-test suite |
| Effort and risk in Stage 1 | Low. Matches the Stage 1 blueprint, which says no PostgreSQL unless a blocker is proven. | High. This is a database migration on top of the infrastructure migration, and regressions are possible anywhere in 53 modules. |
| Concurrency | One writer at a time (WAL mode). Runs with one uvicorn worker. Web, agent and background threads share it. Adequate at the current scale. | Many concurrent writers. Several workers are possible. Better if traffic or crawl volume grows. |
| Backups on MilesWeb | SQLite online backup API, plus copying the document volume | `pg_dump` and point-in-time recovery; mature tooling |
| Number of production migrations | Turso → SQLite now. A later move to PostgreSQL would be a **second** production migration. | **One** production migration: Turso → PostgreSQL |
| Containers | 1 app image (web and agent roles) | App image + PostgreSQL image + a volume |

### Recommendation

**Option S for Stage 1.** It gives the most accurate and best-verifiable copy of the production evidence, with no change to the application's data behaviour. That fits the evidence-first rule and Stage 1's "infrastructure only" scope. PostgreSQL would then be its own approved stage, after MilesWeb production is stable.

**Choose Option P** if avoiding a second production migration matters more to you than Stage 1 risk and timeline. In that case, the database port becomes part of Stage 1 and must pass the full test suite before any data is loaded.

The rest of this plan works for either option. Where they differ, it is marked **[S]** or **[P]**.

## 3. Document storage (applies to both options)

- **Keep `document_blobs` exactly as it is**, in the target database: the original PDF bytes ([P]: as `bytea`). Removing it would be a data-model change, so it is deferred.
- **Also write each PDF** to the app's document repository on a persistent volume, at the row's `stored_path`, because the app serves files from there.
- Both copies are checked against `documents.sha256`. These are the production storage locations themselves, not a backup.

## 4. Migration design with no permanent laptop backup

```
Turso (read-only token) ──► migrator container (SELECT only)
                               │
                               ▼
                 staging volume (temporary point-in-time snapshot)
                               │  verify (section 6)
                               ▼
              target database + document volume  ──► reconcile ──► manifest saved to Docs
                               │
              staging volume removed after a pass (with Sitha's approval)
```

1. **A separate migrator image** (`thirdeye-migrator`) is the only place `libsql-client` remains after the cleanup. It issues only `SELECT` statements and never uses the app's `db.connect()`, which would write schema changes and seed data on startup. It reads the token from a Docker secret mounted from Sitha's file, and never prints it.
2. **Staging** is a named Docker volume (`thirdeye-migration-staging`). It holds one point-in-time snapshot: a SQLite copy of every Turso table, plus `sqlite_master`. It exists only while the migration runs. It is removed once reconciliation passes and Sitha approves. No PDF folder or archive is kept anywhere else on the laptop.
3. **The target** is loaded from staging:
   - **[S]** a copy of the snapshot becomes `/data/thirdeye.db`, and the app's `init_db()` then runs locally (it is idempotent).
   - **[P]** a loader creates the translated schema, loads the rows in dependency order, resets the sequences, and creates the triggers last.
4. **What stays as evidence** is the **manifest**, saved in `Docs`:
   - per-table row counts, ID ranges and hash digests;
   - per-document SHA-256 pass/fail;
   - first and last timestamps;
   - foreign-key orphan counts.
   
   It contains **no PDF bytes, no passwords, no tokens and no personal data**.
5. **Turso stays the retained source**, untouched, until MilesWeb production is live with its own backups and Sitha decides to retire it. That is the safety net, so no laptop backup is needed.
6. **The laptop run is a rehearsal.** At production cutover, the **same migrator image runs on the MilesWeb VPS**, Turso → MilesWeb directly. Production data does not pass through the laptop, and the laptop is not part of production.

**Please confirm:** the laptop's **development database** will hold a working copy of production data, including user and citizen accounts (scrypt password hashes, emails), so that you can test against real records. It is not a backup. However, it is a copy on the laptop. The alternatives:
- (a) Accept it, and reset the dev volume after Stage 1 acceptance.
- (b) Rehearse on the laptop, verify, then empty the dev volume and test only on MilesWeb.

## 5. Credentials (read-only only)

- **Needed:** the Turso database URL and one **read-only** database token, about 7 days' expiry. No write token, no platform token, no account login.
- **How to create it:** in the Turso dashboard, open the database → Create Token → **Read-Only**. With the CLI: `turso db tokens create <db-name> --read-only --expiration 7d`.
- **Where to put it** (do not paste it in chat): `C:\Users\Sithanandham\.thirdeye-secrets\turso-readonly.env`, containing
  ```
  TURSO_RO_DATABASE_URL=libsql://<db-name>-<org>.turso.io
  TURSO_RO_AUTH_TOKEN=<token>
  ```
  Then lock the file to your account:
  ```powershell
  icacls "$env:USERPROFILE\.thirdeye-secrets\turso-readonly.env" /inheritance:r /grant:r "$($env:USERNAME):(R,W)"
  ```
  The different variable names mean the app itself can never pick the token up.
- **For the MilesWeb cutover:** a fresh read-only token is created at that time and kept in a file with 600 permissions on the VPS. Revoke both tokens afterwards.

## 6. Verification (all must pass; none assumed)

1. **Schema:** every table, index and trigger in Turso's `sqlite_master` is present in the target, or has a documented equivalent **[P]**.
2. **Counts and IDs:** row counts, MIN/MAX id and the sequence high-water mark are identical for all tables.
3. **Row content:**
   - **[S]** the SHA-256 of an ordered canonical dump of each table is identical between Turso and the target;
   - **[P]** values are compared per column after normalisation, and every difference is listed.
4. **PDFs:** for **every** `documents` row:
   - its blob exists;
   - `length(blob)` equals `byte_size`;
   - `sha256(blob)` equals `documents.sha256`;
   - the file at `stored_path` exists and has the same SHA-256.
   
   Any mismatch or missing blob fails the migration and is listed by document ID. No silent skip.
5. **Relationships:** `PRAGMA foreign_key_check` **[S]** or FK constraint validation **[P]** passes. Orphans are reported (Turso may already contain some; they are reported, not "fixed").
6. **Integrity:** `PRAGMA integrity_check` **[S]**. The audit log count and last entry match Turso.
7. **Function:**
   - existing users log in with their current passwords;
   - roles are unchanged;
   - GO pages, citizen PDF downloads, the review queue and audit screens show the migrated records;
   - the full test suite passes in the image.
8. **Re-run check:** a second export run, with no new writes in between, gives an identical manifest. This proves the export is deterministic.

## 7. Cutover sequence (later, after Stage 1 acceptance)

1. Verify that the MilesWeb VPS can reach the tn.gov.in portals. Production crawling depends on this, so that the laptop is never needed.
2. Freeze the hosted app (maintenance or read-only), or take a final delta export. **Sitha decides.**
3. Run the migrator on the VPS, verify (section 6), start production, and run smoke tests.
4. Keep Turso read-only and untouched for an agreed retention period. Retire it only on Sitha's explicit approval.

## 8. Order of work and removal gates

1. Sitha decides S or P, confirms the dev-data handling (section 4) and saves the token file.
2. Write the migrator. **Show it to Sitha before the first run.**
3. Laptop rehearsal: export, verify, load, reconcile, and save the manifest to Docs.
4. Docker image (Tesseract eng + tam) and compose file, **[P]** plus the PostgreSQL container and the data-layer port; tests in the image.
5. Sitha's manual acceptance on localhost.
6. **Only then:** remove the Turso branch, `turso_db.py`, `libsql-client` from the app, Render and FastAPI Cloud files, one group at a time with tests after each. Turso the service is not touched. The final cleanup inventory goes to Sitha for approval first.

## 9. Decisions requested from Sitha

1. **Database:** Option S (recommended for Stage 1) or Option P.
2. **Dev data on the laptop:** (a) or (b) from section 4.
3. **Cutover:** freeze the hosted app, or final delta export.
4. **Sessions:** keep migrated login sessions, or end them so every user signs in again (recommended).
5. The Turso database name and host, and the read-only token file in place.
