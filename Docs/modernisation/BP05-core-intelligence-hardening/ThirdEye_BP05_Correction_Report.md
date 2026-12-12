# BP05 correction report

_12 December 2026, after your review of the screenshots. Branch `bp05-core-intelligence-hardening`, commit(s) `66bdb90`, `a7e2ee9`._

## Record 3 (G.O.425)
| Issue | Root cause | Correction | Source |
|---|---|---|---|
| Serial numbers 1, 2 and 11 unread | A lone "1." or "2." in a large cell, with soft grey scan edges, was read as letters | Number columns are read from three preparations of the cell image (black and white, trimmed to the ink, inside and just past the rules). All 13 now read; none is filled in by counting | p1 table rows 1-2; p2 table row 8 (Sl.11). Before: "11:", "Zz", "ர."; now "1.", "2.", "11." |
| Serial and name confidence mixed | One flag per row | Committee list shows serial, office and role confidence separately; an unreadable serial is shown as UNCERTAIN with what was read | tables panel |
| Organisation list unclear or incomplete | Two committees read as one name; no roles | Split "State Empowered Committee" and "Tender Scrutiny Committee"; each entry says why it is there (primary or integrated scheme, committee changed, committee only in the title, officer added, officer requested the change, named only in a member's office). Added "requested this change to" and "added as Member of" | p1 para 2 |
| Amendment reading | No defect | Unchanged: TNMSC Managing Director added by substituting table 1 of G.O.255 | p1 |

## Record 7 (G.O.416)
**Page 2 sub-total.** The page image is clear. The difference came from our reading, not the order: the cell box cut off the tails of commas, and grey scan edges added strokes. Arithmetic was not used to choose any value.

| Cell (p2 table) | Read before | Read now | Still shaded |
|---|---|---|---|
| Row 9 (Sl.9), Government of India | §8,83,000/- | 68,83,000/- | no |
| Row 8 (Sl.8), State share | 35.35.00.687/- | 35,35,00,667/- | yes: low OCR confidence (0.37) |
| Row 2 (Sl.2), State share | 100,18,98.667/- | 100,18,98,667/- | yes: low OCR confidence (0.52) |
| Rows 4, 8, 12, 13 and others | stray full stops or minus signs | clean | no |

All sub-totals and grand totals now agree with the cells as read, and the 40:60 share holds in 18 of 18 rows. The two shaded cells match the image on my inspection.

| Issue | Root cause | Correction | Source |
|---|---|---|---|
| Only one of three accounting heads in the ledger | The other two are printed without "Rs." | All three are ledger entries (F11, F13, F14), each linked to its table cell and to the sanction F9: 1,30,89,99,333 + 43,72,64,667 + 2,04,02,667 = 1,76,66,66,667, the schedule total | p3 table rows 2-4 |
| Repeated Rs.265 crore unclear | Later mentions do not repeat the tranche or letter | F5, F8 and F10 stay separate and point to F4 (tranche 2, letter third read above, shown with its text). Nothing is copied onto a mention that does not say it | p1, p2, p3 |
| Arrears and implementation years mixed | The stored "period" took the first year in the sentence (the arrears year); a second fault treated "arrears for the year" as a financial year | "Arrears period 2024-25" and "implementation year 2026-27" are shown apart; period stores the implementation year or nothing | p3 para 3 |

## Record 9 (G.O.339)
| Issue | Correction | Source |
|---|---|---|
| Four approved districts and Dharmapuri not explicit | New "Districts by stage" table: four named in the Government of India approval, Dharmapuri added by the decision with "no additional funds" and ratification conditions | approval passage p2, decision p3 |
| Rs.500 difference; Rs.20 lakh delegated power | No change; both preserved | p2 |

## Navigation
- Page links now reload the viewer at the page (`?at=N#page=N`). This was a precaution; I did not test the old form.
- **Clicked in the Claude desktop app's built-in browser:** record 3 pages 1, 2; record 7 pages 1-4; record 9 pages 1-3, including the committee and page 2 table links. The viewer showed the named page each time.
- Every link was not clicked one by one. An automated check (`tools/replay/verify_pages.py`) found every quoted passage and amount on the page its link names, for all 15 documents.
- Table values: click a value to see its cell. Opened and compared: the 43,72,64,667 cell on record 7 page 3.
- Not tested in your own browser. A throwaway reviewer account was created in the preview copy for this check and then deactivated.

## Tests
- Full suite in the built image: **971 passed, 1 skipped** (10 new). New tests cover grouped figures and short serials on drawn tables, disagreeing readings, uncertain serials, accounting heads, repeated central figures, arrears period, districts by stage, split committees, cell images, login on the cell route and the link form.
- V003 to V005 applied, rolled back and re-applied on a copy.

## 15-document regression (same corpus, provisional answers)
| Change | Records |
|---|---|
| Two accounting-head entries added; they count as "spurious" against the unchanged provisional answers (amount false positives 1 to 3) | 7 |
| Schedule and share warnings cleared because cells now read correctly | 7 |
| Prize table total now agrees (5,12,000); its warning cleared | 4 |

No other field, jurisdiction, condition, role or routing change. Ready for approval stays 1 of 14. Cell text changed in several documents' tables; only records 3 and 7 were checked by eye. Table reading now takes about 119 s for 73 pages (106 s before).

## Safety
Working database fingerprint identical, still schema V002. No record approved, rejected or published. No download, push, merge or deployment. BP04 outputs and original PDFs untouched. Earlier BP05 reports are kept in `corrections/reports_before/`.

## Preview
http://localhost:8096 (records 3, 7 and 9 pending). Your visual check is still to be done.
