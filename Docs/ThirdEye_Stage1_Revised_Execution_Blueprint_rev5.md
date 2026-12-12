# Third Eye Stage 1 — revised execution blueprint (rev 5)

_11 December 2026 · branch `stage1-postgres` (local, not pushed) · supersedes the data strategy of rev 4 · **plan only: nothing in sections 5–8 has been executed**_

## 0. Decision record

**Sitha, 11 Dec 2026, 18:25 IST: "Revised Stage 1 direction".**
- Do **not** migrate the historical 5.35 GB Turso dataset. Build a clean PostgreSQL-native environment and acquire **fresh Tamil Nadu GOs from official sources**, department by department, using the **existing** registry, crawler, agent and ingestion workflows.
- PostgreSQL 16 in Docker is the permanent database.
- Preserve all functionality, business rules, extraction logic, audit, provenance and safeguards.
- Measure performance and improve it only on evidence.

**Kept for reference, unchanged:** the Turso database and tokens, the SQLite files, `tools/migration`, the inventory report and the migration plan. The plan is marked "Not executed — superseded".

**Boundaries:**
- Allowed now: reading the repository, tests and non-destructive checks.
- Not allowed:
  - contacting any government website before approval, including a reachability probe;
  - seeding the dev database before approval (gate 1);
  - push or merge;
  - UI or workflow redesign;
  - touching other products' containers, MilesWeb, DNS, TLS, the firewall or Nginx;
  - exposing secrets.

## 1. PostgreSQL readiness: certified (details in `ThirdEye_PostgreSQL_Baseline_Certification_Report.md`)

- **Runtime:**
  - PostgreSQL 16.16 is the only runtime database; the app holds no Turso variables and loads no libSQL code.
  - Every module goes through `goengine/pg.py`.
- **Schema:**
  - 44 tables, 469 columns, 27 CHECK, 15 UNIQUE, 45 PK and 51 FK constraints, 95 indexes and 8 triggers, all matching the code.
  - Migrations are idempotent and checksummed.
  - **0 DDL at startup**, proved with an event trigger over 3 cold starts and 18 requests.
- **Separation:**
  - The app and agent databases and roles are separate, and cross-database connections are refused.
  - The app role is refused DDL.
- **Storage and exposure:** volumes persist, and PostgreSQL publishes no host port.
- **Tests:** 820 passed, 0 failed, 1 skipped in the image; migrator tests 18/18.

## 2. Seed and reference data (details in `ThirdEye_Seed_and_Reference_Data_Report.md`; rehearsal only)

`thirdeye seed` creates:
- **1** state (Tamil Nadu);
- **38** districts (names match TN's districts; the codes are internal abbreviations);
- **41** sources: 3 critical portals plus 38 department listing pages on `www.tn.gov.in/go.php?dep_id=…&year=2026`, with dep_ids "verified on 2026-08-17" according to the code;
- **41** source versions;
- **1** system setting.

It creates no departments, GOs, documents or users. It is idempotent. The agent database needs the same seed.

## 3. Remaining Turso runtime dependencies (details in `ThirdEye_Turso_Runtime_Dependency_Register.md`)

**None active.**
- Dormant: the legacy branch in `db.connect()`, `turso_db.py`, `_tolerate_write_blocked`, and the `libsql-client` dependency in the app image.
- Deployment-only: `render.yaml`, `Procfile`, `main.py`.
- Text: 2 UI templates and a few comments.

A cleanup proposal follows after certification. Tokens are revoked only at cutover, because the hosted app still uses Turso.

## 4. Existing acquisition capability (from the code)

| Capability | How it works today | Values |
|---|---|---|
| Source registry | `sources` + `source_versions` (append-only); `registry.assert_approved` on registration | 41 seeded sources |
| Department sources | Adapter `tn_go_portal`. One source per department listing: `https://www.tn.gov.in/go.php?dep_id=<id>&year=<year>`. The GO portal directory `godept_list.php` links to every department. | 38 departments in `registry.SEED_SOURCES` |
| Department classification | `certification/categorize.py`: `department_bucket_for()` maps a department name to a bucket. The extracted department candidate is used when its confidence is ≥ 0.5, otherwise the source's department. | Buckets: `health`, `education`, `public_works`, `rural_development`, plus `other` |
| Allowlist | Checked at registration **and** after every redirect, on the final URL (`fetching.py:145`). An off-domain redirect is refused ("redirect left approved sources"). | Suffixes `tn.gov.in`, `tnega.org`, `nic.in`, `gov.in`; blocked `news.gov.in`, `pib.gov.in` (D-02) |
| Politeness | Per-host delay; one httpx client | `CRAWL_DELAY_SECONDS = 1.5` |
| Timeouts / size cap | Per request; the stream is aborted above the cap, and the abort is recorded as a safety-limit failure, not a network failure | `REQUEST_TIMEOUT_SECONDS = 60`; `MAX_DOCUMENT_BYTES = 100 MB` |
| TLS | Verified by default. A fallback without verification is only possible if the source has `allow_ssl_fallback = 1` (default 0), and it is then recorded (`ssl_verified = false`). | — |
| Retries / robots.txt | No automatic fetch retries (D-04); no robots.txt handling (D-03) | — |
| Batch limits (CLI) | `thirdeye run --source-id N --max-pages P --limit L` (crawl → download → parse). Also `crawl --source-id --max-pages`, `download --limit`, `parse --limit`. | Defaults: max-pages 5, limit 50 |
| Agent | `agent-daemon` claims `extraction_requests` queued in the app, runs them on its own database, and syncs through `/api/agent/sync/*` with the agent key. It processes a source **until exhausted**, with no total cap (D-05). The bounded alternative is `run` then `thirdeye sync --source-id`. | `_DISCOVERY_MAX_PAGES = 5`, batch syncs |
| Storage / integrity | Original PDF bytes go into `document_blobs` (BYTEA) plus a content-addressed file. SHA-256 is computed at download. `documents` is write-once (triggers). | — |
| Dedup / identity | `UNIQUE(discovered_id, sha256)`. Canonical identity (`go_identity.py`: `go_identifier`, `canonical_go_id`, `go_url_slug`) is computed at parse time. `operations/dedup.py` finds duplicate pending records. | — |
| Failures | Parse failures are recorded in `audit_log` (`parse.failed`) and the pipeline report. `extraction_failures` and the OCR recovery tooling (`operations/ocr_recovery.py`) support reprocessing; `parse --reparse` re-runs. Documents are never discarded. | — |
| OCR | Tesseract 5 in the image | `tesseract --list-langs` in the app container: `eng`, `osd`, `tam` |
| Review / publication | Records are created as `pending`. Citizen pages show only `approved` (`public.py`). Approval, rejection and publication are manual in the review workflows. | Unchanged |

## 5. Recommended first-department pilot (for approval; not run)

- **Department:** Health and Family Welfare.
  - It is the first department entry in `registry.SEED_SOURCES`.
  - It maps to the supported `health` classification bucket, which gives a meaningful classification test.
  - It is a high-volume department, so the batch cap matters.
- **Official source URL, as written in the code:** `https://www.tn.gov.in/go.php?dep_id=MTE=&year=MjAyNg==`. The dep_id `MTE=` decodes to 11 and `MjAyNg==` to 2026.
- **Batch:** **15 GOs**. Discovery runs on **1 listing page** (`--max-pages 1`), and only the first 15 discovered PDFs are downloaded and parsed (`--limit 15`).
- **Expected downloads:**
  - 1 listing page plus 15 PDFs;
  - about **25 MB**, at the Turso average of 1.64 MB per PDF;
  - worst case about 280 MB, at the largest PDF seen (18.8 MB) × 15.
- **Storage:** the same bytes are stored in the agent DB and volume, and again in the app DB after sync. Under 1 GB in every case; `C:` has 44.6 GB free.
- **Workflow (existing, bounded path, executed in the agent container):**
  1. Gate 1 done (both databases seeded).
  2. Preflight: confirm the source row in both databases (read-only SQL).
  3. Then:

```powershell
# acquisition (crawl 1 page, download + parse at most 15), on the agent's own database
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile agent run --rm agent python -m goengine.cli run --source-id <Health source id in agent DB> --force --max-pages 1 --limit 15
# push the documents, extraction and OCR results to the app (existing sync API, agent key)
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile agent run --rm agent python -m goengine.cli sync --server-url http://app:8000 --source-id <same id>
```

- **Safeguards:**
  - the allowlist and redirect check;
  - 1.5 s per host between requests;
  - a 60 s timeout;
  - a 100 MB cap per file;
  - one listing page, at most 15 downloads;
  - a single run, no daemon and no extraction request (which would not be capped);
  - nothing is published automatically.
- **Rollback / recovery:**
  - Everything acquired is new rows in the two dev databases.
  - Failed downloads or parses stay recorded and can be retried (`download --limit`, `parse --reparse`).
  - The protection triggers block deleting `documents` and `audit_log` rows. A "rollback" of a pilot is therefore the documented dev reset of both dev databases (drop, recreate, migrate, seed), and **only with Sitha's approval**.
  - Turso and the old SQLite data are not involved.

## 6. Performance measurement methodology

**Empty-database baseline**, taken against the running container. These pages write nothing; the engagement-events count was unchanged before and after.

| Page | Requests | p50 | p95 | max |
|---|---:|---:|---:|---:|
| `/healthz` | 50 | 9.3 ms | 10.0 ms | 10.3 ms |
| `/login` | 50 | 1.8 ms | 2.5 ms | 3.2 ms |
| `/static/theme.css` | 50 | 2.8 ms | 3.9 ms | 4.9 ms |

Idle resources: app 69 MiB and 0.3 % CPU; postgres 30 MiB. Each database is 10 MB.

**After each acquisition batch, measure:**

| Area | Method |
|---|---|
| Page latency | p50, p95 and max for public pages (`/`, `/orders`, `/orders?q=…`, `/districts`, `/go/{slug}`) and staff pages (review hub, dashboards), 50–200 requests per page with a small httpx load script, plus a 5- and 20-concurrent-user run. Run against localhost only. |
| Query latency | Enable `pg_stat_statements` on the dev postgres (a config change to the postgres command; approval). Top queries by total and mean time, with `EXPLAIN (ANALYZE, BUFFERS)` on the slowest. |
| Acquisition | Pages per minute and PDFs per minute; per-request durations from the existing `duration_ms` and `response_time_ms` diagnostics columns. |
| Extraction / OCR | Seconds per document and per page, from timestamps in `extractions`, `ocr_runs` and `ocr_pages`, plus the job reports. Tamil and English are measured separately. |
| Resources | `docker stats` sampling every 5 s during the batches; container memory high-water. |
| Growth | `pg_database_size`, `pg_total_relation_size` per table (TOAST included), and index sizes per batch. |

Before/after comparisons use the same dataset and the same script. Optimisations are proposed only for measured bottlenecks; no business-logic change is made for benchmark numbers.

## 7. Test and acceptance criteria

**Pilot (first department) passes when:**
- all 15, or fewer if the listing has fewer, are downloaded with the source URL, bytes, SHA-256 and timestamps preserved;
- the SHA-256 of every `document_blobs` row equals `documents.sha256`, in both the agent and app databases;
- duplicates and canonical identity are reported;
- extraction and OCR results are present for every document, with failures recorded and not discarded;
- classification is `health` or justified otherwise;
- no record is published automatically;
- one record is reviewed, approved and published by Sitha through the UI and appears on the citizen pages and in search;
- the audit trail covers every step;
- the agent sync reconciles (counts and hashes agree between the agent and app databases);
- the performance baseline is recorded.

**End-to-end certification:** all 16 areas listed in Sitha's direction (discovery through agent sync), tested on these real records, with exact pass/fail evidence and defects logged in the register.

## 8. Steps and approval gates

| Gate | Step | Needs |
|---|---|---|
| **G1** | Seed both databases (app `thirdeye` and agent `thirdeye_agent`) and reconcile the result against the rehearsal | Sitha's approval |
| **G2** | Approve the pilot: department, URL, batch of 15, safeguards and rollback (section 5). Decide D-02 (allowlist breadth) and D-03 (robots.txt) for the pilot. | Sitha's approval |
| G3 | Run the pilot, reconcile the agent and app databases, write the department acquisition report | After G2 |
| G4 | End-to-end certification on the pilot records, including Sitha's review and approval of at least one GO in the UI | After G3 |
| **G5** | Performance baseline (enable `pg_stat_statements`: approval), targeted optimisations with before/after numbers | Approval for each config change |
| **G6** | Next department scope, then repeat G3–G5 per department. No mass acquisition before the pilot passes. | Sitha's approval per department |
| **G7** | Cleanup proposal (Turso and hosting legacy, D-01 wording) | Sitha's approval |

**Reports produced so far, in `D:\Projects\Thirdeye\Docs`:**
- this blueprint;
- `ThirdEye_PostgreSQL_Baseline_Certification_Report.md`;
- `ThirdEye_Seed_and_Reference_Data_Report.md`;
- `ThirdEye_Turso_Runtime_Dependency_Register.md`;
- `ThirdEye_Defect_Register.md`.

**Still to come:** the per-department acquisition reports, the end-to-end certification report, the performance report, and the updated architecture documentation.
