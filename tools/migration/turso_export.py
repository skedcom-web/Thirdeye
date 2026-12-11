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
from pathlib import Path
from typing import Any, Iterable, Sequence
from urllib.parse import urlparse

TOOL_VERSION = "1.0.0"
ROW_PAGE = 500
BLOB_PAGE = 5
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

    def __init__(self, url: str, token: str) -> None:
        claims = _jwt_claims(token)
        if claims.get("a") != "ro":
            raise MigrationError(
                "refusing to run: the Turso token is not marked read-only "
                f"(claim a={claims.get('a')!r}). Create a Read-Only token."
            )
        import libsql_client  # only present in the migrator image

        http_url = url.replace("libsql://", "https://", 1) if url.startswith("libsql://") else url
        self.host = urlparse(http_url).hostname or "?"
        self.label = f"turso:{self.host}"
        self._client = libsql_client.create_client_sync(http_url, auth_token=token)

    def select(self, sql: str, params: Sequence[Any] = ()) -> tuple[list[str], list[tuple]]:
        _assert_select(sql)
        rs = self._client.execute(sql, list(params))
        return list(rs.columns), [tuple(r) for r in rs.rows]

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


class TableHasher:
    def __init__(self) -> None:
        self._h = hashlib.sha256()
        self.count = 0
        self.min_rowid: int | None = None
        self.max_rowid: int | None = None

    def add(self, rowid: int | None, values: Iterable[Any]) -> None:
        line = json.dumps([_canon(rowid)] + [_canon(v) for v in values], separators=(",", ":"), ensure_ascii=False)
        self._h.update(line.encode("utf-8", "surrogatepass") + b"\n")
        self.count += 1
        if rowid is not None:
            self.min_rowid = rowid if self.min_rowid is None else min(self.min_rowid, rowid)
            self.max_rowid = rowid if self.max_rowid is None else max(self.max_rowid, rowid)

    def result(self, columns: list[str]) -> dict:
        return {
            "columns": columns,
            "row_count": self.count,
            "min_rowid": self.min_rowid,
            "max_rowid": self.max_rowid,
            "rows_sha256": self._h.hexdigest(),
        }


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _is_without_rowid(create_sql: str) -> bool:
    return bool(re.search(r"\bWITHOUT\s+ROWID\b", create_sql or "", re.IGNORECASE))


def _iter_rows(select, table: str, create_sql: str, columns: list[str] | None = None):
    """Yields (column_names, rowid, values) in rowid order, paged."""
    col_sql = ", ".join(_q(c) for c in columns) if columns else "*"
    if _is_without_rowid(create_sql):
        cols, rows = select(f"SELECT {col_sql} FROM {_q(table)} ORDER BY 1")
        for r in rows:
            yield cols, None, r
        return
    page = BLOB_PAGE if table == "document_blobs" else ROW_PAGE
    last = None
    while True:
        where = "" if last is None else f" WHERE rowid > {int(last)}"
        cols, rows = select(
            f"SELECT rowid AS {ROWID_ALIAS}, {col_sql} FROM {_q(table)}{where} ORDER BY rowid LIMIT {page}"
        )
        if not rows:
            return
        for r in rows:
            yield cols[1:], r[0], r[1:]
        last = rows[-1][0]
        if len(rows) < page:
            return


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


def export(source, out_db: Path, manifest_path: Path) -> dict:
    if out_db.exists() or manifest_path.exists():
        raise MigrationError("output file already exists; refusing to overwrite")
    out_db.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    started = _now()
    schema = _schema(source.select)
    tables = _user_tables(schema)
    has_seq = any(o["name"] == "sqlite_sequence" for o in schema)
    seq: dict[str, int] = {}
    if has_seq:
        _, rows = source.select("SELECT name, seq FROM sqlite_sequence")
        seq = {n: s for n, s in rows}

    target = sqlite3.connect(out_db, isolation_level=None)
    target.execute("PRAGMA journal_mode = DELETE")
    target.execute("PRAGMA foreign_keys = OFF")  # load in any order; checked afterwards
    manifest_tables: dict[str, dict] = {}
    try:
        for t in tables:
            target.execute(t["sql"])
        for t in tables:
            name = t["name"]
            hasher = TableHasher()
            columns: list[str] = []
            target.execute("BEGIN")
            for cols, rowid, values in _iter_rows(source.select, name, t["sql"]):
                columns = cols
                hasher.add(rowid, values)
                if rowid is None:
                    sql = f"INSERT INTO {_q(name)} ({', '.join(_q(c) for c in cols)}) VALUES ({', '.join('?' * len(cols))})"
                    target.execute(sql, values)
                else:
                    sql = (f"INSERT INTO {_q(name)} (rowid, {', '.join(_q(c) for c in cols)}) "
                           f"VALUES ({', '.join('?' * (len(cols) + 1))})")
                    target.execute(sql, (rowid, *values))
            target.execute("COMMIT")
            if not columns:
                c, _ = source.select(f"SELECT * FROM {_q(name)} LIMIT 0")
                columns = c
            manifest_tables[name] = hasher.result(columns)
            print(f"  exported {name}: {hasher.count} rows", flush=True)

        # Indexes, views and triggers after the data, so write-protection
        # triggers never interfere with the load.
        for o in schema:
            if o["type"] in ("index", "view", "trigger") and o["sql"]:
                target.execute(o["sql"])
        if seq:
            target.execute("DELETE FROM sqlite_sequence")
            target.executemany("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", list(seq.items()))

        # Did the source change while we were reading it?
        drift = {}
        for name, info in manifest_tables.items():
            _, rows = source.select(f"SELECT COUNT(*) FROM {_q(name)}")
            if rows[0][0] != info["row_count"]:
                drift[name] = {"exported": info["row_count"], "now": rows[0][0]}
    finally:
        target.close()

    manifest = {
        "tool": "thirdeye-turso-export",
        "tool_version": TOOL_VERSION,
        "source": source.label,
        "started_at": started,
        "finished_at": _now(),
        "schema_objects": [{"type": o["type"], "name": o["name"]} for o in schema if o["sql"]],
        "schema_sha256": hashlib.sha256(
            json.dumps([[o["type"], o["name"], o["sql"]] for o in schema], ensure_ascii=False).encode()
        ).hexdigest(),
        "sqlite_sequence": seq,
        "tables": manifest_tables,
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
def inventory(source) -> dict:
    """Everything Sitha needs to see before approving a migration, read with
    SELECT statements only: tables, row counts, keys, indexes, triggers, BLOB
    storage, SQLite type-affinity mismatches, NUL characters, FK orphans,
    documents without blobs, and a schema fingerprint. A check the source
    refuses is reported as "not determinable", never guessed."""
    sel = source.select

    def attempt(fn):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            return {"not_determinable": f"{type(exc).__name__}: {str(exc)[:200]}"}

    schema = _schema(sel)
    tables = _user_tables(schema)
    out: dict[str, Any] = {
        "tool": "thirdeye-turso-inventory", "tool_version": TOOL_VERSION, "source": source.label,
        "generated_at": _now(),
        "schema_fingerprint_sha256": hashlib.sha256(
            json.dumps([[o["type"], o["name"], o["sql"]] for o in schema], ensure_ascii=False).encode()
        ).hexdigest(),
        "schema_version_note": "the SQLite/Turso-era schema has no migration-version table; the fingerprint identifies it",
        "objects": {k: sorted(o["name"] for o in schema if o["type"] == k) for k in ("table", "index", "trigger", "view")},
        "tables": {},
    }
    for t in tables:
        name = t["name"]
        info: dict[str, Any] = {}
        info["row_count"] = attempt(lambda: sel(f"SELECT COUNT(*) FROM {_q(name)}")[1][0][0])
        cols = attempt(lambda: sel(f"SELECT name, type, \"notnull\", pk FROM pragma_table_info('{name}')")[1])
        if isinstance(cols, list):
            info["columns"] = [{"name": c[0], "declared_type": c[1], "not_null": bool(c[2]), "pk": c[3]} for c in cols]
            info["primary_key"] = [c[0] for c in sorted((c for c in cols if c[3]), key=lambda c: c[3])]
            types: dict[str, Any] = {}
            for c in cols:
                col = c[0]
                types[col] = attempt(lambda col=col: dict(sel(
                    f"SELECT typeof({_q(col)}), COUNT(*) FROM {_q(name)} GROUP BY 1")[1]))
                if (c[1] or "").upper() == "TEXT":
                    nul = attempt(lambda col=col: sel(
                        f"SELECT COUNT(*) FROM {_q(name)} WHERE typeof({_q(col)})='text' AND instr({_q(col)}, char(0)) > 0")[1][0][0])
                    if nul:
                        info.setdefault("nul_characters", {})[col] = nul
            info["value_types"] = types
        else:
            info["columns"] = cols
        info["foreign_keys"] = attempt(lambda: [
            {"column": r[0], "references": f"{r[1]}({r[2]})"}
            for r in sel(f"SELECT \"from\", \"table\", \"to\" FROM pragma_foreign_key_list('{name}')")[1]])
        info["indexes"] = attempt(lambda: [r[0] for r in sel(f"SELECT name FROM pragma_index_list('{name}')")[1]])
        if isinstance(cols, list) and any(c[0] == "id" for c in cols):
            info["id_range"] = attempt(lambda: list(sel(f"SELECT MIN(id), MAX(id) FROM {_q(name)}")[1][0]))
        out["tables"][name] = info
    out["sqlite_sequence"] = attempt(lambda: dict(sel("SELECT name, seq FROM sqlite_sequence")[1]))
    out["foreign_key_orphans"] = attempt(lambda: [
        {"table": r[0], "rowid": r[1], "parent": r[2]} for r in sel("SELECT * FROM pragma_foreign_key_check")[1]][:500])
    names = {t["name"] for t in tables}
    if "documents" in names:
        out["documents"] = {
            "count": attempt(lambda: sel("SELECT COUNT(*) FROM documents")[1][0][0]),
            "declared_bytes": attempt(lambda: sel("SELECT COALESCE(SUM(byte_size), 0) FROM documents")[1][0][0]),
        }
        if "document_blobs" in names:
            out["documents"]["blobs"] = attempt(lambda: dict(zip(("count", "bytes"), sel(
                "SELECT COUNT(*), COALESCE(SUM(length(data)), 0) FROM document_blobs")[1][0])))
            out["documents"]["without_blob"] = attempt(lambda: sel(
                "SELECT COUNT(*) FROM documents d WHERE NOT EXISTS "
                "(SELECT 1 FROM document_blobs b WHERE b.document_id = d.id)")[1][0][0])
            out["documents"]["blob_without_document"] = attempt(lambda: sel(
                "SELECT COUNT(*) FROM document_blobs b WHERE NOT EXISTS "
                "(SELECT 1 FROM documents d WHERE d.id = b.document_id)")[1][0][0])
            out["documents"]["blob_size_mismatch"] = attempt(lambda: sel(
                "SELECT COUNT(*) FROM documents d JOIN document_blobs b ON b.document_id = d.id "
                "WHERE length(b.data) != d.byte_size OR b.byte_size != d.byte_size")[1][0][0])
    for key, sql in (("go_records", "SELECT COUNT(*) FROM go_records"),
                     ("audit_log_last_at", "SELECT MAX(ts) FROM audit_log"),
                     ("users", "SELECT COUNT(*) FROM users")):
        if key.split("_last")[0] in names or key in names:
            out.setdefault("key_facts", {})[key] = attempt(lambda sql=sql: sel(sql)[1][0][0])
    return out


def inventory_markdown(inv: dict) -> str:
    lines = ["# Third Eye -- read-only Turso source inventory", "",
             f"- Source: {inv['source']}", f"- Generated: {inv['generated_at']}",
             f"- Schema fingerprint (SHA-256 of sqlite_master): `{inv['schema_fingerprint_sha256']}`",
             f"- Objects: {', '.join(f'{k}={len(v)}' for k, v in inv['objects'].items())}", "",
             "| Table | Rows | Id range | Primary key | FKs | Type mismatches / NUL |", "|---|---|---|---|---|---|"]
    for t, info in inv["tables"].items():
        mism = []
        for col, dist in (info.get("value_types") or {}).items():
            if isinstance(dist, dict) and len([k for k in dist if k != "null"]) > 1:
                mism.append(f"{col}:{dist}")
        for col, n in (info.get("nul_characters") or {}).items():
            mism.append(f"{col}: {n} NUL")
        fks = info.get("foreign_keys")
        lines.append(f"| {t} | {info.get('row_count')} | {info.get('id_range', '')} | "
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
    if args.source_sqlite:
        return SqliteSource(Path(args.source_sqlite))
    url = os.environ.get("TURSO_RO_DATABASE_URL")
    token = os.environ.get("TURSO_RO_AUTH_TOKEN")
    if not url or not token:
        raise MigrationError("set TURSO_RO_DATABASE_URL and TURSO_RO_AUTH_TOKEN (read-only), or pass --source-sqlite")
    return TursoSource(url, token)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="turso_export", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("export")
    e.add_argument("--out", required=True, type=Path)
    e.add_argument("--manifest", required=True, type=Path)
    e.add_argument("--source-sqlite", help="read a local SQLite file instead of Turso (rehearsal/tests)")

    v = sub.add_parser("verify")
    v.add_argument("--db", required=True, type=Path)
    v.add_argument("--manifest", required=True, type=Path)
    v.add_argument("--report", type=Path, help="write the JSON report here (refuses to overwrite)")
    v.add_argument("--expect-cleared", default="", help="comma-separated tables allowed to be empty, e.g. sessions,citizen_sessions")

    n = sub.add_parser("inventory", help="read-only source inventory (no export)")
    n.add_argument("--out-dir", required=True, type=Path)
    n.add_argument("--source-sqlite", help="inventory a local SQLite file instead of Turso")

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
                m = export(source, args.out, args.manifest)
            finally:
                source.close()
            r = m["verification_of_export_file"]
            print(f"Status: {m['status']}  tables={len(m['tables'])}  documents={r['documents']['documents']}  "
                  f"verified={r['documents']['ok']}  failures={len(r['documents']['failures'])}  "
                  f"source_changed={bool(m['source_changed_during_export'])}")
            return 0 if m["status"] == "PASS" else 2
        if args.cmd == "inventory":
            source = _source_from_args(args)
            try:
                print(f"Inventory of {source.label} (read-only) ...", flush=True)
                inv = inventory(source)
            finally:
                source.close()
            stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            args.out_dir.mkdir(parents=True, exist_ok=True)
            jp = args.out_dir / f"turso_source_inventory_{stamp}.json"
            mp = args.out_dir / f"turso_source_inventory_{stamp}.md"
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
