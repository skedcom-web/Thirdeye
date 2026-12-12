# Detailed results: records 3, 7 and 9

From the final replay (`raw/bp05.json`). Checked by me against the page images and stored text; **not** independently verified, and not yet visually verified by you.

## Record 3: G.O.(Ms) No.425
| Criterion | Result |
|---|---|
| GO-425 classified as an amendment | Pass |
| Relationship to GO-255 is amends | Pass |
| Operative change is inclusion of the Managing Director, TNMSC | Pass |
| Parent context separate from the amendment action | Pass |
| CMCHIS integrated with AB PM-JAY preserved | Pass |
| No operative budget | Pass |
| Jurisdiction unknown | Pass |
| Committee table reconstructed, uncertainty flagged | Pass for office and role of 13 rows. Three serial numbers could not be read and are left empty |

**Operative action (page 1):** Include the Managing Director, Tamil Nadu Medical Services Corporation Limited (TNMSC) as Member of the State Empowered Committee (substitutes table 1 of G.O.(Ms) No.255)

**Amendment:** parent G.O.(Ms) No.255 dated 2026-09-10; amends; action substitute of table 1. Previous wording: not available. Effective date: not stated.

> Amendment In the Government Order first read above, against the table 1, the entries shall be substituted as follows:-

**Committee table (pages 1 and 2)**

| Sl | Office | Role | Change | Doubtful |
|---|---|---|---|---|
| not read | Chief Secretary to Government | Chairperson |  |  |
| not read | Secretary to Government, Health and Family Welfare Department | Member |  |  |
| 3 | Additional Chief Secretary to Government, Finance Department | Member |  |  |
| 4 | Additional Chief Secretary to Government, Municipal Administration and Water Supply Department | Member |  |  |
| 5 | Secretary to Government, Labour Welfare and Skill Development Department | Member |  |  |
| 6 | Secretary to Government, Revenue Administration Disaster Management and Mitigation | Member |  |  |
| 7 | Mission Director, National Health Mission-Tamil Nadu | Member |  |  |
| 8 | Managing Director, Tamil Nadu Medical Services Corporation Limited | Member | added by this order |  |
| 9 | Project Director, Tamil Nadu Health Systems Project | Member convener |  |  |
| 10 | Director of Municipal Administration | Member |  |  |
| not read | Director of Medical Education and Research | Member |  |  |
| 12 | Director of Medical and Rural Health Services | Member |  |  |
| 13 | Director of Public Health and Preventive Medicine | Member |  |  |

The order says "substituted": the whole table replaces the earlier one. Which rows differ from GO-255 beyond the TNMSC inclusion cannot be known without GO-255.

**Review:** NEEDS_REVIEW
- **JURISDICTION_UNRESOLVED** (warn): The text does not establish which district(s) this order applies to; reviewer to decide.
- **AMENDMENT_PREVIOUS_VALUE_UNAVAILABLE** (info): The earlier wording is in the parent order, which this order does not reproduce.

## Record 7: G.O.(Ms) No.416
| Criterion | Result |
|---|---|
| GO number and date | Pass |
| Garbled section code isolated from department name | Pass (normalized department is clean; printed heading is kept and the code is flagged) |
| NHM and Infrastructure Maintenance at separate levels | Pass |
| GO-205 is a reference (earlier action) | Pass |
| Jurisdiction unknown | Pass |
| Tranches, earlier share, operative share, schedule, additional provision distinguishable | Pass |
| 40:60, arrears 2024-25, implementation 2026-27 | Pass |
| No earlier-order amount shown as a new sanction | Pass |
| Accounting schedule reconstructed and totals reconciled without changing figures | Partial: page 3 reconciles; on page 2, the SCSP sub-total differs because two cells are misread by OCR. Flagged, not corrected |
| Page 4 provision not substituted for the sanction | Pass |

**Operative action (page 3):** The Government have decided to sanction and release a sum of Rs.176,66,66,667/- as matching 40% State Share against the Central Share of Grants-in-Aid of Rs.265,00,00,000/- released by the Government of India as second tranche for liquidation of arrears for the year 2024-2025 for implementation of Infrastructure Maintenance, a Centrally Sponsored Plan Scheme during the year 2026-2027 on SNA SPARSH platform

**Financial ledger**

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
| F11 | 1,308,999,333 | other |  |  | accounting head amount | this order's accounting schedule |  | 3 |
| F12 | 1,758,675,933 | revised allocation |  |  | additional provision pending | this order's budget provision | additional provision for F9 | 4 |


**Table on page 2** (total equals operative amount: yes)

| Column | Line | Stated | Rows add to | Result | Rows read with doubt |
|---|---|---|---|---|---|
| Grants-in-Aid released by Government of India (Rs.) | Total (General) | 1,963,499,000 | 1,963,499,000 | agrees | 1 |
| Proportionate State Share (Rs.) | Total (General) | 1,308,999,333 | 1,308,999,333 | agrees | 2 |
| Grants-in-Aid released by Government of India (Rs.) | Total (SCSP) | 655,897,000 | 649,897,000 | **differs** | 1 |
| Proportionate State Share (Rs.) | Total (SCSP) | 437,264,667 | 437,264,687 | **differs** (second OCR reading reconciles) | 3 |
| Grants-in-Aid released by Government of India (Rs.) | Total (STSP) | 30,604,000 | 30,604,000 | agrees | 1 |
| Proportionate State Share (Rs.) | Total (STSP) | 20,402,667 | 20,402,667 | agrees | 0 |
| Grants-in-Aid released by Government of India (Rs.) | Grand Total | 2,650,000,000 | 2,650,000,000 | agrees | 1 |
| Proportionate State Share (Rs.) | Grand Total | 1,766,666,667 | 1,766,666,667 | agrees | 1 |

40:60 share holds in 16 of 18 rows.
- 8. Sub-Centres 3601-06-789-05-02-31: central 530,251,000, state read as 353,500,687, expected 353,500,667
- 9. Urban Family Welfare Centre 3601-06-789-05-03-31: central 883,000, state read as 4,588,667, expected 588,667

**Table on page 3** (total equals operative amount: yes)

| Column | Line | Stated | Rows add to | Result | Rows read with doubt |
|---|---|---|---|---|---|
| Amount in rupees | Total | 1,766,666,667 | 1,766,666,667 | agrees | 0 |

**Review:** NEEDS_REVIEW
- **DEPARTMENT_CODE_GARBLED** (warn): The department heading section code contains OCR-garbled characters.
- **JURISDICTION_UNRESOLVED** (warn): The text does not establish which district(s) this order applies to; reviewer to decide.
- **SCHEDULE_TOTAL_MISMATCH** (warn): Table on page 2: ': Total (SCSP)' states 655,897,000 but its rows as read add to 649,897,000 (1 row(s) read with doubt). Nothing is corrected; check the page.
- **SHARE_ARITHMETIC_MISMATCH** (warn): Table on page 2: 2 row(s) do not show the 40:60 share as read (first: 8. Sub-Centres 3601-06-789-05-02-31).

## Record 9: G.O.(Ms) No.339
| Criterion | Result |
|---|---|
| Five districts retained with stage-aware scope | Pass |
| No-additional-funds condition attached to Dharmapuri only | Pass |
| Government of India ratification dependency on Dharmapuri | Pass |
| Future expansion conditional, not current jurisdiction | Pass |
| All five amounts distinct and evidence-linked | Pass |
| Rs.869.50 lakh against Rs.8,69,50,500 shown, not corrected | Pass |
| G.O.245 is a reference (delegated power), not an amendment | Pass |
| Page links resolve to the correct page | Page numbers checked against stored page text; **click-through needs your visual check** |

**Operative action (page 3):** The Government have accorded necessary permission to the Mission Director, National Health Mission-Tamil Nadu to implement HPV-DNA Testing programme in five identified high-burden districts, namely Dharmapuri, Viluppuram, Tiruvannamalai, Perambalur and Ariyalur in the first phase utilizing the funds approved under FMR Code:HSS-R.21-206 (7.5.16-NPNCD) in NHM RoP.2026-27 under State Specific Initiatives and Innovations, subject to the condition that no additional funds shall be sanctioned for Dharmapuri District and ratification of Government of India shall be obtained for including the Dharmapu

**Conditions**

| # | Type | Scope | Applies to | Stage | Dependency | Page |
|---|---|---|---|---|---|---|
| C1 | funding | SPECIFIC_DISTRICT | Dharmapuri | proposal |  | 2 |
| C2 | expansion | PROGRAMME |  | proposal |  | 3 |
| C3 | implementation_phase | ALL_LISTED_DISTRICTS | Dharmapuri, Viluppuram, Tiruvannamalai, Perambalur, Ariyalur | decision |  | 3 |
| C4 | funding | SPECIFIC_DISTRICT | Dharmapuri | decision |  | 3 |
| C5 | approval | SPECIFIC_DISTRICT | Dharmapuri | decision | Government of India ratification | 3 |
| C6 | expansion | PROGRAMME |  | decision | Government of India approval | 3 |

**Financial ledger**

| Fact | Rupees | Role | Share | Tranche | Event | Stage | Relationships | Page |
|---|---|---|---|---|---|---|---|---|
| F1 | 87,000,000 | estimated expenditure |  |  | announced | announcement being implemented |  | 1 |
| F2 | 86,950,000 | approved allocation **(operative)** |  |  | allocated | Government of India approval cited |  | 2 |
| F3 | 2,000,000 | delegated financial power |  |  | delegated limit | not stated | delegated limit for | 2 |
| F4 | 700 | unit rate |  |  | rate | not stated |  | 2 |
| F5 | 86,950,500 | estimated expenditure |  |  | calculated | not stated | derived from unit rate F4; unresolved relationship F2 | 2 |

**Review:** NEEDS_REVIEW
- **CONDITIONAL_JURISDICTION** (warn): The order attaches a condition to Dharmapuri; a district list alone is incomplete.
- **ESTIMATE_DIFFERS_FROM_ALLOCATION** (warn): Approved allocation 86,950,000 and estimated expenditure 86,950,500 differ by 500. Both are kept as stated.
- **DISTRICT_ADDED_WITHOUT_FUNDS** (warn): Dharmapuri is included without additional funds.
- **JURISDICTION_DEPENDS_ON_APPROVAL** (warn): Inclusion of Dharmapuri depends on Government of India ratification, which this order does not show as obtained.
- **DIFFERENT_SCOPE_BETWEEN_STAGES** (info): The external approval names 4 districts and the decision 5; different stages, not a contradiction.
