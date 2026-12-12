# Amendment and parent-order intelligence

## Model
`record_understanding.amendment`: parent, relation, actions (substitute, insert, delete, correct, extend, cancel, supersede, modify) with target, passage, previous value and its status, new value where the order states "for X read Y", stated change, effective date, unresolved points. `reference_uses` says how the operative text uses each cited order; a "Read" listing alone is never treated as an amendment. The stored relation types are unchanged from BP03.

## All 15 documents
| Record | Amendment relation | Actions | Use of cited orders |
|---|---|---|---|
| 1 | none | 0 | no cited GO |
| 2 | none | 0 | no cited GO |
| 3 | amends | 1 | No.255: amended by this order |
| 4 | none | 0 | No.100: mentioned in the order |
| 5 | none | 0 | No.245: cited as authority for a delegated power |
| 6 | none | 0 | no cited GO |
| 7 | none | 0 | No.205: cited as an earlier action |
| 8 | none | 0 | No.137: cited as an earlier action |
| 9 | none | 0 | No.245: cited as authority for a delegated power |
| 10 | none | 0 | No.245: cited as authority for a delegated power |
| 11 | none | 0 | No.245: cited as authority for a delegated power |
| 12 | none | 0 | No.245: cited as authority for a delegated power |
| 13 | none | 0 | no cited GO |
| 14 | none | 0 | no cited GO |
| 15 | none | 0 | no cited GO |

Only record 3 is an amendment in this corpus. Corrigendum, deletion, insertion, extension, cancellation and supersession are covered by patterns, and only "substitute" and "for X read Y" are tested (synthetically). No real example of the others exists in the corpus.

## Limits
Previous wording is never taken from the parent order (not in the corpus). Parent matching uses the number, date and department printed in the order; the parent document is not opened. "Partially amends" is not distinguished from "amends".
