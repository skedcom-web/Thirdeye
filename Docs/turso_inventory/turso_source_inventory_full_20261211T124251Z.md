# Third Eye -- read-only Turso source inventory

- Source: turso:third-eye-skedcom-web.aws-ap-south-1.turso.io
- Generated: 2026-12-11T12:39:04+00:00
- Schema fingerprint (SHA-256 of sqlite_master): `bf71f7be2a8ec23a9b14c3dbdcd451650816a845683d42bfe642e97680229c69`
- Mode: full
- Database size: {'page_count': 1305171, 'page_size': 4096, 'bytes': 5345980416, 'gb': 5.35}
- Row count upper bound (from rowid ranges): 234545
- Exact rows (full mode): 217405
- Objects: table=45, index=54, trigger=8, view=0

| Table | Rows | Rowid range | Primary key | FKs | Type mismatches / NUL |
|---|---|---|---|---|---|
| sources | 41 | [1, 42] | id | 2 | - |
| crawl_runs | 4 | [1, 4] | id | 1 | - |
| discovered_documents | 3162 | [1, 3162] | id | 2 | - |
| documents | 3162 | [1, 3162] | id | 3 | - |
| extractions | 3170 | [751, 5651] | id | 1 | - |
| extraction_pages | 24195 | [8671, 43422] | id | 1 | - |
| go_records | 3170 | [751, 5651] | id | 3 | - |
| go_fields | 19144 | [4921, 24255] | id | 2 | - |
| go_field_candidates | 75684 | [26065, 104192] | id | 1 | - |
| audit_log | 53004 | [1, 53004] | id | 0 | - |
| source_certifications | 0 | [None, None] | id | 1 | - |
| document_categories | 3162 | [1, 3162] | document_id | 1 | - |
| ocr_runs | 2885 | [600, 3514] | id | 1 | - |
| ocr_pages | 18307 | [6209, 24969] | id | 1 | - |
| golden_documents | 0 | [None, None] | id | 1 | - |
| golden_annotations | 0 | [None, None] | id | 2 | - |
| certification_benchmark_runs | 0 | [None, None] | id | 0 | - |
| extraction_failures | 0 | [None, None] | id | 2 | - |
| calibration_snapshots | 0 | [None, None] | id | 1 | - |
| states | 1 | [1, 1] | id | 0 | - |
| districts | 38 | [1, 38] | id | 1 | - |
| departments | 0 | [None, None] | id | 0 | - |
| source_versions | 23 | [1, 23] | id | 1 | - |
| certification_jobs | 0 | [None, None] | id | 2 | - |
| escalations | 0 | [None, None] | id | 1 | - |
| users | 1 | [2, 2] | id | 1 | - |
| sessions | 15 | [1, 16] | id | 1 | - |
| crawl_evidences | 4 | [1, 4] | id | 1 | - |
| diagnostic_reports | 0 | [None, None] | id | 1 | - |
| system_settings | 1 | [1, 1] | key | 0 | - |
| network_connectivity_tests | 5 | [1, 5] | id | 0 | - |
| network_diagnostic_runs | 1 | [1, 1] | id | 0 | - |
| agent_keys | 2 | [2, 3] | id | 0 | - |
| agent_sync_log | 4997 | [695, 5691] | id | 4 | - |
| extraction_requests | 25 | [5, 29] | id | 3 | - |
| citizen_users | 1 | [2, 2] | id | 0 | - |
| citizen_sessions | 0 | [None, None] | token | 1 | - |
| saved_searches | 0 | [None, None] | id | 1 | - |
| saved_records | 0 | [None, None] | citizen_id, record_id | 2 | - |
| download_log | 0 | [None, None] | id | 3 | - |
| document_blobs | 3162 | [1, 3162] | document_id | 1 | - |
| engagement_events | 39 | [1, 39] | id | 0 | - |
| go_record_revisions | 0 | [None, None] | id | 1 | - |
| backlog_campaigns | 0 | [None, None] | id | 0 | - |

## Documents and PDF blobs

```
{
  "count_and_declared_bytes": [
    3162,
    5187658749
  ],
  "blobs": {
    "count": 3162,
    "bytes": 5187658749,
    "largest": 18827856
  },
  "without_blob": 0,
  "blob_without_document": 0,
  "blob_size_mismatch": 0,
  "sha256_sample": {
    "label": "sample (not a full verification)",
    "checked": 20,
    "matched": 20,
    "mismatched_document_ids": []
  }
}
```

## Foreign-key orphans

```
[]
```

## Key facts

```
{
  "go_records": 3170,
  "audit_log_last_at": "2026-09-25T14:46:09+00:00",
  "users": 1
}
```
