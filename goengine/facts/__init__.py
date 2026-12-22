"""BP10 G3b: facts an order states beside its core fields.

Procurement and file references, typed amounts, cost-table lines and checks,
read from the page text and the reconstructed tables. Software only proposes:
nothing here is stored, shown to citizens or used to decide anything (storage
and review are G3c).
"""

from __future__ import annotations

from .amounts import amount_facts
from .checks import run_checks
from .costlines import cost_lines
from .parties import find_parties
from .places import find_places
from .references import find_references

# facts-1.2: amount roles and repeats, rate-contract/LOA references, recital
# party roles, scale and arithmetic reconciliation of cost tables, and the
# all-capitals department heading.
# facts-1.3: a total row read as one cell gives its figure to the amount column;
# an unclear subtotal or total is reconciled from clean rows and its own
# readings; a row checked in several columns keeps its least favourable result.
# (facts-1.2 was the first reading of GO1232 in the same engineering task.)
READER_VERSION = "facts-1.3"


def read_facts(pages: list, tables: list[dict] | None = None) -> dict:
    """`pages` are objects with `page_number` and `text` (extraction.text.PageText)."""
    tables = tables or []
    lines = cost_lines(tables)
    return {"reader_version": READER_VERSION,
            "references": find_references(pages),
            "amounts": amount_facts(pages),
            "cost_lines": lines,
            "parties": find_parties(pages),
            "places": find_places(pages),
            "checks": run_checks(pages, tables, lines)}
