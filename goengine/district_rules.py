"""The one rule for which district a public order belongs to (BP07).

An order belongs to a district when its jurisdiction evidence names that
district, or its current `district` field does. Publication already blocks an
extracted field value the evidence does not support, so a published value is
either evidence-backed or human-confirmed. Addresses, the department's office
and a visitor's own location are never evidence of jurisdiction.

Every public page uses this module, so a district shows the same orders
everywhere. Stored names are never rewritten: older spellings are treated as
the same district when filtering and shown under one public name.
"""

from __future__ import annotations

import sqlite3
from typing import Iterable

from .extraction.patterns import DISTRICT_ALIASES, TN_DISTRICTS, normalize_district
from .review import NON_VALUE_STATUSES

# Spellings used by the seeded `districts` table. Kept out of the extraction
# aliases on purpose: this module must not change what extraction reads.
_OTHER_SPELLINGS: dict[str, str] = {"kanchipuram": "Kancheepuram", "kanyakumari": "Kanniyakumari"}

_SPELLINGS: dict[str, tuple[str, ...]] = {
    name: tuple(sorted({name.lower()} | {a for src in (DISTRICT_ALIASES, _OTHER_SPELLINGS) for a, n in src.items() if n == name}))
    for name in TN_DISTRICTS
}

_STATUS_WORDS = ", ".join(f"'{s}'" for s in NON_VALUE_STATUSES)

# (record_id, district) as stored; one order may repeat a district across the
# two sources, so callers work with sets.
PAIRS_SQL = f"""
    SELECT f.record_id AS record_id, f.normalized_value AS district
      FROM go_fields f
     WHERE f.field_name = 'district' AND f.superseded_by IS NULL
       AND f.normalized_value IS NOT NULL AND f.normalized_value NOT IN ({_STATUS_WORDS})
    UNION
    SELECT j.record_id AS record_id, jd.district AS district
      FROM go_jurisdiction j JOIN go_jurisdiction_districts jd ON jd.jurisdiction_id = j.id
"""


def canonical(name: str | None) -> str | None:
    """The public name of a district, or None for blanks and status words. A
    name that is not a known district is returned as given."""
    text = (name or "").strip()
    if not text or text.upper() in NON_VALUE_STATUSES:
        return None
    return _OTHER_SPELLINGS.get(text.lower()) or normalize_district(text) or text


def _spellings(district: str) -> tuple[str, ...]:
    name = canonical(district) or district.strip()
    return _SPELLINGS.get(name, (name.lower(),))


def names_district(district: str, alias: str = "r") -> tuple[str, list]:
    """SQL condition: the order names this district."""
    spellings = _spellings(district)
    marks = ", ".join("?" for _ in spellings)
    return f"{alias}.id IN (SELECT p.record_id FROM ({PAIRS_SQL}) p WHERE LOWER(p.district) IN ({marks}))", list(spellings)


def names_only_district(district: str, alias: str = "r") -> tuple[str, list]:
    """SQL condition: the order names this district and no other. Only such an
    order's amount may be counted towards a district total."""
    sql, params = names_district(district, alias)
    spellings = _spellings(district)
    marks = ", ".join("?" for _ in spellings)
    return (f"({sql} AND {alias}.id NOT IN (SELECT p.record_id FROM ({PAIRS_SQL}) p WHERE LOWER(p.district) NOT IN ({marks})))",
            [*params, *spellings])


def districts_by_record(conn: sqlite3.Connection, record_ids: Iterable[int] | None = None) -> dict[int, list[str]]:
    """Public district names per order, sorted. `record_ids=None` means every
    order; the caller is responsible for the published-only boundary."""
    sql, params = PAIRS_SQL, []
    if record_ids is not None:
        params = [int(i) for i in record_ids]
        if not params:
            return {}
        sql = f"SELECT p.record_id, p.district FROM ({PAIRS_SQL}) p WHERE p.record_id IN ({', '.join('?' for _ in params)})"
    found: dict[int, set[str]] = {}
    for row in conn.execute(sql, params).fetchall():
        name = canonical(row["district"])
        if name:
            found.setdefault(int(row["record_id"]), set()).add(name)
    return {record_id: sorted(names) for record_id, names in found.items()}
