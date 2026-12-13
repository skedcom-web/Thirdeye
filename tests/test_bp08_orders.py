"""BP08 package 3: orders list, timeline and order page."""

from __future__ import annotations

import re

import pytest
from conftest import approve_and_publish
from fastapi.testclient import TestClient

from goengine import district_rules, intelligence, review
from goengine.db import utcnow
from goengine.workbench.app import create_app


@pytest.fixture
def ids(conn, parsed_documents):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]


@pytest.fixture
def client(conn, settings, ids):
    return TestClient(create_app(settings))


def _name_districts(conn, record_id, rows):
    conn.execute("UPDATE go_fields SET superseded_by = id WHERE record_id = ? AND field_name = 'district'", (record_id,))
    conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id IN (SELECT id FROM go_jurisdiction WHERE record_id = ?)", (record_id,))
    conn.execute("DELETE FROM go_jurisdiction WHERE record_id = ?", (record_id,))
    cur = conn.execute("INSERT INTO go_jurisdiction (record_id, jurisdiction_type, confidence, method, created_at) VALUES (?, 'MULTI_DISTRICT', 0.9, 'test', ?)",
                       (record_id, utcnow()))
    for district, page, text in rows:
        conn.execute("INSERT INTO go_jurisdiction_districts (jurisdiction_id, district, source_page, source_text, region) VALUES (?, ?, ?, ?, 'operative')",
                     (cur.lastrowid, district, page, text))


def test_amounts_and_dates_read_naturally():
    assert intelligence.format_rupees("248534990.00") == "₹24,85,34,990"
    assert intelligence.format_rupees("21000") == "₹21,000" and intelligence.format_rupees("999") == "₹999"
    assert intelligence.format_rupees("1500.5") == "₹1,500.50"
    for value in ("NA", None, "", "nan", "inf"):
        assert intelligence.format_rupees(value) is None
    assert intelligence.format_day("2026-11-04") == "04 Nov 2026" and intelligence.format_day("November") == "November"


def test_every_detail_links_to_its_page_and_the_pdf_opens_without_the_frame(client, conn, ids):
    approve_and_publish(conn, ids[0])
    html = client.get(f"/orders/{ids[0]}").text
    assert re.search(rf'btn-primary" href="/orders/{ids[0]}/pdf" target="_blank"', html)
    assert f'/orders/{ids[0]}/pdf#page=1"' in html
    assert 'loading="lazy"' in html  # hidden on phones, so never fetched there


def test_several_districts_are_shown_with_the_passages_that_name_them(client, conn, ids):
    approve_and_publish(conn, ids[0])
    _name_districts(conn, ids[0], [("Salem", 1, "in  Salem and Erode"), ("Erode", 1, "in Salem and Erode"), ("Kanchipuram", 2, "also in Kanchipuram")])
    assert district_rules.evidence(conn, ids[0]) == [
        {"page": 1, "text": "in Salem and Erode", "districts": ["Erode", "Salem"]},
        {"page": 2, "text": "also in Kanchipuram", "districts": ["Kancheepuram"]},
    ]
    html = client.get(f"/orders/{ids[0]}").text
    assert "Erode, Kancheepuram, Salem" in html and "also in Kanchipuram" in html and "Covers 3 districts, not divided" in html
    assert "for all 3" in client.get("/orders").text


def test_a_missing_detail_is_not_called_unstated(client, conn, ids):
    approve_and_publish(conn, ids[0])
    conn.execute("UPDATE go_fields SET superseded_by = id WHERE record_id = ? AND field_name = 'budget'", (ids[0],))
    html = client.get(f"/orders/{ids[0]}").text
    assert "Not recorded. Please read the original document." in html and "Not stated in this document" not in html


def test_a_correction_note_is_never_quoted_as_evidence(client, conn, ids):
    review.correct_field(conn, ids[0], "budget", "32543000", reviewer="alex", source_page=1)
    approve_and_publish(conn, ids[0])
    html = client.get(f"/orders/{ids[0]}").text
    assert "₹3,25,43,000" in html and "Set by a reviewer after reading the document." in html
    assert "Human correction" not in html and "alex" not in html


def test_filters_survive_paging_and_are_encoded(client, conn, ids, monkeypatch):
    from goengine import public

    for record_id in ids:
        approve_and_publish(conn, record_id)
    real = public.search
    monkeypatch.setattr(public, "search", lambda c, **k: (real(c, limit=20)[0], 45))
    html = client.get("/orders", params={"q": "a&b=c", "district": "Madurai", "cat": "health", "page": 2}).text
    assert "Page 2 of 3" in html
    for page in (1, 3):
        assert f'href="/orders?district=Madurai&q=a%26b%3Dc&cat=health&page={page}"' in html.replace("&amp;", "&")


def test_timeline_opens_one_group_at_a_time(client, conn, ids):
    for record_id in ids:
        approve_and_publish(conn, record_id)
    html = client.get("/timeline", params={"view": "department"}).text
    assert html.count('<details class="timeline-group" open>') == 1 and html.count('<details class="timeline-group"') == 3
