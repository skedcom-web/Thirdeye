"""Read-only recovery fix, added after the 2026-09-28 production outage:
Turso rejected every write with a plan/quota "writes are blocked" response,
and because init_db() ran its boot-time schema/seed writes unconditionally,
the whole application failed to boot -- not just admin features, everything,
since create_app() calls init_db() at module import time.

These tests exercise db._tolerate_write_blocked() and turso_db's detection
of the blocked condition directly, without needing a real Turso connection.
"""
from __future__ import annotations

import pytest

from goengine import db
from goengine.turso_db import WriteBlocked, _is_write_blocked


def test_is_write_blocked_recognizes_the_libsql_error_shape():
    import libsql_client

    exc = libsql_client.LibsqlError("Operation was blocked: SQL write operations are forbidden", "BLOCKED")
    assert _is_write_blocked(exc) is True


def test_is_write_blocked_recognizes_the_client_library_bug_shape():
    """The actual failure mode hit in production: libsql_client's http.py
    does response["result"] with no check for an error body, so Turso's
    blocked-write response (no "result" key) crashes as a bare
    KeyError('result') instead of a proper LibsqlError."""
    assert _is_write_blocked(KeyError("result")) is True


def test_is_write_blocked_does_not_match_unrelated_errors():
    assert _is_write_blocked(KeyError("some_other_key")) is False
    assert _is_write_blocked(ValueError("unrelated")) is False
    import libsql_client

    assert _is_write_blocked(libsql_client.LibsqlError("syntax error", "SQLITE_ERROR")) is False


def test_tolerate_write_blocked_swallows_write_blocked_and_warns(capsys):
    def blocked():
        raise WriteBlocked("BLOCKED: writes are blocked, do you need to upgrade your plan?")

    result = db._tolerate_write_blocked(blocked, "test operation")
    assert result is None
    assert "test operation" in capsys.readouterr().err


def test_tolerate_write_blocked_reraises_unrelated_errors():
    def broken():
        raise ValueError("a genuine bug, not a write block")

    with pytest.raises(ValueError):
        db._tolerate_write_blocked(broken, "test operation")


def test_tolerate_write_blocked_returns_the_function_result_on_success():
    assert db._tolerate_write_blocked(lambda: 42, "test operation") == 42


@pytest.mark.skip(reason="SQLite/Turso-era boot-time ALTER TABLE path (db._ensure_columns) was replaced by "
                         "explicit PostgreSQL migrations; this file is on the Turso cleanup list pending Sitha's approval")
def test_ensure_columns_skips_a_blocked_column_add_without_raising(conn):
    """conn (the pytest fixture) is a real local sqlite3 connection with a
    pre-existing table -- this simulates the production shape (a column that
    would need adding) failing with WriteBlocked, and confirms the whole
    call degrades gracefully instead of raising."""
    conn.execute("CREATE TABLE IF NOT EXISTS _test_ensure_columns (id INTEGER PRIMARY KEY)")

    class _BlockedOnAlter:
        def execute(self, sql, *args):
            if sql.strip().upper().startswith("ALTER TABLE"):
                raise WriteBlocked("simulated block")
            return conn.execute(sql, *args)

    db._ensure_columns(_BlockedOnAlter(), "_test_ensure_columns", {"new_col": "TEXT"})
    # No exception raised -- the missing column is simply not added yet.
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(_test_ensure_columns)").fetchall()}
    assert "new_col" not in existing
