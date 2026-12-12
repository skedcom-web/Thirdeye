# BP05 execution report

_12 December 2026. Isolated implementation, replay and preview only._

## Identity
- Branch `bp05-core-intelligence-hardening` (local, not pushed), base `15d59b3` (BP04).
- Commits: `a7e2ee9`, `8babced`, `642b670`, `fe6aa48`
- 19 files changed, 2250 insertions(+), 28 deletions(-)
- Rules `rules-1.4-bp05`, assessor `assess-1.3-bp05`, understanding `understanding-1.0-bp05`, table detector `ruled-grid-1.0`.

```
goengine/assessment.py                             |  50 ++-
 goengine/extraction/finance.py                     | 426 ++++++++++++++++++
 goengine/extraction/metadata.py                    |  49 ++-
 goengine/extraction/reconcile.py                   |  81 +++-
 goengine/extraction/semantics.py                   |  44 +-
 goengine/extraction/tables.py                      | 450 +++++++++++++++++++
 goengine/extraction/understanding.py               | 477 +++++++++++++++++++++
 .../V005__bp05_tables_and_understanding.sql        |  28 ++
 goengine/pipeline.py                               |  11 +
 goengine/workbench/app.py                          |  45 ++
 goengine/workbench/templates/record.html           | 112 ++++-
 pyproject.toml                                     |   2 +-
 requirements.txt                                   |   1 +
 tests/test_bp05_core.py                            | 377 ++++++++++++++++
 tools/replay/compare.py                            |  49 +++
 tools/replay/layout.py                             |  36 ++
 tools/replay/preview_bp05.py                       |  30 ++
 tools/replay/replay.py                             |   8 +-
 tools/replay/run_replay.sh                         |   2 +-
 19 files changed, 2250 insertions(+), 28 deletions(-)
```

## Implemented
Table reconstruction; financial event model; amendment delta and use of cited orders; entities, stated relationships and operative action; concise programme; named review findings; record page panels; migration V005. Partial or not done: see the gap matrix.

## Across the 15 documents
These are agreement with **provisional** engineer-read answers, not verified accuracy. All 15 documents were used during tuning in BP02 to BP05: this is **same-corpus regression**, not validation on unseen documents.

| Measure | BP04 | BP05 | BP04 re-OCR | BP05 re-OCR |
|---|---|---|---|---|
| GO number | 14/14 | 14/14 | 14/14 | 14/14 |
| GO date | 14/14 | 14/14 | 14/14 | 14/14 |
| Department with section code | 11/14 | 11/14 | 12/14 | 12/14 |
| Subject | 14/14 | 14/14 | 14/14 | 14/14 |
| Parent scheme (found, or rightly empty) | 14/14 | 14/14 | 14/14 | 14/14 |
| Programme (found, or rightly empty) | 12/14 | 14/14 | 12/14 | 14/14 |
| Jurisdiction type (rest abstained) | 8/14 | 8/14 | 8/14 | 8/14 |
| Cited GO | 9/9 | 9/9 | 9/9 | 9/9 |
| Operative amount | 14/14 | 14/14 | 14/14 | 14/14 |
| Amounts found (true/false/missed) | 70/1/1 | 70/3/1 | 70/1/1 | 70/3/1 |
| Districts (true/false/missed) | 20/0/1 | 20/0/1 | 20/0/1 | 20/0/1 |
| Amount role agreeing | 56/70 | 57/70 | 56/70 | 57/70 |
| Documents with no disagreement | 8/15 | 8/15 | 8/15 | 8/15 |
| Ready for approval / needs review / not a GO | 1/13/1 | 1/13/1 | 1/13/1 | 1/13/1 |

Changed outputs are listed per document, with evidence, in `ThirdEye_BP05_All15_Regression_Comparison.csv`. Records with no change at all: 1, 4, 11.

## Records 3, 7, 9
All criteria pass on the replay except record 7's page 2 sub-total (partial) and the page-link click-through, which needs your check.

## Tests
971 passed, 1 skipped, 1 warning in 182.06s (0:03:02)

## Preview
http://localhost:8096. **User visual verification: not yet done.**

## Confirmations
- No migration applied to the working database (schema still V002; fingerprint identical before and after).
- No GO approved, rejected or published.
- No new government documents downloaded. No access to the historical Turso database.
- No push, merge, production or MilesWeb deployment. No images or volumes deleted.
- BP04 reports and baseline left as they were.
