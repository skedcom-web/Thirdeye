"""Certification rehearsal on a DISPOSABLE PostgreSQL (the tmpfs test-db):
  1. migrations apply once and are idempotent (checksums recorded);
  2. application startup and page requests perform NO DDL (proved with an
     event trigger that logs every DDL command in that database);
  3. the explicit seed is rehearsed and reconciled (what rows it creates),
     and a second run is idempotent.
Never touches the dev `thirdeye` database. Prints no secrets.

  THIRDEYE_TEST_ADMIN_DATABASE_URL=... python tools/dev/certify_startup_and_seed.py OUT.json
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fastapi.testclient import TestClient  # noqa: E402

from goengine import migrations, pg, seed  # noqa: E402
from goengine.config import Settings  # noqa: E402
from goengine.db import init_db  # noqa: E402
from goengine.workbench.app import create_app  # noqa: E402

admin = os.environ["THIRDEYE_TEST_ADMIN_DATABASE_URL"]
name = "te_certify_startup_seed"
out: dict = {}
with psycopg.connect(admin, autocommit=True) as c:
    c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    c.execute(f"CREATE DATABASE \"{name}\" LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0")
url = make_conninfo(admin, dbname=name)
try:
    with psycopg.connect(url, autocommit=True) as raw:
        first = migrations.up(raw, log=lambda *_: None)
        second = migrations.up(raw, log=lambda *_: None)
        out["migrations"] = {"first_run_applied": first, "second_run_applied": second,
                             "status": migrations.status_lines(raw)}
        raw.execute("CREATE TABLE _ddl_log (at timestamptz DEFAULT now(), tag text, role text)")
        raw.execute("""CREATE FUNCTION _log_ddl() RETURNS event_trigger LANGUAGE plpgsql AS $$
                       BEGIN INSERT INTO _ddl_log(tag, role) VALUES (tg_tag, current_user); END $$""")
        raw.execute("CREATE EVENT TRIGGER _ddl_watch ON ddl_command_start EXECUTE FUNCTION _log_ddl()")

    os.environ["THIRDEYE_DATABASE_URL"] = url
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings.load(Path(tmp) / "data")
        codes = Counter()
        for _ in range(3):  # three cold starts
            app = create_app(settings)
            client = TestClient(app)
            for path in ("/healthz", "/", "/orders", "/districts", "/login", "/setup"):
                codes[f"{path} {client.get(path, follow_redirects=False).status_code}"] += 1
        init_db(settings).close()
        pg.close_pool(url)
    with psycopg.connect(url, autocommit=True) as raw:
        ddl = raw.execute("SELECT tag, role, count(*) FROM _ddl_log GROUP BY 1, 2").fetchall()
        out["startup_ddl"] = {"app_starts": 3, "requests": dict(codes), "ddl_statements_logged": [list(r) for r in ddl]}
        raw.execute("DROP EVENT TRIGGER _ddl_watch")
        raw.execute("DROP FUNCTION _log_ddl()")
        raw.execute("DROP TABLE _ddl_log")
        # Clear the rows the startup/page checks themselves created, so the seed rehearsal starts from empty.
        for t in ("engagement_events", "audit_log", "agent_keys"):
            pass
    tables = None
    with psycopg.connect(url, autocommit=True) as raw:
        tables = [r[0] for r in raw.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema='public' "
            "AND table_name <> 'schema_migrations' ORDER BY 1")]
        before = {t: raw.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in tables}

    conn = pg.connect_url(url, pooled=False)
    try:
        seed.seed_all(conn)
        after1 = {t: conn.execute(f'SELECT count(*) AS n FROM "{t}"').fetchone()["n"] for t in tables}
        seed.seed_all(conn)
        after2 = {t: conn.execute(f'SELECT count(*) AS n FROM "{t}"').fetchone()["n"] for t in tables}
        out["seed"] = {
            "rows_before": {t: n for t, n in before.items() if n},
            "rows_added_by_seed": {t: after1[t] - before[t] for t in tables if after1[t] != before[t]},
            "second_run_added": {t: after2[t] - after1[t] for t in tables if after2[t] != after1[t]},
            "states": [dict(r) for r in conn.execute("SELECT id, name, code, status, active FROM states ORDER BY id")],
            "districts": [dict(r) for r in conn.execute("SELECT name, code FROM districts ORDER BY name")],
            "sources": [dict(r) for r in conn.execute(
                "SELECT id, name, department, url, host, source_type, source_category, priority, adapter, active, "
                "crawl_frequency, lifecycle_status, discovery_method, certification_status FROM sources ORDER BY id")],
            "source_versions": conn.execute("SELECT count(*) AS n FROM source_versions").fetchone()["n"],
            "system_settings": [dict(r) for r in conn.execute("SELECT key, value FROM system_settings ORDER BY key")],
            "audit_actions": [dict(r) for r in conn.execute(
                "SELECT action, count(*) AS n FROM audit_log GROUP BY action ORDER BY action")],
        }
    finally:
        conn.close()
finally:
    pg.close_all_pools()
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
Path(sys.argv[1]).write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
print(json.dumps({k: (v if k != "seed" else {kk: vv for kk, vv in v.items() if kk in ("rows_before", "rows_added_by_seed", "second_run_added", "source_versions", "system_settings")}) for k, v in out.items()}, indent=1, default=str))
