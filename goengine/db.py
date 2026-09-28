"""SQLite connection handling and schema bootstrap."""

from __future__ import annotations

import os
import sqlite3
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, TypeVar

from .config import PACKAGE_DIR, Settings

_T = TypeVar("_T")

SCHEMA_PATH = PACKAGE_DIR / "schema.sql"
SCHEMA_PHASE2_PATH = PACKAGE_DIR / "schema_phase2.sql"
SCHEMA_PHASE3_PATH = PACKAGE_DIR / "schema_phase3.sql"
SCHEMA_DIAGNOSTICS_PATH = PACKAGE_DIR / "schema_diagnostics.sql"
SCHEMA_NETWORK_TESTS_PATH = PACKAGE_DIR / "schema_network_tests.sql"
SCHEMA_AGENT_PATH = PACKAGE_DIR / "schema_agent.sql"
SCHEMA_CITIZEN_PATH = PACKAGE_DIR / "schema_citizen.sql"
SCHEMA_DOCUMENT_BLOBS_PATH = PACKAGE_DIR / "schema_document_blobs.sql"
SCHEMA_ENGAGEMENT_PATH = PACKAGE_DIR / "schema_engagement.sql"
SCHEMA_REPUBLISH_PATH = PACKAGE_DIR / "schema_republish.sql"
SCHEMA_REVIEW_OPS_PATH = PACKAGE_DIR / "schema_review_ops.sql"

# Columns added to the pre-existing `sources` table for Phase 1 certification.
# SQLite's ALTER TABLE has no "ADD COLUMN IF NOT EXISTS", so this is applied
# idempotently in Python via PRAGMA table_info introspection instead of SQL.
SOURCES_PHASE2_COLUMNS: dict[str, str] = {
    "certification_status": "TEXT NOT NULL DEFAULT 'PENDING'",
    "certification_date": "TEXT",
    "last_crawl_success_at": "TEXT",
    "last_crawl_failure_at": "TEXT",
}

# Module 4 (OCR): which pages ended up OCR'd, and what the merged extraction
# looked like afterward.
EXTRACTIONS_PHASE2_COLUMNS: dict[str, str] = {
    "ocr_applied": "INTEGER NOT NULL DEFAULT 0",
    "ocr_pages_count": "INTEGER NOT NULL DEFAULT 0",
}
EXTRACTION_PAGES_PHASE2_COLUMNS: dict[str, str] = {
    "source": "TEXT NOT NULL DEFAULT 'digital'",
}

# Phase 3 -- Tamil numeral normalization audit trail. `text` is always the
# untouched OCR/text-layer original; `normalized_text` is populated only
# when normalization actually changed something (a Tamil digit glyph was
# replaced), so a reviewer can see exactly which pages were affected and
# compare both versions, per the zero-hallucination "preserve original
# evidence" principle -- NULL means "unchanged from `text`", not "unknown".
EXTRACTION_PAGES_PHASE3_TAMIL_COLUMNS: dict[str, str] = {
    "normalized_text": "TEXT",
}

# Modules 1-5 (Phase 3): geography linkage and the operational lifecycle
# state, distinct from the certification_status *result* columns Phase 2
# already added.
SOURCES_PHASE3_COLUMNS: dict[str, str] = {
    "state_id": "INTEGER REFERENCES states(id)",
    "district_id": "INTEGER REFERENCES districts(id)",
    "discovery_method": "TEXT",
    "lifecycle_status": "TEXT NOT NULL DEFAULT 'NEW'",
    "current_version": "INTEGER NOT NULL DEFAULT 1",
}

# Phase 3.3: the Source Registry blueprint's Priority and Source Type fields.
# `source_type` already exists (go_portal | gazette | department_site) with a
# CHECK constraint baked into the original CREATE TABLE and drives no other
# logic beyond that validation, so widening it to the blueprint's full
# taxonomy (GO Portal, Department Portal, District Portal, Gazette, Tender
# Portal, Scheme Portal, Notification Portal) as a *new* column -- validated
# in Python, same as `discovery_method` already is -- avoids an ALTER-TABLE
# rebuild of a table every other Phase 1-3 migration has only ever added
# columns to.
SOURCES_PHASE33_COLUMNS: dict[str, str] = {
    "priority": "TEXT NOT NULL DEFAULT 'Medium'",
    "source_category": "TEXT",
}

CRAWL_RUNS_DIAGNOSTICS_COLUMNS: dict[str, str] = {
    "pages_visited": "INTEGER NOT NULL DEFAULT 0",
    "dept_pages_found": "INTEGER NOT NULL DEFAULT 0",
    "go_listings_found": "INTEGER NOT NULL DEFAULT 0",
    "doc_pages_found": "INTEGER NOT NULL DEFAULT 0",
    "doc_links_found": "INTEGER NOT NULL DEFAULT 0",
    "pdf_links_found": "INTEGER NOT NULL DEFAULT 0",
    "downloaded_count": "INTEGER NOT NULL DEFAULT 0",
    "parsed_count": "INTEGER NOT NULL DEFAULT 0",
    "ocr_count": "INTEGER NOT NULL DEFAULT 0",
    "parser_failures": "INTEGER NOT NULL DEFAULT 0",
    "download_failures": "INTEGER NOT NULL DEFAULT 0",
    "rejected_links": "INTEGER NOT NULL DEFAULT 0",
    "skipped_links": "INTEGER NOT NULL DEFAULT 0",
    "proxy_used": "TEXT",
    "ssl_fallback_used": "INTEGER NOT NULL DEFAULT 0",
    "user_agent": "TEXT",
}

SOURCES_DIAGNOSTICS_COLUMNS: dict[str, str] = {
    "ssl_verification_enabled": "INTEGER NOT NULL DEFAULT 1",
    "allow_ssl_fallback": "INTEGER NOT NULL DEFAULT 0",
}

# Root Cause Classification Framework fields (operations/network_diagnosis.py).
# `failure_category` already existed and used to hold the literal string
# "network_failure" for almost everything; it now holds one of the fourteen
# definitive root-cause categories instead. These three columns are what
# make "last successful stage" / "failure stage" / "confidence" queryable
# rather than only visible if you read `error_message` by eye.
ROOT_CAUSE_COLUMNS: dict[str, str] = {
    "last_successful_stage": "TEXT",
    "failure_stage": "TEXT",
    "confidence_level": "TEXT",
    "exception_type": "TEXT",
    "exception_message": "TEXT",
}

# Comparative diagnostics (requirement 5): the conclusion drawn from
# comparing a target against control targets in the same run. Only
# meaningful for network_connectivity_tests, which is the only table that
# runs control targets alongside real targets in one batch.
NETWORK_TEST_COMPARISON_COLUMNS: dict[str, str] = {
    "comparison_conclusion": "TEXT",
}

# Phase 3.4 -- Local Extraction Agent. `source` distinguishes an OCR run
# produced live on this machine (the normal Render path -- when Tesseract is
# actually installed) from one submitted pre-computed by a local agent
# syncing a document it already OCR'd on hardware that has Tesseract.
OCR_RUNS_AGENT_COLUMNS: dict[str, str] = {
    "source": "TEXT NOT NULL DEFAULT 'server'",
}

# Local-only bookkeeping for `thirdeye sync`: which locally-downloaded
# documents have already been pushed to the cloud portal. Meaningless (just
# an unused column) on the cloud DB itself, since init_db() is identical on
# both sides.
DOCUMENTS_AGENT_SYNC_COLUMNS: dict[str, str] = {
    "agent_synced_at": "TEXT",
    "agent_sync_error": "TEXT",
}

# Distinguishes a normal scoped extraction request from a "resync_all"
# request: the latter carries no state/district/department scope and tells
# the local agent to reset its own local sync bookkeeping and re-push every
# archived document, rather than crawl/download anything. See
# operations/reset.py -- a production reset lives only on the server, so it
# can't clear the *local* agent's agent_synced_at column; queuing this kind
# of request is how the server asks the local machine to do that itself.
EXTRACTION_REQUESTS_KIND_COLUMNS: dict[str, str] = {
    "kind": "TEXT NOT NULL DEFAULT 'extraction'",
}

# GO Canonical Identifier Blueprint v1.0 -- derived identity columns, computed
# from go_number/go_date by goengine/go_identity.py, never extracted directly.
# All NULL until a record has both fields in a recognized format; backfilled
# for pre-existing records in init_db() below.
GO_RECORDS_IDENTITY_COLUMNS: dict[str, str] = {
    "go_number_raw": "TEXT",
    "go_number_numeric": "INTEGER",
    "go_year": "INTEGER",
    "go_identifier": "TEXT",
    "canonical_go_id": "TEXT",
    # Permanent GO URL slug (/go/{slug}) -- canonical_go_id with "/" replaced
    # by "-", so it inherits that column's own uniqueness guarantee.
    "go_url_slug": "TEXT",
}

# Departments whose DEPARTMENT_ABBREVIATIONS code changed after records were
# already computed with the old one -- go_identity.migrate_department_code
# recomputes identity for every record under that department so the change
# takes effect immediately, not just for future records. "School Education"
# moved "SE" -> "EDU" to match the Next Phase Blueprint's own example table.
GO_IDENTITY_DEPARTMENT_CODE_MIGRATIONS: tuple[str, ...] = ("School Education",)

# Phase 3.9 -- tracks the live version number a go_record is on. Bumped only
# by operations/republish.py::approve_revision(); go_identity.py never
# touches it, since a version bump never changes go_number/go_date/
# department (see schema_republish.sql for why those stay frozen).
GO_RECORDS_REPUBLISH_COLUMNS: dict[str, str] = {
    "current_version": "INTEGER NOT NULL DEFAULT 1",
}


def utcnow() -> str:
    """Timestamps are ISO-8601 UTC everywhere; audit trails need one clock."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path) -> sqlite3.Connection:
    """Local SQLite by default (dev/tests -- unchanged). If
    TURSO_DATABASE_URL/TURSO_AUTH_TOKEN are set, connects to a remote Turso
    database instead: the free-tier Render disk this local file would
    otherwise live on doesn't survive a redeploy, so production points here
    instead. See goengine/turso_db.py for why it's a remote-only connection
    (no local replica, no sync() durability gap) and exactly what subset of
    the sqlite3 API it mirrors."""
    turso_url = os.environ.get("TURSO_DATABASE_URL")
    turso_token = os.environ.get("TURSO_AUTH_TOKEN")
    if turso_url and turso_token:
        from .turso_db import TursoConnection

        return TursoConnection(turso_url, turso_token)  # type: ignore[return-value]

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _tolerate_write_blocked(fn: Callable[[], _T], description: str) -> _T | None:
    """Runs a boot-time schema/seed write, swallowing turso_db.WriteBlocked
    (2026-09-28 production outage: Turso rejected every write with a
    plan/quota "writes are blocked" response, and because init_db() ran
    these writes unconditionally at module-import time, the whole
    application failed to boot -- not just admin/write features, everything,
    including the citizen portal). Every write in init_db() is either
    idempotent DDL (`CREATE TABLE IF NOT EXISTS`, an `ALTER TABLE` gated on
    the column not already existing) or idempotent seeding (gated on the
    target being empty, or upserted by natural key) -- so on a database
    whose schema was already correct before writes got blocked, skipping is
    safe: it costs a not-yet-applied migration or seed row until writes
    resume, not correctness of what's already there. Only `WriteBlocked` is
    swallowed; any other failure (a genuine bad statement, a network error
    that exhausted retries) still propagates and fails the boot, same as
    before this existed."""
    try:
        return fn()
    except Exception as exc:
        from .turso_db import WriteBlocked

        if not isinstance(exc, WriteBlocked):
            raise
        print(f"init_db: skipping boot-time write ({description}) -- database writes are blocked: {exc}",
              file=sys.stderr)
        return None


def _ensure_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for name, ddl_type in columns.items():
        if name not in existing:
            _tolerate_write_blocked(
                lambda name=name, ddl_type=ddl_type: conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl_type}"),
                f"ALTER TABLE {table} ADD COLUMN {name}",
            )


def _seed_tamil_nadu(conn: sqlite3.Connection) -> None:
    now_ts = utcnow()
    # Insert State
    conn.execute(
        "INSERT OR IGNORE INTO states (name, code, status, active, created_at) VALUES (?, ?, ?, ?, ?)",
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
            "INSERT OR IGNORE INTO districts (state_id, name, code, status, certification_status, publication_status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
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


def _boot_script(conn: sqlite3.Connection, path: Path) -> None:
    _tolerate_write_blocked(lambda: conn.executescript(path.read_text(encoding="utf-8")), f"executescript {path.name}")


def init_db(settings: Settings) -> sqlite3.Connection:
    settings.ensure_dirs()
    conn = connect(settings.db_path)
    _boot_script(conn, SCHEMA_PATH)
    _boot_script(conn, SCHEMA_PHASE2_PATH)
    _ensure_columns(conn, "sources", SOURCES_PHASE2_COLUMNS)
    _ensure_columns(conn, "extractions", EXTRACTIONS_PHASE2_COLUMNS)
    _ensure_columns(conn, "extraction_pages", EXTRACTION_PAGES_PHASE2_COLUMNS)
    _ensure_columns(conn, "extraction_pages", EXTRACTION_PAGES_PHASE3_TAMIL_COLUMNS)
    _boot_script(conn, SCHEMA_PHASE3_PATH)
    _ensure_columns(conn, "sources", SOURCES_PHASE3_COLUMNS)
    _ensure_columns(conn, "sources", SOURCES_PHASE33_COLUMNS)
    _boot_script(conn, SCHEMA_DIAGNOSTICS_PATH)
    _ensure_columns(conn, "crawl_runs", CRAWL_RUNS_DIAGNOSTICS_COLUMNS)
    _ensure_columns(conn, "sources", SOURCES_DIAGNOSTICS_COLUMNS)
    _ensure_columns(conn, "crawl_evidences", ROOT_CAUSE_COLUMNS)
    _boot_script(conn, SCHEMA_NETWORK_TESTS_PATH)
    _ensure_columns(conn, "network_connectivity_tests", ROOT_CAUSE_COLUMNS)
    _ensure_columns(conn, "network_connectivity_tests", NETWORK_TEST_COMPARISON_COLUMNS)
    _boot_script(conn, SCHEMA_AGENT_PATH)
    _ensure_columns(conn, "ocr_runs", OCR_RUNS_AGENT_COLUMNS)
    _ensure_columns(conn, "documents", DOCUMENTS_AGENT_SYNC_COLUMNS)
    _ensure_columns(conn, "extraction_requests", EXTRACTION_REQUESTS_KIND_COLUMNS)
    _boot_script(conn, SCHEMA_CITIZEN_PATH)
    _boot_script(conn, SCHEMA_DOCUMENT_BLOBS_PATH)
    _boot_script(conn, SCHEMA_ENGAGEMENT_PATH)
    _ensure_columns(conn, "go_records", GO_RECORDS_IDENTITY_COLUMNS)
    _tolerate_write_blocked(
        lambda: conn.execute("CREATE INDEX IF NOT EXISTS idx_go_records_url_slug ON go_records(go_url_slug)"),
        "CREATE INDEX idx_go_records_url_slug",
    )
    _ensure_columns(conn, "go_records", GO_RECORDS_REPUBLISH_COLUMNS)
    _boot_script(conn, SCHEMA_REPUBLISH_PATH)
    _boot_script(conn, SCHEMA_REVIEW_OPS_PATH)

    # NOTE: go_identity.backfill_all()/migrate_department_code() used to run
    # here on every boot. Real record creation already computes identity
    # inline at parse time (see extract_and_store/correct_field), so this
    # was only ever a legacy-data safety net -- but compute_identity() does
    # 2-3 network round trips per record, and at real production scale
    # (thousands of records still missing identity, against a remote Turso
    # database) that turned a boot into a multi-minute operation, which
    # reads as a hung/crashed app to any platform's health check. Run it
    # explicitly instead: `python -m goengine.cli backfill-identity`.

    # Automatically seed Tamil Nadu if table is empty and we are not in test mode
    if "PYTEST_CURRENT_TEST" not in os.environ:
        states_count = conn.execute("SELECT COUNT(*) AS n FROM states").fetchone()["n"]
        if states_count == 0:
            _tolerate_write_blocked(lambda: _seed_tamil_nadu(conn), "seed Tamil Nadu states/districts")

        # registry.seed() is idempotent by source name, so calling it on
        # every boot (not just the first) is what lets a department added to
        # SEED_SOURCES after the database was already seeded actually reach
        # an already-running deployment -- without this, a newly-added
        # department source would silently never appear until a full reset.
        from . import registry

        _tolerate_write_blocked(lambda: registry.seed(conn), "registry.seed")

    return conn


@contextmanager
def session(settings: Settings) -> Iterator[sqlite3.Connection]:
    conn = init_db(settings)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
