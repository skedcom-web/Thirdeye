-- Automated, exception-based governance: a versioned automation policy, the
-- record of each fact the policy accepted, and recoverable publication batches.
-- Additive only: no existing table, column, row, trigger or grant is changed.
--
-- Rules the database itself enforces
--   * A policy is never changed or deleted: each change is a new version row,
--     made by a named person with a reason. The latest row is the policy in force.
--     With no row at all, nothing is automated (the behaviour before V008).
--   * An automatic acceptance is never changed or deleted. It names the fact,
--     its own record and extraction, the policy version, the criterion met and
--     the system actor. It is not a fact_reviews row: a person's decision stays a
--     person's decision, and it always wins.
--   * A fact with an automatic acceptance cannot be deleted (as with a review).
--   * Facts of a published order cannot be accepted (as with a review).
--   * A publication batch item ends in one outcome only once.
--
-- Rollback (manual, after stopping the application; only while no
-- acceptance or batch row is needed, since they have no delete permission):
--   DROP TABLE publication_batch_items, publication_batches, fact_acceptances, automation_policies;
--   DROP FUNCTION te_acceptance_check(), te_batch_item_once();
--   CREATE OR REPLACE FUNCTION te_fact_delete_guard() ... (the V006 body);
--   DROP INDEX IF EXISTS go_fields_record_field_current;
--   DELETE FROM schema_migrations WHERE version = 8;

-- ---------------------------------------------------------------------------
-- The automation policy, versioned.
-- ---------------------------------------------------------------------------
CREATE TABLE automation_policies (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    policy_key  TEXT NOT NULL CHECK (btrim(policy_key) <> ''),
    version     INTEGER NOT NULL CHECK (version >= 1),
    settings    TEXT NOT NULL CHECK (btrim(settings) <> ''),
    created_by  TEXT NOT NULL CHECK (btrim(created_by) <> ''),
    created_at  TEXT NOT NULL,
    reason      TEXT NOT NULL CHECK (btrim(reason) <> ''),
    audit_id    BIGINT NOT NULL REFERENCES audit_log(id),
    UNIQUE (policy_key, version)
);

CREATE TRIGGER automation_policies_no_update BEFORE UPDATE ON automation_policies
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('automation_policies is append-only: a change is a new version');
CREATE TRIGGER automation_policies_no_delete BEFORE DELETE ON automation_policies
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('automation_policies is append-only');

-- ---------------------------------------------------------------------------
-- Facts accepted automatically under the policy.
-- ---------------------------------------------------------------------------
CREATE TABLE fact_acceptances (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id        BIGINT NOT NULL REFERENCES go_records(id),
    fact_table       TEXT NOT NULL CHECK (fact_table IN ('procurement_references', 'go_amount_facts', 'go_cost_lines',
                                                         'go_parties', 'go_places')),
    fact_id          BIGINT NOT NULL,
    extraction_id    BIGINT NOT NULL REFERENCES extractions(id),
    reader_version   TEXT NOT NULL CHECK (btrim(reader_version) <> ''),
    document_id      BIGINT NOT NULL REFERENCES documents(id),
    document_sha256  TEXT NOT NULL CHECK (btrim(document_sha256) <> ''),
    page_number      INTEGER NOT NULL CHECK (page_number >= 1),
    evidence         TEXT NOT NULL CHECK (btrim(evidence) <> ''),
    criterion        TEXT NOT NULL CHECK (btrim(criterion) <> ''),
    validation       TEXT NOT NULL CHECK (btrim(validation) <> ''),
    policy_id        BIGINT NOT NULL REFERENCES automation_policies(id),
    actor            TEXT NOT NULL CHECK (actor LIKE 'system:%'),
    accepted_at      TEXT NOT NULL,
    audit_id         BIGINT NOT NULL REFERENCES audit_log(id),
    UNIQUE (fact_table, fact_id)
);

CREATE INDEX fact_acceptances_record ON fact_acceptances (record_id, id);

CREATE FUNCTION te_acceptance_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    owner BIGINT;
    owner_extraction BIGINT;
    published TEXT;
    pages INTEGER;
    doc BIGINT;
    sha TEXT;
BEGIN
    EXECUTE format('SELECT record_id, extraction_id FROM %I WHERE id = $1', NEW.fact_table)
        INTO owner, owner_extraction USING NEW.fact_id;
    IF owner IS NULL THEN
        RAISE EXCEPTION 'there is no fact % in %', NEW.fact_id, NEW.fact_table USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF owner <> NEW.record_id OR owner_extraction <> NEW.extraction_id THEN
        RAISE EXCEPTION 'an acceptance must name the fact''s own record and extraction' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT r.publication_status, e.page_count, r.document_id, d.sha256 INTO published, pages, doc, sha
      FROM go_records r JOIN extractions e ON e.id = r.extraction_id JOIN documents d ON d.id = r.document_id
     WHERE r.id = NEW.record_id;
    IF published = 'published' THEN
        RAISE EXCEPTION 'a published order''s facts cannot be accepted; withdraw it first' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.document_id <> doc OR NEW.document_sha256 <> sha THEN
        RAISE EXCEPTION 'an acceptance must name the record''s own document and its stored SHA-256' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.page_number > pages THEN
        RAISE EXCEPTION 'page % is beyond the document (% pages)', NEW.page_number, pages USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER fact_acceptances_check BEFORE INSERT ON fact_acceptances
    FOR EACH ROW EXECUTE FUNCTION te_acceptance_check();
CREATE TRIGGER fact_acceptances_no_update BEFORE UPDATE ON fact_acceptances
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('fact_acceptances is append-only');
CREATE TRIGGER fact_acceptances_no_delete BEFORE DELETE ON fact_acceptances
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('fact_acceptances is append-only');

-- A fact that was accepted, like one that was reviewed, is never deleted.
CREATE OR REPLACE FUNCTION te_fact_delete_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM fact_reviews WHERE fact_table = TG_TABLE_NAME AND fact_id = OLD.id) THEN
        RAISE EXCEPTION 'a fact with a review decision cannot be deleted' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM fact_acceptances WHERE fact_table = TG_TABLE_NAME AND fact_id = OLD.id) THEN
        RAISE EXCEPTION 'a fact with an automatic acceptance cannot be deleted' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN OLD;
END;
$$;

-- ---------------------------------------------------------------------------
-- Publication batches: one authorised action over many records, each record
-- processed and recorded on its own, resumable after an interruption.
-- ---------------------------------------------------------------------------
CREATE TABLE publication_batches (
    id            BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    requested_by  TEXT NOT NULL CHECK (btrim(requested_by) <> ''),
    requested_at  TEXT NOT NULL,
    selection     TEXT NOT NULL,
    note          TEXT,
    status        TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'finished')),
    finished_at   TEXT
);

CREATE TABLE publication_batch_items (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id    BIGINT NOT NULL REFERENCES publication_batches(id),
    record_id   BIGINT NOT NULL REFERENCES go_records(id),
    outcome     TEXT NOT NULL DEFAULT 'waiting'
                CHECK (outcome IN ('waiting', 'published', 'already_published', 'not_eligible', 'failed')),
    reason      TEXT,
    audit_id    BIGINT REFERENCES audit_log(id),
    done_at     TEXT,
    UNIQUE (batch_id, record_id)
);

CREATE INDEX publication_batch_items_waiting ON publication_batch_items (batch_id, id) WHERE outcome = 'waiting';

CREATE FUNCTION te_batch_item_once() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.outcome <> 'waiting' THEN
        RAISE EXCEPTION 'a batch item''s outcome is recorded once' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.batch_id <> OLD.batch_id OR NEW.record_id <> OLD.record_id THEN
        RAISE EXCEPTION 'a batch item cannot move' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER publication_batch_items_once BEFORE UPDATE ON publication_batch_items
    FOR EACH ROW EXECUTE FUNCTION te_batch_item_once();
CREATE TRIGGER publication_batch_items_no_delete BEFORE DELETE ON publication_batch_items
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('publication_batch_items are kept');
CREATE TRIGGER publication_batches_no_delete BEFORE DELETE ON publication_batches
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('publication_batches are kept');

-- Filtering and paging over thousands of records reads current field values.
CREATE INDEX IF NOT EXISTS go_fields_record_field_current ON go_fields (record_id, field_name) WHERE superseded_by IS NULL;
