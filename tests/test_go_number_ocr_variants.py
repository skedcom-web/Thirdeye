"""Phase 4.1 -- GO Number OCR Coverage Recovery Program, Phase 2.

Evidence-backed regex additions from a root-cause investigation of 1,552
production records missing a GO number. Every case here is a real sample
pulled from production page-1 text (see the investigation's pattern
catalog) -- this file intentionally does NOT broaden coverage beyond those
documented cases; see patterns.py's own comments for why each tolerance
exists.
"""

from __future__ import annotations

from goengine.extraction import patterns as P
from goengine.extraction.metadata import _persist_normalized_pages, extract_go_number
from goengine.extraction.text import PageText, load_pages


# ---------------------------------------------------------------------------
# GO_NUMBER_FULL -- the three real punctuation/spacing variants
# ---------------------------------------------------------------------------
def test_matches_space_before_period_after_g():
    m = P.GO_NUMBER_FULL.search("G .0.(Ms).No.86")
    assert m is not None
    assert m.group("series") == "Ms"
    assert m.group("number") == "86"


def test_matches_comma_after_series_instead_of_period():
    m = P.GO_NUMBER_FULL.search("G.O.Ms,No.204")
    assert m is not None
    assert m.group("series2") == "Ms"
    assert m.group("number") == "204"


def test_matches_colon_between_no_and_number():
    m = P.GO_NUMBER_FULL.search("G.O.(Ms).No: 21")
    assert m is not None
    assert m.group("series") == "Ms"
    assert m.group("number") == "21"


def test_still_matches_previously_documented_ocr_variants():
    """Regression: the widened pattern must not lose any of the cases
    patterns.py's own comments already document as fixed."""
    assert P.GO_NUMBER_FULL.search("G.O.(Ms) No.123") is not None
    assert P.GO_NUMBER_FULL.search("G.0.(D).No.300 Dated: 04.03.2026") is not None
    assert P.GO_NUMBER_FULL.search("G.0.{Ms.) No.55") is not None


# ---------------------------------------------------------------------------
# "4D" series -- found during OCR Recovery Wave 1 validation, confirmed
# against 26 distinct real production documents across 4 departments before
# being added (see patterns.py's comment for the full evidence trail).
# ---------------------------------------------------------------------------
def test_matches_4d_series():
    m = P.GO_NUMBER_FULL.search("G.O.(4D) No.66 Dated: 08.08.2025")
    assert m is not None
    assert m.group("series") == "4D"
    assert m.group("number") == "66"


def test_4d_series_normalizes_correctly_end_to_end():
    pages = [PageText(1, "Water Resources (S1) Department\nG.O.(4D) No.66 Dated: 08.08.2025")]
    candidates = extract_go_number(pages)
    best = max(candidates, key=lambda c: c.confidence)
    assert best.normalized_value == "G.O.(4D) No.66"


def test_4d_series_matches_ocr_spacing_variant():
    """Real production example: 'G.0.(4D) No. 42' -- O/0 confusion plus a
    space before the number, both already-tolerated variants, combined with
    the new series."""
    m = P.GO_NUMBER_FULL.search("G.0.(4D) No. 42 Dated: 17.04.2025")
    assert m is not None
    assert m.group("series") == "4D"
    assert m.group("number") == "42"


# ---------------------------------------------------------------------------
# "3D" series -- found during Phase 2/3 Category B evidence gathering,
# confirmed against 19 header-region matches across 10 distinct production
# documents in 4 departments before being added (see patterns.py's comment).
# ---------------------------------------------------------------------------
def test_matches_3d_series():
    m = P.GO_NUMBER_FULL.search("G.O.(3D) No.07 Dated: 24.07.2025")
    assert m is not None
    assert m.group("series") == "3D"
    assert m.group("number") == "07"


def test_3d_series_normalizes_correctly_end_to_end():
    pages = [PageText(1, "Health and Family Welfare (EAPI-1) Department\nG.0.(3D) No.16 Dated: 02.08.2024")]
    candidates = extract_go_number(pages)
    best = max(candidates, key=lambda c: c.confidence)
    assert best.normalized_value == "G.O.(3D) No.16"


def test_3d_series_does_not_collide_with_2d_or_4d():
    """Alternation order regression: 2D/3D/4D must each match their own
    literal text, never bleed into one another."""
    for series, text in (("2D", "G.O.(2D) No.45"), ("3D", "G.O.(3D) No.16"), ("4D", "G.O.(4D) No.66")):
        m = P.GO_NUMBER_FULL.search(text)
        assert m is not None
        assert m.group("series") == series


# ---------------------------------------------------------------------------
# Tamil numeral normalization -- found during Phase 3 Category B evidence
# gathering, confirmed against 9 real production header-region matches
# (e.g. "6௰. (Ms) No. 36" for "G.O. (Ms) No. 36") before implementing.
# ---------------------------------------------------------------------------
def test_normalize_tamil_numerals_maps_all_ten_digits():
    assert P.normalize_tamil_numerals("௦௧௨௩௪௫௬௭௮௯") == "0123456789"


def test_normalize_tamil_numerals_leaves_plain_text_unchanged():
    text = "G.O.(Ms) No.123 Dated: 15.03.2026"
    assert P.normalize_tamil_numerals(text) is text  # short-circuits, returns the same object


def test_normalize_tamil_numerals_preserves_length_and_position():
    """The whole reason a 1:1 character map was chosen: match offsets found
    against the normalized text must still point at the right place in the
    original for evidence purposes."""
    original = "No.௬௩ Dated"
    normalized = P.normalize_tamil_numerals(original)
    assert len(normalized) == len(original)
    assert normalized == "No.63 Dated"


def test_real_production_tamil_numeral_example_recovers_go_number():
    """Real evidence: GO-112-unknown.pdf's header reads
    '...Department ௦.0. (Ms) No.112 Dated:...' -- both letters of
    "G.O." already misread as zero (the existing GO_NUMBER_DOUBLE_MISREAD
    case), with the first zero itself further misread as its Tamil digit
    glyph. Normalizing that glyph before matching is what recovers it --
    without normalization this candidate list is empty."""
    pages = [PageText(1, "Highways and Minor Ports (HW1) Department\n௦.0. (Ms) No.112 Dated: 26.11.2021")]
    candidates = extract_go_number(pages)
    assert candidates, "expected the Tamil-numeral header to recover a go_number candidate"
    best = max(candidates, key=lambda c: c.confidence)
    assert best.normalized_value == "G.O.(Ms) No.112"


def test_tamil_numeral_match_preserves_original_text_as_evidence():
    """Critical rule: normalization may only change what the regex matches
    against, never what's stored as evidence -- the source_text/value shown
    to a reviewer must be the real OCR characters, Tamil digits included."""
    pages = [PageText(1, "Department\nG.O.(௩D) No.௬௦ Dated: 01.01.2025")]
    candidates = extract_go_number(pages)
    best = max(candidates, key=lambda c: c.confidence)
    # The normalized_value is the canonical Arabic-digit form...
    assert best.normalized_value == "G.O.(3D) No.60"
    # ...but the raw evidence must still show the real Tamil digit glyphs,
    # never a silently-rewritten Arabic-digit substitute.
    assert best.value == "G.O.(௩D) No.௬௦"
    assert "௩" in best.source_text or "௩" in best.value


# ---------------------------------------------------------------------------
# Phase 4 punctuation/OCR-artifact variants -- each confirmed with a
# full-corpus evidence count before adding (see patterns.py's comment).
# ---------------------------------------------------------------------------
def test_matches_comma_directly_after_go():
    m = P.GO_NUMBER_FULL.search("G.O, (Ms) No. 41 Dated: 24.03.2020")
    assert m is not None
    assert m.group("series") == "Ms"
    assert m.group("number") == "41"


def test_matches_doubled_opening_bracket():
    m = P.GO_NUMBER_FULL.search("G.O.{(Ms).No.34 Dated 20.02.2023")
    assert m is not None
    assert m.group("series") == "Ms"
    assert m.group("number") == "34"


def test_matches_go_number_glued_directly_onto_a_preceding_year():
    """Real evidence: 'Dated : 01.07.2025G.O.(Ms).No.12' -- no separator at
    all between the date and the G.O. line. \\bG can never fire here (a
    digit and a letter are both word characters, so there is no boundary
    between them); the lookbehind alternative is what recovers this."""
    m = P.GO_NUMBER_FULL.search("Dated : 01.07.2025G.O.(Ms).No.12")
    assert m is not None
    assert m.group("series") == "Ms"
    assert m.group("number") == "12"


def test_glued_to_date_requires_a_real_four_digit_year_immediately_before():
    """Must not fire on an arbitrary digit run before G -- only a genuine
    19xx/20xx year immediately adjacent to G qualifies."""
    assert P.GO_NUMBER_FULL.search("room 25G.O.(Ms) No.5") is None
    assert P.GO_NUMBER_FULL.search("item 12345G.O.(Ms) No.5") is None


def test_punctuation_variants_do_not_fire_on_plausible_decoys():
    decoys = [
        "Mr. G.O, Smith attended the meeting",
        "the report G.O, and others submitted was reviewed",
        "a bracket ((Ms) No.5) appears here by coincidence",
        "random text (( Ms )) not a go number",
        "the year 2025 was followed by Government Order activity",
        "meeting on 2025-01-01, Government Order followed",
    ]
    for text in decoys:
        assert P.GO_NUMBER_FULL.search(text) is None, text


def test_persist_normalized_pages_writes_audit_column_only_when_changed(conn, parsed_documents):
    """Phase 3 audit trail: extraction_pages.normalized_text is populated
    for a page containing a Tamil digit, left NULL for one that doesn't --
    and the original `text` column is never touched either way."""
    document_id = parsed_documents[0]
    extraction_id = conn.execute(
        "SELECT extraction_id FROM go_records WHERE document_id = ?", (document_id,)
    ).fetchone()["extraction_id"]
    original_text = conn.execute(
        "SELECT text FROM extraction_pages WHERE extraction_id = ? AND page_number = 1", (extraction_id,)
    ).fetchone()["text"]

    tamil_text = original_text + "\nG.O.(௩D) No.௬௦"
    conn.execute(
        "UPDATE extraction_pages SET text = ? WHERE extraction_id = ? AND page_number = 1",
        (tamil_text, extraction_id),
    )

    pages = load_pages(conn, extraction_id)
    _persist_normalized_pages(conn, extraction_id, pages)

    row = conn.execute(
        "SELECT text, normalized_text FROM extraction_pages WHERE extraction_id = ? AND page_number = 1",
        (extraction_id,),
    ).fetchone()
    assert row["text"] == tamil_text  # original untouched
    assert row["normalized_text"] == tamil_text.replace("௩", "3").replace("௬", "6").replace("௦", "0")

    other_pages = conn.execute(
        "SELECT normalized_text FROM extraction_pages WHERE extraction_id = ? AND page_number != 1", (extraction_id,)
    ).fetchall()
    for other in other_pages:
        assert other["normalized_text"] is None


# ---------------------------------------------------------------------------
# GO_NUMBER_DOUBLE_MISREAD -- both letters of "G.O." misread as digits
# ---------------------------------------------------------------------------
def test_matches_both_letters_misread_as_zero():
    m = P.GO_NUMBER_DOUBLE_MISREAD.search("0.0. (Ms.) No.45")
    assert m is not None
    assert m.group("series") == "Ms"
    assert m.group("number") == "45"


def test_matches_second_letter_misread_as_six():
    m = P.GO_NUMBER_DOUBLE_MISREAD.search("0.6. (Ms.) No.54")
    assert m is not None
    assert m.group("series") == "Ms"
    assert m.group("number") == "54"


def test_double_misread_requires_series_and_no_never_fires_on_a_decimal_number():
    """The whole reason this is a separate, stricter pattern instead of
    widening GO_NUMBER_FULL's leading character class: an ordinary decimal
    number is common in these documents and must never be misread as a GO
    number just because it starts with 0.0/0.6."""
    decoys = [
        "the total cost is Rs. 0.06 per unit",
        "Section 0.6 of the Act applies",
        "GST rate revised from 0.6% to 0.0%",
        "page 0.0 of the document index",
        "Table 0.6: summary of allocations",
    ]
    for text in decoys:
        assert P.GO_NUMBER_DOUBLE_MISREAD.search(text) is None, text
        assert P.GO_NUMBER_FULL.search(text) is None, text


# ---------------------------------------------------------------------------
# End-to-end: extract_go_number() picks these up as real field candidates
# ---------------------------------------------------------------------------
def test_extract_go_number_recovers_double_misread_on_page_one():
    pages = [PageText(1, "ABSTRACT Goods and Services Tax - Orders Issued.\n"
                          "COMMERCIAL TAXES AND REGISTRATION (B1) DEPARTMENT\n"
                          "0.0. (Ms.) No.45 Dated: 31.01.2025")]
    candidates = extract_go_number(pages)
    assert candidates, "expected at least one go_number candidate"
    best = max(candidates, key=lambda c: c.confidence)
    assert best.normalized_value == "G.O.(Ms) No.45"
    assert best.method.startswith("GO_NUMBER_DOUBLE_MISREAD")


def test_extract_go_number_prefers_full_match_over_double_misread_when_both_present():
    """If a page genuinely contains both a real G.O. header and an unrelated
    misread-shaped decoy, the real header (GO_NUMBER_FULL, higher base
    confidence) must win -- not the weaker double-misread guess."""
    pages = [PageText(1, "G.O.(Ms) No.999 Dated: 01.01.2025\nSection 0.0. (Ms.) No.1 refers.")]
    candidates = extract_go_number(pages)
    from goengine.extraction.metadata import select_best

    best = select_best(candidates)
    assert best.normalized_value == "G.O.(Ms) No.999"
