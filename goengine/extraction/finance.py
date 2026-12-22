"""BP05: what happened to each amount, at which stage, by whose authority.

One entry per occurrence of a figure. The same figure in a different passage
stays a separate occurrence; relationships are recorded in `reconcile`, and
nothing is merged, rounded or corrected. Attributes are read from the words
of the amount's own sentence; what the sentence does not say stays unset.
"""

from __future__ import annotations

import re

# events (what happened to the money)
SANCTIONED_RELEASED = "sanctioned and released"
SANCTIONED = "sanctioned"
EARLIER_SANCTION = "sanctioned earlier"
ALLOCATED = "allocated"
RELEASED = "released"
REQUESTED = "requested"
CALCULATED = "calculated"
ESTIMATED = "estimated"
ADDITIONAL = "additional provision pending"
ACCOUNTING = "accounting head amount"
ANNOUNCED = "announced"
LIMIT = "delegated limit"
RATE = "rate"
PAY = "remuneration"
SHARE_BASE = "base of the share calculation"

# stages (where in the order's history the passage sits)
OPERATIVE_DECISION = "this order's decision"
PROVISION = "this order's budget provision"
SCHEDULE = "this order's accounting schedule"
CORRESPONDENCE = "reported from correspondence"
EARLIER_ORDER = "earlier Government Order"
DEPARTMENT = "department's statement or request"
ANNOUNCEMENT = "announcement being implemented"
ABSTRACT = "abstract"
ANNEXED = "annexure or distribution text"
EXTERNAL = "Government of India approval cited"

GOI = "Government of India"
STATE = "Government of Tamil Nadu"

_SENTENCE = re.compile(r"(?<=[a-z\)\-/])[.;]\s+(?=[A-Z0-9\[\(])|[.;]\s+(?=(?:The|In|Further|Government|He|However|As|Necessary|Pending)\b)")
_PARA = re.compile(r"\n\s*(?:[0-9]{1,2}\s*\.\s+(?=[A-Z])|ORDER\b)")
_WORDS_IN_FIGURES = re.compile(r"\(\s*Rupees\b[^)]{0,220}\)", re.I)
_ORDINAL = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_TRANCHE = re.compile(r"\b(first|second|third|fourth)\s+(?:tranche|instal+ment)\b", re.I)
_ARREARS = re.compile(r"arrears\s+(?:for|of)\s+(?:the\s+year\s+)?(20\d{2})\s*[-–]\s*((?:20)?\d{2})", re.I)
_FY = re.compile(r"(?:(?:for|during|in)\s+(?:the\s+)?(?:financial\s+)?year|\bFY|\bRoP|\bBE|RE\s*/\s*FMA|Estimates)\s*[-:]?\s*(20\d{2})\s*[-–]\s*((?:20)?\d{2})", re.I)
_GOI = re.compile(r"Government\s+of\s+India|\bGoI\b", re.I)
_STATE_GOVT = re.compile(r"State\s+Government|\bThe\s+Government\b[^.]{0,60}\b(?:decided|accord|hereby|permit)", re.I)
_LETTER_REF = re.compile(r"\bletter\s+(first|second|third|fourth|fifth|sixth)\s+read\s+above", re.I)
_ORDER_REF = re.compile(r"\bGovernment\s+Order\s+(first|second|third|fourth|fifth)\s+read\s+above", re.I)
_DECIDING = re.compile(r"\b(?:have|has)\s+decided\b|\bhereby\b|accordingly\s+order|order\s+accordingly|accorded?\s+(?:its\s+)?(?:necessary\s+)?"
                       r"(?:administrative\s+|financial\s+)?(?:sanction|permission)|Government[^.]{0,80}\baccord\b", re.I)
_DEPT_TALK = re.compile(r"has\s+(?:also\s+)?(?:stated|requested|proposed|informed)|requested\s+to|has\s+sent\s+the\s+proposal|recommend\w*|proposes?\b", re.I)
_ADDITIONAL = re.compile(r"additional\s+funds|will\s+be\s+provided\s+in\s+RE|supplementary\s+estimates", re.I)
_SHARE_BEFORE = re.compile(r"\b(State|Central)\s+Share\b(?:\s+of\s+(?:the\s+)?Grants?-?\s*in\s*-?\s*Aid)?\s*(?:of\s*)?(?:is\s+)?$", re.I)
_SHARE_AFTER = re.compile(r"^\W{0,4}(?:as\s+)?(?:the\s+)?(?:matching\s+)?(?:([0-9]{1,3})\s*%\s*)?(State|Central)\s+Share\b", re.I)
_PERCENT = re.compile(r"([0-9]{1,3})\s*%\s*(State|Central)\s+Share", re.I)
_GIA_AFTER = re.compile(r"^\W{0,4}(?:towards\s+)?(?:the\s+)?(?:first|second|third|fourth)?\s*(?:tranche\s+of\s+)?Grants?\s*-?\s*in\s*-?\s*Aid", re.I)


def _year(a: str, b: str) -> str:
    return f"{a}-{b[-2:]}"


def carried_over(previous_page: str) -> str:
    """The unfinished sentence at the foot of the previous page."""
    cut = 0
    for m in _SENTENCE.finditer(previous_page):
        cut = m.end()
    tail = previous_page[cut:][-500:].rstrip()
    return "" if not tail or tail.endswith((".", ":", "-")) else tail


def carried_on(next_page: str) -> str:
    """The rest of a sentence that the page break cuts, from the next page."""
    head = re.sub(r"^\s*[0-9]{1,3}\s*\n", "", next_page)[:700]  # a printed page number
    m = _SENTENCE.search(head)
    end = m.start() + 1 if m else next((x.start() for x in _PARA.finditer(head)), len(head))
    return head[:end]


_READ_ITEM = re.compile(r"(?m)^\s*([1-9])\s*[.)]\s+")


def read_items(pages) -> dict[str, str]:
    """The numbered "Read:" list, so "letter third read above" can be shown as
    the letter it is."""
    for page in pages:
        start = re.search(r"(?mi)^\s*Read\s*:", page.text)
        if not start:
            continue
        block = re.split(r"(?m)^\s*(?:ORDER\s*:|[*~]{3,}|K{4,})", page.text[start.end():])[0]
        parts = _READ_ITEM.split(block)
        words = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth")
        return {words[int(n) - 1]: _clean(text).strip(" .") for n, text in zip(parts[1::2], parts[2::2])}
    return {}


def _sentence_span(text: str, start: int, end: int) -> tuple[int, int]:
    left = 0
    for pattern in (_SENTENCE, _PARA):
        for m in pattern.finditer(text, max(0, start - 900), start):
            left = max(left, m.end() if pattern is _SENTENCE else m.start())
    nxt = [m for m in (_SENTENCE.search(text, end, min(len(text), end + 700)), _PARA.search(text, end, min(len(text), end + 700))) if m]
    right = min((m.start() + 1 for m in nxt), default=min(len(text), end + 700))
    return left, right


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s)


def describe(text: str, start: int, end: int, previous_end: int, next_start: int, role_type: str, region: str,
             carried: str = "", following: str = "") -> dict:
    """Attributes of the amount at text[start:end]. previous_end/next_start
    bound the amount's own clause against its neighbours."""
    left, right = _sentence_span(text, start, end)
    if carried and left == 0:
        carried = carried + "\n"
        text, start, end = carried + text, start + len(carried), end + len(carried)
        previous_end = previous_end + len(carried) if previous_end else 0
        next_start += len(carried)
        right += len(carried)
    sentence = _clean(text[left:right])
    if following and right >= len(text.rstrip()) and not sentence.rstrip().endswith((".", ";", ":")):
        sentence = _clean(sentence + " " + following)
        text = text + " " + following
        right = len(text)
        next_start = right if next_start >= right - len(following) - 1 else next_start
    before = _WORDS_IN_FIGURES.sub(" ", _clean(text[max(left, previous_end):start]))
    after = _clean(_WORDS_IN_FIGURES.sub(" ", _clean(text[end:right])))
    before = re.sub(r"(?:Rs\.?|₹)\s*$", "", before).rstrip(" ")
    out: dict = {}

    m = _SHARE_AFTER.match(after)
    n = _SHARE_BEFORE.search(before)
    if n:
        out["share"] = n.group(1).lower()
    elif m:
        out["share"] = m.group(2).lower()
    elif _GIA_AFTER.match(after) or (re.search(r"Grants?\s*-?\s*in\s*-?\s*Aid", sentence, re.I) and _GOI.search(sentence)
                                     and re.search(r"releas|alloc|approv", sentence, re.I) and not re.search(r"State\s+Share\s+of\s*(?:Rs\.?)?\s*$", before, re.I)):
        out["share"] = "central"
    if out.get("share") == "central" and re.search(r"against\s+(?:the\s+)?(?:[0-9]{1,3}\s*%\s*)?Central\s+Share\b[^0-9]{0,50}$", before, re.I):
        out["share_base"] = True  # the figure a State share is measured against
    percent = (m and m.group(1)) or next((p.group(1) for p in _PERCENT.finditer(sentence) if p.group(2).lower() == out.get("share")), None)
    if percent and out.get("share"):
        out["share_percent"] = int(percent)

    t = _TRANCHE.search(after[:170]) or _TRANCHE.search(before[-170:]) or _TRANCHE.search(sentence)
    if t:
        out["tranche"] = _ORDINAL[t.group(1).lower()]
    a = _ARREARS.search(sentence)
    if a:
        out["arrears_year"] = _year(a.group(1), a.group(2))
    years = [_year(y.group(1), y.group(2)) for y in _FY.finditer(sentence)
             if not re.search(r"arrears\s*(?:(?:for|of)\s+(?:the\s+)?)?$", sentence[:y.start()], re.I)]
    if years:
        out["financial_year"] = years[-1]
    if re.search(r"SNA[-\s]*SPARSH", sentence, re.I):
        out["payment_channel"] = "SNA-SPARSH"

    letter, order = _LETTER_REF.search(sentence), _ORDER_REF.search(sentence)
    deciding = bool(_DECIDING.search(sentence))
    if region in ("signature", "address", "annexure", "references"):
        stage = ANNEXED
    elif _ADDITIONAL.search(before[-120:] + " " + after[:90]):
        stage = PROVISION
    elif deciding and not letter:
        stage = OPERATIVE_DECISION
    elif order and not deciding:
        stage, out["cited_instrument"] = EARLIER_ORDER, f"Government Order {order.group(1).lower()} read above"
    elif letter:
        stage, out["cited_instrument"] = CORRESPONDENCE, f"letter {letter.group(1).lower()} read above"
    elif _DEPT_TALK.search(sentence):
        stage = DEPARTMENT
    elif region == "abstract":
        stage = ABSTRACT
    else:
        stage = None
    if stage:
        out["stage"] = stage

    near = before[-110:] + " || " + after[:90]
    if stage == PROVISION:
        event = ADDITIONAL
    elif role_type == "DELEGATED_FINANCIAL_POWER":
        event = LIMIT
    elif role_type in ("UNIT_RATE", "PER_BENEFICIARY_COST"):
        event = RATE
    elif role_type == "SALARY_OR_REMUNERATION":
        event = PAY
    elif re.search(r"works?\s+out\s+to\W*(?:Rs\.?)?\s*$", before, re.I):
        event = CALCULATED
    elif re.search(r"works?\s+out\s+to", after[:60], re.I):
        event = CALCULATED if out.get("share") == "state" else None
    elif stage == OPERATIVE_DECISION:
        event = SANCTIONED_RELEASED if re.search(r"sanction\s+and\s+release", sentence, re.I) else SANCTIONED
        if out.get("share") == "central" and re.search(r"released\s+by", near, re.I):
            event = RELEASED
    elif stage == EARLIER_ORDER and re.search(r"sanction", sentence, re.I):
        event = EARLIER_SANCTION
    elif re.search(r"request\w*\s+to\s+(?:sanction|release|accord)", sentence, re.I):
        event = REQUESTED
        if out.get("share") == "central":
            event = RELEASED
    elif re.search(r"allocat|approv", before[-90:], re.I):
        event = ALLOCATED
    elif re.search(r"released", before[-90:] + " " + after[:60], re.I):
        event = RELEASED
    elif re.search(r"estimat", near, re.I):
        event = ESTIMATED
    else:
        event = None
    if event == CALCULATED and "share" not in out and re.search(r"State\s+Share", sentence, re.I):
        out["share"] = "state"
        p = next((p for p in _PERCENT.finditer(sentence) if p.group(2).lower() == "state"), None)
        if p:
            out["share_percent"] = int(p.group(1))
    if event is None and out.get("share") == "central" and re.search(r"works?\s+out", sentence, re.I):
        event = SHARE_BASE
    if event == ALLOCATED and _GOI.search(sentence) and stage in (None, DEPARTMENT):
        out["stage"] = EXTERNAL
    if event:
        out["event"] = event

    if event == RELEASED and (_GOI.search(sentence) or out.get("share") == "central"):
        out["authority"] = GOI
    elif event == ALLOCATED and _GOI.search(sentence):
        out["authority"] = GOI
    elif event == EARLIER_SANCTION:
        out["authority"] = STATE
    elif stage == OPERATIVE_DECISION and _STATE_GOVT.search(sentence):
        out["authority"] = STATE
    elif stage == PROVISION:
        out["authority"] = STATE
    return out


def refine_role(role_type: str, details: dict) -> str:
    """Only where the passage-level event contradicts the keyword role."""
    event = details.get("event")
    if role_type in ("REFERENCE_AMOUNT", "UNKNOWN") and event == RELEASED:
        return "RELEASED_AMOUNT"
    if role_type == "RELEASED_AMOUNT" and event == ALLOCATED:
        return "APPROVED_ALLOCATION"
    if role_type in ("UNKNOWN", "SANCTIONED_AMOUNT") and event == REQUESTED:
        return "PROPOSED_AMOUNT"
    if role_type == "UNKNOWN" and event == EARLIER_SANCTION:
        return "REFERENCE_AMOUNT"
    return role_type


def set_transaction_scope(entries: list) -> None:
    """A tranche other than the one this order acts on is context."""
    decided = {e.amount_rupees for e in entries if e.is_operative and e.details.get("stage") == OPERATIVE_DECISION}
    for e in entries:
        # a request or a recital of the decided figure is not itself the decision
        if e.is_operative and e.amount_rupees in decided and e.details.get("stage") in (DEPARTMENT, CORRESPONDENCE, EARLIER_ORDER):
            e.is_operative = False
    acted = {e.details.get("tranche") for e in entries if e.is_operative} - {None}
    if len(acted) != 1:
        return
    tranche = acted.pop()
    for e in entries:
        t = e.details.get("tranche")
        if t and t != tranche:
            e.details["current_order"] = False
            e.details.setdefault("contextual", f"tranche {t}; this order acts on tranche {tranche}")
        elif t == tranche and e.details.get("share") == "central":
            e.details["current_order"] = True
    for e in entries:
        if e.details.get("stage") == EARLIER_ORDER:
            e.details["current_order"] = False
            e.details.setdefault("contextual", "sanctioned by an earlier Government Order")


def mark_schedule(entries: list, schedules: list[dict]) -> None:
    """A figure that is a row of a reconstructed accounting table is that row,
    not a further sanction."""
    for e in entries:
        if e.is_operative or e.role_type != "UNKNOWN" or e.details.get("stage") not in (None, CORRESPONDENCE):
            continue
        for s in (x for x in schedules if x["accounting"]):
            row = next((r for r in s["rows"] if e.page in s["pages"] and not r["total"]
                        and e.amount_rupees in r["amounts"].values()), None)
            if row:
                if e.role_type != "OTHER":
                    e.details["keyword_role"] = e.role_type
                e.role_type, e.status = "OTHER", None
                e.details.update(stage=SCHEDULE, event=ACCOUNTING, table_row=row["label"])
                break


def accounting_components(schedules: list[dict]) -> list[dict]:
    """The head-of-account lines of a schedule whose total is the sanction."""
    out = []
    for s in schedules:
        if not (s["head_of_account"] and s["matches_operative_amount"]):
            continue
        rows = [(r, next(iter(r["amounts"].items()))) for r in s["rows"] if not r["total"] and len(r["amounts"]) == 1]
        total = next(iter(s["grand_total"].values()))
        for position, (row, (col, amount)) in enumerate(rows, start=1):
            if amount is None:
                continue
            out.append({"amount": float(amount), "as_read": row["as_read"][col], "label": row["label"], "position": position,
                        "count": len(rows), "schedule_total": float(total), "rows_add_up": sum(a for _, (_, a) in rows if a) == total,
                        "cell": {"page": row["page"], "table": row["table"], "row": row["row"], "col": int(col)}})
    return out


# ---------------------------------------------------------------------------
# Schedules: arithmetic over reconstructed tables
# ---------------------------------------------------------------------------
_AMOUNT = re.compile(r"(?<![\d.,])(\d{1,3}(?:\s?[.,]\s?\d{2,3})+|\d{4,})\s*/\s*-|(?<![\d.,])(\d{1,2}(?:,\d{2})*,\d{3})(?![\d.,])")


def parse_rupees(cell: str) -> int | None:
    """A whole-rupee figure in Indian grouping, ignoring OCR's ./, confusion."""
    m = _AMOUNT.search(cell or "")
    if not m:
        return None
    digits = re.sub(r"\D", "", m.group(1) or m.group(2))
    return int(digits) if digits else None


_MONEY_HEADER = re.compile(r"amount|rupees|\bRs\b|₹|cost|share|grants?|fund|budget|sanction|remuneration", re.I)


def _remap(cell: dict, mapping: dict | None) -> dict:
    """A carried-over cell put in the earlier part's columns (a wide cell keeps
    the columns it covers there)."""
    if not mapping:
        return {}
    edges = mapping["_edges"]
    start, end = edges[cell["col"]], edges[min(len(edges) - 1, cell["col"] + cell.get("colspan", 1))]
    return {"col": start, "colspan": max(1, end - start), "printed_col": cell["col"]}


def join_continued(tables: list[dict]) -> list[dict]:
    """A table carried over a page break is read as one table."""
    out: list[dict] = []
    for t in tables:
        mapping = t.get("column_map")
        same_columns = t["n_cols"] == (out[-1]["n_cols"] if out else -1)
        if out and t.get("continues_page") == out[-1]["pages"][-1] and (same_columns or mapping):
            last = out[-1]
            offset = last["n_rows"]
            last["cells"] = last["cells"] + [{**c, "row": c["row"] + offset, "table_row_number": c["row"], "page": t["page"],
                                              "table_index": t["index"], **_remap(c, mapping)}
                                             for c in t["cells"]]
            last["n_rows"] = offset + t["n_rows"]
            last["pages"] = last["pages"] + [t["page"]]
        else:
            out.append({**t, "pages": [t["page"]], "cells": [{**c, "page": t["page"]} for c in t["cells"]]})
    return out


def read_schedule(table: dict) -> dict | None:
    """Amount columns of a table, with each total checked against its rows.
    Returns None when the table carries no amounts with a total line."""
    rows: dict[int, dict] = {}
    for c in table["cells"]:
        rows.setdefault(c["row"], {})[c["col"]] = c
    if not rows:
        return None
    ordered = [rows[r] for r in sorted(rows)]
    heading = lambda col: " ".join(_clean(row[col]["text"]) for row in ordered[:2]
                                   if col in row and parse_rupees(row[col]["text"]) is None)
    amount_cols = []
    for col in range(table["n_cols"]):
        texts = [row[col]["text"] for row in ordered if col in row and parse_rupees(row[col]["text"]) is not None]
        if texts and (_MONEY_HEADER.search(heading(col)) or any("/-" in t or "/ -" in t or "₹" in t for t in texts)):
            amount_cols.append(col)
    if not amount_cols:
        return None
    header = ordered[0]
    names = {col: _clean(header[col]["text"]) if col in header and parse_rupees(header[col]["text"]) is None else "" for col in amount_cols}
    items, checks = [], []
    group = {c: [] for c in amount_cols}
    subtotals = {c: [] for c in amount_cols}
    for row in ordered:
        label = " ".join(_clean(cell["text"]) for col, cell in sorted(row.items()) if col not in amount_cols).strip()
        values = {c: parse_rupees(row[c]["text"]) for c in amount_cols if c in row}
        if all(v is None for v in values.values()):
            continue
        is_total = bool(re.search(r"\btotal\b", label, re.I))
        grand = bool(re.search(r"grand\s+total", label, re.I)) or (is_total and not re.search(r"sub-?\s?total|\(", label, re.I))
        uncertain = [c for c in values if row[c]["uncertain"]]
        first = next(iter(row.values()))
        items.append({"row": first.get("table_row_number", first["row"]), "page": first.get("page", table["page"]),
                      "table": first.get("table_index", table["index"]), "label": label[:160], "amounts": {str(c): v for c, v in values.items()},
                      "as_read": {str(c): _clean(row[c]["text"]) for c in values}, "total": is_total,
                      "uncertain": bool(uncertain)})
        for c, v in values.items():
            if v is None:
                continue
            alternative = parse_rupees(row[c].get("alternative", ""))
            if not is_total:
                group[c].append((v, c in uncertain, alternative))
                continue
            parts = group[c] if group[c] else subtotals[c]
            if grand and subtotals[c]:
                parts = subtotals[c] + group[c]
            if parts:
                computed = sum(p for p, _, _ in parts)
                check = {"column": names[c] or f"column {c + 1}", "label": label[:80] or "Total", "stated": v,
                         "computed": computed, "difference": v - computed, "ok": v == computed,
                         "uncertain_rows": sum(1 for _, u, _ in parts if u)}
                swapped = [(a - p) for p, _, a in parts if a is not None and a != p]
                if not check["ok"] and swapped and computed + sum(swapped) == v:
                    check["second_reading_reconciles"] = True
                checks.append(check)
            if not grand:
                subtotals[c].append((v, c in uncertain, alternative))
                group[c] = []
    if not checks:
        return None
    share_checks = []
    central = next((c for c in amount_cols if re.search(r"Government\s+of\s+India|central", names[c], re.I)), None)
    state = next((c for c in amount_cols if re.search(r"state\s+share", names[c], re.I)), None)
    if central is not None and state is not None:
        for item in items:
            a, b = item["amounts"].get(str(central)), item["amounts"].get(str(state))
            if a and b:
                expected = a * 2 / 3
                share_checks.append({"label": item["label"][:80], "central": a, "state": b,
                                     "ok": abs(expected - b) <= 1.0, "expected_state": round(expected)})
    totals = [i for i in items if i["total"]]
    accounting = any(re.search(r"head\s+of\s+account|budget\s+head", c["text"], re.I) for c in table["cells"] if c["row"] < 2)
    head_of_account = any(re.search(r"head\s+of\s+account", c["text"], re.I) for c in table["cells"] if c["row"] < 2)
    return {"head_of_account": head_of_account, "accounting": accounting, "page": table["page"], "pages": table.get("pages", [table["page"]]), "table_index": table["index"], "columns": {str(c): names[c] for c in amount_cols},
            "rows": items, "checks": checks, "share_checks": share_checks,
            "grand_total": totals[-1]["amounts"] if totals else None}
