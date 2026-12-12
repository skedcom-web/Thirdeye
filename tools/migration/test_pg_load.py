"""Rehearsal tests for pg_load.py: Turso-shaped fixture -> staging -> PostgreSQL.

Disposable everything: the source is fixture_builder's synthetic Turso-shaped
database, and each test gets a brand-new PostgreSQL database on the
disposable test server (THIRDEYE_TEST_ADMIN_DATABASE_URL; compose test-db),
migrated to head with the real migrations and NOT seeded.

    python -m pytest -q -p no:cacheprovider tools/migration/test_pg_load.py
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import fixture_builder  # noqa: E402
import pg_load  # noqa: E402
import turso_export as te  # noqa: E402
from goengine import migrations  # noqa: E402

ADMIN = os.environ.get("THIRDEYE_TEST_ADMIN_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN, reason="needs THIRDEYE_TEST_ADMIN_DATABASE_URL (disposable PostgreSQL)")


@pytest.fixture(scope="module")
def staging(tmp_path_factory):
    base = tmp_path_factory.mktemp("staging")
    src = base / "turso_shaped.db"
    fixture_builder.build(src)
    source = te.SqliteSource(src)
    try:
        manifest = te.export(source, base / "export.db", base / "export_manifest.json")
    finally:
        source.close()
    assert manifest["status"] == "PASS"
    return base / "export.db", base / "export_manifest.json"


@pytest.fixture
def pgdb(monkeypatch):
    name = f"te_load_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}" LC_COLLATE \'C\' LC_CTYPE \'C\' TEMPLATE template0')
    url = make_conninfo(ADMIN, dbname=name)
    with psycopg.connect(url, autocommit=True) as raw:
        migrations.up(raw, log=lambda *_: None)
    monkeypatch.setenv("THIRDEYE_MIGRATION_DATABASE_URL", url)
    yield url
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _run(*args) -> int:
    return pg_load.main(list(args))


def _latest_report(d: Path) -> dict:
    return json.loads(sorted(d.glob("reconciliation_report_*.json"))[-1].read_text(encoding="utf-8"))


def test_load_reconciles_every_table_and_every_pdf(staging, pgdb, tmp_path):
    db, man = staging
    assert _run("load", "--staging", str(db), "--manifest", str(man), "--report-dir", str(tmp_path)) == 0
    report = _latest_report(tmp_path)
    assert report["verdict"] == "COMPLETE / DATA-EQUIVALENT"
    rec = report["reconciliation"]
    assert all(t["status"] == "MATCH" for t in rec["tables"].values()), rec["tables"]
    assert len(rec["tables"]) == 44
    d = rec["documents"]
    assert d["source_documents"] == d["destination_documents"] == d["verified"] == 3 and not d["failures"]
    assert rec["foreign_keys_enforced"] >= 50
    with psycopg.connect(pgdb) as c:
        # Identity continues after Turso's AUTOINCREMENT high-water mark.
        seq = sqlite3.connect(db).execute("SELECT seq FROM sqlite_sequence WHERE name='documents'").fetchone()[0]
        nxt = c.execute("SELECT nextval(pg_get_serial_sequence('documents','id'))").fetchone()[0]
        assert nxt == seq + 1
        # Tamil text and special characters survived byte-for-byte.
        subj = c.execute("SELECT name FROM sources ORDER BY id LIMIT 1").fetchone()[0]
        assert "தமிழ்" in subj and "%" in subj and "?" in subj


def test_immutability_triggers_hold_after_load(staging, pgdb, tmp_path):
    db, man = staging
    assert _run("load", "--staging", str(db), "--manifest", str(man), "--report-dir", str(tmp_path)) == 0
    with psycopg.connect(pgdb, autocommit=True) as c:
        for sql in ("UPDATE audit_log SET actor='x'", "DELETE FROM audit_log",
                    "UPDATE documents SET sha256='x'", "DELETE FROM documents"):
            with pytest.raises(psycopg.errors.IntegrityConstraintViolation):
                c.execute(sql)


def test_refuses_non_empty_destination(staging, pgdb, tmp_path):
    db, man = staging
    with psycopg.connect(pgdb, autocommit=True) as c:
        c.execute("INSERT INTO system_settings (key, value) VALUES ('x', 'y')")
    assert _run("load", "--staging", str(db), "--manifest", str(man), "--report-dir", str(tmp_path)) == 1
    assert _latest_report(tmp_path)["verdict"].startswith("REFUSED: destination is not empty")


def test_rerun_into_a_fresh_database_is_deterministic(staging, pgdb, tmp_path, monkeypatch):
    db, man = staging
    assert _run("load", "--staging", str(db), "--manifest", str(man), "--report-dir", str(tmp_path / "a")) == 0
    first = _latest_report(tmp_path / "a")["reconciliation"]["tables"]
    name = f"te_load_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}" LC_COLLATE \'C\' LC_CTYPE \'C\' TEMPLATE template0')
    url = make_conninfo(ADMIN, dbname=name)
    try:
        with psycopg.connect(url, autocommit=True) as raw:
            migrations.up(raw, log=lambda *_: None)
        monkeypatch.setenv("THIRDEYE_MIGRATION_DATABASE_URL", url)
        assert _run("load", "--staging", str(db), "--manifest", str(man), "--report-dir", str(tmp_path / "b")) == 0
        second = _latest_report(tmp_path / "b")["reconciliation"]["tables"]
        assert {t: v["destination"]["rows_sha256"] for t, v in first.items()} == \
               {t: v["destination"]["rows_sha256"] for t, v in second.items()}
    finally:
        with psycopg.connect(ADMIN, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_tampered_pdf_in_postgres_is_detected_by_verify(staging, pgdb, tmp_path):
    db, man = staging
    assert _run("load", "--staging", str(db), "--manifest", str(man), "--report-dir", str(tmp_path / "a")) == 0
    with psycopg.connect(pgdb, autocommit=True) as c:
        c.execute("UPDATE document_blobs SET data = data || '\\x00'::bytea WHERE document_id = 2")
    assert _run("verify", "--staging", str(db), "--manifest", str(man), "--report-dir", str(tmp_path / "b"),
                "--expect-cleared", "") == 2
    rep = _latest_report(tmp_path / "b")
    assert rep["verdict"] == "FAILED"
    assert any(f["document_id"] == 2 for f in rep["reconciliation"]["documents"]["failures"])
    assert rep["reconciliation"]["tables"]["document_blobs"]["status"] == "DIFFERENT"


def test_type_mismatch_blocks_the_load_and_nothing_is_written(tmp_path, pgdb):
    src = tmp_path / "turso_shaped.db"
    fixture_builder.build(src)
    c = sqlite3.connect(src)
    c.execute("PRAGMA foreign_keys = OFF")
    c.execute("UPDATE go_records SET current_version = 'two' WHERE id = 1")  # text in an INTEGER column
    c.commit(); c.close()
    source = te.SqliteSource(src)
    try:
        te.export(source, tmp_path / "export.db", tmp_path / "m.json")
    finally:
        source.close()
    assert _run("load", "--staging", str(tmp_path / "export.db"), "--manifest", str(tmp_path / "m.json"),
                "--report-dir", str(tmp_path / "r")) == 3
    rep = _latest_report(tmp_path / "r")
    assert rep["verdict"].startswith("BLOCKED")
    assert any(b.get("column") == "current_version" for b in rep["prescan"]["blockers"])
    with psycopg.connect(pgdb) as pc:
        assert pc.execute("SELECT COUNT(*) FROM go_records").fetchone()[0] == 0


def test_clear_sessions_is_the_only_difference(staging, pgdb, tmp_path):
    db, man = staging
    assert _run("load", "--staging", str(db), "--manifest", str(man), "--report-dir", str(tmp_path),
                "--clear-sessions") == 0
    rep = _latest_report(tmp_path)
    statuses = {t: v["status"] for t, v in rep["reconciliation"]["tables"].items()}
    assert statuses["sessions"] == statuses["citizen_sessions"] == "CLEARED_AS_EXPECTED"
    assert all(s == "MATCH" for t, s in statuses.items() if t not in ("sessions", "citizen_sessions"))
