# Regression and defect register

## Regressions found and fixed during the work
| Found | Fix |
|---|---|
| Post tables marked remuneration rows as accounting amounts (records 5, 13, 15) | schedule marking limited to unlabelled figures in head-of-account tables |
| School and Fertility programmes removed because the scheme name appeared later in the sentence | compare the concise programme only |
| A recital of the earlier State share taken as this order's action (record 7) | recitals rank below deciding sentences |
| Central share competed as the sanction in a synthetic share order | the figure a share is measured against is never a candidate |
| One large table lost by the no-lines shortcut (record 2) | threshold relaxed; output then identical |
| Printed department code removed from the field, breaking an existing test | printed value kept; clean name is the normalized value |

## Open defects
1. Record 7 page 2: three cells are still shaded as doubtful (low OCR confidence, or only one preparation readable) although they match the page on inspection.
2. Record 4: large blank application forms produce many doubtful cells.
3. The two accounting heads added on record 7 count as "spurious" against the provisional answers, which do not list them; the answers were not changed.
4. Entity list contains some fragments and near-duplicates on other records; not measured.
5. Record 11: the OCR-damaged amount warning from BP04 remains although the cell reading is now available; the two are not yet reconciled.
6. Operative action is a long sentence on several records, and only the first deciding passage.
7. `programme_name` is shorter than before; anything that relied on the long text should use the subject.
8. Records 5, 8: section-code characters may be misread.
9. **Table reading is sensitive to image preparation.** Numbers are now read three ways and compared; words are still read once, and no error rate is measured.
10. Record 7 ledger: the share base and the calculated share keep the roles "released amount" and "estimated expenditure"; the event column carries the exact meaning. The purpose text of one entry is cut mid-phrase.

## Disagreements with the provisional answers (final replay)
| Record | Field | Result | Expected | Got |
|---|---|---|---|---|
| 2 | financial_role | wrong | 106785000.00 APPROVED_ALLOCATION | ESTIMATED_EXPENDITURE |
| 5 | department_with_section | partial | HEALTH AND FAMILY WELFARE (EAP.II/1) DEPARTMENT | HEALTH AND FAMILY WELFARE டதா யா) DEPARTMENT |
| 5 | district_set | partial | Kancheepuram; Krishnagiri; Salem; Thoothukudi; Tirupathur; Tiruppur; Viluppuram | Kancheepuram; Salem; Thoothukudi; Tirupathur; Tiruppur; Viluppuram |
| 5 | financial_role | wrong | 11000.00 SALARY_OR_REMUNERATION | UNKNOWN |
| 7 | department_with_section | partial | HEALTH AND FAMILY WELFARE (EAP.II/1) DEPARTMENT | HEALTH AND FAMILY WELFARE (கயா) DEPARTMENT |
| 7 | financial_mention | spurious | none | 437264667.00 OTHER |
| 7 | financial_mention | spurious | none | 20402667.00 OTHER |
| 8 | department_with_section | partial | HEALTH AND FAMILY WELFARE (EAP-I-2) DEPARTMENT | HEALTH AND FAMILY WELFARE (EAP-1-2) DEPARTMENT |
| 8 | financial_role | wrong | 2071000.00 UNIT_RATE | UNKNOWN |
| 8 | financial_role | wrong | 38250000.00 ESTIMATED_EXPENDITURE | UNKNOWN |
| 11 | financial_role | wrong | 4000000.00 OTHER | UNKNOWN |
| 11 | financial_role | wrong | 2767000.00 OTHER | UNIT_RATE |
| 11 | financial_mention | missed | 21312000.00 OTHER | None |
| 11 | financial_role | wrong | 2100000.00 OTHER | UNKNOWN |
| 11 | financial_role | wrong | 567000.00 OTHER | UNIT_RATE |
| 11 | financial_role | wrong | 1797000.00 OTHER | UNIT_RATE |
| 11 | financial_mention | spurious | none | 213.00 UNIT_RATE |
| 12 | financial_role | wrong | 27700000.00 PROPOSED_AMOUNT | UNKNOWN |
| 15 | financial_role | wrong | 7200000.00 OTHER | SALARY_OR_REMUNERATION |
| 15 | financial_role | wrong | 2400000.00 OTHER | SALARY_OR_REMUNERATION |
| 15 | financial_role | wrong | 750000.00 OTHER | SALARY_OR_REMUNERATION |

## Not proven
Unseen documents; verified accuracy; Tamil GOs, corrigenda, other departments; borderless tables; amendment actions other than substitution.
