"""What a fact looks like to staff and to citizens.

Staff see everything: the software's reading, its confidence, and the person's
decision apart. Citizens see only facts a person confirmed or corrected, on an
order that is published, with the page that supports each. Rejected and
unreviewed facts leave no trace on a public page.
"""

from __future__ import annotations

import json
import sqlite3

from ..extraction import tables as tableengine
from ..extraction.finance import join_continued
from .review import FIELDS, SECTIONS, SHOWN
from .references import display_form  # noqa: F401  (templates show references through it)
from .store import CURRENT, current_extraction

ORDER = ("procurement_references", "go_amount_facts", "go_cost_lines", "go_parties", "go_places")
STATES = ("unreviewed", "unresolved", "accepted", "confirmed", "corrected", "rejected")
OUTSTANDING = ("unreviewed", "unresolved")  # still waiting for a decision
_STATE_OF = {"CONFIRMED": "confirmed", "CORRECTED": "corrected", "REJECTED": "rejected",
             "UNRESOLVED": "unresolved"}
STATE_WORDS = {"unreviewed": "Machine extracted, unreviewed",
               "accepted": "Accepted automatically under the automation policy (not a human confirmation)",
               "confirmed": "Human confirmed",
               "corrected": "Human corrected", "rejected": "Human rejected",
               "unresolved": "Unresolved, needs judgement"}

# facts-1.2: role names say what the order makes each body do, never more. A
# buying agency is not a supplier, an operator is not a contractor.
ROLE_WORDS = {
    "SANCTIONING_DEPARTMENT": "Issuing department", "PROJECT_BODY": "Project authority", "BUYER": "Procuring agency",
    "OPERATOR": "Operational recipient", "BENEFICIARY_ORGANISATION": "Named as receiving body",
    "REGISTRATION_OFFICE": "Vehicle registration authority (vehicles registered in its name)",
    "IMPLEMENTING_BODY": "Named as implementing body",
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


def _source_cells(joined: list[dict], row: dict) -> list[dict]:
    """The table cells a cost line was read from, each with its own page, table
    and row. A table carried over a page break is read as one, so the stored row
    number counts from the first piece; this gives the place on the real page."""
    for table in joined:
        if table["page"] == row["table_page"] and table["index"] == row["table_index"]:
            return [{"page": c["page"], "index": c.get("table_index", table["index"]),
                     "row": c.get("table_row_number", c["row"]), "col": c["col"], "text": " ".join((c["text"] or "").split())}
                    for c in sorted(table["cells"], key=lambda c: c["col"]) if c["row"] == row["row_index"]]
    return []


def _warnings(table: str, row: dict, cells: dict | None) -> list[str]:
    """What should make a person look harder. Shown, never acted on."""
    out = []
    if table == "go_cost_lines" and row["origin"] != "human":
        if cells.get("incomplete_table"):
            out.append("The table may have columns the software could not read.")
        if any(v is False for v in (cells.get("certain") or {}).values()):
            out.append("A figure here is uncertain.")
        if not (row["description"] or "").strip():
            out.append("No description was read for this line.")
        if row["row_kind"] == "ITEM" and row["quantity"] is None and row["unit_price"] is None:
            out.append("No quantity or unit price was read: check this is an item and not a total.")
        if row["line_total"] is None:
            out.append("No line total was read.")
        if cells.get("continued_table"):
            out.append("This table continues from an earlier page.")
        if row["check_result"] == "mismatch":
            out.append("The arithmetic of this table does not agree for this line.")
    elif table == "go_amount_facts" and row["amount_type"] == "UNCLASSIFIED":
        out.append("The kind of amount is not known.")
    elif table == "procurement_references" and row["kind"] == "UNKNOWN":
        out.append("The kind of reference is not known.")
    elif table == "go_places" and row["place_role"] == "MENTIONED" and row["origin"] != "human":
        out.append("Only mentioned: the software did not decide what the order does there.")
    return out


def staff(conn: sqlite3.Connection, record_id: int) -> dict:
    from .. import automation

    latest, history = _latest(conn, record_id)
    accepted = automation.acceptances(conn, record_id)
    record = conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()
    joined = join_continued(tableengine.load(conn, int(record["extraction_id"]))) if record else []
    extraction = current_extraction(conn, record_id)
    out = {}
    for table in ORDER:
        rows = []
        order = "id" if table != "go_cost_lines" else "table_page, table_index, row_index, id"
        for r in conn.execute(f"SELECT * FROM {table} t WHERE t.record_id = ? AND {CURRENT} ORDER BY {order}",
                              (record_id, extraction, table)).fetchall():
            row = dict(r)
            decision = latest.get((table, int(row["id"])))
            acceptance = accepted.get((table, int(row["id"])))
            # a person's decision always wins over an automatic acceptance
            item = {"fact": row, "decision": decision, "history": history.get((table, int(row["id"])), []),
                    "acceptance": acceptance,
                    "state": _STATE_OF[decision["decision"]] if decision else "accepted" if acceptance else "unreviewed",
                    "effective": _effective(table, row, decision), "cells": None, "occurrences": [], "source_cells": []}
            item["state_words"] = STATE_WORDS[item["state"]]
            if table == "go_cost_lines":
                item["cells"] = json.loads(row["cells"] or "{}")
                if row["origin"] != "human":
                    item["source_cells"] = _source_cells(joined, row)
            if table == "procurement_references":
                item["occurrences"] = [dict(o) for o in conn.execute(
                    "SELECT * FROM procurement_reference_occurrences WHERE reference_id = ? ORDER BY page_number, id",
                    (row["id"],)).fetchall()]
                item["groups"] = json.loads(row["groups"] or "[]")
            item["warnings"] = _warnings(table, row, item["cells"])
            rows.append(item)
        if table == "go_amount_facts":
            values: dict = {}
            for x in rows:
                if x["state"] != "rejected":
                    values.setdefault(x["effective"]["value"]["amount_type"], set()).add(x["effective"]["value"]["value_rupees"])
            for x in rows:
                kind = x["effective"]["value"]["amount_type"]
                if x["state"] != "rejected" and len(values.get(kind, ())) > 1:
                    x["warnings"].append(f"This order has {len(values[kind])} different amounts of this kind.")
        out[table] = {"title": SECTIONS[table], "rows": rows, "waiting": sum(1 for x in rows if x["state"] in OUTSTANDING),
                      "unresolved": sum(1 for x in rows if x["state"] == "unresolved"),
                      "fields": list(FIELDS[table])}
    return out


def waiting_total(sections: dict) -> int:
    return sum(s["waiting"] for s in sections.values())


def public(conn: sqlite3.Connection, record_id: int) -> dict:
    """Only for a published, approved order, and only reviewed facts, plus facts
    accepted automatically when the policy in force says they may be shown
    (each labelled as such). {} otherwise."""
    from .. import automation

    gate = conn.execute("SELECT 1 FROM go_records WHERE id = ? AND status = 'approved' AND publication_status = 'published'",
                        (record_id,)).fetchone()
    if gate is None:
        return {}
    policy = automation.current_policy(conn)
    states = ("confirmed", "corrected") + (("accepted",) if policy and policy["settings"]["show_accepted_facts_publicly"] else ())
    sections = staff(conn, record_id)
    shown = {t: [x for x in s["rows"] if x["state"] in states] for t, s in sections.items()}
    out: dict = {"automatic": any(x["state"] == "accepted" for rows in shown.values() for x in rows),
                 "by_person": any(x["state"] != "accepted" for rows in shown.values() for x in rows)}
    if shown["procurement_references"]:
        out["references"] = []
        for x in shown["procurement_references"]:
            v = x["effective"]["value"]
            pages = sorted({o["page_number"] for o in x["occurrences"]} | {x["effective"]["page"]})
            out["references"].append({"printed": display_form(v["printed_text"]), "pages": pages,
                                      "automatic": x["state"] == "accepted",
                                      "kind": KIND_WORDS.get(v["kind"]) if v["kind"] != "UNKNOWN" else None,
                                      "group": v["kind_group"]})
    if shown["go_amount_facts"]:
        out["amounts"] = [{"label": AMOUNT_WORDS.get(x["effective"]["value"]["amount_type"], "Amount"),
                           "printed": x["effective"]["value"]["unit_as_printed"] if x["state"] in ("confirmed", "accepted") else None,
                           "automatic": x["state"] == "accepted",
                           "rupees": x["effective"]["value"]["value_rupees"], "page": x["effective"]["page"],
                           "type": x["effective"]["value"]["amount_type"]} for x in shown["go_amount_facts"]]
    lines = sections["go_cost_lines"]["rows"]
    if shown["go_cost_lines"]:
        confirmed = shown["go_cost_lines"]
        out["cost_lines"] = {"lines": [{"page": x["effective"]["page"], **x["effective"]["value"],
                                        "automatic": x["state"] == "accepted",
                                        "rupees": (x["cells"] or {}).get("line_total_rupees")
                                        if x["state"] in ("confirmed", "accepted") else None} for x in confirmed],
                             "partial": len(confirmed) < sum(1 for x in lines if x["state"] != "rejected"),
                             "pages": sorted({x["effective"]["page"] for x in lines})}
    if shown["go_parties"]:
        out["parties"] = [{"name": x["effective"]["value"]["name"], "role": ROLE_WORDS.get(x["effective"]["value"]["role"], ""),
                           "firm": x["effective"]["value"]["role"] == "NAMED_FIRM", "page": x["effective"]["page"],
                           "automatic": x["state"] == "accepted",
                           "words": x["effective"]["quote"]} for x in shown["go_parties"]]
    if shown["go_places"]:
        out["places"] = [{"name": x["effective"]["value"]["name"], "role": x["effective"]["value"]["place_role"],
                         "page": x["effective"]["page"], "automatic": x["state"] == "accepted"} for x in shown["go_places"]]
    if not any(k in out for k in ("references", "amounts", "cost_lines", "parties", "places")):
        return {}
    return out


def summary(sections: dict) -> dict:
    """Review progress of one record: how many facts are in each state. An
    unresolved fact is still outstanding, not reviewed."""
    counts = {state: 0 for state in STATES}
    for section in sections.values():
        for x in section["rows"]:
            counts[x["state"]] += 1
    counts["total"] = sum(counts[s] for s in STATES)
    counts["outstanding"] = sum(counts[s] for s in OUTSTANDING)
    counts["reviewed"] = counts["total"] - counts["outstanding"]
    return counts
