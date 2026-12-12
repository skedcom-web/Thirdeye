# Financial semantics

## Model
One entry per occurrence of a figure. Stored in `go_financial_entries` with `details`: sentence, event, stage, authority, cited instrument, central or State share and percentage, tranche, arrears year, financial year, payment channel, current-order flag, relationships.
- Events: sanctioned and released, sanctioned, sanctioned earlier, allocated, released, requested, calculated, additional provision pending, accounting head amount, announced, delegated limit, rate, remuneration, base of the share calculation.
- Stages: this order's decision, budget provision or accounting schedule; reported from correspondence; earlier Government Order; department's statement or request; Government of India approval cited; announcement.
- Relationships: matching share of, restates, same figure as (different passage role), additional provision for, derived from unit rate, component of total, delegated limit for, reference only, unresolved.

Rules: the attributes come from the amount's own sentence (followed across a page break); what it does not say stays "not stated". A role is changed only where the passage contradicts the keyword role, and the old one is kept in `keyword_role`. A request or recital of the decided figure is not itself operative. The Central share that a State share is measured against never competes as this order's sanction. The single `budget` field is filled only by the existing one-reading rule.

## Arithmetic
40:60 share, unit rate x quantity, component sums, table totals and per-row shares are checked. Nothing is corrected or rounded; differences are findings.

## Record 7
| Fact | Rupees | Role | Share | Tranche | Event | Stage | Relationships | Page |
|---|---|---|---|---|---|---|---|---|
| F1 | 2,309,800,000 | released amount | central | 1 | released | reported from correspondence |  | 1 |
| F2 | 1,539,900,000 | reference amount | state |  | sanctioned earlier | earlier Government Order | reference only; matching share of F1 | 1 |
| F3 | 2,309,800,000 | approved allocation | central |  | allocated | reported from correspondence | same figure as F1 | 1 |
| F4 | 2,650,000,000 | released amount | central | 2 | released | reported from correspondence |  | 1 |
| F5 | 2,650,000,000 | released amount | central |  | base of the share calculation | department's statement or request | same figure as F4 | 2 |
| F6 | 1,766,666,667 | estimated expenditure | state |  | calculated | department's statement or request | matching share of F5 | 2 |
| F7 | 1,766,666,667 | proposed amount | state | 2 | requested | department's statement or request | matching share of F8; same figure as F6 | 3 |
| F8 | 2,650,000,000 | released amount | central | 2 | released | department's statement or request | restates F4 | 3 |
| F9 | 1,766,666,667 | sanctioned amount **(operative)** | state | 2 | sanctioned and released | this order's decision | matching share of F10; same figure as F6 | 3 |
| F10 | 2,650,000,000 | released amount | central | 2 | released | this order's decision | restates F4 | 3 |
| F11 | 1,308,999,333 | other |  |  | accounting head amount | this order's accounting schedule | component of total F9 | 3 |
| F12 | 1,758,675,933 | revised allocation |  |  | additional provision pending | this order's budget provision | additional provision for F9 | 4 |
| F13 | 437,264,667 | other |  |  | accounting head amount | this order's accounting schedule | component of total F9 | 3 |
| F14 | 20,402,667 | other |  |  | accounting head amount | this order's accounting schedule | component of total F9 | 3 |

## Record 9
| Fact | Rupees | Role | Share | Tranche | Event | Stage | Relationships | Page |
|---|---|---|---|---|---|---|---|---|
| F1 | 87,000,000 | estimated expenditure |  |  | announced | announcement being implemented |  | 1 |
| F2 | 86,950,000 | approved allocation **(operative)** |  |  | allocated | Government of India approval cited |  | 2 |
| F3 | 2,000,000 | delegated financial power |  |  | delegated limit | not stated | delegated limit for | 2 |
| F4 | 700 | unit rate |  |  | rate | not stated |  | 2 |
| F5 | 86,950,500 | estimated expenditure |  |  | calculated | not stated | derived from unit rate F4; unresolved relationship F2 | 2 |

## Limits
English sentence cues only. A sentence with several amounts and unusual word order can leave attributes unset or wrong. No separate confidence number per attribute. Events and stages on documents other than 7 and 9 have not been checked line by line.
