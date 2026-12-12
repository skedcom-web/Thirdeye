"""Third Eye -- read-only Turso -> SQLite export, manifest and verification.

Stage 1 migration tool (see Docs/ThirdEye_Stage1_Migration_Plan_rev3.md).
Runs in its own throwaway container (tools/migration/Dockerfile); it is not
part of the application image and never uses the application's own
connection code (goengine.db.connect/init_db write to whatever they connect
to on startup).

Safety properties
  * Source access is SELECT-only: every statement sent to the source passes
    through _select(), which refuses anything that is not a single SELECT.
  * A Turso token is refused unless its own claim says read-only ("a":"ro").
  * Credentials come only from TURSO_RO_DATABASE_URL / TURSO_RO_AUTH_TOKEN,
    names the application never reads. The token is never printed or
    written anywhere; reports show the URL host only.
  * Output files are never overwritten.

Commands
  export   Turso (or --source-sqlite FILE for rehearsal/tests) -> new SQLite
           file + manifest JSON, then verify the written file against it.
  verify   Recompute a manifest from a SQLite file and compare it with an
           export manifest (used again after the app has started on the
           working copy).
  install  Copy a verified export to the app's data folder as thirdeye.db
           (refuses to overwrite) and optionally clear login sessions.

The manifest holds counts, ID ranges, hashes and per-document SHA-256 results
only: no PDF bytes, no row values, no passwords, no tokens.
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Iterable, Sequence
from urllib.parse import urlparse

TOOL_VERSION = "1.1.0"
ROW_PAGE = 500
BLOB_PAGE = 5            # max rows per blob request
BLOB_BATCH_BYTES = 32 * 1024 * 1024  # and at most ~32 MB of blob bytes per request
RETRIES = 8
DEFAULT_MIN_FREE_GB = 25.0
ROWID_ALIAS = "__te_rowid__"
SESSION_TABLES = ("sessions", "citizen_sessions")


class MigrationError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Sources (read-only)
# ---------------------------------------------------------------------------
_SELECT_RE = re.compile(r"^\s*SELECT\b", re.IGNORECASE)


def _assert_select(sql: str) -> None:
    if not _SELECT_RE.match(sql) or ";" in sql.strip().rstrip(";"):
        raise MigrationError(f"refusing non-SELECT statement against the source: {sql[:60]!r}")


class SqliteSource:
    """A local SQLite file opened read-only (rehearsals and tests)."""

    def __init__(self, path: Path) -> None:
        if not path.exists():
            raise MigrationError(f"source file not found: {path}")
        self._conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        self.label = f"sqlite:{path.name}"

    def select(self, sql: str, params: Sequence[Any] = ()) -> tuple[list[str], list[tuple]]:
        _assert_select(sql)
        cur = self._conn.execute(sql, tuple(params))
        cols = [d[0] for d in cur.description or []]
        return cols, [tuple(r) for r in cur.fetchall()]

    def close(self) -> None:
        self._conn.close()


def _jwt_claims(token: str) -> dict:
    parts = token.split(".")
    if len(parts) != 3:
        raise MigrationError("TURSO_RO_AUTH_TOKEN is not a JWT; cannot confirm it is read-only")
    payload = parts[1] + "=" * (-len(parts[1]) % 4)
    try:
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception as exc:  # noqa: BLE001
        raise MigrationError("could not decode the token's claims; cannot confirm it is read-only") from exc


class TursoSource:
    """Production Turso, over HTTPS, with a token whose claim is read-only."""

    def __init__(self, url: str, token: str, *, allow_read_write: bool = False) -> None:
        claims = _jwt_claims(token)
        if claims.get("a") != "ro":
            if not allow_read_write:
                raise MigrationError(
                    "refusing to run: the Turso token is not marked read-only "
                    f"(claim a={claims.get('a')!r}). Create a Read-Only token."
                )
            # Explicit owner decision (Sitha, 11 Dec 2026 18:07 IST): use the
            # read-write token. Every statement still passes _assert_select,
            # so this tool cannot write whatever the token allows.
            print(f"WARNING: token claim a={claims.get('a')!r} (not read-only); proceeding because "
                  "--allow-read-write-token was given. All statements remain SELECT-only by code guard.",
                  flush=True)
        import libsql_client  # only present in the migrator image

        http_url = url.replace("libsql://", "https://", 1) if url.startswith("libsql://") else url
        self.host = urlparse(http_url).hostname or "?"
        self.label = f"turso:{self.host}"
        self._libsql = libsql_client
        self._url, self._token = http_url, token
        self._client = libsql_client.create_client_sync(http_url, auth_token=token)
        self.requests = 0

    def select(self, sql: str, params: Sequence[Any] = ()) -> tuple[list[str], list[tuple]]:
        """One read request, retried with exponential backoff on transient
        network failures (a dropped HTTPS connection reconnects and repeats
        the same SELECT). SQL errors are not retried. Never logs the token."""
        _assert_select(sql)
        delay = 2.0
        for attempt in range(1, RETRIES + 1):
            try:
                rs = self._client.execute(sql, list(params))
                self.requests += 1
                return list(rs.columns), [tuple(r) for r in rs.rows]
            except self._libsql.LibsqlError:
                raise
            except Exception as exc:  # noqa: BLE001 - network/transport failure
                if attempt == RETRIES:
                    raise MigrationError(f"source unreachable after {RETRIES} attempts: {type(exc).__name__}") from exc
                print(f"  transient source error ({type(exc).__name__}); retry {attempt}/{RETRIES - 1} in {delay:.0f}s",
                      flush=True)
                time.sleep(delay)
                delay = min(delay * 2, 60.0)
                try:
                    self._client.close()
                except Exception:  # noqa: BLE001
                    pass
                self._client = self._libsql.create_client_sync(self._url, auth_token=self._token)
        raise AssertionError("unreachable")

    def close(self) -> None:
        self._client.close()


# ---------------------------------------------------------------------------
# Canonical hashing (identical for source rows and for rows read back)
# ---------------------------------------------------------------------------
def _canon(value: Any) -> list:
    if value is None:
        return ["n"]
    if isinstance(value, bool):
        return ["i", int(value)]
    if isinstance(value, int):
        return ["i", value]
    if isinstance(value, float):
        return ["f", repr(value)]
    if isinstance(value, (bytes, bytearray, memoryview)):
        b = bytes(value)
        return ["b", len(b), hashlib.sha256(b).hexdigest()]
    return ["t", str(value)]


_MOD = 1 << 256


class TableHasher:
    """Table fingerprint = sum of SHA-256(row line) mod 2^256, plus count and
    rowid range. Each row line includes its rowid, so a missing, extra,
    duplicated or altered row changes the result; the sum makes the state a
    few numbers that can be checkpointed, so a resumed export produces the
    same fingerprint as an uninterrupted one."""

    def __init__(self, state: dict | None = None) -> None:
        state = state or {}
        self._sum = int(state.get("sum", "0"), 16)
        self.count = int(state.get("count", 0))
        self.min_rowid = state.get("min_rowid")
        self.max_rowid = state.get("max_rowid")

    def add(self, rowid: int | None, values: Iterable[Any]) -> None:
        line = json.dumps([_canon(rowid)] + [_canon(v) for v in values], separators=(",", ":"), ensure_ascii=False)
        digest = hashlib.sha256(line.encode("utf-8", "surrogatepass")).digest()
        self._sum = (self._sum + int.from_bytes(digest, "big")) % _MOD
        self.count += 1
        if rowid is not None:
            self.min_rowid = rowid if self.min_rowid is None else min(self.min_rowid, rowid)
            self.max_rowid = rowid if self.max_rowid is None else max(self.max_rowid, rowid)

    def state(self) -> dict:
        return {"sum": f"{self._sum:064x}", "count": self.count,
                "min_rowid": self.min_rowid, "max_rowid": self.max_rowid}

    def result(self, columns: list[str]) -> dict:
        return {
            "columns": columns,
            "row_count": self.count,
            "min_rowid": self.min_rowid,
            "max_rowid": self.max_rowid,
            "rows_sha256": f"{self._sum:064x}",
        }


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _is_without_rowid(create_sql: str) -> bool:
    return bool(re.search(r"\bWITHOUT\s+ROWID\b", create_sql or "", re.IGNORECASE))


def _blob_columns(create_sql: str) -> list[str]:
    return re.findall(r"^\s*(\w+)\s+BLOB\b", create_sql or "", re.IGNORECASE | re.MULTILINE)


def _iter_batches(select, table: str, create_sql: str, columns: list[str] | None = None, after: int | None = None):
    """Yields (column_names, [(rowid, values), ...]) batches in rowid order,
    keyset-paged (`rowid > last`), starting after rowid `after` (resume).
    Tables with BLOB columns are fetched in batches bounded by row count AND
    by total blob bytes (sizes are read first with length(), which does not
    load the blob content), so memory stays bounded however large a PDF is."""
    col_sql = ", ".join(_q(c) for c in columns) if columns else "*"
    if _is_without_rowid(create_sql):
        cols, rows = select(f"SELECT {col_sql} FROM {_q(table)} ORDER BY 1")
        if rows:
            yield cols, [(None, r) for r in rows]
        return
    blobs = _blob_columns(create_sql)
    last = after
    while True:
        where = "" if last is None else f" WHERE rowid > {int(last)}"
        if blobs:
            size_expr = " + ".join(f"COALESCE(length({_q(b)}), 0)" for b in blobs)
            _, sizes = select(f"SELECT rowid, {size_expr} FROM {_q(table)}{where} ORDER BY rowid LIMIT {BLOB_PAGE}")
            if not sizes:
                return
            take, total = 0, 0
            for _, size in sizes:
                if take and total + int(size or 0) > BLOB_BATCH_BYTES:
                    break
                take += 1
                total += int(size or 0)
            hi = sizes[take - 1][0]
            cols, rows = select(
                f"SELECT rowid AS {ROWID_ALIAS}, {col_sql} FROM {_q(table)}"
                f"{where}{' AND' if where else ' WHERE'} rowid <= {int(hi)} ORDER BY rowid"
            )
            more = len(sizes) == BLOB_PAGE or take < len(sizes)
        else:
            cols, rows = select(
                f"SELECT rowid AS {ROWID_ALIAS}, {col_sql} FROM {_q(table)}{where} ORDER BY rowid LIMIT {ROW_PAGE}"
            )
            more = len(rows) == ROW_PAGE
        if not rows:
            return
        yield cols[1:], [(r[0], r[1:]) for r in rows]
        last = rows[-1][0]
        if not more:
            return


def _iter_rows(select, table: str, create_sql: str, columns: list[str] | None = None):
    """Yields (column_names, rowid, values) in rowid order (see _iter_batches)."""
    for cols, batch in _iter_batches(select, table, create_sql, columns):
        for rowid, values in batch:
            yield cols, rowid, values


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------
def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _schema(select) -> list[dict]:
    cols, rows = select("SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY rowid")
    return [dict(zip(cols, r)) for r in rows]


def _user_tables(schema: list[dict]) -> list[dict]:
    return [o for o in schema if o["type"] == "table" and not o["name"].startswith("sqlite_") and o["sql"]]


def _free_gb(path: Path) -> float:
    return shutil.disk_usage(path).free / 1024 ** 3


def _write_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def export(source, out_db: Path, manifest_path: Path, *, resume: bool = False,
           min_free_gb: float = DEFAULT_MIN_FREE_GB, log=print) -> dict:
    """Exact SQLite copy of the source plus manifest.

    Resumable: after every committed batch, `<out>.state.json` records per
    table the last copied rowid and the running fingerprint. With
    resume=True an interrupted run continues from there (the staging file
    must still match the checkpoint) instead of re-reading the source from
    the start, which matters for a multi-GB Turso database and its
    rows-read quota."""
    state_path = out_db.with_name(out_db.name + ".state.json")
    if manifest_path.exists():
        raise MigrationError("manifest already exists; refusing to overwrite")
    if resume:
        if not (out_db.exists() and state_path.exists()):
            raise MigrationError("nothing to resume: staging file or checkpoint missing")
        state = json.loads(state_path.read_text(encoding="utf-8"))
    else:
        if out_db.exists() or state_path.exists():
            raise MigrationError("output file already exists; refusing to overwrite (use --resume to continue)")
        state = None
    out_db.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    free = _free_gb(out_db.parent)
    if free < min_free_gb:
        raise MigrationError(f"only {free:.1f} GB free at {out_db.parent}; need at least {min_free_gb:.1f} GB")
    log(f"  free space at staging: {free:.1f} GB (threshold {min_free_gb:.1f} GB)")

    schema = _schema(source.select)
    tables = _user_tables(schema)
    schema_sha = hashlib.sha256(
        json.dumps([[o["type"], o["name"], o["sql"]] for o in schema], ensure_ascii=False).encode()
    ).hexdigest()
    if state is None:
        seq: dict[str, int] = {}
        if any(o["name"] == "sqlite_sequence" for o in schema):
            _, rows = source.select("SELECT name, seq FROM sqlite_sequence")
            seq = {n: s for n, s in rows}
        state = {"started_at": _now(), "schema_sha256": schema_sha, "sqlite_sequence": seq,
                 "tables": {}, "finished_tables": [], "resumes": 0}
        target = sqlite3.connect(out_db, isolation_level=None)
        target.execute("PRAGMA journal_mode = DELETE")
        for t in tables:
            target.execute(t["sql"])
        _write_state(state_path, state)
    else:
        if state["schema_sha256"] != schema_sha:
            raise MigrationError("source schema changed since the interrupted run; start a fresh export")
        state["resumes"] = state.get("resumes", 0) + 1
        target = sqlite3.connect(out_db, isolation_level=None)
        for name, ts in state["tables"].items():
            have = target.execute(f"SELECT COUNT(*) FROM {_q(name)}").fetchone()[0]
            if have != ts["hash"]["count"]:
                raise MigrationError(f"staging table {name} has {have} rows but the checkpoint says "
                                     f"{ts['hash']['count']}; start a fresh export")
        log(f"  resuming: {len(state['finished_tables'])}/{len(tables)} tables already complete")
    target.execute("PRAGMA foreign_keys = OFF")  # load in any order; checked afterwards

    try:
        for t in tables:
            name = t["name"]
            if name in state["finished_tables"]:
                continue
            ts = state["tables"].setdefault(name, {"hash": None, "last_rowid": None, "columns": None, "bytes": 0})
            hasher = TableHasher(ts["hash"])
            started, done_rows, done_bytes, last_log = time.time(), 0, 0, time.time()
            for cols, batch in _iter_batches(source.select, name, t["sql"], after=ts["last_rowid"]):
                ts["columns"] = cols
                target.execute("BEGIN")
                for rowid, values in batch:
                    hasher.add(rowid, values)
                    done_bytes += sum(len(v) for v in values if isinstance(v, (bytes, bytearray, memoryview)))
                    if rowid is None:
                        target.execute(f"INSERT INTO {_q(name)} ({', '.join(_q(c) for c in cols)}) "
                                       f"VALUES ({', '.join('?' * len(cols))})", values)
                    else:
                        target.execute(f"INSERT INTO {_q(name)} (rowid, {', '.join(_q(c) for c in cols)}) "
                                       f"VALUES ({', '.join('?' * (len(cols) + 1))})", (rowid, *values))
                target.execute("COMMIT")
                done_rows += len(batch)
                ts["hash"], ts["last_rowid"] = hasher.state(), batch[-1][0]
                _write_state(state_path, state)
                if time.time() - last_log >= 30:
                    last_log = time.time()
                    secs = max(last_log - started, 0.001)
                    log(f"    {name}: {hasher.count} rows so far; this run {done_rows} rows, "
                        f"{done_bytes / 1024 ** 2:.0f} MB, {done_bytes / 1024 ** 2 / secs:.2f} MB/s")
            if ts["columns"] is None:
                c, _ = source.select(f"SELECT * FROM {_q(name)} LIMIT 0")
                ts["columns"] = c
            ts["hash"] = hasher.state()
            state["finished_tables"].append(name)
            _write_state(state_path, state)
            log(f"  exported {name}: {hasher.count} rows")

        # Indexes, views and triggers after the data, so write-protection
        # triggers never interfere with the load.
        if not state.get("objects_created"):
            for o in schema:
                if o["type"] in ("index", "view", "trigger") and o["sql"]:
                    target.execute(o["sql"])
            if state["sqlite_sequence"]:
                target.execute("DELETE FROM sqlite_sequence")
                target.executemany("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)",
                                   list(state["sqlite_sequence"].items()))
            state["objects_created"] = True
            _write_state(state_path, state)

        # Did the source grow while we were reading it? MAX(rowid) per table
        # reads one row (cheap against a rows-read quota). It cannot see
        # in-place updates: freezing the hosted app for the final export is
        # the real control.
        drift = {}
        for name, ts in state["tables"].items():
            _, rows = source.select(f"SELECT MAX(rowid) FROM {_q(name)}")
            now_max = rows[0][0]
            if now_max != ts["hash"]["max_rowid"]:
                drift[name] = {"exported_max_rowid": ts["hash"]["max_rowid"], "now_max_rowid": now_max}
    finally:
        target.close()

    manifest = {
        "tool": "thirdeye-turso-export",
        "tool_version": TOOL_VERSION,
        "source": source.label,
        "started_at": state["started_at"],
        "finished_at": _now(),
        "resumes": state.get("resumes", 0),
        "schema_objects": [{"type": o["type"], "name": o["name"]} for o in schema if o["sql"]],
        "schema_sha256": schema_sha,
        "sqlite_sequence": state["sqlite_sequence"],
        "tables": {n: TableHasher(ts["hash"]).result(ts["columns"]) for n, ts in state["tables"].items()},
        "source_changed_during_export": drift,
    }
    report = verify(out_db, manifest)
    manifest["verification_of_export_file"] = report
    manifest["status"] = "PASS" if report["ok"] and not drift else "FAIL"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    return manifest


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------
def _documents_check(conn: sqlite3.Connection) -> dict:
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "documents" not in names:
        return {"documents": 0, "ok": 0, "failures": [], "note": "no documents table"}
    has_blobs = "document_blobs" in names
    failures: list[dict] = []
    ok = total = total_bytes = 0
    for doc_id, sha, size in conn.execute("SELECT id, sha256, byte_size FROM documents ORDER BY id"):
        total += 1
        if not has_blobs:
            failures.append({"document_id": doc_id, "problem": "no document_blobs table"})
            continue
        row = conn.execute("SELECT data, byte_size FROM document_blobs WHERE document_id = ?", (doc_id,)).fetchone()
        if row is None:
            failures.append({"document_id": doc_id, "problem": "blob missing"})
            continue
        raw = row[0]
        problems = []
        if isinstance(raw, str):
            problems.append("blob stored as TEXT")
            raw = raw.encode("utf-8", "surrogateescape")
        data = bytes(raw)
        if len(data) != size:
            problems.append(f"length {len(data)} != documents.byte_size {size}")
        if row[1] != len(data):
            problems.append(f"document_blobs.byte_size {row[1]} != length {len(data)}")
        if hashlib.sha256(data).hexdigest() != (sha or "").lower():
            problems.append("sha256 mismatch")
        if problems:
            failures.append({"document_id": doc_id, "problem": "; ".join(problems)})
        else:
            ok += 1
            total_bytes += len(data)
    orphan_blobs = 0
    if has_blobs:
        orphan_blobs = conn.execute(
            "SELECT COUNT(*) FROM document_blobs b WHERE NOT EXISTS (SELECT 1 FROM documents d WHERE d.id = b.document_id)"
        ).fetchone()[0]
    return {"documents": total, "ok": ok, "verified_bytes": total_bytes,
            "orphan_blobs": orphan_blobs, "failures": failures}


def verify(db_path: Path, manifest: dict, *, expect_cleared: Sequence[str] = ()) -> dict:
    conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
    # Never crash on non-UTF-8 text: decode losslessly so it hashes, and differs.
    conn.text_factory = lambda b: b.decode("utf-8", "surrogateescape")
    try:
        def select(sql, params=()):
            cur = conn.execute(sql, params)
            return [d[0] for d in cur.description or []], [tuple(r) for r in cur.fetchall()]

        schema = {o["name"]: o for o in _schema(select)}
        tables: dict[str, dict] = {}
        all_ok = True
        for name, want in manifest["tables"].items():
            entry: dict[str, Any] = {}
            if name not in schema:
                entry = {"status": "MISSING"}
                all_ok = False
            else:
                live_cols = [r[1] for r in conn.execute(f"PRAGMA table_info({_q(name)})")]
                missing_cols = [c for c in want["columns"] if c not in live_cols]
                added_cols = [c for c in live_cols if c not in want["columns"]]
                if missing_cols:
                    entry = {"status": "COLUMNS_MISSING", "missing_columns": missing_cols}
                    all_ok = False
                else:
                    h = TableHasher()
                    for _, rowid, values in _iter_rows(select, name, schema[name]["sql"], want["columns"]):
                        h.add(rowid, values)
                    got = h.result(want["columns"])
                    same = all(got[k] == want[k] for k in ("row_count", "min_rowid", "max_rowid", "rows_sha256"))
                    if same:
                        entry = {"status": "MATCH"}
                    elif name in expect_cleared and got["row_count"] == 0:
                        entry = {"status": "CLEARED_AS_EXPECTED", "source_rows": want["row_count"]}
                    else:
                        entry = {"status": "DIFFERENT",
                                 "expected": {k: want[k] for k in ("row_count", "min_rowid", "max_rowid")},
                                 "found": {k: got[k] for k in ("row_count", "min_rowid", "max_rowid")}}
                        all_ok = False
                if added_cols:
                    entry["columns_added_after_export"] = added_cols
            tables[name] = entry
        extra_tables = sorted(
            n for n, o in schema.items()
            if o["type"] == "table" and not n.startswith("sqlite_") and n not in manifest["tables"]
        )
        integrity = conn.execute("PRAGMA integrity_check").fetchall()
        fk_rows = conn.execute("PRAGMA foreign_key_check").fetchall()
        fk_summary: dict[str, int] = {}
        for r in fk_rows:
            fk_summary[f"{r[0]} -> {r[2]}"] = fk_summary.get(f"{r[0]} -> {r[2]}", 0) + 1
        docs = _documents_check(conn)
        integrity_ok = [tuple(r) for r in integrity] == [("ok",)]
        ok = all_ok and integrity_ok and not docs["failures"]
        return {
            "ok": ok,
            "checked_at": _now(),
            "tables": tables,
            "tables_not_in_manifest": extra_tables,
            "integrity_check": "ok" if integrity_ok else [r[0] for r in integrity][:20],
            "foreign_key_orphans": fk_summary,  # reported, never "fixed"
            "documents": docs,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Read-only source inventory (run against Turso before any migration)
# ---------------------------------------------------------------------------
def inventory(source, *, quick: bool = False, hash_sample: int = 20) -> dict:
    """Everything Sitha needs to see before approving a migration, read with
    SELECT statements only. A check the source refuses is reported as "not
    determinable", never guessed.

    Rows-read cost (Turso bills rows read):
      quick  -- schema, MIN/MAX(rowid) per table, page count/size, sequence
                table: a handful of rows per table. Gives an upper bound on
                row counts so the quota can be checked BEFORE any full scan.
      full   -- additionally ONE pass per table that computes the exact row
                count, every column's SQLite value-type distribution and NUL
                checks together (about one rows-read per row), plus the blob
                statistics and the foreign-key orphan check."""
    sel = source.select

    def attempt(fn):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            return {"not_determinable": f"{type(exc).__name__}: {str(exc)[:200]}"}

    schema = _schema(sel)
    tables = _user_tables(schema)
    page_count = attempt(lambda: sel("SELECT * FROM pragma_page_count()")[1][0][0])
    page_size = attempt(lambda: sel("SELECT * FROM pragma_page_size()")[1][0][0])
    size_bytes = (page_count * page_size) if isinstance(page_count, int) and isinstance(page_size, int) else None
    out: dict[str, Any] = {
        "tool": "thirdeye-turso-inventory", "tool_version": TOOL_VERSION, "source": source.label,
        "mode": "quick" if quick else "full", "generated_at": _now(),
        "database_size": {"page_count": page_count, "page_size": page_size, "bytes": size_bytes,
                          "gb": round(size_bytes / 1e9, 2) if size_bytes else None},
        "schema_fingerprint_sha256": hashlib.sha256(
            json.dumps([[o["type"], o["name"], o["sql"]] for o in schema], ensure_ascii=False).encode()
        ).hexdigest(),
        "schema_version_note": "the SQLite/Turso-era schema has no migration-version table; the fingerprint identifies it",
        "objects": {k: sorted(o["name"] for o in schema if o["type"] == k) for k in ("table", "index", "trigger", "view")},
        "tables": {},
    }
    upper_bound_rows = 0
    for t in tables:
        name = t["name"]
        info: dict[str, Any] = {}
        cols = attempt(lambda: sel(f"SELECT name, type, \"notnull\", pk FROM pragma_table_info('{name}')")[1])
        if isinstance(cols, list):
            info["columns"] = [{"name": c[0], "declared_type": c[1], "not_null": bool(c[2]), "pk": c[3]} for c in cols]
            info["primary_key"] = [c[0] for c in sorted((c for c in cols if c[3]), key=lambda c: c[3])]
        else:
            info["columns"] = cols
        rng = attempt(lambda: list(sel(f"SELECT MIN(rowid), MAX(rowid) FROM {_q(name)}")[1][0]))
        info["rowid_range"] = rng
        if isinstance(rng, list) and rng[1] is not None:
            info["row_count_upper_bound"] = int(rng[1]) - int(rng[0]) + 1
            upper_bound_rows += info["row_count_upper_bound"]
        info["foreign_keys"] = attempt(lambda: [
            {"column": r[0], "references": f"{r[1]}({r[2]})"}
            for r in sel(f"SELECT \"from\", \"table\", \"to\" FROM pragma_foreign_key_list('{name}')")[1]])
        info["indexes"] = attempt(lambda: [r[0] for r in sel(f"SELECT name FROM pragma_index_list('{name}')")[1]])
        if not quick and isinstance(cols, list):
            # One scan: exact count + per-column type distribution + NUL checks.
            parts = ["COUNT(*)"]
            keys: list[tuple[str, str]] = []
            for c in cols:
                col = _q(c[0])
                for typ in ("integer", "real", "text", "blob", "null"):
                    parts.append(f"SUM(typeof({col}) = '{typ}')")
                    keys.append((c[0], typ))
                if (c[1] or "").upper() == "TEXT":
                    parts.append(f"SUM(typeof({col}) = 'text' AND instr({col}, char(0)) > 0)")
                    keys.append((c[0], "nul"))
            row = attempt(lambda: sel(f"SELECT {', '.join(parts)} FROM {_q(name)}")[1][0])
            if isinstance(row, dict):
                info["row_count"] = row
            else:
                info["row_count"] = row[0]
                types: dict[str, dict[str, int]] = {}
                for (col, typ), n in zip(keys, row[1:]):
                    n = int(n or 0)
                    if typ == "nul":
                        if n:
                            info.setdefault("nul_characters", {})[col] = n
                    elif n:
                        types.setdefault(col, {})[typ] = n
                info["value_types"] = types
        out["tables"][name] = info
    out["row_count_upper_bound_total"] = upper_bound_rows
    out["sqlite_sequence"] = attempt(lambda: dict(sel("SELECT name, seq FROM sqlite_sequence")[1]))
    names = {t["name"] for t in tables}
    if quick:
        out["estimated_rows_read_full_inventory_plus_export"] = 2 * upper_bound_rows
        return out
    out["row_count_total"] = sum(v["row_count"] for v in out["tables"].values() if isinstance(v.get("row_count"), int))
    out["estimated_rows_read_export"] = out["row_count_total"]
    out["foreign_key_orphans"] = attempt(lambda: [
        {"table": r[0], "rowid": r[1], "parent": r[2]} for r in sel("SELECT * FROM pragma_foreign_key_check")[1]][:500])
    if "documents" in names:
        out["documents"] = {
            "count_and_declared_bytes": attempt(lambda: list(sel(
                "SELECT COUNT(*), COALESCE(SUM(byte_size), 0) FROM documents")[1][0])),
        }
        if "document_blobs" in names:
            out["documents"]["blobs"] = attempt(lambda: dict(zip(("count", "bytes", "largest"), sel(
                "SELECT COUNT(*), COALESCE(SUM(length(data)), 0), COALESCE(MAX(length(data)), 0) FROM document_blobs")[1][0])))
            out["documents"]["without_blob"] = attempt(lambda: sel(
                "SELECT COUNT(*) FROM documents d WHERE NOT EXISTS "
                "(SELECT 1 FROM document_blobs b WHERE b.document_id = d.id)")[1][0][0])
            out["documents"]["blob_without_document"] = attempt(lambda: sel(
                "SELECT COUNT(*) FROM document_blobs b WHERE NOT EXISTS "
                "(SELECT 1 FROM documents d WHERE d.id = b.document_id)")[1][0][0])
            out["documents"]["blob_size_mismatch"] = attempt(lambda: sel(
                "SELECT COUNT(*) FROM documents d JOIN document_blobs b ON b.document_id = d.id "
                "WHERE length(b.data) != d.byte_size OR b.byte_size != d.byte_size")[1][0][0])
            out["documents"]["sha256_sample"] = attempt(lambda: _hash_sample(sel, hash_sample))
    for key, sql in (("go_records", "SELECT COUNT(*) FROM go_records"),
                     ("audit_log_last_at", "SELECT MAX(ts) FROM audit_log"),
                     ("users", "SELECT COUNT(*) FROM users")):
        if key.split("_last")[0] in names or key in names:
            out.setdefault("key_facts", {})[key] = attempt(lambda sql=sql: sel(sql)[1][0][0])
    return out


def _hash_sample(sel, n: int) -> dict:
    """SAMPLE ONLY: SHA-256 of up to n blobs spread evenly over the id range,
    compared with documents.sha256. Each probe reads one row by key, so the
    cost is n rows and n blobs. Every blob is verified during the export."""
    _, rows = sel("SELECT MIN(document_id), MAX(document_id) FROM document_blobs")
    lo, hi = rows[0]
    if lo is None or n <= 0:
        return {"label": "sample", "checked": 0, "matched": 0, "mismatched_document_ids": []}
    step = max((hi - lo) // max(n - 1, 1), 1)
    seen, matched, bad = set(), 0, []
    for k in range(n):
        target = lo + k * step
        _, r = sel("SELECT b.document_id, b.data, d.sha256 FROM document_blobs b JOIN documents d ON d.id = b.document_id "
                   f"WHERE b.document_id >= {int(target)} ORDER BY b.document_id LIMIT 1")
        if not r or r[0][0] in seen:
            continue
        doc_id, data, sha = r[0]
        seen.add(doc_id)
        if hashlib.sha256(bytes(data)).hexdigest() == (sha or "").lower():
            matched += 1
        else:
            bad.append(doc_id)
    return {"label": "sample (not a full verification)", "checked": len(seen), "matched": matched,
            "mismatched_document_ids": bad}


def check_token() -> dict:
    """Decode the read-only token's claims locally; never prints the token."""
    token = os.environ.get("TURSO_RO_AUTH_TOKEN") or ""
    url = os.environ.get("TURSO_RO_DATABASE_URL") or ""
    claims = _jwt_claims(token)
    exp = claims.get("exp")
    return {
        "url_host": urlparse(url.replace("libsql://", "https://", 1)).hostname,
        "access_claim": claims.get("a"),
        "read_only": claims.get("a") == "ro",
        "expires_utc": dt.datetime.fromtimestamp(exp, dt.timezone.utc).isoformat() if exp else None,
        "token_length": len(token),
    }


def inventory_markdown(inv: dict) -> str:
    lines = ["# Third Eye -- read-only Turso source inventory", "",
             f"- Source: {inv['source']}", f"- Generated: {inv['generated_at']}",
             f"- Schema fingerprint (SHA-256 of sqlite_master): `{inv['schema_fingerprint_sha256']}`",
             f"- Mode: {inv.get('mode')}",
             f"- Database size: {inv.get('database_size')}",
             f"- Row count upper bound (from rowid ranges): {inv.get('row_count_upper_bound_total')}",
             f"- Exact rows (full mode): {inv.get('row_count_total', 'not counted in quick mode')}",
             f"- Objects: {', '.join(f'{k}={len(v)}' for k, v in inv['objects'].items())}", "",
             "| Table | Rows | Rowid range | Primary key | FKs | Type mismatches / NUL |", "|---|---|---|---|---|---|"]
    for t, info in inv["tables"].items():
        mism = []
        for col, dist in (info.get("value_types") or {}).items():
            if isinstance(dist, dict) and len([k for k in dist if k != "null"]) > 1:
                mism.append(f"{col}:{dist}")
        for col, n in (info.get("nul_characters") or {}).items():
            mism.append(f"{col}: {n} NUL")
        fks = info.get("foreign_keys")
        lines.append(f"| {t} | {info.get('row_count', '-')} | {info.get('rowid_range', '')} | "
                     f"{', '.join(info.get('primary_key', []))} | {len(fks) if isinstance(fks, list) else fks} | "
                     f"{'; '.join(mism) or '-'} |")
    lines += ["", "## Documents and PDF blobs", "", f"```\n{json.dumps(inv.get('documents'), indent=2)}\n```",
              "", "## Foreign-key orphans", "", f"```\n{json.dumps(inv.get('foreign_key_orphans'), indent=2)[:4000]}\n```",
              "", "## Key facts", "", f"```\n{json.dumps(inv.get('key_facts'), indent=2)}\n```"]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Install a verified export as the app's working database (SQLite era; kept
# for the record -- the PostgreSQL target uses pg_load.py instead)
# ---------------------------------------------------------------------------
def install(export_db: Path, manifest: dict, target_dir: Path, *, clear_sessions: bool) -> dict:
    if manifest.get("status") != "PASS":
        raise MigrationError("manifest status is not PASS; refusing to install")
    target = target_dir / "thirdeye.db"
    for suffix in ("", "-wal", "-shm"):
        if Path(str(target) + suffix).exists():
            raise MigrationError(f"{target}{suffix} already exists; refusing to overwrite")
    target_dir.mkdir(parents=True, exist_ok=True)
    tmp = target_dir / ".thirdeye.db.installing"
    shutil.copyfile(export_db, tmp)
    cleared = {}
    if clear_sessions:
        conn = sqlite3.connect(tmp, isolation_level=None)
        try:
            for t in SESSION_TABLES:
                if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone():
                    cleared[t] = conn.execute(f"DELETE FROM {_q(t)}").rowcount
        finally:
            conn.close()
    os.replace(tmp, target)
    return {"installed": str(target), "sessions_cleared": cleared}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def _source_from_args(args) -> Any:
    if getattr(args, "source_sqlite", None):
        return SqliteSource(Path(args.source_sqlite))
    url = os.environ.get("TURSO_RO_DATABASE_URL")
    token = os.environ.get("TURSO_RO_AUTH_TOKEN")
    if not url or not token:
        raise MigrationError("set TURSO_RO_DATABASE_URL and TURSO_RO_AUTH_TOKEN (read-only), or pass --source-sqlite")
    return TursoSource(url, token, allow_read_write=bool(getattr(args, "allow_read_write_token", False)))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="turso_export", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("export")
    e.add_argument("--out", required=True, type=Path)
    e.add_argument("--manifest", required=True, type=Path)
    e.add_argument("--source-sqlite", help="read a local SQLite file instead of Turso (rehearsal/tests)")
    e.add_argument("--resume", action="store_true", help="continue an interrupted export from its checkpoint")
    e.add_argument("--allow-read-write-token", action="store_true",
                   help="owner-approved: accept a token not marked read-only (statements stay SELECT-only)")
    e.add_argument("--min-free-gb", type=float, default=DEFAULT_MIN_FREE_GB,
                   help=f"refuse to start with less free space at the staging folder (default {DEFAULT_MIN_FREE_GB})")

    v = sub.add_parser("verify")
    v.add_argument("--db", required=True, type=Path)
    v.add_argument("--manifest", required=True, type=Path)
    v.add_argument("--report", type=Path, help="write the JSON report here (refuses to overwrite)")
    v.add_argument("--expect-cleared", default="", help="comma-separated tables allowed to be empty, e.g. sessions,citizen_sessions")

    n = sub.add_parser("inventory", help="read-only source inventory (no export)")
    n.add_argument("--out-dir", required=True, type=Path)
    n.add_argument("--source-sqlite", help="inventory a local SQLite file instead of Turso")
    n.add_argument("--allow-read-write-token", action="store_true",
                   help="owner-approved: accept a token not marked read-only (statements stay SELECT-only)")
    n.add_argument("--quick", action="store_true",
                   help="cheap pass only (schema, rowid ranges, page count): a few rows read per table, "
                        "to check the Turso rows-read quota before the full inventory and export")

    k = sub.add_parser("check", help="verify the read-only token (claims decoded locally) and connectivity (SELECT 1)")
    k.add_argument("--allow-read-write-token", action="store_true",
                   help="owner-approved: accept a token not marked read-only (statements stay SELECT-only)")

    i = sub.add_parser("install")
    i.add_argument("--from", dest="src", required=True, type=Path)
    i.add_argument("--manifest", required=True, type=Path)
    i.add_argument("--to-dir", required=True, type=Path)
    i.add_argument("--clear-sessions", action="store_true")

    args = p.parse_args(argv)
    try:
        if args.cmd == "export":
            source = _source_from_args(args)
            try:
                print(f"Exporting from {source.label} (read-only) ...", flush=True)
                m = export(source, args.out, args.manifest, resume=args.resume, min_free_gb=args.min_free_gb)
            finally:
                source.close()
            r = m["verification_of_export_file"]
            print(f"Status: {m['status']}  tables={len(m['tables'])}  documents={r['documents']['documents']}  "
                  f"verified={r['documents']['ok']}  failures={len(r['documents']['failures'])}  "
                  f"source_changed={bool(m['source_changed_during_export'])}")
            return 0 if m["status"] == "PASS" else 2
        if args.cmd == "check":
            info = check_token()
            print(json.dumps(info))
            if not info["read_only"] and not args.allow_read_write_token:
                raise MigrationError("token is not read-only")
            source = _source_from_args(args)
            try:
                t0 = time.time()
                _, rows = source.select("SELECT 1")
                ms = (time.time() - t0) * 1000
                _, nt = source.select("SELECT COUNT(*) FROM sqlite_master WHERE type = 'table'")
                print(json.dumps({"connectivity": "ok" if rows and rows[0][0] == 1 else "unexpected",
                                  "first_request_ms": round(ms), "host": source.host,
                                  "tables_in_sqlite_master": nt[0][0]}))
            finally:
                source.close()
            return 0
        if args.cmd == "inventory":
            source = _source_from_args(args)
            try:
                print(f"Inventory of {source.label} (read-only) ...", flush=True)
                inv = inventory(source, quick=args.quick)
            finally:
                source.close()
            stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            args.out_dir.mkdir(parents=True, exist_ok=True)
            kind = "quick" if args.quick else "full"
            jp = args.out_dir / f"turso_source_inventory_{kind}_{stamp}.json"
            mp = args.out_dir / f"turso_source_inventory_{kind}_{stamp}.md"
            if jp.exists() or mp.exists():
                raise MigrationError("inventory file exists; refusing to overwrite")
            jp.write_text(json.dumps(inv, indent=2, ensure_ascii=False), encoding="utf-8")
            mp.write_text(inventory_markdown(inv), encoding="utf-8")
            print(f"tables={len(inv['tables'])}  documents={inv.get('documents')}  reports: {jp.name}, {mp.name}")
            return 0
        if args.cmd == "verify":
            manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
            cleared = [t for t in args.expect_cleared.split(",") if t]
            report = verify(args.db, manifest, expect_cleared=cleared)
            if args.report:
                if args.report.exists():
                    raise MigrationError("report file exists; refusing to overwrite")
                args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
            counts: dict[str, int] = {}
            for t in report["tables"].values():
                counts[t["status"]] = counts.get(t["status"], 0) + 1
            print(f"Verify: {'PASS' if report['ok'] else 'FAIL'}  {counts}  "
                  f"documents ok {report['documents']['ok']}/{report['documents']['documents']}  "
                  f"integrity={report['integrity_check'] if report['integrity_check'] == 'ok' else 'FAIL'}  "
                  f"fk_orphans={sum(report['foreign_key_orphans'].values())}")
            return 0 if report["ok"] else 2
        if args.cmd == "install":
            manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
            print(json.dumps(install(args.src, manifest, args.to_dir, clear_sessions=args.clear_sessions)))
            return 0
    except MigrationError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
