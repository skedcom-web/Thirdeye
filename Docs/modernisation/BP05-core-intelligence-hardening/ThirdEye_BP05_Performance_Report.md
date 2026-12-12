# Performance

_One laptop, one run each, containers without network. Indicative only._

| Measure | BP04 | BP05 |
|---|---|---|
| Extraction, persistence, assessment (15 documents, stored text) | 588.1 ms | 786.9 ms |
| Assessment re-run | 84.2 ms | 82.1 ms |
| Peak memory of that process | 44.5 MB | 47.3 MB |
| CPU seconds | 1.04 | 1.25 |
| Table reconstruction (new, 73 pages) | none | 119.0 s |

Page OCR (unchanged): 73 pages in 144.4 s (1.98 s per page).

**Table reconstruction is the main new cost**: about 1.6 s per page on average, and up to 35.6 s for one document with large tables. It was 332.4 s before cells were read in parallel (up to 8 at once), pages that cannot hold a line were skipped and the image round trip was removed; the cell text is the same. For thousands of orders, plan it as a background step; reusing the page OCR's word positions instead of re-reading cells is the obvious next optimisation and is not done.

The full test suite first took 13 minutes instead of 3 because every page was searched for tables; it now takes about 3 minutes again.

The memory of the Tesseract processes used for cells was not measured. Page-link latency in the browser was not measured.
