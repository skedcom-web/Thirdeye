"""Phase 3.9 Initiatives 6 & 7 -- Published GO Edit & Republish Workflow.

Workflow: Published GO -> Edit Requested (REVISION_DRAFT) -> Review
(REVISION_PENDING_REVIEW) -> Republish (REPUBLISHED, applied) | Reject
(REJECTED, discarded). go_records.status stays 'approved' throughout -- the
citizen-facing record never disappears or shows blank data mid-review; only
the moment of approval flips live field values.

Only subject/budget/district/scheme_name are ever editable here -- NOT
go_number/go_date/department, the three fields go_identity.py's
compute_identity() uses to derive canonical_go_id/go_url_slug. That function
unconditionally overwrites the slug whenever those fields change, with no
preservation of an already-assigned one, so allowing them through this
workflow could silently break a citizen's bookmarked permanent URL --
exactly what the blueprint's "Permanent URLs remain unchanged" prohibits.
This is enforced here (request_revision rejects any other field name) and
reused as a second layer of defense via review.correct_field() itself,
which is the only function that ever writes the actual field change.
"""

from __future__ import annotations

import json
import sqlite3

from .. import assessment, audit, overrides, repository, review
from ..config import Settings
from ..db import utcnow
from ..transactions import atomic

EDITABLE_FIELDS = ("subject", "budget", "district", "scheme_name")

STATUS_DRAFT = "REVISION_DRAFT"
STATUS_PENDING_REVIEW = "REVISION_PENDING_REVIEW"
STATUS_REPUBLISHED = "REPUBLISHED"
STATUS_REJECTED = "REJECTED"


class RepublishError(ValueError):
    pass


class RepublishPermissionError(RepublishError):
    """The revision would change a published order and the approver may not publish."""


def _current_value(conn: sqlite3.Connection, record_id: int, field_name: str) -> str | None:
    row = conn.execute(
        "SELECT normalized_value FROM go_fields WHERE record_id = ? AND field_name = ? AND superseded_by IS NULL",
        (record_id, field_name),
    ).fetchone()
    return row["normalized_value"] if row is not None else None


def _get_revision(conn: sqlite3.Connection, revision_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM go_record_revisions WHERE id = ?", (revision_id,)).fetchone()
    if row is None:
        raise LookupError(f"no revision with id {revision_id}")
    return row


def request_revision(
    conn: sqlite3.Connection, record_id: int, *, editor: str, changes: dict[str, str], reason: str
) -> int:
    """Opens a REVISION_DRAFT for an already-published record. Nothing here
    touches live data -- that only happens in approve_revision()."""
    record = conn.execute("SELECT * FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if record is None:
        raise LookupError(f"no GO record with id {record_id}")
    if record["publication_status"] == "withdrawn":
        raise RepublishError("this order is withdrawn; it needs a fresh approval: re-open it, approve it again and publish it")
    if record["status"] != review.STATUS_APPROVED or record["publication_status"] != "published":
        raise RepublishError("only a published order can be revised; re-open any other record instead")
    if not editor:
        raise RepublishError("an editor identity is required")
    if not reason:
        raise RepublishError("a reason is required to request a revision")
    if not changes:
        raise RepublishError("at least one field change is required")

    for field_name in changes:
        if field_name not in EDITABLE_FIELDS:
            raise RepublishError(
                f"{field_name!r} cannot be changed via republish -- only {EDITABLE_FIELDS} are editable; "
                "GO number, GO date, and department are frozen once published to protect permanent URLs"
            )

    change_list = [
        {"field_name": name, "old_value": _current_value(conn, record_id, name), "new_value": new_value}
        for name, new_value in changes.items()
    ]
    _validate_changes(conn, record_id, change_list)

    version = int(record["current_version"]) + 1
    now = utcnow()
    cur = conn.execute(
        """
        INSERT INTO go_record_revisions
            (record_id, version, status, requested_by, requested_at, reason, changes)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (record_id, version, STATUS_DRAFT, editor, now, reason, json.dumps(change_list)),
    )
    revision_id = int(cur.lastrowid)
    audit.record(
        conn, action="revision.requested", entity_type="go_record", entity_id=record_id,
        actor=editor, detail={"revision_id": revision_id, "version": version, "changes": change_list, "reason": reason},
    )
    return revision_id


def submit_for_review(conn: sqlite3.Connection, revision_id: int, *, editor: str) -> None:
    revision = _get_revision(conn, revision_id)
    if revision["status"] != STATUS_DRAFT:
        raise RepublishError(f"revision {revision_id} is {revision['status']}, not a draft")
    conn.execute(
        "UPDATE go_record_revisions SET status = ? WHERE id = ?", (STATUS_PENDING_REVIEW, revision_id)
    )
    audit.record(
        conn, action="revision.submitted", entity_type="go_record", entity_id=int(revision["record_id"]),
        actor=editor, detail={"revision_id": revision_id},
    )


def _validate_changes(conn: sqlite3.Connection, record_id: int, changes: list[dict]) -> None:
    """Every proposed change is checked before any is applied. A change that
    could not be applied is refused here, with the reason, rather than half way
    through."""
    seen: set[str] = set()
    for change in changes:
        name = change.get("field_name")
        if name not in EDITABLE_FIELDS:
            raise RepublishError(f"{name!r} is not editable via republish")
        if name in seen:
            raise RepublishError(f"{name} appears twice in this revision")
        seen.add(name)
        value = change.get("new_value")
        if not isinstance(value, str) or not value.strip():
            raise RepublishError(f"the new {name} is empty")
        if name == "budget":
            try:
                float(value.replace(",", "").strip())
            except ValueError:
                raise RepublishError(f"the new budget {value!r} is not a number") from None
        if _current_value(conn, record_id, name) is None:
            raise RepublishError(
                f"{name} was never read from this order, so a revision cannot add it without a source page; "
                "re-open the record and correct it there"
            )


def _lock_revision(conn: sqlite3.Connection, revision_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM go_record_revisions WHERE id = ? FOR UPDATE", (revision_id,)).fetchone()
    if row is None:
        raise LookupError(f"no revision with id {revision_id}")
    return row


class _Preview(Exception):
    """Raised to roll a preview back."""


def _apply(conn: sqlite3.Connection, revision: sqlite3.Row, record_id: int, reviewer: str) -> list[dict]:
    changes = json.loads(revision["changes"])
    _validate_changes(conn, record_id, changes)
    for change in changes:
        review.correct_field(
            conn, record_id, change["field_name"], change["new_value"],
            reviewer=reviewer, note=f"Republish: {revision['reason']}", from_revision=True,
        )
    return changes


def preview_readiness(conn: sqlite3.Connection, revision_id: int, reviewer: str) -> dict:
    """What the order's readiness would be with this revision applied: the
    revision is applied inside a transaction that is always rolled back, then
    the one readiness rule is asked. Nothing is kept."""
    revision = _get_revision(conn, revision_id)
    out: dict = {}
    try:
        with atomic(conn):
            _apply(conn, revision, int(revision["record_id"]), reviewer)
            ready = assessment.readiness(conn, int(revision["record_id"]))
            out.update(level=ready["level"], label=ready["label"], blockers=ready["blockers"], warnings=ready["warnings"],
                       overridden=ready["overridden"])
            raise _Preview
    except _Preview:
        pass
    except (RepublishError, review.ReviewError) as exc:
        out = {"error": str(exc)}
    return out


def approve_revision(
    conn: sqlite3.Connection, revision_id: int, settings: Settings, *, reviewer: str, can_publish: bool = False,
    acknowledged: bool = False, reason: str | None = None, override: dict | None = None,
) -> None:
    """Applies the revision's changes via the existing review.correct_field()
    -- reusing its go_fields history/audit trail rather than duplicating it
    -- then bumps go_records.current_version. Never calls go_identity's
    compute_identity() (correct_field() only does that for go_number/go_date,
    which this workflow never touches), so the permanent URL is provably
    unchanged by this function, not just by convention.

    BP10 G4b (H2): all or nothing. The revision and its record are locked, every
    change is checked before the first is applied, and the corrections, the
    version, the revision's status and the audit entry are one transaction: if
    anything fails, nothing was changed.

    BP10 G4b (H3): the values the order would have afterwards are assessed with
    the same readiness rule as any approval, in the same transaction. A blocked
    result is refused unless a person with publish permission passes the
    blockers on purpose (`override`: blocker keys, reason, confirmed, optional
    evidence page and quotation); warnings or an exception need
    `acknowledged` and a `reason`. A withdrawn order is not revised: it is
    re-opened and approved again."""
    with atomic(conn):
        revision = _lock_revision(conn, revision_id)
        if revision["status"] not in (STATUS_DRAFT, STATUS_PENDING_REVIEW):
            raise RepublishError(f"revision {revision_id} is {revision['status']}, not pending")
        if not reviewer:
            raise RepublishError("a reviewer identity is required to approve")
        if reviewer == revision["requested_by"]:
            raise RepublishError("the requester cannot approve their own revision -- review approval is required")

        record_id = int(revision["record_id"])
        conn.execute("SELECT id FROM go_records WHERE id = ? FOR UPDATE", (record_id,)).fetchone()
        record = conn.execute(
            """
            SELECT r.*, s.department AS department
              FROM go_records r JOIN sources s ON s.id = r.source_id
             WHERE r.id = ?
            """,
            (record_id,),
        ).fetchone()
        if record is None:
            raise LookupError(f"no GO record with id {record_id}")
        if record["status"] != review.STATUS_APPROVED:
            raise RepublishError("this record was re-opened; approve it again before applying a revision")
        if record["publication_status"] not in ("published", "withdrawn"):
            raise RepublishError("only a published or withdrawn order can be revised; re-open this record instead")
        if not can_publish:
            raise RepublishPermissionError("approving a revision of a published order needs publish permission")
        if record["publication_status"] == "withdrawn":
            raise RepublishError("this order is withdrawn; it needs a fresh approval: re-open it, approve it again and publish it")

        # Guardrails (Initiative 7): re-checked at approval time, not just when
        # the revision was first requested -- source availability in particular
        # can change in between. go_number_numeric/go_year (not the raw text
        # column) are only ever non-null when go_identity.py's parsing actually
        # succeeded, so this checks "present and valid", not just "present".
        if record["go_number_numeric"] is None:
            raise RepublishError("cannot republish without a GO number")
        if record["go_year"] is None:
            raise RepublishError("cannot republish without a GO date")
        if not record["department"]:
            raise RepublishError("cannot republish without a department")
        if not repository.is_available(settings, conn, int(record["document_id"])):
            raise RepublishError("cannot republish without the source PDF")

        changes = _apply(conn, revision, record_id, reviewer)

        ready = assessment.readiness(conn, record_id)
        if ready["level"] == assessment.LEVEL_BLOCKED and override:
            overrides.override_blockers(
                conn, record_id, actor=reviewer, can_publish=can_publish, reason=override.get("reason"),
                selected=list(override.get("selected") or []), confirmed=bool(override.get("confirmed")),
                evidence_page=override.get("evidence_page"), evidence_quote=override.get("evidence_quote"),
                revision_id=revision_id)
            ready = assessment.readiness(conn, record_id)
        if ready["level"] == assessment.LEVEL_BLOCKED:
            raise RepublishError(
                "With this revision the order would be blocked: "
                + ", ".join(f"{b['code']}" + (f" ({b['field']})" if b.get("field") else "") for b in ready["blockers"])
                + ". A person with publish permission can override them explicitly, or the revision can be rejected.")
        reason = (reason or "").strip() or None
        if (ready["warnings"] or ready["overridden"]) and not (acknowledged and reason):
            raise RepublishError(
                "With this revision the order would have "
                + ", ".join(dict.fromkeys(x["code"] for x in ready["overridden"] + ready["warnings"]))
                + ". Confirm that you have checked them and give a reason.")

        now = utcnow()
        conn.execute("UPDATE go_records SET current_version = ? WHERE id = ?", (int(revision["version"]), record_id))
        conn.execute(
            """
            UPDATE go_record_revisions
               SET status = ?, reviewed_by = ?, reviewed_at = ?, republished_at = ?
             WHERE id = ?
            """,
            (STATUS_REPUBLISHED, reviewer, now, now, revision_id),
        )
        audit.record(
            conn, action="record.republished", entity_type="go_record", entity_id=record_id,
            actor=reviewer, detail={"revision_id": revision_id, "version": int(revision["version"]), "changes": changes,
                                    "readiness": ready["level"],
                                    "warnings_acknowledged": [w["code"] for w in ready["warnings"]] or None,
                                    "overridden_blockers": [b["code"] for b in ready["overridden"]] or None,
                                    "override_ids": sorted({b["override_id"] for b in ready["overridden"]}) or None,
                                    "reason": reason if (ready["warnings"] or ready["overridden"]) else None,
                                    **review.decided_values(conn, record_id)},
        )


def reject_revision(conn: sqlite3.Connection, revision_id: int, *, reviewer: str, reason: str) -> None:
    revision = _get_revision(conn, revision_id)
    if revision["status"] not in (STATUS_DRAFT, STATUS_PENDING_REVIEW):
        raise RepublishError(f"revision {revision_id} is {revision['status']}, not pending")
    if not reviewer:
        raise RepublishError("a reviewer identity is required to reject")
    if not reason:
        raise RepublishError("a reason is required to reject a revision")

    conn.execute(
        """
        UPDATE go_record_revisions
           SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ?
         WHERE id = ?
        """,
        (STATUS_REJECTED, reviewer, utcnow(), reason, revision_id),
    )
    audit.record(
        conn, action="revision.rejected", entity_type="go_record", entity_id=int(revision["record_id"]),
        actor=reviewer, detail={"revision_id": revision_id, "reason": reason},
    )


def revision_history(conn: sqlite3.Connection, record_id: int) -> list[dict]:
    """Full revision history for one record, newest first -- the admin view."""
    rows = conn.execute(
        "SELECT * FROM go_record_revisions WHERE record_id = ? ORDER BY version DESC", (record_id,)
    ).fetchall()
    return [
        {
            "id": int(r["id"]), "version": int(r["version"]), "status": r["status"],
            "requested_by": r["requested_by"], "requested_at": r["requested_at"], "reason": r["reason"],
            "changes": json.loads(r["changes"]), "reviewed_by": r["reviewed_by"],
            "reviewed_at": r["reviewed_at"], "review_note": r["review_note"], "republished_at": r["republished_at"],
        }
        for r in rows
    ]


def republish_status(conn: sqlite3.Connection, record_id: int) -> dict:
    """Citizen-safe summary: version number and date only -- no reviewer
    identity, no before/after values (those stay in the admin-only history)."""
    record = conn.execute("SELECT current_version FROM go_records WHERE id = ?", (record_id,)).fetchone()
    current_version = int(record["current_version"]) if record else 1
    last_republished_at = conn.execute(
        """
        SELECT republished_at FROM go_record_revisions
         WHERE record_id = ? AND status = ?
         ORDER BY version DESC LIMIT 1
        """,
        (record_id, STATUS_REPUBLISHED),
    ).fetchone()
    return {
        "current_version": current_version,
        "last_republished_at": last_republished_at["republished_at"] if last_republished_at else None,
        "has_history": current_version > 1,
    }
