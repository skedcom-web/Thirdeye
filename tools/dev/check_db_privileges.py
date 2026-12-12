"""Certification check: the app's database role can read/write data but can
never change the schema. Run inside the app container (it uses the app's own
THIRDEYE_DATABASE_URL; nothing secret is printed):

  docker compose -p thirdeye -f compose.yaml -f compose.local.yaml run --rm --no-deps \
      -v ./tools/dev:/checks:ro --entrypoint python app /checks/check_db_privileges.py
"""
import os
import sys

import psycopg

url = os.environ["THIRDEYE_DATABASE_URL"]
ok = True
with psycopg.connect(url, autocommit=True) as c:
    user = c.execute("select current_user").fetchone()[0]
    db = c.execute("select current_database()").fetchone()[0]
    ver = c.execute("show server_version").fetchone()[0]
    coll = c.execute("select datcollate from pg_database where datname = current_database()").fetchone()[0]
    print(f"role={user} database={db} server_version={ver} collation={coll}")
    for sql in ("CREATE TABLE privcheck_should_fail (x int)",
                "ALTER TABLE documents ADD COLUMN privcheck_should_fail int",
                "DROP TABLE audit_log",
                "CREATE FUNCTION privcheck() RETURNS int LANGUAGE sql AS 'select 1'"):
        try:
            c.execute(sql)
            print(f"UNEXPECTED (allowed): {sql}")
            ok = False
        except psycopg.Error as exc:
            print(f"refused as required: {sql.split(' (')[0]} -> {type(exc).__name__}")
    c.execute("INSERT INTO system_settings (key, value) VALUES ('privcheck', '1')")
    c.execute("DELETE FROM system_settings WHERE key = 'privcheck'")
    print("data read/write: ok")
sys.exit(0 if ok else 1)
