# Third Eye — Turso and hosting runtime dependency register

_11 December 2026 · branch `stage1-postgres` · based on grep and import checks. Nothing has been removed: removal is a separate proposal, made after PostgreSQL certification and with Sitha's approval._

**Bottom line:** under the Docker/PostgreSQL configuration, **no Turso code path is active at runtime**.
- The app container has no `TURSO_*` variables.
- Importing the app, the CLI and the pipeline loads neither `libsql_client` nor `goengine.turso_db`.
- All database access goes through `goengine/pg.py`.

Turso remains only as **dormant legacy code**, the **one-time migration tool** (kept for reference), and **documentation text**.

| # | Item | Location | Class under Docker/PG | Notes |
|---|---|---|---|---|
| 1 | Turso branch in `db.connect()` | `goengine/db.py` (`connect`, about lines 214–232) | **Dormant.** Reached only if no `THIRDEYE_DATABASE_URL` is set and both `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are. | Kept "until Sitha approves the Turso cleanup". The PostgreSQL-dialect SQL would not run on Turso anyway. Remove at cleanup. |
| 2 | `_tolerate_write_blocked()` | `goengine/db.py` | Dormant: no runtime caller since `init_db()` became verify-only | Covered by 6 tests in `test_db_write_blocked_recovery.py`. Remove at cleanup. |
| 3 | `goengine/turso_db.py` (TursoConnection, WriteBlocked) | file | Dormant: imported only lazily by items 1 and 2 | Remove at cleanup. |
| 4 | `libsql-client` (+ `aiohttp`) | `requirements.txt`, `pyproject.toml`, `requirements.lock`, so also inside the app image | Dormant dependency: installed, never imported at runtime | Remove from the app at cleanup. The migrator image keeps its own pinned copy. |
| 5 | Tests for items 1–3 | `tests/test_turso_db.py`, `tests/test_db_write_blocked_recovery.py` (1 test skipped with a reason) | Test-only | Remove together with items 1–3. |
| 6 | Turso migration tools | `tools/migration/*`, migrator image, compose profile `turso-migration` | One-time migration (now **not used**: migration cancelled 11 Dec, 18:25 IST) | **Kept as instructed**, for reference. |
| 7 | Read-write Turso token file | `C:\Users\Sithanandham\.thirdeye-secrets\turso-readonly.env` | Not used by the app; outside the repository | Kept. **Do not revoke tokens yet**: revoking all tokens would cut off the hosted FastAPI Cloud app. Revoke at cutover. |
| 8 | UI text mentioning Turso | `workbench/templates/documents.html:18-19,32` ("Backfill missing files into Turso"); `workbench/templates/system_reset.html:54` (Turso point-in-time restore) | Active **text** only; the behaviour is now PostgreSQL | Misleading wording (D-01). A wording-only fix is proposed for approval. |
| 9 | Comments and docstrings | `repository.py:84,135,231`; `cli.py:342,463`; `operations_routes.py:537`; `operations/ocr_recovery.py:23`; `intelligence.py:102`; `config.py:86`; `seed.py:5` | Documentation only | Update at cleanup. |
| 10 | Render hosting | `render.yaml`, `Procfile`, Render example URL in `cli.py` help (`--server-url`) | Deployment-only, unused | Remove or replace at cleanup. |
| 11 | FastAPI Cloud | `main.py`, `fastapi[standard]` extra in `pyproject.toml` | Deployment-only, unused by Docker (`uvicorn goengine.workbench.app:app`) | Remove at cleanup. |
| 12 | Hosted production app | `thirdeye.fastapicloud.dev` (uses Turso) | External, still live | Cutover decision for the MilesWeb stage. |

**Cleanup proposal (later, for approval):** remove items 1–5 and 10–11, fix the wording in 8, update the comments in 9, and remove `goengine/seed_tn.py`. Then re-run the full suite and the dependency scan, and give the evidence to Sitha.
