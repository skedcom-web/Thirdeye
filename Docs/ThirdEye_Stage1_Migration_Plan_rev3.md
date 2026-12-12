> Superseded on 11 Dec 2026 by ThirdEye_Stage1_PostgreSQL_Architecture_and_Migration_Plan_rev4.md: the SQLite target is replaced by PostgreSQL. Kept for history.

# Third Eye Stage 1: migration plan, revision 3.1

_11 December 2026. Supersedes the data and migration sections of revision 2 (`ThirdEye_Stage1_Discovery_and_Docker_Plan_rev2.md`) and of the preparation report (`ThirdEye_Stage1_Discovery_and_Turso_Migration_Preparation_Report.md`). The cleanup inventory and Docker design in revision 2 still apply except where this document changes them. Status: database target decided (section 0). Nothing has been deleted, pushed or deployed, and nothing has connected to Turso._

## 0. Decision record

**11 Dec 2026, 14:01 IST. Sitha chose Option C: SQLite now, PostgreSQL later.** Reasoning, in Sitha's words: first achieve a faithful, evidence-verified migration from Turso without rewriting the existing data layer; PostgreSQL should be a separate, properly tested architectural stage before MilesWeb production, if justified.

Conditions attached to the decision:

1. Preserve all production records, original PDF blobs, SHA-256 hashes, relationships and audit history.
2. No permanent laptop backup or separate PDF archive.
3. The laptop database is only a temporary development and manual-testing copy.
4. The process for removing the local production-data copy after acceptance is documented (section 4a).
5. MilesWeb production receives its data directly from Turso at the future cutover, not from the laptop.
6. Turso is not removed until migration and reconciliation succeed and Sitha approves the cleanup.
7. The Docker-first infrastructure migration continues. No UI modernization.

Still open: Turso database name and host, read-only token file, cutover freeze vs re-export, optional masking of citizen data in the dev copy.

## 1. What changed since revision 2

| Topic | Revision 2 | Revision 3 (Sitha, 11 Dec, 13:28 IST) |
|---|---|---|
| Laptop data | Expected an agent data folder to recover | **None exists.** It's a new laptop. The search is closed |
| Source of truth | Turso plus agent folder | **Hosted Third Eye and its Turso database only** |
| PDFs | Copy blobs out to a `documents/` folder | Blobs migrate into the target database. **No separate PDF archive and no permanent backup on the laptop** |
| Laptop role | Runs the Docker app | Development and manual testing only. Sitha runs the extraction agent by hand after migration |
| Production | MilesWeb later | Must run fully on MilesWeb. **The laptop is never needed** for crawling, OCR, storage or uptime |
| Database target | SQLite | **Open decision: SQLite or PostgreSQL** (section 3) |

Unchanged: Turso and its integration stay until the full migration and reconciliation pass. Nothing destructive happens without Sitha's approval.

## 2. Data to migrate

Everything in the production Turso database, read with a read-only token:

- GO records, fields, field candidates, revisions and identity columns (`go_records`, `go_fields`, `go_field_candidates`, `go_record_revisions`)
- documents and their **original PDF bytes** (`documents`, `document_blobs`)
- extraction results and OCR (`extractions`, `extraction_pages`, `ocr_runs`, `ocr_pages`, `extraction_failures`, `extraction_requests`)
- provenance and acquisition history (`sources`, `source_versions`, `crawl_runs`, `crawl_evidences`, `discovered_documents`, `download_log`, `source_certifications`)
- audit history (`audit_log`), reviews and escalations
- staff users, roles, agent keys, citizen accounts, saved searches and records, engagement
- geography, departments, golden set, certification and diagnostics tables, system settings

The export reads the live table list from Turso itself. If a table exists there that the code doesn't know, it's still exported and flagged, never dropped.

**Session tables** (`sessions`, `citizen_sessions`) are exported for completeness but cleared in the working copy. Old login tokens shouldn't carry over to a new environment, so everyone simply logs in again. Clearing them is the only intentional difference, and the reconciliation report lists it.

## 3. Database target: SQLite or PostgreSQL

The December 11 plan says SQLite. You mentioned PostgreSQL. Here's what each one means for this codebase.

### What the code looks like today

Turso is libSQL, a fork of SQLite. The app talks to it through Python's `sqlite3` interface, written in SQLite's SQL dialect. Measured in `goengine/`:

| SQLite-specific usage | Count |
|---|---|
| `conn.execute(...)` calls with `?` placeholders | ~515 |
| `sqlite3.` references (Row, Connection, errors) | 335 |
| `cursor.lastrowid` | 35 |
| `AUTOINCREMENT` columns | 38 |
| Protective triggers using SQLite `RAISE(ABORT)` (audit log, documents, golden set, source versions) | 8 |
| `INSERT OR IGNORE / OR REPLACE` | 5 |
| `PRAGMA` (WAL, foreign keys, table_info for migrations) | 5 |
| `executescript` schema loads | 4 |
| SQLite date functions | 9 |
| Test files that use `sqlite3` directly | 14 |

### Option A: SQLite (recommended for Stage 1)

- **Migration fidelity:** Turso to SQLite is the same engine and dialect. IDs, timestamps (stored as text), blobs and triggers copy across unchanged. Reconciliation can compare row-by-row hashes exactly.
- **Code change:** none to the data layer. Only the Turso branch is removed later.
- **PDFs:** stay in `document_blobs` inside the database file. The app already writes a PDF to its working folder inside the Docker volume only when OCR or reprocessing needs it (`repository.ensure_file_on_disk`), so there's no separate archive.
- **Production on MilesWeb:** one database file on a persistent volume, plus nightly online backups on the VPS (production backups belong there, not on the laptop).
- **Limits:** one writer at a time and one app worker. That fits today's usage, an admin team plus one agent. Database size grows with the PDFs. Several GB is fine for SQLite, but backups get larger.
- **Scope:** matches the blueprint, which says not to add PostgreSQL in Stage 1 unless a verified blocker requires it.

### Option B: PostgreSQL now

- **Code change:** the data layer has to be ported: every `?` placeholder, `lastrowid` (becomes `RETURNING id`), `AUTOINCREMENT` (becomes identity columns), `INSERT OR ...` (becomes `ON CONFLICT`), PRAGMA-based migrations, `executescript`, date functions, and all 8 triggers rewritten in PL/pgSQL. It also adds a driver (psycopg) and a second container. The 14 test files and their fixtures need rework.
- **Migration fidelity:** types have to be converted (BLOB to `bytea`, text timestamps kept as text or converted), sequences reset to max id, triggers recreated. Row hashes need a normalised comparison because the two engines represent values differently. It's doable, but it's a transformation, not a copy.
- **Risk:** the regression baseline (815 tests) can't directly prove behaviour is unchanged while the database layer itself is being rewritten.
- **Gain:** concurrent writers, several app workers, mature tooling for backups and replication. That matters if MilesWeb production will have heavy simultaneous use.
- **Scope:** it's a database redesign. Under the blueprint, it would be its own stage with its own approval.

### Option C: SQLite now, PostgreSQL as Stage 2

Do Stage 1 on SQLite. Write the export manifest in a database-neutral format (counts, IDs, per-document SHA-256, normalised row hashes) so the same checks can verify a later SQLite to PostgreSQL move. If PostgreSQL turns out to be needed, it gets its own plan before MilesWeb go-live.

**Recommendation: Option C.** It gets production data off Turso faithfully, with the least change and the strongest proof. It keeps PostgreSQL open on its own merits instead of mixing it into the infrastructure move. This is your decision, and implementation of the database target waits for it.

## 4. Migration process (no permanent laptop backup)

Turso remains the source of truth, with its own provider-side backups, until production cutover is accepted. Nothing on the laptop is treated as a backup.

1. **Read-only access.** You create a read-only Turso token and save it in `C:\Users\Sithanandham\.thirdeye-secrets\turso-readonly.env` as `TURSO_RO_DATABASE_URL` and `TURSO_RO_AUTH_TOKEN`. Don't paste it in chat. The names differ from the app's own `TURSO_*` variables, so the app can never connect to Turso with it by accident.
2. **Export tool.** A standalone script (only `SELECT` statements, never the app's connection code, which writes on startup), shown to you before it runs. It runs in a throwaway container, so nothing is installed on the laptop.
3. **Staging.** Output goes into a Docker volume named `thirdeye-migration-staging`, not into a laptop folder:
   - the exported database
   - `export_manifest.json`: per-table row counts, min/max IDs, normalised row hashes, foreign-key orphan counts, and for every document its ID, byte size and SHA-256
4. **Document verification.** For every `documents` row: a matching `document_blobs` row exists, its byte size matches, and `sha256(blob)` equals `documents.sha256`. Any mismatch or missing blob stops the migration and is reported by document ID. Nothing is silently skipped.
5. **Load and reconcile.** The verified export is copied into the dev app's data volume. The app starts against local data only, and its startup schema check runs locally. Then everything is compared against the manifest:
   - counts, IDs and row hashes
   - every blob re-hashed again
   - `integrity_check` and `foreign_key_check`
   - audit log count and last entry
   - users and roles can log in
   - spot checks of GO pages, PDFs, review queue and audit screens
6. **Functional tests.** The full regression suite runs in the image, plus English and Tamil OCR checks, persistence across restart and recreate, and your manual testing.
7. **Staging cleanup.** After reconciliation passes and you approve, the staging volume is deleted. Only the dev working copy remains, and it's disposable: it can be wiped and re-exported from Turso at any time. The manifest and reconciliation report (metadata only: no PDFs, no secrets) are saved in `D:\Projects\Thirdeye\Docs`.
8. **Production cutover (MilesWeb stage, not now).** The same export tool runs on the MilesWeb VPS directly from Turso, so the laptop isn't in the chain. It reconciles against a fresh manifest, after a freeze or a final re-export (decision pending). Production backups are configured on the VPS. Turso stays untouched until you decide to retire it.

## 4a. Removing the local production-data copy after acceptance

Run after Sitha accepts Stage 1, or any time Sitha asks. Each step is shown to Sitha before it runs and recorded in a removal note in Docs.

1. Stop the stack: `docker compose down` (this does not touch data yet).
2. List what holds production data and its size: the dev data folder `${THIRDEYE_DATA_ROOT}/server` (database, WAL files and any PDF working files written by OCR) and `${THIRDEYE_DATA_ROOT}/agent`, plus the `thirdeye-migration-staging` volume if it still exists. Confirm the list with Sitha.
3. Delete them: remove the dev data folders, and `docker volume rm thirdeye-migration-staging`. Also run `docker image prune` for any throwaway migrator image (images hold no data, but this keeps the laptop clean).
4. Verify: the folders and the volume no longer exist; `docker volume ls` and a search of the data root find no `thirdeye.db*` file.
5. Revoke the read-only Turso token (Turso dashboard), then delete `C:\Users\Sithanandham\.thirdeye-secrets\turso-readonly.env`.
6. Record in `D:\Projects\Thirdeye\Docs` what was removed, when, and the verification result. The manifest and reports stay, since they hold no PDFs, passwords or personal data.

Afterwards, the laptop can still run the app on a fresh, empty dev database, or a fresh copy can be re-exported from Turso (or later MilesWeb) by repeating section 4.

**Privacy note:** the dev copy on the laptop contains real production data, including staff password hashes and citizen account emails. It lives only inside the Docker volume, is bound to `127.0.0.1`, and isn't copied anywhere else. If you'd prefer citizen personal data masked in the dev copy, say so. It would be a reversible step applied only to the dev copy, never to the migrated production data.

## 5. Production independence on MilesWeb

- Both containers run on the VPS from the same versioned image: the web app and the extraction agent (crawling and OCR). Data and PDFs live on the VPS volume. The laptop is never required.
- **Verified risk to check early:** Render couldn't reach tn.gov.in at all (TCP blocked), which is why the agent moved to a local PC. Whether a MilesWeb VPS can reach the TN portals hasn't been tested. The app's own network diagnostics should be run from the VPS before go-live. If it's blocked, that's a production blocker to solve then, for example a different VPS region or an approved egress proxy via `THIRDEYE_PROXY`. It's listed now so it doesn't surprise anyone later.
- On the laptop, you run the agent by hand against the local Docker app for development.

## 6. Cleanup timing (unchanged rule)

Turso code (`turso_db.py`, the branch in `db.py`, `libsql-client`, its tests), `render.yaml`, `Procfile` and `main.py` are removed only after:

- migration and reconciliation pass
- functional tests pass
- you approve the final cleanup inventory

The export tool keeps its own small libSQL dependency inside its throwaway container, so it stays usable for the MilesWeb cutover after the app no longer depends on Turso.

## 7. Acceptance gates (data part, updated)

1. Read-only access confirmed by decoding the token's permission claim locally (it must say read-only). No write is ever attempted against Turso, not even as a test.
2. Export complete: every live table present; counts and max IDs recorded.
3. Every document's blob present, and its SHA-256 matches `documents.sha256`: 100%, listed by count.
4. Reconciled local database matches the manifest, apart from the documented session reset.
5. Integrity and foreign-key checks clean.
6. Regression suite, OCR (eng and tam), persistence and your manual acceptance pass.
7. Staging removed after approval. No PDF archive or backup left outside the dev volume.

## 8. What's needed from Sitha

1. ~~Database target decision~~: decided 11 Dec, SQLite now, PostgreSQL later (section 0).
2. **Turso database name and host** (not secret), and the **read-only token file** in place (section 4, step 1).
3. **Cutover approach**: freeze the hosted app or re-export just before switching (already asked).
4. Optional: whether to mask citizen personal data in the laptop dev copy.
