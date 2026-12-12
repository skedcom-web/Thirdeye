-- BP04: structured details and relationships of each financial fact (unit
-- basis, quantity, scope, context, complete sentence, relationships).
-- Additive. Requires V003. NOT APPLIED to the pilot database.
-- Like V003, not startup-compatible with older code.
-- Rollback:
--   ALTER TABLE go_financial_entries DROP COLUMN details;
--   DELETE FROM schema_migrations WHERE version = 4;

ALTER TABLE go_financial_entries
    ADD COLUMN details TEXT NOT NULL DEFAULT '{}';
