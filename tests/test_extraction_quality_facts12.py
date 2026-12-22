"""facts-1.2 / ruled-grid-2.1: extraction quality improvements found on a real
five-page procurement order. One regression test (at least) per defect, plus
the exception-based validation and the guarded in-place re-read. Invented
wording, names and numbers throughout; only the shapes of the defects are
taken from the order."""

from __future__ import annotations

import pytest

from goengine import audit
from goengine.extraction import metadata as meta
from goengine.extraction import ocr
from goengine.extraction import tables as T
from goengine.extraction.finance import join_continued
from goengine.extraction.text import PageText
from goengine.facts import READER_VERSION, read_facts
from goengine.facts import costlines as CL
from goengine.facts import validation as V
from goengine.facts import view
from goengine.facts.amounts import amount_facts
from goengine.facts.checks import RECONCILED
from goengine.facts.parties import find_parties
from goengine.facts.references import display_form, find_references


def pages(*texts):
    if len(texts) == 1 and "<<PAGE>>" in texts[0]:
        texts = tuple(texts[0].split("<<PAGE>>"))
    return [PageText(i + 1, t) for i, t in enumerate(texts)]


HEAD = """ABSTRACT
Health Department - Example Ambulance Project - Procurement of 40 Ambulances and Medical Equipment at a cost
of Rs.9,64,00,000/- under NHM funds - Sanctioned - Orders - Issued.
HEALTH AND FAMILY WELFARE (EAP-I-2) DEPARTMENT
G.O.(D) No.777 Dated: 01.02.2026
Read:
From the Project Director, Example Ambulance Project, Ref.No. EAP/12/2025-EMS Dated: 02.01.2026.
ORDER:
The Government has been successfully implementing the emergency ambulance service since 15.09.2008. Subsequently, the
service has been expanded in a phased manner, and at present 900 ambulances are operating across all 38 districts of
Tamil Nadu. These ambulances were procured by the Example Ambulance Project through the Example Medical Services
Corporation Limited and were subsequently handed over to Sample Rescue Society after the necessary modifications.
2. The Project Director has also stated that the Replacement Committee recommended for procurement of 40 new ambulances
for a total cost of Rs.8,00,00,000/- and minor fabrication cost for a sum of Rs. 4,00,000/- through EMSC for a sum of
Rs. 8,04,00,000/- which will be sanctioned by the National Health Mission, the funds may be utilized after Government
permission. (Cost of one ambulance as per EMSC rate Contract ref: E2001/VEH/RC/EMSC/ ENGG/2025-1, Dt.01.01.2026) is
Rs.20.00 lakh) and in additional new 64 Multi Para Monitor for cost of Rs.1,60,00,000/-.
<<PAGE>>3. The total financial requirement works out to Rs. 9,64,00,000/- (Rupees Nine Crore Sixty-Four Lakh only).
4. The Government of India has approved the Operational cost of Rs. 30,00,00,000/- for the State. Out of the above
amount, a sum of Rs. 15,00,00,000/- shall be sanctioned to the Project.
5. The Government, after careful examination, have decided to accept the proposal and accordingly issue the following orders:
i. The Project Director is permitted to accord sanction for the procurement at a total cost of Rs. 9,64,00,000/-
(Rupees Nine Crore Sixty-Four Lakh only).
ii. The Managing Director, Example Medical Services Corporation Limited is permitted to procure the ambulances as per
LOA-Ref. No. E2001/VEH/RC/EMSC/ENGG/2025-1 dated 01-01-2026 and Medical Equipment LOA Ref. No. E2002/ MON/RC/EMSC/ENGG/
2025-1, complete all statutory formalities, register the vehicles in the name of the Joint Director of Health
Services, Madurai, and hand over the vehicles to Sample Rescue Society through the Project for operational deployment.
(BY ORDER OF THE GOVERNOR)
"""


# -- defect 1: a Roman numeral in the department's section code -----------------

def _code_image(middle: str):
    """A drawn "(ABC-?-2)" with an underline: "I" a plain bar, "1" a bar with a flag."""
    from PIL import Image, ImageDraw

    image = Image.new("L", (260, 60), 255)
    d = ImageDraw.Draw(image)
    d.rectangle((4, 8, 8, 48), fill=0)                       # (
    for x in (16, 44, 72):                                   # A B C as blocks
        d.rectangle((x, 8, x + 20, 48), fill=0)
    d.rectangle((98, 27, 110, 31), fill=0)                   # -
    d.rectangle((126, 8, 131, 48), fill=0)                   # I / 1 stem
    if middle == "1":
        d.polygon([(126, 8), (115, 20), (115, 24), (126, 14)], fill=0)  # the flag of a 1
    d.rectangle((140, 27, 156, 31), fill=0)                  # -
    d.rectangle((164, 8, 186, 48), fill=0)                   # 2
    d.rectangle((194, 8, 198, 48), fill=0)                   # )
    d.rectangle((0, 54, 259, 56), fill=0)                    # underline
    return image


def test_a_plain_bar_between_hyphens_is_the_numeral_I_and_a_flagged_one_stays_1():
    assert ocr.numeral_between_hyphens(_code_image("I")) == "I"
    assert ocr.numeral_between_hyphens(_code_image("1")) == "1"


def test_only_the_hyphen_numeral_code_of_a_department_heading_is_suspect():
    assert ocr._SUSPECT_CODE.search("HEALTH AND FAMILY WELFARE (EAP-1-2) DEPARTMENT")
    assert ocr._SUSPECT_CODE.search("HEALTH AND FAMILY WELFARE (EAP-I-2) DEPARTMENT") is None
    assert ocr._SUSPECT_CODE.search("SCHOOL EDUCATION (PK2) DEPARTMENT") is None


def test_the_department_field_keeps_the_section_code_as_read():
    assert meta.extract_metadata(pages(HEAD)).fields["department"].value == "HEALTH AND FAMILY WELFARE (EAP-I-2) DEPARTMENT"


# -- defect 2: no statewide applicability from a background sentence ----------------

def test_a_sentence_about_where_a_service_runs_today_does_not_make_the_order_statewide():
    j = meta.extract_metadata(pages(HEAD)).jurisdiction
    assert j is None or j.jurisdiction_type != "STATEWIDE"


def test_an_order_that_directs_statewide_application_is_still_statewide():
    text = HEAD.replace("i. The Project Director is permitted",
                        "i. The scheme shall be implemented in all the districts of the State.\nii. The Project Director is permitted")
    j = meta.extract_metadata(pages(text)).jurisdiction
    assert j.jurisdiction_type == "STATEWIDE" and "shall be implemented" in j.evidence_text


# -- defects 3 and 4: the cost table, its continuation and its arithmetic ----------

def _cell(row, col, text, rowspan=1, colspan=1, **extra):
    return {"row": row, "col": col, "rowspan": rowspan, "colspan": colspan, "text": text, "confidence": 0.9,
            "uncertain": False, "bbox": [0, 0, 1, 1], **extra}


def _tables():
    first = {"page": 2, "index": 0, "detector": T.DETECTOR_VERSION, "incomplete": False, "page_height": 842.0,
             "bbox": [90.0, 240.0, 500.0, 760.0], "column_positions": [90.0, 120.0, 205.0, 280.0, 360.0, 500.0],
             "n_rows": 4, "n_cols": 5, "cells": [
                 _cell(0, 0, "S.No"), _cell(0, 1, "Proposed Activity"), _cell(0, 2, "Justification"),
                 _cell(0, 3, "Unit cost/ vehicle"), _cell(0, 4, "Budget Proposed (INR in crores)"),
                 _cell(1, 0, "1", rowspan=2), _cell(1, 1, "Proposal for procurement", rowspan=2),
                 _cell(1, 2, "Procurement of 40 Nos ambulances (including GST 18%)"),
                 _cell(1, 3, "20,00,000"), _cell(1, 4, "8,00,00,000"),
                 _cell(2, 2, "Minor modification for 40 Nos ambulances"), _cell(2, 3, "10,000"), _cell(2, 4, "4,00,000 |"),
                 _cell(3, 1, "Sub Total (a)", colspan=2), _cell(3, 4, "8,04,00,000")]}
    # carried over: the earlier part's 2nd and 3rd columns are one here
    rest = {"page": 3, "index": 0, "detector": T.DETECTOR_VERSION, "incomplete": False, "page_height": 842.0,
            "bbox": [90.0, 67.0, 500.0, 190.0], "column_positions": [90.0, 120.0, 280.0, 360.0, 500.0],
            "n_rows": 3, "n_cols": 4, "cells": [
                _cell(0, 0, "2"), _cell(0, 1, "Multi Para Monitor (New Purchase-64 Nos)"),
                _cell(0, 2, "2,509,000", uncertain=True, doubt="no two readings of this number agree",
                      readings=["2,509,000", "2,960,000", "2,500,000"]),
                _cell(0, 3, "1,60,00,000"),
                _cell(1, 1, "Sub Total(b)", colspan=2), _cell(1, 3, "1,60,00,000"),
                _cell(2, 0, "Grand Total Cost in Rs. (a+b)", colspan=3), _cell(2, 3, "9,64,00,000")]}
    return T.link_continuations([first, rest])


def test_a_continuation_with_merged_columns_is_joined_to_the_table_it_continues():
    tables = _tables()
    assert tables[1]["continues_page"] == 2 and tables[1]["column_map"]["_edges"] == [0, 1, 3, 4, 5]
    joined = join_continued(tables)
    assert len(joined) == 1 and joined[0]["pages"] == [2, 3]
    monitor = next(c for c in joined[0]["cells"] if c["text"].startswith("2,509"))
    assert monitor["col"] == 3 and monitor["printed_col"] == 2


def test_a_continuation_needs_matching_rules_and_no_heading_of_its_own():
    first, rest = _tables()
    moved = {**rest, "column_positions": [90.0, 150.0, 280.0, 360.0, 500.0], "continues_page": None}
    assert T.link_continuations([first, moved])[1]["continues_page"] is None
    headed = {**rest, "cells": [_cell(0, 0, "S.No")] + rest["cells"][1:], "continues_page": None}
    assert T.link_continuations([first, headed])[1]["continues_page"] is None


def test_rows_subtotals_and_the_grand_total_are_read_and_checked_across_the_page_break():
    tables = _tables()
    facts = read_facts(pages("x", "y", "z"), tables)
    lines = facts["cost_lines"]
    kinds = [(l["page"], l["row_kind"], l["line_total"]) for l in lines]
    assert kinds == [(2, "ITEM", 80000000.0), (2, "ITEM", 400000.0), (2, "SUBTOTAL", 80400000.0),
                     (3, "ITEM", 16000000.0), (3, "SUBTOTAL", 16000000.0), (3, "TOTAL", 96400000.0)]
    results = {(c["check"], c.get("row_index")): c["result"] for c in facts["checks"] if c["check"] != "words"}
    assert results[("subtotal", 3)] == "agrees" and results[("subtotal", 5)] == "agrees"
    assert results[("total", 6)] == "agrees"
    assert results[("line", 1)] == "agrees" and results[("line", 2)] == "agrees"


def test_a_crores_heading_over_rupee_figures_is_settled_only_by_the_tables_own_arithmetic():
    lines = CL.cost_lines(_tables())
    assert all(l["unit"] is None and l["scale"] == 1 and "rows add up" in l["unit_note"] for l in lines)
    tables = _tables()
    tables[0]["cells"][-1] = _cell(3, 4, "9,99,99,999")  # a subtotal that disagrees
    broken = CL.cost_lines(tables)
    assert all(not any(l["certain"].values()) for l in broken if l["table_page"] == 2)


def test_rule_remnants_do_not_stop_a_figure_being_read():
    assert CL.number("11,80,000 |") == (1180000.0, None)
    assert CL.number("| 680.00") == (680.0, None)


def test_an_unclear_unit_price_is_reconciled_only_when_its_own_readings_carry_the_implied_figure():
    lines = CL.cost_lines(_tables())
    monitor = next(l for l in lines if l["page"] == 3 and l["row_kind"] == "ITEM")
    assert monitor["quantity"] == 64 and monitor["unit_price"] == 250000 and monitor["certain"]["unit_price"]
    how = monitor["resolved"]["unit_price"]
    assert how["method"] == "ARITHMETIC_RECONCILED" and how["supporting"] == ["2,509,000", "2,500,000"]
    facts = read_facts(pages("x", "y", "z"), _tables())
    line_check = next(c for c in facts["checks"] if c["check"] == "line" and c["page"] == 3)
    assert line_check["result"] == RECONCILED  # never reported as an independent agreement


def test_one_supporting_reading_or_none_leaves_the_figure_uncertain():
    tables = _tables()
    cell = next(c for c in tables[1]["cells"] if c["text"].startswith("2,509"))
    cell["readings"] = ["2,509,000", "2,960,000"]
    one = next(l for l in CL.cost_lines(tables) if l["page"] == 3 and l["row_kind"] == "ITEM")
    assert one["unit_price"] == 2509000 and not one["certain"]["unit_price"] and "resolved" not in one
    cell["readings"] = ["3,111,000", "3,222,000"]
    none = next(l for l in CL.cost_lines(tables) if l["page"] == 3 and l["row_kind"] == "ITEM")
    assert not none["certain"]["unit_price"] and "resolved" not in none
    assert CL.supporting_readings(["2,55,000", "2,595,000", "2,999,000"], 255000) == ["2,55,000", "2,595,000"]


# -- defects 5 and 6: amount roles, and a repeated figure is not a new sanction -------

def test_each_amount_takes_the_role_the_order_gives_it():
    found = {(a["page"], a["value_rupees"]): a for a in amount_facts(pages(HEAD))}
    types = {k: a["amount_type"] for k, a in found.items()}
    assert types[(1, 80000000.0)] == "PROPOSED"
    assert types[(1, 400000.0)] == "PROPOSED"
    assert types[(1, 80400000.0)] == "PROPOSED"
    assert types[(1, 2000000.0)] == "UNIT_PRICE"
    assert types[(1, 16000000.0)] == "PROPOSED"
    assert types[(2, 300000000.0)] == "CENTRAL_APPROVAL"
    assert types[(2, 150000000.0)] == "EARMARK"


def test_a_repeated_figure_keeps_each_role_and_points_at_the_sanction_it_repeats():
    amounts = [a for a in amount_facts(pages(HEAD)) if a["value_rupees"] == 96400000.0]
    by_context = {a["context"]: a for a in amounts}
    assert set(by_context) == {"subject line", "recital", "operative order"}
    assert by_context["operative order"]["amount_type"] == "SANCTION" and by_context["operative order"]["repeats"] is None
    assert by_context["recital"]["amount_type"] == "ESTIMATE"
    for c in ("subject line", "recital"):
        assert by_context[c]["repeats"] == {"page": 2, "amount_type": "SANCTION", "context": "operative order"}
        assert by_context[c]["times_stated"] == 3


# -- defect 7: references ---------------------------------------------------------

def test_a_reference_is_shown_without_ocr_spacing_and_stored_as_printed():
    refs = {r["match_key"]: r for r in find_references(pages(HEAD))}
    rc = refs["E2001/VEH/RC/EMSC/ENGG/2025-1"]
    assert rc["printed_text"] == "E2001/VEH/RC/EMSC/ ENGG/2025-1"
    assert rc["display"] == "E2001/VEH/RC/EMSC/ENGG/2025-1" == display_form(rc["printed_text"])
    assert display_form("E2002/ MON/RC/EMSC/ENGG/ 2025-1") == "E2002/MON/RC/EMSC/ENGG/2025-1"


def test_a_rate_contract_cited_as_an_loa_is_the_rate_contract_and_an_loa_alone_stays_an_loa():
    refs = {r["match_key"]: r for r in find_references(pages(HEAD))}
    rc = refs["E2001/VEH/RC/EMSC/ENGG/2025-1"]
    assert rc["kind"] == "RATE_CONTRACT" and not rc["kinds_disagree"]
    assert sorted(o["kind_suggested"] for o in rc["occurrences"]) == ["LOA", "RATE_CONTRACT"]
    assert "cited as the LOA reference" in rc["kind_reason"]
    loa = next(r for k, r in refs.items() if k.startswith("E2002"))
    assert loa["kind"] == "LOA"


def test_two_procurement_kinds_other_than_rc_and_loa_still_leave_the_kind_to_a_person():
    text = "As per Tender No. T1/AB/2025 dated 01.01.2026 and Work order T1/AB/2025 dated 02.01.2026 the work is done."
    ref = find_references(pages(text))[0]
    assert ref["kind"] == "UNKNOWN" and ref["kinds_disagree"]


# -- defect 8: party roles ------------------------------------------------------------

def test_the_operative_order_decides_a_role_over_a_recital_and_no_party_is_a_supplier():
    found = {p["role"]: p for p in find_parties(pages(HEAD))}
    assert found["OPERATOR"]["name"] == "Sample Rescue Society" and "hand over the vehicles" in found["OPERATOR"]["quote"]
    assert found["BUYER"]["name"] == "Example Medical Services Corporation Limited"
    assert found["REGISTRATION_OFFICE"]["role_words"] == "vehicles registered in the name of"
    assert found["PROJECT_BODY"]["name"] == "Example Ambulance Project"
    words = " ".join(view.ROLE_WORDS.values()).lower()
    assert view.ROLE_WORDS["BUYER"] == "Procuring agency" and view.ROLE_WORDS["OPERATOR"] == "Operational recipient"
    assert view.ROLE_WORDS["PROJECT_BODY"] == "Project authority"
    assert "supplier" not in words and "contractor" not in words


# -- exception-based validation ------------------------------------------------------

def _row(table, **fact):
    base = {"id": fact.pop("id"), "origin": "extracted", "page_number": 1}
    return {"fact": {**base, **fact}, "cells": fact.pop("cells", None) if "cells" in fact else None,
            "occurrences": [], "warnings": [], "state": "unreviewed", "state_words": "", "table": table}


def test_validation_criteria_are_explicit_and_exceptions_carry_a_reason():
    refs = [_row("procurement_references", id=1, kind="RATE_CONTRACT"), _row("procurement_references", id=2, kind="UNKNOWN")]
    refs[0]["occurrences"] = [{"kind_suggested": "RATE_CONTRACT", "page_number": 2}, {"kind_suggested": "LOA", "page_number": 4}]
    states = V._references(refs)
    assert states[1]["status"] == V.VALIDATED and states[1]["criterion"] == "R1" and "LOA on page 4" in states[1]["reason"]
    assert states[2]["status"] == V.EXCEPTION
    amounts = [_row("go_amount_facts", id=3, amount_type="SANCTION", value_rupees=96400000.0, subject="operative order"),
               _row("go_amount_facts", id=4, amount_type="UNCLASSIFIED", value_rupees=5.0)]
    states = V._amounts(amounts, {"words": {96400000.0}, "grand_totals": set()})
    assert states[3]["criterion"] == "A2" and states[4]["status"] == V.EXCEPTION
    states = V._amounts(amounts[:1], {"words": set(), "grand_totals": set()})
    assert states[3]["status"] == V.EXCEPTION  # a sanction needs corroboration
    two = amounts[:1] + [_row("go_amount_facts", id=5, amount_type="SANCTION", value_rupees=7.0)]
    assert V._amounts(two, {"words": {96400000.0, 7.0}, "grand_totals": set()})[3]["status"] == V.EXCEPTION
    parties = [_row("go_parties", id=6, role="BUYER", role_words="is permitted to procure"),
               _row("go_parties", id=7, role="NAMED_FIRM", role_words="M/s")]
    states = V._parties(parties)
    assert states[6]["criterion"] == "P1" and states[7]["status"] == V.EXCEPTION
    places = [_row("go_places", id=8, place_role="MENTIONED")]
    assert V._places(places)[8]["status"] == V.INFORMATION


def test_cost_lines_are_validated_by_arithmetic_and_the_rest_are_exceptions():
    def line(id, row, kind, check, total, certain=True, resolved=None):
        r = _row("go_cost_lines", id=id, table_page=2, table_index=0, row_index=row, row_kind=kind, check_result=check,
                 line_total=total)
        r["cells"] = {"certain": {"line_total": certain}, "resolved": resolved}
        return r
    rows = [line(1, 1, "ITEM", "agrees", 10.0), line(2, 2, "ITEM", "cannot check", 5.0),
            line(3, 3, "SUBTOTAL", "agrees", 15.0), line(4, 4, "ITEM", "cannot check", 2.0, certain=False),
            line(5, 5, "SUBTOTAL", "cannot check", 9.0)]
    states = V._cost_lines(rows)
    assert states[1]["criterion"] == "C1" and states[2]["criterion"] == "C2" and states[3]["criterion"] == "C2"
    assert states[4]["status"] == V.EXCEPTION and states[5]["status"] == V.EXCEPTION
    rows[3]["cells"]["resolved"] = {"unit_price": {"evidence": "2 x 1 = 2", "supporting": ["a", "b"]}}
    assert V._cost_lines(rows)[4]["criterion"] == "C3"


def test_validation_writes_nothing_and_a_persons_decision_wins(conn, settings, parsed_documents):
    record_id = int(conn.execute("SELECT id FROM go_records ORDER BY id").fetchone()["id"])
    before = {t: conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"]
              for t in ("fact_reviews", "audit_log", "record_assessments", "go_records")}
    summary = V.record_summary(conn, record_id)
    after = {t: conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"] for t in before}
    assert before == after
    assert summary["counts"]["total"] == sum(len(s["rows"]) for s in view.staff(conn, record_id).values())
    from goengine import assessment
    assert summary["readiness_level"] == assessment.readiness(conn, record_id)["level"]


# -- the guarded in-place re-read ---------------------------------------------------

def _newer_reader(monkeypatch, version):
    from goengine import facts
    from goengine.facts import store

    monkeypatch.setattr(facts, "READER_VERSION", version)
    monkeypatch.setattr(store, "READER_VERSION", version)


def test_an_untouched_record_is_re_read_in_place_with_history_kept(conn, settings, parsed_documents, monkeypatch):
    from goengine.operations import reread

    # the fixture's records were read at ingest with this reader; a re-read needs a newer one
    with pytest.raises(reread.RereadRefused, match="already read with this engine"):
        reread.reread(conn, settings, int(conn.execute("SELECT id FROM go_records ORDER BY id").fetchone()["id"]), actor="t")
    _newer_reader(monkeypatch, "facts-next")

    record = conn.execute("SELECT * FROM go_records ORDER BY id").fetchone()
    record_id, old_extraction = int(record["id"]), int(record["extraction_id"])
    sha = conn.execute("SELECT sha256 FROM documents WHERE id = ?", (record["document_id"],)).fetchone()["sha256"]
    old_fields = {r["id"] for r in conn.execute("SELECT id FROM go_fields WHERE record_id = ? AND superseded_by IS NULL",
                                                (record_id,)).fetchall()}
    old_facts = conn.execute("SELECT COUNT(*) AS n FROM go_amount_facts WHERE record_id = ?", (record_id,)).fetchone()["n"]
    records_before = conn.execute("SELECT COUNT(*) AS n FROM go_records").fetchone()["n"]

    result = reread.reread(conn, settings, record_id, actor="test:reread")

    now = conn.execute("SELECT * FROM go_records WHERE id = ?", (record_id,)).fetchone()
    assert int(now["extraction_id"]) == result["extraction_id"] != old_extraction
    assert now["status"] == "pending" and now["publication_status"] == "unpublished"
    assert conn.execute("SELECT COUNT(*) AS n FROM go_records").fetchone()["n"] == records_before  # no duplicate record
    assert conn.execute("SELECT sha256 FROM documents WHERE id = ?", (record["document_id"],)).fetchone()["sha256"] == sha
    assert conn.execute("SELECT COUNT(*) AS n FROM extraction_pages WHERE extraction_id = ?", (old_extraction,)).fetchone()["n"] > 0
    superseded = conn.execute("SELECT id FROM go_fields WHERE record_id = ? AND superseded_by IS NOT NULL", (record_id,)).fetchall()
    assert {r["id"] for r in superseded} <= old_fields and superseded
    # earlier facts stay stored, but the staff view shows the current reading only
    assert conn.execute("SELECT COUNT(*) AS n FROM go_amount_facts WHERE record_id = ?", (record_id,)).fetchone()["n"] >= old_facts
    for section in view.staff(conn, record_id).values():
        for x in section["rows"]:
            assert x["fact"]["extraction_id"] == result["extraction_id"] and x["fact"]["method_version"] == "facts-next"
    actions = [e.action for e in audit.trail(conn, entity_type="go_record", entity_id=record_id)]
    assert "record.reread" in actions and "record.reread.replaced" in actions
    replaced = next(e for e in audit.trail(conn, entity_type="go_record", entity_id=record_id) if e.action == "record.reread.replaced")
    assert replaced.detail["previous_extraction_id"] == old_extraction and "go_financial_entries" in replaced.detail["replaced_rows"]
    # a second re-read with the same reader is refused: its unchanged facts are
    # already stored under the earlier extraction and would drop out of view
    shown = sum(len(section["rows"]) for section in view.staff(conn, record_id).values())
    with pytest.raises(reread.RereadRefused, match="already read with this engine"):
        reread.reread(conn, settings, record_id, actor="test:reread")
    assert sum(len(section["rows"]) for section in view.staff(conn, record_id).values()) == shown


def test_an_earlier_re_read_does_not_stop_one_with_a_newer_reader(conn, settings, parsed_documents, monkeypatch):
    from goengine.operations import reread

    record_id = int(conn.execute("SELECT id FROM go_records ORDER BY id").fetchone()["id"])
    _newer_reader(monkeypatch, "facts-next")
    reread.reread(conn, settings, record_id, actor="test:reread")
    _newer_reader(monkeypatch, "facts-next-2")
    result = reread.reread(conn, settings, record_id, actor="test:reread")
    rows = [x for section in view.staff(conn, record_id).values() for x in section["rows"]]
    assert rows and all(x["fact"]["extraction_id"] == result["extraction_id"] for x in rows)


def test_a_record_with_a_persons_work_is_never_re_read(conn, settings, parsed_documents, monkeypatch):
    from goengine import review
    from goengine.operations import reread

    _newer_reader(monkeypatch, "facts-next")

    record_id = int(conn.execute("SELECT id FROM go_records ORDER BY id").fetchone()["id"])
    review.approve(conn, record_id, reviewer="rita", acknowledged=True, reason="checked in test")
    extraction = conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()["extraction_id"]
    with pytest.raises(reread.RereadRefused, match="person's work"):
        reread.reread(conn, settings, record_id, actor="test:reread")
    assert conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()["extraction_id"] == extraction


# -- the second table shape on the same page: lakh tables with a merged total row --

def _lakh_tables(total_text="1,000.00", total_cell=None):
    t = {"page": 3, "index": 1, "detector": T.DETECTOR_VERSION, "incomplete": False, "page_height": 842.0,
         "bbox": [100.0, 260.0, 480.0, 380.0], "column_positions": [100.0, 140.0, 210.0, 360.0, 480.0],
         "n_rows": 4, "n_cols": 4, "cells": [
             _cell(0, 0, "S.No."), _cell(0, 1, "FMR Code"), _cell(0, 2, "Particulars"),
             _cell(0, 3, "Approved amount (Rs. In lakhs)"),
             _cell(1, 0, "1"), _cell(1, 1, "AB.1.1"), _cell(1, 2, "Ambulances, advanced"), _cell(1, 3, "400.00"),
             _cell(2, 0, "2"), _cell(2, 1, "AB.1.2"), _cell(2, 2, "Ambulances, basic"), _cell(2, 3, "600.00"),
             total_cell or _cell(3, 0, f"Total | {total_text}", colspan=4)]}
    return [t]


def test_a_total_row_read_as_one_cell_gives_its_figure_to_the_amount_column():
    lines = CL.cost_lines(_lakh_tables())
    total = lines[-1]
    assert total["row_kind"] == "TOTAL" and total["line_total"] == 1000.0 and total["certain"]["line_total"]
    assert total["line_total_rupees"] == 100000000.0 and total["description"] == "Total"
    facts = read_facts(pages("a", "b", "c"), _lakh_tables())
    assert [c["result"] for c in facts["checks"] if c["check"] == "total"] == ["agrees"]
    # a missing unit price or quantity is not an uncertain figure
    assert lines[0]["certain"]["unit_price"] is None and lines[0]["certain"]["quantity"] is None


def test_an_unclear_total_is_reconciled_only_from_clean_rows_and_two_of_its_own_readings():
    unclear = _cell(3, 3, "__. 1000.00", uncertain=True, doubt="low OCR confidence (0.56)",
                    readings=["__. 1000.00", "1000.00 ~", "..1000.00"])
    tables = _lakh_tables(total_cell=None)
    tables[0]["cells"][-1] = _cell(3, 0, "Total", colspan=3)
    tables[0]["cells"].append(unclear)
    total = CL.cost_lines(tables)[-1]
    assert total["line_total"] == 1000.0 and total["resolved"]["column_3"]["method"] == "ARITHMETIC_RECONCILED"
    facts = read_facts(pages("a", "b", "c"), tables)
    assert [c["result"] for c in facts["checks"] if c["check"] == "total"] == [RECONCILED]
    unclear["readings"] = ["__. 1000.00", "1900.00"]
    tables[0]["cells"][-1] = unclear
    assert "resolved" not in CL.cost_lines(tables)[-1]


def test_a_row_with_several_checked_columns_is_stored_with_its_least_favourable_result(conn, settings, parsed_documents, monkeypatch):
    from goengine.facts import store

    record_id = int(conn.execute("SELECT id FROM go_records ORDER BY id").fetchone()["id"])
    line = {"page": 1, "table_page": 1, "table_index": 0, "row_index": 3, "row_kind": "TOTAL", "description": "Total",
            "quantity": None, "unit_price": None, "line_total": 5.0, "tax_basis": None, "printed": {3: "5.00"},
            "certain": {"line_total": True}, "columns": {}, "unit": None, "unit_note": None, "scale": 1,
            "line_total_rupees": 5.0, "incomplete_table": False, "boxes": {}, "continued_table": False, "total_printed": "5.00"}
    fake = {"references": [], "amounts": [], "parties": [], "places": [], "cost_lines": [line],
            "checks": [{"check": "total", "result": "agrees", "page": 1, "table_index": 0, "row_index": 3},
                       {"check": "total", "result": "mismatch", "page": 1, "table_index": 0, "row_index": 3},
                       {"check": "total", "result": "agrees", "page": 1, "table_index": 0, "row_index": 3}]}
    monkeypatch.setattr(store, "read_facts", lambda pages, tables: fake)
    monkeypatch.setattr(store, "READER_VERSION", "test-worst")
    store.read_record(conn, record_id)
    row = conn.execute("SELECT check_result FROM go_cost_lines WHERE record_id = ? AND method_version = 'test-worst'",
                       (record_id,)).fetchone()
    assert row["check_result"] == "mismatch"
