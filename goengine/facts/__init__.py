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

READER_VERSION = "facts-1.1-g3c"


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
