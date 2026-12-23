"""Detects, and can remove, duplicate PENDING go_records for the same
document -- the fingerprint left behind by retrying a sync before
pipeline.ingest_document_bytes was fixed to stop re-parsing unchanged
content (see that module's docstring).

BP10 E1: "pending" alone does not make a record disposable. A re-opened,
corrected or revised record is pending too. A record is removed only if no
person has left any trace on it (see protection_reasons), and a cleanup is
one transaction: all of it happens or none of it does.

find_duplicate_pending_records/duplicate_summary are read-only reporting.
run_cleanup is the deliberate, separate action that actually removes
records -- it never runs implicitly.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field

from .. import audit
from ..db import utcnow

DELETE, KEEP_NEWEST, RETAIN = "delete", "keep_newest", "retain"

# Audit entries the software writes by itself. Any other entry on a record is
# something a person did, including actions added after this was written.
AUTOMATIC_ACTIONS = frozenset({"metadata.extracted", "record.assessed", "facts.read", "facts.failed", "automation.failed"})

_CORRECTED = "A reviewer corrected a field"
_ACCEPTED = "A reviewer accepted a value"
_FIELD_STATUS = "A reviewer set a field's status"
_JURISDICTION = "A reviewer decided where the order applies"
_DECIDED = "It has been approved or rejected before"
_REOPENED = "It was re-opened"
_PUBLISHED = "It has been published or withdrawn"
_REVISION = "It has a revision"
_ESCALATED = "It has been escalated"
_SAVED = "A citizen saved it"
_DOWNLOADED = "It has been downloaded"
_FACT_REVIEWED = "A reviewer decided on one of its facts"
_OVERRIDDEN = "A human exception was recorded for it"
REREAD = "It was re-read with a newer extraction engine"
# V008: facts accepted by the system under the automation policy. Kept (an
# acceptance is never deleted, nor is its fact), so the record is never removed
# as a duplicate; a re-read may still replace its reading, since no person decided.
AUTO_ACCEPTED = "Facts were accepted automatically under the automation policy"

_ACTION_REASONS = {
    "field.corrected": _CORRECTED, "field.accepted": _ACCEPTED, "field.status_set": _FIELD_STATUS,
    "jurisdiction.decided": _JURISDICTION, "record.approved": _DECIDED, "record.rejected": _DECIDED,
    "record.reopened": _REOPENED, "record.published": _PUBLISHED, "record.withdrawn": _PUBLISHED,
    "record.republished": _PUBLISHED, "revision.requested": _REVISION, "revision.submitted": _REVISION,
    "revision.rejected": _REVISION, "record.escalated": _ESCALATED, "record.escalation_resolved": _ESCALATED,
    "record.reprocess_requested": "Someone asked for it to be reprocessed",
    "fact.confirmed": _FACT_REVIEWED, "fact.corrected": _FACT_REVIEWED, "fact.rejected": _FACT_REVIEWED,
    "fact.unresolved": _FACT_REVIEWED, "fact.added": _FACT_REVIEWED, "record.blockers_overridden": _OVERRIDDEN,
    "record.reread": REREAD, "record.reread.replaced": REREAD,
    "fact.auto_accepted": AUTO_ACCEPTED,
}


class DuplicatesChanged(ValueError):
    """What would be removed is no longer what was shown for confirmation."""


def protection_reasons(conn: sqlite3.Connection, record_id: int) -> list[str]:
    """Why this record must never be removed; empty only for an untouched
    machine extraction."""
    record = conn.execute("SELECT * FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if record is None:
        return []
    found: list[str] = []
    if record["status"] != "pending":
        found.append(f"It is {record['status']}")
    for row in conn.execute(
        "SELECT DISTINCT method FROM go_fields WHERE record_id = ? AND origin = 'corrected'", (record_id,)
    ).fetchall():
        found.append({"human_accepted": _ACCEPTED, "human_status": _FIELD_STATUS}.get(row["method"], _CORRECTED))
    if record["reviewed_by"] or record["reviewed_at"] or record["review_note"]:
        found.append(_DECIDED)
    if (record["publication_status"] != "unpublished" or record["published_at"] or record["published_by"]
            or record["withdrawn_at"] or record["withdrawn_by"]):
        found.append(_PUBLISHED)
    if int(record["current_version"] or 1) > 1:
        found.append(_REVISION)
    for reason, sql in (
        (_JURISDICTION, "SELECT 1 FROM go_jurisdiction WHERE record_id = ? AND origin = 'corrected'"),
        (_REVISION, "SELECT 1 FROM go_record_revisions WHERE record_id = ?"),
        (_ESCALATED, "SELECT 1 FROM escalations WHERE record_id = ?"),
        (_SAVED, "SELECT 1 FROM saved_records WHERE record_id = ?"),
        (_DOWNLOADED, "SELECT 1 FROM download_log WHERE record_id = ?"),
        (_FACT_REVIEWED, "SELECT 1 FROM fact_reviews WHERE record_id = ?"),
        (_OVERRIDDEN, "SELECT 1 FROM review_overrides WHERE record_id = ?"),
    ):
        if conn.execute(sql + " LIMIT 1", (record_id,)).fetchone() is not None:
            found.append(reason)
    for row in conn.execute(
        "SELECT DISTINCT action FROM audit_log WHERE entity_type = 'go_record' AND entity_id = ? ORDER BY action",
        (record_id,),
    ).fetchall():
        action = row["action"]
        if action not in AUTOMATIC_ACTIONS:
            found.append(_ACTION_REASONS.get(action, f"A person's action is recorded on it ({action})"))
    return list(dict.fromkeys(found))


@dataclass(frozen=True)
class RecordPlan:
    record_id: int
    status: str
    created_at: str
    outcome: str  # DELETE, KEEP_NEWEST or RETAIN
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class DuplicateGroup:
    document_id: int
    file_name: str
    source_name: str
    department_bucket: str | None
    record_ids: list[int]  # oldest first
    keep_id: int  # the newest -- what a cleanup would keep
    records: list[RecordPlan] = field(default_factory=list)  # every record of the document

    @property
    def removable_ids(self) -> list[int]:
        return [r.record_id for r in self.records if r.outcome == DELETE]


def find_duplicate_pending_records(conn: sqlite3.Connection) -> list[DuplicateGroup]:
    """One entry per document that currently has more than one 'pending'
    go_records row, with what a cleanup would do to each of the document's
    records. This is the one place that decides, for the preview and for the
    removal alike."""
    rows = conn.execute(
        """
        SELECT r.document_id, MIN(d.file_name) AS file_name, MIN(s.name) AS source_name,
               MIN(dc.department_bucket) AS department_bucket,
               string_agg(r.id::text, ',') AS record_ids
          FROM go_records r
          JOIN documents d ON d.id = r.document_id
          JOIN sources s ON s.id = r.source_id
          LEFT JOIN document_categories dc ON dc.document_id = r.document_id
         WHERE r.status = 'pending'
         GROUP BY r.document_id
        HAVING COUNT(*) > 1
         ORDER BY COUNT(*) DESC
        """
    ).fetchall()
    groups = []
    for row in rows:
        ids = sorted(int(x) for x in row["record_ids"].split(","))
        groups.append(
            DuplicateGroup(
                document_id=int(row["document_id"]),
                file_name=row["file_name"],
                source_name=row["source_name"],
                department_bucket=row["department_bucket"],
                record_ids=ids,
                keep_id=ids[-1],
                records=_plan(conn, int(row["document_id"]), ids[-1]),
            )
        )
    return groups


def _plan(conn: sqlite3.Connection, document_id: int, keep_id: int) -> list[RecordPlan]:
    plans = []
    for row in conn.execute(
        "SELECT id, status, created_at FROM go_records WHERE document_id = ? ORDER BY id", (document_id,)
    ).fetchall():
        record_id = int(row["id"])
        reasons = protection_reasons(conn, record_id)
        outcome = KEEP_NEWEST if record_id == keep_id else (RETAIN if reasons else DELETE)
        plans.append(RecordPlan(record_id, row["status"], str(row["created_at"]), outcome, reasons))
    return plans


def duplicate_summary(conn: sqlite3.Connection) -> dict:
    groups = find_duplicate_pending_records(conn)
    by_department: dict[str, int] = {}
    for g in groups:
        if g.removable_ids:
            key = g.department_bucket or "uncategorized"
            by_department[key] = by_department.get(key, 0) + len(g.removable_ids)
    return {
        "documents_with_duplicates": len(groups),
        "records_removable": sum(len(g.removable_ids) for g in groups),
        "records_retained": sum(1 for g in groups for r in g.records if r.outcome == RETAIN),
        "removable_ids": [i for g in groups for i in g.removable_ids],
        "by_department": by_department,
        "groups": groups,
    }


@contextmanager
def _atomic(conn: sqlite3.Connection):
    """One transaction, or a savepoint inside the caller's."""
    begin, commit, undo = ("SAVEPOINT dedup", "RELEASE SAVEPOINT dedup", "ROLLBACK TO SAVEPOINT dedup") \
        if conn.in_transaction else ("BEGIN", "COMMIT", "ROLLBACK")
    conn.execute(begin)
    try:
        yield
    except BaseException:
        conn.execute(undo)
        raise
    conn.execute(commit)


def delete_record_and_its_extraction(conn: sqlite3.Connection, record_id: int) -> list[str]:
    """Removes one untouched record, all or nothing. A record a person has
    worked on is left alone and the reasons are returned."""
    with _atomic(conn):
        conn.execute("SELECT id FROM go_records WHERE id = ? FOR UPDATE", (record_id,))
        reasons = protection_reasons(conn, record_id)
        if not reasons:
            _delete_rows(conn, record_id)
    return reasons


def _delete_rows(conn: sqlite3.Connection, record_id: int) -> None:
    """Removes one go_records row and the machine-made rows that hang off it or
    its extraction, in FK-safe order; call it inside a transaction. Rows a
    person makes (escalations, revisions, saves, downloads) are deliberately
    not deleted: if one exists, the foreign key stops the whole removal.
    agent_sync_log is history: its go_record_id is nulled so it does not
    dangle."""
    row = conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if row is None:
        return
    extraction_id = int(row["extraction_id"])

    conn.execute("UPDATE agent_sync_log SET go_record_id = NULL WHERE go_record_id = ?", (record_id,))
    conn.execute("DELETE FROM go_field_candidates WHERE record_id = ?", (record_id,))
    conn.execute("DELETE FROM go_fields WHERE record_id = ?", (record_id,))
    for table in ("record_assessments", "go_references", "go_financial_entries"):
        conn.execute(f"DELETE FROM {table} WHERE record_id = ?", (record_id,))
    conn.execute("DELETE FROM go_jurisdiction WHERE record_id = ?", (record_id,))  # districts cascade
    conn.execute("DELETE FROM go_records WHERE id = ?", (record_id,))

    # Only remove the extraction (and its OCR/page data) if nothing else
    # still points at it -- true for every real resync duplicate (each
    # retry created its own fresh extraction row), but checked rather than
    # assumed before deleting anything shared.
    still_used = conn.execute(
        "SELECT 1 FROM go_records WHERE extraction_id = ? LIMIT 1", (extraction_id,)
    ).fetchone()
    if still_used is None:
        conn.execute(
            "DELETE FROM ocr_pages WHERE ocr_run_id IN (SELECT id FROM ocr_runs WHERE extraction_id = ?)",
            (extraction_id,),
        )
        conn.execute("DELETE FROM ocr_runs WHERE extraction_id = ?", (extraction_id,))
        conn.execute("DELETE FROM extraction_pages WHERE extraction_id = ?", (extraction_id,))
        conn.execute("DELETE FROM extractions WHERE id = ?", (extraction_id,))


def run_cleanup(conn: sqlite3.Connection, *, actor: str, expected: set[int] | None = None) -> dict:
    """Removes every duplicate that no person has touched, keeping the newest
    per document, in one transaction. `expected` is the list the user
    confirmed: if the records to remove are no longer those, nothing happens.
    Safe to run more than once. One audit entry per cleaned document names
    what was removed, what was kept and why."""
    documents_cleaned = 0
    records_removed = 0
    with _atomic(conn):
        # Locked first, so nothing can be attached to these records between
        # deciding and removing.
        conn.execute(
            "SELECT id FROM go_records WHERE document_id IN (SELECT document_id FROM go_records "
            "WHERE status = 'pending' GROUP BY document_id HAVING COUNT(*) > 1) ORDER BY id FOR UPDATE")
        groups = find_duplicate_pending_records(conn)
        if expected is not None and {i for g in groups for i in g.removable_ids} != set(expected):
            raise DuplicatesChanged("the duplicate list changed after it was shown")
        for g in groups:
            if not g.removable_ids:
                continue
            for record_id in g.removable_ids:
                _delete_rows(conn, record_id)
            audit.record(
                conn, action="records.deduplicated", entity_type="document", entity_id=g.document_id,
                actor=actor, detail={
                    "kept": g.keep_id, "removed": g.removable_ids, "file_name": g.file_name,
                    "retained": {str(r.record_id): r.reasons for r in g.records if r.outcome == RETAIN},
                },
            )
            documents_cleaned += 1
            records_removed += len(g.removable_ids)
    return {"documents_cleaned": documents_cleaned, "records_removed": records_removed, "cleaned_at": utcnow()}
