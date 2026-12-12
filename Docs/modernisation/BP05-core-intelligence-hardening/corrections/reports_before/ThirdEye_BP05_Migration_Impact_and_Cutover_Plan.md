# Migration impact and cutover plan

## Migrations (none applied to your working database)
| Version | Change |
|---|---|
| V003 (BP03) | role, funding source, relationship type, conditions, routing columns |
| V004 (BP04) | `go_financial_entries.details` |
| V005 (BP05) | new tables `extraction_tables`, `record_understanding` |

V005 is additive. Payloads are JSON text: simple to evolve, not queryable by column. Normalise entities and amendment relationships before building reports over thousands of orders.

## Disposable-copy test (forward, verify, rollback, repeat)
```
columns: records fields financial jurisdiction page-text assessments audit blobs-match
before:         a7feff32d8901b9a5c83dae358ef05c6 77ecd4f0a137469cea307330e2098e85 836eab3f17f2896324c84b41e67d757b 0325a536af2bd194010f1b454b913311 99776de2fd15d527a43a93a2938bf710 15 147 t  schema=2
applying V003__bp03_semantic_columns ...
applying V004__bp04_financial_fact_details ...
applying V005__bp05_tables_and_understanding ...
applied 3 migration(s); schema at V005
V001__baseline: applied 2026-12-11 11:38:40.694587+00:00 (ok)
V002__bp02_publication_and_structured_extraction: applied 2026-12-12 03:47:01.528908+00:00 (ok)
V003__bp03_semantic_columns: applied 2026-12-12 09:20:04.632413+00:00 (ok)
V004__bp04_financial_fact_details: applied 2026-12-12 09:20:04.636540+00:00 (ok)
V005__bp05_tables_and_understanding: applied 2026-12-12 09:20:04.638381+00:00 (ok)
V005__bp05_tables_and_understanding: applied 2026-12-12 09:20:04.638381+00:00 (ok)
after V003-V005: a7feff32d8901b9a5c83dae358ef05c6 77ecd4f0a137469cea307330e2098e85 836eab3f17f2896324c84b41e67d757b 0325a536af2bd194010f1b454b913311 99776de2fd15d527a43a93a2938bf710 15 147 t  schema=5
rollback V005:  a7feff32d8901b9a5c83dae358ef05c6 77ecd4f0a137469cea307330e2098e85 836eab3f17f2896324c84b41e67d757b 0325a536af2bd194010f1b454b913311 99776de2fd15d527a43a93a2938bf710 15 147 t  schema=4
rollback V004:  a7feff32d8901b9a5c83dae358ef05c6 77ecd4f0a137469cea307330e2098e85 836eab3f17f2896324c84b41e67d757b 0325a536af2bd194010f1b454b913311 99776de2fd15d527a43a93a2938bf710 15 147 t  schema=3
rollback V003:  a7feff32d8901b9a5c83dae358ef05c6 77ecd4f0a137469cea307330e2098e85 836eab3f17f2896324c84b41e67d757b 0325a536af2bd194010f1b454b913311 99776de2fd15d527a43a93a2938bf710 15 147 t  schema=2
-- repeat: apply again after rollback --
applying V003__bp03_semantic_columns ...
applying V004__bp04_financial_fact_details ...
applying V005__bp05_tables_and_understanding ...
applied 3 migration(s); schema at V005
V001__baseline: applied 2026-12-11 11:38:40.694587+00:00 (ok)
V002__bp02_publication_and_structured_extraction: applied 2026-12-12 03:47:01.528908+00:00 (ok)
V003__bp03_semantic_columns: applied 2026-12-12 09:20:18.681294+00:00 (ok)
V004__bp04_financial_fact_details: applied 2026-12-12 09:20:18.686014+00:00 (ok)
V005__bp05_tables_and_understanding: applied 2026-12-12 09:20:18.688487+00:00 (ok)
V005__bp05_tables_and_understanding: applied 2026-12-12 09:20:18.688487+00:00 (ok)
second apply:   a7feff32d8901b9a5c83dae358ef05c6 77ecd4f0a137469cea307330e2098e85 836eab3f17f2896324c84b41e67d757b 0325a536af2bd194010f1b454b913311 99776de2fd15d527a43a93a2938bf710 15 147 t  schema=5
rollback V005:  a7feff32d8901b9a5c83dae358ef05c6 77ecd4f0a137469cea307330e2098e85 836eab3f17f2896324c84b41e67d757b 0325a536af2bd194010f1b454b913311 99776de2fd15d527a43a93a2938bf710 15 147 t  schema=4
rollback V004:  a7feff32d8901b9a5c83dae358ef05c6 77ecd4f0a137469cea307330e2098e85 836eab3f17f2896324c84b41e67d757b 0325a536af2bd194010f1b454b913311 99776de2fd15d527a43a93a2938bf710 15 147 t  schema=3
rollback V003:  a7feff32d8901b9a5c83dae358ef05c6 77ecd4f0a137469cea307330e2098e85 836eab3f17f2896324c84b41e67d757b 0325a536af2bd194010f1b454b913311 99776de2fd15d527a43a93a2938bf710 15 147 t  schema=2
```

## Compatibility
Code older than the database schema refuses to start, and BP05 needs all three. Application and schema must switch together. Old rows keep empty new columns and no tables or understanding until re-extracted. Existing approvals are not re-evaluated by a migration.

## Proposed cutover (needs your separate approval)
1. Your visual check passes.
2. Stop the app; take and test-restore a database backup.
3. Run `migrate up` (V003 to V005), then `migrate verify`.
4. Start the BP05 image.
5. Decide separately whether to re-extract existing records. Re-extraction replaces extracted rows, so records with human corrections or decisions (1 and 11 today) need a rule first; no tool for doing this on the live database has been written.

Rollback: stop the app, restore the backup, or run the rollback statements in each migration header in the order V005, V004, V003, then start the old image.
