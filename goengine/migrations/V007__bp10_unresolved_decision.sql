-- BP10 G6: a reviewer may record that a fact cannot be decided yet.
-- UNRESOLVED is a decision like the others (append-only, latest wins) and needs
-- a reason. It never carries a corrected value (the existing check says so).
-- No table, column, trigger, grant or row changes.
--
-- Rollback (manual, after stopping the application, and only while no
-- UNRESOLVED row exists: with one, the database refuses the old rule, and
-- decisions cannot be deleted). Run in one transaction:
--   ALTER TABLE fact_reviews DROP CONSTRAINT fact_reviews_unresolved_reason;
--   ALTER TABLE fact_reviews DROP CONSTRAINT fact_reviews_decision_check;
--   ALTER TABLE fact_reviews ADD CONSTRAINT fact_reviews_decision_check
--       CHECK (decision IN ('CONFIRMED', 'CORRECTED', 'REJECTED'));
--   DELETE FROM schema_migrations WHERE version = 7;

ALTER TABLE fact_reviews DROP CONSTRAINT fact_reviews_decision_check;
ALTER TABLE fact_reviews ADD CONSTRAINT fact_reviews_decision_check
    CHECK (decision IN ('CONFIRMED', 'CORRECTED', 'REJECTED', 'UNRESOLVED'));
ALTER TABLE fact_reviews ADD CONSTRAINT fact_reviews_unresolved_reason
    CHECK (decision <> 'UNRESOLVED' OR btrim(coalesce(note, '')) <> '');
