"""Seed data: an explicit one-off step for a FRESH database only.

In the SQLite era these rows were written by init_db() on every process
start. They are now applied only on request (`thirdeye seed`), after
`thirdeye migrate up`, and never before a Turso import -- the import brings
the real production rows with their original ids.

  seed_defaults      system settings defaults (was an INSERT in
                     schema_diagnostics.sql); also what the test template uses
  seed_tamil_nadu    TN state, 38 districts, official sources + versions
  seed_registry      registry.seed(): official source list, idempotent by name
"""

from __future__ import annotations

from .db import Connection, utcnow


def seed_defaults(conn: Connection) -> None:
    conn.execute(
        "INSERT INTO system_settings (key, value) VALUES ('diagnostics_retention_days', '30') "
        "ON CONFLICT (key) DO NOTHING"
    )


def seed_tamil_nadu(conn: Connection) -> None:
    """Tamil Nadu state, its 38 districts and the official sources (moved
    unchanged from the SQLite-era init_db(); upserts by natural key)."""
    now_ts = utcnow()
    # Insert State
    conn.execute(
        "INSERT INTO states (name, code, status, active, created_at) VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        ("Tamil Nadu", "TN", "ACTIVE", 1, now_ts)
    )
    state_row = conn.execute("SELECT id FROM states WHERE code = 'TN'").fetchone()
    if not state_row:
        return
    state_id = state_row["id"]

    # Insert 38 Districts of Tamil Nadu
    districts = [
        ("Ariyalur", "AR"), ("Chengalpattu", "CGL"), ("Chennai", "CHN"), ("Coimbatore", "CBE"),
        ("Cuddalore", "CUD"), ("Dharmapuri", "DPI"), ("Dindigul", "DGL"), ("Erode", "ERD"),
        ("Kallakurichi", "KKI"), ("Kanchipuram", "KPM"), ("Kanyakumari", "KK"), ("Karur", "KRR"),
        ("Krishnagiri", "KGI"), ("Madurai", "MDU"), ("Mayiladuthurai", "MYD"), ("Nagapattinam", "NGP"),
        ("Namakkal", "NKL"), ("Nilgiris", "NIL"), ("Perambalur", "PBL"), ("Pudukkottai", "PDK"),
        ("Ramanathapuram", "RMD"), ("Ranipet", "RPT"), ("Salem", "SLM"), ("Sivaganga", "SVG"),
        ("Tenkasi", "TKS"), ("Thanjavur", "TJV"), ("Theni", "TNI"), ("Thoothukudi", "TUT"),
        ("Tiruchirappalli", "TRY"), ("Tirunelveli", "TNV"), ("Tirupathur", "TPT"), ("Tiruppur", "TPU"),
        ("Tiruvallur", "TLR"), ("Tiruvannamalai", "TVM"), ("Tiruvarur", "TVR"), ("Vellore", "VEL"),
        ("Viluppuram", "VPM"), ("Virudhunagar", "VDG")
    ]
    for name, code in districts:
        conn.execute(
            "INSERT INTO districts (state_id, name, code, status, certification_status, publication_status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (state_id, name, code, "CONFIGURED", "PENDING", "NOT_PUBLISHED", now_ts)
        )

    # Insert Official Sources from registry
    from . import registry
    year = registry._year_param()
    for spec in registry.SEED_SOURCES:
        name = spec["name"]
        department = spec["department"]
        if "dep_id" in spec:
            url = f"https://www.tn.gov.in/go.php?dep_id={spec['dep_id']}&year={year}"
            src_type = "department_site"
            src_category = "Department Portal"
            priority = "High"
        else:
            url = spec["url"].format(year=year)
            src_type = spec["source_type"]
            src_category = spec["source_category"]
            priority = spec["priority"]
        
        adapter = "tn_go_portal"
        
        existing = conn.execute("SELECT id FROM sources WHERE name = ?", (name,)).fetchone()
        if existing is None:
            host = url.split("//")[-1].split("/")[0]
            cur = conn.execute(
                """
                INSERT INTO sources
                    (name, department, url, host, source_type, adapter, active,
                     crawl_frequency, priority, source_category, state_id, discovery_method, lifecycle_status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, 'daily', ?, ?, ?, 'listing_page', 'ACTIVE', ?)
                """,
                (name, department, url, host, src_type, adapter, priority, src_category, state_id, now_ts)
            )
            source_id = cur.lastrowid
            conn.execute(
                """
                INSERT INTO source_versions
                    (source_id, version, name, department, url, discovery_method, active,
                     crawl_frequency, changed_by, changed_at, change_reason)
                VALUES (?, 1, ?, ?, ?, 'listing_page', 1, 'daily', 'system', ?, 'initial seed')
                """,
                (source_id, name, department, url, now_ts)
            )


def seed_registry(conn: Connection) -> None:
    from . import registry

    registry.seed(conn)


def seed_all(conn: Connection) -> None:
    """Everything a fresh installation used to receive on first boot."""
    seed_defaults(conn)
    states = conn.execute("SELECT COUNT(*) AS n FROM states").fetchone()["n"]
    if states == 0:
        seed_tamil_nadu(conn)
    seed_registry(conn)
