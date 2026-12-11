# Third Eye — performance baseline report (after the Health pilot)

_11 December 2026 · local Docker on Sitha's laptop · app: uvicorn, 1 worker; PostgreSQL 16.16 · dataset: 15 Health GOs (73 pages), 41 sources, 38 districts · `pg_stat_statements` is **not** enabled (not yet approved; see section 5)_

## 1. Acquisition and processing (the pilot run)

| Stage | Measured | Notes |
|---|---|---|
| Discovery | 1 listing page + 2 robots.txt requests; 160 links registered in about 3 s (13:47:57–13:48:00) | robots.txt returned 404 on both hosts |
| Download | 15 PDFs, 10,471,831 bytes, in **22 s** (13:48:00–13:48:22): **about 1.5 s per PDF** | Bound by the polite 1.5 s per-host delay, not by bandwidth |
| Extraction + OCR | 73 pages in **151 s** (13:48:22–13:50:53): **about 2.07 s per page**, about 10 s per GO | pymupdf text, then Tesseract eng+tam on every page |
| English vs Tamil OCR | English: 72 pages, about 2.07 s/page. Tamil: 1 page (state song, not a GO), about 2 s. | **Tamil GO throughput is not yet measured** (D-17) |
| Sync agent → app | 15 documents, 10.5 MB, in **17 s** | Over the internal Docker network |
| **End to end** | **178 s run + 17 s sync = 195 s for 15 GOs**, about 13 s per GO | OCR is about 77 % of the run time |

**Resources during the run** (docker stats every 5 s):

| Container | Peak CPU | Peak memory |
|---|---:|---:|
| agent (run) | 311 % (Tesseract uses several cores) | 598 MiB |
| app | 25 % | 99 MiB |
| postgres | 12 % | 55 MiB |

## 2. Page latency after the data load (localhost, 50 sequential requests each after a warm-up)

| Page | p50 | p95 | max | Empty-DB baseline (p50 / p95) |
|---|---:|---:|---:|---|
| `/healthz` | 13.9 ms | 17.1 ms | 17.9 ms | 9.3 / 10.0 ms |
| `/login` | 3.1 ms | 6.8 ms | 9.2 ms | 1.8 / 2.5 ms |
| `/` | 8.5 ms | 13.8 ms | 14.7 ms | — |
| `/orders` | 10.7 ms | 21.1 ms | 25.5 ms | — |
| `/orders?q=GO` | 10.0 ms | 16.1 ms | 23.2 ms | — |
| `/districts` | 11.5 ms | 21.7 ms | 28.8 ms | — |
| `/timeline` | 9.7 ms | 16.5 ms | 18.5 ms | — |
| `/my-area` | 9.2 ms | 13.2 ms | 14.5 ms | — |

**Concurrent users** (each user sends 10 requests back to back):

| Scenario | Requests | p50 | p95 | max | Throughput |
|---|---:|---:|---:|---:|---:|
| `/orders`, 5 users | 50 | 18.3 ms | 30.6 ms | 32.1 ms | 55 req/s |
| `/`, 5 users | 50 | 15.9 ms | 23.6 ms | 26.2 ms | 59 req/s |
| `/orders`, **20 users** | 200 | 86.4 ms | **353.7 ms** | 386.9 ms | 72 req/s |
| `/`, 20 users | 200 | 58.4 ms | 99.7 ms | 118.6 ms | 84 req/s |

**Not measured yet:**
- `/go/{slug}` and the PDF download: only approved records are public, and there are none yet.
- The review hub and dashboards: these need a staff session. I did not create a user, so they will be measured with Sitha's session after the visual check.

**Measurement traffic** used one fixed visitor id, `perf-baseline-20261211`: **505** `engagement_events` rows carry it and must be excluded from engagement analytics (D-19).

## 3. Database and storage growth

| | Size |
|---|---|
| app DB `thirdeye` | **22 MB**; `document_blobs` 10 MB (TOAST), then `extraction_pages` 256 kB, `go_field_candidates` 240 kB, `engagement_events` 224 kB |
| agent DB `thirdeye_agent` | 11 MB (no blobs; the agent keeps files on its volume) |
| Volumes | `thirdeye-pgdata` 92 MB, `thirdeye-documents` 10.5 MB, `thirdeye-agent-data` 10.5 MB |
| Host `C:` free | 44.5 GB |

**Growth per 15 GOs:** PDFs ≈ 10.5 MB × 3 copies (agent volume, app blob, app file, D-18) + about 1 MB of extraction data.

## 4. Bottlenecks identified (evidence-based)

1. **OCR dominates acquisition time** (about 2 s per page, roughly 77 % of the run). OCR also ran on pages that already had a good text layer: `needs_ocr = 0` on 13 of 15 documents, yet `ocr_applied = 1` on all 15. **Candidate:** confirm whether running OCR on every page of documents classified as "scanned" is intended. If not, skipping pages that have a good text layer could cut processing time substantially. This needs a behaviour review; I made no change.
2. **Single-worker web server under concurrency:** `/orders` p95 rose from 21 ms (1 user) to 354 ms (20 users). Single-user latency is fine; the 20-user tail suggests queueing in the single uvicorn worker. **Candidates:** measure query time per request first (`pg_stat_statements`), then evaluate 2 or more workers or a larger connection pool. Background jobs assume a single process, so a worker change needs review.
3. **Duplicate PDF storage on the server** (D-18): this triples PDF disk use across agent and app.
4. **Image size** 1.4 GB (D-12): affects transfer to MilesWeb, not runtime.

## 5. Proposals needing approval (nothing changed)

- Enable `pg_stat_statements` on the dev PostgreSQL (one setting in the postgres command plus `CREATE EXTENSION`) to get per-query latency.
- An OCR-policy review (bottleneck 1), with a before/after measurement on the same 15 GOs.
- A worker/pool experiment (bottleneck 2), with before/after measurements at 5 and 20 users.
- Measure the staff pages and `/go/{slug}` once Sitha has approved a record.
