"""One transaction, or a savepoint inside the caller's."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager


@contextmanager
def atomic(conn: sqlite3.Connection):
    begin, commit, undo = (("SAVEPOINT facts", "RELEASE SAVEPOINT facts", "ROLLBACK TO SAVEPOINT facts")
                           if conn.in_transaction else ("BEGIN", "COMMIT", "ROLLBACK"))
    conn.execute(begin)
    try:
        yield
    except BaseException:
        conn.execute(undo)
        raise
    conn.execute(commit)
