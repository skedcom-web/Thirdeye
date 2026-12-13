"""Citizen-facing aggregate intelligence over the Verified GO Database --
backs '/my-area' and '/districts' (Third Eye 4.0 blueprint: My Area
Dashboard, District Intelligence, Financial Intelligence, Timeline
Intelligence -- Phase 1 + Timeline scope only).

Same trust boundary as public.py: every query here is scoped to
go_records.status == 'approved' (see _approved_where) -- a pending or
rejected record must never contribute to a count, a sum, or a ranking.
Every function is built only from the 7 fields the extraction pipeline
actually produces (go_number, go_date, department, subject, budget,
district, scheme_name) -- no fabricated project/status/location data, no
generated summaries. Where there is nothing approved in scope, functions
return None/[] rather than a dict of zeros -- callers render the
empty-state standard ("No approved government actions available for this
district yet.") instead of a zero-filled chart.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from . import district_rules
from .public import DEPARTMENT_LABELS
from .review import STATUS_APPROVED

# Transparent, auditable keyword heuristic against the real `subject` field
# -- NOT an authoritative classification. Mirrors the category taxonomy the
# landing page already uses (cat-roads/cat-health/cat-edu/cat-water/
# cat-agri/cat-community in theme.css) so the whole site stays visually and
# conceptually consistent instead of inventing a different split.
_KEYWORDS = {
    "roads": ("road", "highway", "bridge", "culvert", "flyover"),
    "health": ("hospital", "health", "medical", "clinic", "phc", "dispensary"),
    "edu": ("school", "college", "education", "teacher", "hostel"),
    "water": ("water", "drainage", "sanitation", "sewerage", "pipeline", "irrigation"),
    "agri": ("agriculture", "farmer", "crop", "fisheries"),
    "community": ("housing", "house", "park", "community hall", "public building", "welfare"),
}

# Keys deliberately match the landing page's existing `cat-*` CSS classes
# (theme.css) exactly -- e.g. "edu" not "education" -- so a category card
# here (`class="cat-{{ c.key }}"`) reuses that established styling/coloring
# instead of inventing a parallel taxonomy.
SUBJECT_KEYWORDS: dict[str, tuple[str, ...]] = _KEYWORDS

CATEGORY_LABELS: dict[str, str] = {
    "roads": "Roads",
    "health": "Healthcare",
    "edu": "Education",
    "water": "Water & Sanitation",
    "agri": "Agriculture",
    "community": "Community Development",
}

CATEGORY_ICONS: dict[str, str] = {
    "roads": "🚧",
    "health": "🏥",
    "edu": "🏫",
    "water": "💧",
    "agri": "🌾",
    "community": "🏘",
}

EMPTY_STATE_MESSAGE = "No approved government actions available for this district yet."


def _approved_where(district: str | None, *, only_district: bool = False) -> tuple[str, list]:
    """Mirrors public.py::_filters -- the one WHERE clause every aggregate
    in this module shares, so a pending/rejected record or an
    out-of-scope district can never leak into a count or a sum.

    `only_district` narrows to orders naming that district alone. Money is
    always summed this way: an order shared by several districts states one
    amount for all of them, so it is neither divided nor repeated."""
    where = ["r.status = ?", "r.publication_status = 'published'"]
    params: list = [STATUS_APPROVED]
    if district:
        rule = district_rules.names_only_district if only_district else district_rules.names_district
        condition, district_params = rule(district)
        where.append(condition)
        params.extend(district_params)
    return " AND ".join(where), params


def _funds(conn: sqlite3.Connection, where: str, params: list) -> float:
    return conn.execute(
        f"""
        SELECT COALESCE(SUM(safe_real(f.normalized_value)), 0) AS total
          FROM go_records r
          JOIN go_fields f ON f.record_id = r.id AND f.field_name = 'budget' AND f.superseded_by IS NULL
         WHERE {where}
        """,
        params,
    ).fetchone()["total"]


def _parse_date(value: str | None) -> date | None:
    """Defensive ISO-date parse -- skip, never guess, on anything that
    doesn't cleanly parse as YYYY-MM-DD (some OCR'd go_date values are
    imperfect free text even after normalization)."""
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _parse_amount(value: str | None) -> float | None:
    """Defensive numeric parse -- skip, never guess, on anything that
    doesn't cleanly parse as a number. `budget` is normally a clean
    unit-multiplied decimal (extraction/metadata.py::extract_budget), but a
    reviewer can freely overwrite any field via Correct with arbitrary text
    -- a real production record has "NA" here, meaning "not applicable,"
    which a bare float() crashed on (confirmed via the actual traceback).
    The SQL-side aggregates elsewhere in this module use safe_real(...) (SQLite's CAST(... AS REAL) semantics),
    which SQLite/Turso already silently resolves to 0 for non-numeric text
    -- this is the one place doing the conversion in Python instead, so it
    needs its own guard."""
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def format_inr(amount: float) -> str:
    """Indian Lakh/Crore formatting matching the blueprint's own example
    ("₹5.6 Crore") -- citizens read large government figures in
    lakhs/crores, not raw rupee counts."""
    if amount >= 1_00_00_000:
        value = f"{amount / 1_00_00_000:.2f}".rstrip("0").rstrip(".")
        return f"₹{value} Crore"
    if amount >= 1_00_000:
        value = f"{amount / 1_00_000:.2f}".rstrip("0").rstrip(".")
        return f"₹{value} Lakh"
    return f"₹{amount:,.0f}"


def format_rupees(value: str | float | None) -> str | None:
    """The exact amount with Indian digit grouping ("₹24,85,34,990"), or None
    when the stored value is not a plain number."""
    amount = _parse_amount(str(value)) if value is not None else None
    if amount is None or amount != amount or abs(amount) == float("inf"):
        return None
    whole, _, paise = f"{abs(amount):.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = [tail]
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{'-' if amount < 0 else ''}₹{','.join(groups)}{'.' + paise if paise != '00' else ''}"


def format_day(value: str | date | None) -> str:
    """"04 Nov 2026" for a stored ISO date; anything else as it is."""
    day = value if isinstance(value, date) else _parse_date(value)
    return day.strftime("%d %b %Y") if day else (str(value) if value else "")


def area_summary(conn: sqlite3.Connection, district: str | None = None) -> dict | None:
    """Development Summary cards for /my-area. Returns None (not a dict of
    zeros) when nothing approved exists in scope -- the route renders the
    empty-state standard in that case instead of five zero-filled cards."""
    where, params = _approved_where(district)

    total_records = conn.execute(f"SELECT COUNT(*) AS n FROM go_records r WHERE {where}", params).fetchone()["n"]
    if total_records == 0:
        return None

    total_funds = _funds(conn, *_approved_where(district, only_district=True))
    shared_orders, shared_funds = 0, 0.0
    if district:
        only_where, only_params = _approved_where(district, only_district=True)
        only_records = conn.execute(f"SELECT COUNT(*) AS n FROM go_records r WHERE {only_where}", only_params).fetchone()["n"]
        shared_orders = total_records - only_records
        shared_funds = _funds(conn, where, params) - total_funds

    departments_involved = conn.execute(
        f"""
        SELECT COUNT(DISTINCT dc.department_bucket) AS n
          FROM go_records r
          JOIN documents d ON d.id = r.document_id
          JOIN document_categories dc ON dc.document_id = d.id
         WHERE {where} AND dc.department_bucket IS NOT NULL
        """,
        params,
    ).fetchone()["n"]

    schemes_available = conn.execute(
        f"""
        SELECT COUNT(DISTINCT f.normalized_value) AS n
          FROM go_records r
          JOIN go_fields f ON f.record_id = r.id AND f.field_name = 'scheme_name' AND f.superseded_by IS NULL
         WHERE {where}
        """,
        params,
    ).fetchone()["n"]

    new_gos_this_month = conn.execute(
        f"""
        SELECT COUNT(*) AS n
          FROM go_records r
         WHERE {where} AND substr(r.reviewed_at, 1, 7) = to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM')
        """,
        params,
    ).fetchone()["n"]

    go_dates = conn.execute(
        f"""
        SELECT f.normalized_value AS value
          FROM go_records r
          JOIN go_fields f ON f.record_id = r.id AND f.field_name = 'go_date' AND f.superseded_by IS NULL
         WHERE {where}
        """,
        params,
    ).fetchall()
    parsed_dates = [d for d in (_parse_date(row["value"]) for row in go_dates) if d is not None]
    latest_action_date = max(parsed_dates) if parsed_dates else None

    return {
        "total_funds": total_funds,
        "shared_orders": shared_orders,
        "shared_funds": shared_funds,
        "government_initiatives": total_records,
        "departments_involved": departments_involved,
        "schemes_available": schemes_available,
        "new_gos_this_month": new_gos_this_month,
        "latest_action_date": latest_action_date,
    }


def citizen_category_counts(conn: sqlite3.Connection, district: str | None = None) -> list[dict]:
    """Count of approved GOs per citizen-facing category (see
    SUBJECT_KEYWORDS) -- a transparent, auditable keyword match against the
    real `subject` field, not an authoritative classification. Categories
    with zero matches are omitted rather than shown as an empty stat."""
    where, params = _approved_where(district)
    # One pass over the subjects for all categories, not one per category.
    columns = ", ".join(
        "COUNT(*) FILTER (WHERE " + " OR ".join("f.normalized_value ILIKE ?" for _ in keywords) + f") AS {key}"
        for key, keywords in SUBJECT_KEYWORDS.items()
    )
    counts = conn.execute(
        f"""
        SELECT {columns}
          FROM go_records r
          JOIN go_fields f ON f.record_id = r.id AND f.field_name = 'subject' AND f.superseded_by IS NULL
         WHERE {where}
        """,
        [*(f"%{kw}%" for keywords in SUBJECT_KEYWORDS.values() for kw in keywords), *params],
    ).fetchone()
    results = []
    for key, keywords in SUBJECT_KEYWORDS.items():
        count = counts[key]
        if count:
            results.append(
                {
                    "key": key,
                    "label": CATEGORY_LABELS[key],
                    "icon": CATEGORY_ICONS[key],
                    "count": count,
                }
            )
    return results


def financial_breakdown(conn: sqlite3.Connection, district: str | None = None) -> dict | None:
    """Budget breakdown by department bucket + a monthly spend trend (last
    6 months with any approved spend), both from the real `budget` field.
    Returns None if there's no budget data in scope at all (empty-state
    standard) -- never renders a zero-filled chart."""
    where, params = _approved_where(district, only_district=True)

    by_department_rows = conn.execute(
        f"""
        SELECT dc.department_bucket AS bucket,
               COALESCE(SUM(safe_real(f.normalized_value)), 0) AS total,
               COUNT(*) AS n
          FROM go_records r
          JOIN documents d ON d.id = r.document_id
          JOIN document_categories dc ON dc.document_id = d.id
          JOIN go_fields f ON f.record_id = r.id AND f.field_name = 'budget' AND f.superseded_by IS NULL
         WHERE {where} AND dc.department_bucket IS NOT NULL
         GROUP BY dc.department_bucket
        HAVING COALESCE(SUM(safe_real(f.normalized_value)), 0) > 0
         ORDER BY total DESC
        """,
        params,
    ).fetchall()
    by_department = [
        {
            "bucket": r["bucket"],
            "label": DEPARTMENT_LABELS.get(r["bucket"], r["bucket"].title()),
            "total": r["total"],
            "count": r["n"],
        }
        for r in by_department_rows
    ]

    trend_rows = conn.execute(
        f"""
        SELECT substr(godate.normalized_value, 1, 7) AS month,
               COALESCE(SUM(safe_real(budget.normalized_value)), 0) AS total
          FROM go_records r
          JOIN go_fields godate ON godate.record_id = r.id AND godate.field_name = 'go_date' AND godate.superseded_by IS NULL
          JOIN go_fields budget ON budget.record_id = r.id AND budget.field_name = 'budget' AND budget.superseded_by IS NULL
         WHERE {where}
         GROUP BY month
        HAVING substr(godate.normalized_value, 1, 7) IS NOT NULL
         ORDER BY month DESC
         LIMIT 6
        """,
        params,
    ).fetchall()
    monthly_trend = [{"month": r["month"], "total": r["total"]} for r in reversed(trend_rows)]

    if not by_department and not monthly_trend:
        return None
    return {"by_department": by_department, "monthly_trend": monthly_trend}


def timeline_feed(
    conn: sqlite3.Connection, district: str | None = None, limit: int = 50, offset: int = 0,
) -> list[dict]:
    """Reverse-chronological feed of approved GOs for /my-area's Timeline
    Intelligence section. Each entry carries exactly the fields approved in
    product review: department, the real subject (template truncates for
    display), budget if present, and the GO's own date -- no synthesized
    summary, no inferred outcome, no fabricated status. Rows without a
    parseable go_date are skipped rather than mis-ordered or guessed at."""
    where, params = _approved_where(district)
    rows = conn.execute(
        f"""
        SELECT r.id AS record_id, r.go_identifier AS go_identifier, dep.normalized_value AS department,
               dc.department_bucket AS department_bucket,
               subj.normalized_value AS subject,
               budget.normalized_value AS budget,
               godate.normalized_value AS go_date
          FROM go_records r
          JOIN documents d ON d.id = r.document_id
          LEFT JOIN document_categories dc ON dc.document_id = d.id
          LEFT JOIN go_fields dep ON dep.record_id = r.id AND dep.field_name = 'department' AND dep.superseded_by IS NULL
          LEFT JOIN go_fields subj ON subj.record_id = r.id AND subj.field_name = 'subject' AND subj.superseded_by IS NULL
          LEFT JOIN go_fields budget ON budget.record_id = r.id AND budget.field_name = 'budget' AND budget.superseded_by IS NULL
          LEFT JOIN go_fields godate ON godate.record_id = r.id AND godate.field_name = 'go_date' AND godate.superseded_by IS NULL
         WHERE {where}
        """,
        params,
    ).fetchall()

    entries = []
    for row in rows:
        parsed = _parse_date(row["go_date"])
        if parsed is None:
            continue
        entries.append(
            {
                "record_id": row["record_id"],
                "go_identifier": row["go_identifier"],
                "department": row["department"],
                "department_label": DEPARTMENT_LABELS.get(row["department_bucket"], "Other"),
                "subject": row["subject"],
                "budget": _parse_amount(row["budget"]),
                "go_date": parsed,
            }
        )
    entries.sort(key=lambda e: e["go_date"], reverse=True)
    page = entries[offset : offset + limit]
    named = district_rules.districts_by_record(conn, [e["record_id"] for e in page])
    for entry in page:
        entry["districts"] = named.get(int(entry["record_id"]), [])
        entry["district_count"] = len(entry["districts"])
    return page


def district_ranking(conn: sqlite3.Connection, *, sort: str = "funds") -> list[dict]:
    """Districts with at least one approved GO, ranked by total funds or by
    count -- mirrors public.py::filter_options()'s 'only show what has
    data' precedent rather than padding out every official district with
    fake zeros for ones with no coverage yet.

    `total_funds` counts only orders naming that district alone; orders
    shared with other districts are reported in `shared_orders`."""
    named, params = district_rules.published_names_sql()
    order = "total_funds" if sort == "funds" else "project_count"
    rows = conn.execute(
        f"""
        WITH named AS ({named}),
             spread AS (SELECT record_id, COUNT(*) AS n FROM named GROUP BY record_id)
        SELECT named.district AS district, COUNT(*) AS project_count,
               COALESCE(SUM(CASE WHEN spread.n = 1 THEN safe_real(budget.normalized_value) END), 0) AS total_funds,
               COUNT(*) FILTER (WHERE spread.n > 1) AS shared_orders
          FROM named JOIN spread ON spread.record_id = named.record_id
          LEFT JOIN go_fields budget ON budget.record_id = named.record_id AND budget.field_name = 'budget' AND budget.superseded_by IS NULL
         GROUP BY named.district
         ORDER BY {order} DESC, named.district
        """,
        params,
    ).fetchall()
    return [
        {"district": r["district"], "project_count": r["project_count"], "total_funds": r["total_funds"], "shared_orders": r["shared_orders"]}
        for r in rows
    ]
