# Architecture and gap assessment

## Baseline checked before coding
Branch `bp04-conditional-finance-hardening` at `15d59b3`; BP04 manifest verified; live database at schema V002 (V003 and V004 **not** applied), fingerprint recorded; BP04 outputs copied to `raw/baseline/` with hashes.

## Pipeline after BP05
PDF → page text/OCR → **table reconstruction** (`tables.py`) → region structure → fields, jurisdiction, financial facts (**`finance.py`** event attributes) → **understanding** (`understanding.py`: amendment, operative action, entities, committees, schedules) → relationships (`reconcile.py`) → assessment → record page.

## Gap matrix
| Objective | Gap in BP04 | BP05 | Status |
|---|---|---|---|
| A Financial lifecycle | role keyword only; repeats inconsistent | events, stages, shares, tranches, years, arithmetic | Done for the patterns seen; unmeasured elsewhere |
| B Amendments | relation only | delta, action, target, stated change, use of references | Done for substitution; other actions untested on real orders |
| C Hierarchy | two flat fields | typed entities and stated relationships | Partial: no precision measure; several entity types missing |
| D Operative action | abstract copied | deciding sentence, years; concise programme | Partial: first deciding passage, not a structured decomposition of every item |
| E Tables | flattened text | cell grid, merged cells, continuation, arithmetic | Done for ruled tables |
| F Jurisdiction | BP04 | preserved | Effective periods not added |
| G Evidence, confidence | page links | page and passage for new items; cell boxes and confidence | Partial: no semantic confidence score; no region highlighting |
| H Routing | BP04 | schedule, share and amendment findings | Done; no policy change. Per-document-type gates not added |

## Work packages
WP1 to WP5 and WP8 done as above. WP6: preserved and re-tested, not extended. WP7: new findings added; consolidation of overlapping warnings not done.
