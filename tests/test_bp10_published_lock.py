"""BP10 G3a: a published order cannot be changed directly, by any route; the
withdrawal and revision routes still work."""

from __future__ import annotations

from urllib.parse import unquote

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import public, record_publication, review
from goengine.operations import auth, republish
from goengine.workbench.app import create_app


@pytest.fixture
def client(conn, settings, parsed_documents):
    return TestClient(create_app(settings))


@pytest.fixture
def published(conn, client):
    record_id = int(conn.execute("SELECT id FROM go_records ORDER BY id LIMIT 1").fetchone()["id"])
    approve_and_publish(conn, record_id)
    login_as(client, conn)
    return record_id


def _state(conn, record_id):
    """Everything a direct change could touch."""
    record = dict(conn.execute("SELECT * FROM go_records WHERE id = ?", (record_id,)).fetchone())
    fields = [tuple(r) for r in conn.execute(
        "SELECT id, field_name, normalized_value, superseded_by FROM go_fields WHERE record_id = ? ORDER BY id", (record_id,)).fetchall()]
    districts = [tuple(r) for r in conn.execute(
        "SELECT jd.district FROM go_jurisdiction_districts jd JOIN go_jurisdiction j ON j.id = jd.jurisdiction_id"
        " WHERE j.record_id = ? ORDER BY jd.district", (record_id,)).fetchall()]
    return record, fields, districts


DIRECT = [
    ("correct", {"field_name": "budget", "new_value": "12345", "source_page": "1"}),
    ("correct", {"field_name": "go_number", "new_value": "G.O.(Ms) No.9999", "source_page": "1"}),
    ("fields/budget/accept", {}),
    ("fields/district/status", {"status": "NOT_APPLICABLE"}),
    ("approve", {"override": "1"}),
    ("reject", {"reason": "probe"}),
    ("jurisdiction", {"scope": "statewide", "page": "1", "quote": "the whole State"}),
]


@pytest.mark.parametrize("path,form", DIRECT)
def test_no_route_changes_a_published_order(client, conn, published, path, form):
    before = _state(conn, published)
    response = client.post(f"/records/{published}/{path}", data=form, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith(f"/records/{published}")
    message = unquote(response.headers["location"])
    assert "published" in message or "withdraw" in message.lower()
    assert _state(conn, published) == before and public.get(conn, published) is not None
    page = client.get(response.headers["location"])
    assert page.status_code == 200 and "could not save" in page.text


def test_the_rules_hold_below_the_web_layer(conn, client, published):
    before = _state(conn, published)
    calls = [
        lambda: review.correct_field(conn, published, "budget", "1", reviewer="x", source_page=1),
        lambda: review.accept_field(conn, published, "budget", reviewer="x"),
        lambda: review.mark_field_status(conn, published, "district", "NOT_STATED", reviewer="x"),
        lambda: review.approve(conn, published, reviewer="x", acknowledged=True, reason="checked in test"),
        lambda: review.reject(conn, published, reviewer="x", reason="x"),
    ]
    for call in calls:
        with pytest.raises(review.ReviewError, match="published"):
            call()
    assert _state(conn, published) == before


def test_bulk_reject_and_bulk_approve_skip_a_published_order(client, conn, published):
    before = _state(conn, published)
    response = client.post("/records/bulk-reject", data={"record_ids": [published], "reason": review.BULK_REJECT_REASONS[0]},
                           follow_redirects=False)
    assert response.status_code == 303 and "bulk_rejected=0" in response.headers["location"] and "bulk_skipped=1" in response.headers["location"]
    response = client.post("/records/bulk-approve", data={"record_ids": [published], "confirm": "1"}, follow_redirects=False)
    assert response.status_code == 303 and "bulk_approved=0" in response.headers["location"]
    assert _state(conn, published) == before


def test_the_record_page_offers_no_direct_change_once_published(client, conn, published):
    page = client.get(f"/records/{published}").text
    assert 'id="published-lock"' in page
    for action in ("correct", "approve", "reject", "jurisdiction", "fields/budget/accept"):
        assert f'action="/records/{published}/{action}"' not in page
    assert f'action="/records/{published}/withdraw"' in page and f'action="/records/{published}/revisions"' in page


def test_a_withdrawn_order_is_reopened_corrected_and_approved_again(client, conn, published):
    response = client.post(f"/records/{published}/withdraw", data={"reason": "wrong amount"}, follow_redirects=False)
    assert response.status_code == 303 and public.get(conn, published) is None
    change = {"field_name": "budget", "new_value": "12345", "source_page": "1"}
    response = client.post(f"/records/{published}/correct", data=change, follow_redirects=False)
    assert "error=" in response.headers["location"]  # withdrawn is still approved (BP10 D)
    client.post(f"/records/{published}/reopen", data={"reason": "wrong amount"})
    response = client.post(f"/records/{published}/correct", data=change, follow_redirects=False)
    assert response.headers["location"] == f"/records/{published}"
    assert 'id="published-lock"' not in client.get(f"/records/{published}").text
    review.approve(conn, published, reviewer="tester", acknowledged=True, reason="checked in test")
    record_publication.publish(conn, published, publisher="tester", confirmed=True)
    assert public.get(conn, published).amount == 12345.0


def test_an_approved_revision_still_changes_a_published_order(client, conn, published, settings):
    revision = republish.request_revision(conn, published, editor="first", changes={"budget": "12345"}, reason="typo")
    republish.submit_for_review(conn, revision, editor="first")
    with pytest.raises(republish.RepublishError, match="own revision"):
        republish.approve_revision(conn, revision, settings, reviewer="first")
    assert public.get(conn, published).amount != 12345.0
    response = client.post(f"/records/{published}/revisions/{revision}/approve", follow_redirects=False,
                           data={"acknowledge": "1", "reason": "checked"})
    assert response.status_code == 303 and "error" not in response.headers["location"]
    assert public.get(conn, published).amount == 12345.0


def test_only_a_pending_order_is_corrected_directly(client, conn):
    record_id = int(conn.execute("SELECT id FROM go_records ORDER BY id LIMIT 1").fetchone()["id"])
    login_as(client, conn)
    change = {"field_name": "budget", "new_value": "100", "source_page": "1"}
    response = client.post(f"/records/{record_id}/correct", data=change, follow_redirects=False)
    assert response.headers["location"] == f"/records/{record_id}"
    review.approve(conn, record_id, reviewer="tester", acknowledged=True, reason="checked in test")
    response = client.post(f"/records/{record_id}/correct", data={**change, "new_value": "200"}, follow_redirects=False)
    assert "error=" in response.headers["location"]


@pytest.mark.parametrize("role", [auth.ROLE_AUDITOR, auth.ROLE_READ_ONLY])
def test_roles_without_review_rights_are_still_refused(client, conn, published, role):
    client.post("/logout")
    login_as(client, conn, role=role, username=f"u-{role}")
    before = _state(conn, published)
    for path, form in DIRECT:
        assert client.post(f"/records/{published}/{path}", data=form, follow_redirects=False).status_code == 403
    assert client.post(f"/records/{published}/withdraw", data={"reason": "x"}, follow_redirects=False).status_code == 403
    assert _state(conn, published) == before
