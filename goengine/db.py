"""Database connection handling (PostgreSQL) and schema-version check.

Schema creation/changes live in goengine/migrations (explicit one-off
step); seed data in goengine/seed.py. The historical *_COLUMNS maps below
document how the SQLite schema grew; they are folded into
migrations/V001__baseline.sql and no longer applied at runtime."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, TypeVar

from . import migrations, pg
from .config import PACKAGE_DIR, Settings
from .pg import DatabaseError, IntegrityError, OperationalError, PgConnection as Connection  # noqa: F401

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


SchemaNotReady = migrations.SchemaNotReady


def _database_url(target) -> str | None:
    if isinstance(target, Settings):
        return target.database_url or os.environ.get("THIRDEYE_DATABASE_URL") or None
    if isinstance(target, str) and target.startswith(("postgresql://", "postgres://")):
        return target
    return os.environ.get("THIRDEYE_DATABASE_URL") or None


def connect(target) -> Connection:
    """Open a pooled PostgreSQL connection for `target` (a Settings, or a
    postgresql:// URL). The returned object keeps the sqlite3-style API the
    code base was written against (see pg.py).

    Legacy path, kept unchanged until Sitha approves the Turso cleanup: with
    no PostgreSQL URL configured and TURSO_DATABASE_URL/TURSO_AUTH_TOKEN
    set, this still returns the old Turso shim. The PostgreSQL-dialect SQL
    in this branch is not supported there; the Docker runtime never sets
    those variables."""
    url = _database_url(target)
    if url:
        return pg.connect_url(url)
    turso_url = os.environ.get("TURSO_DATABASE_URL")
    turso_token = os.environ.get("TURSO_AUTH_TOKEN")
    if turso_url and turso_token:
        from .turso_db import TursoConnection

        return TursoConnection(turso_url, turso_token)  # type: ignore[return-value]
    raise OperationalError(
        "no database configured: set THIRDEYE_DATABASE_URL to the PostgreSQL connection URL"
    )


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


def init_db(settings: Settings) -> Connection:
    """Open a connection and confirm the schema is at the version this code
    expects. Unlike the SQLite era, this performs NO schema changes and NO
    seeding: those are explicit one-off steps (`thirdeye migrate up`,
    `thirdeye seed`), never something every process start does."""
    settings.ensure_dirs()
    conn = connect(settings)
    try:
        migrations.assert_at_head(conn)
    except Exception:
        conn.close()
        raise
    return conn


@contextmanager
def session(settings: Settings) -> Iterator[Connection]:
    conn = init_db(settings)
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def transaction(conn: Connection) -> Iterator[Connection]:
    conn.execute("BEGIN")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
