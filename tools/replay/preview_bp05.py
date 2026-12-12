"""PREVIEW COPY ONLY: reads the tables from each stored PDF, then re-extracts
every record of a throwaway database copy with the current code, keeping record
ids. Refuses any database whose name is not te_bp05_preview."""
import tempfile
from pathlib import Path

from goengine.config import Settings
from goengine.db import session
from goengine.extraction import metadata as M
from goengine.extraction import tables as T

with session(Settings.load()) as c:
    name = c.execute("SELECT current_database()").fetchone()[0]
    if name != "te_bp05_preview":
        raise SystemExit(f"refusing to run against {name}")
    old = c.execute("SELECT extraction_id, document_id FROM go_records ORDER BY id").fetchall()
    found = 0
    for r in old:
        blob = c.execute("SELECT data FROM document_blobs WHERE document_id = ?", (r["document_id"],)).fetchone()
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "order.pdf"
            pdf.write_bytes(bytes(blob["data"]))
            found += T.apply_to_extraction(c, int(r["extraction_id"]), pdf)
    c.execute("UPDATE agent_sync_log SET go_record_id = NULL")
    for table in ("record_understanding", "record_assessments", "go_references", "go_financial_entries", "go_jurisdiction_districts",
                  "go_jurisdiction", "go_field_candidates", "go_fields", "saved_records", "download_log", "escalations", "go_records"):
        c.execute(f"DELETE FROM {table}")
    for r in old:
        M.extract_and_store(c, int(r["extraction_id"]))
    print("tables", found, "re-extracted", len(old), "records into the preview copy")
