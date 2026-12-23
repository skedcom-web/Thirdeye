"""Record-level publication lifecycle (BP02).

Lifecycle:  pending -> approved (unpublished) -> [publication eligible] -> published
            pending -> rejected -> (controlled re-open) -> pending
            published -> withdrawn

Approval records a human decision only. Publication is a separate, explicit,
audited action that re-checks eligibility at the moment it runs. Public
queries filter on `publication_status = 'published'` (see public.py).
Nothing here ever deletes a record, a field, a candidate or an audit event.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import assessment, audit
from .db import utcnow
from .review import STATUS_APPROVED, STATUS_PENDING, STATUS_REJECTED

UNPUBLISHED = "unpublished"
PUBLISHED = "published"
WITHDRAWN = "withdrawn"


class PublicationError(ValueError):
    pass


def eligibility(conn: sqlite3.Connection, record_id: int) -> dict[str, Any]:
    """Publication-eligibility policy check (read-only, freshly computed).

    blockers: must be empty to publish. warnings: shown on the confirmation
    step and recorded in the audit event; a human publisher may proceed."""
    row = conn.execute("SELECT status, publication_status FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if row is None:
        raise LookupError(f"no record {record_id}")
    blockers: list[dict] = []
    warnings: list[dict] = []
    if row["status"] != STATUS_APPROVED:
        blockers.append({"code": "NOT_APPROVED", "message": f"record is {row['status']}, not approved"})
        return {"eligible": False, "blockers": blockers, "warnings": warnings, "publication_status": row["publication_status"]}
    a = assessment.current(conn, record_id)
    from . import overrides

    passed, still = overrides.split_blockers(conn, record_id, assessment.blockers_in(a))
    blockers += still
    warnings += assessment.warnings_in(a)
    return {"eligible": not blockers, "blockers": blockers, "warnings": warnings, "overridden": passed,
            "publication_status": row["publication_status"], "document_type": a["document_type"],
            "recommendation": a["recommendation"]}


def publish(conn: sqlite3.Connection, record_id: int, *, publisher: str, note: str | None = None,
            confirmed: bool = False, batch_id: int | None = None) -> bool:
    """Publish one approved, eligible record. Returns True if this call published
    it, False if it was already published (no second event). Eligibility is
    checked now, in this transaction; the state change is conditional, so two
    publishers racing on one record cannot both publish it."""
    from .transactions import atomic

    if not publisher:
        raise PublicationError("a publisher identity is required")
    if publisher.startswith("system:"):
        raise PublicationError("publication is an authorised person's action, never automatic")
    if not confirmed:
        raise PublicationError("publication requires explicit confirmation of the summary")
    with atomic(conn):
        row = conn.execute("SELECT publication_status FROM go_records WHERE id = ? FOR UPDATE", (record_id,)).fetchone()
        if row is None:
            raise LookupError(f"no record {record_id}")
        if row["publication_status"] == PUBLISHED:
            return False  # idempotent: already published, no duplicate event
        e = eligibility(conn, record_id)
        if not e["eligible"]:
            raise PublicationError("not publication-eligible: " + "; ".join(b["code"] for b in e["blockers"]))
        changed = conn.execute(
            "UPDATE go_records SET publication_status = 'published', published_at = ?, published_by = ?, "
            "publication_note = ?, withdrawn_at = NULL, withdrawn_by = NULL, withdrawn_reason = NULL "
            "WHERE id = ? AND status = 'approved' AND publication_status <> 'published'",
            (utcnow(), publisher, note, record_id),
        ).rowcount
        if changed != 1:
            return False
        audit.record(
            conn, action="record.published", entity_type="go_record", entity_id=record_id, actor=publisher,
            field_name="publication_status", before_value=row["publication_status"], after_value=PUBLISHED,
            detail={"note": note, "warnings_acknowledged": [w["code"] for w in e["warnings"]],
                    **({"batch_id": batch_id} if batch_id is not None else {})},
        )
    return True


def withdraw(conn: sqlite3.Connection, record_id: int, *, actor: str, reason: str) -> None:
    if not actor:
        raise PublicationError("an actor identity is required")
    if not reason or not reason.strip():
        raise PublicationError("a withdrawal reason is required")
    row = conn.execute("SELECT publication_status FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if row is None:
        raise LookupError(f"no record {record_id}")
    if row["publication_status"] != PUBLISHED:
        raise PublicationError("only a published record can be withdrawn")
    conn.execute(
        "UPDATE go_records SET publication_status = 'withdrawn', withdrawn_at = ?, withdrawn_by = ?, "
        "withdrawn_reason = ? WHERE id = ?",
        (utcnow(), actor, reason.strip(), record_id),
    )
    audit.record(
        conn, action="record.withdrawn", entity_type="go_record", entity_id=record_id, actor=actor,
        field_name="publication_status", before_value=PUBLISHED, after_value=WITHDRAWN, detail={"reason": reason.strip()},
    )


def reopen_record(conn: sqlite3.Connection, record_id: int, *, actor: str, reason: str) -> None:
    """Controlled re-open of a decided record into the pending queue: a rejected
    one, or an approved one the public cannot see. The earlier decision stays in
    the audit trail; the reason, actor and time of the re-open are recorded. A
    published record has to be withdrawn first."""
    if not actor or not reason or not reason.strip():
        raise PublicationError("actor and reason are required to re-open a record")
    row = conn.execute("SELECT status, publication_status FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if row is None:
        raise LookupError(f"no record {record_id}")
    if row["publication_status"] == PUBLISHED:
        raise PublicationError("withdraw the record from the public before re-opening it")
    if row["status"] not in (STATUS_APPROVED, STATUS_REJECTED):
        raise PublicationError("only an approved or rejected record can be re-opened")
    conn.execute("UPDATE go_records SET status = 'pending' WHERE id = ?", (record_id,))
    audit.record(conn, action="record.reopened", entity_type="go_record", entity_id=record_id, actor=actor,
                 field_name="status", before_value=row["status"], after_value=STATUS_PENDING,
                 detail={"reason": reason.strip()})
