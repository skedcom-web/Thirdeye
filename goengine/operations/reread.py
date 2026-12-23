"""Re-reading one untouched record with the current extraction engine, in place.

The ordinary reprocess path (`pipeline.parse_document`) makes a new extraction
AND a new pending record. For an order already in the database that second
record collides with the first on its canonical id and is blocked as a
duplicate. A re-read instead gives the SAME record a fresh reading:

- only a record that no person has touched may be re-read: it is pending and
  unpublished, and `dedup.protection_reasons` finds no human trace (no
  correction, decision, fact review, override, publication, revision, saved or
  downloaded copy). Anything else is refused, never forced;
- the archived PDF is read again from the repository; the document row and its
  SHA-256 are never written;
- a new extraction (pages, OCR, tables) is made; the old extraction and its
  pages and tables stay as they were;
- new machine fields supersede the old ones (`superseded_by`), which stay;
- the machine-only structured rows (jurisdiction, financial entries, cited
  orders, field candidates) are replaced, and every row replaced is written in
  full to the append-only audit log first;
- facts are read under the current reader version; facts of the earlier
  reading stay in their tables (they are append-only) and are no longer shown
  as the current reading;
- the record is assessed again, and the re-read itself is an audit event.

Nothing is approved, published or decided. The record stays pending.
"""

from __future__ import annotations

import json
import sqlite3

from .. import audit
from ..db import utcnow
from . import dedup

MACHINE_ROWS = ("go_financial_entries", "go_references", "go_field_candidates")


class RereadRefused(RuntimeError):
    """The record may not be re-read; the message says why."""


def _rows(conn: sqlite3.Connection, sql: str, args: tuple) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, args).fetchall()]


def snapshot(conn: sqlite3.Connection, record_id: int) -> dict:
    """Everything a re-read replaces or supersedes, as it stands now."""
    record = dict(conn.execute("SELECT * FROM go_records WHERE id = ?", (record_id,)).fetchone())
    jurisdiction = _rows(conn, "SELECT * FROM go_jurisdiction WHERE record_id = ?", (record_id,))
    return {
        "record": record,
        "fields": _rows(conn, "SELECT * FROM go_fields WHERE record_id = ? AND superseded_by IS NULL ORDER BY id", (record_id,)),
        "jurisdiction": jurisdiction,
        "jurisdiction_districts": [d for j in jurisdiction for d in _rows(
            conn, "SELECT * FROM go_jurisdiction_districts WHERE jurisdiction_id = ? ORDER BY id", (j["id"],))],
        **{t: _rows(conn, f"SELECT * FROM {t} WHERE record_id = ? ORDER BY id", (record_id,)) for t in MACHINE_ROWS},
    }


def check_allowed(conn: sqlite3.Connection, record_id: int) -> None:
    record = conn.execute("SELECT status, publication_status FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if record is None:
        raise RereadRefused(f"no record {record_id}")
    # an earlier re-read is the only trace that does not stop another one
    reasons = [r for r in dedup.protection_reasons(conn, record_id) if r not in (dedup.REREAD, dedup.AUTO_ACCEPTED)]
    if record["status"] != "pending" or record["publication_status"] != "unpublished" or reasons:
        raise RereadRefused("This record carries a person's work and is not re-read: " + "; ".join(reasons or [record["status"]]))
    if conn.execute("SELECT 1 FROM go_jurisdiction WHERE record_id = ? AND origin <> 'extracted'", (record_id,)).fetchone():
        raise RereadRefused("Its jurisdiction was set by a person.")
    # Facts are stored once per (record, match_key, reader version): a re-read
    # with the same reader would find its unchanged facts already stored under
    # the earlier extraction, and the staff view, which shows the current
    # extraction's facts, would lose them. So a re-read needs a newer reader;
    # any change to what the engine reads, tables included, comes with one.
    from ..facts import READER_VERSION
    from ..facts.store import TABLES

    current = conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()["extraction_id"]
    for table in TABLES:
        if conn.execute(f"SELECT 1 FROM {table} WHERE record_id = ? AND extraction_id = ? AND origin <> 'human' "
                        "AND method_version = ?", (record_id, current, READER_VERSION)).fetchone():
            raise RereadRefused(f"It was already read with this engine ({READER_VERSION}); a re-read needs a newer one.")


def reread(conn: sqlite3.Connection, settings, record_id: int, *, actor: str) -> dict:
    """Re-read one untouched record in place, all of it or nothing (one
    transaction). Returns what changed."""
    from ..transactions import atomic

    with atomic(conn):
        return _reread(conn, settings, record_id, actor=actor)


def _reread(conn: sqlite3.Connection, settings, record_id: int, *, actor: str) -> dict:
    from .. import assessment, repository
    from ..certification import categorize
    from ..extraction import metadata as meta
    from ..extraction import ocr as ocrengine
    from ..extraction import tables as tableengine
    from ..extraction import text as textengine
    from ..facts import READER_VERSION
    from ..facts import store as facts_store

    check_allowed(conn, record_id)
    before = snapshot(conn, record_id)
    document_id = int(before["record"]["document_id"])
    old_extraction = int(before["record"]["extraction_id"])
    sha_before = conn.execute("SELECT sha256 FROM documents WHERE id = ?", (document_id,)).fetchone()["sha256"]

    # 1. a fresh reading of the archived file (the document row is not written)
    extraction_id = textengine.extract_document(conn, settings, document_id, actor=actor)
    path = repository.ensure_file_on_disk(settings, conn, document_id)
    ocrengine.apply_to_extraction(conn, extraction_id, path, actor=actor)
    tableengine.apply_to_extraction(conn, extraction_id, path)
    pages = textengine.load_pages(conn, extraction_id)
    categorize.categorize_document(conn, document_id, extraction_id, pages)
    meta._persist_normalized_pages(conn, extraction_id, pages)
    pages = textengine.load_pages(conn, extraction_id)
    metadata = meta.extract_metadata(pages, tableengine.load(conn, extraction_id))

    # 2. the record now stands on the new extraction; history first, then the change
    audit.record(conn, action="record.reread.replaced", entity_type="go_record", entity_id=record_id, actor=actor,
                 detail={"replaced_rows": {k: v for k, v in before.items() if k not in ("record", "fields")},
                         "superseded_fields": before["fields"], "previous_extraction_id": old_extraction})
    conn.execute("UPDATE go_records SET extraction_id = ? WHERE id = ?", (extraction_id, record_id))

    now = utcnow()
    old_by_name = {f["field_name"]: f for f in before["fields"]}
    changed_fields = {}
    for candidate in metadata.fields.values():
        new_id = conn.execute(
            "INSERT INTO go_fields (record_id, field_name, value, normalized_value, source_page, source_text, char_start,"
            " char_end, confidence, method, origin, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'extracted', ?, ?)",
            (record_id, candidate.field_name, candidate.value, candidate.normalized_value, candidate.source_page,
             candidate.source_text, candidate.char_start, candidate.char_end, candidate.confidence, candidate.method,
             now, actor)).lastrowid
        old = old_by_name.pop(candidate.field_name, None)
        if old is not None:
            conn.execute("UPDATE go_fields SET superseded_by = ? WHERE id = ?", (new_id, old["id"]))
            if old["value"] != candidate.value:
                changed_fields[candidate.field_name] = {"before": old["value"], "after": candidate.value}
        else:
            changed_fields[candidate.field_name] = {"before": None, "after": candidate.value}
    # a field the new reading no longer finds keeps its old value: never silently dropped
    kept_fields = sorted(old_by_name)

    winners = {(c.field_name, c.normalized_value) for c in metadata.fields.values()}
    conn.execute("DELETE FROM go_field_candidates WHERE record_id = ?", (record_id,))
    for c in metadata.candidates:
        if (c.field_name, c.normalized_value) not in winners:
            conn.execute("INSERT INTO go_field_candidates (record_id, field_name, value, source_page, source_text, confidence,"
                         " method) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         (record_id, c.field_name, c.value, c.source_page, c.source_text, c.confidence, c.method))

    # machine-only structured rows: replaced (their old content is in the audit event above)
    for j in before["jurisdiction"]:
        conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id = ?", (j["id"],))
    conn.execute("DELETE FROM go_jurisdiction WHERE record_id = ? AND origin = 'extracted'", (record_id,))
    conn.execute("DELETE FROM go_financial_entries WHERE record_id = ?", (record_id,))
    conn.execute("DELETE FROM go_references WHERE record_id = ?", (record_id,))
    meta.persist_structured(conn, record_id, metadata)
    conn.execute("INSERT INTO record_understanding (record_id, revision, payload, created_at) VALUES (?, ?, ?, ?)",
                 (record_id, meta.UNDERSTAND.REVISION, json.dumps(metadata.understanding, ensure_ascii=False), utcnow()))

    # 3. facts under the current reader, then a fresh assessment
    added = facts_store.read_record(conn, record_id, actor=actor)
    assessment.assess_and_store(conn, record_id, actor=actor)

    sha_after = conn.execute("SELECT sha256 FROM documents WHERE id = ?", (document_id,)).fetchone()["sha256"]
    if sha_after != sha_before:  # cannot happen (documents are immutable); checked all the same
        raise RuntimeError("the document's SHA-256 changed during a re-read")
    j = metadata.jurisdiction
    result = {"record_id": record_id, "previous_extraction_id": old_extraction, "extraction_id": extraction_id,
              "reader_version": READER_VERSION, "detector_version": tableengine.DETECTOR_VERSION,
              "fields_changed": changed_fields, "fields_kept_from_earlier_reading": kept_fields,
              "jurisdiction": None if j is None else {"type": j.jurisdiction_type, "method": j.method},
              "facts_added": added, "document_sha256": sha_after}
    audit.record(conn, action="record.reread", entity_type="go_record", entity_id=record_id, actor=actor, detail=result)
    return result

