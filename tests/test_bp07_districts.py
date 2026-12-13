"""BP07: every public page agrees on which orders belong to a district."""

from __future__ import annotations

import re

import pytest
from conftest import approve_and_publish
from fastapi.testclient import TestClient

from goengine import district_rules, intelligence, public, record_publication
from goengine.db import utcnow
from goengine.extraction.patterns import TN_DISTRICTS
from goengine.workbench.app import create_app

SEVEN = ["Kallakurichi", "Mayiladuthurai", "Nagapattinam", "Namakkal", "Tirunelveli", "Tiruvannamalai", "Tiruvarur"]


def _ids(conn):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]


def _set_jurisdiction(conn, record_id, kind, districts=()):
    conn.execute("UPDATE go_fields SET superseded_by = id WHERE record_id = ? AND field_name = 'district'", (record_id,))
    conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id IN (SELECT id FROM go_jurisdiction WHERE record_id = ?)", (record_id,))
    conn.execute("DELETE FROM go_jurisdiction WHERE record_id = ?", (record_id,))
    cur = conn.execute("INSERT INTO go_jurisdiction (record_id, jurisdiction_type, confidence, method, created_at) VALUES (?, ?, 0.9, 'test', ?)",
                       (record_id, kind, utcnow()))
    for name in districts:
        conn.execute("INSERT INTO go_jurisdiction_districts (jurisdiction_id, district, source_page, source_text, region) VALUES (?, ?, 1, 'test', 'operative')",
                     (cur.lastrowid, name))


def _set_field(conn, record_id, value):
    conn.execute("UPDATE go_fields SET superseded_by = id WHERE record_id = ? AND field_name = 'district'", (record_id,))
    conn.execute("INSERT INTO go_fields (record_id, field_name, value, normalized_value, source_page, source_text, confidence, method, origin, created_at)"
                 " VALUES (?, 'district', ?, ?, 1, 'test', 1.0, 'test', 'corrected', ?)", (record_id, value, value, utcnow()))


def _budget(conn, record_id):
    return float(conn.execute("SELECT normalized_value FROM go_fields WHERE record_id = ? AND field_name = 'budget' AND superseded_by IS NULL",
                              (record_id,)).fetchone()["normalized_value"])


@pytest.fixture
def three(conn, parsed_documents):
    ids = _ids(conn)
    for record_id in ids:
        approve_and_publish(conn, record_id)
    return ids


@pytest.fixture
def client(three, settings):
    return TestClient(create_app(settings))


def _counts(client, conn, district):
    orders = int(re.search(r"(\d+) verified Government Order", client.get("/orders", params={"district": district}).text).group(1))
    timeline = int(re.search(r"(\d+) verified Government Order", client.get("/timeline", params={"district": district}).text).group(1))
    summary = intelligence.area_summary(conn, district)
    ranked = {r["district"]: r["project_count"] for r in intelligence.district_ranking(conn)}
    return orders, timeline, (summary or {}).get("government_initiatives", 0), len(intelligence.timeline_feed(conn, district)), ranked.get(district, 0)


def test_all_38_districts_agree_on_every_page(client, conn, three):
    _set_jurisdiction(conn, three[0], "MULTI_DISTRICT", SEVEN)
    _set_jurisdiction(conn, three[1], "SINGLE_DISTRICT", ["Salem"])
    _set_jurisdiction(conn, three[2], "STATEWIDE")
    assert len(TN_DISTRICTS) == 38
    for district in TN_DISTRICTS:
        expected = 1 if district in SEVEN or district == "Salem" else 0
        assert _counts(client, conn, district) == (expected,) * 5, district
    assert public.filter_options(conn)["districts"] == sorted([*SEVEN, "Salem"])


@pytest.mark.parametrize("stored,other,name", [
    ("Kancheepuram", "Kanchipuram", "Kancheepuram"), ("Kanchipuram", "Kancheepuram", "Kancheepuram"),
    ("Kanniyakumari", "Kanyakumari", "Kanniyakumari"), ("Kanyakumari", "kanniyakumari", "Kanniyakumari"),
])
def test_both_spellings_are_one_district(client, conn, three, stored, other, name):
    _set_jurisdiction(conn, three[0], "SINGLE_DISTRICT", [stored])
    _set_field(conn, three[0], other)
    for spelling in (stored, other):
        assert public.search_count(conn, district=spelling) == 1
        page = client.get("/my-area", params={"district": spelling}).text
        assert f"What's happening in {name}" in page or f"What&#39;s happening in {name}" in page
    assert public.filter_options(conn)["districts"].count(name) == 1
    assert [r["project_count"] for r in intelligence.district_ranking(conn) if r["district"] == name] == [1]
    assert intelligence.area_summary(conn, stored)["shared_orders"] == 0  # two spellings are not two districts


@pytest.mark.parametrize("word", ["NOT_APPLICABLE", "NOT_STATED", "AMBIGUOUS_REQUIRES_REVIEW"])
def test_a_status_word_is_never_a_district(client, conn, three, word):
    _set_jurisdiction(conn, three[0], "UNKNOWN")
    _set_field(conn, three[0], word)
    assert word not in public.filter_options(conn)["districts"]
    assert word not in [r["district"] for r in intelligence.district_ranking(conn)]
    assert public.get(conn, three[0]).districts == []
    for path in ("/orders", "/districts", "/my-area", f"/orders/{three[0]}"):
        assert word not in client.get(path).text


def test_a_shared_amount_is_shown_but_in_no_district_total(client, conn, three):
    _set_jurisdiction(conn, three[0], "MULTI_DISTRICT", ["Salem", "Erode"])
    _set_jurisdiction(conn, three[1], "SINGLE_DISTRICT", ["Salem"])
    _set_jurisdiction(conn, three[2], "UNKNOWN")
    salem, erode = intelligence.area_summary(conn, "Salem"), intelligence.area_summary(conn, "Erode")
    assert salem["total_funds"] == pytest.approx(_budget(conn, three[1]))
    assert (salem["shared_orders"], salem["shared_funds"]) == (1, pytest.approx(_budget(conn, three[0])))
    assert (erode["total_funds"], erode["government_initiatives"], erode["shared_orders"]) == (0, 1, 1)
    assert intelligence.financial_breakdown(conn, "Erode") is None
    assert sum(d["total"] for d in intelligence.financial_breakdown(conn, "Salem")["by_department"]) == pytest.approx(_budget(conn, three[1]))
    ranked = {r["district"]: r for r in intelligence.district_ranking(conn)}
    assert (ranked["Erode"]["total_funds"], ranked["Erode"]["shared_orders"]) == (0, 1)
    assert ranked["Salem"]["total_funds"] == pytest.approx(_budget(conn, three[1]))
    page = client.get("/my-area", params={"district": "Erode"}).text
    assert "not divided" in page and "No amounts are stated for this district alone." in page
    # Statewide totals still count every order once.
    assert intelligence.area_summary(conn)["total_funds"] == pytest.approx(sum(_budget(conn, i) for i in three))


def test_unpublished_orders_never_reach_a_district(client, conn, three):
    for record_id in three:
        _set_jurisdiction(conn, record_id, "SINGLE_DISTRICT", ["Salem"])
    record_publication.withdraw(conn, three[0], actor="tester", reason="test")  # approved, withdrawn
    conn.execute("UPDATE go_records SET publication_status = 'unpublished', status = 'pending' WHERE id = ?", (three[1],))
    assert _counts(client, conn, "Salem") == (1,) * 5


def test_an_order_lists_every_district_it_names(client, conn, three):
    _set_jurisdiction(conn, three[0], "MULTI_DISTRICT", SEVEN)
    assert public.get(conn, three[0]).districts == SEVEN
    detail = client.get(f"/orders/{three[0]}").text
    assert ", ".join(SEVEN) in detail
    assert "7 districts" in client.get("/orders").text


def test_canonical_names():
    assert district_rules.canonical(" trichy ") == "Tiruchirappalli"
    assert district_rules.canonical("Nowhere") == "Nowhere"
    assert district_rules.canonical("") is None and district_rules.canonical(None) is None
