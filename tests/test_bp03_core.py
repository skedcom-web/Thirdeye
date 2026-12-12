"""BP03 regression tests: money parsing and roles, scheme/programme,
jurisdiction, conditions, relationships, OCR heading repair, quality routing.

Inputs are short synthetic texts that reproduce the structure and OCR
artefacts seen in scanned orders; each fix has contrast cases."""

from __future__ import annotations

import pytest

from goengine import assessment
from goengine.extraction import metadata as M
from goengine.extraction import ocr as O
from goengine.extraction import patterns as P
from goengine.extraction import schemes
from goengine.extraction import semantics as SEM
from goengine.extraction import structure as ST
from goengine.extraction.text import PageText


def doc(body="", abstract="Announcement - Test - Orders - Issued.", page2=""):
    text = (f"ABSTRACT\n{abstract}\n-----------\nHEALTH AND FAMILY WELFARE (EAP.II/1) DEPARTMENT\n"
            f"G.O.(Ms) No.99 Dated 01.11.2026\nRead:\nFrom the Mission Director, letter dated 01.10.2026.\n~~~~\nORDER:\n{body}")
    pages = [PageText(1, text)]
    if page2:
        pages.append(PageText(2, page2))
    return pages


def money(body, **kw):
    pages = doc(body, **kw)
    return SEM.extract_financials(pages, ST.build(pages))


def jur(body, **kw):
    pages = doc(body, **kw)
    return SEM.extract_jurisdiction(pages, ST.build(pages))


# --- money recognition ------------------------------------------------------------------
@pytest.mark.parametrize("noise", ["Cuddalore HQRS 4 2 4", "SECTION OFFICERS 477", "for 10 to 20 years 2.5"])
def test_word_tails_are_not_rupee_amounts(noise):
    assert not list(P.MONEY_NUMERIC.finditer(noise))


@pytest.mark.parametrize("text,value", [
    ("Rs.21 .000/- per month", 21000), ("works out toRs.8,69,50,500/-", 86950500), ("ரூ.42.72 கோடி", 427200000),
    ("ரூ.99 இலட்சம்", 9900000), ("Rs.5.67. lakh", 567000), ("Rs. 1.60 crore", 16000000),
])
def test_amount_forms(text, value):
    m = P.MONEY_NUMERIC.search(text)
    unit = (m.group("unit") or "").lower()
    assert round(P.parse_amount(m.group("amount")) * P.UNIT_MULTIPLIERS.get(unit, 1), 2) == value


# --- financial roles -------------------------------------------------------------------------
def test_approved_estimated_unit_and_delegated_amounts_are_separate():
    body = ("The Government of India has approved a sum of Rs.869.50 lakh for the programme. As per G.O.(Ms).No.245, "
            "the Government have delegated powers to the Mission Director to sanction upto Rs.20.00 lakh per institution. "
            "The estimated expenditure at an indicative cost of Rs.700/- per test works out to Rs.8,69,50,500/-.")
    roles = {e.amount_rupees: (e.role_type, e.is_operative) for e in money(body)}
    assert roles[86950000] == (SEM.APPROVED, True)
    assert roles[2000000] == (SEM.DELEGATED, False)
    assert roles[700] == (SEM.UNIT, False)
    assert roles[86950500] == (SEM.ESTIMATED, False)


def test_posts_table_rows_are_salary_and_an_outlay_is_the_total():
    body = ("The units are established at an outlay of Rs.325.43 lakhs.\n"
            "Staff Nurse 28 @ 7 persons per unit Rs.21,000/-\nData Entry Operator 4 @ 1 person per unit Rs.17,500/-")
    roles = {e.amount_rupees: e.role_type for e in money(body)}
    assert roles[21000] == SEM.SALARY and roles[17500] == SEM.SALARY and roles[32543000] == SEM.SANCTIONED
    assert [e.amount_rupees for e in money(body) if e.is_operative] == [32543000]


def test_central_grant_is_released_money_and_does_not_block_the_state_share():
    body = ("The Government of India has allocated a sum of Rs.230.98 crore as Grants-in-Aid for the Scheme. "
            "The Government have decided to sanction and release a sum of Rs.176,66,66,667/- as matching 40% State Share.")
    ent = money(body)
    assert [e.amount_rupees for e in ent if e.is_operative] == [1766666667]
    assert {e.role_type for e in ent if e.amount_rupees == 2309800000} <= {SEM.RELEASED, SEM.APPROVED}


def test_part_period_approval_with_a_larger_estimate_is_left_ambiguous():
    body = ("The announcement is at ரூ.42.72 கோடி மதிப்பீட்டில். The Government of India has approved a sum of Rs.1,067.85 lakh "
            "as the total cost for three months.")
    ent = money(body)
    assert not any(e.is_operative for e in ent)
    assert SEM.financial_outcome(ent) == "AMBIGUOUS_REQUIRES_REVIEW"


def test_smaller_sanction_beside_a_larger_approval_is_not_chosen():
    body = ("The Government of India has approved a sum of Rs.103.95 lakh for the activity. "
            "The Government permit him to procure equipment at a total cost of Rs.84 lakh.")
    assert not any(e.is_operative for e in money(body))


# --- scheme and programme ----------------------------------------------------------------------
@pytest.mark.parametrize("abstract,parent,programme_has", [
    ("Announcement - National Health Mission-Tamil Nadu – Establishment of HPV-DNA Testing programme in five districts – Orders – Issued.",
     "National Health Mission", "HPV-DNA"),
    ("Announcement – National Health Mission-Tamil Nadu – Tamil Nadu Cancer Care Mission – Implementation of Nutrition Support Programme – Orders.",
     "Cancer Care Mission", "Nutrition Support"),
    ("Announcement – Indian Medicine – Schemes approved by Mission Directorate of National AYUSH Mission (NAM) – Establishment of School Health "
     "Programme through Siddha – Orders – Issued.", "National AYUSH Mission", "School Health Programme"),
    ("Chief Minister's Comprehensive Health Insurance Scheme – Administrative Sanction to continue the Scheme integrated with Ayushman Bharat "
     "Pradhan Mantri Jan Arogya Yojana – Amendment – Orders – Issued.", "Comprehensive Health Insurance Scheme", None),
])
def test_scheme_and_programme_from_the_abstract(abstract, parent, programme_has):
    r = schemes.read_abstract(abstract)
    assert parent in r.parent_scheme
    if programme_has:
        assert programme_has in r.programme


def test_an_abstract_without_a_scheme_reports_none():
    r = schemes.read_abstract("Announcement - Health Department - Nurses Excellence Award awarded annually - Orders Issued.")
    assert r.parent_scheme is None and "Award" in r.programme


def test_scheme_and_programme_are_stored_as_separate_fields():
    fields = M.extract_metadata(doc(abstract="Announcement – National Health Mission-Tamil Nadu – Establishment of Testing programme – Orders – Issued.")).fields
    assert fields["scheme_name"].normalized_value == "National Health Mission"
    assert "Testing programme" in fields["programme_name"].normalized_value


# --- jurisdiction --------------------------------------------------------------------------------------
def test_condition_on_one_district_is_captured_with_the_list():
    j = jur("The programme is permitted in Dharmapuri, Viluppuram and Ariyalur Districts, subject to the condition that "
            "no additional funds shall be sanctioned for Dharmapuri District and ratification is obtained.\n")
    assert j.jurisdiction_type == SEM.MULTI and len(j.districts) == 3
    assert j.conditions and "ratification" in j.conditions[0]["condition_text"]


def test_delegated_power_boilerplate_is_not_a_district_condition():
    j = jur("Units are set up in Salem and Erode Districts. Powers were delegated to sanction upto Rs.20.00 lakh subject to the approval "
            "of the Executive Committee.\n")
    assert j.conditions == []


def test_tamil_district_list_with_joiners_is_read():
    j = jur("“சேலம்‌, விழுப்புரம்‌ மற்றும்‌ தூத்துக்குடி ஆகிய அரசு மருத்துவமனைகளில் அமைக்கப்படும்.”\n")
    assert j.jurisdiction_type == SEM.MULTI
    assert [d.district for d in j.districts] == ["Salem", "Viluppuram", "Thoothukudi"]


def test_statewide_needs_an_applicability_statement():
    assert jur("The programme will be implemented in all schools across Tamil Nadu.\n").jurisdiction_type == SEM.STATEWIDE
    assert jur("At present 12 centres are functioning across the State.\n").jurisdiction_type == SEM.UNKNOWN
    assert jur("இத்திட்டம் தமிழ்நாடு முழுவதும் செயல்படுத்தப்படும்.\n").jurisdiction_type == SEM.STATEWIDE


# --- relationships -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("sentence,relation", [
    ("In supersession of G.O.(Ms) No.12, dated 01.01.2020, the following orders are issued.", "SUPERSEDES"),
    ("In implementation of G.O.(Ms) No.12, dated 01.01.2020, sanction is accorded.", "IMPLEMENTS"),
    ("As per G.O.(Ms) No.12, dated 01.01.2020, powers were delegated.", "REFERS_TO"),
])
def test_relationship_vocabulary(sentence, relation):
    refs = M.extract_metadata(doc(sentence + "\n")).references
    assert [r.relationship_type for r in refs if r.ref_number == "12"] == [relation]


def test_tamil_government_order_citation():
    refs = M.extract_metadata(doc("அரசாணை (நிலை) எண். 245 மூலம் அதிகாரம் வழங்கப்பட்டது.\n")).references
    assert any(r.ref_number == "245" for r in refs)


# --- OCR heading repair and text-layer check --------------------------------------------------------------------
def test_only_the_mangled_heading_line_is_replaced():
    bilingual = "தமிழ்நாடு\nHEALTH AND FAMILY WELFARE டதா யா) DEPARTMENT\nதமிழ் உரை"
    english = "????\nHEALTH AND FAMILY WELFARE (EAP.II/1) DEPARTMENT\n????"
    text, n = O.repair_heading_lines(bilingual, english)
    assert n == 1 and "(EAP.II/1)" in text and "தமிழ் உரை" in text and text.startswith("தமிழ்நாடு")


def test_clean_headings_are_left_alone():
    clean = "HEALTH AND FAMILY WELFARE (AD1) DEPARTMENT\n"
    assert O.repair_heading_lines(clean, "HEALTH AND FAMILY WELFARE (ADI) DEPARTMENT\n") == (clean, 0)


def test_broken_text_layer_is_detected():
    assert O._text_layer_unusable("" * 200)
    assert not O._text_layer_unusable("A normal born-digital paragraph of English text. " * 4)


# --- quality routing -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("recommendation,routing", [
    (assessment.READY, "READY_FOR_APPROVAL"), (assessment.REVIEW_REQUIRED, "NEEDS_REVIEW"),
    (assessment.BLOCKED_CONTRADICTION, "QUARANTINED"), (assessment.BLOCKED_NON_GO, "NOT_A_GO"),
    (assessment.EXTRACTION_FAILED, "QUARANTINED"),
])
def test_routing_is_a_recommendation_mapping(recommendation, routing):
    assert assessment.routing_outcome(recommendation) == routing


def test_conditional_inclusion_and_incomplete_district_field_are_flagged(conn, settings, fetcher, source_id):
    from goengine.pipeline import run_all

    run_all(conn, settings, fetcher, only_due=False)
    rid = int(conn.execute("SELECT id FROM go_records ORDER BY id LIMIT 1").fetchone()["id"])
    jid = conn.execute("SELECT id FROM go_jurisdiction WHERE record_id = ?", (rid,)).fetchone()["id"]
    conn.execute("UPDATE go_jurisdiction SET jurisdiction_type = 'MULTI_DISTRICT', conditions = ? WHERE id = ?",
                 ('[{"districts": ["Salem"], "condition_text": "subject to ratification", "page": 1}]', jid))
    conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id = ?", (jid,))
    for name in ("Salem", "Erode"):
        conn.execute("INSERT INTO go_jurisdiction_districts (jurisdiction_id, district, source_page, source_text, region) VALUES (?, ?, 1, 'x', 'operative')",
                     (jid, name))
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'district'", (rid,))
    conn.execute("INSERT INTO go_fields (record_id, field_name, value, normalized_value, source_page, source_text, confidence, method, created_at) "
                 "VALUES (?, 'district', 'Salem', 'Salem', 1, 'x', 0.9, 'test', 'now')", (rid,))
    codes = {r["code"] for r in assessment.assess_record(conn, rid)["reasons"]}
    assert {"CONDITIONAL_JURISDICTION", "DISTRICT_FIELD_INCOMPLETE"} <= codes
    assert conn.execute("SELECT publication_status FROM go_records WHERE id = ?", (rid,)).fetchone()[0] == "unpublished"
