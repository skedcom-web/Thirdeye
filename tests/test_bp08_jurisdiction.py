"""BP08 package 4: a person decides where an order applies; only a confirmed
statewide order is shown as one, and never inside a district's figures."""

from __future__ import annotations

import json

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import assessment, district_rules, intelligence, public, record_publication, review
from goengine.operations import auth
from goengine.workbench.app import create_app


@pytest.fixture
def ids(conn, parsed_documents):
    found = [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]
    conn.execute("UPDATE go_fields SET superseded_by = id WHERE field_name = 'district'")
    for record_id in found:
        conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id IN (SELECT id FROM go_jurisdiction WHERE record_id = ?)",
                     (record_id,))
        conn.execute("UPDATE go_jurisdiction SET jurisdiction_type = 'STATEWIDE', method = 'STATEWIDE_CUE', origin = 'extracted',"
                     " evidence_page = 1, evidence_text = 'software reading' WHERE record_id = ?", (record_id,))
    return found


@pytest.fixture
def client(conn, settings, ids):
    return TestClient(create_app(settings))


def _last(conn):
    row = conn.execute("SELECT * FROM audit_log WHERE action = 'jurisdiction.decided' ORDER BY id DESC LIMIT 1").fetchone()
    return row, json.loads(row["detail"])


def test_a_software_reading_is_never_shown_as_statewide(client, conn, ids):
    approve_and_publish(conn, ids[0])
    assert public.search_count(conn, statewide=True) == 0 and not public.get(conn, ids[0]).statewide
    assert "whole State" not in client.get(f"/orders/{ids[0]}").text
    assert 'id="statewide"' not in client.get("/my-area", params={"district": "Salem"}).text


def test_confirmed_statewide_is_its_own_group_outside_district_figures(client, conn, ids):
    review.decide_jurisdiction(conn, ids[0], "statewide", reviewer="alex", page=1, quote="in all districts of the State")
    approve_and_publish(conn, ids[0])
    review.decide_jurisdiction(conn, ids[1], "districts", reviewer="alex", districts=["Salem"], page=1, quote="in Salem District")
    approve_and_publish(conn, ids[1])
    html = client.get("/my-area", params={"district": "Salem"}).text
    assert "Orders for the whole State" in html and "not counted in the Salem figures" in html
    assert intelligence.area_summary(conn, "Salem")["government_initiatives"] == 1
    assert [r["district"] for r in intelligence.district_ranking(conn)] == ["Salem"]
    assert [r.record_id for r in public.search(conn, statewide=True)[0]] == [ids[0]]
    assert "1 verified Government Order confirmed for the whole State" in client.get("/orders?scope=statewide").text
    detail = client.get(f"/orders/{ids[0]}").text
    assert "The whole State" in detail and "in all districts of the State" in detail and "alex" not in detail


def test_the_earlier_reading_is_kept_and_the_warning_clears(conn, ids):
    assert "STATEWIDE_INFERRED" in [r["code"] for r in assessment.current(conn, ids[0])["reasons"]]
    review.decide_jurisdiction(conn, ids[0], "statewide", reviewer="alex", page=1, quote="throughout the State", note="read page 1")
    assert "STATEWIDE_INFERRED" not in [r["code"] for r in assessment.current(conn, ids[0])["reasons"]]
    row, detail = _last(conn)
    assert (row["actor"], json.loads(row["before_value"]) if row["before_value"].startswith('"') else row["before_value"]) == ("alex", "STATEWIDE")
    assert detail["before"]["text"] == "software reading" and detail["before"]["origin"] == "extracted" and detail["note"] == "read page 1"


def test_adding_and_removing_a_district_keeps_the_other_evidence(conn, ids):
    review.decide_jurisdiction(conn, ids[0], "districts", reviewer="a", districts=["Salem", "Kanchipuram"], page=1, quote="Salem and Kanchipuram")
    review.decide_jurisdiction(conn, ids[0], "districts", reviewer="a", districts=["Salem", "Kancheepuram", "Krishnagiri"], page=1, quote="and Krishnagiri")
    assert district_rules.evidence(conn, ids[0]) == [
        {"page": 1, "text": "Salem and Kanchipuram", "districts": ["Kancheepuram", "Salem"]},
        {"page": 1, "text": "and Krishnagiri", "districts": ["Krishnagiri"]},
    ]
    review.decide_jurisdiction(conn, ids[0], "districts", reviewer="a", districts=["Salem"])  # a removal needs no new evidence
    assert district_rules.districts_by_record(conn, [ids[0]]) == {ids[0]: ["Salem"]}
    assert conn.execute("SELECT jurisdiction_type FROM go_jurisdiction WHERE record_id = ?", (ids[0],)).fetchone()[0] == "SINGLE_DISTRICT"
    assert len(_last(conn)[1]["before"]["districts"]) == 3
    review.decide_jurisdiction(conn, ids[0], "not_stated", reviewer="a")
    assert district_rules.districts_by_record(conn, [ids[0]]) == {}


@pytest.mark.parametrize("kwargs,message", [
    ({"scope": "statewide"}, "give the page"), ({"scope": "statewide", "page": 999, "quote": "long enough"}, "give the page"),
    ({"scope": "statewide", "page": 1, "quote": " "}, "copy the words"), ({"scope": "districts"}, "at least one"),
    ({"scope": "districts", "districts": ["Atlantis"], "page": 1, "quote": "long enough"}, "at least one"),
    ({"scope": "elsewhere"}, "choose"),
])
def test_a_decision_without_evidence_changes_nothing(conn, ids, kwargs, message):
    before = dict(conn.execute("SELECT * FROM go_jurisdiction WHERE record_id = ?", (ids[0],)).fetchone())
    with pytest.raises(review.ReviewError, match=message):
        review.decide_jurisdiction(conn, ids[0], reviewer="a", **kwargs)
    assert dict(conn.execute("SELECT * FROM go_jurisdiction WHERE record_id = ?", (ids[0],)).fetchone()) == before


def test_published_and_rejected_records_are_locked(conn, ids):
    approve_and_publish(conn, ids[0])
    with pytest.raises(review.ReviewError, match="withdraw"):
        review.decide_jurisdiction(conn, ids[0], "not_stated", reviewer="a")
    record_publication.withdraw(conn, ids[0], actor="a", reason="fix")
    with pytest.raises(review.ReviewError, match="re-open"):  # still approved (BP10 D)
        review.decide_jurisdiction(conn, ids[0], "not_stated", reviewer="a")
    record_publication.reopen_record(conn, ids[0], actor="a", reason="fix")
    review.decide_jurisdiction(conn, ids[0], "not_stated", reviewer="a")
    review.reject(conn, ids[1], reviewer="a", reason="x")
    with pytest.raises(review.ReviewError, match="rejected"):
        review.decide_jurisdiction(conn, ids[1], "not_stated", reviewer="a")


def test_the_form_is_for_reviewers_only_and_never_publishes(client, conn, ids):
    url = f"/records/{ids[0]}/jurisdiction"
    data = {"scope": "districts", "districts": ["Salem", "Erode"], "page": "1", "quote": "Salem and Erode"}
    login_as(client, conn, username="watcher", role=auth.ROLE_READ_ONLY)
    assert client.post(url, data=data, follow_redirects=False).status_code == 403
    assert 'id="jurisdiction-decision"' not in client.get(f"/records/{ids[0]}").text
    client.cookies.clear()
    assert client.post(url, data=data, follow_redirects=False).headers["location"].startswith("/login")
    login_as(client, conn, username="rev", role=auth.ROLE_REVIEWER)
    assert client.post(url, data=data, follow_redirects=False).headers["location"].endswith("#jurisdiction-decision")
    page = client.get(f"/records/{ids[0]}").text
    assert "Decided by a reviewer" in page and 'value="Erode" checked' in page
    assert "error=" in client.post(url, data={"scope": "statewide"}, follow_redirects=False).headers["location"]
    row = conn.execute("SELECT status, publication_status FROM go_records WHERE id = ?", (ids[0],)).fetchone()
    assert (row["status"], row["publication_status"]) == ("pending", "unpublished")
