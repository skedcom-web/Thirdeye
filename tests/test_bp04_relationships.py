"""BP04 contrast tests: conditions attach only to what they govern, financial
facts keep their roles and relationships, and unresolved semantics never pass
as ready. All inputs are synthetic (they test behaviour, not real-world
accuracy)."""

from __future__ import annotations

import pytest

from goengine import assessment
from goengine.extraction import conditions as C
from goengine.extraction import metadata as M
from goengine.extraction import reconcile as R
from goengine.extraction import semantics as SEM
from goengine.extraction import structure as ST
from goengine.extraction.text import PageText

FIVE = "Salem, Erode, Karur, Theni and Madurai"
NAMES = ["Salem", "Erode", "Karur", "Theni", "Madurai"]


def doc(body, tail=""):
    text = ("ABSTRACT\nAnnouncement - Screening programme - Orders - Issued.\n-----------\n"
            "HEALTH AND FAMILY WELFARE (EAP.II/1) DEPARTMENT\nG.O.(Ms) No.99 Dated 01.11.2026\nRead:\n"
            "From the Mission Director, letter dated 01.10.2026.\n~~~~\nORDER:\n" + body)
    if tail:
        text += "\n(BY ORDER OF THE GOVERNOR)\nSECRETARY TO GOVERNMENT\nTo\n" + tail
    return [PageText(1, text)]


def jur(body, **kw):
    pages = doc(body, **kw)
    return SEM.extract_jurisdiction(pages, ST.build(pages))


def targeted(j, *types):
    return {tuple(c["districts"]) for c in j.conditions if c["condition_type"] in types}


PERMIT = f"The Government hereby accord permission to implement the programme in {FIVE} Districts"


# --- 4.4: condition scope ------------------------------------------------------------
def test_condition_on_one_of_five_districts_stays_on_that_district():
    j = jur(PERMIT + ", subject to the condition that no additional funds shall be sanctioned for Karur District and "
            "ratification of Government of India shall be obtained for including the Karur District.\n")
    assert [d.district for d in j.districts] == NAMES
    assert targeted(j, "funding", "approval") == {("Karur",)}
    ratify = next(c for c in j.conditions if c["condition_type"] == "approval")
    assert ratify["dependency"] == "Government of India ratification" and ratify["scope_type"] == "SPECIFIC_DISTRICT"


def test_condition_on_all_listed_districts_applies_to_all():
    j = jur(PERMIT + ", subject to the condition that no additional funds shall be sanctioned for all the five districts.\n")
    cond = next(c for c in j.conditions if c["condition_type"] == "funding")
    assert cond["scope_type"] == "ALL_LISTED_DISTRICTS" and cond["districts"] == NAMES


def test_condition_about_an_institution_is_not_a_district_condition():
    j = jur(PERMIT + ". The equipment shall be bought provided that no funds are released to the Public Works Department.\n")
    assert not targeted(j, "funding") - {()}
    assert any(c["applies_to_type"] == "institution" for c in j.conditions)


def test_address_district_and_cited_order_district_are_not_jurisdiction():
    j = jur("In G.O.(Ms) No.5, Health Department, dated 01.01.2020, orders were issued for Salem District.\n",
            tail="The District Collector, Erode District.\n")
    assert j.jurisdiction_type == SEM.UNKNOWN and not j.districts


def test_statewide_programme_with_a_district_exception():
    j = jur("The scheme shall be implemented in all districts, except Theni District where no additional funds are sanctioned.\n")
    assert j.jurisdiction_type == SEM.STATEWIDE and not j.districts
    assert ("Theni",) in targeted(j, "exclusion", "funding")


def test_phased_expansion_does_not_add_current_districts():
    j = jur(PERMIT + " in the first phase and to expand the programme in other districts in a phased manner based on the "
            "approval of Government of India.\n")
    assert [d.district for d in j.districts] == NAMES
    expansion = next(c for c in j.conditions if c["condition_type"] == "expansion")
    assert expansion["scope_type"] == "PROGRAMME" and expansion["districts"] == []


def test_condition_without_an_identifiable_target_stays_unknown():
    j = jur(PERMIT + ". This is subject to the prior concurrence of the Finance Department.\n")
    cond = next(c for c in j.conditions if c["condition_type"] == "approval")
    assert cond["scope_type"] in ("UNKNOWN", "SPECIFIC_INSTITUTION") and cond["districts"] == []


def test_conditions_keep_the_complete_sentence_and_page():
    long_tail = "and the utilisation certificate shall be furnished to the Government without any delay whatsoever in the prescribed form"
    j = jur(PERMIT + ", subject to the condition that no additional funds shall be sanctioned for Karur District " + long_tail + ".\n")
    cond = next(c for c in j.conditions if c["condition_type"] == "funding")
    assert cond["condition_text"].endswith("prescribed form.") and cond["page"] == 1


# --- 5: financial facts --------------------------------------------------------------------
NINE = ("The Government of India has approved a sum of Rs.869.50 lakh for the programme in four districts. "
        "As per G.O.(Ms).No.245, dated 10.08.2009, the Government have delegated financial powers to sanction upto "
        "Rs.20.00 lakh per institution. The proposed coverage is 1,24,215 women and the estimated expenditure at an "
        "indicative cost of Rs.700/- per test works out to Rs.8,69,50,500/-.\n")


def facts(body):
    pages = doc(body)
    return R.link(SEM.extract_financials(pages, ST.build(pages)))


def test_roles_relationships_and_the_small_difference_are_kept():
    ent = facts('"5 கோடியே 70 இலட்சம் ரூபாய் மதிப்பீட்டில் மேற்கொள்ளப்படும்."\n' + NINE)
    by = {e.amount_rupees: e for e in ent}
    assert by[86950000].role_type == SEM.APPROVED and by[86950000].is_operative
    assert by[86950500].role_type == SEM.ESTIMATED and not by[86950500].is_operative
    assert by[700].role_type == SEM.UNIT and by[700].details["unit_basis"] == "per test"
    assert by[2000000].role_type == SEM.DELEGATED and by[2000000].details["current_order"] is False
    assert by[2000000].details["cited_go"] == "245"
    assert by[57000000].details["contextual"] and not by[57000000].is_operative
    kinds = {r["type"] for r in by[86950500].details["relationships"]}
    assert {R.DERIVED, R.UNRESOLVED} <= kinds


def test_difference_is_reported_with_both_passages_and_not_reconciled():
    rows = [{"role_type": e.role_type, "amount_rupees": e.amount_rupees, "is_operative": e.is_operative, "source_page": e.page,
             "source_text": e.text, "details": e.details} for e in facts(NINE)]
    found = {f["code"]: f for f in R.findings(rows, [], {1: ""}, [])}
    diff = found["ESTIMATE_DIFFERS_FROM_ALLOCATION"]
    assert "500" in diff["message"] and len(diff["evidence"]) == 2
    assert {r["amount_rupees"] for r in rows} >= {86950000, 86950500}


def test_promoting_a_delegated_limit_is_blocked():
    rows = [{"role_type": SEM.DELEGATED, "amount_rupees": 2000000, "is_operative": True, "source_page": 1,
             "source_text": "x", "details": {}}]
    assert [f["severity"] for f in R.findings(rows, [], {1: ""}, []) if f["code"] == "NON_ALLOCATION_PROMOTED"] == ["block"]


def test_parts_that_add_up_and_matching_share():
    ent = facts("The work is at an outlay of Rs.325.43 lakhs, being Rs.280.79 lakh at a total cost and Rs.44.64 lakh at a total cost.\n")
    parts = [e for e in ent if e.amount_rupees in (28079000, 4464000)]
    assert all(any(r["type"] == R.COMPONENT for r in e.details["relationships"]) for e in parts)


def test_broken_table_amount_is_flagged_and_clean_ones_are_not():
    assert any(f["code"] == "TABLE_AMOUNT_UNCERTAIN" for f in R.findings([], [], {1: "cost Rs.213-12 lan"}, []))
    assert not R.findings([], [], {1: "cost Rs.213.12 lakh"}, [])


def test_different_stages_are_not_called_a_contradiction():
    statements = [{"stage": "external_approval", "districts": NAMES[:4], "page": 1, "text": "approved four"},
                  {"stage": "decision", "districts": NAMES, "page": 2, "text": "permitted five"}]
    found = R.findings([], [], {1: ""}, statements)
    assert [(f["code"], f["severity"]) for f in found] == [("DIFFERENT_SCOPE_BETWEEN_STAGES", "info")]
    assert "not a contradiction" in found[0]["message"]


# --- 8: routing ------------------------------------------------------------------------------------
def test_each_critical_ambiguity_is_named_and_never_green(conn, settings, fetcher, source_id):
    from goengine.pipeline import run_all

    run_all(conn, settings, fetcher, only_due=False)
    rid = int(conn.execute("SELECT id FROM go_records ORDER BY id LIMIT 1").fetchone()["id"])
    conn.execute("UPDATE go_jurisdiction SET conditions = ? WHERE record_id = ?",
                 ('[{"condition_type": "approval", "scope_type": "UNKNOWN", "applies_to_type": "unknown", "districts": [], '
                  '"condition_text": "subject to ratification", "page": 1}]', rid))
    a = assessment.assess_record(conn, rid)
    assert "CONDITION_SCOPE_UNRESOLVED" in {r["code"] for r in a["reasons"]}
    assert a["routing_outcome"] != "READY_FOR_APPROVAL"


def test_conditions_and_fact_details_are_persisted_and_no_state_changes(conn, settings, fetcher, source_id):
    from goengine.pipeline import run_all

    run_all(conn, settings, fetcher, only_due=False)
    rows = conn.execute("SELECT status, publication_status FROM go_records").fetchall()
    assert {(r["status"], r["publication_status"]) for r in rows} == {("pending", "unpublished")}
    details = conn.execute("SELECT details FROM go_financial_entries LIMIT 1").fetchone()
    assert details is None or "sentence" in details["details"]
