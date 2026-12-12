# Table reconstruction

## Method
The page is rendered at 300 dpi, deskewed, ruled lines are found, the grid and merged cells are built, and **each cell is OCR'd separately** (English, then English and Tamil when unsure; numbers get a second digits-only reading, and a disagreement is kept and flagged). Coordinates are stored in PDF points. A table at the top of a page with the same columns as the previous page's last table is joined. The page OCR text is stored unchanged.

## All 15 documents
| Record | Pages | Tables | Cells | Doubtful cells | Seconds |
|---|---|---|---|---|---|
| 1 | 1 | 0 | 0 | 0 | 0.2 |
| 2 | 10 | 6 | 811 | 69 | 28.8 |
| 3 | 2 | 2 | 39 | 3 | 2.0 |
| 4 | 16 | 20 | 603 | 143 | 29.7 |
| 5 | 4 | 3 | 46 | 3 | 3.0 |
| 6 | 3 | 0 | 0 | 0 | 1.1 |
| 7 | 5 | 3 | 120 | 12 | 6.5 |
| 8 | 5 | 2 | 14 | 5 | 2.8 |
| 9 | 3 | 0 | 0 | 0 | 1.2 |
| 10 | 3 | 0 | 0 | 0 | 1.1 |
| 11 | 4 | 4 | 64 | 2 | 3.6 |
| 12 | 4 | 1 | 8 | 1 | 2.3 |
| 13 | 6 | 4 | 274 | 29 | 11.1 |
| 14 | 3 | 3 | 146 | 22 | 6.4 |
| 15 | 4 | 3 | 132 | 12 | 6.2 |

"Doubtful" is OCR's own low confidence or a disagreement between two readings; it is **not** a measured error rate. Cell text has been checked by eye only for record 3 (pages 1-2) and record 7 (pages 2-3).

## Record 3 committee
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

## Record 7 schedules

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

Visual evidence: `raw/layout/pages/r3_p1.png`, `r3_p2.png`, `r7_p2.png`, `r7_p3.png`.

## Limits
Only ruled tables. Borderless or partly ruled tables are not reported. Rotated pages, multi-column text and nested tables are untested. Very faint or broken rules can merge cells.
