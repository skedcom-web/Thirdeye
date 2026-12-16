"""BP10 G4b: critical governance hardening.

H2: approving a revision of a published order is all or nothing.
H1: an unchanged value that is accepted keeps its blockers; a blocker is passed
    only by an explicit, recorded human exception.
H3: a revision is checked with the same readiness rule as any approval.
"""

from __future__ import annotations

import json
import re
from urllib.parse import unquote

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import assessment, audit, public, record_publication, review
from goengine.operations import auth, republish
from goengine.workbench.app import create_app


@pytest.fixture
def app(conn, settings, parsed_documents):
    return create_app(settings)


@pytest.fixture
def ids(conn, app):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]


def client_for(app, conn, role, username=None):
    client = TestClient(app)
    login_as(client, conn, username=username or role, role=role)
    return client


class Injected(RuntimeError):
    pass


class FailingConnection:
    """The same connection, except that one chosen statement fails."""

    def __init__(self, conn, fails):
        self._conn, self._fails, self.seen = conn, fails, 0

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def execute(self, sql, params=None):
        if self._fails(sql, params):
            self.seen += 1
            if self.seen == self._nth:
                raise Injected("injected failure")
        return self._conn.execute(sql, params) if params is not None else self._conn.execute(sql)

    _nth = 1


def failing(conn, predicate, nth=1):
    wrapper = FailingConnection(conn, predicate)
    wrapper._nth = nth
    return wrapper


def snapshot(conn, record_id, revision_id):
    record = dict(conn.execute("SELECT * FROM go_records WHERE id = ?", (record_id,)).fetchone())
    revision = dict(conn.execute("SELECT * FROM go_record_revisions WHERE id = ?", (revision_id,)).fetchone())
    fields = [tuple(r) for r in conn.execute(
        "SELECT id, field_name, normalized_value, superseded_by FROM go_fields WHERE record_id = ? ORDER BY id",
        (record_id,)).fetchall()]
    audit_rows = conn.execute("SELECT count(*) AS n FROM audit_log").fetchone()["n"]
    shown = public.get(conn, record_id)
    return {"record": record, "revision": revision, "fields": fields, "audit": audit_rows,
            "public": (shown.subject, shown.amount)}


@pytest.fixture
def pending_revision(conn, ids):
    record_id = ids[0]
    approve_and_publish(conn, record_id, reviewer="first")
    revision = republish.request_revision(
        conn, record_id, editor="first", changes={"subject": "A corrected subject for the whole order", "budget": "12345"},
        reason="typo")
    republish.submit_for_review(conn, revision, editor="first")
    return record_id, revision


def approve(conn, settings, revision, **kwargs):
    republish.approve_revision(conn, revision, settings, reviewer="second", can_publish=True, **kwargs)



def never_read_field(conn, record_id):
    """A field the order never had: the sample order is made to lack it."""
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'scheme_name'", (record_id,))
    return "scheme_name"


# --- H2: all or nothing ------------------------------------------------------------------
def _is(text, *needles):
    return lambda sql, params: sql.lstrip().upper().startswith(text) and all(n in sql or n in str(params) for n in needles)


STAGES = {
    "before the first change": lambda sql, params: sql.lstrip().startswith("INSERT INTO go_fields"),
    "during the second change": None,  # the second go_fields insert
    "at the version update": _is("UPDATE", "current_version"),
    "at the revision status update": _is("UPDATE", "go_record_revisions"),
    "at the audit write": lambda sql, params: sql.lstrip().startswith("INSERT INTO audit_log") and "record.republished" in str(params),
}


@pytest.mark.parametrize("stage", list(STAGES))
def test_a_failure_at_any_stage_leaves_everything_as_it_was(conn, settings, pending_revision, stage):
    record_id, revision = pending_revision
    before = snapshot(conn, record_id, revision)
    nth = 2 if stage == "during the second change" else 1
    predicate = STAGES[stage] or STAGES["before the first change"]
    wrapper = failing(conn, predicate, nth)
    with pytest.raises(Injected):
        republish.approve_revision(wrapper, revision, settings, reviewer="second", can_publish=True)
    assert wrapper.seen == nth
    assert snapshot(conn, record_id, revision) == before
    assert conn.execute("SELECT count(*) AS n FROM audit_log WHERE action = 'record.republished'").fetchone()["n"] == 0


def test_a_failure_after_the_first_change_was_written(conn, settings, pending_revision):
    record_id, revision = pending_revision
    before = snapshot(conn, record_id, revision)
    wrapper = failing(conn, lambda sql, params: sql.lstrip().startswith("UPDATE go_fields SET superseded_by"), nth=2)
    with pytest.raises(Injected):
        republish.approve_revision(wrapper, revision, settings, reviewer="second", can_publish=True)
    assert snapshot(conn, record_id, revision) == before


def test_a_successful_approval_changes_everything_together(conn, settings, pending_revision):
    record_id, revision = pending_revision
    approve(conn, settings, revision)
    assert public.get(conn, record_id).amount == 12345.0
    assert public.get(conn, record_id).subject == "A corrected subject for the whole order"
    row = conn.execute("SELECT status, reviewed_by, republished_at FROM go_record_revisions WHERE id = ?", (revision,)).fetchone()
    assert row["status"] == republish.STATUS_REPUBLISHED and row["reviewed_by"] == "second" and row["republished_at"]
    assert conn.execute("SELECT current_version FROM go_records WHERE id = ?", (record_id,)).fetchone()["current_version"] == 2
    assert conn.execute("SELECT count(*) AS n FROM audit_log WHERE action = 'record.republished'").fetchone()["n"] == 1


def test_a_second_approval_of_the_same_revision_is_refused(conn, settings, pending_revision):
    record_id, revision = pending_revision
    approve(conn, settings, revision)
    with pytest.raises(republish.RepublishError, match="not pending"):
        approve(conn, settings, revision)
    assert conn.execute("SELECT count(*) AS n FROM audit_log WHERE action = 'record.republished'").fetchone()["n"] == 1


def test_the_revision_is_locked_while_it_is_approved(conn, settings, pending_revision, monkeypatch):
    record_id, revision = pending_revision
    seen = []
    real = type(conn).execute

    def spy(self, sql, params=None):
        seen.append(sql)
        return real(self, sql, params) if params is not None else real(self, sql)

    monkeypatch.setattr(type(conn), "execute", spy)
    approve(conn, settings, revision)
    assert any("go_record_revisions" in s and "FOR UPDATE" in s for s in seen)


def test_a_change_that_could_not_be_applied_is_refused_before_any_is(conn, settings, ids):
    record_id = ids[0]
    approve_and_publish(conn, record_id, reviewer="first")
    never_read = [never_read_field(conn, record_id)]
    with pytest.raises(republish.RepublishError, match="never read"):
        republish.request_revision(conn, record_id, editor="first",
                                   changes={"subject": "A corrected subject for the whole order", never_read[0]: "x"}, reason="r")
    with pytest.raises(republish.RepublishError, match="not a number"):
        republish.request_revision(conn, record_id, editor="first", changes={"budget": "plenty"}, reason="r")
    with pytest.raises(republish.RepublishError, match="empty"):
        republish.request_revision(conn, record_id, editor="first", changes={"subject": "  "}, reason="r")


def test_a_revision_made_before_the_check_that_cannot_apply_changes_nothing(conn, settings, ids):
    """An older draft (stored before the request-time check) with a bad change."""
    record_id = ids[0]
    approve_and_publish(conn, record_id, reviewer="first")
    never_read = never_read_field(conn, record_id)
    changes = [{"field_name": "subject", "old_value": "x", "new_value": "A corrected subject for the whole order"},
               {"field_name": never_read, "old_value": None, "new_value": "x"}]
    revision = int(conn.execute(
        "INSERT INTO go_record_revisions (record_id, version, status, requested_by, requested_at, reason, changes) "
        "VALUES (?, 2, ?, 'first', '2026-12-16', 'r', ?)", (record_id, republish.STATUS_PENDING_REVIEW, json.dumps(changes))).lastrowid)
    before = snapshot(conn, record_id, revision)
    with pytest.raises(republish.RepublishError, match="never read"):
        approve(conn, settings, revision)
    assert snapshot(conn, record_id, revision) == before


def test_the_web_page_reports_a_failed_approval_and_changes_nothing(app, conn, settings, ids):
    record_id = ids[0]
    approve_and_publish(conn, record_id, reviewer="first")
    never_read = never_read_field(conn, record_id)
    changes = [{"field_name": "subject", "old_value": "x", "new_value": "A corrected subject for the whole order"},
               {"field_name": never_read, "old_value": None, "new_value": "x"}]
    revision = int(conn.execute(
        "INSERT INTO go_record_revisions (record_id, version, status, requested_by, requested_at, reason, changes) "
        "VALUES (?, 2, ?, 'first', '2026-12-16', 'r', ?)", (record_id, republish.STATUS_PENDING_REVIEW, json.dumps(changes))).lastrowid)
    client = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN, "second")
    before = snapshot(conn, record_id, revision)
    response = client.post(f"/records/{record_id}/revisions/{revision}/approve", follow_redirects=False)
    assert response.status_code == 303 and "error=" in response.headers["location"]
    assert "nothing was changed" in unquote(response.headers["location"])
    assert snapshot(conn, record_id, revision) == before


def test_the_requester_cannot_approve_and_a_reviewer_without_publish_cannot(conn, settings, pending_revision):
    record_id, revision = pending_revision
    before = snapshot(conn, record_id, revision)
    with pytest.raises(republish.RepublishError, match="own revision"):
        republish.approve_revision(conn, revision, settings, reviewer="first", can_publish=True)
    with pytest.raises(republish.RepublishPermissionError):
        republish.approve_revision(conn, revision, settings, reviewer="second", can_publish=False)
    assert snapshot(conn, record_id, revision) == before


def test_a_reviewer_role_is_refused_by_the_web_page(app, conn, settings, pending_revision):
    record_id, revision = pending_revision
    client = client_for(app, conn, auth.ROLE_REVIEWER, "second")
    before = snapshot(conn, record_id, revision)
    assert client.post(f"/records/{record_id}/revisions/{revision}/approve", follow_redirects=False).status_code == 403
    assert snapshot(conn, record_id, revision) == before


def test_a_withdrawn_order_is_not_revised_without_the_permission(conn, settings, pending_revision):
    record_id, revision = pending_revision
    record_publication.withdraw(conn, record_id, actor="admin", reason="check")
    with pytest.raises(republish.RepublishPermissionError):
        republish.approve_revision(conn, revision, settings, reviewer="second", can_publish=False)
