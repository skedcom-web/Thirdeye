"""BP10 G3b: references, typed amounts, cost lines and checks, read from page
text and reconstructed tables. Invented wording and numbers throughout; nothing
here is stored."""

from __future__ import annotations

import inspect

import pytest

from goengine import facts
from goengine.extraction import tables as T
from goengine.extraction.text import PageText
from goengine.facts import checks, costlines
from goengine.facts.amounts import amount_facts
from goengine.facts.references import find_references, match_key, parts


def pages(*texts):
    return [PageText(i + 1, t) for i, t in enumerate(texts)]


def refs(*texts):
    return {r["printed_text"]: r for r in find_references(pages(*texts))}


# -- references --------------------------------------------------------------

def test_a_reference_is_shown_as_printed_and_keeps_its_suffix():
    found = refs("Cost as per TNMSC rate Contract ref: E9001/VEH/RC/TNMSC/ ENGG/2025-1, Dt.13.03.2026 is high.")
    (printed, ref), = found.items()
    assert printed == "E9001/VEH/RC/TNMSC/ ENGG/2025-1"
    assert ref["match_key"] == "E9001/VEH/RC/TNMSC/ENGG/2025-1"
    assert (ref["kind"], ref["kind_group"], ref["date"]) == ("RATE_CONTRACT", "PROCUREMENT", "2026-03-13")
    assert (ref["prefix"], ref["serial"], ref["body"], ref["year"], ref["suffix"]) == ("E", "9001", "TNMSC", "2025", "1")
    assert match_key("E9001/VEH/RC/TNMSC/ENGG/2025") != ref["match_key"]


@pytest.mark.parametrize("printed,expected", [
    ("E9383/FAS-PPP/NHM/TNMSC/ENGG/2026", ("E", "9383", "TNMSC", "2026", None)),
    ("170/TNMSC/ENGG/Civil/2026-HO", (None, "170", "TNMSC", "2026", "HO")),
    ("TNHSP/975/2025-EMS", (None, "975", "TNHSP", "2025", "EMS")),
    ("not a reference", (None, None, None, None, None)),
])
def test_parts_are_optional_and_parsing_never_fails(printed, expected):
    p = parts(printed)
    assert (p["prefix"], p["serial"], p["body"], p["year"], p["suffix"]) == expected


@pytest.mark.parametrize("text,kind,group", [
    ("Online Tender: E9/AB/TNMSC/ENGG/2025, dt:29.07.2025", "TENDER", "PROCUREMENT"),
    ("LOA Ref: E9/AB/TNMSC/ENGG/2026, dt. 07.07.2026 is cancelled", "LOA", "PROCUREMENT"),
    ("Quotation Ref. No. 170/TNMSC/ENGG/Civil/2026-HO", "QUOTATION", "PROCUREMENT"),
    ("From the Director, letter No.3864822/P1/NHM/2026, dated 11.09.2026", "LETTER", "FILE"),
    ("approval of the Finance Department vide e.file\nNo.11823/2026, dated: 07.10.2026", "FINANCE_FILE", "FILE"),
    ("vide @.file.No11823/2026, dated 07.10.2026", "FINANCE_FILE", "FILE"),
    ("as per Proceedings No.145/P15/NHM/2026", "PROCEEDINGS", "FILE"),
])
def test_the_kind_comes_from_the_words_beside_the_reference(text, kind, group):
    (ref,) = find_references(pages(text))
    assert (ref["kind"], ref["kind_group"]) == (kind, group)


def test_a_line_broken_after_a_hyphen_is_one_reference():
    (ref,) = find_references(pages("letter No.S-16012/18/2026-\nNAM, dated 01.10.2026"))
    assert ref["match_key"] == "S-16012/18/2026-NAM"


def test_places_that_disagree_leave_the_kind_to_a_person():
    # facts-1.2 changed one case only: a rate contract also cited as the LOA
    # reference is the rate contract (an LOA is cited by the contract's number).
    # Any other disagreement still leaves the kind to a person.
    (ref,) = find_references(pages("TNMSC rate contract ref: E9/VEH/RC/TNMSC/ENGG/2025-1",
                                   "as per LOA-Ref. No. E9/VEH/RC/TNMSC/ENGG/2025-1, Dated 13-03-2026"))
    assert ref["kind"] == "RATE_CONTRACT" and not ref["kinds_disagree"] and ref["kind_group"] == "PROCUREMENT"
    assert ref["kind_reason"] and "LOA" in ref["kind_reason"]
    assert [(o["page"], o["kind_suggested"]) for o in ref["occurrences"]] == [(1, "RATE_CONTRACT"), (2, "LOA")]
    (other,) = find_references(pages("as per Tender No. T9/VEH/TNMSC/2025-1 dated 01.01.2026",
                                     "and Work order T9/VEH/TNMSC/2025-1 dated 02.01.2026"))
    assert other["kind"] == "UNKNOWN" and other["kinds_disagree"]


@pytest.mark.parametrize("text", [
    "Dated: 07/10/2026 the meeting was held.", "a sum of Rs.24,85,34,990/- is sanctioned",
    "account number 01512701484 of the bank", "the staff and/or the patients", "G.O.(Ms) No.255 dated 10.09.2026",
    "paid at 3/4 of the rate",
])
def test_dates_amounts_accounts_and_prose_are_not_references(text):
    assert find_references(pages(text)) == []


# -- figures and checks -------------------------------------------------------

@pytest.mark.parametrize("printed,value,doubtful", [
    ("24,85,34,990", 248534990, False), ("20,71,000.3", 2071000.3, False), ("213.12", 213.12, False),
    ("4,41 ,000/-", 441000, False), ("₹72,00,000", 7200000, False), ("%7,50,000", 750000, True),
    ("2,595,000", 2595000, True), ("18,87,90,00C", None, False), ("thirty", None, False),
])
def test_indian_figures_and_uncertain_ones(printed, value, doubtful):
    got, doubt = costlines.number(printed)
    assert got == value and bool(doubt) == doubtful


@pytest.mark.parametrize("words,value", [
    ("Twenty-Four Crore Eighty-Five Lakh Thirty-four Thousand Nine Hundred and Ninety", 248534990),
    ("Five Lakh Twelve Thousand", 512000), ("One Hundred and Six", 106), ("Twelve Lakhz", None),
])
def test_amount_words(words, value):
    assert checks.words_to_number(words) == value


def test_tolerance_is_the_smallest_printed_unit():
    unit = checks.precision("27.67", 100000)
    assert unit == 1000
    assert checks.compare(2766000, 2767000, unit) == "rounding difference"
    assert checks.compare(2767000, 2767000, unit) == "agrees"
    assert checks.compare(2700000, 2767000, unit) == "mismatch"


def test_words_and_figures_are_compared():
    text = "Rs. 5,12,000/- (Rupees Five Lakh Twelve Thousand only) and Rs.900/- (Rupees Eight Hundred only)"
    got = [(c["check"], c["result"]) for c in checks.run_checks(pages(text), [], [])]
    assert got == [("words", "agrees"), ("words", "mismatch")]


def table(rows, page=1, index=0, spans=()):
    """A reconstructed table from rows of cell texts."""
    cells = [{"row": r, "col": c, "rowspan": 1, "colspan": 1, "text": t, "uncertain": False, "bbox": [0, 0, 1, 1]}
             for r, row in enumerate(rows) for c, t in enumerate(row) if t is not None]
    for row, col, colspan in spans:
        next(x for x in cells if x["row"] == row and x["col"] == col)["colspan"] = colspan
    return {"page": page, "index": index, "n_rows": len(rows), "n_cols": len(rows[0]), "cells": cells,
            "bbox": [0, 100, 500, 400], "page_height": 800}


ITEMS = [["S.No", "Particulars", "Unit cost", "Qty", "Amount (Rs.)"],
         ["1", "Ambulances including 18% GST", "20,000", "10", "2,00,000"],
         ["2", "Fitting", "1,000", "10", "10,000"],
         ["", "Grand Total", "", "", "2,10,000"]]


def test_cost_lines_and_their_arithmetic():
    lines = costlines.cost_lines([table(ITEMS)])
    assert [(l["row_kind"], l["quantity"], l["unit_price"], l["line_total"]) for l in lines] == [
        ("ITEM", 10, 20000, 200000), ("ITEM", 10, 1000, 10000), ("TOTAL", None, None, 210000)]
    assert lines[0]["tax_basis"] == "including 18% GST"
    assert [c["result"] for c in checks.run_checks([], [], lines)] == ["agrees", "agrees", "agrees"]


def test_a_wrong_figure_is_reported_and_an_unreadable_one_is_not_called_wrong():
    rows = [list(r) for r in ITEMS]
    rows[1][4] = "2,00,500"
    results = [c["result"] for c in checks.run_checks([], [], costlines.cost_lines([table(rows)]))]
    assert results == ["mismatch", "agrees", "mismatch"]
    rows[1][4] = "2,00,00C"
    lines = costlines.cost_lines([table(rows)])
    assert lines[0]["line_total"] is None and lines[0]["total_printed"] == "2,00,00C"
    assert {c["result"] for c in checks.run_checks([], [], lines)} <= {"cannot check", "agrees"}


def test_lakh_headings_scale_only_figures_that_fit():
    small = table([["Activity", "Funds (Rs. in lakhs)"], ["Equipment", "213.12"], ["Works", "40.00"]])
    assert [(l["line_total_rupees"], l["unit_note"]) for l in costlines.cost_lines([small])] == [
        (21312000, None), (4000000, None)]
    full = table([["Activity", "Amount (INR in crores)"], ["Vans", "20,71,00,030"], ["Hearse", "19,72,460"]])
    lines = costlines.cost_lines([full])
    assert [l["line_total_rupees"] for l in lines] == [207100030, 1972460]
    assert all(l["unit_note"] and not l["certain"]["line_total"] for l in lines)


def test_account_details_and_staff_lists_give_no_cost_lines():
    codes = table([["CSS code", "4063"], ["State Drawing Account No.", "01512701484"]])
    staff = table([["S.No", "Name of the Institution", "Staff Nurses"], ["1", "District Hospital", "12"]])
    assert costlines.cost_lines([codes, staff]) == []


def test_a_total_of_a_table_that_began_earlier_is_not_checked():
    rows = [["S.No", "Particulars", "Amount (Rs.)"], ["2", "Monitors", "3,82,000"], ["", "Grand Total", "24,85,000"]]
    results = checks.run_checks([], [], costlines.cost_lines([table(rows)]))
    assert [c["result"] for c in results] == ["cannot check"]


# -- amount types -------------------------------------------------------------

@pytest.mark.parametrize("text,value,kind", [
    ("The Government accord sanction for a sum of Rs.5,12,000/- for the awards.", 512000, "SANCTION"),
    ("The Government of India has approved a sum of Rs.277.20 lakh in the RoP.", 27720000, "CENTRAL_APPROVAL"),
    ("The expenditure works out to Rs.8,69,50,500/- for the year.", 86950500, "ESTIMATE"),
    ("EMD Rs.16,500/- shall be remitted.", 16500, "DEPOSIT"),
])
def test_an_amount_takes_the_type_the_words_give_it(text, value, kind):
    found = [a for a in amount_facts(pages(text)) if a["value_rupees"] == value]
    assert found and {a["amount_type"] for a in found} == {kind}


def test_a_tender_value_printed_without_the_currency_mark():
    text = "Value put to tender (Approx.)\nRs. Rs.\n1 Repair work Rs.16,500/- 16,50,000/-"
    assert [(a["amount_type"], a["value_rupees"]) for a in amount_facts(pages(text))
            if a["value_rupees"] == 1650000] == [("TENDER_VALUE", 1650000)]


def test_reading_facts_takes_no_database():
    assert list(inspect.signature(facts.read_facts).parameters) == ["pages", "tables"]
    assert facts.read_facts(pages("nothing here"))["references"] == []


# -- tables on a page whose rules are broken ----------------------------------

def _page(draw):
    np = pytest.importorskip("numpy")
    page = np.full((2000, 1600), 255, np.uint8)
    draw(page)
    return page


def _vertical(page, x, y0, y1):
    page[y0:y1, x:x + 3] = 0


def _dashed(page, y, x0, x1):
    for start in range(x0, x1, 70):
        page[y:y + 3, start:min(start + 45, x1)] = 0


def test_dashed_rules_do_not_hide_columns():
    """The failure on a real scan: the rows' rules were dashes, so the table
    fell apart and its left columns were lost."""
    xs = [150, 300, 500, 800, 1100, 1450]

    def draw(page):
        for x in xs:
            _vertical(page, x, 400, 1400)
        for y in (400, 600, 1000, 1397):
            _dashed(page, y, 150, 1450)

    grids = T.detect_grids(_page(draw))
    assert len(grids) == 1 and len(grids[0]["xs"]) == len(xs) and len(grids[0]["ys"]) == 4
    assert all(cell[4] for cell in grids[0]["cells"])


def test_two_tables_one_below_the_other_stay_apart():
    def draw(page):
        for top, bottom in ((200, 600), (900, 1500)):
            for x in (200, 500, 900, 1400):
                _vertical(page, x, top, bottom)
            for y in (top, (top + bottom) // 2, bottom - 3):
                page[y:y + 3, 200:1403] = 0

    grids = T.detect_grids(_page(draw))
    assert [(len(g["xs"]), len(g["ys"])) for g in grids] == [(4, 3), (4, 3)]


def test_writing_level_with_a_table_but_outside_it_marks_it_incomplete():
    grid = {"xs": [700, 1000, 1300], "ys": [400, 900]}

    def writing(page):
        for y in range(450, 850, 40):
            for x in range(150, 600, 30):
                page[y:y + 18, x:x + 9] = 0

    assert T._text_left_out(_page(writing), grid)
    assert not T._text_left_out(_page(lambda page: None), grid)
