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
                    return None, False
                value, doubt = number(figures[col]["text"])
                return value, not figures[col].get("uncertain") and not doubt and not unit_flag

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
                "boxes": {c: x.get("bbox") for c, x in own.items()}})
    return out
