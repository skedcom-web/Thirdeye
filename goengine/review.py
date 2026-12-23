"""Module 7 (data layer) -- verification decisions and corrections.

Approve / reject / correct, each writing an audit entry with before and after
values. Corrections never overwrite: the machine-extracted row is retained and
marked superseded, so "what did the extractor originally say" stays answerable
after a human has edited the record.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Any

from . import audit
from .db import utcnow
from .discovery import crawler
from .extraction.metadata import ALL_FIELDS, CORE_FIELDS

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"


def published_where(alias: str = "r") -> str:
    """The one definition of "published", shared by the Published GOs register
    and every published count: approved AND published at record level.
    Approved-but-unpublished, withdrawn, rejected and pending never match."""
    prefix = f"{alias}." if alias else ""
    return f"{prefix}status = 'approved' AND {prefix}publication_status = 'published'"
STATUS_REJECTED = "rejected"

PUBLISHED_LOCKED = (
    "This order is published, so it cannot be changed directly. "
    "Request a revision below, or withdraw it from the public first."
)

# Phase 4.1 Refinement 7 -- Bulk Reject's expanded reason list (12, up from
# the original blueprint's 6), mirroring operations/triage.py's own Non-GO
# sub-categories for the reasons that overlap. Stored verbatim on the
# record (review_note) and in the audit trail via reject() below --
# unchanged from a single rejection's own audit shape.
BULK_REJECT_REASONS = (
    "Not a Government Order",
    "Letter",
    "Circular",
    "Notification",
    "Press Release",
    "Tender Notice",
    "Advertisement",
    "Duplicate",
    "Poor OCR",
    "Corrupt PDF",
    "Irrelevant Document",
    "Other",
)


class ReviewError(RuntimeError):
    pass


@dataclass
class RecordSummary:
    record_id: int
    document_id: int
    extraction_id: int
    status: str
    file_name: str
    source_name: str
    source_url: str
    sha256: str
    page_count: int
    extraction_confidence: float
    needs_ocr: bool
    fields: dict[str, dict[str, Any]]
    reviewed_by: str | None = None
    reviewed_at: str | None = None
    review_note: str | None = None

    @property
    def missing_core_fields(self) -> list[str]:
        return [name for name in CORE_FIELDS if name not in self.fields]

    @property
    def lowest_confidence(self) -> float:
        if not self.fields:
            return 0.0
        return min(f["confidence"] for f in self.fields.values())


def _require_record(conn: sqlite3.Connection, record_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if row is None:
        raise LookupError(f"no GO record with id {record_id}")
    return row


def get_summary(conn: sqlite3.Connection, record_id: int) -> RecordSummary:
    row = conn.execute(
        """
        SELECT r.*, d.file_name, d.sha256, d.source_url,
               s.name AS source_name,
               e.page_count, e.confidence AS extraction_confidence, e.needs_ocr
          FROM go_records r
          JOIN documents  d ON d.id = r.document_id
          JOIN sources    s ON s.id = r.source_id
          JOIN extractions e ON e.id = r.extraction_id
         WHERE r.id = ?
        """,
        (record_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no GO record with id {record_id}")

    field_rows = conn.execute(
        """
        SELECT * FROM go_fields
         WHERE record_id = ? AND superseded_by IS NULL
         ORDER BY field_name
        """,
        (record_id,),
    ).fetchall()

    fields = {
        r["field_name"]: {
            "id": int(r["id"]),
            "value": r["value"],
            "normalized_value": r["normalized_value"],
            "source_page": int(r["source_page"]),
            "source_text": r["source_text"],
            "confidence": float(r["confidence"]),
            "method": r["method"],
            "origin": r["origin"],
            "created_by": r["created_by"],
        }
        for r in field_rows
    }

    return RecordSummary(
        record_id=int(row["id"]),
        document_id=int(row["document_id"]),
        extraction_id=int(row["extraction_id"]),
        status=row["status"],
        file_name=row["file_name"],
        source_name=row["source_name"],
        source_url=row["source_url"],
        sha256=row["sha256"],
        page_count=int(row["page_count"]),
        extraction_confidence=float(row["extraction_confidence"]),
        needs_ocr=bool(row["needs_ocr"]),
        fields=fields,
        reviewed_by=row["reviewed_by"],
        reviewed_at=row["reviewed_at"],
        review_note=row["review_note"],
    )


def queue(
    conn: sqlite3.Connection, *, status: str = STATUS_PENDING, limit: int = 100
) -> list[sqlite3.Row]:
    """Review queue, lowest-confidence first -- the records most likely to
    need a human are the ones a reviewer should see first."""
    return conn.execute(
        """
        SELECT * FROM (
        SELECT r.id, r.status, r.created_at, d.file_name, s.name AS source_name,
               e.confidence AS extraction_confidence, e.needs_ocr,
               (SELECT MIN(confidence) FROM go_fields f
                 WHERE f.record_id = r.id AND f.superseded_by IS NULL) AS min_field_confidence,
               (SELECT COUNT(*) FROM go_fields f
                 WHERE f.record_id = r.id AND f.superseded_by IS NULL) AS field_count
          FROM go_records r
          JOIN documents   d ON d.id = r.document_id
          JOIN sources     s ON s.id = r.source_id
          JOIN extractions e ON e.id = r.extraction_id
         WHERE r.status = ?
        ) q
         ORDER BY COALESCE(q.min_field_confidence, 0) ASC, q.id ASC
         LIMIT ?
        """,
        (status, limit),
    ).fetchall()


def _refuse_if_published(row: sqlite3.Row) -> None:
    """What the public is reading is never changed under them (BP10). The only
    ways are withdrawal, or a revision that a second person approves."""
    if row["publication_status"] == "published":
        raise ReviewError(PUBLISHED_LOCKED)


_NOT_PENDING = {
    # (current status, what was asked) -> why not. Only a pending record can be
    # decided; an earlier decision is changed by re-opening it first.
    (STATUS_REJECTED, "approve"): "This record is rejected, so it cannot be approved directly. Re-open it for review first.",
    (STATUS_APPROVED, "reject"): "This record is approved, so it cannot be rejected directly. Re-open it for review first.",
    (STATUS_APPROVED, "approve"): "This record is already approved.",
    (STATUS_REJECTED, "reject"): "This record is already rejected.",
}


DECIDED_LOCKED = ("This record is {status}, so its values cannot be changed. A publisher must re-open it, "
                  "with a reason, and it is then approved again.")


def _refuse_if_decided(row: sqlite3.Row) -> None:
    """An approval or rejection is about the values as they stood (BP10 D):
    changing one needs the record re-opened first."""
    if row["status"] != STATUS_PENDING:
        raise ReviewError(DECIDED_LOCKED.format(status=row["status"]))


def _require_pending(row: sqlite3.Row, action: str) -> None:
    if row["status"] != STATUS_PENDING:
        raise ReviewError(_NOT_PENDING.get((row["status"], action), f"only a pending record can be decided, not a {row['status']} one"))


def correct_field(
    conn: sqlite3.Connection,
    record_id: int,
    field_name: str,
    new_value: str,
    *,
    reviewer: str,
    source_page: int | None = None,
    source_text: str | None = None,
    note: str | None = None,
    from_revision: bool = False,
) -> int:
    """Record a human correction as a new, superseding field row.

    A corrected field still needs evidence. If the reviewer does not supply a
    page, the one from the superseded row is carried over; for a field the
    extractor never found, a page is required.
    """
    row = _require_record(conn, record_id)
    if not from_revision:  # only republish.approve_revision passes True
        _refuse_if_published(row)
        _refuse_if_decided(row)
    if field_name not in ALL_FIELDS:
        raise ReviewError(f"unknown field {field_name!r}; expected one of {ALL_FIELDS}")
    if not reviewer:
        raise ReviewError("a reviewer identity is required for corrections")

    current = conn.execute(
        """
        SELECT * FROM go_fields
         WHERE record_id = ? AND field_name = ? AND superseded_by IS NULL
        """,
        (record_id, field_name),
    ).fetchone()

    if current is None and source_page is None:
        raise ReviewError(
            f"{field_name} was not extracted, so a source page is required to add it"
        )

    page = source_page if source_page is not None else int(current["source_page"])
    if source_text:
        evidence = source_text
    elif current is None:
        evidence = f"Corrected by {reviewer}"
    else:
        # BP02: never present the superseded value's snippet as evidence for
        # the new value; keep it, clearly labelled, for navigation only.
        evidence = (
            f"[Human correction; no new evidence snippet supplied. "
            f"Superseded value's evidence on page {int(current['source_page'])}:] {current['source_text']}"
        )
    before = current["normalized_value"] if current is not None else None

    if before == new_value:
        return int(current["id"])  # nothing to change

    cur = conn.execute(
        """
        INSERT INTO go_fields
            (record_id, field_name, value, normalized_value, source_page, source_text,
             char_start, char_end, confidence, method, origin, created_at, created_by)
        VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, 1.0, 'human_correction', 'corrected', ?, ?)
        """,
        (record_id, field_name, new_value, new_value, page, evidence, utcnow(), reviewer),
    )
    new_id = int(cur.lastrowid)

    if current is not None:
        conn.execute(
            "UPDATE go_fields SET superseded_by = ? WHERE id = ?", (new_id, int(current["id"]))
        )

    if field_name in ("go_number", "go_date"):
        from . import go_identity

        go_identity.compute_identity(conn, record_id)

    audit.record(
        conn,
        action="field.corrected",
        entity_type="go_record",
        entity_id=record_id,
        actor=reviewer,
        field_name=field_name,
        before_value=before,
        after_value=new_value,
        detail={
            "superseded_field_id": int(current["id"]) if current is not None else None,
            "new_field_id": new_id,
            "source_page": page,
            "note": note,
        },
    )
    return new_id


def decided_values(conn: sqlite3.Connection, record_id: int) -> dict:
    """Exactly which values and which jurisdiction decision an approval is
    about: the row ids, with the values so they can be read back directly."""
    fields = {r["field_name"]: {"id": int(r["id"]), "value": r["normalized_value"]} for r in conn.execute(
        "SELECT id, field_name, normalized_value FROM go_fields WHERE record_id = ? AND superseded_by IS NULL "
        "ORDER BY field_name, id", (record_id,)).fetchall()}
    row = conn.execute("SELECT id, jurisdiction_type, origin FROM go_jurisdiction WHERE record_id = ?",
                       (record_id,)).fetchone()
    jurisdiction = None
    if row is not None:
        districts = conn.execute("SELECT id, district FROM go_jurisdiction_districts WHERE jurisdiction_id = ? "
                                 "ORDER BY id", (row["id"],)).fetchall()
        jurisdiction = {"id": int(row["id"]), "type": row["jurisdiction_type"], "origin": row["origin"],
                        "districts": [{"id": int(d["id"]), "district": d["district"]} for d in districts]}
    return {"fields": fields, "jurisdiction": jurisdiction}


def approve(
    conn: sqlite3.Connection,
    record_id: int,
    *,
    reviewer: str,
    note: str | None = None,
    acknowledged: bool = False,
    reason: str | None = None,
) -> None:
    """Approve a record.

    The record's readiness (assessment.readiness) decides, freshly: a blocked
    record is never approved; one with warnings only needs the reviewer's
    acknowledgement and reason; a clean one is approved as is. There is no
    override.
    """
    row = _require_record(conn, record_id)
    _refuse_if_published(row)
    _require_pending(row, "approve")
    if not reviewer:
        raise ReviewError("a reviewer identity is required to approve")

    from . import assessment  # assessment's imports reach back to this module

    ready = assessment.readiness(conn, record_id)
    if ready["level"] == assessment.LEVEL_BLOCKED:
        raise ReviewError(
            "This record cannot be approved until its blockers are corrected: "
            + ", ".join(f"{b['code']}" + (f" ({b['field']})" if b.get("field") else "") for b in ready["blockers"])
        )
    reason = (reason or "").strip() or None
    warning_codes = [w["code"] for w in ready["warnings"]]
    passed = ready.get("overridden") or []
    if passed and not (acknowledged and reason):
        raise ReviewError(
            "This record is a human exception: " + ", ".join(dict.fromkeys(b["code"] for b in passed))
            + " were passed by an override. Confirm that you accept the exception and give a reason."
        )
    if warning_codes and not (acknowledged and reason):
        raise ReviewError(
            "This record has warnings (" + ", ".join(warning_codes)
            + "). Confirm that you have checked them and give a reason."
        )
    note = (note or "").strip() or reason

    before = row["status"]
    conn.execute(
        "UPDATE go_records SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
        (STATUS_APPROVED, reviewer, utcnow(), note, record_id),
    )
    _sync_discovered_status(conn, record_id, crawler.STATUS_VERIFIED, reviewer, note)

    audit.record(
        conn,
        action="record.approved",
        entity_type="go_record",
        entity_id=record_id,
        actor=reviewer,
        field_name="status",
        before_value=before,
        after_value=STATUS_APPROVED,
        detail={
            "note": note,
            "readiness": ready["level"],
            "warnings_acknowledged": warning_codes or None,
            "overridden_blockers": [b["code"] for b in passed] or None,
            "override_ids": sorted({b["override_id"] for b in passed}) or None,
            "reason": reason if (warning_codes or passed) else None,
            "assessor_version": assessment.ASSESSOR_VERSION,
            **decided_values(conn, record_id),
        },
    )


def approve_automatically(conn: sqlite3.Connection, record_id: int, *, actor: str, policy: dict, gate: dict) -> None:
    """Approval by the system actor under the automation policy (automation.py).
    The same readiness rule decides as for a person: a blocked record is never
    approved, a human exception never automatically, and the only warnings
    allowed are the ones the policy names as information (the gate says which).
    Recorded as `record.approved` with `automatic: true`, the policy and the gate."""
    from . import assessment

    row = _require_record(conn, record_id)
    _refuse_if_published(row)
    _require_pending(row, "approve")
    if not actor.startswith("system:automation:"):
        raise ReviewError("an automatic approval is made by the automation system actor only")
    ready = assessment.readiness(conn, record_id)
    if ready["level"] == assessment.LEVEL_BLOCKED or ready["overridden"]:
        raise ReviewError("This record needs a person: it is blocked or carries a human exception.")
    informational = {i["code"] for i in gate["information"]}
    open_warnings = [w["code"] for w in ready["warnings"] if w["code"] not in informational]
    if open_warnings or gate["exceptions"] or gate["blockers"]:
        raise ReviewError("This record has exceptions and is not approved automatically: "
                          + ", ".join(open_warnings + [e["code"] for e in gate["exceptions"]]))
    ref = f"{policy['key']}-v{policy['version']}"
    note = f"Approved automatically under automation policy {ref}: no blocker and no exception."
    conn.execute(
        "UPDATE go_records SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE id = ? AND status = ?",
        (STATUS_APPROVED, actor, utcnow(), note, record_id, STATUS_PENDING),
    )
    _sync_discovered_status(conn, record_id, crawler.STATUS_VERIFIED, actor, note)
    audit.record(
        conn, action="record.approved", entity_type="go_record", entity_id=record_id, actor=actor,
        field_name="status", before_value=row["status"], after_value=STATUS_APPROVED,
        detail={"automatic": True, "policy": ref, "policy_id": policy["id"], "note": note,
                "readiness": ready["level"], "information": sorted(informational) or None,
                "warnings_acknowledged": None, "overridden_blockers": None, "override_ids": None, "reason": None,
                "assessor_version": assessment.ASSESSOR_VERSION, **decided_values(conn, record_id)},
    )


def reject(
    conn: sqlite3.Connection, record_id: int, *, reviewer: str, reason: str
) -> None:
    row = _require_record(conn, record_id)
    _refuse_if_published(row)
    _require_pending(row, "reject")
    if not reviewer:
        raise ReviewError("a reviewer identity is required to reject")
    if not reason:
        raise ReviewError("a rejection reason is required")

    before = row["status"]
    conn.execute(
        "UPDATE go_records SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ? WHERE id = ?",
        (STATUS_REJECTED, reviewer, utcnow(), reason, record_id),
    )
    _sync_discovered_status(conn, record_id, crawler.STATUS_REJECTED, reviewer, reason)

    audit.record(
        conn,
        action="record.rejected",
        entity_type="go_record",
        entity_id=record_id,
        actor=reviewer,
        field_name="status",
        before_value=before,
        after_value=STATUS_REJECTED,
        detail={"reason": reason},
    )


def _sync_discovered_status(
    conn: sqlite3.Connection, record_id: int, status: str, actor: str, reason: str | None
) -> None:
    row = conn.execute(
        """
        SELECT d.discovered_id
          FROM go_records r JOIN documents d ON d.id = r.document_id
         WHERE r.id = ?
        """,
        (record_id,),
    ).fetchone()
    if row is not None:
        crawler.set_status(
            conn, int(row["discovered_id"]), status, reason=reason, actor=actor
        )


def verified_records(conn: sqlite3.Connection, limit: int = 500) -> list[dict[str, Any]]:
    """The Verified GO Database: approved records only, with their evidence.

    This is the only view downstream phases may consume.
    """
    rows = conn.execute(
        """
        SELECT r.id FROM go_records r
         WHERE r.status = 'approved'
         ORDER BY r.id
         LIMIT ?
        """,
        (limit,),
    ).fetchall()

    output: list[dict[str, Any]] = []
    for row in rows:
        summary = get_summary(conn, int(row["id"]))
        output.append(
            {
                "record_id": summary.record_id,
                "source": summary.source_name,
                "source_url": summary.source_url,
                "file_name": summary.file_name,
                "sha256": summary.sha256,
                "reviewed_by": summary.reviewed_by,
                "reviewed_at": summary.reviewed_at,
                "fields": {
                    name: {
                        "value": data["normalized_value"],
                        "source_page": data["source_page"],
                        "source_text": data["source_text"],
                        "confidence": data["confidence"],
                        "origin": data["origin"],
                    }
                    for name, data in summary.fields.items()
                },
            }
        )
    return output


def counts_by_status(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute(
        "SELECT status, COUNT(*) AS n FROM go_records GROUP BY status"
    ).fetchall()
    counts = {STATUS_PENDING: 0, STATUS_APPROVED: 0, STATUS_REJECTED: 0}
    for row in rows:
        counts[row["status"]] = int(row["n"])
    return counts


NON_VALUE_STATUSES = ("NOT_STATED", "NOT_APPLICABLE", "AMBIGUOUS_REQUIRES_REVIEW")


def accept_field(conn: sqlite3.Connection, record_id: int, field_name: str, *, reviewer: str,
                 note: str | None = None) -> int:
    """One-click "accept": the reviewer confirms the current extracted value
    after seeing its evidence. Writes a superseding human row with the same
    value and the same evidence page/snippet (which is correct, since the
    value is unchanged); the original extracted row is preserved."""
    _refuse_if_published(_require_record(conn, record_id))
    if not reviewer:
        raise ReviewError("a reviewer identity is required")
    current = conn.execute(
        "SELECT * FROM go_fields WHERE record_id = ? AND field_name = ? AND superseded_by IS NULL",
        (record_id, field_name),
    ).fetchone()
    if current is None:
        raise ReviewError(f"{field_name} has no current value to accept")
    if current["origin"] == "corrected":
        return int(current["id"])  # idempotent
    cur = conn.execute(
        """
        INSERT INTO go_fields
            (record_id, field_name, value, normalized_value, source_page, source_text,
             char_start, char_end, confidence, method, origin, created_at, created_by)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1.0, 'human_accepted', 'corrected', ?, ?)
        """,
        (record_id, field_name, current["value"], current["normalized_value"], current["source_page"],
         current["source_text"], current["char_start"], current["char_end"], utcnow(), reviewer),
    )
    new_id = int(cur.lastrowid)
    conn.execute("UPDATE go_fields SET superseded_by = ? WHERE id = ?", (new_id, int(current["id"])))
    audit.record(conn, action="field.accepted", entity_type="go_record", entity_id=record_id, actor=reviewer,
                 field_name=field_name, before_value=current["normalized_value"], after_value=current["normalized_value"],
                 detail={"superseded_field_id": int(current["id"]), "new_field_id": new_id, "note": note,
                         "source_page": int(current["source_page"])})
    return new_id


def mark_field_status(conn: sqlite3.Connection, record_id: int, field_name: str, status: str, *,
                      reviewer: str, note: str | None = None) -> int:
    """One-click not-stated / not-applicable / ambiguous. Recorded as a human
    row so the original extracted value, candidates and evidence stay intact."""
    status = status.upper()
    if status not in NON_VALUE_STATUSES:
        raise ReviewError(f"status must be one of {NON_VALUE_STATUSES}")
    if field_name in CORE_FIELDS:
        raise ReviewError(f"{field_name} is a core field; it cannot be marked {status.lower()}")
    row = _require_record(conn, record_id)
    _refuse_if_published(row)
    _refuse_if_decided(row)
    if not reviewer:
        raise ReviewError("a reviewer identity is required")
    current = conn.execute(
        "SELECT * FROM go_fields WHERE record_id = ? AND field_name = ? AND superseded_by IS NULL",
        (record_id, field_name),
    ).fetchone()
    page = int(current["source_page"]) if current is not None else 1
    evidence = f"Marked {status} by {reviewer}" + (f": {note}" if note else "")
    cur = conn.execute(
        """
        INSERT INTO go_fields
            (record_id, field_name, value, normalized_value, source_page, source_text,
             char_start, char_end, confidence, method, origin, created_at, created_by)
        VALUES (?, ?, ?, ?, ?, ?, NULL, NULL, 1.0, 'human_status', 'corrected', ?, ?)
        """,
        (record_id, field_name, status, status, page, evidence, utcnow(), reviewer),
    )
    new_id = int(cur.lastrowid)
    if current is not None:
        conn.execute("UPDATE go_fields SET superseded_by = ? WHERE id = ?", (new_id, int(current["id"])))
    audit.record(conn, action="field.status_set", entity_type="go_record", entity_id=record_id, actor=reviewer,
                 field_name=field_name, before_value=current["normalized_value"] if current is not None else None,
                 after_value=status, detail={"note": note, "new_field_id": new_id,
                                             "superseded_field_id": int(current["id"]) if current is not None else None})
    return new_id


# ---------------------------------------------------------------------------
# BP08: the reviewer's decision on where an order applies
# ---------------------------------------------------------------------------
def decide_jurisdiction(conn: sqlite3.Connection, record_id: int, scope: str, *, reviewer: str,
                        districts: list[str] | tuple[str, ...] = (), page: int | None = None,
                        quote: str | None = None, note: str | None = None) -> None:
    """Records where the order applies, as read by a person from the document.

    `scope` is "statewide", "districts" or "not_stated". A statewide decision,
    and every district not already on the list, needs the page and the words
    that say so; a district already found keeps its own evidence. The previous
    state, with its evidence, is kept in the append-only audit log. Extraction
    never overwrites a row marked 'corrected'."""
    from .district_rules import canonical
    from .extraction.patterns import TN_DISTRICTS

    _require_record(conn, record_id)
    row = conn.execute("SELECT status, publication_status, extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if not reviewer:
        raise ReviewError("a reviewer identity is required")
    if row["status"] == STATUS_REJECTED:
        raise ReviewError("a rejected record has no jurisdiction to decide")
    if row["publication_status"] == "published":
        raise ReviewError("withdraw the record before changing where it applies")
    _refuse_if_decided(row)
    if scope not in ("statewide", "districts", "not_stated"):
        raise ReviewError("choose statewide, named districts or not stated")
    names = sorted({canonical(d) or "" for d in districts}) if scope == "districts" else []
    if scope == "districts" and (not names or any(n not in TN_DISTRICTS for n in names)):
        raise ReviewError("choose at least one Tamil Nadu district")
    quote = " ".join((quote or "").split())

    current = conn.execute("SELECT * FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    held = conn.execute(
        "SELECT * FROM go_jurisdiction_districts WHERE jurisdiction_id = ? ORDER BY id", (current["id"],)
    ).fetchall() if current is not None else []
    kept = {canonical(d["district"]): d for d in held}
    added = [n for n in names if n not in kept]
    needs_evidence = scope == "statewide" or bool(added)
    if needs_evidence:
        pages = conn.execute("SELECT page_count FROM extractions WHERE id = ?", (row["extraction_id"],)).fetchone()["page_count"]
        if not page or not 1 <= page <= pages:
            raise ReviewError(f"give the page (1 to {pages}) that says so")
        if len(quote) < 5:
            raise ReviewError("copy the words from the document that say so"
                              + (f" for {', '.join(added)}" if added else ""))

    kind = {"statewide": "STATEWIDE", "not_stated": "UNKNOWN"}.get(scope) or ("SINGLE_DISTRICT" if len(names) == 1 else "MULTI_DISTRICT")
    if needs_evidence:
        evidence = (page, quote)
    elif names:
        evidence = (kept[names[0]]["source_page"], kept[names[0]]["source_text"])
    else:
        evidence = (None, None)
    conn.execute("BEGIN")
    try:
        if current is None:
            jurisdiction_id = int(conn.execute(
                "INSERT INTO go_jurisdiction (record_id, jurisdiction_type, evidence_page, evidence_text, confidence, method, origin, created_at)"
                " VALUES (?, ?, ?, ?, 1.0, 'human_decision', 'corrected', ?)", (record_id, kind, *evidence, utcnow())).lastrowid)
        else:
            jurisdiction_id = int(current["id"])
            conn.execute("UPDATE go_jurisdiction SET jurisdiction_type = ?, evidence_page = ?, evidence_text = ?, evidence_region = NULL,"
                         " confidence = 1.0, method = 'human_decision', origin = 'corrected' WHERE id = ?", (kind, *evidence, jurisdiction_id))
        for name, item in kept.items():
            if name not in names:
                conn.execute("DELETE FROM go_jurisdiction_districts WHERE id = ?", (item["id"],))
        for name in added:
            conn.execute("INSERT INTO go_jurisdiction_districts (jurisdiction_id, district, source_page, source_text, region)"
                         " VALUES (?, ?, ?, ?, 'reviewer')", (jurisdiction_id, name, page, quote))
        before = None
        if current is not None:
            before = {"origin": current["origin"], "method": current["method"], "page": current["evidence_page"], "text": current["evidence_text"],
                      "districts": [{"district": d["district"], "page": d["source_page"], "text": d["source_text"]} for d in held]}
        audit.record(
            conn, action="jurisdiction.decided", entity_type="go_record", entity_id=record_id, actor=reviewer, field_name="jurisdiction",
            before_value=current["jurisdiction_type"] if current is not None else None, after_value=kind,
            detail={"districts": names, "page": page if needs_evidence else None, "quote": quote if needs_evidence else None,
                    "note": note, "before": before},
        )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
