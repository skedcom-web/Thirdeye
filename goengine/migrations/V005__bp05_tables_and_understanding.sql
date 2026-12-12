-- BP05: reconstructed tables (per extraction) and the order's understanding
-- (per record). Additive only; no existing row is changed.
--
-- Rollback (manual, after stopping the application):
--   DROP TABLE record_understanding;
--   DROP TABLE extraction_tables;
--   DELETE FROM schema_migrations WHERE version = 5;

CREATE TABLE extraction_tables (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    extraction_id    BIGINT NOT NULL REFERENCES extractions(id) ON DELETE CASCADE,
    page_number      INTEGER NOT NULL,
    table_index      INTEGER NOT NULL,
    structure        TEXT NOT NULL,
    detector_version TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    UNIQUE (extraction_id, page_number, table_index)
);

CREATE TABLE record_understanding (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id  BIGINT NOT NULL REFERENCES go_records(id) ON DELETE CASCADE,
    revision   TEXT NOT NULL,
    payload    TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX record_understanding_record ON record_understanding (record_id, id);
