"""Human exceptions to blockers (BP10 G4b, H1).

A blocker means the software found something it cannot pass. It is never cleared
by accepting a value or by anything the software does. A person with publish
permission may pass named blockers on purpose, giving a reason, and the decision
is recorded and kept (review_overrides, append-only), never mistaken for a
correction and never changing a value or a fact.

An override covers exactly the blockers selected, for the values the person was
looking at. If any of those values changes, it lapses and the record is assessed
again; a blocker that was not selected is not covered; and a record never
becomes Ready merely because an override exists (it is "Overridden - Human
Exception" and is approved with an acknowledgement and a reason).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from . import audit
from .db import utcnow
from .review import ReviewError, _refuse_if_published, _require_pending, _require_record
from .transactions import atomic

ACTION = "record.blockers_overridden"


class OverrideError(ReviewError):
    pass


class OverridePermissionError(OverrideError):
    """Only an account with publish permission may pass a blocker."""


def key_of(blocker: dict[str, Any]) -> str:
    """The same blocker code on two fields is two blockers."""
    return f"{blocker['code']}|{blocker.get('field') or ''}"


def fingerprint(conn: sqlite3.Connection, record_id: int) -> str:
    """The values a blocker was judged on: every current field value and the
    jurisdiction decision. Accepting a value does not change it; correcting one
    does."""
    fields = conn.execute(
        "SELECT field_name, normalized_value FROM go_fields WHERE record_id = ? AND superseded_by IS NULL "
        "ORDER BY field_name", (record_id,)).fetchall()
    jur = conn.execute("SELECT id, jurisdiction_type FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    districts = [] if jur is None else [r["district"] for r in conn.execute(
        "SELECT district FROM go_jurisdiction_districts WHERE jurisdiction_id = ? ORDER BY district", (jur["id"],)).fetchall()]
    payload = {"fields": [[r["field_name"], r["normalized_value"]] for r in fields],
               "jurisdiction": [None if jur is None else jur["jurisdiction_type"], districts]}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _rows(conn: sqlite3.Connection, record_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM review_overrides WHERE record_id = ? ORDER BY id", (record_id,)).fetchall()


def covered_keys(conn: sqlite3.Connection, record_id: int) -> dict[str, int]:
    """key -> id of the override that covers it, for the values as they stand."""
    rows = _rows(conn, record_id)
    if not rows:
        return {}
    now = fingerprint(conn, record_id)
    covered: dict[str, int] = {}
    for row in rows:
        if row["values_fingerprint"] != now:
            continue
        for item in json.loads(row["selected_blockers"]):
            covered.setdefault(f"{item['code']}|{item.get('field') or ''}", int(row["id"]))
    return covered


def split_blockers(conn: sqlite3.Connection, record_id: int,
                   blockers: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(passed on purpose, still blocking)."""
    if not blockers:
        return [], []
    covered = covered_keys(conn, record_id)
    if not covered:
        return [], blockers
    passed, remaining = [], []
    for b in blockers:
        override_id = covered.get(key_of(b))
        (passed.append({**b, "override_id": override_id}) if override_id else remaining.append(b))
    return passed, remaining


def history(conn: sqlite3.Connection, record_id: int) -> list[dict[str, Any]]:
    """Every override ever recorded, newest first, with whether it still holds."""
    now = fingerprint(conn, record_id) if _rows(conn, record_id) else None
    out = []
    for row in reversed(_rows(conn, record_id)):
        out.append({
            "id": int(row["id"]), "by": row["overridden_by"], "at": row["overridden_at"], "reason": row["reason"],
            "selected": json.loads(row["selected_blockers"]), "original_blockers": json.loads(row["original_blockers"]),
            "original_warnings": json.loads(row["original_warnings"]), "page": row["evidence_page"],
            "quote": row["evidence_quote"], "revision_id": row["revision_id"], "audit_id": int(row["audit_id"]),
            "current": row["values_fingerprint"] == now,
        })
    return out


def override_blockers(conn: sqlite3.Connection, record_id: int, *, actor: str, can_publish: bool, reason: str | None,
                      selected: list[str], confirmed: bool, evidence_page: int | None = None,
                      evidence_quote: str | None = None, revision_id: int | None = None) -> int:
    """Record a human exception for the selected blockers (keys as in key_of).
    Returns the override id. Nothing about the record's values is changed."""
    from . import assessment

    if not can_publish:
        raise OverridePermissionError("Passing a blocker is a human exception that needs publish permission.")
    if not actor:
        raise OverrideError("an identity is required to override blockers")
    row = _require_record(conn, record_id)
    if revision_id is None:
        _refuse_if_published(row)
        _require_pending(row, "override blockers on")
    reason = (reason or "").strip()
    if not reason:
        raise OverrideError("A reason is required to override blockers.")
    if not confirmed:
        raise OverrideError("Confirm that this is a human exception, not an automated correction.")
    selected = [s for s in dict.fromkeys(selected or []) if s]
    if not selected:
        raise OverrideError("Select the blockers you are overriding.")

    ready = assessment.readiness(conn, record_id)
    open_keys = {key_of(b): b for b in ready["blockers"]}
    for key in selected:
        if key not in open_keys:
            raise OverrideError(f"{key.split('|')[0]} is not a blocker on this record now.")

    quote = (evidence_quote or "").strip() or None
    if quote and not evidence_page:
        raise OverrideError("Give the page that the quotation comes from.")
    if evidence_page is not None:
        pages = {int(p["page_number"]): p["text"] for p in conn.execute(
            "SELECT p.page_number, p.text FROM extraction_pages p JOIN go_records r ON r.extraction_id = p.extraction_id "
            "WHERE r.id = ?", (record_id,)).fetchall()}
        if int(evidence_page) not in pages:
            raise OverrideError(f"Page {evidence_page} is not in this document.")
        if quote and not assessment._supported(quote, pages[int(evidence_page)]):
            raise OverrideError(f"Page {evidence_page} does not contain that quotation.")

    chosen = [{"code": open_keys[k]["code"], "field": open_keys[k].get("field")} for k in selected]
    original_blockers = [{"code": b["code"], "field": b.get("field"), "message": b["message"], "page": b.get("page")}
                         for b in ready["blockers"] + ready["overridden"]]
    original_warnings = [{"code": w["code"], "field": w.get("field"), "message": w["message"], "page": w.get("page")}
                         for w in ready["warnings"]]
    values = fingerprint(conn, record_id)
    with atomic(conn):
        audit_id = audit.record(
            conn, action=ACTION, entity_type="go_record", entity_id=record_id, actor=actor,
            detail={"reason": reason, "selected": chosen, "evidence_page": evidence_page, "evidence_quote": quote,
                    "values_fingerprint": values, "revision_id": revision_id, "human_exception": True,
                    "original_blockers": original_blockers, "original_warnings": original_warnings})
        cur = conn.execute(
            """
            INSERT INTO review_overrides
                (record_id, revision_id, overridden_by, overridden_at, reason, selected_blockers, original_blockers,
                 original_warnings, evidence_page, evidence_quote, values_fingerprint, decision,
                 confirmed_human_exception, audit_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OVERRIDDEN', TRUE, ?)
            """,
            (record_id, revision_id, actor, utcnow(), reason, json.dumps(chosen), json.dumps(original_blockers),
             json.dumps(original_warnings), evidence_page, quote, values, audit_id),
        )
    return int(cur.lastrowid)
