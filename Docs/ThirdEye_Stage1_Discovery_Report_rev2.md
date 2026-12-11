# Third Eye — Stage 1 discovery report (revision 2)

_11 December 2026 · prepared on Sitha's laptop in `D:\Projects\Thirdeye` · read-only_

This revision replaces `ThirdEye_Stage1_Discovery_and_Turso_Migration_Preparation_Report.md`, which is kept unchanged for history. It reflects Sitha's clarification at 07:58 UTC today.

Nothing in this revision was deleted or edited in the repository. Nothing was committed or pushed, the branch was not changed, no database was written to, and no connection was made to Turso.

## 1. What changed in this revision

| Topic | Before | Now |
|---|---|---|
| Local agent data | Searched for; not found | **Closed.** This is a new laptop and has no previous Third Eye data. The search has stopped. |
| Source of truth | Turso, plus possibly agent data | **Turso, as used by the hosted app, is the only source.** |
| PDFs | Recover from `document_blobs` | Same. **Every PDF must be checked against its original SHA-256.** |
| Backups on the laptop | Dated backup folder outside the repo | **No permanent backup or PDF archive on the laptop.** The migration uses temporary staging only (see the plan). |
| Target database | SQLite (December 11 plan) | **Not yet decided: SQLite or PostgreSQL.** Both options are set out for Sitha's decision in the plan. |
| Production | Docker locally, MilesWeb later | MilesWeb must run **on its own**: crawling, OCR, storage and availability must never depend on the laptop. |

## 2. Repository baseline (unchanged)

- Branch `main`, clean, up to date with `origin/main` (`github.com/skedcom-web/Thirdeye`). HEAD is `785bef4`.
- Present: `render.yaml`, `Procfile`, `main.py` (FastAPI Cloud), `goengine/turso_db.py`, `goengine/seed_tn.py`.
- Missing: Dockerfile, compose file, `.github/`, `.env`, `data/`, `vendor/tessdata/`.
- Firebase/Firestore is **not used**. The README mentions it only as a future idea.
- Turso/libSQL is an **active runtime dependency**: `db.connect()` switches to Turso whenever `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are set.
- Baseline tests (Python 3.12.10, temporary venv, empty temporary data folder, Turso variables unset): **815 passed, 1 failed, 1 skipped**. Tesseract is not installed on Windows, which causes both the failure (`test_operations_health.py::test_healthy_system_has_no_alerts`) and the skip.
- Laptop tools: Docker Desktop 4.100.1 (Engine 29.9.3, running) and Compose v5.7.1. Tesseract and the Turso CLI are not installed. Other projects' containers are running, so the Third Eye port must be chosen to avoid them.

## 3. What the production data looks like (from the code; not yet seen live)

- **44 tables**, including `documents`, `document_blobs` (original PDF bytes), `go_records`, `go_fields`, `go_record_revisions`, `extractions`, `extraction_pages`, `ocr_runs`, `ocr_pages`, `sources`, `source_versions`, `audit_log`, `users`, `sessions`, `citizen_users`, `citizen_sessions`, `agent_keys` and `agent_sync_log`.
- **Write-protection triggers** guard `documents`, `audit_log`, `source_versions` and `golden_*` against updates and deletes.
- **Passwords** are stored as stdlib `scrypt$salt$hash` strings. Agent keys are stored as SHA-256 hashes. Both carry over to either database unchanged, so existing logins keep working.
- **PDF bytes** live in `document_blobs.data` inside Turso. Each `documents` row has a `sha256` and a `stored_path` for the file repository.
- **The hosted app is still writing to Turso.** Any export is a point-in-time copy, so the final cutover needs a freeze or a final delta export.
- **Turso had a write-block outage on 2026-09-28** (reads kept working). A read-only export is not affected by that.

## 4. Production crawling: an open risk for MilesWeb independence

The local agent exists because the hosted platform (Render) **could not reach tn.gov.in**. For MilesWeb to run without the laptop, the MilesWeb VPS must reach the TN Government portals itself. The same image would then run the agent as a second container on the VPS, or the server would crawl in-process. Network access from MilesWeb to tn.gov.in has **not been verified**. It is an early, cheap check (one `curl` from the VPS) and needs to happen before the production design is final.

## 5. What is still needed from Sitha

1. **Database decision:** SQLite or PostgreSQL. See the plan, section 2.
2. **Turso database name and host.** These are not secret.
3. **A read-only Turso token**, saved by you in `C:\Users\Sithanandham\.thirdeye-secrets\turso-readonly.env` (outside the repository). Do not paste it in chat. The exact format is in the plan, section 5.
4. **Cutover approach:** freeze the hosted app, or do a final delta export.
5. **Whether migrated login sessions should be ended**, so that every user signs in again.
6. When available, **access to the MilesWeb VPS** for the tn.gov.in reachability check. This is not needed yet.
