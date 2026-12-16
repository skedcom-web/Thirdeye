"""All Records for staff (BP02, BP10): All, Pending, Approved, Rejected,
Published, Waiting to Publish and Needs Attention. Counts and rows are derived from the
actual database state on every call; nothing is cached or hardcoded."""

from __future__ import annotations

import sqlite3
from typing import Any

from . import assessment, overrides
from .review import published_where

KINDS: dict[str, dict[str, str]] = {
    "all": {"title": "All", "where": "TRUE",
            "blurb": "Every record, whatever its review or publication status."},
    "pending": {"title": "Pending", "where": "r.status = 'pending'",
                "blurb": "Newly acquired and extracted records awaiting a human review decision."},
    "approved": {"title": "Approved", "where": "r.status = 'approved'",
                 "blurb": "Every approved record. Approved is NOT published: the publication column shows what citizens can see."},
    "rejected": {"title": "Rejected", "where": "r.status = 'rejected'",
                 "blurb": "Rejected records with reason, reviewer and date. Staff only; never public."},
    "published": {"title": "Published", "where": published_where("r"),
                  "blurb": "Records currently visible to citizens."},
    "queue": {"title": "Waiting to Publish", "where": "r.status = 'approved' AND r.publication_status IN ('unpublished', 'withdrawn')",
              "blurb": "Approved records not yet published. Eligibility is re-checked when you publish."},
    # The condition only picks the candidates; which of them need attention is
    # decided by a fresh readiness check (_where below).
    "exceptions": {"title": "Needs Attention",
                   "where": "r.status IN ('pending', 'approved') AND r.publication_status <> 'published'",
                   "blurb": "Records with blockers or warnings, checked as they stand now."},
}

_LATEST = "(SELECT a.{col} FROM record_assessments a WHERE a.record_id = r.id ORDER BY a.id DESC LIMIT 1)"
_FIELD = ("(SELECT f.{col} FROM go_fields f WHERE f.record_id = r.id AND f.field_name = '{name}' "
          "AND f.superseded_by IS NULL ORDER BY f.id DESC LIMIT 1)")

SORTS = {
    "id": "r.id", "go_date": _FIELD.format(col="normalized_value", name="go_date"),
    "reviewed": "r.reviewed_at", "published": "r.published_at", "go_number": "r.go_number_numeric",
}

BASE = """
FROM go_records r
JOIN documents d ON d.id = r.document_id
JOIN sources s ON s.id = r.source_id
"""


def _where(conn: sqlite3.Connection, kind: str) -> str:
    where = KINDS[kind]["where"]
    if kind != "exceptions":
        return where
    ids = [int(r["id"]) for r in conn.execute(f"SELECT r.id {BASE} WHERE {where} ORDER BY r.id").fetchall()]
    flagged = [str(i) for i in ids if assessment.readiness(conn, i)["level"] != assessment.LEVEL_READY]
    return f"r.id IN ({', '.join(flagged)})" if flagged else "FALSE"


def _filters(base_where: str, *, q: str | None, department: str | None, doc_type: str | None, jurisdiction: str | None,
             date_from: str | None, date_to: str | None, status: str | None, publication: str | None):
    where = [base_where]
    params: list[Any] = []
    if q and q.strip():
        like = f"%{q.strip()}%"
        where.append(
            "(r.canonical_go_id ILIKE ? OR r.go_number_raw ILIKE ? OR d.file_name ILIKE ? OR EXISTS ("
            "SELECT 1 FROM go_fields f WHERE f.record_id = r.id AND f.superseded_by IS NULL "
            "AND f.field_name IN ('subject', 'go_number', 'department') AND f.normalized_value ILIKE ?))"
        )
        params += [like, like, like, like]
    if department:
        where.append(_FIELD.format(col="normalized_value", name="department") + " = ?")
        params.append(department)
    if doc_type:
        where.append(_LATEST.format(col="document_type") + " = ?")
        params.append(doc_type)
    if jurisdiction:
        where.append("(SELECT j.jurisdiction_type FROM go_jurisdiction j WHERE j.record_id = r.id) = ?")
        params.append(jurisdiction)
    if date_from:
        where.append(_FIELD.format(col="normalized_value", name="go_date") + " >= ?")
        params.append(date_from)
    if date_to:
        where.append(_FIELD.format(col="normalized_value", name="go_date") + " <= ?")
        params.append(date_to)
    if status:
        where.append("r.status = ?")
        params.append(status)
    if publication:
        where.append("r.publication_status = ?")
        params.append(publication)
    return " AND ".join(where), params


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    out: dict[str, int] = {}
    for kind in KINDS:
        row = conn.execute(f"SELECT COUNT(*) AS n {BASE} WHERE {_where(conn, kind)}").fetchone()
        out[kind] = int(row["n"])
    return out


def search(conn: sqlite3.Connection, kind: str, *, q: str | None = None, department: str | None = None,
           doc_type: str | None = None, jurisdiction: str | None = None, date_from: str | None = None,
           date_to: str | None = None, status: str | None = None, publication: str | None = None,
           sort: str = "id", desc: bool = True, page: int = 1, page_size: int = 25,
           with_eligibility: bool = False) -> tuple[list[dict[str, Any]], int]:
    if kind not in KINDS:
        raise KeyError(kind)
    where, params = _filters(_where(conn, kind), q=q, department=department, doc_type=doc_type, jurisdiction=jurisdiction,
                             date_from=date_from, date_to=date_to, status=status, publication=publication)
    total = int(conn.execute(f"SELECT COUNT(*) AS n {BASE} WHERE {where}", params).fetchone()["n"])
    order = SORTS.get(sort, "r.id") + (" DESC" if desc else " ASC") + ", r.id DESC"
    page = max(1, page)
    rows = conn.execute(
        f"""
        SELECT r.id, r.status, r.publication_status, r.canonical_go_id, r.go_url_slug,
               r.reviewed_by, r.reviewed_at, r.review_note, r.published_at, r.published_by,
               r.withdrawn_at, r.withdrawn_by, r.withdrawn_reason, d.file_name, s.name AS source_name,
               {_FIELD.format(col='normalized_value', name='go_number')} AS go_number,
               {_FIELD.format(col='normalized_value', name='go_date')} AS go_date,
               {_FIELD.format(col='normalized_value', name='department')} AS department,
               {_FIELD.format(col='value', name='subject')} AS subject,
               {_LATEST.format(col='document_type')} AS document_type,
               {_LATEST.format(col='recommendation')} AS recommendation,
               (SELECT j.jurisdiction_type FROM go_jurisdiction j WHERE j.record_id = r.id) AS jurisdiction_type
        {BASE} WHERE {where}
        ORDER BY {order} LIMIT ? OFFSET ?
        """,
        params + [page_size, (page - 1) * page_size],
    ).fetchall()
    result = [dict(r) for r in rows]
    # What a row says about readiness is computed now, never read back.
    for r in result:
        fresh = assessment.current(conn, int(r["id"]))
        r["document_type"], r["recommendation"] = fresh["document_type"], fresh["recommendation"]
        r["human_exception"] = bool(overrides.covered_keys(conn, int(r["id"])))
    if with_eligibility:
        from . import record_publication

        for r in result:
            e = record_publication.eligibility(conn, int(r["id"]))
            r["eligible"] = e["eligible"]
            r["blocker_codes"] = [b["code"] for b in e["blockers"]]
    return result, total


def filter_options(conn: sqlite3.Connection) -> dict[str, list[str]]:
    deps = conn.execute(
        "SELECT DISTINCT normalized_value AS v FROM go_fields WHERE field_name = 'department' "
        "AND superseded_by IS NULL ORDER BY v"
    ).fetchall()
    return {
        "departments": [r["v"] for r in deps if r["v"]],
        "doc_types": ["GO", "AMENDMENT", "CORRIGENDUM", "CIRCULAR_OTHER", "NON_GO", "UNKNOWN"],
        "jurisdictions": ["STATEWIDE", "SINGLE_DISTRICT", "MULTI_DISTRICT", "UNKNOWN", "NOT_APPLICABLE"],
    }
