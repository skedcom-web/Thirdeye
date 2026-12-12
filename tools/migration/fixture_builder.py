"""Build a disposable, Turso-shaped SQLite database for migrator tests.

It uses the exact Turso-era schema (fixtures/turso_era_schema.sql) and puts
rows into EVERY table, generically: foreign keys point at real parent rows,
CHECK-constrained columns get an allowed value, UNIQUE columns stay unique,
text includes Tamil script and the characters `%`, `?` and `'` (to exercise
placeholder translation), and documents carry real PDF bytes whose SHA-256
matches documents.sha256 and document_blobs. Nothing here touches Turso or
any real data.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCHEMA = HERE / "fixtures" / "turso_era_schema.sql"
ROWS_PER_TABLE = 3

_XOR_NULL = re.compile(r"\(\s*(\w+)\s+IS\s+NULL\s*\)\s*!=\s*\(\s*(\w+)\s+IS\s+NULL\s*\)", re.IGNORECASE)
_CHECK_IN = re.compile(r"CHECK\s*\(\s*(\w+)\s+IN\s*\(([^)]*)\)\s*\)", re.IGNORECASE | re.DOTALL)


def _pdf_bytes(i: int) -> bytes:
    body = f"Third Eye fixture GO {i} -- G.O.(Ms) No.{100 + i}".encode()
    return (b"%PDF-1.4\n1 0 obj<</Type/Catalog>>endobj\n% " + body + b"\n%%EOF\n")


def _topo(conn: sqlite3.Connection, tables: list[str]) -> list[str]:
    deps = {t: {r[2] for r in conn.execute(f"PRAGMA foreign_key_list({t})") if r[2] != t} for t in tables}
    order: list[str] = []
    while deps:
        ready = sorted(t for t, d in deps.items() if not (d - set(order)))
        if not ready:
            raise RuntimeError(f"FK cycle among {sorted(deps)}")
        for t in ready:
            order.append(t)
            deps.pop(t)
    return order


def build(path: Path, *, rows: int = ROWS_PER_TABLE) -> dict:
    if path.exists():
        raise FileExistsError(path)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    sqls = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall())
    counts: dict[str, int] = {}
    conn.execute("BEGIN")
    for t in _topo(conn, tables):
        info = conn.execute(f"PRAGMA table_info({t})").fetchall()
        fks = {r[3]: r[2] for r in conn.execute(f"PRAGMA foreign_key_list({t})")}
        checks = {m.group(1): [v.strip().strip("'") for v in m.group(2).split(",")] for m in _CHECK_IN.finditer(sqls[t])}
        auto = "AUTOINCREMENT" in sqls[t].upper()
        # CHECK ((a IS NULL) != (b IS NULL)): exactly one of the pair is set.
        force_null = {m.group(2) for m in _XOR_NULL.finditer(sqls[t])}
        for i in range(1, rows + 1):
            cols, vals = [], []
            for _cid, name, decl, notnull, default, pk in info:
                decl = (decl or "").upper()
                if pk == 1 and auto:
                    continue
                if name in force_null:
                    v = None
                elif name in fks:
                    v = None if fks[name] == t else i
                elif name in checks:
                    v = checks[name][(i - 1) % len(checks[name])]
                elif t == "documents" and name == "sha256":
                    v = hashlib.sha256(_pdf_bytes(i)).hexdigest()
                elif t == "documents" and name == "byte_size":
                    v = len(_pdf_bytes(i))
                elif t == "document_blobs" and name == "data":
                    v = _pdf_bytes(i)
                elif t == "document_blobs" and name == "byte_size":
                    v = len(_pdf_bytes(i))
                elif "INT" in decl:
                    v = i
                elif "REAL" in decl:
                    v = 0.25 * i
                elif "BLOB" in decl:
                    v = bytes([i, 0, 255])
                else:
                    v = f"{name}-{i} தமிழ் 50% ok? it's"
                if v is None and not notnull:
                    continue
                cols.append(name)
                vals.append(v)
            conn.execute(f"INSERT INTO {t} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
        counts[t] = rows
    # AUTOINCREMENT high-water mark above max(id), as after a deleted row.
    conn.execute("UPDATE sqlite_sequence SET seq = seq + 7 WHERE name = 'documents'")
    conn.execute("COMMIT")
    problems = conn.execute("PRAGMA foreign_key_check").fetchall()
    conn.close()
    if problems:
        raise RuntimeError(f"fixture has FK problems: {problems[:5]}")
    return counts
