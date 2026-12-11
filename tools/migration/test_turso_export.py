"""Rehearsal tests for turso_export.py against a local SQLite source.

Uses a disposable Turso-shaped source (fixture_builder.py: the exact
Turso-era schema, rows in every table, real PDF bytes) and checks that the
export is faithful, verifiable, read-only, and that tampering is detected.

Run from the repository root:
    python -m pytest -q -p no:cacheprovider tools/migration/test_turso_export.py
"""

from __future__ import annotations

import base64
import json
import sqlite3
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import turso_export as te  # noqa: E402


@pytest.fixture(scope="module")
def source_db(tmp_path_factory) -> Path:
    """A disposable Turso-shaped SQLite database: the exact Turso-era schema
    with rows in every table and real PDF bytes (fixture_builder.py)."""
    import fixture_builder

    path = tmp_path_factory.mktemp("source") / "turso_shaped.db"
    fixture_builder.build(path)
    return path


def _export(source_db: Path, tmp_path: Path) -> tuple[Path, Path, dict]:
    out, man = tmp_path / "export.db", tmp_path / "export_manifest.json"
    source = te.SqliteSource(source_db)
    try:
        manifest = te.export(source, out, man)
    finally:
        source.close()
    return out, man, manifest


def test_export_is_faithful_and_verified(source_db, tmp_path):
    out, man, manifest = _export(source_db, tmp_path)
    assert manifest["status"] == "PASS", manifest["verification_of_export_file"]
    docs = manifest["verification_of_export_file"]["documents"]
    assert docs["documents"] > 0 and docs["ok"] == docs["documents"] and not docs["failures"]
    # Independent check: every table's rows identical to the source, rowids included.
    s, t = sqlite3.connect(source_db), sqlite3.connect(out)
    for name in manifest["tables"]:
        assert s.execute(f'SELECT rowid, * FROM "{name}" ORDER BY rowid').fetchall() == \
               t.execute(f'SELECT rowid, * FROM "{name}" ORDER BY rowid').fetchall(), name
    # Triggers, indexes and AUTOINCREMENT high-water marks carried over.
    q = "SELECT type, name, sql FROM sqlite_master WHERE type IN ('index','trigger','view') ORDER BY name"
    assert s.execute(q).fetchall() == t.execute(q).fetchall()
    assert dict(s.execute("SELECT name, seq FROM sqlite_sequence").fetchall()) == \
           dict(t.execute("SELECT name, seq FROM sqlite_sequence").fetchall())
    s.close(); t.close()


def test_manifest_contains_no_row_values_or_pdf_bytes(source_db, tmp_path):
    _, man, _ = _export(source_db, tmp_path)
    text = man.read_text(encoding="utf-8")
    conn = sqlite3.connect(source_db)
    for (username,) in conn.execute("SELECT username FROM users"):
        assert username not in text
    (blob,) = conn.execute("SELECT data FROM document_blobs LIMIT 1").fetchone()
    assert base64.b64encode(blob[:32]).decode() not in text and blob[:32].hex() not in text
    conn.close()


def test_refuses_to_overwrite(source_db, tmp_path):
    _export(source_db, tmp_path)
    with pytest.raises(te.MigrationError):
        _export(source_db, tmp_path)


def test_export_is_deterministic(source_db, tmp_path):
    _, _, m1 = _export(source_db, tmp_path / "a")
    _, _, m2 = _export(source_db, tmp_path / "b")
    assert m1["tables"] == m2["tables"] and m1["schema_sha256"] == m2["schema_sha256"]


def test_tampered_blob_is_detected(source_db, tmp_path):
    out, _, manifest = _export(source_db, tmp_path)
    conn = sqlite3.connect(out)
    doc_id = conn.execute("SELECT document_id FROM document_blobs ORDER BY document_id LIMIT 1").fetchone()[0]
    conn.execute("UPDATE document_blobs SET data = CAST(data || x'00' AS BLOB) WHERE document_id = ?", (doc_id,))
    conn.commit(); conn.close()
    report = te.verify(out, manifest)
    assert not report["ok"]
    assert report["tables"]["document_blobs"]["status"] == "DIFFERENT"
    assert any(f["document_id"] == doc_id for f in report["documents"]["failures"])


def test_install_clears_sessions_and_verify_accepts_that(source_db, tmp_path):
    out, man, manifest = _export(source_db, tmp_path)
    result = te.install(out, manifest, tmp_path / "server", clear_sessions=True)
    installed = Path(result["installed"])
    report = te.verify(installed, manifest, expect_cleared=list(te.SESSION_TABLES))
    assert report["ok"], {k: v for k, v in report["tables"].items() if v["status"] not in ("MATCH", "CLEARED_AS_EXPECTED")}
    with pytest.raises(te.MigrationError):
        te.install(out, manifest, tmp_path / "server", clear_sessions=True)


def test_source_access_is_select_only():
    for bad in ("DELETE FROM documents", "UPDATE x SET y=1", "PRAGMA writable_schema=1",
                "SELECT 1; DELETE FROM documents", "  insert into t values (1)"):
        with pytest.raises(te.MigrationError):
            te._assert_select(bad)
    te._assert_select("SELECT 1")


def _jwt(claims: dict) -> str:
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc({'alg': 'EdDSA'})}.{enc(claims)}.c2ln"


def test_turso_token_must_be_read_only():
    for claims in ({"a": "rw"}, {}, {"a": "full-access"}):
        with pytest.raises(te.MigrationError):
            te.TursoSource("libsql://example.turso.io", _jwt(claims))
    with pytest.raises(te.MigrationError):
        te.TursoSource("libsql://example.turso.io", "not-a-jwt")
