"""What a fact looks like to staff and to citizens.

Staff see everything: the software's reading, its confidence, and the person's
decision apart. Citizens see only facts a person confirmed or corrected, on an
order that is published, with the page that supports each. Rejected and
unreviewed facts leave no trace on a public page.
"""

from __future__ import annotations

import json
import sqlite3

from .review import FIELDS, SECTIONS, SHOWN

ORDER = ("procurement_references", "go_amount_facts", "go_cost_lines", "go_parties", "go_places")
STATES = ("unreviewed", "confirmed", "corrected", "rejected")
_STATE_OF = {"CONFIRMED": "confirmed", "CORRECTED": "corrected", "REJECTED": "rejected"}

ROLE_WORDS = {
    "SANCTIONING_DEPARTMENT": "Issuing department", "PROJECT_BODY": "Project", "BUYER": "Named as buying body",
    "OPERATOR": "Named as operating body", "BENEFICIARY_ORGANISATION": "Named as receiving body",
    "REGISTRATION_OFFICE": "Office in whose name vehicles are registered", "IMPLEMENTING_BODY": "Named as implementing body",
    "NAMED_FIRM": "Named in the order",
}
AMOUNT_WORDS = {
    "SANCTION": "Sanctioned", "EARMARK": "Set apart", "ESTIMATE": "Estimated", "PROPOSED": "Proposed", "ANNOUNCED": "Announced",
    "CENTRAL_APPROVAL": "Approved by the Government of India", "STATE_SHARE": "State share", "CENTRAL_SHARE": "Central share",
    "UNIT_PRICE": "Unit price", "TAX": "Tax", "TENDER_VALUE": "Value put to tender", "ORDER_VALUE": "Order value",
    "RELEASE": "Released", "PAYMENT": "Paid", "REMUNERATION": "Remuneration", "DELEGATED_LIMIT": "Limit of power",
    "DEPOSIT": "Deposit", "OTHER": "Other amount", "UNCLASSIFIED": "Amount",
}
KIND_WORDS = {
    "TENDER": "Tender", "RATE_CONTRACT": "Rate contract", "LOA": "Letter of acceptance", "PURCHASE_ORDER": "Purchase order",
    "WORK_ORDER": "Work order", "QUOTATION": "Quotation", "PROPOSAL": "Proposal letter", "LETTER": "Letter",
    "PROCEEDINGS": "Proceedings", "FINANCE_FILE": "Finance file", "UNKNOWN": "Reference",
}


def _latest(conn: sqlite3.Connection, record_id: int) -> tuple[dict, dict]:
    """(latest decision, all decisions) keyed by (table, fact id)."""
    latest: dict = {}
    history: dict = {}
    for r in conn.execute("SELECT * FROM fact_reviews WHERE record_id = ? ORDER BY id", (record_id,)).fetchall():
        key = (r["fact_table"], int(r["fact_id"]))
        d = dict(r)
        d["corrected"] = json.loads(d["corrected"]) if d["corrected"] else None
        d["seen_value"] = json.loads(d["seen_value"]) if d["seen_value"] else None
        latest[key] = d
        history.setdefault(key, []).append(d)
    return latest, history


def _effective(table: str, row: dict, decision: dict | None) -> dict:
    """The reviewed value: the software's reading with a person's correction over it."""
    value = {name: row.get(name) for name in SHOWN[table]}
    page, quote = row["page_number"], row["quote"]
    if decision and decision["decision"] == "CORRECTED":
        value.update(decision["corrected"] or {})
        page, quote = decision["page_number"], decision["quote"]
    return {"value": value, "page": page, "quote": quote}


def staff(conn: sqlite3.Connection, record_id: int) -> dict:
    latest, history = _latest(conn, record_id)
    out = {}
    for table in ORDER:
        rows = []
        order = "id" if table != "go_cost_lines" else "table_page, table_index, row_index, id"
        for r in conn.execute(f"SELECT * FROM {table} WHERE record_id = ? ORDER BY {order}", (record_id,)).fetchall():
            row = dict(r)
            decision = latest.get((table, int(row["id"])))
            item = {"fact": row, "decision": decision, "history": history.get((table, int(row["id"])), []),
                    "state": _STATE_OF[decision["decision"]] if decision else "unreviewed",
                    "effective": _effective(table, row, decision), "cells": None, "occurrences": []}
            if table == "go_cost_lines":
                item["cells"] = json.loads(row["cells"] or "{}")
            if table == "procurement_references":
                item["occurrences"] = [dict(o) for o in conn.execute(
                    "SELECT * FROM procurement_reference_occurrences WHERE reference_id = ? ORDER BY page_number, id",
                    (row["id"],)).fetchall()]
                item["groups"] = json.loads(row["groups"] or "[]")
            rows.append(item)
        out[table] = {"title": SECTIONS[table], "rows": rows, "waiting": sum(1 for x in rows if x["state"] == "unreviewed"),
                      "fields": list(FIELDS[table])}
    return out


def waiting_total(sections: dict) -> int:
    return sum(s["waiting"] for s in sections.values())


def public(conn: sqlite3.Connection, record_id: int) -> dict:
    """Only for a published, approved order, and only reviewed facts. {} otherwise."""
    gate = conn.execute("SELECT 1 FROM go_records WHERE id = ? AND status = 'approved' AND publication_status = 'published'",
                        (record_id,)).fetchone()
    if gate is None:
        return {}
    sections = staff(conn, record_id)
    shown = {t: [x for x in s["rows"] if x["state"] in ("confirmed", "corrected")] for t, s in sections.items()}
    out: dict = {}
    if shown["procurement_references"]:
        out["references"] = []
        for x in shown["procurement_references"]:
            v = x["effective"]["value"]
            pages = sorted({o["page_number"] for o in x["occurrences"]} | {x["effective"]["page"]})
            out["references"].append({"printed": v["printed_text"], "pages": pages,
                                      "kind": KIND_WORDS.get(v["kind"]) if v["kind"] != "UNKNOWN" else None,
                                      "group": v["kind_group"]})
    if shown["go_amount_facts"]:
        out["amounts"] = [{"label": AMOUNT_WORDS.get(x["effective"]["value"]["amount_type"], "Amount"),
                           "printed": x["effective"]["value"]["unit_as_printed"] if x["state"] == "confirmed" else None,
                           "rupees": x["effective"]["value"]["value_rupees"], "page": x["effective"]["page"],
                           "type": x["effective"]["value"]["amount_type"]} for x in shown["go_amount_facts"]]
    lines = sections["go_cost_lines"]["rows"]
    if shown["go_cost_lines"]:
        confirmed = shown["go_cost_lines"]
        out["cost_lines"] = {"lines": [{"page": x["effective"]["page"], **x["effective"]["value"],
                                        "rupees": (x["cells"] or {}).get("line_total_rupees")
                                        if x["state"] == "confirmed" else None} for x in confirmed],
                             "partial": len(confirmed) < sum(1 for x in lines if x["state"] != "rejected"),
                             "pages": sorted({x["effective"]["page"] for x in lines})}
    if shown["go_parties"]:
        out["parties"] = [{"name": x["effective"]["value"]["name"], "role": ROLE_WORDS.get(x["effective"]["value"]["role"], ""),
                           "firm": x["effective"]["value"]["role"] == "NAMED_FIRM", "page": x["effective"]["page"],
                           "words": x["effective"]["quote"]} for x in shown["go_parties"]]
    if shown["go_places"]:
        out["places"] = [{"name": x["effective"]["value"]["name"], "role": x["effective"]["value"]["place_role"],
                         "page": x["effective"]["page"]} for x in shown["go_places"]]
    return out
