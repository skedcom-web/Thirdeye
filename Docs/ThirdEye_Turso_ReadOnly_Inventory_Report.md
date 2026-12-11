# Third Eye — Turso read-only inventory report

_11 December 2026 · run from Sitha's laptop (`D:\Projects\Thirdeye`, branch `stage1-postgres`) inside the migrator container `thirdeye-turso-migrator:local` · source: `libsql://third-eye-skedcom-web.aws-ap-south-1.turso.io` (database `third-eye-skedcom-web`)_

**Scope.** Inventory only. No export, import, seeding or PostgreSQL change was made, nothing was written to Turso, and the token was never displayed. Every statement sent to Turso was a single `SELECT`, enforced in code by `_assert_select`. The inventory read schema metadata via the `pragma_*` table functions inside `SELECT` and created no temporary objects.

## 1. Decisions and overrides

| When | Decision | Effect |
|---|---|---|
| 11 Dec, 17:57 and 18:05 IST | Two tokens were presented as read-only. Both carried the access claim `a = "rw"` and **no expiry** (`exp` absent). The tool refused both before opening a connection. | Logged; no Turso access. |
| 11 Dec, 18:07 IST | **Sitha (owner):** "we are in development only and no harm with tokens... u can use the new token". | The inventory ran with the explicit flag `--allow-read-write-token`. The flag prints a warning; without it the tool still refuses tokens that are not read-only. **The SELECT-only code guard was the only write protection for this run.** |
| Carried forward | Do not revoke tokens now. Turso invalidates all of a database's tokens at once, which would cut off the hosted FastAPI Cloud app. | Invalidating the old tokens is a **cutover-stage action**. |

## 2. Verified results (measured on 11 Dec 2026, 18:08–18:12 IST)

### 2.1 Connectivity and identity

- **Connected.** `SELECT 1` succeeded; the first request took 401 ms. Host: `third-eye-skedcom-web.aws-ap-south-1.turso.io`. `sqlite_master` holds 45 tables (44 application tables + `sqlite_sequence`), 54 indexes (including automatic ones) and 8 triggers.
- **Schema fingerprint** (SHA-256 of `sqlite_master`): `bf71f7be2a8ec23a9b14c3dbdcd451650816a845683d42bfe642e97680229c69`.

### 2.2 Size

- **Database: 5,345,980,416 bytes (5.35 GB)** = 1,305,171 pages × 4,096 B, read with `pragma_page_count` and `pragma_page_size`. This confirms the September figure.
- **PDF blobs: 3,162 blobs, 5,187,658,749 bytes (5.19 GB, 97 % of the database).** The largest PDF is 18,827,856 bytes (18.8 MB). Declared `documents.byte_size` total: 5,187,658,749 bytes, an exact match.
- **Total rows: 217,405** across 44 tables. 28 tables hold data; 16 are empty.

### 2.3 Per-table row counts (exact)

| Table | Rows | | Table | Rows |
|---|---:|---|---|---:|
| go_field_candidates | 75,684 | | sessions | 15 |
| audit_log | 53,004 | | network_connectivity_tests | 5 |
| extraction_pages | 24,195 | | crawl_runs | 4 |
| go_fields | 19,144 | | crawl_evidences | 4 |
| ocr_pages | 18,307 | | agent_keys | 2 |
| agent_sync_log | 4,997 | | states | 1 |
| extractions | 3,170 | | users | 1 |
| go_records | 3,170 | | citizen_users | 1 |
| discovered_documents | 3,162 | | system_settings | 1 |
| documents | 3,162 | | network_diagnostic_runs | 1 |
| document_blobs | 3,162 | | **empty (0 rows):** source_certifications, golden_documents, golden_annotations, certification_benchmark_runs, extraction_failures, calibration_snapshots, departments, certification_jobs, escalations, diagnostic_reports, citizen_sessions, saved_searches, saved_records, download_log, go_record_revisions, backlog_campaigns | 0 |
| document_categories | 3,162 | | | |
| ocr_runs | 2,885 | | | |
| sources | 41 | | | |
| engagement_events | 39 | | | |
| districts | 38 | | | |
| extraction_requests | 25 | | | |
| source_versions | 23 | | | |

**Keys:**
- Primary keys: `id` on 39 tables; `document_id` on `document_categories` and `document_blobs`; `key` on `system_settings`; `token` on `citizen_sessions`; `(citizen_id, record_id)` on `saved_records`.
- 51 foreign keys.
- AUTOINCREMENT high-water marks (`sqlite_sequence`) are recorded for 24 tables. Several are higher than the current row count, for example `go_records` 5,651 and `go_field_candidates` 104,192: rows were deleted in the past. The migration keeps ids and continues numbering above these marks.

### 2.4 Third Eye functional data

| Area | Tables (rows) |
|---|---|
| GO records and identities | go_records 3,170; go_fields 19,144; go_field_candidates 75,684; go_record_revisions 0 |
| Original documents and PDFs | discovered_documents 3,162; documents 3,162; document_blobs 3,162; document_categories 3,162 |
| Extraction | extractions 3,170; extraction_pages 24,195; extraction_failures 0 |
| OCR | ocr_runs 2,885; ocr_pages 18,307 |
| Source registry | sources 41; source_versions 23; crawl_runs 4; crawl_evidences 4; source_certifications 0 |
| Geography | states 1; districts 38 |
| Review, approval and audit | audit_log 53,004 (last entry **2026-09-25 14:46 UTC**); escalations 0; backlog_campaigns 0 |
| Users, roles and sessions | users 1; sessions 15; agent_keys 2 |
| Citizen-facing | citizen_users 1; citizen_sessions 0; saved_searches 0; saved_records 0; engagement_events 39 |
| Agent and sync | extraction_requests 25; agent_sync_log 4,997 |
| Diagnostics and settings | network_connectivity_tests 5; network_diagnostic_runs 1; system_settings 1 |

`go_records` and `extractions` (3,170) exceed `documents` (3,162) by 8, which suggests a few documents have more than one record (for example re-parses). The duplicate check (`find_duplicate_pending_records`) and the canonical-identity counts are computed **from the local staging copy after the export**, at no Turso read cost. They are not computed here, because the inventory method was not extended for this run.

### 2.5 Data integrity

- **Foreign-key orphans: none.** `pragma_foreign_key_check` returned 0 rows.
- **Type mismatches: none.** In every column, every stored value's SQLite type matches its declared type. `REAL` columns holding integer values are allowed: they are exactly representable in `DOUBLE PRECISION`.
- **NOT NULL columns containing NULL: none.**
- **NUL characters in text: none.**
- **Schema difference against the code: one column.** `extraction_pages.normalized_text` exists in the code and the PostgreSQL schema but **not in Turso**. It was added by the "Tamil numeral normalization" change after Turso started blocking writes, so that `ALTER TABLE` never ran there. The loader handles it: the column is reported as "PostgreSQL-only; loaded rows get its default". The default is NULL, which in this column means "unchanged from `text`". This is not a blocker; it is listed as an intentional difference.

### 2.6 PDF and document integrity

| Check | Result |
|---|---|
| Documents / blobs | 3,162 / 3,162 |
| Documents without a blob | **0** |
| Blobs without a document | **0** |
| Size mismatches (`length(data)` vs `documents.byte_size` vs `document_blobs.byte_size`) | **0** |
| Stored vs recalculated SHA-256 | **Sample of 20 blobs spread evenly over the id range: 20/20 match.** This is a sample, not a full verification. Every one of the 3,162 blobs is hashed and compared during the export, and again after the PostgreSQL load (bytes read back from PostgreSQL). |

## 3. Estimates

- **Turso rows read.**
  - Quick pass: a few hundred.
  - Full inventory: about 0.5 M (one pass per table, plus the FK check and the document checks).
  - Export: about **0.22 M**, one read per row, plus 44 one-row drift checks.
  - A full SHA-256 check inside the inventory would add only 3,162 rows but about **5.19 GB of transfer**. That duplicates the export, so it was not run; the export does it anyway.
- **Turso plan allowance.** It cannot be read with a database token: plan and usage are only visible in the Turso dashboard. The total of about 0.7 M rows is a very small fraction of any published Turso plan's monthly rows-read allowance that I am aware of. **Sitha should confirm the plan's current usage in the dashboard before the export.** Writes are blocked on the plan, but reads worked throughout.
- **Disk needed:**
  - staging copy ≈ 5.35 GB;
  - PostgreSQL ≈ 5.2 GB of PDF bytes (BYTEA/TOAST; PDFs do not compress further) + ≈ 0.2 GB of other data and indexes;
  - WAL during the load ≈ 1–2 GB at peak, recycled at checkpoints;
  - headroom.
  
  **Total ≈ 13–15 GB. The earlier 20 GB working estimate remains valid, with margin.** The exporter refuses to start below 25 GB free.
- **Available storage:** `C:` (which holds Docker Desktop's disk) had **44.6 GB free**. The Docker VM reports 897 GB, but that disk is sparse and backed by `C:`. Docker currently uses 24.4 GB for images, 2.1 GB for volumes and 39.5 GB for build cache, of which 19.5 GB is reclaimable but belongs partly to other projects, so I have not touched it.
- **Duration.** Request latency is about 0.4 s.
  - Export: 3,162 PDF fetches in batches of up to 5 PDFs or 32 MB, plus about 430 small-table pages. Estimated **45 min – 2 h**, depending on Turso throughput.
  - Load into PostgreSQL: **10–20 min**.
  - Reconciliation, which streams every table and every PDF from both sides: **10–20 min**.

## 4. Warnings

1. **The token is read-write and has no expiry** (owner-accepted). Nothing in this tool can write to Turso, but the token itself could. It stays only in `C:\Users\Sithanandham\.thirdeye-secrets\turso-readonly.env`. Invalidating the tokens is a cutover-stage action (section 1).
2. **The Turso plan blocks writes** (since about 28 Sep 2026). The source has therefore effectively been **frozen** since its last audit entry on 25 Sep 2026, which lowers the risk of changes during the export. The export still runs a `MAX(rowid)` drift check per table.
3. **The dev PostgreSQL is no longer completely empty.** When the app started on the empty database, its existing start-up bootstrap wrote **1 `agent_keys` row and 1 `audit_log` row** (from `THIRDEYE_BOOTSTRAP_AGENT_KEY`). My page checks added **2 `engagement_events` rows**. The loader will therefore refuse to load, as designed. Resetting the dev database is part of the migration plan (section 6) and needs Sitha's approval.
4. After the load, the app's start-up bootstrap would add the dev agent key again. So reconciliation runs **before** the app is started on the migrated data. That one bootstrap row is then a documented, intentional post-reconciliation difference.

## 5. Migration blockers

**None in the source data.** There are no type mismatches, NUL characters, orphans, missing blobs or size mismatches, and the 20-blob sample matched.

**One procedural precondition:** the dev destination must be empty again (warning 3). This needs Sitha's approval.

## 6. Migration readiness assessment

**Ready to migrate**, subject to Sitha's approval of the plan below:
- the source is consistent, sized at 5.35 GB, and effectively frozen;
- the tools are tested: 18/18 migrator tests, including resume after an interruption and tamper detection;
- the disk headroom is sufficient (44.6 GB free against about 15 GB needed);
- the only open precondition is resetting the dev destination.

## 7. Evidence files (in `D:\Projects\Thirdeye\Docs\turso_inventory`)

- `turso_source_inventory_quick_20261211T123844Z.json` / `.md` (quick pass)
- `turso_source_inventory_full_20261211T124251Z.json` / `.md` (full pass: the machine-readable manifest)
- `turso_inventory_execution_log.txt` (non-sensitive log: both token refusals, the owner override, each step and its output; verified to contain no token)
- `SHA256SUMS.txt` (checksums of every file above and of this report)

The files contain counts, types, keys and hashes only. They contain no row values, passwords, session tokens, personal data or PDF content.
