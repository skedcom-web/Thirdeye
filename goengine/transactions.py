"""One transaction, or a savepoint inside the caller's.

Everything written inside `atomic` is kept together or discarded together. It
is the single place that decides how, so facts, revisions and overrides all
behave the same way."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager


@contextmanager
def atomic(conn: sqlite3.Connection):
    begin, commit, undo = (("SAVEPOINT te_atomic", "RELEASE SAVEPOINT te_atomic", "ROLLBACK TO SAVEPOINT te_atomic")
                           if conn.in_transaction else ("BEGIN", "COMMIT", "ROLLBACK"))
    conn.execute(begin)
    try:
        yield
    except BaseException:
        conn.execute(undo)
        raise
    conn.execute(commit)
