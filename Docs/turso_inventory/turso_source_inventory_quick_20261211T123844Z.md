# Third Eye -- read-only Turso source inventory

- Source: turso:third-eye-skedcom-web.aws-ap-south-1.turso.io
- Generated: 2026-12-11T12:38:34+00:00
- Schema fingerprint (SHA-256 of sqlite_master): `bf71f7be2a8ec23a9b14c3dbdcd451650816a845683d42bfe642e97680229c69`
- Mode: quick
- Database size: {'page_count': 1305171, 'page_size': 4096, 'bytes': 5345980416, 'gb': 5.35}
- Row count upper bound (from rowid ranges): 234545
- Exact rows (full mode): not counted in quick mode
- Objects: table=45, index=54, trigger=8, view=0

| Table | Rows | Rowid range | Primary key | FKs | Type mismatches / NUL |
|---|---|---|---|---|---|
| sources | - | [1, 42] | id | 2 | - |
| crawl_runs | - | [1, 4] | id | 1 | - |
| discovered_documents | - | [1, 3162] | id | 2 | - |
| documents | - | [1, 3162] | id | 3 | - |
| extractions | - | [751, 5651] | id | 1 | - |
| extraction_pages | - | [8671, 43422] | id | 1 | - |
| go_records | - | [751, 5651] | id | 3 | - |
| go_fields | - | [4921, 24255] | id | 2 | - |
| go_field_candidates | - | [26065, 104192] | id | 1 | - |
| audit_log | - | [1, 53004] | id | 0 | - |
| source_certifications | - | [None, None] | id | 1 | - |
| document_categories | - | [1, 3162] | document_id | 1 | - |
| ocr_runs | - | [600, 3514] | id | 1 | - |
| ocr_pages | - | [6209, 24969] | id | 1 | - |
| golden_documents | - | [None, None] | id | 1 | - |
| golden_annotations | - | [None, None] | id | 2 | - |
| certification_benchmark_runs | - | [None, None] | id | 0 | - |
| extraction_failures | - | [None, None] | id | 2 | - |
| calibration_snapshots | - | [None, None] | id | 1 | - |
| states | - | [1, 1] | id | 0 | - |
| districts | - | [1, 38] | id | 1 | - |
| departments | - | [None, None] | id | 0 | - |
| source_versions | - | [1, 23] | id | 1 | - |
| certification_jobs | - | [None, None] | id | 2 | - |
| escalations | - | [None, None] | id | 1 | - |
| users | - | [2, 2] | id | 1 | - |
| sessions | - | [1, 16] | id | 1 | - |
| crawl_evidences | - | [1, 4] | id | 1 | - |
| diagnostic_reports | - | [None, None] | id | 1 | - |
| system_settings | - | [1, 1] | key | 0 | - |
| network_connectivity_tests | - | [1, 5] | id | 0 | - |
| network_diagnostic_runs | - | [1, 1] | id | 0 | - |
| agent_keys | - | [2, 3] | id | 0 | - |
| agent_sync_log | - | [695, 5691] | id | 4 | - |
| extraction_requests | - | [5, 29] | id | 3 | - |
| citizen_users | - | [2, 2] | id | 0 | - |
| citizen_sessions | - | [None, None] | token | 1 | - |
| saved_searches | - | [None, None] | id | 1 | - |
| saved_records | - | [None, None] | citizen_id, record_id | 2 | - |
| download_log | - | [None, None] | id | 3 | - |
| document_blobs | - | [1, 3162] | document_id | 1 | - |
| engagement_events | - | [1, 39] | id | 0 | - |
| go_record_revisions | - | [None, None] | id | 1 | - |
| backlog_campaigns | - | [None, None] | id | 0 | - |

## Documents and PDF blobs

```
null
```

## Foreign-key orphans

```
null
```

## Key facts

```
null
```
