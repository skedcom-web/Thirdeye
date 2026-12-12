"""PostgreSQL connection layer with the call shape the code base already uses.

Third Eye's ~515 hand-written queries were written against Python's sqlite3
API: `conn.execute(sql, params)` with `?` placeholders, rows readable by
name and by index, `cursor.lastrowid`, autocommit with explicit
BEGIN/COMMIT, and IntegrityError on constraint or trigger violations. This
module provides exactly that API over psycopg 3 and a connection pool, so
the business SQL stays as written (dialect differences are fixed in the SQL
itself, not here). See Docs/ThirdEye_Stage1_PostgreSQL_Architecture_and_
Migration_Plan_rev4.md, section 3.2.

What it does
  * `?` -> `%s` outside string literals, quoted identifiers and comments;
    a literal `%` is escaped. Statements without parameters are sent as-is.
  * `lastrowid`: an INSERT into a table that has an `id` column gets
    `RETURNING id` appended, and the value is exposed as `lastrowid`.
  * Rows behave like sqlite3.Row: row["col"], row[0], keys(), dict(row).
  * Autocommit, like sqlite3 with isolation_level=None. Inside an explicit
    BEGIN ... COMMIT, every statement runs under a SAVEPOINT so a failing
    statement is undone on its own and the transaction stays usable --
    SQLite's statement-level atomicity, which PostgreSQL does not have by
    default (it would abort the whole transaction).
  * psycopg errors surface as DatabaseError / IntegrityError /
    OperationalError defined here (IntegrityError includes the immutability
    triggers, which raise SQLSTATE 23000).
  * NUMERIC results (SUM/AVG over integers) load as int when integral,
    else float -- what sqlite3 returned -- instead of Decimal.
"""

from __future__ import annotations

import re
import threading
from decimal import Decimal
from functools import lru_cache
from typing import Any, Iterable, Iterator, Sequence

import psycopg
from psycopg.adapt import Loader
from psycopg.pq import TransactionStatus
from psycopg_pool import ConnectionPool


class DatabaseError(Exception):
    """Base class, the counterpart of sqlite3.Error."""


class IntegrityError(DatabaseError):
    """Constraint or immutability-trigger violation (sqlite3.IntegrityError)."""


class OperationalError(DatabaseError):
    """Connection/runtime problem (sqlite3.OperationalError)."""


# ---------------------------------------------------------------------------
# SQL translation
# ---------------------------------------------------------------------------
@lru_cache(maxsize=8192)
def translate_placeholders(sql: str) -> str:
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "'" or c == '"':
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:  # doubled quote = escaped quote
                        j += 2
                        continue
                    break
                j += 1
            out.append(sql[i:j + 1].replace("%", "%%"))
            i = j + 1
        elif c == "-" and sql.startswith("--", i):
            j = sql.find("\n", i)
            j = n if j < 0 else j
            out.append(sql[i:j].replace("%", "%%"))
            i = j
        elif c == "?":
            out.append("%s")
            i += 1
        elif c == "%":
            out.append("%%")
            i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


_INSERT_RE = re.compile(r'^\s*INSERT\s+INTO\s+"?(\w+)"?', re.IGNORECASE)
_RETURNING_RE = re.compile(r"\bRETURNING\b", re.IGNORECASE)
_TXN_CONTROL_RE = re.compile(r"^\s*(BEGIN|COMMIT|END|ROLLBACK|SAVEPOINT|RELEASE)\b", re.IGNORECASE)


def _insert_target(sql: str) -> str | None:
    m = _INSERT_RE.match(sql)
    if not m or _RETURNING_RE.search(sql):
        return None
    return m.group(1).lower()


# ---------------------------------------------------------------------------
# Rows and cursors
# ---------------------------------------------------------------------------
class Row:
    """sqlite3.Row look-alike: index and (case-insensitive) name access."""

    __slots__ = ("_values", "_keys", "_index")

    def __init__(self, values: Sequence[Any], keys: tuple[str, ...], index: dict[str, int]) -> None:
        self._values = tuple(values)
        self._keys = keys
        self._index = index

    def __getitem__(self, key):
        if isinstance(key, (int, slice)):
            return self._values[key]
        try:
            return self._values[self._index[key]]
        except KeyError:
            lowered = key.lower() if isinstance(key, str) else key
            if lowered in self._index:
                return self._values[self._index[lowered]]
            raise IndexError(f"No item with that key: {key!r}") from None

    def keys(self) -> list[str]:
        return list(self._keys)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Row):
            return self._keys == other._keys and self._values == other._values
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self._keys, self._values))

    def __repr__(self) -> str:
        return f"Row({dict(zip(self._keys, self._values))!r})"


def _make_index(keys: tuple[str, ...]) -> dict[str, int]:
    index: dict[str, int] = {}
    for i, k in enumerate(keys):
        index.setdefault(k, i)
        index.setdefault(k.lower(), i)
    return index


class Cursor:
    def __init__(self, cur: psycopg.Cursor | None, lastrowid: int | None = None) -> None:
        self._cur = cur
        self.lastrowid = lastrowid
        self.rowcount = cur.rowcount if cur is not None else -1
        if cur is not None and cur.description:
            self._keys = tuple(d.name for d in cur.description)
            self.description = tuple((k, None, None, None, None, None, None) for k in self._keys)
        else:
            self._keys = ()
            self.description = None
        self._index = _make_index(self._keys)

    def _wrap(self, values) -> Row | None:
        return None if values is None else Row(values, self._keys, self._index)

    def fetchone(self) -> Row | None:
        if self._cur is None or self.description is None:
            return None
        return self._wrap(self._cur.fetchone())

    def fetchall(self) -> list[Row]:
        if self._cur is None or self.description is None:
            return []
        return [Row(v, self._keys, self._index) for v in self._cur.fetchall()]

    def fetchmany(self, size: int = 1) -> list[Row]:
        if self._cur is None or self.description is None:
            return []
        return [Row(v, self._keys, self._index) for v in self._cur.fetchmany(size)]

    def __iter__(self) -> Iterator[Row]:
        return iter(self.fetchall())

    def close(self) -> None:
        if self._cur is not None:
            self._cur.close()


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------
class _NumericLoader(Loader):
    def load(self, data):
        value = Decimal(bytes(data).decode())
        if value == value.to_integral_value() and value.as_tuple().exponent >= 0:
            return int(value)
        return float(value)


def _configure(conn: psycopg.Connection) -> None:
    conn.adapters.register_loader("numeric", _NumericLoader)


def _map_error(exc: psycopg.Error) -> DatabaseError:
    message = exc.diag.message_primary if getattr(exc, "diag", None) and exc.diag.message_primary else str(exc)
    if isinstance(exc, psycopg.IntegrityError):
        return IntegrityError(message)
    if isinstance(exc, psycopg.OperationalError):
        return OperationalError(message)
    return DatabaseError(message)


class PgConnection:
    """The object goengine code receives from db.connect()."""

    def __init__(self, raw: psycopg.Connection, pool: ConnectionPool | None, id_tables: frozenset[str]) -> None:
        self.raw = raw
        self._pool = pool
        self._id_tables = id_tables
        self._closed = False
        self._trace = None

    def set_trace_callback(self, callback) -> None:
        """sqlite3-compatible: called with each statement the application
        executes (not the adapter's internal SAVEPOINT bookkeeping)."""
        self._trace = callback

    # -- execution ----------------------------------------------------------
    def _in_txn(self) -> bool:
        return self.raw.info.transaction_status == TransactionStatus.INTRANS

    def _run(self, sql: str, params, many: bool = False) -> Cursor:
        if self._closed:
            raise OperationalError("Cannot operate on a closed database.")
        has_params = params is not None and (many or len(params) > 0)
        target = None if many else _insert_target(sql)
        add_returning = target is not None and target in self._id_tables
        text = sql.rstrip().rstrip(";") + " RETURNING id" if add_returning else sql
        if has_params:
            text = translate_placeholders(text)
        use_savepoint = self._in_txn() and not _TXN_CONTROL_RE.match(sql)
        if self._trace is not None:
            self._trace(sql)
        cur = self.raw.cursor()
        try:
            if use_savepoint:
                cur.execute("SAVEPOINT te_stmt")
            try:
                if many:
                    cur.executemany(text, params)
                elif has_params:
                    cur.execute(text, params)
                else:
                    cur.execute(text)
            except psycopg.Error:
                if use_savepoint:
                    with self.raw.cursor() as rb:
                        rb.execute("ROLLBACK TO SAVEPOINT te_stmt")
                raise
            lastrowid = None
            if add_returning and cur.description:
                row = cur.fetchone()
                lastrowid = row[0] if row else None
                wrapped = Cursor(cur, lastrowid)
                wrapped.description = None  # the caller asked for an INSERT, not rows
                if use_savepoint:
                    with self.raw.cursor() as rl:
                        rl.execute("RELEASE SAVEPOINT te_stmt")
                return wrapped
            wrapped = Cursor(cur, lastrowid)
            if use_savepoint:
                with self.raw.cursor() as rl:
                    rl.execute("RELEASE SAVEPOINT te_stmt")
            return wrapped
        except psycopg.Error as exc:
            raise _map_error(exc) from exc

    def execute(self, sql: str, params: Sequence[Any] | None = None) -> Cursor:
        return self._run(sql, tuple(params) if params is not None else None)

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> Cursor:
        return self._run(sql, [tuple(p) for p in seq], many=True)

    def executescript(self, script: str) -> None:
        try:
            with self.raw.cursor() as cur:
                cur.execute(script)
        except psycopg.Error as exc:
            raise _map_error(exc) from exc

    # -- transactions -------------------------------------------------------
    def commit(self) -> None:
        if self._in_txn():
            self.execute("COMMIT")

    def rollback(self) -> None:
        if self._in_txn():
            self.execute("ROLLBACK")

    @property
    def in_transaction(self) -> bool:
        return self._in_txn()

    # -- lifecycle ----------------------------------------------------------
    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._in_txn():
                self.raw.execute("ROLLBACK")
        except psycopg.Error:
            pass
        if self._pool is not None:
            self._pool.putconn(self.raw)
        else:
            self.raw.close()

    def __enter__(self) -> "PgConnection":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        # sqlite3's connection context manager commits/rolls back; it does
        # not close. Same here.
        if exc_type is None:
            self.commit()
        else:
            self.rollback()

    def __del__(self) -> None:  # pragma: no cover - safety net for leaked connections
        try:
            if not self._closed and self._pool is not None:
                self.close()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Pools (one per database URL per process)
# ---------------------------------------------------------------------------
_pools: dict[str, ConnectionPool] = {}
_id_tables: dict[str, frozenset[str]] = {}
_lock = threading.Lock()

POOL_MIN = 1
POOL_MAX = 10


def _pool_for(url: str) -> ConnectionPool:
    with _lock:
        pool = _pools.get(url)
        if pool is None:
            pool = ConnectionPool(
                url, min_size=POOL_MIN, max_size=POOL_MAX, open=True,
                kwargs={"autocommit": True, "connect_timeout": 10}, configure=_configure,
                name="thirdeye", timeout=15,
            )
            _pools[url] = pool
        return pool


def _load_id_tables(raw: psycopg.Connection) -> frozenset[str]:
    rows = raw.execute(
        "SELECT table_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND column_name = 'id'"
    ).fetchall()
    return frozenset(r[0] for r in rows)


def connect_url(url: str, *, pooled: bool = True) -> PgConnection:
    try:
        if pooled:
            pool = _pool_for(url)
            raw = pool.getconn()
        else:
            pool = None
            raw = psycopg.connect(url, autocommit=True, connect_timeout=5)
            _configure(raw)
    except psycopg.Error as exc:
        raise _map_error(exc) from exc
    tables = _id_tables.get(url)
    if tables is None:
        tables = _load_id_tables(raw)
        if tables:  # only cache once the schema exists
            _id_tables[url] = tables
    return PgConnection(raw, pool, tables)


def close_pool(url: str) -> None:
    with _lock:
        pool = _pools.pop(url, None)
        _id_tables.pop(url, None)
    if pool is not None:
        pool.close(timeout=1)


def close_all_pools() -> None:
    for url in list(_pools):
        close_pool(url)
