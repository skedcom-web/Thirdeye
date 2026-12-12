# Tests

Built image `thirdeye-app-test:bp05`, disposable `test-db` (`raw/pytest_bp05_image.txt`):

**971 passed, 1 skipped, 1 warning in 182.06s (0:03:02)**

```
SKIPPED [1] tests/test_db_write_blocked_recovery.py:62: SQLite/Turso-era boot-time ALTER TABLE path (db._ensure_columns) was replaced by explicit PostgreSQL migrations; this file is on the Turso cleanup list pending Sitha's approval
```

The existing suite (unit, integration, RBAC and security, publication governance, end-to-end over HTTP) is unchanged and runs in full. New: `tests/test_bp05_core.py`: share/tranche/stage events (5), amendment positive and negative (3), department and programme (4), table reading on drawn images (2), schedule arithmetic (4), stored-assessed-shown with no state change (1). Migration forward, rollback and repeat are in the migration report.

**Not measured:** line or branch coverage (no coverage tool in the image). No browser-driven test of page links. Synthetic tests show behaviour, not real-world accuracy.

## Same-corpus regression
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
