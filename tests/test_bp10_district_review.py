"""BP10 G3a: the staff district page lists every state, shows the evidence
with its page, changes nothing, and is for staff only."""

from __future__ import annotations

import re

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import record_publication, review
from goengine.operations import auth, district_review
from goengine.workbench.app import create_app

PAGE = "/ops/review/districts"


@pytest.fixture
def client(conn, settings, parsed_documents):
    return TestClient(create_app(settings))


def _ids(conn):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]


def _names(conn, record_id, district, quote, page=1):
    conn.execute("DELETE FROM go_jurisdiction WHERE record_id = ?", (record_id,))
    jurisdiction = conn.execute(
        "INSERT INTO go_jurisdiction (record_id, jurisdiction_type, evidence_page, evidence_text, confidence, method, origin, created_at)"
        " VALUES (?, 'SINGLE_DISTRICT', ?, ?, 0.9, 'test', 'extracted', 'now')", (record_id, page, quote)).lastrowid
    conn.execute("INSERT INTO go_jurisdiction_districts (jurisdiction_id, district, source_page, source_text, region)"
                 " VALUES (?, ?, ?, ?, 'operative')", (jurisdiction, district, page, quote))


def _cards(html):
    found = {}
    for block in html.split('class="panel district-record"')[1:]:
        record_id = int(re.search(r'id="record-(\d+)"', block).group(1))
        found[record_id] = block
    return found


@pytest.fixture
def four_states(conn, client):
    """One order each: pending, approved, published, rejected."""
    ids = _ids(conn)
    assert len(ids) >= 3
    pending, approved, published = ids[:3]
    # Publish before giving the evidence: publication rightly refuses a
    # district the sample document does not support.
    review.approve(conn, approved, reviewer="tester", acknowledged=True, reason="checked in test")
    approve_and_publish(conn, published)
    for record_id in ids:
        _names(conn, record_id, "Salem", "A passage naming Salem district.")
    rejected = ids[3] if len(ids) > 3 else None
    if rejected:
        review.reject(conn, rejected, reviewer="tester", reason="not a GO")
    login_as(client, conn)
    return {"pending": pending, "approved": approved, "published": published, "rejected": rejected}


def test_every_state_is_listed_and_labelled(client, conn, four_states):
    cards = _cards(client.get(PAGE, params={"district": "Salem"}).text)
    assert len(cards) == len(_ids(conn))
    expect = {"pending": ("pending", "unpublished"), "approved": ("approved", "unpublished"), "published": ("approved", "published")}
    if four_states["rejected"]:
        expect["rejected"] = ("rejected", "unpublished")
    for name, (status, publication) in expect.items():
        text = " ".join(re.sub(r"<[^>]+>", " ", cards[four_states[name]]).split())
        assert f"Review: {status}" in text and f"Publication: {publication}" in text, name
        assert "A passage naming Salem district." in text and "page 1" in text
        assert f'href="/records/{four_states[name]}"' in cards[four_states[name]]


def test_a_withdrawn_order_stays_listed(client, conn, four_states):
    record_publication.withdraw(conn, four_states["published"], actor="tester", reason="test")
    cards = _cards(client.get(PAGE, params={"district": "Salem"}).text)
    assert "withdrawn" in cards[four_states["published"]]


def test_blockers_are_computed_from_current_values(client, conn, four_states):
    shown, _total = district_review.listing(conn, "Salem")
    by_id = {r["id"]: r for r in shown}
    approved = four_states["approved"]
    expected = record_publication.eligibility(conn, approved)
    assert [b["code"] for b in by_id[approved]["blockers"]] == [b["code"] for b in expected["blockers"]]
    cards = _cards(client.get(PAGE, params={"district": "Salem"}).text)
    assert f"Blockers: {len(expected['blockers'])}" in cards[approved]


def test_only_orders_whose_evidence_names_the_district(client, conn, four_states):
    other = four_states["pending"]
    _names(conn, other, "Erode", "Erode only.")
    # A department office or a subject mentioning a place is not evidence.
    conn.execute("UPDATE go_fields SET normalized_value = 'Office at Salem' WHERE record_id = ? AND field_name = 'department'", (other,))
    salem = _cards(client.get(PAGE, params={"district": "Salem"}).text)
    assert other not in salem and other in _cards(client.get(PAGE, params={"district": "Erode"}).text)
    assert client.get(PAGE, params={"district": "Ariyalur"}).text.count('class="panel district-record"') == 0


def test_the_operative_passage_is_shown_first_and_the_earlier_one_marked(client, conn):
    record_id = _ids(conn)[0]
    extraction = conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()["extraction_id"]
    pages = [r["page_number"] for r in conn.execute(
        "SELECT page_number FROM extraction_pages WHERE extraction_id = ? ORDER BY page_number", (extraction,)).fetchall()]
    text = ("The proposal is for a unit at Vedaranyam, Salem district. " + "Background words. " * 30
            + "The Government, after careful examination, have accorded permission for the unit at Attur, Salem district. (BY ORDER OF THE GOVERNOR)")
    conn.execute("UPDATE extraction_pages SET text = ? WHERE extraction_id = ? AND page_number = ?", (text, extraction, pages[0]))
    _names(conn, record_id, "Salem", "The proposal is for a unit at Vedaranyam, Salem district.", pages[0])
    items = district_review.evidence_for(conn, record_id, extraction, "Salem")
    assert [i["kind"] for i in items] == ["operative", "before"]
    assert "accorded permission" in items[0]["text"] and "Vedaranyam" not in items[0]["text"]
    assert items[1]["label"].startswith("Background or proposal")


def test_no_recognised_opening_claims_nothing(conn, client):
    record_id = _ids(conn)[0]
    _names(conn, record_id, "Salem", "Words not found on the page.")
    extraction = conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()["extraction_id"]
    conn.execute("UPDATE extraction_pages SET text = 'Salem district is mentioned.' WHERE extraction_id = ?", (extraction,))
    assert [i["kind"] for i in district_review.evidence_for(conn, record_id, extraction, "Salem")] == ["recorded"]


def test_other_spellings_reach_the_same_district(client, conn, four_states):
    for record_id in _ids(conn):
        _names(conn, record_id, "Kanchipuram", "A unit in Kanchipuram district.")
    for typed in ("Kancheepuram", "Kanchipuram"):
        page = client.get(PAGE, params={"district": typed}).text
        assert "Orders by district: Kancheepuram" in page and len(_cards(page)) == len(_ids(conn))


def test_the_page_changes_nothing_and_offers_no_action(client, conn, four_states):
    def everything():
        return [[tuple(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()]
                for table in ("go_records", "go_fields", "audit_log", "record_assessments", "go_jurisdiction_districts")]
    before = everything()
    page = client.get(PAGE, params={"district": "Salem"}).text
    assert everything() == before
    body = page[page.index('class="occ-page-header"'):]
    assert 'method="post"' not in body and "bulk" not in body.lower()


def test_it_is_for_staff_only(client, conn, four_states):
    client.post("/logout")
    response = client.get(PAGE, params={"district": "Salem"}, follow_redirects=False)
    assert response.status_code in (302, 303, 307, 401, 403) and "district-record" not in response.text
    citizen = TestClient(client.app)
    citizen.post("/register", data={"full_name": "C", "email": "c@example.com", "password": "testpass123", "terms_accepted": "on"})
    response = citizen.get(PAGE, params={"district": "Salem"}, follow_redirects=False)
    assert response.status_code != 200 and "district-record" not in response.text
    for role in (auth.ROLE_REVIEWER, auth.ROLE_AUDITOR, auth.ROLE_READ_ONLY):
        other = TestClient(client.app)
        login_as(other, conn, role=role, username=f"v-{role}")
        assert other.get(PAGE, params={"district": "Salem"}).status_code == 200  # same access as the review queues


def test_the_menu_links_to_it_and_bad_input_is_refused(client, conn, four_states):
    assert 'href="/ops/review/districts"' in client.get(PAGE).text
    assert client.get(PAGE, params={"district": "Atlantis"}).status_code == 400
    assert client.get(PAGE, params={"district": "Salem", "page": "0"}).status_code == 200


def test_long_lists_are_paged(client, conn, four_states, monkeypatch):
    monkeypatch.setattr(district_review, "PAGE_SIZE", 2)
    first, total = district_review.listing(conn, "Salem", 1)
    second, _ = district_review.listing(conn, "Salem", 2)
    assert len(first) == 2 and total == len(_ids(conn)) and not {r["id"] for r in first} & {r["id"] for r in second}
