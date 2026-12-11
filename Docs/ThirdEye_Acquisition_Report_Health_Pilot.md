# Third Eye — acquisition report: Health and Family Welfare pilot

_11 December 2026 · approved by Sitha at 19:04 IST (Option A: seed and pilot, safeguards first) · branch `stage1-postgres` (local, not pushed) · all times are UTC_

## 1. Result

**The pilot completed within every approved limit, and no stop condition was hit.**

| | |
|---|---|
| Source | Health and Family Welfare Department, source id 4 in both databases: `https://www.tn.gov.in/go.php?dep_id=MTE=&year=MjAyNg==` |
| Listing pages fetched | **1** (`--max-pages 1`) |
| Links discovered | 160 document links, **all on tn.gov.in** (159 on `cms.tn.gov.in`, 1 on `www.tn.gov.in`). 145 were registered but not downloaded, as designed; they remain `new`. |
| Downloaded | **15 / 15** (`--limit 15`), 10,471,831 bytes in total (average 0.70 MB) |
| Parsed (text + OCR) | **15 / 15**: 73 pages, 73 pages OCR'd (Tesseract `eng+tam`) |
| Synced agent → app | **15 / 15** (`agent_sync_log`: 15 ok) |
| Published or approved | **0**. All 15 records are `pending` review. |
| Stop conditions | robots.txt disallow: no. Off-tn.gov.in redirect: no. Off-tn.gov.in PDF: no. TLS failure: no. |

## 2. Safeguards in force (implemented and tested before the first request)

- **robots.txt** is fetched once per host through the same client. Results:
  - `www.tn.gov.in/robots.txt`: **HTTP 404**, so allow-all (approved rule);
  - `cms.tn.gov.in/robots.txt`: **HTTP 404**, so allow-all.
  - No Crawl-delay was published, so our 1.5 s per host applied.
  - Both decisions are recorded in the agent audit log (`robots.checked`, 2 rows, including `allowed_host_suffixes: ["tn.gov.in"]`).
- **Host restriction:** `THIRDEYE_ALLOWED_HOST_SUFFIXES=tn.gov.in` (it can only narrow the allowlist) and `THIRDEYE_STOP_ON_POLICY_VIOLATION=1`. These were applied at the initial request, every redirect hop, every discovered document link and every download URL. `nic.in`, `gov.in` and `tnega.org` were excluded.
- **Unchanged existing safeguards:**
  - 1.5 s crawl delay per host;
  - 60 s timeout;
  - 100 MB per-file cap;
  - TLS verification on, with no fallback;
  - SHA-256 at download;
  - write-once documents;
  - duplicate checks;
  - extraction and OCR;
  - audit and provenance.
- **Tests:**
  - 22 new mocked-HTTP tests (allow, disallow, 404, 5xx and 403, Crawl-delay, off-domain redirect, off-domain PDF link, off-domain download, nic.in/gov.in/tnega.org/example.com rejected, the flag cannot widen the allowlist, the default is unchanged);
  - full suite in the image: **842 passed, 0 failed, 1 skipped**.

## 3. Commands executed (exactly as approved)

```powershell
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile agent run --rm -e THIRDEYE_ALLOWED_HOST_SUFFIXES=tn.gov.in -e THIRDEYE_STOP_ON_POLICY_VIOLATION=1 agent python -m goengine.cli run --source-id 4 --force --max-pages 1 --limit 15
#   exit 0, 178 s: "Discovery: 160 new document(s) across 1 source(s) / Download: 15/15 ok / Parse: 15/15 ok"
docker compose -p thirdeye -f compose.yaml -f compose.local.yaml --profile agent run --rm agent python -m goengine.cli sync --server-url http://app:8000 --source-id 4
#   exit 0, 17 s: "15/15 synced"
```

There was no daemon, no extraction request, and no other source or department. The full console output is in `health_pilot/pilot_run_log.txt`.

## 4. Reconciliation: agent database vs app database

| Check | Agent (`thirdeye_agent`) | App (`thirdeye`) | Result |
|---|---|---|---|
| documents | 15 | 15 | match |
| SHA-256 / size / source URL set fingerprint (md5 over the ordered `sha256:size:url`) | `c61c9763e0769d810d4903abdcf2b49a` | `c61c9763e0769d810d4903abdcf2b49a` | **identical** |
| PDF bytes vs `documents.sha256` | 15/15 files on the agent volume, re-hashed | 15/15 `document_blobs`: `sha256(data)` = stored hash, length = `byte_size` = `document_blobs.byte_size` | **15/15 verified on both sides** |
| extractions / extraction_pages | 15 / 73 | 15 / 73 | match |
| ocr_runs / ocr_pages | 15 / 73 | 15 / 73 | match |
| go_fields / go_field_candidates | 94 / 499 | 94 / 499 | match |
| document_categories | 15 | 15 | match |
| go_records | 15 (pending) | 15 (pending) | match; **0 approved, 0 published** |
| Duplicate PDFs (same SHA-256) | 0 | 0 | none |
| Duplicate canonical GO ids | 0 | 0 | none |
| Extraction failures | 0 (`extraction_failures` empty; no `parse.failed`) | 0 | none |

**Audit trail (app):**
- `document.discovered` 15, `document.downloaded` 15, `extraction.completed` 15, `extraction.ocr_applied` 15, `metadata.extracted` 15, `document.categorized` 15, `document.status_changed` 30;
- plus Sitha's `user.created` / `user.logged_in` / `user.logged_out` and the bootstrap `agent_key.bootstrapped`.

**Audit trail (agent):** also `document.discovered` 160, `crawl.started` / `crawl.finished` 1 each, and `robots.checked` 2.

## 5. What was acquired (metadata only)

| Rec | Canonical GO id (extracted) | Link file | Pages | Language | Text confidence |
|---|---|---|---:|---|---:|
| 1 | — (no GO number) | `tamilthaivazhthusong.pdf` | 1 | Tamil | 0.57 |
| 2 | HFW-MS-GO427/2026 | GO-427 | 10 | English | 0.82 |
| 3 | HFW-MS-GO425/2026 | GO-425 | 2 | English | 0.94 |
| 4 | HFW-MS-GO424/2026 | GO-424 | 16 | English | 0.87 |
| 5 | HFW-MS-GO423/2026 | GO-423 | 4 | English | 0.93 |
| 6 | HFW-MS-GO426/2026 | GO-426 | 3 | English | 0.94 |
| 7 | HFW-MS-GO416/2026 | GO-416 | 5 | English | 0.93 |
| 8 | HFW-D-GO1232/2026 | GO-1232 | 5 | English | 0.92 |
| 9 | HFW-MS-GO339/2026 | GO-339 | 3 | English | 0.94 |
| 10 | HFW-MS-GO338/2026 | GO-338 | 3 | English | 0.93 |
| 11 | **HFW-MS-GO245/2026 (suspect)** | GO-**336** | 4 | English | 0.93 |
| 12 | HFW-MS-GO335/2026 | GO-335 | 4 | English | 0.94 |
| 13 | HFW-MS-GO331/2026 | GO-331 | 6 | English | 0.91 |
| 14 | HFW-MS-GO333/2026 | GO-333 | 3 | English | 0.92 |
| 15 | HFW-MS-GO332/2026 | GO-332 | 4 | English | 0.92 |

- **Classification:** all 15 records are bucket `health`, the expected result.
- **Field coverage** (non-superseded `go_fields` across 15 records): go_number 14, go_date 14, subject 14, district 14, scheme_name 14, budget 13, department 11.

## 6. Findings (also in the defect register)

1. **D-15: a non-GO PDF entered the batch.** Record 1 is the Tamil state song (`tamilthaivazhthusong.pdf`), linked from the department listing page. It correctly has no GO identity and stays `pending`, so a reviewer can reject it, but the discovery heuristics count it as a document.
2. **D-16: wrong GO number on record 11.** The PDF URL is `…/hfw_e_336_MS_2026.pdf` (link "GO-336"), but the extracted `go_number` is "G.O. (Ms).No.245", from page 2 with **confidence 0.40**. It is probably a referenced GO rather than this GO's own number. The canonical id `HFW-MS-GO245/2026` is therefore wrong until a reviewer corrects it. The record is `pending`, so nothing wrong is public.
3. **D-17: Tamil OCR is not yet certified on a real GO.** All 14 real GOs in this batch are English. The only Tamil document was the song: 1 page OCR'd with eng+tam, mean word confidence 0.93. A Tamil-language GO is needed to certify Tamil GO extraction.
4. **D-18: the app stores each PDF twice.** Once as `document_blobs` in PostgreSQL (10 MB) and once as a file in the `thirdeye-documents` volume (10.47 MB). The SQLite-era design used disk as scratch space only. Storage doubles on the server. This is a modernisation candidate.
5. The PDF parser printed "Multiple definitions in dictionary … for key /Info" warnings for 8 PDFs. They are harmless pypdf warnings about the PDFs' metadata; all 15 parsed.

## 7. Evidence files (`D:\Projects\Thirdeye\Docs\health_pilot\`)

- `pilot_run_log.txt`: commands, exit codes, durations and full console output for the run and the sync.
- `docker_stats_during_pilot.csv`: CPU and memory of every Third Eye container, sampled every 5 s (37 samples).
- `page_latency_after_pilot.json`: raw latency results (see the performance report).

## 8. State left for Sitha

The app is running at **http://127.0.0.1:8000**, with 15 pending records in the review queue and nothing published. The database contains no secrets beyond Sitha's own account.

Next decisions:
- Sitha's visual check, then review and approval of at least one GO, to certify publication and the citizen-facing pages (blueprint G4).
- Whether to acquire a Tamil-language GO sample.
- Whether to proceed to the next 15 from the same listing (145 discovered links are still queued) or to another department. **Not started; needs approval.**
