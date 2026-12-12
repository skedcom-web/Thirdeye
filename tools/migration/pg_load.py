"""Third Eye -- load a verified Turso export into PostgreSQL and reconcile it.

Hop 2 of the Stage 1 migration (Docs/ThirdEye_Stage1_PostgreSQL_Architecture_
and_Migration_Plan_rev4.md, section 4). Hop 1 (turso_export.py) produced an
exact SQLite copy of Turso plus a manifest. This tool:

  1. re-verifies the staging copy against its manifest (it must be PASS);
  2. checks the destination: PostgreSQL schema at the expected migration
     head and EVERY application table EMPTY -- otherwise it refuses;
  3. pre-scans the source for anything PostgreSQL would reject or silently
     change -- SQLite type-affinity mismatches, NUL characters in text,
     foreign-key orphans, columns missing on either side -- and stops with a
     report instead of coercing or dropping anything;
  4. loads every table in ONE transaction (COPY, original ids kept, BLOB ->
     BYTEA, foreign keys deferred to commit), then sets identity sequences;
  5. reconciles source vs destination: per table row count, min/max key and
     a normalised row hash; per document: record, blob, byte size,
     recalculated SHA-256 == stored hash, and bytes read back from
     PostgreSQL == staging bytes;
  6. writes reconciliation_report.json / .md (counts and hashes only: no row
     values, PDF bytes, passwords or tokens) and a verdict.

A failed load rolls back completely, so the destination stays empty and the
run can be repeated from the same staging copy (deterministic). Turso is not
contacted at all by this tool.

    python pg_load.py load   --staging export.db --manifest export_manifest.json --report-dir DIR [--clear-sessions]
    python pg_load.py verify --staging export.db --manifest export_manifest.json --report-dir DIR [--expect-cleared sessions,citizen_sessions]

Destination URL: THIRDEYE_MIGRATION_DATABASE_URL (schema owner role).
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any, Iterable

import psycopg

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import turso_export as te  # noqa: E402

SESSION_TABLES = ("sessions", "citizen_sessions")
TOOL_VERSION = "1.0.0"


class LoadRefused(RuntimeError):
    def __init__(self, message: str, details: Any = None) -> None:
        super().__init__(message)
        self.details = details


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# ---------------------------------------------------------------------------
# Schema facts
# ---------------------------------------------------------------------------
def pg_columns(pgc) -> dict[str, dict[str, str]]:
    rows = pgc.execute(
        "SELECT table_name, column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = current_schema() ORDER BY table_name, ordinal_position"
    ).fetchall()
    out: dict[str, dict[str, str]] = {}
    for t, c, typ in rows:
        out.setdefault(t, {})[c] = typ
    out.pop("schema_migrations", None)
    return out


def sqlite_tables(sc: sqlite3.Connection) -> list[str]:
    return [r[0] for r in sc.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def sqlite_columns(sc: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in sc.execute(f"PRAGMA table_info({_q(table)})")]


def order_columns(sc: sqlite3.Connection, table: str) -> list[str]:
    """Primary-key columns in key order (every Third Eye table has a PK);
    used to read both sides in the same, deterministic order."""
    info = sc.execute(f"PRAGMA table_info({_q(table)})").fetchall()
    pk = [r[1] for r in sorted((r for r in info if r[5] > 0), key=lambda r: r[5])]
    return pk or [r[1] for r in info]


# ---------------------------------------------------------------------------
# Normalised canonical values (identical for SQLite and PostgreSQL values)
# ---------------------------------------------------------------------------
def canon(value: Any, pg_type: str) -> list:
    if value is None:
        return ["n"]
    if pg_type in ("bigint", "integer", "smallint"):
        return ["i", int(value)]
    if pg_type in ("double precision", "real", "numeric"):
        return ["f", repr(float(value))]
    if pg_type == "bytea":
        b = bytes(value)
        return ["b", len(b), hashlib.sha256(b).hexdigest()]
    return ["t", str(value)]


class Hasher:
    def __init__(self) -> None:
        self.h = hashlib.sha256()
        self.count = 0
        self.first: list | None = None
        self.last: list | None = None

    def add(self, key: list, line: list) -> None:
        self.h.update(json.dumps(line, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "surrogatepass") + b"\n")
        self.count += 1
        if self.first is None:
            self.first = key
        self.last = key

    def result(self) -> dict:
        return {"rows": self.count, "first_key": self.first, "last_key": self.last, "rows_sha256": self.h.hexdigest()}


def _int_pk(sc, table: str, order: list[str]) -> bool:
    if len(order) != 1:
        return False
    for r in sc.execute(f"PRAGMA table_info({_q(table)})"):
        if r[1] == order[0]:
            return "INT" in (r[2] or "").upper()
    return False


def _sqlite_rows(sc, table: str, cols: list[str], order: list[str], page: int = 500) -> Iterable[tuple]:
    """Rows in primary-key order, keyset-paged for integer keys (constant
    cost per page even for multi-GB tables), OFFSET-paged otherwise (small
    text/composite-key tables only). Tables with BLOBs use small pages so
    memory stays bounded."""
    if any(t.upper() == "BLOB" for _, t in _declared(sc, table)):
        page = 5
    col_sql = ", ".join(_q(c) for c in cols)
    if _int_pk(sc, table, order):
        pk = order[0]
        idx = cols.index(pk)
        last = None
        while True:
            where = "" if last is None else f" WHERE {_q(pk)} > ?"
            rows = sc.execute(f"SELECT {col_sql} FROM {_q(table)}{where} ORDER BY {_q(pk)} LIMIT {page}",
                              () if last is None else (last,)).fetchall()
            if not rows:
                return
            yield from rows
            last = rows[-1][idx]
        return
    sql = f"SELECT {col_sql} FROM {_q(table)} ORDER BY {', '.join(_q(c) for c in order)} LIMIT ? OFFSET ?"
    offset = 0
    while True:
        rows = sc.execute(sql, (page, offset)).fetchall()
        if not rows:
            return
        yield from rows
        offset += len(rows)


def _declared(sc, table: str) -> list[tuple[str, str]]:
    return [(r[1], r[2] or "") for r in sc.execute(f"PRAGMA table_info({_q(table)})")]


def _pg_rows(pgc, table: str, cols: list[str], order: list[str]) -> Iterable[tuple]:
    with pgc.cursor(name=f"rd_{table}", withhold=True) as cur:
        cur.itersize = 500
        cur.execute(f"SELECT {', '.join(_q(c) for c in cols)} FROM {_q(table)} "
                    f"ORDER BY {', '.join(_q(c) for c in order)}")
        yield from cur


# ---------------------------------------------------------------------------
# Pre-scan
# ---------------------------------------------------------------------------
_ALLOWED = {
    "bigint": {"integer", "null"},
    "double precision": {"real", "integer", "null"},
    "text": {"text", "null"},
    "bytea": {"blob", "null"},
}


def prescan(sc: sqlite3.Connection, pgcols: dict[str, dict[str, str]]) -> dict:
    blockers: list[dict] = []
    notes: list[dict] = []
    src_tables = set(sqlite_tables(sc))
    for t in sorted(src_tables - set(pgcols)):
        blockers.append({"table": t, "problem": "table exists in the source but not in the PostgreSQL schema"})
    for t in sorted(set(pgcols) - src_tables):
        notes.append({"table": t, "note": "table exists only in PostgreSQL (will stay empty)"})
    for t in sorted(src_tables & set(pgcols)):
        scols = sqlite_columns(sc, t)
        for c in scols:
            if c not in pgcols[t]:
                blockers.append({"table": t, "column": c, "problem": "source column missing in PostgreSQL schema"})
        for c in pgcols[t]:
            if c not in scols:
                notes.append({"table": t, "column": c, "note": "PostgreSQL-only column; loaded rows get its default"})
        for c in scols:
            if c not in pgcols[t]:
                continue
            pg_type = pgcols[t][c]
            allowed = _ALLOWED.get(pg_type, {"text", "integer", "real", "blob", "null"})
            for typ, n in sc.execute(f"SELECT typeof({_q(c)}), COUNT(*) FROM {_q(t)} GROUP BY 1"):
                if typ not in allowed:
                    blockers.append({"table": t, "column": c, "problem": f"{n} value(s) stored as SQLite {typ} in a {pg_type} column"})
            if pg_type == "text":
                n = sc.execute(f"SELECT COUNT(*) FROM {_q(t)} WHERE typeof({_q(c)})='text' AND instr({_q(c)}, char(0)) > 0").fetchone()[0]
                if n:
                    blockers.append({"table": t, "column": c, "problem": f"{n} text value(s) contain NUL characters (not allowed in PostgreSQL text)"})
    orphans: dict[str, int] = {}
    for r in sc.execute("PRAGMA foreign_key_check"):
        key = f"{r[0]}.? -> {r[2]}"
        orphans[key] = orphans.get(key, 0) + 1
    if orphans:
        blockers.append({"problem": "foreign-key orphans in the source (would violate PostgreSQL FK constraints)", "orphans": orphans})
    return {"blockers": blockers, "notes": notes, "foreign_key_orphans": orphans}


# ---------------------------------------------------------------------------
# Load
# ---------------------------------------------------------------------------
def destination_state(pgc) -> dict[str, int]:
    return {t: pgc.execute(f"SELECT COUNT(*) FROM {_q(t)}").fetchone()[0] for t in pg_columns(pgc)}


def _check_head(pgc) -> int:
    from goengine import migrations

    migrations.assert_at_head(pgc)
    return migrations.head()


def load(sc: sqlite3.Connection, pgc, manifest: dict, log=print) -> dict:
    pgcols = pg_columns(pgc)
    tables = [t for t in sqlite_tables(sc) if t in pgcols]
    loaded: dict[str, int] = {}
    import time

    with pgc.transaction():
        # Bulk-load settings, scoped to this transaction only.
        pgc.execute("SET LOCAL maintenance_work_mem = '1GB'")
        pgc.execute("SET LOCAL synchronous_commit = off")
        pgc.execute("SET CONSTRAINTS ALL DEFERRED")
        for t in tables:
            cols = sqlite_columns(sc, t)
            order = order_columns(sc, t)
            n, nbytes, started, last_log = 0, 0, time.time(), time.time()
            with pgc.cursor().copy(f"COPY {_q(t)} ({', '.join(_q(c) for c in cols)}) FROM STDIN") as cp:
                for row in _sqlite_rows(sc, t, cols, order):
                    cp.write_row(row)
                    n += 1
                    nbytes += sum(len(v) for v in row if isinstance(v, (bytes, bytearray)))
                    if time.time() - last_log >= 30:
                        last_log = time.time()
                        log(f"    {t}: {n} rows, {nbytes / 1024 ** 2:.0f} MB, "
                            f"{nbytes / 1024 ** 2 / max(last_log - started, 0.001):.1f} MB/s")
            loaded[t] = n
            log(f"  loaded {t}: {n} rows")
        # Identity sequences: next value after max(id) and after Turso's own
        # AUTOINCREMENT high-water mark (ids are never reused).
        seq = manifest.get("sqlite_sequence", {})
        for t in tables:
            if "id" not in pgcols[t]:
                continue
            s = pgc.execute("SELECT pg_get_serial_sequence(%s, 'id')", (t,)).fetchone()[0]
            if not s:
                continue
            mx = pgc.execute(f"SELECT COALESCE(MAX(id), 0) FROM {_q(t)}").fetchone()[0]
            hw = max(int(mx), int(seq.get(t, 0) or 0))
            if hw > 0:
                pgc.execute("SELECT setval(%s, %s, true)", (s, hw))
            else:
                pgc.execute("SELECT setval(%s, 1, false)", (s,))
    return loaded


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------
def reconcile(sc: sqlite3.Connection, pgc, *, expect_cleared: Iterable[str] = ()) -> dict:
    pgcols = pg_columns(pgc)
    cleared = set(expect_cleared)
    tables: dict[str, dict] = {}
    ok = True
    for t in sqlite_tables(sc):
        if t not in pgcols:
            tables[t] = {"status": "MISSING_IN_DESTINATION"}
            ok = False
            continue
        cols = sqlite_columns(sc, t)
        order = order_columns(sc, t)
        types = pgcols[t]
        hs, hd = Hasher(), Hasher()
        oi = [cols.index(c) for c in order]
        for row in _sqlite_rows(sc, t, cols, order):
            hs.add([canon(row[i], types[cols[i]]) for i in oi], [canon(v, types[c]) for v, c in zip(row, cols)])
        for row in _pg_rows(pgc, t, cols, order):
            hd.add([canon(row[i], types[cols[i]]) for i in oi], [canon(v, types[c]) for v, c in zip(row, cols)])
        src, dst = hs.result(), hd.result()
        if src == dst:
            status = "MATCH"
        elif t in cleared and dst["rows"] == 0:
            status = "CLEARED_AS_EXPECTED"
        else:
            status = "DIFFERENT"
            ok = False
        tables[t] = {"status": status, "source": src, "destination": dst}
    docs = reconcile_documents(sc, pgc)
    if docs["failures"]:
        ok = False
    fk = pgc.execute(
        "SELECT conname FROM pg_constraint WHERE contype = 'f' AND connamespace = current_schema()::regnamespace"
    ).fetchall()
    return {"ok": ok, "checked_at": _now(), "tables": tables, "documents": docs, "foreign_keys_enforced": len(fk)}


def reconcile_documents(sc: sqlite3.Connection, pgc) -> dict:
    staged: dict[int, tuple[str, int, str | None]] = {}
    for doc_id, sha, size in sc.execute("SELECT id, sha256, byte_size FROM documents ORDER BY id"):
        staged[doc_id] = ((sha or "").lower(), size, None)
    for doc_id, data in sc.execute("SELECT document_id, data FROM document_blobs ORDER BY document_id"):
        if doc_id in staged:
            sha, size, _ = staged[doc_id]
            staged[doc_id] = (sha, size, hashlib.sha256(bytes(data)).hexdigest())
    failures: list[dict] = []
    ok = total_bytes = 0
    seen: set[int] = set()
    with pgc.cursor(name="rd_docs", withhold=True) as cur:
        cur.itersize = 20
        cur.execute(
            "SELECT d.id, d.sha256, d.byte_size, b.data, b.byte_size "
            "FROM documents d LEFT JOIN document_blobs b ON b.document_id = d.id ORDER BY d.id"
        )
        for doc_id, sha, size, data, blob_size in cur:
            seen.add(doc_id)
            problems = []
            want = staged.get(doc_id)
            if want is None:
                problems.append("document not in source")
            if data is None:
                problems.append("blob missing in PostgreSQL")
            else:
                b = bytes(data)
                actual = hashlib.sha256(b).hexdigest()
                if len(b) != size:
                    problems.append(f"length {len(b)} != documents.byte_size {size}")
                if blob_size != len(b):
                    problems.append(f"document_blobs.byte_size {blob_size} != length {len(b)}")
                if actual != (sha or "").lower():
                    problems.append("recalculated SHA-256 != stored documents.sha256")
                if want is not None and want[2] is not None and actual != want[2]:
                    problems.append("PostgreSQL bytes differ from staging bytes")
                if want is not None and want[2] is None:
                    problems.append("blob missing in source")
                total_bytes += len(b)
            if problems:
                failures.append({"document_id": doc_id, "problem": "; ".join(problems)})
            else:
                ok += 1
    for doc_id in sorted(set(staged) - seen):
        failures.append({"document_id": doc_id, "problem": "document missing in PostgreSQL"})
    return {"source_documents": len(staged), "destination_documents": len(seen), "verified": ok,
            "verified_bytes": total_bytes, "failures": failures}


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------
def write_reports(report_dir: Path, report: dict) -> tuple[Path, Path]:
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    jp = report_dir / f"reconciliation_report_{stamp}.json"
    mp = report_dir / f"reconciliation_report_{stamp}.md"
    for p in (jp, mp):
        if p.exists():
            raise LoadRefused(f"report file exists: {p}")
    jp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    lines = [
        "# Third Eye -- Turso -> PostgreSQL reconciliation report", "",
        f"- Generated: {report['generated_at']}",
        f"- Tool: pg_load {TOOL_VERSION}",
        f"- Source: {report.get('source')}",
        f"- Destination schema head: V{report.get('schema_head', 0):03d}",
        f"- **Verdict: {report['verdict']}**", "",
    ]
    if report.get("prescan", {}).get("blockers"):
        lines += ["## Blockers found before loading (nothing was loaded)", ""]
        for b in report["prescan"]["blockers"]:
            lines.append(f"- {json.dumps(b, ensure_ascii=False)}")
        lines.append("")
    rec = report.get("reconciliation")
    if rec:
        lines += ["## Tables", "", "| Table | Source rows | Destination rows | Status |", "|---|---|---|---|"]
        for t, info in rec["tables"].items():
            s = info.get("source", {}).get("rows", "-")
            d = info.get("destination", {}).get("rows", "-")
            lines.append(f"| {t} | {s} | {d} | {info['status']} |")
        d = rec["documents"]
        lines += ["", "## Original PDFs", "",
                  f"- Source documents: {d['source_documents']}",
                  f"- Destination documents: {d['destination_documents']}",
                  f"- Verified (blob present, size, SHA-256, bytes identical): {d['verified']}",
                  f"- Verified bytes: {d['verified_bytes']}",
                  f"- Failures: {len(d['failures'])}"]
        for f in d["failures"][:200]:
            lines.append(f"  - document {f['document_id']}: {f['problem']}")
        lines += ["", f"- Foreign-key constraints enforced in PostgreSQL: {rec['foreign_keys_enforced']}"]
    if report.get("sessions_cleared"):
        lines += ["", "## Intentional difference", "",
                  f"- Login sessions cleared in this development copy: {report['sessions_cleared']}"]
    mp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return jp, mp


def run(args) -> int:
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    report: dict[str, Any] = {"tool": "thirdeye-pg-load", "tool_version": TOOL_VERSION, "generated_at": _now(),
                              "source": manifest.get("source"), "export_finished_at": manifest.get("finished_at")}
    url = os.environ.get("THIRDEYE_MIGRATION_DATABASE_URL")
    if not url:
        print("ERROR: set THIRDEYE_MIGRATION_DATABASE_URL", file=sys.stderr)
        return 1
    staging = Path(args.staging)
    try:
        if manifest.get("status") != "PASS":
            raise LoadRefused("export manifest status is not PASS")
        print("Re-verifying the staging copy against its manifest ...", flush=True)
        sv = te.verify(staging, manifest)
        if not sv["ok"]:
            raise LoadRefused("staging copy no longer matches its manifest", sv)
        sc = sqlite3.connect(f"{staging.resolve().as_uri()}?mode=ro", uri=True)
        with psycopg.connect(url, autocommit=True) as pgc:
            report["schema_head"] = _check_head(pgc)
            if args.cmd == "load":
                nonempty = {t: n for t, n in destination_state(pgc).items() if n}
                if nonempty:
                    raise LoadRefused("destination is not empty; refusing to load", nonempty)
                pre = prescan(sc, pg_columns(pgc))
                report["prescan"] = pre
                if pre["blockers"]:
                    report["verdict"] = "BLOCKED (nothing loaded): owner decision needed"
                    write_reports(Path(args.report_dir), report)
                    print(f"BLOCKED: {len(pre['blockers'])} blocker(s); see report", file=sys.stderr)
                    return 3
                print("Loading (single transaction) ...", flush=True)
                report["loaded"] = load(sc, pgc, manifest)
                if args.clear_sessions:
                    cleared = {}
                    for t in SESSION_TABLES:
                        cleared[t] = pgc.execute(f"DELETE FROM {_q(t)}").rowcount
                    report["sessions_cleared"] = cleared
            expect = SESSION_TABLES if (getattr(args, "clear_sessions", False) or args.cmd == "verify") else ()
            if args.cmd == "verify" and args.expect_cleared is not None:
                expect = [t for t in args.expect_cleared.split(",") if t]
            print("Reconciling ...", flush=True)
            rec = reconcile(sc, pgc, expect_cleared=expect)
            report["reconciliation"] = rec
        report["verdict"] = "COMPLETE / DATA-EQUIVALENT" if rec["ok"] else "FAILED"
        jp, mp = write_reports(Path(args.report_dir), report)
        d = rec["documents"]
        print(f"Verdict: {report['verdict']}  tables={len(rec['tables'])}  documents verified "
              f"{d['verified']}/{d['source_documents']}  failures={len(d['failures'])}")
        print(f"Reports: {jp.name}, {mp.name}")
        return 0 if rec["ok"] else 2
    except LoadRefused as exc:
        report["verdict"] = f"REFUSED: {exc}"
        report["refusal_details"] = exc.details
        try:
            write_reports(Path(args.report_dir), report)
        except Exception:
            pass
        print(f"REFUSED: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="pg_load")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("load", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--staging", required=True)
        s.add_argument("--manifest", required=True)
        s.add_argument("--report-dir", required=True)
        if name == "load":
            s.add_argument("--clear-sessions", action="store_true")
        else:
            s.add_argument("--expect-cleared", default=None)
    return run(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
