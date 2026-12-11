# Third Eye — seed and reference data report

_11 December 2026 · **REHEARSAL ONLY**: the seed ran against a disposable database on the tmpfs `test-db`, which was then dropped. **Nothing has been seeded into the dev `thirdeye` database.** Seeding it is approval gate 1 in the rev5 blueprint._

## 1. The live seed implementation

- **Command:** `thirdeye seed` → `goengine/seed.py: seed_all()`. It refuses if GO records already exist, unless `--force` is given. `--defaults-only` writes the system defaults only.
  - `seed_defaults()`: `system_settings('diagnostics_retention_days', '30')`. This was formerly an `INSERT OR IGNORE` in `schema_diagnostics.sql`.
  - `seed_tamil_nadu()`: runs only when `states` is empty. It writes the TN state, 38 districts and the official sources, each with version 1 in `source_versions`. The code was moved unchanged from the SQLite-era `init_db()`.
  - `seed_registry()` → `registry.seed()`: idempotent by source name. It adds any `SEED_SOURCES` entry not already present, which matters for sources added to the code later.
- **Dead code:** `goengine/seed_tn.py`. It is imported by nothing, hard-codes the SQLite path `data/thirdeye.db`, and would fail on PostgreSQL. It is listed for cleanup approval.

## 2. Rehearsal result (disposable DB, migrated to V001, then `seed_all()` twice)

| Table | Rows added (1st run) | Rows added (2nd run) |
|---|---:|---:|
| states | 1 | 0 |
| districts | 38 | 0 |
| sources | 41 | 0 |
| source_versions | 41 | 0 |
| system_settings | 1 | 0 |
| **all other tables** | 0 | 0 |

**The seed is idempotent**, and it creates **no departments, GO records, documents or users**.

Before the seed, the rehearsal DB held 6 `engagement_events` rows from the anonymous page requests made during the startup-DDL check. They are not seed data. The dev DB is not affected.

## 3. What is initialized, and where each value comes from

| Data | Values | Source in code | Status |
|---|---|---|---|
| State | Tamil Nadu, code `TN`, status ACTIVE, active 1 | `goengine/seed.py: seed_tamil_nadu()` | factual |
| Districts | 38 TN districts, from Ariyalur to Virudhunagar; status CONFIGURED; certification PENDING; NOT_PUBLISHED | same function, hard-coded list | **The names match TN's 38 districts. The short codes (`AR`, `CGL`, `CHN`…) are internal abbreviations, not official LGD/census codes (D-08).** |
| Sources (3, Tier 1, Critical) | Tamil Nadu GO Portal `https://www.tn.gov.in/godept_list.php` (go_portal); Tamil Nadu Government Portal `https://www.tn.gov.in/` (go_portal); Tamil Nadu Government Gazette `https://stationeryprinting.tn.gov.in/extraordinary_gazette.php` (gazette, department "Stationery and Printing") | `goengine/registry.py: SEED_SOURCES` (lines 324–390) | URLs as written in code; not re-verified (no web contact allowed) |
| Sources (38, Tier 2, High) | One per department: `https://www.tn.gov.in/go.php?dep_id=<base64 id>&year=<base64 year>`, source_type `department_site`, category "Department Portal", adapter `tn_go_portal`, crawl_frequency daily, lifecycle ACTIVE, discovery_method listing_page | `registry.SEED_SOURCES` (dep_id per department) + `registry._year_param()` (current UTC year, base64; `MjAyNg==` = 2026) | The code states: "dep_id verified against the live tn.gov.in department directory on 2026-08-17" (`registry.py:322`). **Not re-verified today (D-09).** The year is fixed at seed time (D-07). |
| Source versions | Version 1 for each source, changed_by `system`, reason "initial seed" | `seed_tamil_nadu()` | — |
| System settings | `diagnostics_retention_days = 30` | `seed.seed_defaults()` | — |
| Departments table | **none** | — | Not seeded. No department records are invented. Department names exist only as text on sources. |

**Hosts:** all 41 source URLs are on `www.tn.gov.in` (40) or `stationeryprinting.tn.gov.in` (1). Every one is inside the allowlist (`tn.gov.in` suffix).

**Pre-existing observations, not changed:**
- Sources created by `seed_tamil_nadu()` get no `notes` text and no `audit_log` entry. A source created through `registry.add_source()` (the `seed_registry` path) would get both. That path is skipped here because the names already exist (D-06).
- The September Turso inventory also held **41 sources**, which is consistent with this seed.

## 4. Proposed real seed (approval gate 1; not executed)

```powershell
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile migrate run --rm seed
```

The agent's working database needs the same reference data, because the agent crawls with its own source registry. That uses the agent-migrate profile with the owner role on `thirdeye_agent`:

```powershell
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile agent run --rm -e THIRDEYE_DATA_DIR=/tmp/seed --entrypoint python agent-migrate -m goengine.cli seed
```

**Expected result in each database:**
- states 1, districts 38, sources 41, source_versions 41, system_settings 1 (existing rows are kept);
- the reconciliation is re-run and appended to this report.

## 5. Executed (11 Dec 2026, about 13:45 UTC, approved by Sitha at 19:04 IST)

**App DB** `thirdeye` (role from `secrets/dev/migrate.env`):
- Command: `docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile migrate run --rm seed`
- Output: "Seed complete; sources registered: 41".

**Agent DB** `thirdeye_agent`:
- Command: `docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile agent run --rm -e THIRDEYE_DATA_DIR=/tmp/seed --entrypoint python agent-migrate -m goengine.cli seed`
- Output: "Seed complete; sources registered: 41".

| Check | Rehearsal | `thirdeye` | `thirdeye_agent` |
|---|---|---|---|
| states / districts / sources / source_versions / system_settings | 1 / 38 / 41 / 41 / 1 | 1 / 38 / 41 / 41 / 1 | 1 / 38 / 41 / 41 / 1 |
| departments / go_records / documents | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 |
| Sources fingerprint (md5 of name, department, URL, type, category, priority, adapter, sorted by name) | `e366cee194996ab40071aeba58597a63` | identical | identical |
| Districts fingerprint (md5 of name and code, sorted) | `5cfa62933b9004cdb57ac52a5fc8bee0` | identical | identical |
| Health source | — | id 4, `https://www.tn.gov.in/go.php?dep_id=MTE=&year=MjAyNg==` | id 4, same URL |

**Verdict:** both databases were seeded exactly as rehearsed.

**Rows already present before seeding (kept; nothing was reset):**
- App DB: Sitha's admin user (1), the bootstrap agent key (1), audit rows (4), engagement events (7: the 2 from my earlier page checks plus Sitha's browsing).
- Agent DB: none besides `schema_migrations`.
