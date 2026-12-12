# Table reconstruction

## Method
Numbers in number columns are read from three preparations of the cell image and the shared reading is kept; disagreements are flagged, and no sum takes part. The page is rendered at 300 dpi, deskewed, ruled lines are found, the grid and merged cells are built, and **each cell is OCR'd separately** (English, then English and Tamil when unsure; see above for numbers). Coordinates are stored in PDF points. A table at the top of a page with the same columns as the previous page's last table is joined. The page OCR text is stored unchanged.

## All 15 documents
| Record | Pages | Tables | Cells | Doubtful cells | Seconds |
|---|---|---|---|---|---|
| 1 | 1 | 0 | 0 | 0 | 0.2 |
| 2 | 10 | 6 | 811 | 44 | 35.6 |
| 3 | 2 | 2 | 39 | 0 | 2.3 |
| 4 | 16 | 20 | 603 | 141 | 28.8 |
| 5 | 4 | 3 | 46 | 2 | 3.3 |
| 6 | 3 | 0 | 0 | 0 | 1.0 |
| 7 | 5 | 3 | 120 | 4 | 8.5 |
| 8 | 5 | 2 | 14 | 1 | 3.3 |
| 9 | 3 | 0 | 0 | 0 | 1.3 |
| 10 | 3 | 0 | 0 | 0 | 1.1 |
| 11 | 4 | 4 | 64 | 1 | 3.7 |
| 12 | 4 | 1 | 8 | 1 | 2.4 |
| 13 | 6 | 4 | 274 | 11 | 13.1 |
| 14 | 3 | 3 | 146 | 16 | 7.2 |
| 15 | 4 | 3 | 132 | 4 | 7.2 |

"Doubtful" is OCR's own low confidence or a disagreement between two readings; it is **not** a measured error rate. Cell text has been checked by eye only for record 3 (pages 1-2) and record 7 (pages 2-3).

## Record 3 committee
| Sl | Office | Role | Change | Doubtful |
|---|---|---|---|---|
| 1 | Chief Secretary to Government | Chairperson |  |  |
| 2 | Secretary to Government, Health and Family Welfare Department | Member |  |  |
| 3 | Additional Chief Secretary to Government, Finance Department | Member |  |  |
| 4 | Additional Chief Secretary to Government, Municipal Administration and Water Supply Department | Member |  |  |
| 5 | Secretary to Government, Labour Welfare and Skill Development Department | Member |  |  |
| 6 | Secretary to Government, Revenue Administration Disaster Management and Mitigation | Member |  |  |
| 7 | Mission Director, National Health Mission-Tamil Nadu | Member |  |  |
| 8 | Managing Director, Tamil Nadu Medical Services Corporation Limited | Member | added by this order |  |
| 9 | Project Director, Tamil Nadu Health Systems Project | Member convener |  |  |
| 10 | Director of Municipal Administration | Member |  |  |
| 11 | Director of Medical Education and Research | Member |  |  |
| 12 | Director of Medical and Rural Health Services | Member |  |  |
| 13 | Director of Public Health and Preventive Medicine | Member |  |  |

## Record 7 schedules

**Table on page 2** (total equals operative amount: yes)

| Column | Line | Stated | Rows add to | Result | Rows read with doubt |
|---|---|---|---|---|---|
| Grants-in-Aid released by Government of India (Rs.) | Total (General) | 1,963,499,000 | 1,963,499,000 | agrees | 0 |
| Proportionate State Share (Rs.) | Total (General) | 1,308,999,333 | 1,308,999,333 | agrees | 1 |
| Grants-in-Aid released by Government of India (Rs.) | Total (SCSP) | 655,897,000 | 655,897,000 | agrees | 0 |
| Proportionate State Share (Rs.) | Total (SCSP) | 437,264,667 | 437,264,667 | agrees | 1 |
| Grants-in-Aid released by Government of India (Rs.) | Total (STSP) | 30,604,000 | 30,604,000 | agrees | 0 |
| Proportionate State Share (Rs.) | Total (STSP) | 20,402,667 | 20,402,667 | agrees | 0 |
| Grants-in-Aid released by Government of India (Rs.) | Grand Total | 2,650,000,000 | 2,650,000,000 | agrees | 0 |
| Proportionate State Share (Rs.) | Grand Total | 1,766,666,667 | 1,766,666,667 | agrees | 0 |

40:60 share holds in 18 of 18 rows.

**Table on page 3** (total equals operative amount: yes)

| Column | Line | Stated | Rows add to | Result | Rows read with doubt |
|---|---|---|---|---|---|
| Amount in rupees | Total | 1,766,666,667 | 1,766,666,667 | agrees | 0 |

Visual evidence: `raw/layout/pages/r3_p1.png`, `r3_p2.png`, `r7_p2.png`, `r7_p3.png`.

## Limits
Only ruled tables. Borderless or partly ruled tables are not reported. Rotated pages, multi-column text and nested tables are untested. Very faint or broken rules can merge cells.
