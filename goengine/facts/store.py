"""Storing what the readers propose (BP10 design 3.7). Only the new fact tables
are written. Facts are append-only: a reading that is already there is left
alone, and a fact that has a person's decision is never touched. If a later
reading differs from a reviewed fact, a note goes to the audit log for a person.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3

from .. import audit
from ..db import utcnow
from ..extraction.text import load_pages
from ..extraction import tables as tableengine
from . import READER_VERSION, read_facts
from .tx import atomic

_WORST = ("agrees", "cannot check", "rounding difference", "mismatch")
TABLES = ("procurement_references", "go_amount_facts", "go_cost_lines", "go_parties", "go_places")
SYSTEM = audit.SYSTEM_ACTOR


def _common(record: sqlite3.Row, page: int, quote: str, printed: str, key: str, confidence: float | None,
            method: str, actor: str, origin: str = "extracted") -> dict:
    return {"record_id": record["id"], "extraction_id": record["extraction_id"], "page_number": page,
            "quote": quote, "printed_text": printed, "match_key": key, "method": method,
            "method_version": READER_VERSION, "confidence": confidence, "origin": origin,
            "created_at": utcnow(), "created_by": actor}


def _insert(conn: sqlite3.Connection, table: str, row: dict) -> int | None:
    """One new fact, or None if this reading is already stored."""
    cur = conn.execute(
        f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)}) "
        "ON CONFLICT (record_id, match_key, method_version) DO NOTHING", list(row.values()))
    return cur.lastrowid


def _digest(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()[:10]


def amount_context(a: dict) -> str | None:
    """facts-1.2: where the figure stands and, for a repeat, which statement it
    repeats. Kept in the amount's `subject` column, which no reader filled before."""
    if not a.get("context"):
        return None
    out = a["context"]
    if a.get("repeats"):
        lead = a["repeats"]
        out += f"; same figure as the {lead['amount_type'].lower().replace('_', ' ')} in the {lead['context']} on page {lead['page']}"
    elif a.get("times_stated", 1) > 1:
        out += f"; the leading statement of a figure stated {a['times_stated']} times"
    return out


def read_record(conn: sqlite3.Connection, record_id: int, *, actor: str = SYSTEM) -> dict:
    """Reads facts for one record into the new tables. Returns how many of each
    were added. Nothing in go_records, go_fields or any older table is written."""
    record = conn.execute("SELECT id, extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if record is None:
        raise LookupError(f"no record {record_id}")
    pages = load_pages(conn, int(record["extraction_id"]))
    tables = tableengine.load(conn, int(record["extraction_id"]))
    facts = read_facts(pages, tables)
    added = {t: 0 for t in TABLES}
    skipped_reviewed: list[str] = []

    with atomic(conn):
        for ref in facts["references"]:
            first = ref["occurrences"][0]
            row = {**_common(record, first["page"], first["quote"], ref["printed_text"], ref["match_key"], 0.7,
                             "reference-grammar", actor),
                   "kind": ref["kind"], "kind_group": ref["kind_group"], "prefix": ref["prefix"], "serial": ref["serial"],
                   "groups": json.dumps(ref["groups"]), "body": ref["body"], "year": ref["year"], "suffix": ref["suffix"],
                   "ref_date": ref["date"]}
            new_id = _insert(conn, "procurement_references", row)
            if new_id is None:
                continue
            added["procurement_references"] += 1
            for o in ref["occurrences"]:
                conn.execute(
                    "INSERT INTO procurement_reference_occurrences (reference_id, page_number, quote, printed_text, described_as,"
                    " kind_suggested, date_printed, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (reference_id, page_number, quote) DO NOTHING",
                    (new_id, o["page"], o["quote"], o["printed_text"], o.get("described_as"), o["kind_suggested"],
                     o["date_printed"], utcnow()))

        cost_ids: dict[tuple, int] = {}
        results = {}
        for c in facts["checks"]:
            if c["check"] in ("line", "subtotal", "total") and "row_index" in c:
                # facts-1.2: a reconciled figure is not an independent agreement.
                # The column allows the four results of design 3.3 only, so it
                # says "cannot check" and the reconciliation is kept in `cells`.
                result = "cannot check" if c["result"] == "reconciled" else c["result"]
                key = (c["page"], c["table_index"], c["row_index"])
                # several columns of one row: the row keeps its least favourable result
                if _WORST.index(result) > _WORST.index(results.get(key, "agrees")):
                    results[key] = result
                else:
                    results.setdefault(key, result)
        for line in facts["cost_lines"]:
            printed = line["total_printed"] or " ".join(str(v) for v in line["printed"].values()) or line["description"] or "-"
            key = f"{line['table_page']}|{line['table_index']}|{line['row_index']}|{_digest(printed, line['description'])}"
            cells = json.dumps({"printed": line["printed"], "certain": line["certain"], "columns": line["columns"],
                                "heading_unit": line["unit"], "unit_note": line["unit_note"], "scale": line["scale"],
                                "line_total_rupees": line["line_total_rupees"], "incomplete_table": line["incomplete_table"],
                                "boxes": line["boxes"], "continued_table": line["continued_table"],
                                "readings": line.get("readings"), "resolved": line.get("resolved"),
                                "unit_resolved": line.get("unit_resolved")}, ensure_ascii=False)
            row = {**_common(record, line["page"], (line["description"] or printed)[:300] or printed, printed[:300], key, 0.6,
                             "ruled-grid-table", actor),
                   "table_page": line["table_page"], "table_index": line["table_index"], "row_index": line["row_index"],
                   "row_kind": line["row_kind"], "description": line["description"], "quantity": line["quantity"],
                   "unit": None, "unit_price": line["unit_price"], "tax_basis": line["tax_basis"],
                   "line_total": line["line_total"], "cells": cells,
                   "check_result": results.get((line["page"], line["table_index"], line["row_index"]))}
            new_id = _insert(conn, "go_cost_lines", row)
            if new_id:
                added["go_cost_lines"] += 1
                cost_ids[(line["table_page"], line["table_index"], line["row_index"])] = new_id

        for a in facts["amounts"]:
            key = f"{a['amount_type']}|{a['value_rupees']}|p{a['page']}|{_digest(a['quote'])}"
            row = {**_common(record, a["page"], a["quote"] or a["unit_as_printed"], a["unit_as_printed"] or str(a["value_rupees"]),
                             key, 0.6, "amount-reader", actor),
                   "amount_type": a["amount_type"], "value_rupees": a["value_rupees"], "unit_as_printed": a["unit_as_printed"],
                   "stage": a["stage"], "subject": amount_context(a), "cost_line_id": None, "financial_entry_id": None}
            if _insert(conn, "go_amount_facts", row):
                added["go_amount_facts"] += 1

        for p in facts["parties"]:
            row = {**_common(record, p["page"], p["quote"], p["printed_text"], p["match_key"], p["confidence"],
                             "role-wording", actor), "name": p["name"], "role": p["role"], "role_words": p["role_words"]}
            if _insert(conn, "go_parties", row):
                added["go_parties"] += 1
        for p in facts["places"]:
            row = {**_common(record, p["page"], p["quote"], p["printed_text"], p["match_key"], p["confidence"],
                             "district-wording", actor), "name": p["name"], "district_printed": p["district_printed"],
                   "place_role": p["place_role"], "role_words": p["role_words"]}
            if _insert(conn, "go_places", row):
                added["go_places"] += 1

        # A reviewed fact the new reading no longer matches is a note for a person.
        for table, keys in (("procurement_references", {r["match_key"] for r in facts["references"]}),
                            ("go_parties", {p["match_key"] for p in facts["parties"]}),
                            ("go_places", {p["match_key"] for p in facts["places"]})):
            for r in conn.execute(
                    f"SELECT t.id, t.match_key FROM {table} t WHERE t.record_id = ? AND t.method_version <> ? "
                    "AND EXISTS (SELECT 1 FROM fact_reviews f WHERE f.fact_table = ? AND f.fact_id = t.id)",
                    (record_id, READER_VERSION, table)).fetchall():
                if r["match_key"] not in keys:
                    skipped_reviewed.append(f"{table}#{r['id']}")
        audit.record(conn, action="facts.read", entity_type="go_record", entity_id=record_id, actor=actor,
                     detail={"reader_version": READER_VERSION, "added": added,
                             "reviewed_facts_not_matched_by_this_reading": skipped_reviewed or None})
    return added


def current_extraction(conn: sqlite3.Connection, record_id: int) -> int | None:
    """The extraction the record now stands on. Facts read from an earlier
    extraction (before a re-read) stay stored; they are shown only if a person
    added or decided on them (see `CURRENT`)."""
    record = conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()
    return None if record is None else int(record["extraction_id"])


# A fact belongs to what a person sees as the record's facts when it was read
# from the record's current extraction, or a person added it, or a person
# decided on it.
CURRENT = ("(t.origin = 'human' OR t.extraction_id = ? OR EXISTS "
           "(SELECT 1 FROM fact_reviews r WHERE r.fact_table = ? AND r.fact_id = t.id))")


def waiting_counts(conn: sqlite3.Connection, record_ids: list[int]) -> dict[int, int]:
    """Outstanding facts per record: no decision yet, or the latest one is
    UNRESOLVED. Only the facts a person sees (CURRENT)."""
    if not record_ids:
        return {}
    out = {i: 0 for i in record_ids}
    for record_id in record_ids:
        extraction = current_extraction(conn, record_id)
        for table in TABLES:
            r = conn.execute(
                f"SELECT COUNT(*) AS n FROM {table} t WHERE t.record_id = ? AND {CURRENT} AND COALESCE("
                "(SELECT f.decision FROM fact_reviews f WHERE f.fact_table = ? AND f.fact_id = t.id"
                " ORDER BY f.id DESC LIMIT 1), 'UNRESOLVED') = 'UNRESOLVED'",
                (record_id, extraction, table, table)).fetchone()
            out[record_id] += int(r["n"])
    return out
