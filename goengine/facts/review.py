"""Human review of facts (BP10 design 4.2 and 5): confirm, correct, reject,
unresolved, add.

Software proposals live in the fact tables and are never changed. A decision is
a new row in `fact_reviews` that keeps who, when, the page, the words, the
value the software had (`seen_value`) and the value decided. The latest row of a
fact is its state; earlier rows stay. One decision per fact: there is no
confirm-all. Every decision is also an audit_log entry, in the same transaction.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from decimal import Decimal, InvalidOperation

from .. import audit
from ..db import utcnow
from . import READER_VERSION
from .tx import atomic

SECTIONS = {
    "procurement_references": "References", "go_amount_facts": "Amounts", "go_cost_lines": "Cost table",
    "go_parties": "Parties", "go_places": "Places",
}

# What a person may change, and what the value may be.
_KINDS = ("TENDER", "RATE_CONTRACT", "LOA", "PURCHASE_ORDER", "WORK_ORDER", "QUOTATION", "PROPOSAL", "LETTER",
          "PROCEEDINGS", "FINANCE_FILE", "UNKNOWN")
_AMOUNT_TYPES = ("SANCTION", "EARMARK", "ESTIMATE", "PROPOSED", "ANNOUNCED", "CENTRAL_APPROVAL", "STATE_SHARE",
                 "CENTRAL_SHARE", "UNIT_PRICE", "TAX", "TENDER_VALUE", "ORDER_VALUE", "RELEASE", "PAYMENT", "REMUNERATION",
                 "DELEGATED_LIMIT", "DEPOSIT", "OTHER", "UNCLASSIFIED")
_PARTY_ROLES = ("SANCTIONING_DEPARTMENT", "PROJECT_BODY", "BUYER", "OPERATOR", "BENEFICIARY_ORGANISATION",
                "REGISTRATION_OFFICE", "IMPLEMENTING_BODY", "NAMED_FIRM")
_PLACE_ROLES = ("DEPLOYMENT", "APPLICABILITY", "REGISTRATION", "OFFICE", "MENTIONED")
_ROW_KINDS = ("ITEM", "SUBTOTAL", "TOTAL")
FIELDS: dict[str, dict[str, tuple]] = {
    "procurement_references": {"printed_text": ("text",), "kind": ("enum", _KINDS)},
    "go_amount_facts": {"value_rupees": ("amount",), "amount_type": ("enum", _AMOUNT_TYPES)},
    "go_cost_lines": {"description": ("text",), "quantity": ("number",), "unit_price": ("number",),
                      "line_total": ("number",), "row_kind": ("enum", _ROW_KINDS)},
    "go_parties": {"name": ("text",), "role": ("enum", _PARTY_ROLES)},
    "go_places": {"name": ("text",), "place_role": ("enum", _PLACE_ROLES)},
}
SHOWN = {
    "procurement_references": ("printed_text", "kind", "kind_group"),
    "go_amount_facts": ("value_rupees", "amount_type", "unit_as_printed"),
    "go_cost_lines": ("description", "quantity", "unit_price", "line_total", "row_kind"),
    "go_parties": ("name", "role"),
    "go_places": ("name", "place_role", "district_printed"),
}


class FactReviewError(ValueError):
    """The decision cannot be recorded; the message says why."""


def _text(value) -> str:
    return "" if value is None else str(value)


def shown_value(row) -> dict:
    """The value a person is looking at, as stored text, for `seen_value`."""
    return {name: (_text(row[name]) if row[name] is not None else None) for name in SHOWN[row["_table"]]}


def _load(conn: sqlite3.Connection, record_id: int, table: str, fact_id: int) -> dict:
    if table not in FIELDS:
        raise FactReviewError("unknown kind of fact")
    record = conn.execute("SELECT id, publication_status, extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if record is None:
        raise LookupError(f"no record {record_id}")
    if record["publication_status"] == "published":
        raise FactReviewError("This order is published, so its facts cannot be reviewed. Withdraw it first.")
    row = conn.execute(f"SELECT * FROM {table} WHERE id = ? FOR UPDATE", (fact_id,)).fetchone()
    if row is None or int(row["record_id"]) != record_id:
        raise FactReviewError("That fact does not belong to this record.")
    out = dict(row)
    out["_table"] = table
    return out


def _page(conn: sqlite3.Connection, record_id: int, page) -> int:
    try:
        page = int(page)
    except (TypeError, ValueError):
        raise FactReviewError("Give the page of the order that says so.") from None
    pages = conn.execute("SELECT e.page_count FROM go_records r JOIN extractions e ON e.id = r.extraction_id WHERE r.id = ?",
                         (record_id,)).fetchone()["page_count"]
    if not 1 <= page <= pages:
        raise FactReviewError(f"Give a page from 1 to {pages}.")
    return page


def _clean(table: str, changes: dict) -> dict:
    allowed = FIELDS[table]
    out = {}
    for name, value in changes.items():
        if name not in allowed:
            raise FactReviewError(f"{name} cannot be changed on this kind of fact.")
        kind = allowed[name]
        value = _text(value).strip()
        if value == "":
            continue
        if kind[0] == "enum":
            if value not in kind[1]:
                raise FactReviewError(f"{name} must be one of: {', '.join(kind[1])}.")
        elif kind[0] in ("number", "amount"):
            try:
                number = Decimal(value.replace(",", ""))
            except InvalidOperation:
                raise FactReviewError(f"{name} must be a number.") from None
            if number < 0:
                raise FactReviewError(f"{name} cannot be negative.")
            value = str(number)
        out[name] = value
    return out


def _record(conn, row: dict, decision: str, reviewer: str, *, corrected: dict | None, page, quote, note) -> int:
    seen = json.dumps(shown_value(row), ensure_ascii=False)
    previous = conn.execute("SELECT id, decision, corrected FROM fact_reviews WHERE fact_table = ? AND fact_id = ?"
                            " ORDER BY id DESC LIMIT 1", (row["_table"], row["id"])).fetchone()
    document = conn.execute("SELECT d.sha256 FROM go_records r JOIN documents d ON d.id = r.document_id WHERE r.id = ?",
                            (row["record_id"],)).fetchone()
    cur = conn.execute(
        "INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, corrected, page_number, quote, reviewer,"
        " reviewed_at, note, seen_value) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (row["record_id"], row["_table"], row["id"], decision,
         json.dumps(corrected, ensure_ascii=False) if corrected is not None else None, page, quote, reviewer, utcnow(),
         (note or "").strip() or None, seen))
    audit.record(
        conn, action={"CONFIRMED": "fact.confirmed", "CORRECTED": "fact.corrected", "REJECTED": "fact.rejected",
                      "UNRESOLVED": "fact.unresolved"}[decision],
        entity_type="go_record", entity_id=int(row["record_id"]), actor=reviewer, field_name=row["_table"],
        before_value=seen, after_value=json.dumps(corrected, ensure_ascii=False) if corrected else decision,
        detail={"fact_table": row["_table"], "fact_id": int(row["id"]), "review_id": int(cur.lastrowid),
                "page": page, "quote": quote, "note": (note or "").strip() or None,
                "fact_page": row["page_number"], "fact_quote": row["quote"],
                "document_sha256": document["sha256"] if document else None,
                "supersedes_review_id": int(previous["id"]) if previous else None,
                "previous_decision": previous["decision"] if previous else None,
                "previous_corrected": json.loads(previous["corrected"]) if previous and previous["corrected"] else None})
    return int(cur.lastrowid)


def _decide(conn, record_id, table, fact_id, reviewer, decision, *, changes=None, page=None, quote=None, note=None) -> int:
    if not (reviewer or "").strip():
        raise FactReviewError("A reviewer identity is required.")
    with atomic(conn):
        row = _load(conn, record_id, table, fact_id)
        corrected = None
        if decision == "CORRECTED":
            corrected = _clean(table, changes or {})
            if not corrected:
                raise FactReviewError("Give the corrected value.")
            page = _page(conn, record_id, page)
            if len((quote or "").split()) < 1:
                raise FactReviewError("Copy the words from the order that support the correction.")
            if not (note or "").strip():
                raise FactReviewError("Give the reason for the correction.")
            quote = " ".join(quote.split())
        elif decision == "REJECTED":
            if not (note or "").strip():
                raise FactReviewError("Give the reason for rejecting it.")
            page, quote = None, None
        elif decision == "UNRESOLVED":
            if not (note or "").strip():
                raise FactReviewError("Say why it cannot be decided yet.")
            page, quote = None, None
        else:
            page, quote = None, None
        return _record(conn, row, decision, reviewer.strip(), corrected=corrected, page=page, quote=quote, note=note)


def confirm(conn, record_id: int, table: str, fact_id: int, *, reviewer: str, note: str | None = None) -> int:
    return _decide(conn, record_id, table, fact_id, reviewer, "CONFIRMED", note=note)


def correct(conn, record_id: int, table: str, fact_id: int, *, reviewer: str, changes: dict, page, quote: str,
            note: str) -> int:
    return _decide(conn, record_id, table, fact_id, reviewer, "CORRECTED", changes=changes, page=page, quote=quote,
                   note=note)


def reject(conn, record_id: int, table: str, fact_id: int, *, reviewer: str, note: str) -> int:
    return _decide(conn, record_id, table, fact_id, reviewer, "REJECTED", note=note)


def unresolved(conn, record_id: int, table: str, fact_id: int, *, reviewer: str, note: str) -> int:
    """A person looked and cannot decide yet. The fact stays outstanding."""
    return _decide(conn, record_id, table, fact_id, reviewer, "UNRESOLVED", note=note)


_REQUIRED = {
    "procurement_references": ("printed_text",), "go_amount_facts": ("value_rupees", "amount_type"),
    "go_cost_lines": ("description", "line_total"), "go_parties": ("name", "role"), "go_places": ("name", "place_role"),
}


def add(conn, record_id: int, table: str, *, reviewer: str, values: dict, page, quote: str, note: str | None = None) -> int:
    """A fact the software missed, entered by a person with its page and words.
    It is a human entry (no software confidence) and is confirmed by its author."""
    if table not in FIELDS:
        raise FactReviewError("unknown kind of fact")
    if not (reviewer or "").strip():
        raise FactReviewError("A reviewer identity is required.")
    with atomic(conn):
        record = conn.execute("SELECT id, extraction_id, publication_status FROM go_records WHERE id = ? FOR UPDATE",
                              (record_id,)).fetchone()
        if record is None:
            raise LookupError(f"no record {record_id}")
        if record["publication_status"] == "published":
            raise FactReviewError("This order is published, so its facts cannot be changed. Withdraw it first.")
        values = _clean(table, values)
        missing = [n for n in _REQUIRED[table] if n not in values]
        if missing:
            raise FactReviewError("Give " + ", ".join(missing).replace("_", " ") + ".")
        page = _page(conn, record_id, page)
        quote = " ".join((quote or "").split())
        if not quote:
            raise FactReviewError("Copy the words from the order that say so.")
        key = "human|" + hashlib.sha1(json.dumps([table, values, page, quote], sort_keys=True).encode()).hexdigest()[:16]
        base = {"record_id": record_id, "extraction_id": record["extraction_id"], "page_number": page, "quote": quote,
                "match_key": key, "method": "human_entry", "method_version": READER_VERSION, "confidence": None,
                "origin": "human", "created_at": utcnow(), "created_by": reviewer.strip()}
        row = {**base, "printed_text": values.get("printed_text") or values.get("name") or values.get("description")
               or values.get("value_rupees") or quote[:80]}
        if table == "procurement_references":
            row.update(kind=values.get("kind", "UNKNOWN"),
                       kind_group="PROCUREMENT" if values.get("kind") in _KINDS[:6] else "FILE")
        elif table == "go_amount_facts":
            row.update(amount_type=values["amount_type"], value_rupees=values["value_rupees"], unit_as_printed=None)
        elif table == "go_cost_lines":
            row.update(table_page=page, table_index=0, row_index=0, row_kind=values.get("row_kind", "ITEM"),
                       description=values.get("description"), quantity=values.get("quantity"),
                       unit_price=values.get("unit_price"), line_total=values.get("line_total"), cells="{}")
        elif table == "go_parties":
            row.update(name=values["name"], role=values["role"])
        else:
            row.update(name=values["name"], place_role=values["place_role"])
        cur = conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})", list(row.values()))
        fact_id = int(cur.lastrowid)
        added = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (fact_id,)).fetchone()
        full = dict(added)
        full["_table"] = table
        _record(conn, full, "CONFIRMED", reviewer.strip(), corrected=None, page=None, quote=None,
                note=(note or "").strip() or "added by the reviewer")
        audit.record(conn, action="fact.added", entity_type="go_record", entity_id=record_id, actor=reviewer.strip(),
                     field_name=table, after_value=json.dumps(shown_value(full), ensure_ascii=False),
                     detail={"fact_table": table, "fact_id": fact_id, "page": page, "quote": quote})
        return fact_id
