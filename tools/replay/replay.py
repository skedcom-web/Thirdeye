"""Isolated replay of the real extraction/assessment pipeline over the corpus.

Creates a throwaway database on a DISPOSABLE PostgreSQL server (the compose
test-db), applies the code's own migrations, loads the corpus' stored page
text and runs metadata extraction + structured persistence + assessment.
Never connects to the development database.

  THIRDEYE_TEST_ADMIN_DATABASE_URL=... python replay.py <corpus_dir> <out.json>
"""
import json, os, sys, time, uuid
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

from goengine import assessment, migrations, pg, registry, seed
from goengine.db import utcnow
from goengine.extraction import metadata as M
from goengine.extraction import tables as T


def rows(conn, sql, *a):
    return [dict(r) for r in conn.execute(sql, a).fetchall()]


def main(corpus: str, out: str) -> None:
    admin = os.environ["THIRDEYE_TEST_ADMIN_DATABASE_URL"]
    if "test-db" not in admin:
        raise SystemExit("replay refuses to run against anything but the disposable test-db")
    name = f"te_replay_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    url = make_conninfo(admin, dbname=name)
    try:
        with psycopg.connect(url, autocommit=True) as raw:
            migrations.up(raw, log=lambda *_: None)
        conn = pg.connect_url(url, pooled=False)
        seed.seed_defaults(conn)
        source = registry.add_source(conn, name="replay", department="Health and Family Welfare",
                                     url="https://www.tn.gov.in/go.php?replay=1", source_type="department_site")
        docs = json.loads((Path(corpus) / "corpus.json").read_text(encoding="utf-8"))
        tables_file = Path(corpus) / "tables.json"
        tables = json.loads(tables_file.read_text(encoding="utf-8")) if tables_file.is_file() else {}
        result = {}
        for d in docs:
            now = utcnow()
            disc = conn.execute("INSERT INTO discovered_documents (source_id, url, discovered_at, last_seen_at) VALUES (?, ?, ?, ?)",
                                (source, d["source_url"], now, now)).lastrowid
            doc = conn.execute(
                "INSERT INTO documents (discovered_id, source_id, source_url, file_name, stored_path, sha256, byte_size, downloaded_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (disc, source, d["source_url"], d["file_name"], d["stored_path"], d["sha256"], d["byte_size"], now)).lastrowid
            chars = sum(len(p["text"]) for p in d["pages"])
            ex = conn.execute("INSERT INTO extractions (document_id, backend, page_count, char_count, confidence, extracted_at)"
                              " VALUES (?, 'replay', ?, ?, 0.9, ?)", (doc, len(d["pages"]), chars, now)).lastrowid
            for p in d["pages"]:
                conn.execute("INSERT INTO extraction_pages (extraction_id, page_number, text, char_count) VALUES (?, ?, ?, ?)",
                             (ex, p["page"], p["text"], len(p["text"])))
            if tables.get(str(d["id"])):
                T.store(conn, int(ex), tables[str(d["id"])])
            t = time.perf_counter()
            rid = M.extract_and_store(conn, int(ex))
            ms = (time.perf_counter() - t) * 1000
            t = time.perf_counter()
            assessed = assessment.current(conn, rid)
            assess_ms = (time.perf_counter() - t) * 1000
            entry = {"ms": round(ms, 1), "assess_ms": round(assess_ms, 1), "pages": len(d["pages"]),
                     "fields": rows(conn, "SELECT * FROM go_fields WHERE record_id = ? AND superseded_by IS NULL", rid),
                     "jurisdiction": rows(conn, "SELECT * FROM go_jurisdiction WHERE record_id = ?", rid),
                     "districts": rows(conn, "SELECT jd.* FROM go_jurisdiction_districts jd JOIN go_jurisdiction j ON j.id = jd.jurisdiction_id WHERE j.record_id = ? ORDER BY jd.id", rid),
                     "financial": rows(conn, "SELECT * FROM go_financial_entries WHERE record_id = ? ORDER BY id", rid),
                     "references": rows(conn, "SELECT * FROM go_references WHERE record_id = ? ORDER BY id", rid),
                     "assessment": assessed,
                     "understanding": json.loads(rows(conn, "SELECT payload FROM record_understanding WHERE record_id = ? ORDER BY id DESC LIMIT 1", rid)[0]["payload"])}
            result[str(d["id"])] = entry
        conn.close()
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    Path(out).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    import resource

    usage = resource.getrusage(resource.RUSAGE_SELF)
    stats = {"extract_persist_assess_ms": round(sum(v["ms"] for v in result.values()), 1),
             "assess_only_ms": round(sum(v["assess_ms"] for v in result.values()), 1),
             "peak_rss_mb": round(usage.ru_maxrss / 1024, 1), "cpu_s": round(usage.ru_utime + usage.ru_stime, 2)}
    Path(out).with_suffix(".stats.json").write_text(json.dumps(stats), encoding="utf-8")
    print("replayed", len(result), "documents;", stats)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
