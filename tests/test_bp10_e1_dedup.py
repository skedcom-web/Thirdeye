"""BP10 E1: duplicate removal never takes a record a person has worked on, and
removes all or nothing."""

from __future__ import annotations

import re

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import audit, record_publication, review
from goengine.db import utcnow
from goengine.operations import citizen, republish
from goengine.operations import dedup as ops_dedup
from goengine.pipeline import parse_document
from goengine.workbench.app import create_app

CHILD_TABLES = ("go_fields", "go_field_candidates", "go_financial_entries", "go_jurisdiction", "go_references",
                "record_assessments", "record_understanding", "go_record_revisions", "escalations",
                "saved_records", "download_log")


@pytest.fixture
def pair(conn, settings, parsed_documents):
    """(older, newer): two real extractions of one document."""
    document_id = parsed_documents[0]
    older = int(conn.execute("SELECT id FROM go_records WHERE document_id = ?", (document_id,)).fetchone()["id"])
    newer = parse_document(conn, settings, document_id)
    assert newer != older
    return older, newer


def snapshot(conn, record_id):
    """Every row that belongs to one record."""
    out = {"go_records": [tuple(r) for r in conn.execute(
        "SELECT * FROM go_records WHERE id = ?", (record_id,)).fetchall()]}
    for table in CHILD_TABLES:
        order = "record_id" if table in ("saved_records", "record_understanding") else "id"
        out[table] = [tuple(r) for r in conn.execute(
            f"SELECT * FROM {table} WHERE record_id = ? ORDER BY {order}", (record_id,)).fetchall()]
    return out


def exists(conn, record_id):
    return conn.execute("SELECT COUNT(*) AS n FROM go_records WHERE id = ?", (record_id,)).fetchone()["n"] == 1


# -- the two confirmed defects ------------------------------------------------

def test_a_reopened_corrected_record_survives(conn, pair):
    older, _ = pair
    review.approve(conn, older, reviewer="rita", acknowledged=True, reason="checked in test")
    record_publication.reopen_record(conn, older, actor="pria", reason="check again")
    review.correct_field(conn, older, "subject", "Corrected by a person", reviewer="rita")
    before = snapshot(conn, older)

    ops_dedup.run_cleanup(conn, actor="admin")

    assert snapshot(conn, older) == before
    assert conn.execute("SELECT normalized_value FROM go_fields WHERE record_id = ? AND field_name = 'subject'"
                        " AND superseded_by IS NULL", (older,)).fetchone()["normalized_value"] == "Corrected by a person"


def test_a_record_with_a_revision_keeps_every_row(conn, pair):
    older, _ = pair
    approve_and_publish(conn, older, reviewer="rita")
    republish.request_revision(conn, older, editor="rita", changes={"subject": "x"}, reason="typo")
    record_publication.withdraw(conn, older, actor="pria", reason="check again")
    record_publication.reopen_record(conn, older, actor="pria", reason="check again")
    before = snapshot(conn, older)
    assert before["go_fields"] and before["go_record_revisions"]

    ops_dedup.run_cleanup(conn, actor="admin")

    assert snapshot(conn, older) == before


# -- ordinary duplicates ------------------------------------------------------

def test_a_plain_resync_duplicate_is_still_removed(conn, pair):
    older, newer = pair
    kept = snapshot(conn, newer)
    result = ops_dedup.run_cleanup(conn, actor="admin")
    assert result["records_removed"] == 1 and result["documents_cleaned"] == 1
    assert not exists(conn, older) and snapshot(conn, newer) == kept


def test_the_newest_copy_is_kept_when_it_is_the_one_with_work(conn, pair):
    older, newer = pair
    review.correct_field(conn, newer, "subject", "worked on", reviewer="rita")
    ops_dedup.run_cleanup(conn, actor="admin")
    assert not exists(conn, older) and exists(conn, newer)


def test_an_older_record_with_work_is_kept_and_plain_ones_go(conn, settings, pair):
    older, middle = pair
    document_id = conn.execute("SELECT document_id FROM go_records WHERE id = ?", (older,)).fetchone()["document_id"]
    newest = parse_document(conn, settings, document_id)
    review.correct_field(conn, older, "subject", "worked on", reviewer="rita")
    result = ops_dedup.run_cleanup(conn, actor="admin")
    assert result["records_removed"] == 1
    assert exists(conn, older) and not exists(conn, middle) and exists(conn, newest)


def test_an_approved_sibling_is_listed_as_kept(conn, settings, pair):
    older, newer = pair
    document_id = conn.execute("SELECT document_id FROM go_records WHERE id = ?", (older,)).fetchone()["document_id"]
    third = parse_document(conn, settings, document_id)
    review.approve(conn, older, reviewer="rita", acknowledged=True, reason="checked in test")
    records = {r.record_id: r for r in ops_dedup.duplicate_summary(conn)["groups"][0].records}
    assert records[older].outcome == "retain" and records[older].reasons[0] == "It is approved"
    assert records[newer].outcome == "delete" and records[third].outcome == "keep_newest"


# -- each protection on its own -----------------------------------------------

def _field(method):
    def apply(conn, rid):
        conn.execute("UPDATE go_fields SET origin = 'corrected', method = ? WHERE id = "
                     "(SELECT MIN(id) FROM go_fields WHERE record_id = ?)", (method, rid))
    return apply


def _jurisdiction(conn, rid):
    conn.execute("DELETE FROM go_jurisdiction WHERE record_id = ?", (rid,))
    conn.execute("INSERT INTO go_jurisdiction (record_id, jurisdiction_type, method, origin, created_at)"
                 " VALUES (?, 'UNKNOWN', 'human_decision', 'corrected', ?)", (rid, utcnow()))


def _column(assignment):
    def apply(conn, rid):
        conn.execute(f"UPDATE go_records SET {assignment} WHERE id = ?", (rid,))
    return apply


def _audit(action):
    def apply(conn, rid):
        audit.record(conn, action=action, entity_type="go_record", entity_id=rid, actor="somebody")
    return apply


def _revision(conn, rid):
    conn.execute("INSERT INTO go_record_revisions (record_id, version, requested_by, requested_at, reason, changes)"
                 " VALUES (?, 2, 'a', ?, 'r', '[]')", (rid, utcnow()))


def _escalation(conn, rid):
    conn.execute("INSERT INTO escalations (record_id, escalated_by, escalated_at, reason) VALUES (?, 'a', ?, 'r')",
                 (rid, utcnow()))


def _citizen(conn):
    return citizen.register(conn, full_name="A Citizen", email="citizen@example.test", mobile=None,
                            password="testpass123", terms_accepted=True)


def _saved(conn, rid):
    conn.execute("INSERT INTO saved_records (citizen_id, record_id, created_at) VALUES (?, ?, ?)",
                 (_citizen(conn), rid, utcnow()))


def _downloaded(conn, rid):
    conn.execute("INSERT INTO download_log (citizen_id, record_id, format, downloaded_at) VALUES (?, ?, 'pdf', ?)",
                 (_citizen(conn), rid, utcnow()))


PROTECTIONS = {
    "corrected field": _field("human_correction"),
    "accepted value": _field("human_accepted"),
    "field status": _field("human_status"),
    "jurisdiction decision": _jurisdiction,
    "reviewed by": _column("reviewed_by = 'a'"),
    "review note": _column("review_note = 'n'"),
    "published before": _column("published_at = '2026-01-01T00:00:00+00:00'"),
    "published by": _column("published_by = 'a'"),
    "withdrawn": _column("publication_status = 'withdrawn'"),
    "withdrawn at": _column("withdrawn_at = '2026-01-01T00:00:00+00:00'"),
    "later version": _column("current_version = 2"),
    "revision row": _revision,
    "escalation row": _escalation,
    "saved by a citizen": _saved,
    "downloaded": _downloaded,
    **{f"audit {a}": _audit(a) for a in (
        "record.approved", "record.rejected", "record.reopened", "record.published", "record.withdrawn",
        "record.republished", "record.escalated", "record.escalation_resolved", "record.reprocess_requested",
        "field.corrected", "field.accepted", "field.status_set", "jurisdiction.decided", "revision.requested",
        "revision.submitted", "revision.rejected", "record.something_new")},
}


@pytest.mark.parametrize("name", PROTECTIONS)
def test_each_protection_keeps_the_older_copy(conn, pair, name):
    older, newer = pair
    assert ops_dedup.protection_reasons(conn, older) == []
    PROTECTIONS[name](conn, older)
    assert ops_dedup.protection_reasons(conn, older)
    before = snapshot(conn, older)

    summary = ops_dedup.duplicate_summary(conn)
    assert summary["records_removable"] == 0 and summary["records_retained"] == 1
    assert ops_dedup.run_cleanup(conn, actor="admin")["records_removed"] == 0
    assert snapshot(conn, older) == before and exists(conn, newer)


def test_the_systems_own_entries_do_not_protect(conn, pair):
    older, _ = pair
    actions = {r["action"] for r in conn.execute(
        "SELECT action FROM audit_log WHERE entity_type = 'go_record' AND entity_id = ?", (older,)).fetchall()}
    assert actions and actions <= ops_dedup.AUTOMATIC_ACTIONS
    assert ops_dedup.protection_reasons(conn, older) == []


# -- all or nothing -----------------------------------------------------------

def _two_documents(conn, settings, documents):
    for document_id in documents[:2]:
        parse_document(conn, settings, document_id)
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]


def _everything(conn):
    tables = ("go_records", "extractions", "extraction_pages", "go_fields", "go_field_candidates",
              "record_assessments", "go_jurisdiction", "go_references", "go_financial_entries", "audit_log")
    return {t: conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"] for t in tables}


def test_a_failure_halfway_changes_nothing(conn, settings, parsed_documents, monkeypatch):
    ids = _two_documents(conn, settings, parsed_documents)
    before = _everything(conn)
    real, calls = ops_dedup._delete_rows, []

    def fail_on_the_second(c, record_id):
        calls.append(record_id)
        if len(calls) == 2:
            c.execute("DELETE FROM go_fields WHERE record_id = ?", (record_id,))  # half of a removal
            raise RuntimeError("forced")
        real(c, record_id)

    monkeypatch.setattr(ops_dedup, "_delete_rows", fail_on_the_second)
    with pytest.raises(RuntimeError, match="forced"):
        ops_dedup.run_cleanup(conn, actor="admin")
    assert len(calls) == 2 and _everything(conn) == before and all(exists(conn, i) for i in ids)
    assert not conn.in_transaction


def test_a_foreign_key_still_stops_and_undoes_the_removal(conn, pair):
    older, _ = pair
    _escalation(conn, older)
    before = snapshot(conn, older)
    with pytest.raises(Exception):
        with ops_dedup._atomic(conn):
            ops_dedup._delete_rows(conn, older)
    assert snapshot(conn, older) == before


# -- preview, confirmation, permission, audit ---------------------------------

@pytest.fixture
def app(conn, settings, parsed_documents):
    return create_app(settings)


def _admin(app, conn):
    client = TestClient(app)
    login_as(client, conn)
    return client


def _listed(html):
    return [int(x) for x in re.findall(r'name="remove" value="(\d+)"', html)]


def test_preview_and_removal_agree(app, conn, settings, parsed_documents):
    ids = _two_documents(conn, settings, parsed_documents)
    first_older = ids[0]
    review.correct_field(conn, first_older, "subject", "worked on", reviewer="rita")
    client = _admin(app, conn)

    html = client.get("/ops/review/duplicates").text
    planned = _listed(html)
    assert len(planned) == 1 and first_older not in planned
    for text in ("Will be deleted", "Newest copy: kept", "Kept", "A reviewer corrected a field",
                 "verified database backup"):
        assert text in html

    response = client.post("/ops/review/duplicates/cleanup", data={"confirm": "yes", "remove": planned},
                           follow_redirects=False)
    assert "cleaned=1" in response.headers["location"]
    assert [i for i in ids if not exists(conn, i)] == planned
    entry = [e for e in audit.trail(conn, entity_type="document") if e.action == "records.deduplicated"]
    assert len(entry) == 1 and entry[0].actor == "admin" and entry[0].detail["removed"] == planned


def test_the_audit_entry_names_what_was_kept_and_why(conn, settings, pair):
    older, _ = pair
    document_id = conn.execute("SELECT document_id FROM go_records WHERE id = ?", (older,)).fetchone()["document_id"]
    review.correct_field(conn, older, "subject", "worked on", reviewer="rita")
    parse_document(conn, settings, document_id)
    ops_dedup.run_cleanup(conn, actor="admin")
    entry = [e for e in audit.trail(conn, entity_type="document", entity_id=document_id)
             if e.action == "records.deduplicated"][0]
    assert "A reviewer corrected a field" in entry.detail["retained"][str(older)]


def test_a_list_that_changed_after_the_preview_removes_nothing(app, conn, pair):
    older, newer = pair
    client = _admin(app, conn)
    planned = _listed(client.get("/ops/review/duplicates").text)
    assert planned == [older]
    review.correct_field(conn, older, "subject", "worked on meanwhile", reviewer="rita")

    response = client.post("/ops/review/duplicates/cleanup", data={"confirm": "yes", "remove": planned},
                           follow_redirects=False)
    assert response.headers["location"] == "/ops/review/duplicates?changed=1"
    assert "Nothing was removed" in client.get(response.headers["location"]).text
    assert exists(conn, older) and exists(conn, newer)


def test_confirming_without_the_preview_list_removes_nothing(app, conn, pair):
    older, _ = pair
    response = _admin(app, conn).post("/ops/review/duplicates/cleanup", data={"confirm": "yes"},
                                      follow_redirects=False)
    assert response.headers["location"].endswith("changed=1") and exists(conn, older)


def test_a_failed_removal_says_so(app, conn, pair, monkeypatch):
    older, _ = pair
    client = _admin(app, conn)

    def boom(c, record_id):
        raise RuntimeError("forced")

    monkeypatch.setattr(ops_dedup, "_delete_rows", boom)
    response = client.post("/ops/review/duplicates/cleanup", data={"confirm": "yes", "remove": [older]},
                           follow_redirects=False)
    assert response.headers["location"].endswith("failed=1") and exists(conn, older)
    assert "nothing was removed" in client.get(response.headers["location"]).text.lower()


def test_nothing_removable_offers_no_button(app, conn, pair):
    older, _ = pair
    review.correct_field(conn, older, "subject", "worked on", reviewer="rita")
    html = _admin(app, conn).get("/ops/review/duplicates").text
    assert "/ops/review/duplicates/cleanup" not in html and "A reviewer corrected a field" in html


@pytest.mark.parametrize("role", ["reviewer", "auditor", "read_only"])
def test_only_administrators_may_preview_or_remove(app, conn, pair, role):
    older, _ = pair
    client = TestClient(app)
    login_as(client, conn, username=role, role=role)
    assert client.get("/ops/review/duplicates").status_code == 403
    assert client.post("/ops/review/duplicates/cleanup",
                       data={"confirm": "yes", "remove": [older]}).status_code == 403
    assert exists(conn, older)


# -- the other place that removes a record: an OCR recovery sync --------------

@pytest.mark.parametrize("worked_on", [False, True])
def test_ocr_recovery_replaces_only_an_untouched_record(conn, settings, parsed_documents, worked_on):
    from goengine import repository
    from goengine.extraction import ocr as ocr_module
    from goengine.pipeline import ingest_document_bytes

    record = conn.execute("SELECT * FROM go_records WHERE document_id = ?", (parsed_documents[0],)).fetchone()
    old = int(record["id"])
    document = conn.execute("SELECT * FROM documents WHERE id = ?", (record["document_id"],)).fetchone()
    conn.execute("UPDATE extractions SET needs_ocr = 1 WHERE id = ?", (record["extraction_id"],))
    if worked_on:
        review.correct_field(conn, old, "subject", "worked on", reviewer="rita")
    before = snapshot(conn, old)
    text = "G.O.(Ms) No.12 Dated: 01.02.2026 ABSTRACT Health Department - Orders issued."
    recovered = ocr_module.OcrOutput(engine="tesseract", engine_version="5", languages="eng", pages=[
        ocr_module.OcrPageResult(page_number=1, text=text, mean_confidence=0.9)])

    _, new, _ = ingest_document_bytes(
        conn, settings, repository.read_bytes(settings, conn, int(document["id"])),
        source_id=int(document["source_id"]), source_url=document["source_url"], file_name=document["file_name"],
        precomputed_ocr=recovered)

    assert new != old and exists(conn, new)
    if worked_on:
        assert snapshot(conn, old) == before
    else:
        assert not exists(conn, old)
