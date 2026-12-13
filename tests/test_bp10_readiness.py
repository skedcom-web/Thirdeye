"""BP10 C: one readiness rule, computed fresh, for the queue, the record page,
single and bulk approval, the command line and publication."""

from __future__ import annotations

import argparse
import inspect
import re
import time

import pytest
from conftest import login_as
from fastapi.testclient import TestClient

from goengine import assessment, audit, cli, record_publication, registers, review
from goengine.operations import auth, triage
from goengine.workbench.app import create_app


@pytest.fixture
def app(conn, settings, parsed_documents):
    return create_app(settings)


@pytest.fixture
def levels(conn, app):
    """One record of each level. The samples give one warning record and two
    clean ones; one clean one is then made blocked."""
    ids = [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'subject'", (ids[2],))
    out = {"judgement": ids[0], "ready": ids[1], "blocked": ids[2]}
    for level, record_id in out.items():
        assert assessment.readiness(conn, record_id)["level"] == level
    return out


@pytest.fixture
def client(app, conn):
    c = TestClient(app)
    login_as(c, conn)
    return c


def status(conn, record_id):
    return conn.execute("SELECT status FROM go_records WHERE id = ?", (record_id,)).fetchone()["status"]


def approvals(conn, record_id):
    return [e for e in audit.trail(conn, entity_type="go_record", entity_id=record_id)
            if e.action == "record.approved"]


ACK = {"acknowledge": "1", "reason": "read page 1; the number is right"}
QUEUE_FOR = {"ready": "ready_for_approval", "judgement": "needs_judgement", "blocked": "needs_correction"}


def test_every_path_agrees_on_each_level(conn, client, levels):
    for level, record_id in levels.items():
        page = client.get(f"/records/{record_id}").text
        assert (f'action="/records/{record_id}/approve"' in page) == (level != "blocked")
        assert ('name="acknowledge"' in page) == (level == "judgement")
        assert ('id="approval-blocked"' in page) == (level == "blocked")
        assert assessment.bulk_eligibility(conn, record_id)[0] == (level == "ready")
        for queue_level, queue in QUEUE_FOR.items():
            listed = [r["record_id"] for r in triage.records_in_queue(conn, queue)]
            assert (record_id in listed) == (queue_level == level), (level, queue)


def test_everything_listed_as_ready_is_accepted_by_bulk_approval(conn, client, levels):
    ready = [r["record_id"] for r in triage.records_in_queue(conn, "ready_for_approval")]
    response = client.post("/records/bulk-approve", data={"record_ids": ready, "confirm": "1"},
                           follow_redirects=False)
    assert f"bulk_approved={len(ready)}&bulk_skipped=0" in response.headers["location"]
    assert approvals(conn, ready[0])[0].detail["readiness"] == "ready"


def test_bulk_approves_neither_warnings_nor_blockers(conn, client, levels):
    chosen = [levels["judgement"], levels["blocked"]]
    response = client.post("/records/bulk-approve", data={"record_ids": chosen, "confirm": "1", **ACK},
                           follow_redirects=False)
    assert "bulk_approved=0&bulk_skipped=2" in response.headers["location"]
    assert [status(conn, i) for i in chosen] == ["pending", "pending"]


def _cli(monkeypatch, settings, record_id, acknowledge, reason):
    monkeypatch.setattr(cli, "_settings", lambda args: settings)
    return cli.cmd_approve(argparse.Namespace(record_id=record_id, reviewer="cli", note=None,
                                              acknowledge_warnings=acknowledge, reason=reason))


def test_a_blocked_record_is_refused_everywhere(conn, client, settings, levels, monkeypatch):
    record_id = levels["blocked"]
    before = conn.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"]
    with pytest.raises(review.ReviewError, match="MISSING_CRITICAL_FIELD"):
        review.approve(conn, record_id, reviewer="x", acknowledged=True, reason="please")
    for form in ({}, ACK, {"override": "1", **ACK}):
        response = client.post(f"/records/{record_id}/approve", data=form, follow_redirects=False)
        assert "error=" in response.headers["location"]
    assert _cli(monkeypatch, settings, record_id, True, "please") == 2
    assert status(conn, record_id) == "pending"
    assert conn.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"] == before  # nothing was written


@pytest.mark.parametrize("form", [{}, {"acknowledge": "1"}, {"reason": "r"}, {"acknowledge": "1", "reason": "   "}])
def test_a_warning_needs_both_the_tick_and_a_reason(conn, client, levels, form):
    record_id = levels["judgement"]
    response = client.post(f"/records/{record_id}/approve", data=form, follow_redirects=False)
    assert "error=" in response.headers["location"] and status(conn, record_id) == "pending"


def test_the_acknowledged_warnings_and_reason_are_audited(conn, client, levels):
    record_id = levels["judgement"]
    client.post(f"/records/{record_id}/approve", data=ACK)
    entry = approvals(conn, record_id)[0]
    assert entry.detail["readiness"] == "judgement" and entry.detail["reason"] == ACK["reason"]
    assert entry.detail["warnings_acknowledged"] == ["EVIDENCE_NOT_SUPPORTING"]
    assert conn.execute("SELECT review_note FROM go_records WHERE id = ?", (record_id,)).fetchone()["review_note"] \
        == ACK["reason"]


def test_the_command_line_follows_the_same_rule(conn, settings, levels, monkeypatch):
    record_id = levels["judgement"]
    assert _cli(monkeypatch, settings, record_id, False, None) == 2
    assert _cli(monkeypatch, settings, record_id, True, "checked") == 0
    assert status(conn, record_id) == "approved"


def test_no_override_remains(client, levels):
    assert "allow_missing_fields" not in inspect.signature(review.approve).parameters
    text = inspect.getsource(cli)
    assert "--allow-missing" not in text and "allow_missing" not in text
    for url in ("/ops/metadata-workbench", f"/records/{levels['blocked']}"):
        page = client.get(url).text
        assert "Approve Anyway" not in page and 'name="override"' not in page


def test_a_correction_changes_the_level_at_once_whatever_is_stored(conn, client, levels):
    record_id = levels["blocked"]
    conn.execute("UPDATE record_assessments SET recommendation = 'READY_FOR_REVIEW', reasons = '[]'"
                 " WHERE record_id = ?", (record_id,))  # a stale, rosy stored row
    assert assessment.readiness(conn, record_id)["level"] == "blocked"
    assert not assessment.bulk_eligibility(conn, record_id)[0]
    with pytest.raises(review.ReviewError):
        review.approve(conn, record_id, reviewer="x", acknowledged=True, reason="r")
    review.correct_field(conn, record_id, "subject", "Supply of hospital beds to the district hospital",
                         reviewer="x", source_page=1)
    assert assessment.readiness(conn, record_id)["level"] != "blocked"


def test_needs_attention_is_decided_from_the_record_as_it_is(conn, client, levels):
    conn.execute("UPDATE record_assessments SET recommendation = 'READY_FOR_REVIEW', reasons = '[]'")
    rows, total = registers.search(conn, "exceptions")
    assert {r["id"] for r in rows} == {levels["judgement"], levels["blocked"]} and total == 2
    assert registers.counts(conn)["exceptions"] == 2
    assert all(r["recommendation"] != "READY_FOR_REVIEW" for r in rows)


def test_publication_refuses_the_same_blockers(conn, levels):
    for record_id in levels.values():
        conn.execute("UPDATE go_records SET status = 'approved' WHERE id = ?", (record_id,))
        ready = assessment.readiness(conn, record_id)
        eligibility = record_publication.eligibility(conn, record_id)
        assert [b["code"] for b in eligibility["blockers"]] == [b["code"] for b in ready["blockers"]]
        assert eligibility["eligible"] == (ready["level"] != "blocked")


@pytest.mark.parametrize("role", [auth.ROLE_AUDITOR, auth.ROLE_READ_ONLY])
def test_viewers_see_the_findings_without_buttons(app, conn, levels, role):
    viewer = TestClient(app)
    login_as(viewer, conn, username=role, role=role)
    for record_id in levels.values():
        page = viewer.get(f"/records/{record_id}").text
        assert f'action="/records/{record_id}/approve"' not in page
        assert viewer.post(f"/records/{record_id}/approve", data=ACK).status_code == 403


def test_the_queue_page_stays_quick_with_500_pending_records(conn, client, levels):
    source = conn.execute("SELECT * FROM go_records WHERE id = ?", (levels["ready"],)).fetchone()
    for n in range(497):
        new = conn.execute(
            "INSERT INTO go_records (extraction_id, document_id, source_id, extractor_version, status, created_at)"
            " VALUES (?, ?, ?, ?, 'pending', ?)",
            (source["extraction_id"], source["document_id"], source["source_id"], f"perf{n}", source["created_at"]))
        conn.execute(
            "INSERT INTO go_fields (record_id, field_name, value, normalized_value, source_page, source_text,"
            " confidence, method, created_at) SELECT ?, field_name, value, normalized_value, source_page,"
            " source_text, confidence, method, created_at FROM go_fields WHERE record_id = ?",
            (int(new.lastrowid), levels["ready"]))
    for url in ("/ops/review", "/ops/review?queue=ready_for_approval", "/ops/review/dashboard",
                "/ops/registers?kind=all"):
        started = time.perf_counter()
        assert client.get(url).status_code == 200
        seconds = time.perf_counter() - started
        print(f"PERF {url} {seconds:.2f}s")
        assert seconds < 20, url  # generous ceiling; the measured figure is reported
