-- BP10 G3c: reviewed facts beside each order. Software proposes (the six fact
-- tables), people decide (fact_reviews). Additive only: no existing table,
-- column or row is changed.
--
-- BP10 G4b adds review_overrides to this same migration (V006 has not been
-- applied to any real database): the append-only record of a human exception,
-- made when a person with publish permission passes named blockers on purpose.
--
-- Design: Docs/modernisation/ThirdEye_BP10_G2_Design.md, section 4.
--
-- Rules the database itself enforces
--   * Every fact belongs to one record and that record's own extraction, on a
--     page that exists in it.
--   * A fact is never updated. A fact that has a review decision is never
--     deleted. fact_reviews is append-only, like audit_log.
--   * A review names a fact that exists, in the same record, and cannot be
--     written for a published order. A correction needs a page, the words and
--     a reason; a rejection needs a reason.
--
-- Rollback (manual, after stopping the application; the order matters):
--   DROP TABLE review_overrides, fact_reviews, procurement_reference_occurrences, procurement_references,
--              go_amount_facts, go_cost_lines, go_parties, go_places;
--   DROP FUNCTION te_fact_insert_check(), te_fact_no_update(), te_fact_delete_guard(),
--                 te_review_check(), te_override_check();
--   DELETE FROM schema_migrations WHERE version = 6;
-- fact_reviews and review_overrides have no delete permission, so drop them first as above.

-- ---------------------------------------------------------------------------
-- Guards shared by the fact tables
-- ---------------------------------------------------------------------------
CREATE FUNCTION te_fact_insert_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    rec_extraction BIGINT;
    pages INTEGER;
BEGIN
    SELECT r.extraction_id, e.page_count INTO rec_extraction, pages
      FROM go_records r JOIN extractions e ON e.id = r.extraction_id WHERE r.id = NEW.record_id;
    IF rec_extraction IS NULL THEN
        RAISE EXCEPTION 'fact refers to a record that does not exist' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.extraction_id <> rec_extraction THEN
        RAISE EXCEPTION 'a fact must come from its own record''s extraction' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.page_number > pages THEN
        RAISE EXCEPTION 'page % is beyond the document (% pages)', NEW.page_number, pages
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE FUNCTION te_fact_no_update() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% is append-only: a fact is never changed, a reviewer''s decision is stored beside it', TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE FUNCTION te_fact_delete_guard() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM fact_reviews WHERE fact_table = TG_TABLE_NAME AND fact_id = OLD.id) THEN
        RAISE EXCEPTION 'a fact with a review decision cannot be deleted' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN OLD;
END;
$$;

-- ---------------------------------------------------------------------------
-- Fact tables. Common columns first, then each table's own.
-- ---------------------------------------------------------------------------
CREATE TABLE procurement_references (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id      BIGINT NOT NULL REFERENCES go_records(id) ON DELETE CASCADE,
    extraction_id  BIGINT NOT NULL REFERENCES extractions(id),
    page_number    INTEGER NOT NULL CHECK (page_number >= 1),
    quote          TEXT NOT NULL CHECK (btrim(quote) <> ''),
    printed_text   TEXT NOT NULL CHECK (btrim(printed_text) <> ''),
    match_key      TEXT NOT NULL CHECK (btrim(match_key) <> ''),
    method         TEXT NOT NULL,
    method_version TEXT NOT NULL,
    confidence     DOUBLE PRECISION CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    origin         TEXT NOT NULL CHECK (origin IN ('extracted', 'human')),
    created_at     TEXT NOT NULL,
    created_by     TEXT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('TENDER', 'RATE_CONTRACT', 'LOA', 'PURCHASE_ORDER', 'WORK_ORDER', 'QUOTATION',
                                                 'PROPOSAL', 'LETTER', 'PROCEEDINGS', 'FINANCE_FILE', 'UNKNOWN')),
    kind_group     TEXT NOT NULL CHECK (kind_group IN ('PROCUREMENT', 'FILE')),
    prefix         TEXT, serial TEXT, groups TEXT, body TEXT, year TEXT, suffix TEXT,
    ref_date       TEXT,
    CHECK ((origin = 'human') = (confidence IS NULL)),
    UNIQUE (record_id, match_key, method_version)
);

CREATE TABLE procurement_reference_occurrences (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    reference_id   BIGINT NOT NULL REFERENCES procurement_references(id) ON DELETE CASCADE,
    page_number    INTEGER NOT NULL CHECK (page_number >= 1),
    quote          TEXT NOT NULL CHECK (btrim(quote) <> ''),
    printed_text   TEXT NOT NULL,
    described_as   TEXT,
    kind_suggested TEXT NOT NULL,
    date_printed   TEXT,
    created_at     TEXT NOT NULL,
    UNIQUE (reference_id, page_number, quote)
);

CREATE TABLE go_cost_lines (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id      BIGINT NOT NULL REFERENCES go_records(id) ON DELETE CASCADE,
    extraction_id  BIGINT NOT NULL REFERENCES extractions(id),
    page_number    INTEGER NOT NULL CHECK (page_number >= 1),
    quote          TEXT NOT NULL CHECK (btrim(quote) <> ''),
    printed_text   TEXT NOT NULL CHECK (btrim(printed_text) <> ''),
    match_key      TEXT NOT NULL CHECK (btrim(match_key) <> ''),
    method         TEXT NOT NULL,
    method_version TEXT NOT NULL,
    confidence     DOUBLE PRECISION CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    origin         TEXT NOT NULL CHECK (origin IN ('extracted', 'human')),
    created_at     TEXT NOT NULL,
    created_by     TEXT NOT NULL,
    table_page     INTEGER NOT NULL CHECK (table_page >= 1),
    table_index    INTEGER NOT NULL CHECK (table_index >= 0),
    row_index      INTEGER NOT NULL CHECK (row_index >= 0),
    row_kind       TEXT NOT NULL CHECK (row_kind IN ('ITEM', 'SUBTOTAL', 'TOTAL')),
    description    TEXT,
    quantity       NUMERIC(20, 4),
    unit           TEXT,
    unit_price     NUMERIC(24, 4),
    tax_basis      TEXT,
    line_total     NUMERIC(24, 4),
    cells          TEXT NOT NULL,
    check_result   TEXT CHECK (check_result IS NULL OR check_result IN ('agrees', 'rounding difference', 'mismatch', 'cannot check')),
    CHECK ((origin = 'human') = (confidence IS NULL)),
    UNIQUE (record_id, match_key, method_version)
);

CREATE TABLE go_amount_facts (
    id                 BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id          BIGINT NOT NULL REFERENCES go_records(id) ON DELETE CASCADE,
    extraction_id      BIGINT NOT NULL REFERENCES extractions(id),
    page_number        INTEGER NOT NULL CHECK (page_number >= 1),
    quote              TEXT NOT NULL CHECK (btrim(quote) <> ''),
    printed_text       TEXT NOT NULL CHECK (btrim(printed_text) <> ''),
    match_key          TEXT NOT NULL CHECK (btrim(match_key) <> ''),
    method             TEXT NOT NULL,
    method_version     TEXT NOT NULL,
    confidence         DOUBLE PRECISION CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    origin             TEXT NOT NULL CHECK (origin IN ('extracted', 'human')),
    created_at         TEXT NOT NULL,
    created_by         TEXT NOT NULL,
    amount_type        TEXT NOT NULL CHECK (amount_type IN (
        'SANCTION', 'EARMARK', 'ESTIMATE', 'PROPOSED', 'ANNOUNCED', 'CENTRAL_APPROVAL', 'STATE_SHARE', 'CENTRAL_SHARE',
        'UNIT_PRICE', 'TAX', 'TENDER_VALUE', 'ORDER_VALUE', 'RELEASE', 'PAYMENT', 'REMUNERATION', 'DELEGATED_LIMIT',
        'DEPOSIT', 'OTHER', 'UNCLASSIFIED')),
    value_rupees       NUMERIC(20, 2) NOT NULL CHECK (value_rupees >= 0),
    unit_as_printed    TEXT,
    stage              TEXT,
    subject            TEXT,
    cost_line_id       BIGINT REFERENCES go_cost_lines(id),
    financial_entry_id BIGINT REFERENCES go_financial_entries(id),
    CHECK ((origin = 'human') = (confidence IS NULL)),
    UNIQUE (record_id, match_key, method_version)
);

CREATE TABLE go_parties (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id      BIGINT NOT NULL REFERENCES go_records(id) ON DELETE CASCADE,
    extraction_id  BIGINT NOT NULL REFERENCES extractions(id),
    page_number    INTEGER NOT NULL CHECK (page_number >= 1),
    quote          TEXT NOT NULL CHECK (btrim(quote) <> ''),
    printed_text   TEXT NOT NULL CHECK (btrim(printed_text) <> ''),
    match_key      TEXT NOT NULL CHECK (btrim(match_key) <> ''),
    method         TEXT NOT NULL,
    method_version TEXT NOT NULL,
    confidence     DOUBLE PRECISION CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    origin         TEXT NOT NULL CHECK (origin IN ('extracted', 'human')),
    created_at     TEXT NOT NULL,
    created_by     TEXT NOT NULL,
    name           TEXT NOT NULL CHECK (btrim(name) <> ''),
    role           TEXT NOT NULL CHECK (role IN ('SANCTIONING_DEPARTMENT', 'PROJECT_BODY', 'BUYER', 'OPERATOR',
                                                  'BENEFICIARY_ORGANISATION', 'REGISTRATION_OFFICE', 'IMPLEMENTING_BODY', 'NAMED_FIRM')),
    role_words     TEXT,
    CHECK ((origin = 'human') = (confidence IS NULL)),
    UNIQUE (record_id, match_key, method_version)
);

CREATE TABLE go_places (
    id               BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id        BIGINT NOT NULL REFERENCES go_records(id) ON DELETE CASCADE,
    extraction_id    BIGINT NOT NULL REFERENCES extractions(id),
    page_number      INTEGER NOT NULL CHECK (page_number >= 1),
    quote            TEXT NOT NULL CHECK (btrim(quote) <> ''),
    printed_text     TEXT NOT NULL CHECK (btrim(printed_text) <> ''),
    match_key        TEXT NOT NULL CHECK (btrim(match_key) <> ''),
    method           TEXT NOT NULL,
    method_version   TEXT NOT NULL,
    confidence       DOUBLE PRECISION CHECK (confidence IS NULL OR (confidence >= 0 AND confidence <= 1)),
    origin           TEXT NOT NULL CHECK (origin IN ('extracted', 'human')),
    created_at       TEXT NOT NULL,
    created_by       TEXT NOT NULL,
    name             TEXT NOT NULL CHECK (btrim(name) <> ''),
    district_printed TEXT,
    place_role       TEXT NOT NULL CHECK (place_role IN ('DEPLOYMENT', 'APPLICABILITY', 'REGISTRATION', 'OFFICE', 'MENTIONED')),
    role_words       TEXT,
    CHECK ((origin = 'human') = (confidence IS NULL)),
    UNIQUE (record_id, match_key, method_version)
);

-- ---------------------------------------------------------------------------
-- Human decisions. One row per decision; the latest row of a fact is its state,
-- earlier rows stay. The software's value is never overwritten.
-- ---------------------------------------------------------------------------
CREATE TABLE fact_reviews (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id   BIGINT NOT NULL REFERENCES go_records(id),
    fact_table  TEXT NOT NULL CHECK (fact_table IN ('procurement_references', 'go_amount_facts', 'go_cost_lines',
                                                    'go_parties', 'go_places')),
    fact_id     BIGINT NOT NULL,
    decision    TEXT NOT NULL CHECK (decision IN ('CONFIRMED', 'CORRECTED', 'REJECTED')),
    corrected   TEXT,
    page_number INTEGER CHECK (page_number IS NULL OR page_number >= 1),
    quote       TEXT,
    reviewer    TEXT NOT NULL CHECK (btrim(reviewer) <> ''),
    reviewed_at TEXT NOT NULL,
    note        TEXT,
    seen_value  TEXT NOT NULL,
    CHECK (decision <> 'CORRECTED' OR (corrected IS NOT NULL AND page_number IS NOT NULL
                                       AND btrim(coalesce(quote, '')) <> '' AND btrim(coalesce(note, '')) <> '')),
    CHECK (decision <> 'REJECTED' OR btrim(coalesce(note, '')) <> ''),
    CHECK (decision = 'CORRECTED' OR corrected IS NULL)
);

CREATE INDEX fact_reviews_fact ON fact_reviews (fact_table, fact_id, id);
CREATE INDEX fact_reviews_record ON fact_reviews (record_id, id);

CREATE FUNCTION te_review_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    owner BIGINT;
    pages INTEGER;
    published TEXT;
BEGIN
    -- fact_id points at one of five tables, so no foreign key can say so: the
    -- same check is made here, in the writing transaction.
    EXECUTE format('SELECT record_id FROM %I WHERE id = $1', NEW.fact_table) INTO owner USING NEW.fact_id;
    IF owner IS NULL THEN
        RAISE EXCEPTION 'there is no fact % in %', NEW.fact_id, NEW.fact_table USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF owner <> NEW.record_id THEN
        RAISE EXCEPTION 'that fact belongs to another record' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    SELECT r.publication_status, e.page_count INTO published, pages
      FROM go_records r JOIN extractions e ON e.id = r.extraction_id WHERE r.id = NEW.record_id;
    IF published = 'published' THEN
        RAISE EXCEPTION 'a published order''s facts cannot be reviewed; withdraw it first' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.page_number IS NOT NULL AND NEW.page_number > pages THEN
        RAISE EXCEPTION 'page % is beyond the document (% pages)', NEW.page_number, pages USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER fact_reviews_check BEFORE INSERT ON fact_reviews
    FOR EACH ROW EXECUTE FUNCTION te_review_check();
CREATE TRIGGER fact_reviews_no_update BEFORE UPDATE ON fact_reviews
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('fact_reviews is append-only');
CREATE TRIGGER fact_reviews_no_delete BEFORE DELETE ON fact_reviews
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('fact_reviews is append-only');

-- ---------------------------------------------------------------------------
-- Human exceptions (BP10 G4b). One row each time a person passes named blockers.
-- Append-only. It never changes a fact or a field: it records who decided to go
-- on in spite of which findings, why, and the values they were looking at.
-- ---------------------------------------------------------------------------
CREATE TABLE review_overrides (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    record_id         BIGINT NOT NULL REFERENCES go_records(id),
    revision_id       BIGINT REFERENCES go_record_revisions(id),
    overridden_by     TEXT NOT NULL CHECK (btrim(overridden_by) <> ''),
    overridden_at     TEXT NOT NULL,
    reason            TEXT NOT NULL CHECK (btrim(reason) <> ''),
    selected_blockers TEXT NOT NULL CHECK (selected_blockers <> '[]'),
    original_blockers TEXT NOT NULL,
    original_warnings TEXT NOT NULL,
    evidence_page     INTEGER CHECK (evidence_page IS NULL OR evidence_page >= 1),
    evidence_quote    TEXT,
    values_fingerprint TEXT NOT NULL CHECK (btrim(values_fingerprint) <> ''),
    decision          TEXT NOT NULL CHECK (decision = 'OVERRIDDEN'),
    confirmed_human_exception BOOLEAN NOT NULL CHECK (confirmed_human_exception),
    audit_id          BIGINT NOT NULL REFERENCES audit_log(id),
    CHECK (evidence_quote IS NULL OR (evidence_page IS NOT NULL AND btrim(evidence_quote) <> ''))
);

CREATE INDEX review_overrides_record ON review_overrides (record_id, id);
CREATE INDEX review_overrides_revision ON review_overrides (revision_id) WHERE revision_id IS NOT NULL;

CREATE FUNCTION te_override_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    published TEXT;
    pages INTEGER;
BEGIN
    SELECT r.publication_status, e.page_count INTO published, pages
      FROM go_records r JOIN extractions e ON e.id = r.extraction_id WHERE r.id = NEW.record_id;
    IF published IS NULL THEN
        RAISE EXCEPTION 'an override refers to a record that does not exist' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    -- A published order is changed only through a revision, which names itself.
    IF published = 'published' AND NEW.revision_id IS NULL THEN
        RAISE EXCEPTION 'a published order cannot be overridden; withdraw it first' USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.evidence_page IS NOT NULL AND NEW.evidence_page > pages THEN
        RAISE EXCEPTION 'page % is beyond the document (% pages)', NEW.evidence_page, pages USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER review_overrides_check BEFORE INSERT ON review_overrides
    FOR EACH ROW EXECUTE FUNCTION te_override_check();
CREATE TRIGGER review_overrides_no_update BEFORE UPDATE ON review_overrides
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('review_overrides is append-only');
CREATE TRIGGER review_overrides_no_delete BEFORE DELETE ON review_overrides
    FOR EACH ROW EXECUTE FUNCTION te_raise_immutable('review_overrides is append-only');

-- ---------------------------------------------------------------------------
-- Attach the guards to every fact table
-- ---------------------------------------------------------------------------
CREATE TRIGGER procurement_references_insert BEFORE INSERT ON procurement_references FOR EACH ROW EXECUTE FUNCTION te_fact_insert_check();
CREATE TRIGGER procurement_references_no_update BEFORE UPDATE ON procurement_references FOR EACH ROW EXECUTE FUNCTION te_fact_no_update();
CREATE TRIGGER procurement_references_delete BEFORE DELETE ON procurement_references FOR EACH ROW EXECUTE FUNCTION te_fact_delete_guard();
CREATE INDEX procurement_references_record ON procurement_references (record_id);
CREATE TRIGGER go_amount_facts_insert BEFORE INSERT ON go_amount_facts FOR EACH ROW EXECUTE FUNCTION te_fact_insert_check();
CREATE TRIGGER go_amount_facts_no_update BEFORE UPDATE ON go_amount_facts FOR EACH ROW EXECUTE FUNCTION te_fact_no_update();
CREATE TRIGGER go_amount_facts_delete BEFORE DELETE ON go_amount_facts FOR EACH ROW EXECUTE FUNCTION te_fact_delete_guard();
CREATE INDEX go_amount_facts_record ON go_amount_facts (record_id);
CREATE TRIGGER go_cost_lines_insert BEFORE INSERT ON go_cost_lines FOR EACH ROW EXECUTE FUNCTION te_fact_insert_check();
CREATE TRIGGER go_cost_lines_no_update BEFORE UPDATE ON go_cost_lines FOR EACH ROW EXECUTE FUNCTION te_fact_no_update();
CREATE TRIGGER go_cost_lines_delete BEFORE DELETE ON go_cost_lines FOR EACH ROW EXECUTE FUNCTION te_fact_delete_guard();
CREATE INDEX go_cost_lines_record ON go_cost_lines (record_id);
CREATE TRIGGER go_parties_insert BEFORE INSERT ON go_parties FOR EACH ROW EXECUTE FUNCTION te_fact_insert_check();
CREATE TRIGGER go_parties_no_update BEFORE UPDATE ON go_parties FOR EACH ROW EXECUTE FUNCTION te_fact_no_update();
CREATE TRIGGER go_parties_delete BEFORE DELETE ON go_parties FOR EACH ROW EXECUTE FUNCTION te_fact_delete_guard();
CREATE INDEX go_parties_record ON go_parties (record_id);
CREATE TRIGGER go_places_insert BEFORE INSERT ON go_places FOR EACH ROW EXECUTE FUNCTION te_fact_insert_check();
CREATE TRIGGER go_places_no_update BEFORE UPDATE ON go_places FOR EACH ROW EXECUTE FUNCTION te_fact_no_update();
CREATE TRIGGER go_places_delete BEFORE DELETE ON go_places FOR EACH ROW EXECUTE FUNCTION te_fact_delete_guard();
CREATE INDEX go_places_record ON go_places (record_id);

CREATE TRIGGER procurement_reference_occurrences_no_update BEFORE UPDATE ON procurement_reference_occurrences
    FOR EACH ROW EXECUTE FUNCTION te_fact_no_update();
CREATE INDEX procurement_references_key ON procurement_references (match_key);
CREATE INDEX procurement_reference_occurrences_reference ON procurement_reference_occurrences (reference_id);
