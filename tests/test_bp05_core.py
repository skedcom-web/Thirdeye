"""BP05: financial events, amendment delta, hierarchy, table reconstruction and
schedule arithmetic. All inputs are synthetic (they test behaviour, not
real-world accuracy)."""

from __future__ import annotations

import io

import pytest

from goengine import assessment
from goengine.extraction import finance as F
from goengine.extraction import metadata as M
from goengine.extraction import ocr as O
from goengine.extraction import tables as T
from goengine.extraction import understanding as U
from goengine.extraction.text import PageText


def doc(abstract, body, *, dept="HEALTH AND FAMILY WELFARE (EAP.II/1) DEPARTMENT", read="From the Mission Director, letter dated 01.10.2026.", pages=()):
    first = (f"ABSTRACT\n{abstract}\n-----------\n{dept}\nG.O.(Ms) No.99 Dated 01.11.2026\nRead:\n{read}\n~~~~\nORDER:\n{body}")
    return [PageText(1, first)] + [PageText(i + 2, t) for i, t in enumerate(pages)]


# --- financial events ------------------------------------------------------------------
SHARE_ORDER = doc(
    "National Health Mission-Tamil Nadu - Sanction and release of State Share for implementation of Road Safety Training, "
    "a Centrally Sponsored Plan Scheme during the year 2030-2031 - Orders - Issued.",
    "In the letter first read above, the Mission Director has stated that the Government of India has released a sum of "
    "Rs.120.00 crore as first tranche of Grants-in-Aid for the financial year 2030-2031. In the Government Order second read "
    "above, the State Government have sanctioned and released the matching State Share of Rs.80.00 crore. In the letter third "
    "read above, the Government of India have released a sum of Rs.150,00,00,000/- towards second tranche of Grants-in-Aid for "
    "liquidation of arrears for the year 2028-2029.\n"
    "2. The Mission Director has requested to sanction and release the matching State Share of Rs.100,00,00,000/- against the "
    "Central Share of Rs.150,00,00,000/- towards second tranche of arrears for the year 2028-2029.\n"
    "3. The Government, after careful examination, have decided to sanction and release a sum of Rs.100,00,00,000/- (Rupees one "
    "hundred crore only) as matching 40% State Share against the Central Share of Rs.150,00,00,000/- released by the Government "
    "of India as second tranche for liquidation of arrears for the year 2028-2029 during the year 2030-2031 and order accordingly.\n"
    "4. Necessary additional funds of Rs.90,00,00,000/- will be provided in RE/FMA 2030-2031.\n")


def facts(pages):
    return M.extract_metadata(pages).financials


def of(entries, rupees):
    return [e for e in entries if e.amount_rupees == rupees]


def test_same_figure_keeps_one_entry_per_passage_and_its_own_stage():
    got = of(facts(SHARE_ORDER), 1_000_000_000)
    assert [e.details["event"] for e in got] == [F.REQUESTED, F.SANCTIONED_RELEASED]
    assert [e.details["stage"] for e in got] == [F.DEPARTMENT, F.OPERATIVE_DECISION]
    assert [e.is_operative for e in got] == [False, True]


def test_share_tranche_and_years_are_read_from_the_passage():
    operative = next(e for e in facts(SHARE_ORDER) if e.is_operative)
    d = operative.details
    assert (d["share"], d["share_percent"], d["tranche"], d["arrears_year"], d["financial_year"]) == ("state", 40, 2, "2028-29", "2030-31")


def test_earlier_tranche_and_earlier_order_are_not_this_orders_money():
    entries = facts(SHARE_ORDER)
    for e in of(entries, 1_200_000_000) + of(entries, 800_000_000):
        assert e.details["current_order"] is False and not e.is_operative


def test_additional_provision_does_not_replace_the_sanction():
    entries = facts(SHARE_ORDER)
    extra = of(entries, 900_000_000)[0]
    operative = next(e for e in entries if e.is_operative)
    assert extra.details["event"] == F.ADDITIONAL and not extra.is_operative
    assert [(r["type"], r["other"]) for r in extra.details["relationships"]] == [("ADDITIONAL_PROVISION_FOR", operative.details["fact_id"])]


def test_state_share_links_to_the_central_share_it_matches():
    entries = facts(SHARE_ORDER)
    operative = next(e for e in entries if e.is_operative)
    link = next(r for r in operative.details["relationships"] if r["type"] == "MATCHING_SHARE_OF")
    matched = next(e for e in entries if e.details["fact_id"] == link["other"])
    assert matched.amount_rupees == 1_500_000_000 and matched.details["share"] == "central"


# --- amendments ------------------------------------------------------------------------
AMENDING = doc(
    "Road Safety Scheme - Constitution of State Committee - Amendment - Orders - Issued.",
    "In the Government Order first read above, orders were issued constituting the State Empowered Committee for Road Safety.\n"
    "2. The amendment for the Government Order first read above by including the Managing Director, Transport Corporation as one of "
    "the Member of the State Empowered Committee is as follows:-\nAmendment\nIn the Government Order first read above, against the "
    "table 2, the entries shall be substituted as follows:-\n",
    read="1. G.O.(Ms).No.12, Transport Department, dated 01.02.2025.")


def test_amendment_separates_the_change_from_the_parent_context():
    u = M.extract_metadata(AMENDING).understanding
    change = u["amendment"]
    assert change["parent"]["number"] == "12" and change["relation"] == "amends"
    assert [(a["action"], a["target"]) for a in change["actions"]] == [("substitute", "table 2")]
    assert change["actions"][0]["previous_value"] is None and "earlier order" in change["actions"][0]["previous_value_status"]
    assert change["stated_change"]["summary"].startswith("Include the Managing Director, Transport Corporation as Member")
    assert u["operative_action"]["actions"] == ["include"]


def test_a_cited_order_under_read_is_not_an_amendment():
    pages = doc("Road Safety Scheme - Sanction - Orders - Issued.",
                "In the Government Order first read above, orders have been issued for the scheme.\n"
                "2. The Government, after careful examination, have decided to sanction a sum of Rs.5,00,000/- and order accordingly.\n",
                read="1. G.O.(Ms).No.12, Transport Department, dated 01.02.2025.")
    result = M.extract_metadata(pages)
    assert result.understanding["amendment"] is None
    assert [r.relation_type for r in result.references] == ["refers_to"]
    assert result.understanding["reference_uses"][0]["use"] == "cited as an earlier action"


def test_wording_stated_in_the_order_is_kept_as_previous_and_new():
    pages = doc("Road Safety Scheme - Amendment - Orders - Issued.",
                "In the Government Order first read above, for the words \"five blocks\", the words \"seven blocks\" shall be substituted.\n",
                read="1. G.O.(Ms).No.12, Transport Department, dated 01.02.2025.")
    action = M.extract_metadata(pages).understanding["amendment"]["actions"][0]
    assert (action["previous_value"], action["new_value"]) == ("five blocks", "seven blocks")


# --- department, scheme and programme ----------------------------------------------------
def test_garbled_section_code_is_held_apart_from_the_department():
    result = M.extract_metadata(doc("Road Safety - Orders - Issued.", "Text.\n", dept="HEALTH AND FAMILY WELFARE (கயா) DEPARTMENT"))
    assert result.fields["department"].normalized_value == "Health and Family Welfare"
    assert "(கயா)" in result.fields["department"].value  # printed heading preserved
    held = result.understanding["department"]
    assert (held["name"], held["section_code"], held["section_code_status"]) == ("HEALTH AND FAMILY WELFARE DEPARTMENT", "கயா", "garbled")


def test_programme_is_the_activity_not_the_whole_abstract_segment():
    pages = doc("National Health Mission - Establishment of Road Safety Programme in five districts through mobile units - Orders - Issued.", "Text.\n")
    assert M.extract_metadata(pages).fields["programme_name"].value == "Road Safety Programme"


def test_an_action_on_the_scheme_itself_is_not_a_programme():
    pages = doc("Road Safety Insurance Scheme - Administrative sanction to continue to implement the Road Safety Insurance Scheme "
                "for a period of five years - Orders - Issued.", "Text.\n")
    assert "programme_name" not in M.extract_metadata(pages).fields


def test_integrated_schemes_keep_both_names_and_the_relationship():
    pages = doc("Road Safety Insurance Scheme - Orders - Issued.",
                "The Government have decided to continue the Road Safety Insurance Scheme integrated with National Accident Yojana.\n")
    relations = M.extract_metadata(pages).understanding["relationships"]
    assert ("Road Safety Insurance Scheme", "integrated with", "National Accident Yojana") in {
        (r["subject"], r["predicate"], r["object"]) for r in relations}


# --- tables ----------------------------------------------------------------------------
def drawn_table(texts, *, merged_last=False):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", (2480, 1400), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=44)
    xs, top, height = [200, 500, 1500, 2200], 200, 120
    for i in range(len(texts) + 1):
        draw.line([(xs[0], top + i * height), (xs[-1], top + i * height)], fill=0, width=4)
    for i, row in enumerate(texts):
        y0, y1 = top + i * height, top + (i + 1) * height
        merged = merged_last and i == len(texts) - 1
        for j, x in enumerate(xs):
            if not (merged and j == 1):
                draw.line([(x, y0), (x, y1)], fill=0, width=4)
        for j, value in enumerate(row):
            draw.text((xs[j] + 30, y0 + 35), value, fill=0, font=font)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


needs_ocr = pytest.mark.skipif(not O.is_available(), reason="Tesseract not installed")


@needs_ocr
def test_ruled_table_keeps_rows_columns_and_merged_cells():
    png = drawn_table([["1.", "Chief Secretary", "Chairperson"], ["2.", "Finance Secretary", "Member"],
                       ["3.", "Health Secretary", "Member"], ["Total", "", "3,00,000/-"]], merged_last=True)
    table = T.read_page(png, 1)[0]
    assert (table["n_rows"], table["n_cols"]) == (4, 3)
    grid = {(c["row"], c["col"]): c for c in table["cells"]}
    assert "Finance" in grid[(1, 1)]["text"] and grid[(1, 2)]["text"] == "Member"
    assert grid[(3, 0)]["colspan"] == 2
    members = U.committees([table])[0]["members"]
    assert [m["role"] for m in members] == ["Chairperson", "Member", "Member"]


@needs_ocr
def test_a_page_without_ruled_lines_reports_no_table():
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", (2480, 1400), 255)
    ImageDraw.Draw(image).text((200, 200), "A plain paragraph of an order.", fill=0, font=ImageFont.load_default(size=44))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    assert T.read_page(buffer.getvalue(), 1) == []


def cells(rows, *, uncertain=()):
    return {"page": 2, "index": 0, "n_rows": len(rows), "n_cols": len(rows[0]), "continues_page": None,
            "cells": [{"row": i, "col": j, "rowspan": 1, "colspan": 1, "text": v, "confidence": 0.9, "uncertain": (i, j) in uncertain}
                      for i, row in enumerate(rows) for j, v in enumerate(row)]}


def test_schedule_totals_are_checked_and_never_corrected():
    table = cells([["Component", "Amount in rupees"], ["Vehicles", "1,00,000/-"], ["Fuel", "8,000/-"], ["Total", "1,68,000/-"]],
                  uncertain={(2, 1)})
    check = F.read_schedule(table)["checks"][0]
    assert (check["stated"], check["computed"], check["ok"], check["uncertain_rows"]) == (168000, 108000, False, 1)


def test_share_columns_are_checked_row_by_row():
    table = cells([["Component", "Released by Government of India", "State Share"], ["A", "60,000/-", "40,000/-"],
                   ["B", "30,000/-", "25,000/-"], ["Total", "90,000/-", "65,000/-"]])
    result = F.read_schedule(table)
    assert [c["ok"] for c in result["share_checks"]] == [True, False, False]
    assert all(c["ok"] for c in result["checks"])


def test_head_counts_are_not_money():
    table = cells([["Institution", "Deliveries", "Staff"], ["A", "1,200", "8"], ["B", "2,400", "9"], ["Total", "3,600", "17"]])
    assert F.read_schedule(table) is None


def test_a_table_carried_to_the_next_page_is_summed_as_one():
    first = cells([["Post", "Amount"], ["Nurse", "4,000/-"]])
    second = {**cells([["Cook", "1,000/-"], ["Total", "5,000/-"]]), "page": 3, "continues_page": 2}
    joined = F.join_continued([first, second])
    assert len(joined) == 1 and F.read_schedule(joined[0])["checks"][0]["ok"]


# --- stored, assessed and shown ------------------------------------------------------------
def _store(conn, source_id, pages, tables=()):
    now = "2026-01-01T00:00:00+00:00"
    disc = conn.execute("INSERT INTO discovered_documents (source_id, url, discovered_at, last_seen_at) VALUES (?, ?, ?, ?)",
                        (source_id, "https://www.tn.gov.in/bp05.pdf", now, now)).lastrowid
    did = conn.execute("INSERT INTO documents (discovered_id, source_id, source_url, file_name, stored_path, sha256, byte_size, downloaded_at)"
                       " VALUES (?, ?, 'https://www.tn.gov.in/bp05.pdf', 'GO-99.pdf', 'x/y.pdf', ?, 1, ?)",
                       (disc, source_id, "c" * 64, now)).lastrowid
    ex = conn.execute("INSERT INTO extractions (document_id, backend, page_count, char_count, confidence, extracted_at)"
                      " VALUES (?, 'test', ?, 2000, 0.9, ?)", (did, len(pages), now)).lastrowid
    for p in pages:
        conn.execute("INSERT INTO extraction_pages (extraction_id, page_number, text, char_count) VALUES (?, ?, ?, ?)",
                     (ex, p.page_number, p.text, len(p.text)))
    T.store(conn, int(ex), list(tables))
    return M.extract_and_store(conn, int(ex))


def test_failed_schedule_total_routes_to_review_and_is_shown(conn, source_id, settings):
    from fastapi.testclient import TestClient

    from goengine.workbench.app import create_app
    from tests.conftest import login_as

    table = {**cells([["Head of Account", "Amount in rupees"], ["Vehicles", "1,00,000/-"], ["Total", "2,00,000/-"]]),
             "page": 1, "n_rows": 3}
    record_id = _store(conn, source_id, SHARE_ORDER, [table])
    codes = {r["code"] for r in assessment.current(conn, record_id)["reasons"]}
    assert "SCHEDULE_TOTAL_MISMATCH" in codes
    client = TestClient(create_app(settings))
    login_as(client, conn)
    page = client.get(f"/records/{record_id}").text
    assert "What this order does" in page and "Tables read from the page image" in page and "state share" in page
    assert conn.execute("SELECT status, publication_status FROM go_records WHERE id = ?", (record_id,)).fetchone()["status"] == "pending"


# --- corrections after the first visual review --------------------------------------------
@needs_ocr
def test_short_serials_and_grouped_figures_are_read_from_ruled_cells():
    png = drawn_table([["1.", "Chief Secretary", "1,00,000/-"], ["2.", "Finance Secretary", "68,83,000/-"],
                       ["11.", "Health Secretary", "35,35,00,667/-"], ["12.", "Labour Secretary", "2,43,333/-"]])
    grid = {(c["row"], c["col"]): c["text"] for c in T.read_page(png, 1)[0]["cells"]}
    assert [grid[(i, 0)] for i in range(4)] == ["1.", "2.", "11.", "12."]
    assert [grid[(i, 2)] for i in range(4)] == ["1,00,000/-", "68,83,000/-", "35,35,00,667/-", "2,43,333/-"]


def test_readings_that_disagree_are_flagged_and_never_settled_by_arithmetic(monkeypatch):
    from PIL import Image

    answers = iter([("68,83,000/-", 0.9), ("8,83,000/-", 0.8), ("58,83,000/-", 0.7)])
    monkeypatch.setattr(T, "_tesseract", lambda *a: next(answers))
    blank = Image.new("L", (200, 60), 255)
    found = T._figure(blank, blank, "§8,83,000/-", 0.3)
    assert found["agreement"] and found.get("alternative")
    assert found["text"] in ("8,83,000/-", "§8,83,000/-")  # the reading most preparations share, not the one that would add up


def test_an_unreadable_serial_stays_uncertain_beside_a_sure_name():
    table = cells([["1.", "Chief Secretary", "Chairperson"], ["Zz", "Finance Secretary", "Member"], ["3.", "Health Secretary", "Member"]],
                  uncertain={(1, 0)})
    member = U.committees([table])[0]["members"][1]
    assert (member["serial"], member["serial_status"], member["serial_reading"], member["uncertain"]) == (None, "uncertain", "Zz", False)
    assert member["cells"][0] == {"page": 2, "table": 0, "row": 1, "col": 0}


HEADS = {**cells([["Sl", "Head of Account", "Amount in rupees"], ["1.", "Head one general", "60,00,00,000/-"],
                  ["2.", "Head two component", "30,00,00,000/-"], ["3.", "Head three tribal", "10,00,00,000/-"],
                  ["", "Total", "100,00,00,000/-"]]), "page": 1}


def test_every_accounting_head_is_an_entry_that_adds_to_the_sanction():
    result = M.extract_metadata(SHARE_ORDER, [HEADS])
    heads = [e for e in result.financials if e.details.get("accounting")]
    operative = next(e for e in result.financials if e.is_operative)
    assert [e.amount_rupees for e in heads] == [600_000_000, 300_000_000, 100_000_000]
    assert sum(e.amount_rupees for e in heads) == operative.amount_rupees and not any(e.is_operative for e in heads)
    for e in heads:
        assert [(r["type"], r["other"]) for r in e.details["relationships"]] == [("COMPONENT_OF_TOTAL", operative.details["fact_id"])]
        assert e.details["table_cell"]["col"] == 2 and e.details["table_cell"]["page"] == 1


def test_a_repeated_central_figure_points_to_its_release_without_copying_it():
    entries = facts(doc(
        "Road Safety - Sanction and release of State Share - Orders - Issued.",
        "In the letter first read above, the Government of India have released a sum of Rs.150,00,00,000/- towards second tranche.\n"
        "2. The Mission Director has stated that the matching 40% State Share against the 60% Central Share of Rs.150,00,00,000/- "
        "works out to Rs.100,00,00,000/-.\n",
        read="1. From the Government of India, letter No.G.1, dated 02.02.2030."))
    release, base = of(entries, 1_500_000_000)
    assert release.details["cited_instrument_text"].startswith("From the Government of India, letter No.G.1")
    assert base.details.get("tranche") is None and base.details["tranche_from"] == {"fact": release.details["fact_id"], "tranche": 2}
    assert base.details["source_from"]["fact"] == release.details["fact_id"]
    assert base.page == release.page and base.details["sentence"] != release.details["sentence"]


def test_arrears_year_is_not_stored_as_the_period():
    for e in facts(SHARE_ORDER):
        if e.details.get("arrears_year"):
            assert not (e.period or "").startswith(e.details["arrears_year"][:4])


def test_districts_of_an_earlier_approval_and_of_the_decision_are_shown_apart():
    pages = doc("Road Safety - Programme in three districts - Permission Accorded - Orders - Issued.",
                "The Government of India has approved the programme in Salem and Erode Districts.\n"
                "2. The Government, after careful examination, have accorded permission to implement the programme in Salem, Erode "
                "and Karur Districts, subject to the condition that no additional funds shall be sanctioned for Karur District and "
                "ratification of Government of India shall be obtained for including the Karur District.\n")
    stages = {d["district"]: d for d in M.extract_metadata(pages).understanding["district_stages"]}
    assert [k for k, d in stages.items() if d["in_earlier_approval"]] == ["Salem", "Erode"]
    assert stages["Karur"]["status"] == "added by this decision, with conditions"
    assert [c["type"] for c in stages["Karur"]["conditions"]] == ["funding", "approval"]


def test_two_committees_in_one_phrase_are_two_entities():
    pages = doc("Road Safety Scheme - Constitution of State Empowered Committee and Tender Scrutiny Committee - Orders - Issued.", "Text.\n")
    names = [e["name"] for e in M.extract_metadata(pages).understanding["entities"]]
    assert "State Empowered Committee" in names and "Tender Scrutiny Committee" in names


def test_cell_image_is_cut_from_the_stored_page():
    import pymupdf
    from PIL import Image

    pdf = pymupdf.open()
    pdf.new_page().insert_text((100, 100), "68,83,000/-")
    png = T.cell_image(pdf.tobytes(), {"page": 1, "deskew_degrees": 0.0}, {"bbox": [90, 80, 200, 110]})
    width, height = Image.open(io.BytesIO(png)).size
    assert 450 < width < 500 and 130 < height < 160


def test_page_links_reload_the_viewer_and_table_cells_need_a_login(conn, source_id, settings):
    from fastapi.testclient import TestClient

    from goengine.workbench.app import create_app
    from tests.conftest import login_as

    record_id = _store(conn, source_id, SHARE_ORDER, [{**HEADS, "n_rows": 5}])
    anonymous = TestClient(create_app(settings), follow_redirects=False)
    assert anonymous.get(f"/records/{record_id}/tables/1/0/cells/1/2.png").status_code in (303, 401, 403)
    client = TestClient(create_app(settings))
    login_as(client, conn)
    page = client.get(f"/records/{record_id}").text
    assert "/pdf?at=1#page=1" in page and "Accounting heads of the sanction" in page
    assert client.get(f"/records/{record_id}/tables/9/0/cells/0/0.png").status_code == 404
