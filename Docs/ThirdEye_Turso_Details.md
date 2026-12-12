# Third Eye: Turso Details Found in the Old Thirdeye Folder

- Date: 2026-12-11
- Folder searched (read only, nothing changed): `C:\Users\VT348\Documents\GitHub\Thirdeye` on laptop VTA-LP0086
- Purpose: locate the Turso database name, URL and token for the Stage 1 PostgreSQL migration
- Secrets: no token or secret value appears in this file.

## 1. Bottom line

**The Turso database URL, database name and auth token are not stored anywhere in this folder, and never were in its git history.** There is no `.env` file because the project never used one: the app reads two environment variables, and they were set in the hosting dashboards (Render, then FastAPI Cloud), not on disk.

| Item | Found? | Where to get it |
|---|---|---|
| `TURSO_DATABASE_URL` (format `libsql://<db-name>-<org>.turso.io`) | No | Turso dashboard (app.turso.tech), or the FastAPI Cloud / Render environment-variable settings |
| Turso database name | No | Turso dashboard: Databases list |
| Turso organization name | No | Turso dashboard: top-left org switcher |
| `TURSO_AUTH_TOKEN` | No (no token in any file or commit) | Do not reuse the old one. Create a new **read-only** token in Turso |

## 2. How the app uses Turso (from code)

- `goengine/db.py` lines 196-207: if both `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` environment variables are set, the app connects to Turso; otherwise it uses a local SQLite file under `THIRDEYE_DATA_DIR`.
- `goengine/turso_db.py` line 205: a `libsql://` URL is rewritten to `https://` and passed to `libsql_client.create_client_sync(url, auth_token=...)`.
- `requirements.txt` / `pyproject.toml`: `libsql-client` dependency, comments confirm production used Turso because Render's free disk is not persistent.

## 3. Hosting settings found (non-secret)

| Item | Value | Source |
|---|---|---|
| FastAPI Cloud app URL | `thirdeye.fastapicloud.dev` | incident reports in folder root |
| FastAPI Cloud app_id | `d2bac037-3198-47e5-a012-115e7db27685` | `.fastapicloud/cloud.json` |
| FastAPI Cloud team_id | `c132d0fa-d6e5-402b-b0ed-b5a2164b4ce5` | `.fastapicloud/cloud.json` |
| Render service name | `thirdeye` | `render.yaml` |
| Render URL | `thirdeye-5x6z.onrender.com` | incident reports |
| Render env vars in `render.yaml` | only `THIRDEYE_ENV`, `THIRDEYE_DATA_DIR`, `PYTHON_VERSION` (no Turso values) | `render.yaml` |
| Git remote | `github.com/skedcom-web/Thirdeye` (87 commits, branches `main`, `netlify-migration`) | `.git/config` |

The Turso variables were therefore set as secret environment variables in the **FastAPI Cloud** app settings (latest production, Sept 2026) and earlier in the **Render** service settings. Either dashboard shows the URL, which contains the database name and org.

## 4. Important facts about the Turso database (from the Sept 2026 incident reports in the folder)

Source files: `turso_write_analysis.md`, `production_outage_root_cause_report.md`, `incident_timeline.md` (dated 2026-09-28).

- Turso was **blocking all writes** on 2026-09-28 with the message "SQL write operations are forbidden (writes are blocked, do you need to upgrade your plan?)". Reads still worked.
- Measured database size: about **5.35 GB** (1,305,171 pages x 4096 bytes). This is likely over the plan's storage limit and is relevant to export time and Postgres sizing.
- The `sources` table had 41 rows at that time.
- The investigation only had a database-scoped token (no Turso account or CLI access).

## 5. What was searched

- All files in the folder including hidden ones (`.claude`, `.fastapicloud`, `.git`, `data`), excluding `.venv` and `vendor` libraries.
- Any file named `.env`, `*.env`, `env.*`, or containing "secret"/"credential": none exist.
- All text for `turso`, `libsql`, `TURSO_`, `*.turso.io`, `libsql://` hosts, and JWT-shaped tokens (`eyJ...`): only code references, no values.
- Full git history (all 87 commits, all branches, stash): no `.env` file ever committed, no Turso host, no token.
- `.claude/settings.local.json`: only a web-fetch permission for turso.tech.
- `data/thirdeye.db` is a local SQLite dev copy (479 KB), not the Turso data.

## 6. Next steps for Sitha

1. Sign in at app.turso.tech and note the **database name**, **organization** and **URL** (`libsql://...turso.io`). These are not secret and can be shared.
2. Check the plan and storage usage there: the write block suggests the plan limit was reached. Reads (needed for export) should still work.
3. Create a new **read-only** token for that database (Turso dashboard, or `turso db tokens create <db-name> --read-only`). Do not use any old token from FastAPI Cloud or Render: it is a full read-write token.
4. Do not paste the token in chat. Store it only in the local migration `.env` file when the migration command is approved.
