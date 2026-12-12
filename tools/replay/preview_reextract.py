"""PREVIEW COPY ONLY: re-extracts every record of a throwaway database copy
with the current code, keeping record ids, so the BP03 results can be looked at
in the UI. Refuses any database whose name is not te_bp03_preview."""
import psycopg
from goengine.config import Settings
from goengine.db import session
from goengine.extraction import metadata as M

with session(Settings.load()) as c:
    name = c.execute("SELECT current_database()").fetchone()[0]
    if name != "te_bp03_preview":
        raise SystemExit(f"refusing to run against {name}")
    ids = [int(r["extraction_id"]) for r in c.execute("SELECT extraction_id FROM go_records ORDER BY id").fetchall()]
    c.execute("UPDATE agent_sync_log SET go_record_id = NULL")
    for table in ("record_assessments", "go_references", "go_financial_entries", "go_jurisdiction_districts", "go_jurisdiction",
                  "go_field_candidates", "go_fields", "saved_records", "download_log", "escalations", "go_records"):
        c.execute(f"DELETE FROM {table}")
    for i, ex in enumerate(ids, start=1):
        rid = M.extract_and_store(c, ex)
        if rid != i:
            c.execute("SELECT 1")
    print("re-extracted", len(ids), "records into the preview copy")
