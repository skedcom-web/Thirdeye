"""The central publication queue: every approved, unpublished order, the ones
that may be published now and the ones that may not (with the exact reasons),
and publication of a selection in one authorised action.

A batch (publication_batches) holds the selection. Each record in it is then
published on its own, in its own transaction, with its eligibility checked
again at that moment (record_publication.publish), its own audit event and its
own recorded outcome. One record failing does not stop or misreport the
others. A batch interrupted part-way keeps its waiting items and is resumed;
an item already done is never done again, and a record already published is
never published twice.

Publication is never automatic: a batch is started and resumed only by a person
with the publish permission.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import audit, record_publication
from .db import utcnow
from .registers import BASE, _FIELD, _LATEST, _filters

QUEUE_WHERE = "r.status = 'approved' AND r.publication_status = 'unpublished'"
MAX_BATCH = 5000          # records one batch may name
STEP = 200                # records one request processes; the rest wait for Continue

_DISTRICT = ("EXISTS (SELECT 1 FROM go_jurisdiction j JOIN go_jurisdiction_districts jd ON jd.jurisdiction_id = j.id "
             "WHERE j.record_id = r.id AND jd.district = ?)")


def _where(f: dict) -> tuple[str, list]:
    where, params = _filters(QUEUE_WHERE, q=f.get("q") or None, department=f.get("department") or None, doc_type=None,
                             jurisdiction=f.get("jurisdiction") or None, date_from=f.get("date_from") or None,
                             date_to=f.get("date_to") or None, status=None, publication=None)
    if f.get("district"):
        where += " AND " + _DISTRICT
        params.append(f["district"])
    if f.get("source"):
        where += " AND s.id = ?"
        params.append(int(f["source"]))
    return where, params


def _stored_blocked(reasons_json: str | None, document_type: str | None) -> bool:
    """A quick reading of the last stored assessment, for counts and the
    readiness filter over thousands of records. Never used to decide: each
    record is checked afresh before it is published."""
    from .assessment import BLOCKING_SEVERITIES, GO_FAMILY

    if document_type is None or reasons_json is None:
        return True  # never assessed: not offered for publication
    if document_type not in GO_FAMILY:
        return True
    return any(r.get("severity") in BLOCKING_SEVERITIES for r in json.loads(reasons_json))


def _stored_rows(conn: sqlite3.Connection, f: dict) -> list[tuple[int, bool]]:
    """(record id, stored-assessment blocked?) for every record matching the
    filters, streamed in id order. Only ids and one JSON column are read."""
    where, params = _where(f)
    cur = conn.execute(f"SELECT r.id, {_LATEST.format(col='reasons')} AS reasons, "
                       f"{_LATEST.format(col='document_type')} AS document_type {BASE} WHERE {where} ORDER BY r.id",
                       params)
    out: list[tuple[int, bool]] = []
    while True:
        chunk = cur.fetchmany(500)
        if not chunk:
            break
        out += [(int(r["id"]), _stored_blocked(r["reasons"], r["document_type"])) for r in chunk]
    return out


def queue(conn: sqlite3.Connection, f: dict, *, page: int = 1, page_size: int = 50) -> dict[str, Any]:
    """One page of the queue, checked afresh, with counts over everything that
    matches (from the stored assessments, labelled as such)."""
    from . import automation, overrides

    stored = _stored_rows(conn, f)
    readiness = f.get("readiness") or ""
    if readiness == "eligible":
        ids = [i for i, blocked in stored if not blocked]
    elif readiness == "blocked":
        ids = [i for i, blocked in stored if blocked]
    else:
        ids = [i for i, _ in stored]
    total = len(ids)
    page = max(1, page)
    page_ids = list(reversed(ids))[(page - 1) * page_size: page * page_size]
    rows: list[dict] = []
    for rid in page_ids:
        r = conn.execute(
            f"""SELECT r.id, r.canonical_go_id, r.reviewed_by, r.reviewed_at, s.name AS source_name,
                   {_FIELD.format(col='normalized_value', name='go_number')} AS go_number,
                   {_FIELD.format(col='normalized_value', name='go_date')} AS go_date,
                   {_FIELD.format(col='normalized_value', name='department')} AS department,
                   {_FIELD.format(col='value', name='subject')} AS subject,
                   (SELECT j.jurisdiction_type FROM go_jurisdiction j WHERE j.record_id = r.id) AS jurisdiction_type
              {BASE} WHERE r.id = ?""", (rid,)).fetchone()
        row = dict(r)
        e = record_publication.eligibility(conn, rid)
        row["eligible"] = e["eligible"]
        row["blockers"] = e["blockers"]
        row["warnings"] = e["warnings"]
        row["automatic_approval"] = automation.is_automatic_approval(row["reviewed_by"])
        row["human_exception"] = bool(overrides.covered_keys(conn, rid))
        row["districts"] = [d["district"] for d in conn.execute(
            "SELECT jd.district FROM go_jurisdiction j JOIN go_jurisdiction_districts jd ON jd.jurisdiction_id = j.id "
            "WHERE j.record_id = ? ORDER BY jd.district", (rid,)).fetchall()]
        rows.append(row)
    withdrawn = int(conn.execute("SELECT COUNT(*) AS n FROM go_records WHERE status = 'approved' "
                                 "AND publication_status = 'withdrawn'").fetchone()["n"])
    return {"rows": rows, "total": total, "page": page, "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size),
            "eligible_count": sum(1 for _, b in stored if not b), "blocked_count": sum(1 for _, b in stored if b),
            "matching": len(stored), "withdrawn_count": withdrawn}


def eligible_ids(conn: sqlite3.Connection, f: dict) -> list[int]:
    """Every matching record the stored assessment does not block: what "select
    all eligible" names. Each is checked again when it is published."""
    return [i for i, blocked in _stored_rows(conn, f) if not blocked][:MAX_BATCH]


def filter_options(conn: sqlite3.Connection) -> dict[str, list]:
    from .registers import filter_options as base

    out = base(conn)
    out["districts"] = [r["district"] for r in conn.execute(
        "SELECT DISTINCT jd.district FROM go_jurisdiction_districts jd ORDER BY jd.district").fetchall()]
    out["sources"] = [dict(r) for r in conn.execute("SELECT id, name FROM sources ORDER BY name").fetchall()]
    return out


# ---------------------------------------------------------------------------
# Batches
# ---------------------------------------------------------------------------
class BatchError(ValueError):
    pass


def start_batch(conn: sqlite3.Connection, record_ids: list[int], *, publisher: str, selection: dict,
                note: str | None, confirmed: bool) -> int:
    from .transactions import atomic

    if not publisher or publisher.startswith("system:"):
        raise BatchError("publication is an authorised person's action, never automatic")
    if not confirmed:
        raise BatchError("publication requires explicit confirmation")
    ids = list(dict.fromkeys(int(i) for i in record_ids))
    if not ids:
        raise BatchError("no records were selected")
    if len(ids) > MAX_BATCH:
        raise BatchError(f"at most {MAX_BATCH} records in one batch")
    with atomic(conn):
        batch_id = int(conn.execute(
            "INSERT INTO publication_batches (requested_by, requested_at, selection, note) VALUES (?, ?, ?, ?)",
            (publisher, utcnow(), json.dumps({**selection, "count": len(ids)}), (note or "").strip() or None)).lastrowid)
        for rid in ids:
            conn.execute("INSERT INTO publication_batch_items (batch_id, record_id) VALUES (?, ?)", (batch_id, rid))
        audit.record(conn, action="publication.batch_started", entity_type="publication_batch", entity_id=batch_id,
                     actor=publisher, detail={"records": len(ids), "selection": selection})
    return batch_id


def process(conn: sqlite3.Connection, batch_id: int, *, publisher: str, limit: int = STEP) -> dict:
    """Publishes up to `limit` waiting items of a batch, one at a time. Returns
    the batch's state. Safe to call again: only waiting items are processed."""
    from .transactions import atomic

    batch = conn.execute("SELECT * FROM publication_batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise LookupError(f"no batch {batch_id}")
    if not publisher or publisher.startswith("system:"):
        raise BatchError("publication is an authorised person's action, never automatic")
    note = batch["note"] or f"published in batch {batch_id}"
    items = conn.execute("SELECT id, record_id FROM publication_batch_items WHERE batch_id = ? AND outcome = 'waiting' "
                         "ORDER BY id LIMIT ?", (batch_id, limit)).fetchall()
    for item in items:
        current = conn.execute("SELECT status, publication_status FROM go_records WHERE id = ?",
                               (int(item["record_id"]),)).fetchone()
        if current is not None and current["publication_status"] == "withdrawn":
            # a withdrawn order goes back to the public only by a deliberate,
            # individual decision on its own page, never in a batch
            conn.execute("UPDATE publication_batch_items SET outcome = 'not_eligible', reason = ?, done_at = ? WHERE id = ?",
                         ("it was withdrawn from the public; re-publish it from its own page", utcnow(), int(item["id"])))
            continue
        try:
            with atomic(conn):
                done = record_publication.publish(conn, int(item["record_id"]), publisher=publisher, note=note,
                                                  confirmed=True, batch_id=batch_id)
                audit_id = None
                if done:
                    audit_id = conn.execute("SELECT id FROM audit_log WHERE action = 'record.published' AND entity_type = "
                                            "'go_record' AND entity_id = ? ORDER BY id DESC LIMIT 1",
                                            (int(item["record_id"]),)).fetchone()["id"]
                conn.execute("UPDATE publication_batch_items SET outcome = ?, reason = ?, audit_id = ?, done_at = ? "
                             "WHERE id = ?", ("published" if done else "already_published",
                                              None if done else "it was already published; nothing was done",
                                              audit_id, utcnow(), int(item["id"])))
        except record_publication.PublicationError as refused:
            conn.execute("UPDATE publication_batch_items SET outcome = 'not_eligible', reason = ?, done_at = ? WHERE id = ?",
                         (str(refused)[:500], utcnow(), int(item["id"])))
        except Exception as error:  # recorded per record; the others go on
            conn.execute("UPDATE publication_batch_items SET outcome = 'failed', reason = ?, done_at = ? WHERE id = ?",
                         (f"{type(error).__name__}: {error}"[:500], utcnow(), int(item["id"])))
            audit.record(conn, action="publication.batch_item_failed", entity_type="go_record",
                         entity_id=int(item["record_id"]), actor=publisher,
                         detail={"batch_id": batch_id, "error": f"{type(error).__name__}: {error}"[:300]})
    state = summary(conn, batch_id)
    if state["counts"]["waiting"] == 0 and batch["status"] == "open":
        with atomic(conn):
            conn.execute("UPDATE publication_batches SET status = 'finished', finished_at = ? WHERE id = ? AND status = 'open'",
                         (utcnow(), batch_id))
            audit.record(conn, action="publication.batch_finished", entity_type="publication_batch", entity_id=batch_id,
                         actor=publisher, detail={k: v for k, v in state["counts"].items()})
        state = summary(conn, batch_id)
    return state


OUTCOMES = ("waiting", "published", "already_published", "not_eligible", "failed")


def summary(conn: sqlite3.Connection, batch_id: int) -> dict:
    batch = conn.execute("SELECT * FROM publication_batches WHERE id = ?", (batch_id,)).fetchone()
    if batch is None:
        raise LookupError(f"no batch {batch_id}")
    items = [dict(r) for r in conn.execute(
        f"""SELECT i.*, r.canonical_go_id, {_FIELD.format(col='normalized_value', name='go_number')} AS go_number
              FROM publication_batch_items i JOIN go_records r ON r.id = i.record_id
             WHERE i.batch_id = ? ORDER BY i.id""", (batch_id,)).fetchall()]
    counts = {o: sum(1 for i in items if i["outcome"] == o) for o in OUTCOMES}
    return {"batch": dict(batch), "selection": json.loads(batch["selection"]), "items": items, "counts": counts}


def recent_batches(conn: sqlite3.Connection, limit: int = 10) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT b.*, (SELECT COUNT(*) FROM publication_batch_items i WHERE i.batch_id = b.id AND i.outcome = 'waiting') "
        "AS waiting FROM publication_batches b ORDER BY b.id DESC LIMIT ?", (limit,)).fetchall()]
