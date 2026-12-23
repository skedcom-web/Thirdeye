"""Exception-based validation of a record's facts (facts-1.2).

Each fact of the current reading is put in one of three states, against
written criteria and the evidence the reading itself carries:

- VALIDATED: the machine reading meets a criterion below. The criterion and
  its evidence are given with it.
- EXCEPTION: no criterion is met, or something contradicts the reading. Only
  these need a person's attention.
- INFORMATION: the fact claims nothing that needs deciding (a place only named).

What this does NOT do, on purpose (governance, unchanged):
- it writes nothing: no fact_reviews row, no approval, no publication. It is
  computed fresh every time from what is stored. Automatic acceptance under a
  policy (automation.py, V008) is a separate, recorded act that reads this;
- "validated" is not "confirmed": the public page still shows only facts a
  person confirmed or corrected, and approval and publication stay the
  separate, authorised actions they were;
- a person's decision always wins: a confirmed or corrected fact is shown as
  decided, an unresolved one is an exception, a rejected one is left out.

Criteria
  R1  REFERENCE_KIND_PRINTED   the reference's kind is printed beside it on the page
  A1  AMOUNT_ROLE_PRINTED      the amount's type comes from the order's own wording
  A2  SANCTION_CORROBORATED    a sanctioned amount agrees with its amount in words,
                               or with a table's checked grand total, or repeats a
                               sanction that does
  C1  LINE_ARITHMETIC_AGREES   quantity x unit price = line total, all read cleanly
  C2  TOTAL_ARITHMETIC_AGREES  a subtotal or total equals the sum of its rows, all
                               read cleanly; the rows it adds up are validated with it
  C3  ARITHMETIC_RECONCILED    an unclear figure (a unit price, or a subtotal or total)
                               taken from the clean figures it must agree with, and
                               carried by at least two OCR readings of its own cell;
                               the clean rows of such a total are validated with it
  P1  PARTY_ROLE_PRINTED       the party's role comes from the order's own words
  L1  PLACE_ROLE_PRINTED       the place's role comes from the order's own words
"""

from __future__ import annotations

from collections import defaultdict

VALIDATED, EXCEPTION, INFORMATION, DECIDED = "validated", "exception", "information", "decided"
# automation (V008): a validated fact accepted by the system actor under the
# policy. Re-checked every time: if its evidence no longer validates, it is an
# exception again, acceptance or not.
ACCEPTED = "accepted"

CRITERIA = {
    "R1": "the kind of reference is printed beside it",
    "A1": "the amount's role comes from the order's own wording",
    "A2": "the sanctioned amount is corroborated",
    "C1": "quantity x unit price = line total, all read cleanly",
    "C2": "the rows add up to the printed subtotal or total, all read cleanly",
    "C3": "an unclear figure reconciled from the clean figures it must agree with, carried by the cell's own readings",
    "P1": "the party's role comes from the order's own words",
    "L1": "the place's role comes from the order's own words",
}


def _ok(code: str, evidence: str) -> dict:
    return {"status": VALIDATED, "criterion": code, "reason": f"{CRITERIA[code]}: {evidence}"}


def _exception(reason: str) -> dict:
    return {"status": EXCEPTION, "criterion": None, "reason": reason}


def _references(rows: list[dict]) -> dict[int, dict]:
    out = {}
    for x in rows:
        f = x["fact"]
        said = [o for o in x["occurrences"] if o["kind_suggested"] == f["kind"]]
        if f["kind"] == "UNKNOWN":
            out[f["id"]] = _exception("The words around this reference do not say what kind of reference it is.")
        elif said:
            pages = ", ".join(str(o["page_number"]) for o in said)
            others = [o for o in x["occurrences"] if o["kind_suggested"] != f["kind"]]
            note = "" if not others else "; also cited as " + ", ".join(
                f"{o['kind_suggested']} on page {o['page_number']}" for o in others)
            out[f["id"]] = _ok("R1", f"printed as {f['kind'].replace('_', ' ').lower()} on page {pages}{note}")
        else:
            out[f["id"]] = _exception("The kind given is not printed beside any occurrence of this reference.")
    return out


def _amounts(rows: list[dict], checks: dict) -> dict[int, dict]:
    out = {}
    words_agree = checks.get("words", set())
    grand_totals = checks.get("grand_totals", set())
    sanctions = {float(x["fact"]["value_rupees"]) for x in rows if x["fact"]["amount_type"] == "SANCTION"}
    for x in rows:
        f = x["fact"]
        value, kind, context = float(f["value_rupees"]), f["amount_type"], f.get("subject") or ""
        if kind == "UNCLASSIFIED":
            out[f["id"]] = _exception("The order's words do not say what this amount is.")
            continue
        if kind == "SANCTION":
            if len(sanctions) > 1:
                out[f["id"]] = _exception(f"The order states {len(sanctions)} different sanctioned amounts.")
                continue
            evidence = []
            if value in words_agree:
                evidence.append("agrees with the amount in words")
            if value in grand_totals:
                evidence.append("equals the cost table's checked grand total")
            if not evidence:
                out[f["id"]] = _exception("No amount in words or checked table total supports this sanctioned amount.")
                continue
            where = f" ({context})" if context else ""
            out[f["id"]] = _ok("A2", f"page {f['page_number']}{where}, " + " and ".join(evidence))
            continue
        where = f" ({context})" if context else ""
        out[f["id"]] = _ok("A1", f"{kind.replace('_', ' ').lower()} on page {f['page_number']}{where}")
    return out


def _cost_lines(rows: list[dict]) -> dict[int, dict]:
    out: dict[int, dict] = {}
    tables = defaultdict(list)
    for x in rows:
        if x["fact"]["origin"] == "extracted":
            tables[(x["fact"]["table_page"], x["fact"]["table_index"])].append(x)
    for lines in tables.values():
        lines.sort(key=lambda x: x["fact"]["row_index"])
        group, subtotals = [], []
        for x in lines:
            f, cells = x["fact"], x["cells"] or {}
            certain = cells.get("certain") or {}
            if cells.get("resolved"):
                how = next(iter(cells["resolved"].values()))
                out[f["id"]] = _ok("C3", f"{how['evidence']}; readings {', '.join(how['supporting'])}")
            elif f["row_kind"] == "ITEM" and f["check_result"] == "agrees" and all(certain.values()):
                out[f["id"]] = _ok("C1", f"page {f['page_number']}, row {f['row_index']}")
            if f["row_kind"] == "ITEM":
                group.append(x)
                continue
            parts = group if f["row_kind"] == "SUBTOTAL" else subtotals + group
            if f["check_result"] == "agrees":
                out[f["id"]] = _ok("C2", f"page {f['page_number']}: {len(parts)} row(s) add up to {f['line_total']:,.2f}")
                for p in parts:
                    out.setdefault(p["fact"]["id"], _ok("C2", f"part of the {f['row_kind'].lower()} on page {f['page_number']} that agrees"))
            elif cells.get("resolved") and all(all((p["cells"] or {}).get("certain", {}).get(k, True)
                                                   for k in ("line_total",)) for p in parts):
                for p in parts:
                    out.setdefault(p["fact"]["id"], _ok("C3", f"read cleanly and part of the {f['row_kind'].lower()} on page "
                                                              f"{f['page_number']} reconciled from its own readings"))
            if f["row_kind"] == "SUBTOTAL":
                subtotals.append(x)
                group = []
    for x in rows:
        f = x["fact"]
        if f["id"] not in out:
            reasons = x.get("warnings") or ["The arithmetic of this line could not be checked."]
            if f["check_result"] in ("mismatch", "rounding difference"):
                reasons = [f"The table's arithmetic gives a {f['check_result']} here."] + reasons
            out[f["id"]] = _exception(" ".join(dict.fromkeys(reasons)))
    return out


def _parties(rows: list[dict]) -> dict[int, dict]:
    out = {}
    for x in rows:
        f = x["fact"]
        if f["role"] == "NAMED_FIRM":
            out[f["id"]] = _exception("A firm named in an order is always looked at by a person.")
        elif f.get("role_words"):
            out[f["id"]] = _ok("P1", f"\"{f['role_words']}\" (page {f['page_number']})")
        else:
            out[f["id"]] = _exception("No words in the order give this role.")
    return out


def _places(rows: list[dict]) -> dict[int, dict]:
    out = {}
    for x in rows:
        f = x["fact"]
        if f["place_role"] == "MENTIONED":
            out[f["id"]] = {"status": INFORMATION, "criterion": None,
                            "reason": "Only named in the order; nothing is claimed about it."}
        elif f.get("role_words"):
            out[f["id"]] = _ok("L1", f"\"{f['role_words']}\" (page {f['page_number']})")
        else:
            out[f["id"]] = _exception("No words in the order give this place's role.")
    return out


def _checks(conn, record_id: int) -> dict:
    """Corroboration the stored reading carries: amounts in words that agree, and
    table grand totals whose arithmetic agrees."""
    from ..extraction.text import load_pages
    from .checks import _word_checks

    record = conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()
    pages = load_pages(conn, int(record["extraction_id"])) if record else []
    words = {c["stated"] for c in _word_checks(pages) if c["result"] == "agrees"}
    return {"words": words}


def validate(conn, record_id: int, sections: dict) -> dict:
    """{table: {fact id: state}} for the facts in `sections` (facts.view.staff)."""
    checks = _checks(conn, record_id)
    lines = sections.get("go_cost_lines", {}).get("rows", [])
    checks["grand_totals"] = {float(x["fact"]["line_total"]) for x in lines
                              if x["fact"]["row_kind"] == "TOTAL" and x["fact"]["check_result"] == "agrees"
                              and x["fact"]["line_total"] is not None and not (x["cells"] or {}).get("heading_unit")}
    machine = {
        "procurement_references": _references, "go_cost_lines": _cost_lines, "go_parties": _parties, "go_places": _places,
        "go_amount_facts": lambda rows: _amounts(rows, checks),
    }
    out: dict[str, dict] = {}
    for table, section in sections.items():
        rows = section["rows"]
        states = machine[table]([x for x in rows if x["fact"]["origin"] == "extracted"])
        for x in rows:
            fid = x["fact"]["id"]
            if x["state"] in ("confirmed", "corrected"):
                states[fid] = {"status": DECIDED, "criterion": None, "reason": x["state_words"]}
            elif x["state"] == "unresolved":
                states[fid] = _exception("A person marked it unresolved.")
            elif x["state"] == "rejected":
                states.pop(fid, None)
            elif x["state"] == "accepted" and states.get(fid, {}).get("status") == VALIDATED:
                how = x["acceptance"]
                states[fid] = {**states[fid], "status": ACCEPTED,
                               "accepted": f"accepted automatically under policy {how['policy_key']}-v{how['policy_version']} "
                                           f"on {how['accepted_at'][:10]} ({how['actor']})"}
            elif fid not in states:
                states[fid] = _exception("Added by a person and not yet decided.")
        out[table] = states
    return out


def record_summary(conn, record_id: int, sections: dict | None = None) -> dict:
    """The record-level readiness summary: how much of the reading is validated,
    which items are exceptions (facts, and the assessment's own warnings and
    blockers), and the existing readiness level, unchanged."""
    from .. import assessment
    from .view import SECTIONS, staff

    sections = sections if sections is not None else staff(conn, record_id)
    states = validate(conn, record_id, sections)
    counts = {VALIDATED: 0, ACCEPTED: 0, EXCEPTION: 0, INFORMATION: 0, DECIDED: 0}
    queue = []
    by_criterion: dict[str, int] = defaultdict(int)
    for table, section in sections.items():
        for x in section["rows"]:
            state = states[table].get(x["fact"]["id"])
            if state is None:
                continue
            counts[state["status"]] += 1
            if state["criterion"]:
                by_criterion[state["criterion"]] += 1
            if state["status"] == EXCEPTION:
                queue.append({"kind": "fact", "section": SECTIONS[table], "fact_table": table, "fact_id": x["fact"]["id"],
                              "page": x["fact"]["page_number"], "what": _label(table, x["fact"]), "reason": state["reason"]})
    ready = assessment.readiness(conn, record_id)
    for item in ready["blockers"] + ready["warnings"]:
        queue.append({"kind": "record", "section": "Record", "code": item["code"], "severity": item.get("severity"),
                      "page": item.get("page"), "what": item.get("field") or item["code"], "reason": item.get("message")})
    return {"counts": {**counts, "total": sum(counts.values())}, "by_criterion": dict(by_criterion),
            "exceptions": queue, "readiness_level": ready["level"], "readiness_label": ready["label"],
            "states": states}


def _label(table: str, f: dict) -> str:
    if table == "procurement_references":
        return f["printed_text"]
    if table == "go_amount_facts":
        return f"{f['amount_type']} {f['unit_as_printed'] or f['value_rupees']}"
    if table == "go_cost_lines":
        return f"{f['row_kind']} {(f['description'] or '')[:60]}"
    return f["name"]
