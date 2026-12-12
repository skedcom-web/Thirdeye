-- BP03: semantic financial roles, relationship vocabulary, jurisdiction
-- conditions and a routing outcome. Additive: existing rows are not rewritten.
--
-- NOT backward compatible at startup: the BP02 application refuses to start
-- against a V003 database ("schema is newer than this code"). Going back to
-- BP02 code therefore needs the rollback below (tested on a copy).
--
-- NOT APPLIED to the pilot database without separate owner approval.
--
-- Rollback (no pre-existing data depends on these):
--   ALTER TABLE go_financial_entries DROP COLUMN role_type, DROP COLUMN funding_source;
--   ALTER TABLE go_references        DROP COLUMN relationship_type;
--   ALTER TABLE go_jurisdiction      DROP COLUMN conditions;
--   ALTER TABLE record_assessments   DROP COLUMN routing_outcome;
--   DELETE FROM schema_migrations WHERE version = 3;

ALTER TABLE go_financial_entries
    ADD COLUMN role_type      TEXT,
    ADD COLUMN funding_source TEXT,
    ADD CONSTRAINT go_financial_entries_role_type_check CHECK (role_type IS NULL OR role_type IN (
        'APPROVED_ALLOCATION', 'ESTIMATED_EXPENDITURE', 'PROPOSED_AMOUNT', 'RELEASED_AMOUNT', 'SANCTIONED_AMOUNT',
        'REVISED_ALLOCATION', 'UNIT_RATE', 'PER_BENEFICIARY_COST', 'SALARY_OR_REMUNERATION',
        'DELEGATED_FINANCIAL_POWER', 'REFERENCE_AMOUNT', 'OTHER', 'UNKNOWN'));

ALTER TABLE go_references
    ADD COLUMN relationship_type TEXT,
    ADD CONSTRAINT go_references_relationship_type_check CHECK (relationship_type IS NULL OR relationship_type IN (
        'REFERS_TO', 'AMENDS', 'CORRIGENDUM_TO', 'SUPERSEDES', 'REPLACES', 'IMPLEMENTS', 'EXTENDS',
        'PARENT_ORDER', 'UNKNOWN_RELATION'));

ALTER TABLE go_jurisdiction
    ADD COLUMN conditions TEXT NOT NULL DEFAULT '[]';   -- JSON [{districts[], condition_text, page}]

ALTER TABLE record_assessments
    ADD COLUMN routing_outcome TEXT,
    ADD CONSTRAINT record_assessments_routing_check CHECK (routing_outcome IS NULL OR routing_outcome IN (
        'READY_FOR_APPROVAL', 'NEEDS_REVIEW', 'QUARANTINED', 'NOT_A_GO'));
