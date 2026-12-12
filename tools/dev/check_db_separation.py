"""Certification check: a role may connect only to its own database.
Run inside a container that has THIRDEYE_DATABASE_URL for the role under
test; prints no secrets.

  app role:   ... run --rm --no-deps -v ./tools/dev:/checks:ro --entrypoint python app   /checks/check_db_separation.py thirdeye_agent
  agent role: ... run --rm --no-deps -v ./tools/dev:/checks:ro --entrypoint python agent /checks/check_db_separation.py thirdeye
"""
import os
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict, make_conninfo

other = sys.argv[1]
url = os.environ["THIRDEYE_DATABASE_URL"]
info = conninfo_to_dict(url)
with psycopg.connect(url) as c:
    print(f"role={c.execute('select current_user').fetchone()[0]} own_database={info.get('dbname')}: connect ok")
try:
    with psycopg.connect(make_conninfo(url, dbname=other), connect_timeout=5):
        print(f"UNEXPECTED: connected to {other}")
        sys.exit(1)
except psycopg.OperationalError as exc:
    reason = "permission denied" if "permission denied" in str(exc) else type(exc).__name__
    print(f"connect to {other}: refused as required ({reason})")
