"""BP10 D: a decided record is read-only until a publisher re-opens it, what was
approved stays on record, and a once-public address never moves."""

from __future__ import annotations

import argparse

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import audit, cli, go_identity, public, record_publication, review
from goengine.operations import auth, republish
from goengine.workbench.app import create_app

ACK = {"acknowledged": True, "reason": "checked in test"}


@pytest.fixture
def app(conn, settings, parsed_documents):
    return create_app(settings)


@pytest.fixture
def ids(conn, app):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]


def client_for(app, conn, role):
    client = TestClient(app)
    login_as(client, conn, username=role, role=role)
    return client


def decide(conn, record_id, state):
    if state == "approved":
        review.approve(conn, record_id, reviewer="first", **ACK)
    elif state == "rejected":
        review.reject(conn, record_id, reviewer="first", reason="x")
    elif state == "published":
        approve_and_publish(conn, record_id)
    elif state == "withdrawn":
        approve_and_publish(conn, record_id)
        record_publication.withdraw(conn, record_id, actor="p", reason="x")


def values(conn, record_id):
    return ([tuple(r) for r in conn.execute("SELECT * FROM go_fields WHERE record_id = ? ORDER BY id",
                                            (record_id,)).fetchall()],
            [tuple(r) for r in conn.execute("SELECT * FROM go_jurisdiction WHERE record_id = ?",
                                            (record_id,)).fetchall()])


CHANGES = {
    "correct core": lambda c, i: review.correct_field(c, i, "subject", "A new subject", reviewer="x"),
    "correct spelling": lambda c, i: review.correct_field(
        c, i, "department", c.execute("SELECT normalized_value v FROM go_fields WHERE record_id = ? AND field_name = "
                                      "'department' AND superseded_by IS NULL", (i,)).fetchone()["v"] + ".",
        reviewer="x"),
    "add budget": lambda c, i: review.correct_field(c, i, "budget", "12345", reviewer="x", source_page=1),
    "add programme": lambda c, i: review.correct_field(c, i, "programme_name", "P", reviewer="x", source_page=1),
    "scheme status": lambda c, i: review.mark_field_status(c, i, "scheme_name", "NOT_APPLICABLE", reviewer="x"),
    "district status": lambda c, i: review.mark_field_status(c, i, "district", "NOT_STATED", reviewer="x"),
    "jurisdiction": lambda c, i: review.decide_jurisdiction(c, i, "statewide", reviewer="x", page=1,
                                                            quote="the whole State"),
}


@pytest.mark.parametrize("state", ["approved", "rejected", "published", "withdrawn"])
@pytest.mark.parametrize("change", CHANGES)
def test_no_material_change_on_a_decided_record(conn, ids, state, change):
    decide(conn, ids[0], state)
    before = values(conn, ids[0])
    with pytest.raises(review.ReviewError):
        CHANGES[change](conn, ids[0])
    assert values(conn, ids[0]) == before


@pytest.mark.parametrize("state", ["approved", "rejected", "withdrawn"])
def test_web_and_command_line_say_why(app, conn, ids, settings, monkeypatch, capsys, state):
    decide(conn, ids[0], state)
    before = values(conn, ids[0])
    client = client_for(app, conn, auth.ROLE_REVIEWER)
    response = client.post(f"/records/{ids[0]}/correct", data={"field_name": "subject", "new_value": "changed"},
                           follow_redirects=False)
    assert "re-open" in client.get(response.headers["location"]).text
    monkeypatch.setattr(cli, "_settings", lambda args: settings)
    args = argparse.Namespace(record_id=ids[0], field="subject", value="changed", reviewer="c", page=1, note=None)
    assert cli.cmd_correct(args) == 2 and "re-open" in capsys.readouterr().err
    page = client.get(f"/records/{ids[0]}").text
    assert 'id="values-locked"' in page and f'action="/records/{ids[0]}/correct"' not in page
    assert f'action="/records/{ids[0]}/jurisdiction"' not in page
    assert "/status\"" not in page and values(conn, ids[0]) == before


@pytest.mark.parametrize("state", ["approved", "rejected"])
def test_accepting_an_unchanged_value_and_escalating_stay_possible(app, conn, ids, state):
    decide(conn, ids[0], state)
    client = client_for(app, conn, auth.ROLE_REVIEWER)
    name = conn.execute("SELECT field_name FROM go_fields WHERE record_id = ? AND superseded_by IS NULL "
                        "ORDER BY id LIMIT 1", (ids[0],)).fetchone()["field_name"]
    old = review.get_summary(conn, ids[0]).fields[name]["normalized_value"]
    assert "error=" not in client.post(f"/records/{ids[0]}/fields/{name}/accept",
                                       follow_redirects=False).headers["location"]
    assert review.get_summary(conn, ids[0]).fields[name]["normalized_value"] == old
    assert client.post(f"/records/{ids[0]}/escalate", data={"reason": "look"},
                       follow_redirects=False).status_code == 303
    assert conn.execute("SELECT status FROM go_records WHERE id = ?", (ids[0],)).fetchone()["status"] == state


def test_reopen_correct_reapprove_keeps_both_decisions(app, conn, ids):
    record_id = ids[0]
    reviewer = client_for(app, conn, auth.ROLE_REVIEWER)
    publisher = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN)
    old_subject = review.get_summary(conn, record_id).fields["subject"]["normalized_value"]
    form = {"acknowledge": "1", "reason": "first reading"}
    reviewer.post(f"/records/{record_id}/approve", data=form)
    assert reviewer.post(f"/records/{record_id}/reopen", data={"reason": "x"}).status_code == 403
    publisher.post(f"/records/{record_id}/reopen", data={"reason": "subject was incomplete"})
    reviewer.post(f"/records/{record_id}/correct", data={"field_name": "subject", "new_value": "The full subject"})
    reviewer.post(f"/records/{record_id}/approve", data={**form, "reason": "second reading"})

    history = [e for e in reversed(audit.trail(conn, entity_type="go_record", entity_id=record_id, limit=500))
               if e.action in ("record.approved", "record.reopened", "field.corrected")]
    assert [e.action for e in history] == ["record.approved", "record.reopened", "field.corrected", "record.approved"]
    first, second = history[0].detail["fields"]["subject"], history[3].detail["fields"]["subject"]
    assert first["value"] == old_subject and second["value"] == "The full subject" and first["id"] != second["id"]
    for covered in (first, second):  # the ids lead to the rows themselves, old ones included
        row = conn.execute("SELECT normalized_value FROM go_fields WHERE id = ?", (covered["id"],)).fetchone()
        assert row["normalized_value"] == covered["value"]
    page = publisher.get(f"/records/{record_id}").text
    for text in ('id="decision-history"', "first reading", "second reading", "subject was incomplete",
                 "The full subject"):
        assert text in page


def test_an_approval_records_the_jurisdiction_decision_it_covered(conn, ids):
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'district'", (ids[0],))
    review.decide_jurisdiction(conn, ids[0], "districts", reviewer="x", districts=["Salem", "Erode"], page=1,
                               quote="Salem and Erode")
    review.approve(conn, ids[0], reviewer="x", **ACK)
    entry = [e for e in audit.trail(conn, entity_type="go_record", entity_id=ids[0])
             if e.action == "record.approved"][0]
    held = entry.detail["jurisdiction"]
    assert held["type"] == "MULTI_DISTRICT" and sorted(d["district"] for d in held["districts"]) == ["Erode", "Salem"]
    row = conn.execute("SELECT id FROM go_jurisdiction WHERE record_id = ?", (ids[0],)).fetchone()
    assert held["id"] == row["id"] and all(d["id"] for d in held["districts"])


def slug(conn, record_id):
    return conn.execute("SELECT go_url_slug FROM go_records WHERE id = ?", (record_id,)).fetchone()["go_url_slug"]


def test_a_once_public_address_never_moves(conn, ids):
    record_id = ids[0]
    approve_and_publish(conn, record_id)
    address = slug(conn, record_id)
    record_publication.withdraw(conn, record_id, actor="p", reason="x")
    record_publication.reopen_record(conn, record_id, actor="p", reason="x")
    review.correct_field(conn, record_id, "go_number", "G.O.(Ms) No.9999", reviewer="x", source_page=1)
    row = conn.execute("SELECT go_url_slug, go_number_numeric FROM go_records WHERE id = ?", (record_id,)).fetchone()
    assert row["go_url_slug"] == address and row["go_number_numeric"] == 9999  # the facts still follow
    review.correct_field(conn, record_id, "go_number", "unreadable", reviewer="x", source_page=1)
    assert slug(conn, record_id) == address
    go_identity.backfill_all(conn)
    assert slug(conn, record_id) == address
    # Another record cannot take the address that is being held.
    other = ids[1]
    original = review.get_summary(conn, record_id).fields
    review.correct_field(conn, record_id, "go_number", "G.O.(Ms) No.9999", reviewer="x", source_page=1)
    for name, value in (("go_number", "G.O.(Rt) No." + address.split("GO")[-1].split("-")[0]),
                        ("go_date", original["go_date"]["normalized_value"]),):
        review.correct_field(conn, other, name, value, reviewer="x", source_page=1)
    assert slug(conn, other) != address


def test_a_never_published_address_still_follows_corrections(conn, ids):
    before = slug(conn, ids[0])
    review.correct_field(conn, ids[0], "go_number", "G.O.(Ms) No.4321", reviewer="x", source_page=1)
    assert slug(conn, ids[0]) != before and "4321" in slug(conn, ids[0])


def test_the_published_page_is_still_served_at_its_address_after_reapproval(conn, ids):
    record_id = ids[0]
    approve_and_publish(conn, record_id)
    address = slug(conn, record_id)
    record_publication.withdraw(conn, record_id, actor="p", reason="x")
    record_publication.reopen_record(conn, record_id, actor="p", reason="x")
    review.correct_field(conn, record_id, "budget", "777", reviewer="x", source_page=1)
    review.approve(conn, record_id, reviewer="x", **ACK)
    record_publication.publish(conn, record_id, publisher="p", confirmed=True)
    assert slug(conn, record_id) == address and public.get_by_slug(conn, address) is not None


def test_revisions_are_only_for_public_history(app, conn, ids, settings):
    review.approve(conn, ids[0], reviewer="x", **ACK)
    with pytest.raises(republish.RepublishError, match="only a published order"):
        republish.request_revision(conn, ids[0], editor="a", changes={"subject": "y"}, reason="r")
    page = client_for(app, conn, auth.ROLE_REVIEWER).get(f"/records/{ids[0]}").text
    assert f'action="/records/{ids[0]}/revisions"' not in page
    decide(conn, ids[1], "published")
    revision = republish.request_revision(conn, ids[1], editor="a", changes={"subject": "y"}, reason="r")
    with pytest.raises(republish.RepublishError, match="own revision"):
        republish.approve_revision(conn, revision, settings, reviewer="a", can_publish=True, acknowledged=True, reason="checked")
    republish.approve_revision(conn, revision, settings, reviewer="b", can_publish=True, acknowledged=True, reason="checked")
    entry = [e for e in audit.trail(conn, entity_type="go_record", entity_id=ids[1])
             if e.action == "record.republished"][0]
    assert entry.detail["fields"]["subject"]["value"] == "y"


def test_there_is_no_command_line_reopen():
    assert not hasattr(cli, "cmd_reopen")
