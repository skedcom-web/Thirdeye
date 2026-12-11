"""Explicit, versioned PostgreSQL schema migrations.

Files named `V<NNN>__<description>.sql` in this package are applied in
order by a one-off step -- never by application startup:

    python -m goengine.migrations status|up|verify
    (or `thirdeye migrate ...`, or the compose `migrate` service)

Each migration runs in its own transaction under a PostgreSQL advisory lock,
and is recorded in `schema_migrations` with the SHA-256 of its file. A file
that changes after it was applied is refused (checksum drift), so the
history can only move forward through new files. There is no automatic
"down": recovery follows the manual's controlled procedure (MilesWeb
manual section 8.5).

The connection URL comes from THIRDEYE_MIGRATION_DATABASE_URL (the schema
owner role), falling back to THIRDEYE_DATABASE_URL.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parent
_FILE_RE = re.compile(r"^V(\d{3,})__([a-z0-9_]+)\.sql$")
_LOCK_KEY = 7_428_115_001  # arbitrary constant, unique to Third Eye migrations


class SchemaNotReady(RuntimeError):
    """The database is not at the schema version this code expects. The
    application never migrates on its own: run `thirdeye migrate up` (or the
    compose `migrate` service) as an explicit step."""


class MigrationError(RuntimeError):
    pass


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    path: Path
    checksum: str

    @property
    def sql(self) -> str:
        return self.path.read_text(encoding="utf-8")


def discover() -> list[Migration]:
    found: list[Migration] = []
    for p in sorted(MIGRATIONS_DIR.glob("V*.sql")):
        m = _FILE_RE.match(p.name)
        if not m:
            raise MigrationError(f"badly named migration file: {p.name}")
        found.append(Migration(int(m.group(1)), m.group(2), p, hashlib.sha256(p.read_bytes()).hexdigest()))
    versions = [m.version for m in found]
    if len(set(versions)) != len(versions):
        raise MigrationError("duplicate migration version numbers")
    return found


def head() -> int:
    found = discover()
    return found[-1].version if found else 0


def _raw(conn):
    """The underlying psycopg connection (pg.PgConnection.raw) or the
    connection itself if a raw psycopg connection was passed."""
    return getattr(conn, "raw", conn)


def applied(conn) -> dict[int, tuple[str, str, str]]:
    raw = _raw(conn)
    exists = raw.execute("SELECT to_regclass('schema_migrations') IS NOT NULL").fetchone()[0]
    if not exists:
        return {}
    rows = raw.execute("SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version").fetchall()
    return {r[0]: (r[1], r[2], str(r[3])) for r in rows}


def assert_at_head(conn) -> None:
    """Startup check: refuses to run against an un-migrated or drifted DB."""
    want = {m.version: m for m in discover()}
    have = applied(conn)
    if not have:
        raise SchemaNotReady("database schema has not been created: run `thirdeye migrate up`")
    missing = sorted(set(want) - set(have))
    if missing:
        raise SchemaNotReady(f"database schema is behind: pending migrations {missing}; run `thirdeye migrate up`")
    newer = sorted(set(have) - set(want))
    if newer:
        raise SchemaNotReady(f"database schema is newer than this code (applied {newer}); deploy the matching release")
    drift = [v for v, m in want.items() if have[v][1] != m.checksum]
    if drift:
        raise SchemaNotReady(f"migration files changed after being applied: {drift}")


def up(conn, *, log=print) -> list[int]:
    raw = _raw(conn)
    if raw.info.transaction_status != 0:  # IDLE
        raise MigrationError("migrations must start outside a transaction")
    done: list[int] = []
    raw.execute("SELECT pg_advisory_lock(%s)", (_LOCK_KEY,))
    try:
        raw.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version BIGINT PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL,"
            " applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
        have = applied(raw)
        for m in discover():
            if m.version in have:
                if have[m.version][1] != m.checksum:
                    raise MigrationError(
                        f"V{m.version:03d} {m.name}: file changed after it was applied (checksum drift); refusing"
                    )
                continue
            log(f"applying V{m.version:03d}__{m.name} ...")
            with raw.transaction():
                raw.execute(m.sql)
                raw.execute(
                    "INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                    (m.version, m.name, m.checksum),
                )
            done.append(m.version)
        return done
    finally:
        raw.execute("SELECT pg_advisory_unlock(%s)", (_LOCK_KEY,))


def status_lines(conn) -> list[str]:
    have = applied(conn)
    lines = []
    for m in discover():
        if m.version in have:
            ok = "ok" if have[m.version][1] == m.checksum else "CHECKSUM DRIFT"
            lines.append(f"V{m.version:03d}__{m.name}: applied {have[m.version][2]} ({ok})")
        else:
            lines.append(f"V{m.version:03d}__{m.name}: PENDING")
    return lines


def migration_url() -> str:
    url = os.environ.get("THIRDEYE_MIGRATION_DATABASE_URL") or os.environ.get("THIRDEYE_DATABASE_URL")
    if not url:
        raise MigrationError("set THIRDEYE_MIGRATION_DATABASE_URL (schema owner) or THIRDEYE_DATABASE_URL")
    return url


def main(argv: list[str] | None = None) -> int:
    import psycopg

    args = argv if argv is not None else sys.argv[1:]
    cmd = args[0] if args else "status"
    if cmd not in ("status", "up", "verify"):
        print("usage: python -m goengine.migrations status|up|verify", file=sys.stderr)
        return 2
    try:
        with psycopg.connect(migration_url(), autocommit=True) as raw:
            if cmd == "up":
                done = up(raw)
                print(f"applied {len(done)} migration(s); schema at V{head():03d}")
            elif cmd == "verify":
                assert_at_head(raw)
                print(f"schema at head V{head():03d}; checksums match")
            for line in status_lines(raw):
                print(line)
    except (MigrationError, SchemaNotReady) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0
