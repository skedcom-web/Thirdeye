"""Phase 3.4 -- Local extraction request queue.

The Extraction Center's "Run Extraction" form always runs via the Local
Agent: this server can't reach the blocked government sites, so it only
records the request; a local agent daemon (see cli.py's `agent-daemon`
command) polls for it, executes it on its own unblocked network, and
reports back. This module is the queue itself: enqueue, claim, report
progress, complete.

`state_id`/`district_id` are the server's own geography table PKs and are
NOT meaningful to a separate local agent database -- a local run and the
cloud server each seed their own copy of the same fixed Tamil Nadu
geography independently, so IDs can drift even though names can't. Claim
responses therefore carry `state_name`/`district_name`, and the agent
resolves its own local ids by name, never by cross-database id.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from .. import audit
from ..review import published_where
from ..db import utcnow
from . import jobs as ops_jobs

STATUS_QUEUED = "QUEUED"
STATUS_CLAIMED = "CLAIMED"
STATUS_RUNNING = "RUNNING"
STATUS_COMPLETED = "COMPLETED"
STATUS_FAILED = "FAILED"

KIND_EXTRACTION = "extraction"
KIND_RESYNC_ALL = "resync_all"
KIND_OCR_RECOVERY = "ocr_recovery"


def enqueue_local_request(
    conn: sqlite3.Connection,
    *,
    state_id: int | None,
    district_id: int | None,
    department_filter: list[str] | None,
    created_by: str,
) -> int:
    cur = conn.execute(
        """
        INSERT INTO extraction_requests
            (state_id, district_id, department_filter, status, created_by, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            state_id, district_id,
            json.dumps(department_filter) if department_filter else None,
            STATUS_QUEUED, created_by, utcnow(),
        ),
    )
    request_id = int(cur.lastrowid)
    audit.record(
        conn, action="extraction_request.queued", entity_type="extraction_request", entity_id=request_id,
        actor=created_by,
        detail={"state_id": state_id, "district_id": district_id, "department_filter": department_filter},
    )
    return request_id


def enqueue_resync_all_request(conn: sqlite3.Connection, *, created_by: str) -> int:
    """Asks the local agent to reset its own local sync bookkeeping and
    re-push every document it has archived, next time it polls (at most a
    few minutes away, on the existing scheduled task -- no manual command
    needed). This exists because `documents.agent_synced_at` lives only in
    the *local* agent's own database (see db.py's DOCUMENTS_AGENT_SYNC_COLUMNS
    docstring): a server-side production reset (operations/reset.py) can't
    reach it, so without this, every already-synced document looks synced
    forever to the local agent even after the server-side record it pointed
    at has been wiped and re-extracted.

    Reuses an already-pending resync request instead of piling up duplicates
    if this is called again (e.g. the button clicked twice, or a reset
    followed shortly by a manual click) while one is still queued/running."""
    existing = conn.execute(
        "SELECT id FROM extraction_requests WHERE kind = ? AND status IN (?, ?, ?) ORDER BY id DESC LIMIT 1",
        (KIND_RESYNC_ALL, STATUS_QUEUED, STATUS_CLAIMED, STATUS_RUNNING),
    ).fetchone()
    if existing is not None:
        return int(existing["id"])

    cur = conn.execute(
        """
        INSERT INTO extraction_requests
            (kind, state_id, district_id, department_filter, status, created_by, created_at)
        VALUES (?, NULL, NULL, NULL, ?, ?, ?)
        """,
        (KIND_RESYNC_ALL, STATUS_QUEUED, created_by, utcnow()),
    )
    request_id = int(cur.lastrowid)
    audit.record(
        conn, action="extraction_request.resync_all_queued", entity_type="extraction_request",
        entity_id=request_id, actor=created_by,
    )
    return request_id


def enqueue_ocr_recovery_request(
    conn: sqlite3.Connection, *, department_filter: list[str] | None = None, created_by: str
) -> int:
    """Asks the local agent to find documents whose real, already-computed
    OCR text never reached the server (the sync-ordering bug -- see
    operations/ocr_recovery.py's module docstring) and re-sync just those,
    optionally scoped to specific departments. Unlike resync_all, this never
    re-pushes a document that's already fully and correctly synced -- it
    only targets the documented gap.

    Reuses an already-pending recovery request with the same department
    scope instead of piling up duplicates."""
    filter_json = json.dumps(sorted(department_filter)) if department_filter else None
    existing = conn.execute(
        """
        SELECT id FROM extraction_requests
         WHERE kind = ? AND status IN (?, ?, ?)
           AND department_filter IS NOT DISTINCT FROM ?
         ORDER BY id DESC LIMIT 1
        """,
        (KIND_OCR_RECOVERY, STATUS_QUEUED, STATUS_CLAIMED, STATUS_RUNNING, filter_json),
    ).fetchone()
    if existing is not None:
        return int(existing["id"])

    cur = conn.execute(
        """
        INSERT INTO extraction_requests
            (kind, state_id, district_id, department_filter, status, created_by, created_at)
        VALUES (?, NULL, NULL, ?, ?, ?, ?)
        """,
        (KIND_OCR_RECOVERY, filter_json, STATUS_QUEUED, created_by, utcnow()),
    )
    request_id = int(cur.lastrowid)
    audit.record(
        conn, action="extraction_request.ocr_recovery_queued", entity_type="extraction_request",
        entity_id=request_id, actor=created_by, detail={"department_filter": department_filter},
    )
    return request_id


def claim_next(conn: sqlite3.Connection, *, agent_key_id: int) -> sqlite3.Row | None:
    """Claims the oldest QUEUED request, if any. Optimistic concurrency: the
    UPDATE's WHERE clause re-checks status='QUEUED', so if two agents race
    for the same row, exactly one succeeds (rowcount 0 for the loser, who
    just tries again on its next poll)."""
    candidate = conn.execute(
        "SELECT id FROM extraction_requests WHERE status = ? ORDER BY id LIMIT 1", (STATUS_QUEUED,)
    ).fetchone()
    if candidate is None:
        return None
    request_id = int(candidate["id"])
    now = utcnow()
    cur = conn.execute(
        """
        UPDATE extraction_requests
           SET status = ?, claimed_by_agent_key_id = ?, claimed_at = ?
         WHERE id = ? AND status = ?
        """,
        (STATUS_CLAIMED, agent_key_id, now, request_id, STATUS_QUEUED),
    )
    if cur.rowcount == 0:
        return None  # lost the race to another agent
    return get_request(conn, request_id)


def _department_filter_of(row: sqlite3.Row) -> list[str] | None:
    return json.loads(row["department_filter"]) if row["department_filter"] else None


def claim_payload(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """The JSON handed to the agent for a claimed request -- names, not ids
    (see module docstring)."""
    kind = row["kind"] if "kind" in row.keys() else KIND_EXTRACTION
    if kind == KIND_RESYNC_ALL:
        return {"id": row["id"], "kind": kind}
    if kind == KIND_OCR_RECOVERY:
        return {"id": row["id"], "kind": kind, "department_filter": _department_filter_of(row)}

    state_name = None
    district_name = None
    if row["state_id"] is not None:
        s = conn.execute("SELECT name FROM states WHERE id = ?", (row["state_id"],)).fetchone()
        state_name = s["name"] if s else None
    if row["district_id"] is not None:
        d = conn.execute("SELECT name FROM districts WHERE id = ?", (row["district_id"],)).fetchone()
        district_name = d["name"] if d else None
    return {
        "id": row["id"],
        "kind": kind,
        "state_name": state_name,
        "district_name": district_name,
        "department_filter": _department_filter_of(row),
    }


TERMINAL_STATUSES = (STATUS_COMPLETED, STATUS_FAILED)


def report_progress(
    conn: sqlite3.Connection, request_id: int, *,
    sources_total: int | None = None, sources_completed: int | None = None,
    documents_found: int | None = None, documents_downloaded: int | None = None,
    documents_parsed: int | None = None, documents_failed: int | None = None,
) -> str:
    """Returns the request's status AFTER this call -- the local agent
    checks this on every progress report (now firing once per document, not
    once per batch) to notice an admin's cancellation quickly, without a
    separate channel. A request already in a terminal state (an admin
    cancelled it, or it raced with its own completion) is left untouched --
    a stray late progress post must never overwrite "Cancelled by admin"
    with fresh stats, and the unchanged terminal status is exactly the
    signal the agent needs to stop."""
    row = get_request(conn, request_id)
    if row is None:
        raise LookupError(f"no extraction_request with id {request_id}")
    if row["status"] in TERMINAL_STATUSES:
        return row["status"]
    updates = {
        "sources_total": sources_total, "sources_completed": sources_completed,
        "documents_found": documents_found, "documents_downloaded": documents_downloaded,
        "documents_parsed": documents_parsed, "documents_failed": documents_failed,
    }
    set_clauses = [f"{k} = ?" for k, v in updates.items() if v is not None]
    params = [v for v in updates.values() if v is not None]
    new_status = row["status"]
    if row["status"] == STATUS_CLAIMED:
        new_status = STATUS_RUNNING
        set_clauses.append("status = ?")
        params.append(new_status)
        set_clauses.append("started_at = ?")
        params.append(utcnow())
    if not set_clauses:
        return new_status
    params.append(request_id)
    conn.execute(f"UPDATE extraction_requests SET {', '.join(set_clauses)} WHERE id = ?", params)
    return new_status


def yield_request(
    conn: sqlite3.Connection, request_id: int, *,
    sources_total: int | None = None, sources_completed: int | None = None,
    documents_found: int | None = None, documents_downloaded: int | None = None,
    documents_parsed: int | None = None, documents_failed: int | None = None,
) -> str:
    """Sends a request that's made real progress but still has work left
    back to QUEUED (never COMPLETED) -- for cli.py's request-level time
    budget, so a large multi-department request doesn't misreport itself as
    "COMPLETED" after finishing only a fraction of its scope (a real
    incident: 1 of 9 departments done, dashboard said COMPLETED). Clearing
    the claim lets claim_next()'s FIFO-by-id ordering hand the next slice to
    whichever request is now oldest -- this one included, once its turn
    comes back around -- so a large backlog and other queued work make
    fair, alternating progress instead of one blocking the other. The
    request keeps accumulating its real progress fields across every slice
    and only ever reaches COMPLETED once genuinely, entirely done. Same
    terminal-state guard as report_progress()."""
    row = get_request(conn, request_id)
    if row is None:
        raise LookupError(f"no extraction_request with id {request_id}")
    if row["status"] in TERMINAL_STATUSES:
        return row["status"]
    updates = {
        "sources_total": sources_total, "sources_completed": sources_completed,
        "documents_found": documents_found, "documents_downloaded": documents_downloaded,
        "documents_parsed": documents_parsed, "documents_failed": documents_failed,
    }
    set_clauses = [f"{k} = ?" for k, v in updates.items() if v is not None]
    params = [v for v in updates.values() if v is not None]
    set_clauses += ["status = ?", "claimed_by_agent_key_id = ?", "claimed_at = ?"]
    params += [STATUS_QUEUED, None, None]
    params.append(request_id)
    conn.execute(f"UPDATE extraction_requests SET {', '.join(set_clauses)} WHERE id = ?", params)
    return STATUS_QUEUED


def complete_request(
    conn: sqlite3.Connection, request_id: int, *, ok: bool, error: str | None = None,
) -> None:
    """A request already in a terminal state (e.g. cancelled by an admin
    while the agent was still working) is left as-is -- the agent's own
    eventual completion call must never overwrite "Cancelled by admin" with
    a plain success/failure that erases why it actually stopped."""
    row = get_request(conn, request_id)
    if row is not None and row["status"] in TERMINAL_STATUSES:
        return
    conn.execute(
        "UPDATE extraction_requests SET status = ?, finished_at = ?, error = ? WHERE id = ?",
        (STATUS_COMPLETED if ok else STATUS_FAILED, utcnow(), error, request_id),
    )
    audit.record(
        conn, action="extraction_request.completed" if ok else "extraction_request.failed",
        entity_type="extraction_request", entity_id=request_id, actor="agent",
        detail={"error": error} if error else None,
    )


CANCELLABLE_STATUSES = (STATUS_QUEUED, STATUS_CLAIMED, STATUS_RUNNING)


def cancel_request(conn: sqlite3.Connection, request_id: int, *, actor: str) -> None:
    """Marks a request as failed ("Cancelled by admin"), from the admin
    side -- originally for when the local agent that claimed it has died,
    hung, or was force-stopped and will never report back on its own (a
    real production incident: Ctrl+C in the terminal did nothing because
    the agent process was blocked inside a long-running crawl/download/OCR
    call, which only checks for interruption between whole requests, not
    mid-request).

    This still doesn't reach an agent that's offline, unreachable, or not
    polling -- it's server-side bookkeeping, not a signal pushed to a
    machine. But if the agent IS alive and still working this request, it
    WILL notice and stop on its own, quickly: report_progress() refuses to
    update a request once it's in a terminal status, and returns that
    status in its response; cli.py's agent checks that response after every
    progress report (now firing once per document, not once per batch) and
    stops the moment it sees this cancellation, without needing Ctrl+C or
    the process to be killed."""
    row = get_request(conn, request_id)
    if row is None:
        raise LookupError(f"no extraction_request with id {request_id}")
    if row["status"] not in CANCELLABLE_STATUSES:
        raise ValueError(f"request {request_id} is already {row['status']}, not cancellable")

    conn.execute(
        "UPDATE extraction_requests SET status = ?, finished_at = ?, error = ? WHERE id = ?",
        (STATUS_FAILED, utcnow(), "Cancelled by admin", request_id),
    )
    audit.record(
        conn, action="extraction_request.cancelled", entity_type="extraction_request",
        entity_id=request_id, actor=actor,
    )


def get_request(conn: sqlite3.Connection, request_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM extraction_requests WHERE id = ?", (request_id,)).fetchone()


def list_requests(conn: sqlite3.Connection, limit: int = 50) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM extraction_requests ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


def queue_size(conn: sqlite3.Connection) -> int:
    return conn.execute(
        "SELECT COUNT(*) AS n FROM extraction_requests WHERE status IN (?, ?)", (STATUS_QUEUED, STATUS_CLAIMED)
    ).fetchone()["n"]


def resolve_local_source_ids(
    conn: sqlite3.Connection, *, state_name: str | None, district_name: str | None,
    department_filter: list[str] | None,
) -> list[int]:
    """The agent-side counterpart to jobs.sources_in_scope, resolving by
    name against the agent's own local geography tables instead of by id
    (see module docstring for why). A name that was given but doesn't
    resolve locally returns an empty list rather than silently falling back
    to "no filter" -- an unrecognized scope must never widen to everything."""
    state_id = None
    if state_name:
        row = conn.execute("SELECT id FROM states WHERE name = ?", (state_name,)).fetchone()
        if row is None:
            return []
        state_id = int(row["id"])

    district_id = None
    if district_name:
        row = conn.execute("SELECT id FROM districts WHERE name = ?", (district_name,)).fetchone()
        if row is None:
            return []
        district_id = int(row["id"])

    rows = ops_jobs.sources_in_scope(
        conn, state_id=state_id, district_id=district_id, department_filter=department_filter,
    )
    return [int(r["id"]) for r in rows]


# ---------------------------------------------------------------------------
# Phase 3.5, Initiative 4 -- Agent Operations Center
#
# Every field the blueprint asks for is already derivable from
# extraction_requests alone -- no new tracking needed, just richer queries
# over the same table _agent_status() already reads.
# ---------------------------------------------------------------------------
def agent_operations_status(conn: sqlite3.Connection) -> dict:
    current = conn.execute(
        "SELECT * FROM extraction_requests WHERE status IN (?, ?) ORDER BY id DESC LIMIT 1",
        (STATUS_CLAIMED, STATUS_RUNNING),
    ).fetchone()
    last_started = conn.execute(
        "SELECT started_at FROM extraction_requests WHERE started_at IS NOT NULL ORDER BY started_at DESC LIMIT 1"
    ).fetchone()
    last_completed = conn.execute(
        "SELECT finished_at FROM extraction_requests WHERE status = ? ORDER BY finished_at DESC LIMIT 1",
        (STATUS_COMPLETED,),
    ).fetchone()
    last_failed = conn.execute(
        "SELECT error FROM extraction_requests WHERE status = ? ORDER BY finished_at DESC LIMIT 1",
        (STATUS_FAILED,),
    ).fetchone()
    return {
        "running": current is not None,
        "current_extraction": {
            "request_id": int(current["id"]),
            "kind": current["kind"] if "kind" in current.keys() else KIND_EXTRACTION,
            "department_filter": _department_filter_of(current),
        } if current is not None else None,
        "last_run_at": last_started["started_at"] if last_started else None,
        "last_completed_at": last_completed["finished_at"] if last_completed else None,
        "last_error": last_failed["error"] if last_failed else None,
    }


# ---------------------------------------------------------------------------
# Phase 3.5, Initiative 5 -- Extraction Run History
# ---------------------------------------------------------------------------
def run_history_row(conn: sqlite3.Connection, request_row: sqlite3.Row) -> dict:
    """Adds Duration and Documents Published to an existing
    extraction_requests row, for jobs.html's Local Agent Status table.

    Documents Published has no direct FK to which go_records later got
    approved, so it's defined and computed live (never stored): go_records
    whose document was downloaded inside this run's [started_at,
    finished_at] window, from a source in this run's own scope, and
    *currently* approved -- always reflects today's review state, never a
    stale count frozen at completion time. Meaningless for a resync_all or
    ocr_recovery request (neither crawls anything new), so left None for
    those."""
    started_at = request_row["started_at"]
    finished_at = request_row["finished_at"]

    duration_seconds = None
    if started_at and finished_at:
        try:
            duration_seconds = (
                datetime.fromisoformat(finished_at) - datetime.fromisoformat(started_at)
            ).total_seconds()
        except ValueError:
            duration_seconds = None

    kind = request_row["kind"] if "kind" in request_row.keys() else KIND_EXTRACTION
    documents_published = None
    if kind not in (KIND_RESYNC_ALL, KIND_OCR_RECOVERY) and started_at and finished_at:
        source_ids = [
            int(r["id"]) for r in ops_jobs.sources_in_scope(
                conn, state_id=request_row["state_id"], district_id=request_row["district_id"],
                department_filter=_department_filter_of(request_row),
            )
        ]
        if source_ids:
            placeholders = ",".join("?" for _ in source_ids)
            documents_published = conn.execute(
                f"""
                SELECT COUNT(*) AS n FROM go_records r
                  JOIN documents d ON d.id = r.document_id
                 WHERE {published_where('r')} AND d.source_id IN ({placeholders})
                   AND d.downloaded_at >= ? AND d.downloaded_at <= ?
                """,
                [*source_ids, started_at, finished_at],
            ).fetchone()["n"]
        else:
            documents_published = 0

    return {"duration_seconds": duration_seconds, "documents_published": documents_published}

