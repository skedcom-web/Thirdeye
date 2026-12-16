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
            "public": None if shown is None else (shown.subject, shown.amount)}


@pytest.fixture
def pending_revision(conn, ids):
    record_id = ids[0]
    approve_and_publish(conn, record_id, reviewer="first")
    revision = republish.request_revision(
        conn, record_id, editor="first", changes={"subject": "A corrected subject for the whole order", "budget": "12345"},
        reason="typo")
    republish.submit_for_review(conn, revision, editor="first")
    return record_id, revision


OK = {"acknowledged": True, "reason": "checked against the order"}


def approve(conn, settings, revision, **kwargs):
    republish.approve_revision(conn, revision, settings, reviewer="second", can_publish=True, **{**OK, **kwargs})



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
        republish.approve_revision(wrapper, revision, settings, reviewer="second", can_publish=True, **OK)
    assert wrapper.seen == nth
    assert snapshot(conn, record_id, revision) == before
    assert conn.execute("SELECT count(*) AS n FROM audit_log WHERE action = 'record.republished'").fetchone()["n"] == 0


def test_a_failure_after_the_first_change_was_written(conn, settings, pending_revision):
    record_id, revision = pending_revision
    before = snapshot(conn, record_id, revision)
    wrapper = failing(conn, lambda sql, params: sql.lstrip().startswith("UPDATE go_fields SET superseded_by"), nth=2)
    with pytest.raises(Injected):
        republish.approve_revision(wrapper, revision, settings, reviewer="second", can_publish=True, **OK)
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


# --- H1: Accept does not clear a blocker; Override blockers is explicit and recorded -------------------------------
from goengine import overrides  # noqa: E402
from goengine.db import utcnow  # noqa: E402


def make_blocked(conn, record_id):
    """An extracted district that the order does not support, beside two
    named districts: UNSUPPORTED_DISTRICT and DISTRICT_FIELD_INCOMPLETE."""
    old = conn.execute("SELECT id FROM go_fields WHERE record_id = ? AND field_name = 'district' AND superseded_by IS NULL",
                       (record_id,)).fetchone()
    new = conn.execute(
        "INSERT INTO go_fields (record_id, field_name, value, normalized_value, source_page, source_text, confidence, method, "
        "origin, created_at, created_by) VALUES (?, 'district', 'Madurai', 'Madurai', 1, 'Madurai', 0.9, 'regex', 'extracted', ?, 'system')",
        (record_id, utcnow())).lastrowid
    if old is not None:
        conn.execute("UPDATE go_fields SET superseded_by = ? WHERE id = ?", (new, old["id"]))
    conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id IN (SELECT id FROM go_jurisdiction WHERE record_id = ?)",
                 (record_id,))
    jur = conn.execute("SELECT id FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    if jur is None:
        raise AssertionError("the sample order has a jurisdiction row")
    for name in ("Theni", "Salem"):
        conn.execute("INSERT INTO go_jurisdiction_districts (jurisdiction_id, district, source_page, source_text, region) "
                     "VALUES (?, ?, 1, ?, 'body')", (jur["id"], name, name))
    return record_id


def codes_of(conn, record_id):
    r = assessment.readiness(conn, record_id)
    return r["level"], sorted(b["code"] for b in r["blockers"]), r


@pytest.fixture
def blocked(conn, ids):
    record_id = make_blocked(conn, ids[0])
    level, codes, _ = codes_of(conn, record_id)
    assert level == assessment.LEVEL_BLOCKED and {"UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE"} <= set(codes), codes
    return record_id


def selected(conn, record_id, *wanted):
    r = assessment.readiness(conn, record_id)
    return [overrides.key_of(b) for b in r["blockers"] if b["code"] in wanted]


def test_n1_accepting_an_unchanged_value_leaves_the_blockers(conn, blocked):
    """The G4 reproduction: Accept used to turn a blocked record into one that could be approved."""
    review.accept_field(conn, blocked, "district", reviewer="rita")
    level, codes, _ = codes_of(conn, blocked)
    assert level == assessment.LEVEL_BLOCKED and "UNSUPPORTED_DISTRICT" in codes
    with pytest.raises(review.ReviewError, match="cannot be approved"):
        review.approve(conn, blocked, reviewer="rita", acknowledged=True, reason="accepted")
    row = conn.execute("SELECT method, origin FROM go_fields WHERE record_id = ? AND field_name = 'district' "
                       "AND superseded_by IS NULL", (blocked,)).fetchone()
    assert row["method"] == "human_accepted"  # still distinguishable from a real correction


def test_n1_accepting_the_budget_as_well_changes_nothing(conn, blocked):
    for name in ("budget", "district"):
        if conn.execute("SELECT 1 FROM go_fields WHERE record_id = ? AND field_name = ? AND superseded_by IS NULL", (blocked, name)).fetchone():
            review.accept_field(conn, blocked, name, reviewer="rita")
    assert codes_of(conn, blocked)[0] == assessment.LEVEL_BLOCKED


def test_correcting_a_value_resolves_only_what_that_value_supported(conn, blocked):
    review.correct_field(conn, blocked, "district", "Theni", reviewer="rita", source_page=1, source_text="Theni")
    level, codes, _ = codes_of(conn, blocked)
    assert "UNSUPPORTED_DISTRICT" not in codes and "DISTRICT_FIELD_INCOMPLETE" not in codes
    # an unrelated blocker on another field is not cleared by it
    conn.execute("UPDATE go_fields SET source_page = 1 WHERE record_id = ? AND field_name = 'go_number' AND superseded_by IS NULL", (blocked,))
    before = [b for b in assessment.readiness(conn, blocked)["blockers"] if b.get("field") != "district"]
    review.correct_field(conn, blocked, "subject", "A different subject for this order", reviewer="rita", source_page=1)
    assert [b for b in assessment.readiness(conn, blocked)["blockers"] if b.get("field") != "district"] == before


def test_the_message_no_longer_tells_a_reviewer_to_accept_a_blocker(conn, blocked):
    text = " ".join(b["message"] for b in assessment.readiness(conn, blocked)["blockers"])
    assert "or accept" not in text and "human exception" in text


def override(conn, record_id, *wanted, can_publish=True, reason="The order's annexure lists the district", **kw):
    return overrides.override_blockers(conn, record_id, actor="admin", can_publish=can_publish, reason=reason,
                                       selected=selected(conn, record_id, *wanted), confirmed=kw.pop("confirmed", True), **kw)


def test_override_needs_publish_permission(conn, blocked):
    with pytest.raises(overrides.OverridePermissionError):
        override(conn, blocked, "UNSUPPORTED_DISTRICT", can_publish=False)
    assert conn.execute("SELECT count(*) AS n FROM review_overrides").fetchone()["n"] == 0


def test_override_over_the_web_is_refused_to_a_reviewer_and_allowed_to_an_admin(app, conn, blocked):
    form = {"blocker": selected(conn, blocked, "UNSUPPORTED_DISTRICT"), "reason": "why", "confirm": "1"}
    reviewer = client_for(app, conn, auth.ROLE_REVIEWER, "rita")
    assert reviewer.post(f"/records/{blocked}/override", data=form, follow_redirects=False).status_code == 403
    assert conn.execute("SELECT count(*) AS n FROM review_overrides").fetchone()["n"] == 0
    page = reviewer.get(f"/records/{blocked}").text
    assert 'id="override-form"' not in page and "override-needs-publisher" in page
    admin = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN, "admin")
    assert 'id="override-form"' in admin.get(f"/records/{blocked}").text
    assert admin.post(f"/records/{blocked}/override", data=form, follow_redirects=False).status_code == 303
    assert conn.execute("SELECT count(*) AS n FROM review_overrides").fetchone()["n"] == 1


@pytest.mark.parametrize("kw,match", [({"reason": "  "}, "reason"), ({"confirmed": False}, "human exception"),
                                       ({"evidence_quote": "x"}, "page"), ({"evidence_page": 99}, "not in this document")])
def test_an_incomplete_override_is_refused(conn, blocked, kw, match):
    with pytest.raises(overrides.OverrideError, match=match):
        override(conn, blocked, "UNSUPPORTED_DISTRICT", **kw)
    assert conn.execute("SELECT count(*) AS n FROM review_overrides").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM audit_log WHERE action = 'record.blockers_overridden'").fetchone()["n"] == 0


def test_nothing_selected_and_unknown_blockers_are_refused(conn, blocked):
    with pytest.raises(overrides.OverrideError, match="Select"):
        overrides.override_blockers(conn, blocked, actor="admin", can_publish=True, reason="r", selected=[], confirmed=True)
    with pytest.raises(overrides.OverrideError, match="not a blocker"):
        overrides.override_blockers(conn, blocked, actor="admin", can_publish=True, reason="r", selected=["NOT_A_REAL|x"], confirmed=True)


def test_an_evidence_quotation_must_be_on_its_page(conn, blocked):
    with pytest.raises(overrides.OverrideError, match="does not contain"):
        override(conn, blocked, "UNSUPPORTED_DISTRICT", evidence_page=1, evidence_quote="words that are nowhere in the order")


def test_unselected_blockers_stay_active(conn, blocked):
    override(conn, blocked, "UNSUPPORTED_DISTRICT")
    level, codes, r = codes_of(conn, blocked)
    assert level == assessment.LEVEL_BLOCKED and codes == ["DISTRICT_FIELD_INCOMPLETE"]
    assert [b["code"] for b in r["overridden"]] == ["UNSUPPORTED_DISTRICT"]


def test_an_override_makes_it_overridden_never_ready_and_never_changes_a_value(conn, blocked):
    values = [tuple(r) for r in conn.execute("SELECT id, field_name, normalized_value, origin, method, superseded_by FROM go_fields "
                                             "WHERE record_id = ? ORDER BY id", (blocked,)).fetchall()]
    reviews_before = conn.execute("SELECT count(*) AS n FROM fact_reviews").fetchone()["n"]
    override(conn, blocked, "UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE")
    level, codes, r = codes_of(conn, blocked)
    assert level == assessment.LEVEL_OVERRIDDEN and r["label"] == "Overridden \u2014 Human Exception" and codes == []
    assert level != assessment.LEVEL_READY
    assert [tuple(x) for x in conn.execute("SELECT id, field_name, normalized_value, origin, method, superseded_by FROM go_fields "
                                           "WHERE record_id = ? ORDER BY id", (blocked,)).fetchall()] == values
    assert conn.execute("SELECT count(*) AS n FROM fact_reviews").fetchone()["n"] == reviews_before
    assert assessment.bulk_eligibility(conn, blocked)[0] is False


def test_the_override_keeps_the_original_findings_and_audit_reference(conn, blocked):
    override_id = override(conn, blocked, "UNSUPPORTED_DISTRICT", evidence_page=1, evidence_quote="Madurai")
    row = conn.execute("SELECT * FROM review_overrides WHERE id = ?", (override_id,)).fetchone()
    assert {b["code"] for b in json.loads(row["original_blockers"])} >= {"UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE"}
    assert row["overridden_by"] == "admin" and row["decision"] == "OVERRIDDEN" and row["evidence_page"] == 1
    assert row["values_fingerprint"] == overrides.fingerprint(conn, blocked)
    event = conn.execute("SELECT * FROM audit_log WHERE id = ?", (row["audit_id"],)).fetchone()
    assert event["action"] == "record.blockers_overridden" and event["actor"] == "admin"
    assert json.loads(event["detail"])["reason"] == "The order's annexure lists the district"


def test_approving_an_override_needs_an_acknowledgement_and_a_reason_and_is_marked(conn, blocked):
    override(conn, blocked, "UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE")
    with pytest.raises(review.ReviewError, match="human exception"):
        review.approve(conn, blocked, reviewer="rita")
    with pytest.raises(review.ReviewError, match="human exception"):
        review.approve(conn, blocked, reviewer="rita", acknowledged=True)
    review.approve(conn, blocked, reviewer="rita", acknowledged=True, reason="Checked the annexure")
    event = [e for e in audit.trail(conn, entity_type="go_record", entity_id=blocked, limit=500) if e.action == "record.approved"][0]
    assert set(event.detail["overridden_blockers"]) == {"UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE"}
    assert event.detail["readiness"] == assessment.LEVEL_OVERRIDDEN and event.detail["override_ids"]


def test_publication_shows_the_exception_and_still_publishes(conn, blocked):
    override(conn, blocked, "UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE")
    review.approve(conn, blocked, reviewer="rita", acknowledged=True, reason="Checked the annexure")
    e = record_publication.eligibility(conn, blocked)
    assert e["eligible"] and {b["code"] for b in e["overridden"]} == {"UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE"}


def test_the_override_lapses_when_an_assessed_value_changes(conn, blocked):
    override(conn, blocked, "UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE")
    assert codes_of(conn, blocked)[0] == assessment.LEVEL_OVERRIDDEN
    review.correct_field(conn, blocked, "subject", "A different subject for this order", reviewer="rita", source_page=1)
    level, codes, _ = codes_of(conn, blocked)
    assert level == assessment.LEVEL_BLOCKED and set(codes) == {"UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE"}
    history = overrides.history(conn, blocked)
    assert len(history) == 1 and history[0]["current"] is False  # the record of it stays


def test_accepting_does_not_lapse_the_override(conn, blocked):
    override(conn, blocked, "UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE")
    review.accept_field(conn, blocked, "district", reviewer="rita")
    assert codes_of(conn, blocked)[0] == assessment.LEVEL_OVERRIDDEN


def test_a_new_blocker_does_not_inherit_an_earlier_override(conn, blocked):
    override(conn, blocked, "UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE")
    conn.execute("UPDATE go_fields SET source_text = source_text WHERE FALSE")
    # a blocker appears for the same values (the source number now disagrees with the file name)
    conn.execute("UPDATE documents SET file_name = 'GO_99999.pdf' WHERE id = (SELECT document_id FROM go_records WHERE id = ?)", (blocked,))
    level, codes, r = codes_of(conn, blocked)
    assert level == assessment.LEVEL_BLOCKED and "GO_NUMBER_URL_MISMATCH" in codes
    assert {b["code"] for b in r["overridden"]} == {"UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE"}


def test_overrides_are_append_only_and_refused_on_a_published_order(conn, blocked, ids):
    override_id = override(conn, blocked, "UNSUPPORTED_DISTRICT")
    for sql in ("UPDATE review_overrides SET reason = 'x' WHERE id = ?", "DELETE FROM review_overrides WHERE id = ?"):
        with pytest.raises(Exception, match="append-only"):
            conn.execute(sql, (override_id,))
    other = ids[1]
    approve_and_publish(conn, other, reviewer="first")
    with pytest.raises(review.ReviewError):
        overrides.override_blockers(conn, other, actor="admin", can_publish=True, reason="r", selected=["X|"], confirmed=True)


def test_an_override_never_changes_a_decided_order(conn, blocked):
    override(conn, blocked, "UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE")
    review.approve(conn, blocked, reviewer="rita", acknowledged=True, reason="Checked")
    with pytest.raises(review.ReviewError, match="approve|pending|decided|already"):
        override(conn, blocked, "UNSUPPORTED_DISTRICT")


def test_the_record_page_and_queues_show_the_human_exception(app, conn, blocked):
    override(conn, blocked, "UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE")
    admin = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN, "admin")
    page = admin.get(f"/records/{blocked}").text
    assert 'id="human-exception"' in page and "Overridden &mdash; Human Exception" in page and 'id="override-history"' in page
    assert "In force" in page
    review.approve(conn, blocked, reviewer="admin", acknowledged=True, reason="Checked")
    assert "Overridden" in admin.get("/ops/registers?kind=exceptions").text
    queue = admin.get("/ops/review?queue=needs_judgement").text
    assert "Needs Judgement" in queue


def test_the_exception_is_in_the_pending_queue_not_in_ready(conn, blocked):
    from goengine.operations import triage
    override(conn, blocked, "UNSUPPORTED_DISTRICT", "DISTRICT_FIELD_INCOMPLETE")
    rows = {r["record_id"]: r for r in triage._segment_pending_records(conn)}
    assert rows[blocked]["queue"] == triage.QUEUE_NEEDS_JUDGEMENT and rows[blocked]["level"] == assessment.LEVEL_OVERRIDDEN


def test_a_record_with_a_human_exception_is_protected_from_duplicate_removal(conn, blocked):
    from goengine.operations import dedup
    override(conn, blocked, "UNSUPPORTED_DISTRICT")
    assert any("human exception" in r for r in dedup.protection_reasons(conn, blocked))


# --- H3: a revision is checked with the same readiness rule ------------------------------------------------------
def published_with_revision(conn, ids, changes, *, record_id=None):
    record_id = record_id or ids[0]
    approve_and_publish(conn, record_id, reviewer="first")
    revision = republish.request_revision(conn, record_id, editor="first", changes=changes, reason="typo")
    republish.submit_for_review(conn, revision, editor="first")
    return record_id, revision


def test_a_revision_is_assessed_on_the_values_it_would_leave(conn, settings, ids):
    """The readiness is asked of the values the order would have afterwards, not the ones it has now."""
    record_id, revision = published_with_revision(conn, ids, {"subject": "y"})
    now = {w["code"] for w in assessment.readiness(conn, record_id)["warnings"]}
    assert "SUBJECT_SUSPECT" not in now
    before = snapshot(conn, record_id, revision)
    preview = republish.preview_readiness(conn, revision, "second")
    assert "SUBJECT_SUSPECT" in {w["code"] for w in preview["warnings"]}
    assert snapshot(conn, record_id, revision) == before
    with pytest.raises(republish.RepublishError, match="SUBJECT_SUSPECT"):
        approve(conn, settings, revision, acknowledged=False)


def _revision_that_would_block(conn, ids):
    """Published order; the revision names a district the order does not support (after the revision it
    would show a district beside two others)."""
    record_id = ids[0]
    approve_and_publish(conn, record_id, reviewer="first")
    jur = conn.execute("SELECT id FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id = ?", (jur["id"],))
    for name in ("Theni", "Salem"):
        conn.execute("INSERT INTO go_jurisdiction_districts (jurisdiction_id, district, source_page, source_text, region) "
                     "VALUES (?, ?, 1, ?, 'body')", (jur["id"], name, name))
    # the order has its district field already; the revision keeps the district an extracted-looking one
    revision = republish.request_revision(conn, record_id, editor="first", changes={"subject": "A different subject entirely for it"},
                                          reason="typo")
    republish.submit_for_review(conn, revision, editor="first")
    return record_id, revision


def block_after_revision(conn, record_id):
    """Make the result blocked: an extracted district that nothing supports."""
    make_blocked(conn, record_id)


def test_a_blocked_result_is_refused_and_leaves_everything_as_it_was(conn, settings, ids):
    record_id, revision = _revision_that_would_block(conn, ids)
    block_after_revision(conn, record_id)  # a blocker the revision does not touch is still a blocker of the result
    before = snapshot(conn, record_id, revision)
    with pytest.raises(republish.RepublishError, match="would be blocked"):
        approve(conn, settings, revision)
    assert snapshot(conn, record_id, revision) == before
    assert conn.execute("SELECT count(*) AS n FROM audit_log WHERE action = 'record.republished'").fetchone()["n"] == 0


def test_a_blocked_result_needs_an_explicit_human_override(conn, settings, ids):
    record_id, revision = _revision_that_would_block(conn, ids)
    block_after_revision(conn, record_id)
    keys = [overrides.key_of(b) for b in assessment.readiness(conn, record_id)["blockers"]]
    # no permission, no reason, no confirmation: nothing changes
    for bad in ({"selected": keys, "reason": "", "confirmed": True}, {"selected": keys, "reason": "why", "confirmed": False},
                {"selected": [], "reason": "why", "confirmed": True}):
        before = snapshot(conn, record_id, revision)
        with pytest.raises((republish.RepublishError, review.ReviewError)):
            approve(conn, settings, revision, override=bad)
        assert snapshot(conn, record_id, revision) == before
    with pytest.raises(republish.RepublishPermissionError):
        republish.approve_revision(conn, revision, settings, reviewer="second", can_publish=False, **OK,
                                   override={"selected": keys, "reason": "why", "confirmed": True})
    approve(conn, settings, revision, override={"selected": keys, "reason": "The annexure names the district", "confirmed": True})
    event = [e for e in audit.trail(conn, entity_type="go_record", entity_id=record_id, limit=500) if e.action == "record.republished"][0]
    assert event.detail["readiness"] == assessment.LEVEL_OVERRIDDEN and event.detail["override_ids"]
    row = conn.execute("SELECT * FROM review_overrides WHERE record_id = ?", (record_id,)).fetchone()
    assert row["revision_id"] == revision and row["overridden_by"] == "second"
    assert assessment.readiness(conn, record_id)["level"] == assessment.LEVEL_OVERRIDDEN


def test_a_failed_revision_approval_leaves_no_override_behind(conn, settings, ids):
    record_id, revision = _revision_that_would_block(conn, ids)
    block_after_revision(conn, record_id)
    keys = [overrides.key_of(b) for b in assessment.readiness(conn, record_id)["blockers"]]
    wrapper = failing(conn, lambda sql, params: sql.lstrip().startswith("INSERT INTO audit_log") and "record.republished" in str(params))
    before = snapshot(conn, record_id, revision)
    with pytest.raises(Injected):
        republish.approve_revision(wrapper, revision, settings, reviewer="second", can_publish=True, **OK,
                                   override={"selected": keys, "reason": "why", "confirmed": True})
    assert snapshot(conn, record_id, revision) == before
    assert conn.execute("SELECT count(*) AS n FROM review_overrides").fetchone()["n"] == 0
    assert conn.execute("SELECT count(*) AS n FROM audit_log WHERE action = 'record.blockers_overridden'").fetchone()["n"] == 0


def test_warnings_in_the_result_need_an_acknowledgement_and_a_reason(conn, settings, ids):
    record_id, revision = published_with_revision(conn, ids, {"subject": "A corrected subject for the whole order"})
    assert assessment.readiness(conn, record_id)["warnings"], "the sample order carries warnings"
    before = snapshot(conn, record_id, revision)
    for kw in ({}, {"acknowledged": True}, {"reason": "checked"}):
        with pytest.raises(republish.RepublishError, match="Confirm that you have checked"):
            republish.approve_revision(conn, revision, settings, reviewer="second", can_publish=True, **kw)
        assert snapshot(conn, record_id, revision) == before
    approve(conn, settings, revision)
    event = [e for e in audit.trail(conn, entity_type="go_record", entity_id=record_id, limit=500) if e.action == "record.republished"][0]
    assert event.detail["warnings_acknowledged"] and event.detail["reason"] == OK["reason"]


def test_the_preview_applies_nothing(conn, settings, ids):
    record_id, revision = published_with_revision(conn, ids, {"subject": "A corrected subject for the whole order"})
    before = snapshot(conn, record_id, revision)
    preview = republish.preview_readiness(conn, revision, "second")
    assert preview["level"] in (assessment.LEVEL_JUDGEMENT, assessment.LEVEL_READY, assessment.LEVEL_OVERRIDDEN)
    assert snapshot(conn, record_id, revision) == before


def test_the_page_offers_the_revision_check_and_the_override_to_publishers_only(app, conn, settings, ids):
    record_id, revision = _revision_that_would_block(conn, ids)
    block_after_revision(conn, record_id)
    publisher = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN, "second")
    page = publisher.get(f"/records/{record_id}").text
    assert f'id="revision-approve-{revision}"' in page and "would be" in page and "Override blockers for this revision" in page
    reviewer = client_for(app, conn, auth.ROLE_REVIEWER, "rita")
    assert "Override blockers for this revision" not in reviewer.get(f"/records/{record_id}").text


def test_a_withdrawn_order_needs_a_fresh_approval(conn, settings, ids):
    record_id, revision = published_with_revision(conn, ids, {"subject": "A corrected subject for the whole order"})
    record_publication.withdraw(conn, record_id, actor="admin", reason="check")
    before = snapshot(conn, record_id, revision)
    with pytest.raises(republish.RepublishError, match="fresh approval"):
        approve(conn, settings, revision)
    assert snapshot(conn, record_id, revision) == before
    with pytest.raises(republish.RepublishError, match="fresh approval"):
        republish.request_revision(conn, record_id, editor="first", changes={"subject": "x y z"}, reason="r")


def test_the_requester_still_cannot_approve_and_publish_permission_is_still_needed(conn, settings, ids):
    record_id, revision = published_with_revision(conn, ids, {"subject": "A corrected subject for the whole order"})
    with pytest.raises(republish.RepublishError, match="own revision"):
        republish.approve_revision(conn, revision, settings, reviewer="first", can_publish=True, **OK)
    with pytest.raises(republish.RepublishPermissionError):
        republish.approve_revision(conn, revision, settings, reviewer="second", can_publish=False, **OK)
