"""Cost lines from reconstructed money tables (BP10 design 3.2).

A line is what a person would review: description, quantity, unit price, line
total. A figure is certain or visibly uncertain; nothing is repaired or
multiplied. Tables that are not about money give no lines.
"""

from __future__ import annotations

import re

from ..extraction.finance import join_continued

_COLUMN = (
    ("serial", r"^\s*(?:s\.?\s*no|sl\.?\s*no|si\.?\s*no)"),
    ("unit_price", r"unit\s*(?:cost|price|rate)|rate\s*/|cost\s*per|per\s+unit|remuneration\s*(?:per|/)|monthly\s+(?:pay|remuneration)"),
    ("quantity", r"\bqty\b|quantity|\bnos\b|number\s+of|\bno\.?\s+of|^\s*units?\s*$"),
    ("amount", r"amount|total|budget|cost|outlay|rs\b|inr|lakh|crore|grant|share|fund"),
    ("description", r"particular|justification|activit|descript|detail|component|name\s+of|item|post|centre|intervention|head"),
)
_FIGURE = re.compile(r"^\s*(?:Rs\.?|₹|[%=](?=\s*\d{1,3},))?\s*(\d{1,3}(?:[,]\d{2,3})*|\d+)(\.\d+)?\s*(?:/\s*-)?\s*[.]?\s*$")
_WESTERN = re.compile(r"^\d{1,3}(?:,\d{3}){2,}$")
_QUANTITY_IN_WORDS = re.compile(r"(?<![\d.,])(\d{1,5})\s*(?:Nos?\b\.?|numbers?\b|units?\b)|\bNos?\.?\s*[-:]?\s*(\d{1,5})(?![\d,])", re.I)
_TAX = re.compile(r"(?:including|inclusive\s+of|incl\.?)\s*(?:\d{1,2}\s*%\s*)?GST(?:\s*@?\s*\d{1,2}\s*%)?|\d{1,2}\s*%\s*GST", re.I)


def number(text: str) -> tuple[float | None, str | None]:
    """(value, doubt). Indian or plain grouping; trailing letters or other noise
    make it not a number at all."""
    text = re.sub(r"(?<=\d)\s*,\s*(?=\d)", ",", text or "")  # OCR spaces inside a figure
    text = text.strip(" |_~—:;")  # what is left of a cell's ruling lines
    m = _FIGURE.match(text)
    if not m:
        return None, None
    whole = m.group(1)
    doubt = "the currency mark was misread" if text.lstrip()[:1] in "%=" else None
    if "," in whole:
        groups = whole.split(",")
        indian = len(groups[-1]) == 3 and all(len(g) == 2 for g in groups[1:-1])
        if _WESTERN.match(whole) and not indian:
            doubt = "grouped differently from Indian figures"
        elif not indian:
            doubt = doubt or "unusual digit grouping"
    return float(whole.replace(",", "") + (m.group(2) or "")), doubt


def _grid(table: dict) -> dict:
    """(row, col) -> the cell covering it, so a spanning description applies to
    every row it covers."""
    out = {}
    for c in table["cells"]:
        for r in range(c["row"], c["row"] + c.get("rowspan", 1)):
            for k in range(c["col"], c["col"] + c.get("colspan", 1)):
                out[(r, k)] = c
    return out


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip(" |_~")


def columns(table: dict) -> tuple[dict[int, str], int]:
    """What each column holds, by its heading, and how many rows are heading."""
    grid = _grid(table)
    head_rows = 0
    for r in range(min(3, table["n_rows"])):
        cells = [grid[(r, c)] for c in range(table["n_cols"]) if (r, c) in grid]
        if any(len(re.sub(r"\D", "", x["text"])) >= 4 and number(x["text"])[0] is not None for x in cells):
            break
        head_rows = r + 1
    heading = {c: _clean(" ".join(dict.fromkeys(grid[(r, c)]["text"] for r in range(head_rows) if (r, c) in grid)))
               for c in range(table["n_cols"])}
    roles = {}
    for c, text in heading.items():
        roles[c] = next((role for role, pattern in _COLUMN if re.search(pattern, text, re.I)), "other")
    return roles, head_rows


def is_money_table(table: dict) -> bool:
    text = " ".join(c["text"] for c in table["cells"])
    roles, _ = columns(table)
    # In a table headed "lakhs" or "crores" the figures are small decimals.
    least = 0 if re.search(r"\b(?:lakhs?|crores?)\b", text, re.I) else 1000
    figures = [c for c in table["cells"] if (number(c["text"])[0] or 0) > least and re.search(r"[,.]|/-", c["text"])]
    money_words = re.search(r"amount|rupees|\bRs\b|₹|\bINR\b|cost|budget|lakh|crore|remuneration", text, re.I)
    return bool(money_words) and len(figures) >= 2 and ("amount" in roles.values() or "unit_price" in roles.values())


def _heading_unit(table: dict, head_rows: int) -> str | None:
    text = " ".join(c["text"] for c in table["cells"] if c["row"] < max(1, head_rows))
    return "crore" if re.search(r"crore", text, re.I) else "lakh" if re.search(r"lakh", text, re.I) else None


def cost_lines(tables: list[dict]) -> list[dict]:
    out: list[dict] = []
    carried: tuple | None = None  # (n_cols, roles) of the last money table, for a continuation without a heading
    for table in join_continued(tables):
        if not table["cells"]:
            continue
        first_line = len(out)
        roles, head_rows = columns(table)
        money = is_money_table(table)
        if not money and carried and head_rows == 0 and table["n_cols"] <= carried[0]:
            money, roles = True, {c: "amount" if c == table["n_cols"] - 1 else "unit_price" if c == table["n_cols"] - 2 else "description"
                                  for c in range(table["n_cols"])}
        if not money:
            continue
        if not any(r in ("amount", "unit_price") for r in roles.values()):
            continue
        carried = (table["n_cols"], roles)
        unit = _heading_unit(table, head_rows)
        grid = _grid(table)
        amount_cols = [c for c, r in roles.items() if r == "amount"] or [table["n_cols"] - 1]
        price_cols = [c for c, r in roles.items() if r == "unit_price"]
        count_cols = [c for c, r in roles.items() if r == "quantity"]
        serial_cols = [c for c, r in roles.items() if r == "serial"] or [0]
        unit_flag = None
        if unit:
            big = [number(grid[(r, c)]["text"])[0] for r in range(head_rows, table["n_rows"]) for c in amount_cols if (r, c) in grid]
            if any(v is not None and v >= 100000 for v in big):
                unit_flag = f"the heading says {unit} but the figures are full rupees"
        scale = {"crore": 10000000, "lakh": 100000}.get(unit, 1) if not unit_flag else 1
        # A first numbered row above 1 means the table began on an earlier page
        # that was not joined to it: its totals cannot be checked here.
        serials = [int(m.group(1)) for r in range(head_rows, table["n_rows"]) if (r, serial_cols[0]) in grid
                   for m in [re.match(r"\s*(\d{1,3})\b", grid[(r, serial_cols[0])]["text"])] if m]
        continued = bool(serials) and serials[0] > 1 and len(table.get("pages", [1])) == 1
        for r in range(head_rows, table["n_rows"]):
            cells = {c: grid[(r, c)] for c in range(table["n_cols"]) if (r, c) in grid}
            starts_here = [x for x in cells.values() if x["row"] == r]
            cells = _split_merged_total(cells, r, amount_cols)
            # Money is written as money: grouped, decimal, "/-" or with a currency
            # mark. A bare run of digits is a code or an account number.
            own = {c: x for c, x in cells.items()
                   if c in amount_cols + price_cols + count_cols and x["row"] == r and re.search(r"\d", x["text"])
                   and (c in count_cols or re.search(r"\d\s*[,.]\s*\d|/\s*-|₹|\bRs\b", x["text"]))}
            figures = {c: x for c, x in own.items() if number(x["text"])[0] is not None}
            total_col = next((c for c in reversed(amount_cols) if c in own), None)
            price_col = next((c for c in price_cols if c in figures), None)
            if total_col is None and price_col is None:
                continue
            words = list(dict.fromkeys(_clean(x["text"]) for c, x in sorted(cells.items())
                                       if c not in own and number(x["text"])[0] is None and _clean(x["text"])))
            label = " ".join(words)
            here = " ".join(_clean(x["text"]) for c, x in cells.items() if x["row"] == r and c not in own)
            kind = "SUBTOTAL" if re.search(r"sub\W{0,2}total", here or label, re.I) else \
                   "TOTAL" if re.search(r"\b(?:grand\s+)?total\b", here or label, re.I) else "ITEM"

            def read(col):
                if col is None or col not in figures:
                    # facts-1.3: nothing printed is not an uncertain figure
                    return None, (None if col is None or col not in own else False)
                value, doubt = number(figures[col]["text"])
                return value, not figures[col].get("uncertain") and not doubt

            # every amount column, each on its own: a total is checked column by column
            columns_read = {c: read(c) for c in amount_cols if c in own}
            values, certain = {}, {}
            for name, col in (("line_total", total_col), ("unit_price", price_col),
                              ("quantity", next((c for c in count_cols if c in figures), None))):
                values[name], certain[name] = read(col)
            if values["quantity"] is None and kind == "ITEM":
                said = {int(a or b) for a, b in _QUANTITY_IN_WORDS.findall(here)}
                if len(said) == 1:
                    values["quantity"], certain["quantity"] = float(said.pop()), True
            tax = _TAX.search(here or label)
            total_text = own[total_col]["text"] if total_col is not None else ""
            total = values["line_total"]
            out.append({
                "page": cells[total_col if total_col is not None else price_col].get("page", table["page"]),
                "table_page": table["page"], "table_index": table["index"], "row_index": r, "row_kind": kind,
                "description": label[:300], **values, "certain": certain, "unit": unit, "unit_note": unit_flag,
                "line_total_rupees": None if total is None else round(total * scale, 2), "scale": scale,
                "columns": {c: {"value": v, "certain": ok} for c, (v, ok) in columns_read.items()},
                "continued_table": continued,
                "tax_basis": tax.group(0) if tax else None,
                "printed": {c: x["text"] for c, x in own.items()}, "total_printed": _clean(total_text),
                "incomplete_table": bool(table.get("incomplete")),
                "readings": {c: x.get("readings") or [] for c, x in own.items()},
                "price_col": price_col, "total_col": total_col,
                "boxes": {c: x.get("bbox") for c, x in own.items()}})
        _settle_scale(out[first_line:], unit, unit_flag)
        _reconcile(out[first_line:])
    return out


_LABEL_AND_FIGURE = re.compile(r"^(?P<label>[^\d]*[A-Za-z][^\d]*?)\s*[|:]?\s*(?P<figure>(?:Rs\.?\s*|₹\s*)?\d[\d,]*(?:\.\d+)?\s*(?:/\s*-)?)\s*$",
                               re.S)


def _split_merged_total(cells: dict, r: int, amount_cols: list[int]) -> dict:
    """facts-1.3: a total row whose vertical rules were lost is one cell across
    the row ("Total | 5780.00"). Its words stay the row's label and its closing
    figure goes to the last amount column it covers. Only a cell that is words
    followed by one figure is split; anything else is left as read."""
    for x in {id(v): v for v in cells.values()}.values():
        covered = [c for c, v in cells.items() if v is x and c in amount_cols]
        if x.get("colspan", 1) < 2 or x["row"] != r or not covered:
            continue
        m = _LABEL_AND_FIGURE.match((x["text"] or "").strip())
        if not m:
            continue
        figure = {**x, "text": m.group("figure"), "split": "figure taken from a cell spanning the row"}
        label = {**x, "text": m.group("label")}
        cells = {c: (figure if c == covered[-1] else label) if v is x else v for c, v in cells.items()}
    return cells


def _sums_agree(lines: list[dict]) -> tuple[int, int]:
    """(agreeing, disagreeing) subtotals and totals of one table, counted from
    figures read cleanly, at the scale they are printed in."""
    agree = disagree = 0
    group, subtotals = [], []
    for line in lines:
        if line["row_kind"] == "ITEM":
            group.append(line)
            continue
        parts = group if line["row_kind"] == "SUBTOTAL" else subtotals + group
        for col, stated in line["columns"].items():
            values = [p["columns"].get(col) for p in parts]
            if parts and stated["certain"] and all(v and v["certain"] for v in values):
                if abs(sum(v["value"] for v in values) - stated["value"]) < 0.5:
                    agree += 1
                else:
                    disagree += 1
        if line["row_kind"] == "SUBTOTAL":
            subtotals.append(line)
            group = []
    return agree, disagree


def _settle_scale(lines: list[dict], unit: str | None, unit_flag: str | None) -> None:
    """facts-1.2: a heading that says "crores" over figures written in full
    rupees. If the table's own rows add up to its subtotals and totals as
    printed (at least one agreement, no disagreement), the figures are rupees
    and the heading's word is a slip: the lines keep their certainty and say
    why. Otherwise every figure stays uncertain, as before."""
    if not unit_flag or not lines:
        return
    agree, disagree = _sums_agree(lines)
    if agree and not disagree:
        for line in lines:
            line["unit_note"] = (f"{unit_flag}; read as rupees because the rows add up to the table's own "
                                 f"subtotals and totals in rupees")
            line["unit"], line["scale"], line["unit_resolved"] = None, 1, "rupees, by the table's own arithmetic"
        return
    for line in lines:
        line["certain"] = {k: False for k in line["certain"]}
        line["columns"] = {c: {**v, "certain": False} for c, v in line["columns"].items()}


def _drop_one(longer: str, shorter: str) -> bool:
    return len(longer) == len(shorter) + 1 and any(longer[:i] + longer[i + 1:] == shorter for i in range(len(longer)))


def supporting_readings(readings: list[str], implied: float) -> list[str]:
    """The OCR readings of a cell that carry the implied figure: the same digits,
    or the same digits with one extra mark (a comma tail or a rule read as a
    digit)."""
    if implied != int(implied):
        return []
    target = str(int(implied))
    out = []
    for reading in readings:
        digits = re.sub(r"\D", "", re.sub(r"\.\d{1,2}$", "", reading.strip(" |_~—:;")))
        if digits == target or _drop_one(digits, target):
            out.append(reading)
    return out


def indian(value: float) -> str:
    whole = str(int(round(value)))
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return ",".join(([head] if head else []) + groups + [tail]) if head or groups else tail


def _reconcile(lines: list[dict]) -> None:
    """facts-1.2: an item's unit price that OCR could not read for certain, where
    the quantity and the line total were read cleanly. The figure the two imply
    is taken only when at least two independent readings of the cell carry it
    (the same digits, or one extra mark). The line then says how it was found;
    its line check reports "reconciled", never "agrees". Nothing is filled in
    that the cell's own readings do not show."""
    _reconcile_totals(lines)
    for line in lines:
        if line["row_kind"] != "ITEM" or line["price_col"] is None:
            continue
        q, t = line.get("quantity"), line.get("line_total")
        if q in (None, 0) or t is None or line["certain"].get("unit_price"):
            continue
        if not (line["certain"].get("quantity") and line["certain"].get("line_total")):
            continue
        implied = t / q
        readings = list(dict.fromkeys(line["readings"].get(line["price_col"], []) + [line["printed"].get(line["price_col"], "")]))
        support = supporting_readings([r for r in readings if r], implied)
        if len(support) < 2:
            continue
        line["resolved"] = {"unit_price": {
            "method": "ARITHMETIC_RECONCILED", "value": implied, "printed_readings": readings, "supporting": support,
            "evidence": f"{indian(q)} x {indian(implied)} = {indian(t)} (line total read cleanly)"}}
        line["unit_price"], line["certain"]["unit_price"] = implied, True


def _reconcile_totals(lines: list[dict]) -> None:
    """facts-1.3: the same rule for a subtotal or total that OCR could not read
    for certain: when every row it adds up was read cleanly, their sum is taken
    only if at least two readings of the total's own cell carry it. Its check
    then reports "reconciled", never "agrees"."""
    group, subtotals = [], []
    for line in lines:
        if line["row_kind"] == "ITEM":
            group.append(line)
            continue
        parts = group if line["row_kind"] == "SUBTOTAL" else subtotals + group
        for col, stated in line["columns"].items():
            values = [p["columns"].get(col) for p in parts]
            if stated["certain"] or not parts or not all(v and v["certain"] for v in values):
                continue
            implied = round(sum(v["value"] for v in values), 2)
            printed = line["printed"].get(col, "")
            readings = list(dict.fromkeys((line["readings"].get(col) or []) + ([printed] if printed else [])))
            support = [r for r in readings if _same_figure(r, implied)]
            if len(support) < 2:
                continue
            line["columns"][col] = {"value": implied, "certain": True}
            line.setdefault("resolved", {})[f"column_{col}"] = {
                "method": "ARITHMETIC_RECONCILED", "value": implied, "printed_readings": readings, "supporting": support,
                "evidence": f"{len(parts)} row(s) read cleanly add up to {implied:g}"}
            if col == line["total_col"]:
                line["line_total"], line["certain"]["line_total"] = implied, True
                line["line_total_rupees"] = round(implied * line["scale"], 2)
        if line["row_kind"] == "SUBTOTAL":
            subtotals.append(line)
            group = []


def _same_figure(reading: str, value: float) -> bool:
    """Does an OCR reading, stripped of rule remnants, show exactly this figure?"""
    m = re.search(r"\d[\d,]*(?:\.\d+)?", reading or "")
    return bool(m) and abs(float(m.group(0).replace(",", "")) - value) < 0.005
