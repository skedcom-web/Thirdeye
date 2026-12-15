"""The staff view of one district's orders (BP10 G3a). Read-only: nothing here
writes, approves or publishes.

Which orders belong to a district comes from district_rules (jurisdiction
evidence and the district field), never from a department, an office address
or a citizen's choice. Unlike the review queues it lists every state, so an
approved order that is not yet published cannot drop out of sight.

The operative passage is found for display only: the first mention of the
district after the order's own "after careful examination" words. Stored
evidence is never changed."""

from __future__ import annotations

import re
import sqlite3

from .. import assessment, district_rules, record_publication

PAGE_SIZE = 25
OPERATIVE, BEFORE, RECORDED, REVIEWER, FIELD = "operative", "before", "recorded", "reviewer", "field"
LABELS = {
    OPERATIVE: "Operative passage",
    BEFORE: "Background or proposal, before the operative part",
    RECORDED: "Recorded evidence; position in the order not determined",
    REVIEWER: "Evidence given by a reviewer",
    FIELD: "From the single district field, not jurisdiction evidence",
}
_OPENING = re.compile(r"after\s+careful(?:ly)?\s+(?:examination|consideration)|(?:have|has)\s+carefully\s+examined", re.I)
_END = re.compile(r"\(\s*BY\s+ORDER\s+OF\s+THE\s+GOVERNOR", re.I)


def _flat(text: str) -> str:
    return " ".join((text or "").split())


def _naming(district: str) -> re.Pattern:
    names = sorted({district, *district_rules.spellings(district)}, key=len, reverse=True)
    return re.compile(r"(?<![A-Za-z])(?:" + "|".join(map(re.escape, names)) + r")(?![A-Za-z])", re.I)


def operative_span(pages: dict[int, str]) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """(start, end) of the operative part as (page, offset) in whitespace-
    collapsed page text, or None when the order has no recognised opening."""
    start = None
    for number in sorted(pages):
        text = pages[number]
        if start is None:
            opening = _OPENING.search(text)
            if opening is None:
                continue
            start = (number, opening.start())
        end = _END.search(text, start[1] if number == start[0] else 0)
        if end:
            return start, (number, end.start())
    if start is None:
        return None
    last = max(pages)
    return start, (last, len(pages[last]))


def _snippet(text: str, at: int, low: int, high: int, before: int = 220, after: int = 160) -> str:
    """A stretch of `text` around `at`, kept within [low, high), cut at words."""
    a, b = max(low, at - before), min(high, at + after)
    if a > low:
        a = text.find(" ", a, at) + 1 or a
    if b < high:
        cut = text.rfind(" ", at, b)
        b = cut if cut > at else b
    return ("…" if a > 0 else "") + text[a:b].strip() + ("…" if b < len(text) else "")


def _operative_quote(pages: dict[int, str], span, naming: re.Pattern) -> dict | None:
    if span is None:
        return None
    (first, first_at), (last, last_at) = span
    for number in range(first, last + 1):
        text = pages.get(number, "")
        low, high = (first_at if number == first else 0), (last_at if number == last else len(text))
        found = naming.search(text, low, high)
        if found:
            return {"kind": OPERATIVE, "page": number, "text": _snippet(text, found.start(), low, high)}
    return None


def _place(pages: dict[int, str], span, page: int, quote: str, naming: re.Pattern) -> str:
    """Whether a stored quote sits before the operative part or inside it."""
    text, stored = pages.get(page, ""), _flat(quote)
    at = text.find(stored[:80]) if stored else -1
    if span is None or at < 0:
        return RECORDED
    named = naming.search(stored)
    position = (page, at + (named.start() if named else 0))
    if position < span[0]:
        return BEFORE
    return OPERATIVE if position < span[1] else RECORDED


def evidence_for(conn: sqlite3.Connection, record_id: int, extraction_id: int, district: str) -> list[dict]:
    """What supports this district on this order, the operative passage first."""
    pages = {int(r["page_number"]): _flat(r["text"]) for r in conn.execute(
        "SELECT page_number, text FROM extraction_pages WHERE extraction_id = ?", (extraction_id,)).fetchall()}
    span, naming = operative_span(pages), _naming(district)
    decided = conn.execute("SELECT origin, evidence_page, evidence_text FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    by_reviewer = decided is not None and decided["origin"] == "corrected"

    items: list[dict] = []
    operative = _operative_quote(pages, span, naming)
    if operative:
        items.append(operative)
    stored = [(e["page"], e["text"]) for e in district_rules.evidence(conn, record_id) if district in e["districts"]]
    if decided is not None and decided["evidence_text"] and decided["evidence_page"] and naming.search(_flat(decided["evidence_text"])):
        stored.append((int(decided["evidence_page"]), decided["evidence_text"]))
    for page, quote in stored:
        kind = REVIEWER if by_reviewer else _place(pages, span, page, quote, naming)
        if kind == OPERATIVE and operative and page == operative["page"]:
            continue  # the same passage, already shown
        text = _flat(quote)
        text = text if len(text) <= 420 else text[:420].rsplit(" ", 1)[0] + "…"
        if not any(i["page"] == page and i["text"] == text for i in items):
            items.append({"kind": kind, "page": page, "text": text})

    if not stored:
        field = conn.execute(
            "SELECT normalized_value, source_page, source_text FROM go_fields"
            " WHERE record_id = ? AND field_name = 'district' AND superseded_by IS NULL", (record_id,)).fetchone()
        if field is not None and district_rules.canonical(field["normalized_value"]) == district:
            items.append({"kind": FIELD, "page": int(field["source_page"]), "text": _flat(field["source_text"])[:420]})
    for item in items:
        item["label"] = LABELS[item["kind"]]
    return items


def _checks(conn: sqlite3.Connection, record_id: int, status: str, publication_status: str) -> tuple[list[dict], list[dict]]:
    """Blockers and warnings, computed now from the current values."""
    if status == "approved" and publication_status != "published":
        e = record_publication.eligibility(conn, record_id)
        return e["blockers"], e["warnings"]
    reasons = assessment.current(conn, record_id)["reasons"]
    blockers = [r for r in reasons if r["severity"] in ("block", "missing", "duplicate")]
    return blockers, [r for r in reasons if r["severity"] == "warn"]


def district_counts(conn: sqlite3.Connection) -> dict[str, int]:
    counts: dict[str, int] = {}
    for names in district_rules.districts_by_record(conn).values():
        for name in names:
            counts[name] = counts.get(name, 0) + 1
    return counts


def listing(conn: sqlite3.Connection, district: str, page: int = 1) -> tuple[list[dict], int]:
    """One page of the orders naming `district`, newest first, any state."""
    named = district_rules.districts_by_record(conn)
    ids = [record_id for record_id, names in named.items() if district in names]
    if not ids:
        return [], 0
    marks = ", ".join("?" for _ in ids)
    rows = conn.execute(
        f"""
        SELECT r.id, r.status, r.publication_status, r.document_id, r.extraction_id, r.go_identifier,
               MIN(CASE WHEN f.field_name = 'go_number' THEN f.normalized_value END) AS go_number,
               MIN(CASE WHEN f.field_name = 'go_date' THEN f.normalized_value END) AS go_date,
               MIN(CASE WHEN f.field_name = 'subject' THEN f.normalized_value END) AS subject,
               MIN(j.jurisdiction_type) AS jurisdiction_type
          FROM go_records r
          LEFT JOIN go_fields f ON f.record_id = r.id AND f.superseded_by IS NULL
          LEFT JOIN go_jurisdiction j ON j.record_id = r.id
         WHERE r.id IN ({marks})
         GROUP BY r.id
        """, ids).fetchall()
    ordered = sorted((dict(r) for r in rows), key=lambda r: (r["go_date"] or "", r["id"]), reverse=True)
    shown = ordered[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    from ..facts import store as facts_store

    waiting = facts_store.waiting_counts(conn, [r["id"] for r in shown])
    for row in shown:
        row["facts_waiting"] = waiting.get(row["id"], 0)
        row["others"] = [n for n in named[row["id"]] if n != district]
        row["evidence"] = evidence_for(conn, row["id"], row["extraction_id"], district)
        row["blockers"], row["warnings"] = _checks(conn, row["id"], row["status"], row["publication_status"])
    return shown, len(ordered)
