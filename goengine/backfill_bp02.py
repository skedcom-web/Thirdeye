"""One-off, explicit BP02 backfill: derive the new structured data and an
assessment for records extracted before BP02.

Additive and non-destructive. It never touches go_fields, go_field_candidates,
review state, publication state, documents or PDFs. It only INSERTs rows into
go_jurisdiction(+districts), go_financial_entries, go_references and
record_assessments, computed from each record's stored page text, and skips any
record that already has a jurisdiction row. Run with `thirdeye backfill-bp02`.
"""

from __future__ import annotations

import sqlite3

from . import assessment
from .extraction import metadata as M
from .extraction.text import PageText


def backfill(conn: sqlite3.Connection, *, record_ids: list[int] | None = None, dry_run: bool = False) -> dict:
    ids = record_ids
    if ids is None:
        ids = [int(r["id"]) for r in conn.execute(
            "SELECT r.id FROM go_records r WHERE NOT EXISTS (SELECT 1 FROM go_jurisdiction j WHERE j.record_id = r.id) ORDER BY r.id"
        ).fetchall()]
    done, skipped = [], []
    for rid in ids:
        rec = conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (rid,)).fetchone()
        if rec is None:
            skipped.append((rid, "no such record"))
            continue
        if conn.execute("SELECT 1 FROM go_jurisdiction WHERE record_id = ?", (rid,)).fetchone():
            skipped.append((rid, "already has structured data"))
            continue
        pages = [PageText(int(p["page_number"]), p["text"]) for p in conn.execute(
            "SELECT page_number, text FROM extraction_pages WHERE extraction_id = ? ORDER BY page_number",
            (rec["extraction_id"],)).fetchall()]
        if dry_run:
            done.append(rid)
            continue
        md = M.extract_metadata(pages)
        M.persist_structured(conn, rid, md)
        assessment.assess_and_store(conn, rid, actor="system:bp02-backfill")
        done.append(rid)
    return {"processed": done, "skipped": skipped, "dry_run": dry_run}
