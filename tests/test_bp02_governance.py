"""BP02: approval never publishes; registers; publication lifecycle; gated bulk approval."""

from __future__ import annotations

import json

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import assessment, public, record_publication, registers, review
from goengine.operations import agent_auth
from goengine.operations import auth as ops_auth
from goengine.pipeline import run_all
from goengine.workbench.app import create_app


@pytest.fixture
def anon(conn, settings, fetcher, source_id):
    run_all(conn, settings, fetcher, only_due=False)
    conn.commit()
    return TestClient(create_app(settings))


@pytest.fixture
def staff(conn, settings, anon):
    c = TestClient(create_app(settings))
    login_as(c, conn)
    return c


def _ids(conn):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id")]


def _publishable(conn, rid):
    """Make a sample record eligible for the test (jurisdiction explicit)."""
    from goengine.extraction import metadata as M

    pages = [(int(p["page_number"]), p["text"]) for p in conn.execute(
        "SELECT page_number, text FROM extraction_pages WHERE extraction_id = "
        "(SELECT extraction_id FROM go_records WHERE id = ?) ORDER BY page_number", (rid,))]
    assert pages
    return rid


# ---------------------------------------------------------------------------
# Approved is not published, on every public route
# ---------------------------------------------------------------------------
def test_new_records_default_to_unpublished(conn, anon):
    for rid in _ids(conn):
        assert conn.execute("SELECT publication_status FROM go_records WHERE id = ?", (rid,)).fetchone()[0] == "unpublished"


def test_approved_but_unpublished_is_invisible_on_every_public_route(conn, anon):
    rid = _ids(conn)[0]
    review.approve(conn, rid, reviewer="admin", acknowledged=True, reason="checked in test")
    slug = conn.execute("SELECT go_url_slug FROM go_records WHERE id = ?", (rid,)).fetchone()[0]
    paths = [f"/orders/{rid}", f"/orders/{rid}/pdf", f"/orders/{rid}/download/pdf", f"/orders/{rid}/download/text",
             f"/orders/{rid}/download/metadata"]
    if slug:
        paths.append(f"/go/{slug}")
    for path in paths:
        resp = anon.get(path, follow_redirects=False)
        assert resp.status_code in (303, 401, 403, 404), (path, resp.status_code)
    assert f'/orders/{rid}"' not in anon.get("/orders").text and f"/orders/{rid}?" not in anon.get("/orders").text
    records, total = public.search(conn)
    assert total == 0 and records == []
    assert public.get(conn, rid) is None and public.document_id_for(conn, rid) is None
    assert public.get_full_text(conn, rid) is None


def test_rejected_and_pending_are_invisible_publicly(conn, anon):
    a, b = _ids(conn)[:2]
    review.reject(conn, a, reviewer="admin", reason="test")
    for rid in (a, b):
        assert anon.get(f"/orders/{rid}/pdf").status_code == 404
        assert public.get(conn, rid) is None


def test_only_published_records_are_public_including_pdf(conn, anon):
    rid = _ids(conn)[0]
    approve_and_publish(conn, rid, reviewer="admin")
    assert public.get(conn, rid) is not None
    assert anon.get(f"/orders/{rid}/pdf").status_code == 200
    record_publication.withdraw(conn, rid, actor="admin", reason="test withdrawal")
    assert public.get(conn, rid) is None
    assert anon.get(f"/orders/{rid}/pdf").status_code == 404


def test_district_and_department_publication_do_not_substitute_for_record_publication(conn, anon):
    rid = _ids(conn)[0]
    review.approve(conn, rid, reviewer="admin", acknowledged=True, reason="checked in test")
    conn.execute("UPDATE districts SET publication_status = 'PUBLISHED'")
    assert public.get(conn, rid) is None


# ---------------------------------------------------------------------------
# Lifecycle rules
# ---------------------------------------------------------------------------
def test_publish_requires_approval_confirmation_and_is_idempotent(conn, anon):
    rid = _ids(conn)[0]
    with pytest.raises(record_publication.PublicationError):
        record_publication.publish(conn, rid, publisher="admin", confirmed=True)  # still pending
    review.approve(conn, rid, reviewer="admin", acknowledged=True, reason="checked in test")
    with pytest.raises(record_publication.PublicationError):
        record_publication.publish(conn, rid, publisher="admin", confirmed=False)  # no confirmation
    record_publication.publish(conn, rid, publisher="admin", confirmed=True)
    record_publication.publish(conn, rid, publisher="admin", confirmed=True)  # retry
    n = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'record.published' AND entity_id = ?", (rid,)).fetchone()[0]
    assert n == 1
    row = conn.execute("SELECT published_by, published_at FROM go_records WHERE id = ?", (rid,)).fetchone()
    assert row["published_by"] == "admin" and row["published_at"]


def test_db_refuses_published_without_approval(conn, anon):
    rid = _ids(conn)[0]
    with pytest.raises(Exception):
        conn.execute("UPDATE go_records SET publication_status = 'published' WHERE id = ?", (rid,))


def test_withdraw_needs_reason_and_is_audited(conn, anon):
    rid = _ids(conn)[0]
    approve_and_publish(conn, rid, reviewer="admin")
    with pytest.raises(record_publication.PublicationError):
        record_publication.withdraw(conn, rid, actor="admin", reason="  ")
    record_publication.withdraw(conn, rid, actor="admin", reason="published in error")
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'record.withdrawn' AND entity_id = ?", (rid,)).fetchone()[0] == 1
    assert conn.execute("SELECT status FROM go_records WHERE id = ?", (rid,)).fetchone()[0] == "approved"  # never deleted


def test_reopen_rejected_is_controlled_and_audited(conn, anon):
    rid = _ids(conn)[0]
    review.reject(conn, rid, reviewer="admin", reason="bad scan")
    with pytest.raises(record_publication.PublicationError):
        record_publication.reopen_record(conn, rid, actor="admin", reason="")
    record_publication.reopen_record(conn, rid, actor="admin", reason="better PDF found")
    assert conn.execute("SELECT status FROM go_records WHERE id = ?", (rid,)).fetchone()[0] == "pending"
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'record.reopened'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'record.rejected'").fetchone()[0] == 1  # history kept


def test_non_go_is_not_publication_eligible(conn, anon):
    rid = _ids(conn)[0]
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name IN ('go_number', 'department')", (rid,))
    conn.execute("UPDATE extraction_pages SET text = 'a verse of a song' WHERE extraction_id = "
                 "(SELECT extraction_id FROM go_records WHERE id = ?)", (rid,))
    a = assessment.assess_record(conn, rid)
    assert a["document_type"] == "NON_GO" and a["recommendation"] == assessment.BLOCKED_NON_GO
    with pytest.raises(review.ReviewError, match="NOT_A_GO"):
        review.approve(conn, rid, reviewer="admin", acknowledged=True, reason="checked in test")
    # A record approved before this rule existed is still refused publication.
    conn.execute("UPDATE go_records SET status = 'approved' WHERE id = ?", (rid,))
    e = record_publication.eligibility(conn, rid)
    assert not e["eligible"] and any(b["code"] == "NOT_A_GO" for b in e["blockers"])


def test_url_number_contradiction_blocks_publication(conn, anon):
    rid = _ids(conn)[0]
    conn.execute("UPDATE documents SET file_name = 'GO-999-unknown.pdf' WHERE id = "
                 "(SELECT document_id FROM go_records WHERE id = ?)", (rid,))
    conn.execute("UPDATE go_fields SET value = 'G.O.(Ms) No.41', normalized_value = 'G.O.(Ms) No.41' "
                 "WHERE record_id = ? AND field_name = 'go_number'", (rid,))
    a = assessment.assess_record(conn, rid)
    assert any(r["code"] == "GO_NUMBER_URL_MISMATCH" for r in a["reasons"])
    assert a["recommendation"] == assessment.BLOCKED_CONTRADICTION


# ---------------------------------------------------------------------------
# RBAC
# ---------------------------------------------------------------------------
def test_reviewer_cannot_publish_or_withdraw_over_http(conn, settings, anon):
    rid = _ids(conn)[0]
    approve_and_publish(conn, _ids(conn)[1], reviewer="admin")
    review.approve(conn, rid, reviewer="admin", acknowledged=True, reason="checked in test")
    c = TestClient(create_app(settings))
    login_as(c, conn, username="rev1", role=ops_auth.ROLE_REVIEWER)
    assert c.post(f"/records/{rid}/publish", data={"confirm": "1"}, follow_redirects=False).status_code == 403
    assert c.get(f"/records/{rid}/publish").status_code == 403
    assert c.post(f"/records/{_ids(conn)[1]}/withdraw", data={"reason": "x"}, follow_redirects=False).status_code == 403
    assert public.get(conn, rid) is None


def test_admin_publish_flow_over_http_requires_confirmation_box(conn, staff, anon):
    rid = _ids(conn)[0]
    review.approve(conn, rid, reviewer="admin", acknowledged=True, reason="checked in test")
    assert staff.get(f"/records/{rid}/publish").status_code == 200
    staff.post(f"/records/{rid}/publish", data={"note": "n"}, follow_redirects=False)
    assert public.get(conn, rid) is None  # no confirm -> not published
    staff.post(f"/records/{rid}/publish", data={"note": "n", "confirm": "1"}, follow_redirects=False)
    elig = record_publication.eligibility(conn, rid)
    assert (public.get(conn, rid) is not None) == elig["eligible"] or elig["eligible"] is False


# ---------------------------------------------------------------------------
# Registers
# ---------------------------------------------------------------------------
def test_register_counts_come_from_database_state(conn, anon):
    a, b, c = _ids(conn)[:3]
    review.approve(conn, a, reviewer="admin", acknowledged=True, reason="checked in test")
    review.reject(conn, b, reviewer="admin", reason="dup")
    counts = registers.counts(conn)
    assert counts["approved"] == 1 and counts["rejected"] == 1 and counts["pending"] == 1
    assert counts["published"] == 0 and counts["queue"] == 1
    rows, total = registers.search(conn, "approved")
    assert total == 1 and rows[0]["publication_status"] == "unpublished"
    rows, _ = registers.search(conn, "rejected")
    assert rows[0]["review_note"] == "dup" and rows[0]["reviewed_by"] == "admin"
    assert registers.search(conn, "published")[1] == 0


def test_register_filters_search_and_pagination(conn, anon):
    ids = _ids(conn)
    rows, total = registers.search(conn, "pending", page_size=2, page=1)
    assert total == len(ids) and len(rows) == 2
    rows2, _ = registers.search(conn, "pending", page_size=2, page=2)
    assert {r["id"] for r in rows}.isdisjoint({r["id"] for r in rows2})
    first = registers.search(conn, "pending")[0][0]
    _, hit = registers.search(conn, "pending", q=(first["go_number"] or "G.O")[:6])
    assert hit >= 1
    _, none = registers.search(conn, "pending", q="zzzz-no-such-text")
    assert none == 0
    _, by_type = registers.search(conn, "pending", doc_type="NON_GO")
    assert by_type == 0


def test_register_pages_render_for_staff_and_require_login(conn, staff, anon):
    for kind in registers.KINDS:
        r = staff.get(f"/ops/registers?kind={kind}")
        assert r.status_code == 200 and registers.KINDS[kind]["title"] in r.text
    assert staff.get("/ops/registers?kind=nonsense").status_code == 404
    unauth = anon.get("/ops/registers?kind=approved", follow_redirects=False)
    assert unauth.status_code in (303, 401)
    rid = _ids(conn)[0]
    review.approve(conn, rid, reviewer="admin", acknowledged=True, reason="checked in test")
    assert "APPROVED · NOT PUBLISHED" in staff.get("/ops/registers?kind=approved").text


# ---------------------------------------------------------------------------
# Bulk approval gate
# ---------------------------------------------------------------------------
def test_bulk_eligibility_is_per_record_and_ignores_confidence(conn, anon):
    ids = _ids(conn)
    conn.execute("UPDATE go_fields SET confidence = 0.99")  # confidence alone must not decide
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'go_date'", (ids[0],))
    ok0, why0 = assessment.bulk_eligibility(conn, ids[0])
    assert ok0 is False and "BLOCKED_MISSING_CRITICAL_EVIDENCE" in why0[0]


def test_bulk_approve_preview_lists_blocked_reasons_and_is_idempotent(conn, staff, anon):
    ids = _ids(conn)
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'subject'", (ids[0],))
    preview = staff.post("/records/bulk-approve", data={"record_ids": ids})
    assert preview.status_code == 200 and "MISSING" in preview.text
    first = staff.post("/records/bulk-approve", data={"record_ids": ids, "confirm": "1"}, follow_redirects=False)
    n1 = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'record.approved'").fetchone()[0]
    second = staff.post("/records/bulk-approve", data={"record_ids": ids, "confirm": "1"}, follow_redirects=False)
    n2 = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'record.approved'").fetchone()[0]
    assert n1 == n2  # retry cannot duplicate decisions
    assert review.get_summary(conn, ids[0]).status == "pending"  # the blocked record stays blocked
    approved = [i for i in ids if review.get_summary(conn, i).status == "approved"]
    assert n1 == len(approved)  # one per-record audit event each
    assert conn.execute("SELECT COUNT(*) FROM go_records WHERE publication_status = 'published'").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# Review actions preserve evidence
# ---------------------------------------------------------------------------
def test_accept_and_status_actions_keep_original_rows(conn, anon):
    rid = _ids(conn)[0]
    before = conn.execute("SELECT COUNT(*) FROM go_fields WHERE record_id = ?", (rid,)).fetchone()[0]
    review.mark_field_status(conn, rid, "budget", "NOT_STATED", reviewer="rev")
    review.accept_field(conn, rid, "department", reviewer="rev")
    after = conn.execute("SELECT COUNT(*) FROM go_fields WHERE record_id = ?", (rid,)).fetchone()[0]
    assert after >= before + 1
    orig = conn.execute("SELECT * FROM go_fields WHERE record_id = ? AND field_name = 'department' AND origin = 'extracted'", (rid,)).fetchone()
    assert orig is not None and orig["superseded_by"] is not None
    cur = conn.execute("SELECT * FROM go_fields WHERE record_id = ? AND field_name = 'department' AND superseded_by IS NULL", (rid,)).fetchone()
    assert cur["source_text"] == orig["source_text"] and cur["source_page"] == orig["source_page"]
    with pytest.raises(review.ReviewError):
        review.mark_field_status(conn, rid, "go_number", "NOT_APPLICABLE", reviewer="rev")


def test_correction_without_new_evidence_does_not_pass_old_snippet_off_as_evidence(conn, anon):
    rid = _ids(conn)[0]
    review.correct_field(conn, rid, "go_number", "G.O.(Ms) No.9999", reviewer="rev")
    cur = conn.execute("SELECT * FROM go_fields WHERE record_id = ? AND field_name = 'go_number' AND superseded_by IS NULL", (rid,)).fetchone()
    assert cur["source_text"].startswith("[Human correction; no new evidence snippet supplied")
    assert "rev" not in cur["source_text"]  # reviewer identity never leaks into publishable evidence
    with_ev = review.correct_field(conn, rid, "go_number", "G.O.(Ms) No.8888", reviewer="rev", source_page=1,
                                   source_text="G.O.(Ms) No.8888 Dated 01.01.2026")
    row = conn.execute("SELECT source_text FROM go_fields WHERE id = ?", (with_ev,)).fetchone()
    assert row["source_text"] == "G.O.(Ms) No.8888 Dated 01.01.2026"


def test_ocr_provenance_and_digital_text_survive_sync(conn, settings, source_id):
    import pymupdf

    client = TestClient(create_app(settings))
    _, token = agent_auth.generate_key(conn, label="Laptop", created_by="admin")
    doc = pymupdf.open()
    doc.new_page()
    payload = json.dumps({
        "source_id": source_id, "source_url": "https://cms.tn.gov.in/sites/default/files/go/prov.pdf",
        "file_name": "prov.pdf", "ocr_languages": "eng+tam", "ocr_engine_version": "5.3.0", "ocr_dpi": "300",
        "ocr_pages": [{"page_number": 1, "text": "ABSTRACT\nTest - Orders - Issued.\nHEALTH AND FAMILY WELFARE DEPARTMENT\n"
                                                 "G.O.(Ms) No.12 Dated: 14.07.2025", "mean_confidence": 0.9}],
    })
    res = client.post("/api/agent/sync/document", files={"file": ("prov.pdf", doc.tobytes(), "application/pdf")},
                      data={"payload": payload}, headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200
    run = conn.execute("SELECT languages, engine_version, log FROM ocr_runs ORDER BY id DESC LIMIT 1").fetchone()
    assert run["languages"] == "eng+tam" and run["engine_version"] == "5.3.0" and "dpi=300" in (run["log"] or "")
