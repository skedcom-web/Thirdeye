"""BP02 regression tests for the BP01 failure modes.

Inputs are short synthetic texts that reproduce the *structure and OCR
artefacts* seen in the pilot scans. Expected outcomes are asserted only where
the source text itself establishes them; the BP01 CSV labels (unverified
drafts) are never used as expected values."""

from __future__ import annotations

from goengine import assessment
from goengine.extraction import metadata as M
from goengine.extraction import semantics as SEM
from goengine.extraction import structure as ST
from goengine.extraction.text import PageText

HEADER = (
    "ABSTRACT\nAnnouncement - Upgradation of Units - Administrative Sanction Accorded - Orders - Issued.\n"
    "-----------\nHEALTH AND FAMILY WELFARE (EAP.II/1) DEPARTMENT\n{num} Dated 04.11.2026\nRead:\n"
    "1. From the Mission Director, National Health Mission-Tamil Nadu, Ref.No.1/2026, dated 07.09.2026.\n~~~~\nORDER:\n"
)


def _doc(num="G.O.(Ms.).No.336", body="The Government permit the Mission Director to proceed.\n", page2="", tail=""):
    pages = [PageText(1, HEADER.format(num=num) + body)]
    if page2:
        pages.append(PageText(2, page2))
    if tail:
        pages.append(PageText(len(pages) + 1, tail))
    return pages


SIGNOFF = "(BY ORDER OF THE GOVERNOR)\nSECRETARY TO GOVERNMENT\nTo\nThe Project Director, Tamil Nadu Health Systems Project, Chennai - 600 006.\nCopy to:\nThe Finance Department, Chennai - 600 009.\n"


# --- GO number: glued prefix, cited GO, header failure ----------------------------------
def test_glued_underscore_prefix_header_is_matched():
    md = M.extract_metadata(_doc(num="_G.0.(Ms.).No.336 ."))
    assert md.fields["go_number"].normalized_value == "G.O.(Ms) No.336"


def test_cited_older_go_never_becomes_the_current_go_even_if_the_header_is_unreadable():
    pages = _doc(num="garbled header", page2="4. As per G.O. (Ms).No.245, Health and Family Welfare (EAP.II/2) Department, dated 10.08.2009, powers were delegated.\n")
    md = M.extract_metadata(pages)
    assert "go_number" not in md.fields  # suppressed rather than guessed
    assert any("245" in c.value for c in md.candidates if c.field_name == "go_number")  # kept as an alternative


def test_record_11_pattern_current_go_beats_cited_go():
    pages = _doc(num="_G.0.(Ms.).No.336", page2="As per G.O. (Ms).No.245, Health and Family Welfare Department, dated 10.08.2009, delegated powers.")
    md = M.extract_metadata(pages)
    assert md.fields["go_number"].normalized_value.endswith("No.336")
    refs = [r for r in md.references if r.ref_number == "245"]
    assert refs and refs[0].ref_date == "2009-08-10"


# --- department ---------------------------------------------------------------------------
def test_square_bracket_and_mangled_department_codes_match():
    for heading in ("HEALTH AND FAMILY WELFARE [IM 2-2] DEPARTMENT", "HEALTH AND FAMILY WELFARE [IM 2/2] DEPARTMENT",
                    "HEALTH AND FAMILY WELFARE டதா யா) DEPARTMENT", "HEALTH AND FAMILY WELFARE (கயா) DEPARTMENT"):
        text = f"ABSTRACT\nSomething - Orders - Issued.\n----------\n{heading}\nG.O.(Ms) No.5 Dated 01.01.2026\n"
        md = M.extract_metadata([PageText(1, text)])
        assert md.fields["department"].normalized_value == "Health and Family Welfare", heading
        assert heading.split(" DEPARTMENT")[0].split("WELFARE")[1].strip() in md.fields["department"].value  # raw code preserved


def test_department_mentioned_in_body_does_not_replace_the_heading():
    pages = _doc(body="The works through the Public Works Department (PWD) shall be done.\n")
    assert M.extract_metadata(pages).fields["department"].normalized_value == "Health and Family Welfare"


# --- subject ---------------------------------------------------------------------------------
def test_subject_stops_at_orders_issued_and_drops_noise_and_heading():
    text = ("ABSTRACT\nAnnouncement - Nurses Award - Orders Issued. Sm Se nee SA ne ee சைகை\n"
            "HEALTH AND FAMILY WELFARE (AD1) DEPARTMENT\nG.O.(Ms) No.424 Dated 16.11.2026\n")
    subject = M.extract_metadata([PageText(1, text)]).fields["subject"]
    assert subject.value == "Announcement - Nurses Award - Orders Issued."
    assert "Sm Se" in subject.source_text or "Orders Issued" in subject.source_text  # raw evidence kept


# --- scheme ------------------------------------------------------------------------------------
def test_letter_writer_project_and_generic_words_are_not_the_scheme():
    text = ("ABSTRACT\nChief Minister's Comprehensive Health Insurance Scheme - Amendment - Orders - Issued.\n---------\n"
            "HEALTH AND FAMILY WELFARE (EAPI/1) DEPARTMENT\nG.O. (Ms) No.425 Dated: 16.11.2026\nRead:\n"
            "1. From the Project Director, Tamil Nadu Health Systems Project, Letter Ref.No.1020, dated: 07.10.2026.\n~~~\nORDER:\n"
            "Based on the request of the Project Director, Tamil Nadu Health Systems Project, the amendment is as follows:\n")
    scheme = M.extract_metadata([PageText(1, text)]).fields["scheme_name"].normalized_value
    assert "Comprehensive Health Insurance Scheme" in scheme
    assert "Health Systems Project" not in scheme


# --- jurisdiction --------------------------------------------------------------------------------
def test_address_block_chennai_is_not_jurisdiction():
    j = SEM.extract_jurisdiction(*_j(_doc(page2="The scheme is for all citizens.\n" + SIGNOFF)))
    assert j.jurisdiction_type == SEM.UNKNOWN and not j.districts
    assert any(d.district == "Chennai" for d in j.suppressed)  # retained as suppressed evidence


def _j(pages):
    return pages, ST.build(pages)


def test_statewide_cue_and_unknown_and_single_and_multi():
    st = SEM.extract_jurisdiction(*_j(_doc(body="This applies to all 38 districts of Tamil Nadu.\n")))
    assert st.jurisdiction_type == SEM.STATEWIDE and not st.districts
    one = SEM.extract_jurisdiction(*_j(_doc(body="Works at Madurai District are sanctioned.\n")))
    assert one.jurisdiction_type == SEM.SINGLE and [d.district for d in one.districts] == ["Madurai"]
    many = SEM.extract_jurisdiction(*_j(_doc(body="Implemented in Dharmapuri, Villupuram, Tiruvannamalai, Perambalur and Ariyalur Distrcits.\n")))
    assert many.jurisdiction_type == SEM.MULTI
    assert [d.district for d in many.districts] == ["Dharmapuri", "Viluppuram", "Tiruvannamalai", "Perambalur", "Ariyalur"]


def test_institution_and_official_mentions_are_not_districts():
    body = "Equipment for Royapettah Government Hospital, Chennai and the District Collector, Salem District is informed.\n"
    j = SEM.extract_jurisdiction(*_j(_doc(body=body)))
    assert j.jurisdiction_type == SEM.UNKNOWN


def test_single_district_field_only_for_explicit_single_district():
    md = M.extract_metadata(_doc(page2=SIGNOFF))
    assert "district" not in md.fields  # no address-derived district any more
    md2 = M.extract_metadata(_doc(body="Works in Salem District are sanctioned.\n"))
    assert md2.fields["district"].normalized_value == "Salem"


# --- finance ------------------------------------------------------------------------------------------
def _fin(body, **kw):
    pages = _doc(body=body, **kw)
    return SEM.extract_financials(pages, ST.build(pages))


def test_salary_premium_fee_and_unit_rate_are_not_budget():
    ent = _fin("Staff nurses at a monthly remuneration of Rs.21,000/- per month. Premium of Rs.849/- per family. "
               "Registration fee of Rs.500/-. Testing at Rs.700/- per test.\n")
    roles = {e.amount_text: e.role for e in ent}
    assert roles["Rs.21,000/-"] == "salary" and roles["Rs.849/-"] == "premium"
    assert roles["Rs.500/-"] == "fee" and roles["Rs.700/-"] == "unit_rate"
    assert not any(e.is_operative for e in ent)
    md = M.extract_metadata(_doc(body="Staff nurses at a monthly remuneration of Rs.21,000/- per month.\n"))
    assert "budget" not in md.fields
    assert SEM.financial_outcome(md.financials) == "NOT_STATED"


def test_operative_state_share_and_central_share_and_reference_amount():
    body = ("In the letter, the Government of India have released a sum of Rs.265,00,00,000/- as Central Share of Grants-in-Aid. "
            "The Government have decided to sanction and release a sum of Rs.176,66,66,667/- as matching 40% State Share.\n")
    ent = _fin(body)
    by = {e.amount_text: e for e in ent}
    assert by["Rs.176,66,66,667/-"].role == "state_share" and by["Rs.176,66,66,667/-"].is_operative
    assert by["Rs.265,00,00,000/-"].role == "central_share" and not by["Rs.265,00,00,000/-"].is_operative
    ref = _fin("In the Government Order first read above, the State Government sanctioned Rs.153.99 crore.\n")
    assert ref[0].role == "reference" and not ref[0].is_operative


def test_explicit_total_is_operative_components_are_not_and_competing_amounts_stay_ambiguous():
    ent = _fin("The proposal is at an outlay of Rs.325.43 lakhs. Upgradation costs Rs.280.79 lakh and establishment Rs.44.64 lakh.\n")
    assert [e.amount_text for e in ent if e.is_operative] == ["Rs.325.43 lakhs"]
    amb = _fin("The proposal is Rs.100.00 lakh for equipment and Rs.40.00 lakh for civil works.\n")
    assert not any(e.is_operative for e in amb)
    assert SEM.financial_outcome(amb) == "AMBIGUOUS_REQUIRES_REVIEW"


def test_abstract_cost_statement_is_operative():
    text = ("ABSTRACT\nProcurement of ambulances at a cost of Rs.24,85,34,990/- under NHM funds - Sanctioned - Orders - Issued.\n"
            "---------\nHEALTH AND FAMILY WELFARE (EAP-I-2) DEPARTMENT\nG.O.(D) No.1232 Dated: 10.11.2026\nORDER:\n"
            "The vendor cost is Rs.57,80,00,000/- for the State.\n")
    md = M.extract_metadata([PageText(1, text)])
    assert md.fields["budget"].normalized_value == "248534990.00"


def test_no_amount_is_not_stated():
    assert SEM.financial_outcome(M.extract_metadata(_doc()).financials) == "NOT_STATED"


# --- references / amendments ----------------------------------------------------------------------------
def test_amendment_links_parent_go_and_is_a_first_class_type():
    text = ("ABSTRACT\nChief Minister's Scheme - Amendment - Orders - Issued.\n---------\n"
            "HEALTH AND FAMILY WELFARE (EAPI/1) DEPARTMENT\nG.O. (Ms) No.425 Dated: 16.11.2026\nRead:\n"
            "1. G.O. (Ms). No.255, Health and Family Welfare (EAPI/1) Department, dated: 10.09.2026.\n~~~\nORDER:\n"
            "In the Government order first read above, orders were issued.\n")
    md = M.extract_metadata([PageText(1, text)])
    amends = [r for r in md.references if r.relation_type == "amends"]
    assert amends and amends[0].ref_number == "255" and amends[0].ref_date == "2026-09-10"
    fields = {k: type("R", (), {"__getitem__": lambda s, i: getattr(s, i)})() for k in ()}  # noqa: F841
    dt, conf = assessment.classify_document_type(
        {"go_number": 1, "department": 1}, text, md.fields["subject"].value)
    assert dt == "AMENDMENT"


def test_corrigendum_and_non_go_classification():
    assert assessment.classify_document_type({"go_number": 1, "department": 1}, "ABSTRACT", "Corrigendum to G.O. - Orders - Issued.")[0] == "CORRIGENDUM"
    assert assessment.classify_document_type({}, "a poem about a land", None)[0] == "NON_GO"
    assert assessment.classify_document_type({"department": 1}, "ABSTRACT x", None)[0] == "UNKNOWN"


# --- structure --------------------------------------------------------------------------------------------------
def test_region_carry_across_pages_and_secretary_title_in_table_is_not_signature():
    pages = [
        PageText(1, "ABSTRACT\nx - Orders - Issued.\n-----\nHEALTH AND FAMILY WELFARE DEPARTMENT\nRead:\n1. G.O.(Ms) No.1 dated 01.01.2020.\nORDER:\nPara one.\n"),
        PageText(2, "1. Chief Secretary to Government  Chairperson\nSecretary to Government, Finance Department  Member\nMore operative text.\n"
                    "(BY ORDER OF THE GOVERNOR)\nSECRETARY TO GOVERNMENT\nTo\nThe Director, Chennai.\n"),
        PageText(3, "Annexure table row Rs.100 lakh\n"),
    ]
    s = ST.build(pages)
    assert s.region(1, pages[0].text.index("Read:")) == ST.REFERENCES
    assert s.region(2, pages[1].text.index("Secretary to Government, Finance")) == ST.OPERATIVE
    assert s.region(2, pages[1].text.index("The Director")) == ST.ADDRESS
    assert s.region(3, 5) == ST.ANNEXURE


def test_ocr_merge_preserves_original_digital_text(conn, settings, fetcher, source_id):
    from goengine.extraction import ocr as O
    from goengine.pipeline import run_all

    run_all(conn, settings, fetcher, only_due=False)
    ex = conn.execute("SELECT id FROM extractions ORDER BY id LIMIT 1").fetchone()["id"]
    conn.execute("UPDATE extraction_pages SET text = 'tiny', char_count = 4, source = 'digital' WHERE extraction_id = ? AND page_number = 1", (ex,))
    out = O.OcrOutput(engine="tesseract", engine_version="5.3.0", languages="eng+tam",
                      pages=[O.OcrPageResult(1, "a much longer recognised page text " * 5, 0.9)])
    O._merge_ocr_output(conn, ex, out, min_confidence=0.35, actor="test", source="local_agent")
    row = conn.execute("SELECT text, digital_text, source FROM extraction_pages WHERE extraction_id = ? AND page_number = 1", (ex,)).fetchone()
    assert row["source"] == "ocr" and row["digital_text"] == "tiny" and row["text"].startswith("a much longer")


def test_confidence_does_not_decide_assessment(conn, settings, fetcher, source_id):
    from goengine.pipeline import run_all

    run_all(conn, settings, fetcher, only_due=False)
    rid = int(conn.execute("SELECT id FROM go_records ORDER BY id LIMIT 1").fetchone()["id"])
    conn.execute("UPDATE go_fields SET confidence = 0.99 WHERE record_id = ?", (rid,))
    a1 = assessment.assess_record(conn, rid)
    conn.execute("UPDATE go_fields SET confidence = 0.05 WHERE record_id = ?", (rid,))
    a2 = assessment.assess_record(conn, rid)
    assert a1["recommendation"] == a2["recommendation"] and a1["reasons"] == a2["reasons"]
    assert "note" in a1["signals"] and "probability" in a1["signals"]["note"]
