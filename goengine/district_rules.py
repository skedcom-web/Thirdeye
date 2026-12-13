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
from functools import lru_cache
from typing import Iterable

from .extraction.patterns import DISTRICT_ALIASES, TN_DISTRICTS, normalize_district
from .review import NON_VALUE_STATUSES, published_where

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


@lru_cache(maxsize=4096)
def canonical(name: str | None) -> str | None:
    """The public name of a district, or None for blanks and status words. A
    name that is not a known district is returned as given."""
    text = (name or "").strip()
    if not text or text.upper() in NON_VALUE_STATUSES:
        return None
    return _OTHER_SPELLINGS.get(text.lower()) or normalize_district(text) or text


def spellings(district: str) -> tuple[str, ...]:
    """Every stored or typed form of a district's name, in lower case."""
    name = canonical(district) or district.strip()
    return _SPELLINGS.get(name, (name.lower(),))


def _naming(condition: str) -> str:
    """Ids of orders with a stored district meeting `condition` (on {d})."""
    return f"""
        SELECT f.record_id FROM go_fields f
         WHERE f.field_name = 'district' AND f.superseded_by IS NULL
           AND f.normalized_value NOT IN ({_STATUS_WORDS}) AND {condition.format(d="LOWER(f.normalized_value)")}
        UNION ALL
        SELECT j.record_id FROM go_jurisdiction j JOIN go_jurisdiction_districts jd ON jd.jurisdiction_id = j.id
         WHERE {condition.format(d="LOWER(jd.district)")}"""


def names_district(district: str, alias: str = "r") -> tuple[str, list]:
    """SQL condition: the order names this district."""
    names = spellings(district)
    marks = ", ".join("?" for _ in names)
    return f"{alias}.id IN ({_naming('{d} IN (' + marks + ')')})", [*names, *names]


def names_only_district(district: str, alias: str = "r") -> tuple[str, list]:
    """SQL condition: the order names this district and no other. Only such an
    order's amount may be counted towards a district total."""
    sql, params = names_district(district, alias)
    names = spellings(district)
    marks = ", ".join("?" for _ in names)
    return (f"({sql} AND {alias}.id NOT IN ({_naming('{d} NOT IN (' + marks + ')')}))",
            [*params, *names, *names])


def confirmed_statewide(alias: str = "r") -> str:
    """SQL condition: a reviewer confirmed the order applies to the whole
    State. A statewide reading by the software alone never counts."""
    return (f"{alias}.id IN (SELECT record_id FROM go_jurisdiction"
            " WHERE jurisdiction_type = 'STATEWIDE' AND origin = 'corrected')")


def published_names_sql() -> tuple[str, list]:
    """SQL for (record_id, district) over published orders, one row per order
    and public district name."""
    known = [(spelling, name) for name, spellings in _SPELLINGS.items() for spelling in spellings]
    values = ", ".join("(?, ?)" for _ in known)
    sql = f"""
        SELECT DISTINCT p.record_id AS record_id, COALESCE(m.name, p.district) AS district
          FROM ({PAIRS_SQL}) p
          JOIN go_records r ON r.id = p.record_id AND {published_where('r')}
          LEFT JOIN (VALUES {values}) AS m(spelling, name) ON m.spelling = LOWER(p.district)"""
    return sql, [v for pair in known for v in pair]


def published_districts(conn: sqlite3.Connection) -> list[str]:
    """Public names of every district named by at least one published order."""
    rows = conn.execute(
        f"SELECT DISTINCT p.district AS district FROM ({PAIRS_SQL}) p JOIN go_records r ON r.id = p.record_id WHERE {published_where('r')}"
    ).fetchall()
    return sorted({name for name in (canonical(row["district"]) for row in rows) if name})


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


def evidence(conn: sqlite3.Connection, record_id: int) -> list[dict]:
    """The passages that name this order's districts: page, quote and the
    districts each passage supports, in page order."""
    found: dict[tuple[int, str], set[str]] = {}
    for row in conn.execute(
        "SELECT jd.district, jd.source_page, jd.source_text FROM go_jurisdiction_districts jd"
        " JOIN go_jurisdiction j ON j.id = jd.jurisdiction_id WHERE j.record_id = ? ORDER BY jd.source_page, jd.id", (record_id,)
    ).fetchall():
        name = canonical(row["district"])
        if name:
            found.setdefault((int(row["source_page"]), " ".join(row["source_text"].split())), set()).add(name)
    return [{"page": page, "text": text, "districts": sorted(names)} for (page, text), names in found.items()]
