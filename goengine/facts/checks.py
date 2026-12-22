"""Arithmetic checks (BP10 design 3.3): only between figures of the same
meaning, only when every figure involved was read cleanly. A check reports; it
never changes a figure.
"""

from __future__ import annotations

import re

AGREES, ROUNDING, MISMATCH, CANNOT = "agrees", "rounding difference", "mismatch", "cannot check"
# facts-1.2: a figure found from the other two of quantity x unit price = total
# and carried by the cell's own readings. It is not an independent agreement.
RECONCILED = "reconciled"

_UNITS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("x x twenty thirty forty fifty sixty seventy eighty ninety".split()) if i > 1}
_SCALES = {"thousand": 1000, "lakh": 100000, "lakhs": 100000, "crore": 10000000, "crores": 10000000}
_WORDED = re.compile(r"(?:Rs\.?|₹)\s*([\d,]+(?:\.\d+)?)\s*(?:/\s*-)?\s*\(\s*Rupees\s+([^)]{3,240}?)\s*(?:only)?\s*\)", re.I)


def words_to_number(words: str) -> int | None:
    """English amount words in the Indian system; None if any word is unknown."""
    total = current = 0
    for word in re.findall(r"[a-z]+", words.lower()):
        if word in ("and", "only", "rupees"):
            continue
        if word in _UNITS:
            current += _UNITS[word]
        elif word in _TENS:
            current += _TENS[word]
        elif word == "hundred":
            current *= 100
        elif word in _SCALES:
            total += max(current, 1) * _SCALES[word]
            current = 0
        else:
            return None
    return total + current or None


def precision(printed: str, scale: int = 1) -> float:
    """The smallest unit the printed figure can express, in rupees."""
    m = re.search(r"\d[\d,]*(\.\d+)?", printed or "")
    decimals = len(m.group(1)) - 1 if m and m.group(1) else 0
    return scale / (10 ** decimals)


def compare(expected: float, stated: float, unit: float) -> str:
    difference = abs(expected - stated)
    if difference < 0.005:
        return AGREES
    return ROUNDING if difference <= unit else MISMATCH


def _check(kind: str, result: str, **detail) -> dict:
    return {"check": kind, "result": result, **detail}


def _line_checks(lines: list[dict]) -> list[dict]:
    out = []
    for line in lines:
        q, u, t = line.get("quantity"), line.get("unit_price"), line.get("line_total")
        if line["row_kind"] != "ITEM" or u is None or t is None or q is None:
            continue
        where = {"page": line["page"], "table_index": line["table_index"], "row_index": line["row_index"]}
        if line.get("resolved"):
            how = next(iter(line["resolved"].values()))
            out.append(_check("line", RECONCILED, computed=q * u, stated=t, reason=how["evidence"],
                              supporting=how["supporting"], **where))
            continue
        if not all(line["certain"][k] for k in ("quantity", "unit_price", "line_total")):
            out.append(_check("line", CANNOT, reason="a figure in the line is uncertain", **where))
            continue
        out.append(_check("line", compare(q * u, t, precision(line["total_printed"])),
                          computed=q * u, stated=t, **where))
    return out


def _total_checks(lines: list[dict]) -> list[dict]:
    """Each amount column against its own rows. One unreadable or doubtful
    figure anywhere in the column means it cannot be checked."""
    out, group, subtotals, table = [], [], [], None
    for line in lines:
        key = line["table_page"], line["table_index"]
        if key != table:
            group, subtotals, table = [], [], key
        if not line["columns"]:
            continue
        if line["row_kind"] == "ITEM":
            group.append(line)
            continue
        parts = group if line["row_kind"] == "SUBTOTAL" else (subtotals + group)
        kind = line["row_kind"].lower()
        for col, stated in line["columns"].items():
            if not parts:
                break
            where = {"page": line["page"], "table_index": line["table_index"], "row_index": line["row_index"], "column": col}
            values = [p["columns"].get(col) for p in parts]
            if line["continued_table"]:
                out.append(_check(kind, CANNOT, reason="the table began on an earlier page", **where))
            elif f"column_{col}" in (line.get("resolved") or {}):
                how = line["resolved"][f"column_{col}"]
                out.append(_check(kind, RECONCILED, computed=how["value"], stated=how["value"], reason=how["evidence"],
                                  supporting=how["supporting"], **where))
            elif not stated["certain"] or any(v is None or not v["certain"] for v in values):
                out.append(_check(kind, CANNOT, reason="a figure in the column is missing or uncertain", **where))
            else:
                computed = sum(v["value"] for v in values)
                out.append(_check(kind, compare(computed, stated["value"], precision(line["total_printed"])),
                                  computed=computed, stated=stated["value"], **where))
        if line["row_kind"] == "SUBTOTAL":
            subtotals.append(line)
            group = []
    return out


def _word_checks(pages: list) -> list[dict]:
    out = []
    for page in pages:
        for m in _WORDED.finditer(page.text):
            figure = float(m.group(1).replace(",", ""))
            words = re.sub(r"\s+", " ", m.group(2))
            said = words_to_number(words)
            if said is None:
                out.append(_check("words", CANNOT, reason="the words could not all be read", page=page.page_number,
                                  stated=figure))
            else:
                out.append(_check("words", compare(said, figure, 0), computed=said, stated=figure, words=words,
                                  page=page.page_number))
    return out


def _text_and_table(pages: list, lines: list[dict]) -> list[dict]:
    """A total the prose states against the grand total of a table: only a figure
    the prose itself calls the total."""
    totals = [l for l in lines if l["row_kind"] == "TOTAL" and l["line_total"] and l["certain"]["line_total"]
              and l["unit"] is None]
    if not totals:
        return []
    grand = max(totals, key=lambda l: l["line_total"])
    out = []
    for page in pages:
        # only phrases that name the whole, never the cost of one item
        for m in re.finditer(r"(?:grand\s+total|total\s+financial\s+requirement|total\s+requirement|overall\s+cost)[^.;]{0,120}?"
                             r"(?:Rs\.?|₹)\s*([\d,]{6,})", page.text, re.I | re.S):
            stated = float(m.group(1).replace(",", ""))
            if 0.5 * grand["line_total"] <= stated <= 2 * grand["line_total"]:
                out.append(_check("text and table", compare(grand["line_total"], stated, 1), computed=grand["line_total"],
                                  stated=stated, page=page.page_number))
    return out


def run_checks(pages: list, tables: list[dict], lines: list[dict]) -> list[dict]:
    return _line_checks(lines) + _total_checks(lines) + _word_checks(pages) + _text_and_table(pages, lines)
