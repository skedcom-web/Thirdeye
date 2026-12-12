"""Writes the PROVISIONAL expected answers for the BP03 corpus.

Read by the engineer from page images and OCR text. NOTHING here is human
verified; every value keeps adjudication status pending_visual_verification
(or not_stated / not_applicable / ambiguous_requires_adjudication)."""
import json, sys

H = "HEALTH AND FAMILY WELFARE"
L = 100_000; CR = 10_000_000


def doc(cls, num, series, date, dept, parent, programme, jur, districts, explicit, conditions, money, operative, refs, subject_start):
    return dict(document_class=cls, go_number=num, series=series, go_date=date, department=dept,
                parent_scheme=parent, programme=programme, jurisdiction_type=jur, districts=districts,
                jurisdiction_explicit=explicit, conditions=conditions, money=money, operative=operative,
                references=refs, subject_start=subject_start)


def m(amount, role, page):
    return {"amount": round(amount, 2), "role": role, "page": page}


NHM = "National Health Mission"; AYUSH = "National AYUSH Mission"
DLG = m(20 * L, "DELEGATED_FINANCIAL_POWER", 2)
REF245 = [{"number": "245", "relation": "REFERS_TO"}]
D = {
 "1": doc("NON_GO", None, None, None, None, None, None, "NOT_APPLICABLE", [], True, [], [], "not_applicable", [], None),
 "2": doc("GO", "427", "Ms", "2026-11-18", H + " (EAP.II/1) DEPARTMENT", NHM, "Staff Nurses", "STATEWIDE", [], False, [],
          [m(42.72 * CR, "ESTIMATED_EXPENDITURE", 1), m(1067.85 * L, "APPROVED_ALLOCATION", 2), m(21000, "SALARY_OR_REMUNERATION", 2)], "ambiguous", [], "Announcement"),
 "3": doc("AMENDMENT", "425", "Ms", "2026-11-16", H + " (EAPI/1) DEPARTMENT", "Comprehensive Health Insurance Scheme", None, "STATEWIDE", [], False, [],
          [], "not_stated", [{"number": "255", "relation": "AMENDS"}], "Chief Minister"),
 "4": doc("GO", "424", "Ms", "2026-11-16", H + " (AD1) DEPARTMENT", None, "Nurses Excellence Award", "STATEWIDE", [], True, [],
          [m(25000, "PER_BENEFICIARY_COST", 2), m(3 * L, "PROPOSED_AMOUNT", 2), m(512000, "SANCTIONED_AMOUNT", 4)], 512000, [{"number": "100", "relation": "REFERS_TO"}], "Announcement"),
 "5": doc("GO", "423", "Ms", "2026-11-16", H + " (EAP.II/1) DEPARTMENT", NHM, "Nutritional Rehabilitation", "MULTI_DISTRICT",
          ["Salem", "Viluppuram", "Thoothukudi", "Tiruppur", "Tirupathur", "Kancheepuram", "Krishnagiri"], True, [],
          [m(99 * L, "ESTIMATED_EXPENDITURE", 1), m(103.95 * L, "APPROVED_ALLOCATION", 2), m(10 * L, "UNIT_RATE", 2), m(2 * L, "UNIT_RATE", 2),
           m(19.95 * L, "OTHER", 2), m(21000, "SALARY_OR_REMUNERATION", 2), m(11000, "SALARY_OR_REMUNERATION", 2), m(20 * L, "DELEGATED_FINANCIAL_POWER", 3), m(84 * L, "SANCTIONED_AMOUNT", 3)],
          "ambiguous", REF245, "Announcement"),
 "6": doc("GO", "426", "Ms", "2026-11-16", H + " (EAPI-1) DEPARTMENT", "Elderly Health Insurance Scheme", None, "STATEWIDE", [], True, [],
          [m(849, "UNIT_RATE", 2)], "not_stated", [], "Announcement"),
 "7": doc("GO", "416", "Ms", "2026-11-11", H + " (EAP.II/1) DEPARTMENT", NHM, "Infrastructure Maintenance", "STATEWIDE", [], False, [],
          [m(230.98 * CR, "RELEASED_AMOUNT", 1), m(153.99 * CR, "REFERENCE_AMOUNT", 1), m(2650000000, "RELEASED_AMOUNT", 1),
           m(1766666667, "SANCTIONED_AMOUNT", 2), m(1758675933, "REVISED_ALLOCATION", 4), m(1308999333, "OTHER", 3)], 1766666667, [{"number": "205", "relation": "REFERS_TO"}], "National Health Mission"),
 "8": doc("GO", "1232", "D", "2026-11-10", H + " (EAP-I-2) DEPARTMENT", "Tamil Nadu Health Systems Project", "Ambulance", "STATEWIDE", [], True, [],
          [m(248534990, "SANCTIONED_AMOUNT", 1), m(207100030, "ESTIMATED_EXPENDITURE", 1), m(1180000, "ESTIMATED_EXPENDITURE", 1), m(208280030, "ESTIMATED_EXPENDITURE", 1),
           m(20.71 * L, "UNIT_RATE", 2), m(38250000, "ESTIMATED_EXPENDITURE", 2), m(578000000, "APPROVED_ALLOCATION", 3), m(289000000, "SANCTIONED_AMOUNT", 3)],
          248534990, [{"number": "137", "relation": "REFERS_TO"}], "Health and Family Welfare Department"),
 "9": doc("GO", "339", "Ms", "2026-11-05", H + " (EAP.II/1) DEPARTMENT", NHM, "HPV-DNA Testing", "MULTI_DISTRICT",
          ["Dharmapuri", "Viluppuram", "Tiruvannamalai", "Perambalur", "Ariyalur"], True, ["ratification", "no additional funds"],
          [m(869.50 * L, "APPROVED_ALLOCATION", 2), DLG, m(700, "UNIT_RATE", 2), m(86950500, "ESTIMATED_EXPENDITURE", 2)], 86950000, REF245, "Announcement"),
 "10": doc("GO", "338", "Ms", "2026-11-05", H + " (EAP.II/1) DEPARTMENT", NHM, "Irumbu Kanmani", "STATEWIDE", [], False, [],
          [m(6.37 * CR, "ESTIMATED_EXPENDITURE", 1), m(637.43 * L, "APPROVED_ALLOCATION", 2), DLG], 63743000, REF245, "Announcement"),
 "11": doc("GO", "336", "Ms", "2026-11-04", H + " (EAP.II/1) DEPARTMENT", NHM, "Newborn", "MULTI_DISTRICT",
          ["Kallakurichi", "Namakkal", "Nagapattinam", "Mayiladuthurai", "Tirunelveli", "Tiruvarur", "Tiruvannamalai"], True, [],
          [m(2.92 * CR, "ESTIMATED_EXPENDITURE", 1), m(20 * L, "DELEGATED_FINANCIAL_POWER", 2), m(325.43 * L, "SANCTIONED_AMOUNT", 3),
           m(280.79 * L, "SANCTIONED_AMOUNT", 3), m(44.64 * L, "SANCTIONED_AMOUNT", 3), m(21000, "SALARY_OR_REMUNERATION", 3),
           m(17500, "SALARY_OR_REMUNERATION", 3), m(11000, "SALARY_OR_REMUNERATION", 3),
           m(40 * L, "OTHER", 3), m(27.67 * L, "OTHER", 3), m(10 * L, "UNIT_RATE", 3), m(213.12 * L, "OTHER", 3),
           m(21 * L, "OTHER", 4), m(5.67 * L, "OTHER", 4), m(7 * L, "UNIT_RATE", 4), m(17.97 * L, "OTHER", 4)], 32543000, REF245, "Announcement"),
 "12": doc("GO", "335", "Ms", "2026-11-04", H + " (EAP.II/1) DEPARTMENT", "Cancer Care Mission", "Nutrition Support", "STATEWIDE", [], False, [],
          [m(277.20 * L, "APPROVED_ALLOCATION", 2), m(700, "UNIT_RATE", 3), m(4200, "PER_BENEFICIARY_COST", 3), m(27720000, "PROPOSED_AMOUNT", 3), m(20 * L, "DELEGATED_FINANCIAL_POWER", 3)],
          27720000, REF245, "Announcement"),
 "13": doc("GO", "331", "Ms", "2026-11-03", H + " [IM 2-2] DEPARTMENT", AYUSH, "School Health Programme", "STATEWIDE", [], False, [],
          [m(1.60 * CR, "SANCTIONED_AMOUNT", 1), m(160000, "UNIT_RATE", 2), m(40000, "SALARY_OR_REMUNERATION", 2)], 16000000, [], "Announcement"),
 "14": doc("GO", "333", "Ms", "2026-11-03", H + " [IM 2/2] DEPARTMENT", AYUSH, "School Health Programme", "MULTI_DISTRICT", ["Ramanathapuram", "Virudhunagar"], True, [],
          [m(5209500, "SANCTIONED_AMOUNT", 1), m(56 * L, "ESTIMATED_EXPENDITURE", 1)], 5209500, [], "Announcement"),
 "15": doc("GO", "332", "Ms", "2026-11-03", H + " [IM 2/2] DEPARTMENT", AYUSH, "Fertility Care", "STATEWIDE", [], True, [],
          [m(10350000, "SANCTIONED_AMOUNT", 1), m(1.03 * CR, "PROPOSED_AMOUNT", 1), m(7200000, "OTHER", 2), m(2400000, "OTHER", 2), m(750000, "OTHER", 2),
           m(20000, "SALARY_OR_REMUNERATION", 2), m(25000, "UNIT_RATE", 2)], 10350000, [], "Announcement"),
}
if len(sys.argv) > 2 and sys.argv[2] == "--bp04":
    # BP04 additions only: two spelled-Tamil announcement figures that exist on page 1 and were not listed before.
    D["9"]["money"].append(m(8 * CR + 70 * L, "ESTIMATED_EXPENDITURE", 1))
    D["12"]["money"].append(m(2 * CR + 77 * L, "PROPOSED_AMOUNT", 1))
json.dump({"status": "PROVISIONAL_pending_visual_verification", "documents": D}, open(sys.argv[1], "w", encoding="utf-8"), indent=1, ensure_ascii=False)
