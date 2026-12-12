-- The Third Eye schema exactly as the SQLite/Turso-era init_db() left it
-- (sqlite_master text, all historical ALTER TABLE columns included).
-- Used only to build disposable Turso-shaped fixtures for migrator tests.

CREATE TABLE sources (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    name                TEXT    NOT NULL UNIQUE,
    department          TEXT    NOT NULL,
    url                 TEXT    NOT NULL,
    -- Host allowlist check happens at insert time in registry.py; stored so an
    -- auditor can see exactly which host was approved for this source.
    host                TEXT    NOT NULL,
    source_type         TEXT    NOT NULL,     -- go_portal | gazette | department_site
    adapter             TEXT    NOT NULL DEFAULT 'generic_links',
    active              INTEGER NOT NULL DEFAULT 1,
    crawl_frequency     TEXT    NOT NULL DEFAULT 'daily',  -- hourly|daily|weekly|manual
    last_crawl_at       TEXT,
    last_crawl_status   TEXT,
    notes               TEXT,
    created_at          TEXT    NOT NULL, certification_status TEXT NOT NULL DEFAULT 'PENDING', certification_date TEXT, last_crawl_success_at TEXT, last_crawl_failure_at TEXT, state_id INTEGER REFERENCES states(id), district_id INTEGER REFERENCES districts(id), discovery_method TEXT, lifecycle_status TEXT NOT NULL DEFAULT 'NEW', current_version INTEGER NOT NULL DEFAULT 1, priority TEXT NOT NULL DEFAULT 'Medium', source_category TEXT, ssl_verification_enabled INTEGER NOT NULL DEFAULT 1, allow_ssl_fallback INTEGER NOT NULL DEFAULT 0,
    CHECK (source_type IN ('go_portal', 'gazette', 'department_site')),
    CHECK (crawl_frequency IN ('hourly', 'daily', 'weekly', 'manual')),
    CHECK (active IN (0, 1))
);

CREATE TABLE crawl_runs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id           INTEGER NOT NULL REFERENCES sources(id),
    started_at          TEXT    NOT NULL,
    finished_at         TEXT,
    status              TEXT    NOT NULL,     -- running | ok | error
    pages_fetched       INTEGER NOT NULL DEFAULT 0,
    links_seen          INTEGER NOT NULL DEFAULT 0,
    new_documents       INTEGER NOT NULL DEFAULT 0,
    duplicate_documents INTEGER NOT NULL DEFAULT 0,
    error               TEXT
, pages_visited INTEGER NOT NULL DEFAULT 0, dept_pages_found INTEGER NOT NULL DEFAULT 0, go_listings_found INTEGER NOT NULL DEFAULT 0, doc_pages_found INTEGER NOT NULL DEFAULT 0, doc_links_found INTEGER NOT NULL DEFAULT 0, pdf_links_found INTEGER NOT NULL DEFAULT 0, downloaded_count INTEGER NOT NULL DEFAULT 0, parsed_count INTEGER NOT NULL DEFAULT 0, ocr_count INTEGER NOT NULL DEFAULT 0, parser_failures INTEGER NOT NULL DEFAULT 0, download_failures INTEGER NOT NULL DEFAULT 0, rejected_links INTEGER NOT NULL DEFAULT 0, skipped_links INTEGER NOT NULL DEFAULT 0, proxy_used TEXT, ssl_fallback_used INTEGER NOT NULL DEFAULT 0, user_agent TEXT);

CREATE TABLE discovered_documents (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id           INTEGER NOT NULL REFERENCES sources(id),
    url                 TEXT    NOT NULL,
    link_text           TEXT,
    -- Page the link was found on, so a reviewer can retrace the discovery.
    found_on_url        TEXT,
    discovered_at       TEXT    NOT NULL,
    first_crawl_run_id  INTEGER REFERENCES crawl_runs(id),
    last_seen_at        TEXT    NOT NULL,
    -- Lifecycle: new -> downloaded -> parsed -> verified | rejected
    status              TEXT    NOT NULL DEFAULT 'new',
    status_reason       TEXT,
    UNIQUE (source_id, url),
    CHECK (status IN ('new', 'downloaded', 'parsed', 'verified', 'rejected'))
);

CREATE INDEX idx_discovered_status ON discovered_documents(status);

CREATE TABLE documents (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    discovered_id       INTEGER NOT NULL REFERENCES discovered_documents(id),
    source_id           INTEGER NOT NULL REFERENCES sources(id),
    source_url          TEXT    NOT NULL,
    file_name           TEXT    NOT NULL,     -- human-facing name, e.g. GO-123-2026.pdf
    -- Path relative to the repository root, content-addressed by hash.
    stored_path         TEXT    NOT NULL,
    sha256              TEXT    NOT NULL,
    byte_size           INTEGER NOT NULL,
    content_type        TEXT,
    http_status         INTEGER,
    etag                TEXT,
    last_modified       TEXT,
    downloaded_at       TEXT    NOT NULL,
    version             INTEGER NOT NULL DEFAULT 1,
    supersedes_id       INTEGER REFERENCES documents(id), agent_synced_at TEXT, agent_sync_error TEXT,
    UNIQUE (discovered_id, sha256)
);

CREATE INDEX idx_documents_sha ON documents(sha256);

CREATE TABLE extractions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id         INTEGER NOT NULL REFERENCES documents(id),
    backend             TEXT    NOT NULL,     -- pymupdf | pdfplumber | pypdf
    backend_version     TEXT,
    page_count          INTEGER NOT NULL,
    char_count          INTEGER NOT NULL,
    -- 0..1. Low confidence signals a scanned/image PDF needing OCR.
    confidence          REAL    NOT NULL,
    needs_ocr           INTEGER NOT NULL DEFAULT 0,
    log                 TEXT,
    extracted_at        TEXT    NOT NULL
, ocr_applied INTEGER NOT NULL DEFAULT 0, ocr_pages_count INTEGER NOT NULL DEFAULT 0);

CREATE TABLE extraction_pages (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    extraction_id       INTEGER NOT NULL REFERENCES extractions(id),
    page_number         INTEGER NOT NULL,     -- 1-based, matches the printed PDF
    text                TEXT    NOT NULL,
    char_count          INTEGER NOT NULL, source TEXT NOT NULL DEFAULT 'digital', normalized_text TEXT,
    UNIQUE (extraction_id, page_number)
);

CREATE TABLE go_records (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    extraction_id       INTEGER NOT NULL REFERENCES extractions(id),
    document_id         INTEGER NOT NULL REFERENCES documents(id),
    source_id           INTEGER NOT NULL REFERENCES sources(id),
    extractor_version   TEXT    NOT NULL,
    status              TEXT    NOT NULL DEFAULT 'pending',
    reviewed_by         TEXT,
    reviewed_at         TEXT,
    review_note         TEXT,
    created_at          TEXT    NOT NULL, go_number_raw TEXT, go_number_numeric INTEGER, go_year INTEGER, go_identifier TEXT, canonical_go_id TEXT, go_url_slug TEXT, current_version INTEGER NOT NULL DEFAULT 1,
    UNIQUE (extraction_id, extractor_version),
    CHECK (status IN ('pending', 'approved', 'rejected'))
);

CREATE INDEX idx_records_status ON go_records(status);

CREATE TABLE go_fields (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id           INTEGER NOT NULL REFERENCES go_records(id),
    field_name          TEXT    NOT NULL,
    value               TEXT,
    normalized_value    TEXT,
    source_page         INTEGER NOT NULL,
    source_text         TEXT    NOT NULL,
    char_start          INTEGER,
    char_end            INTEGER,
    confidence          REAL    NOT NULL,
    method              TEXT    NOT NULL,     -- which pattern/rule produced it
    origin              TEXT    NOT NULL DEFAULT 'extracted',
    superseded_by       INTEGER REFERENCES go_fields(id),
    created_at          TEXT    NOT NULL,
    created_by          TEXT    NOT NULL DEFAULT 'system',
    CHECK (origin IN ('extracted', 'corrected')),
    CHECK (confidence >= 0.0 AND confidence <= 1.0)
);

CREATE INDEX idx_fields_record ON go_fields(record_id, field_name);

CREATE TABLE go_field_candidates (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id           INTEGER NOT NULL REFERENCES go_records(id),
    field_name          TEXT    NOT NULL,
    value               TEXT    NOT NULL,
    source_page         INTEGER NOT NULL,
    source_text         TEXT    NOT NULL,
    confidence          REAL    NOT NULL,
    method              TEXT    NOT NULL
);

CREATE TABLE audit_log (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                  TEXT    NOT NULL,
    actor               TEXT    NOT NULL,     -- 'system' or a reviewer id
    action              TEXT    NOT NULL,     -- e.g. document.downloaded
    entity_type         TEXT    NOT NULL,     -- source | discovered_document | ...
    entity_id           INTEGER,
    field_name          TEXT,
    before_value        TEXT,
    after_value         TEXT,
    detail              TEXT                  -- JSON blob for extra context
);

CREATE INDEX idx_audit_entity ON audit_log(entity_type, entity_id);

CREATE INDEX idx_audit_ts ON audit_log(ts);

CREATE TRIGGER audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
    SELECT RAISE(ABORT, 'audit_log is append-only');
END;

CREATE TRIGGER documents_immutable
BEFORE UPDATE OF sha256, stored_path, source_url, downloaded_at ON documents
BEGIN
    SELECT RAISE(ABORT, 'documents are write-once; insert a new version instead');
END;

CREATE TRIGGER documents_no_delete
BEFORE DELETE ON documents
BEGIN
    SELECT RAISE(ABORT, 'documents are write-once; originals must be retained');
END;

CREATE TABLE source_certifications (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id             INTEGER NOT NULL REFERENCES sources(id),
    started_at            TEXT    NOT NULL,
    finished_at           TEXT,
    result                TEXT    NOT NULL,   -- CERTIFIED | PARTIALLY_CERTIFIED | FAILED
    connectivity_ok       INTEGER,
    discovery_ok          INTEGER,
    download_ok           INTEGER,
    stability_ok          INTEGER,
    authenticity_ok       INTEGER,
    documents_discovered  INTEGER NOT NULL DEFAULT 0,
    documents_downloaded  INTEGER NOT NULL DEFAULT 0,
    detail                TEXT,               -- JSON: per-check messages
    actor                 TEXT    NOT NULL DEFAULT 'system',
    CHECK (result IN ('CERTIFIED', 'PARTIALLY_CERTIFIED', 'FAILED'))
);

CREATE INDEX idx_certifications_source ON source_certifications(source_id);

CREATE TABLE document_categories (
    document_id          INTEGER PRIMARY KEY REFERENCES documents(id),
    text_type             TEXT    NOT NULL,   -- digital | scanned
    language               TEXT    NOT NULL,   -- english | tamil | mixed | unknown
    tamil_char_ratio         REAL,
    english_char_ratio       REAL,
    annexure_heavy             INTEGER NOT NULL DEFAULT 0,
    table_heavy                 INTEGER NOT NULL DEFAULT 0,
    department_bucket             TEXT,        -- health|education|public_works|rural_development|other
    page_count                     INTEGER NOT NULL,
    computed_at                      TEXT    NOT NULL,
    CHECK (text_type IN ('digital', 'scanned')),
    CHECK (language IN ('english', 'tamil', 'mixed', 'unknown')),
    CHECK (department_bucket IN
           ('health', 'education', 'public_works', 'rural_development', 'other'))
);

CREATE INDEX idx_categories_department ON document_categories(department_bucket);

CREATE INDEX idx_categories_language ON document_categories(language);

CREATE TABLE ocr_runs (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    extraction_id          INTEGER NOT NULL REFERENCES extractions(id),
    engine                  TEXT    NOT NULL DEFAULT 'tesseract',
    engine_version            TEXT,
    languages                  TEXT    NOT NULL,  -- e.g. 'eng+tam'
    pages_ocred                  INTEGER NOT NULL,
    mean_word_confidence           REAL,
    ran_at                           TEXT    NOT NULL,
    log                               TEXT
, source TEXT NOT NULL DEFAULT 'server');

CREATE TABLE ocr_pages (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    ocr_run_id             INTEGER NOT NULL REFERENCES ocr_runs(id),
    page_number             INTEGER NOT NULL,
    text                     TEXT    NOT NULL,
    mean_word_confidence      REAL,
    UNIQUE (ocr_run_id, page_number)
);

CREATE TABLE golden_documents (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id          INTEGER NOT NULL UNIQUE REFERENCES documents(id),
    added_by               TEXT    NOT NULL,
    added_at                 TEXT    NOT NULL,
    notes                     TEXT
);

CREATE TABLE golden_annotations (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    golden_document_id     INTEGER NOT NULL REFERENCES golden_documents(id),
    field_name              TEXT    NOT NULL,
    value                     TEXT,
    annotator                  TEXT    NOT NULL,
    annotated_at                 TEXT    NOT NULL,
    note                           TEXT,
    superseded_by                    INTEGER REFERENCES golden_annotations(id),
    CHECK (field_name IN
           ('go_number', 'go_date', 'department', 'subject', 'budget',
            'district', 'scheme_name', 'project_type'))
);

CREATE INDEX idx_golden_annotations_doc
    ON golden_annotations(golden_document_id, field_name);

CREATE TABLE certification_benchmark_runs (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    run_at                TEXT    NOT NULL,
    extractor_version       TEXT    NOT NULL,
    documents_scored          INTEGER NOT NULL,
    summary                     TEXT    NOT NULL  -- JSON: full report (P/R/F1 per field/dept/lang)
);

CREATE TABLE extraction_failures (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    benchmark_run_id      INTEGER NOT NULL REFERENCES certification_benchmark_runs(id),
    document_id             INTEGER NOT NULL REFERENCES documents(id),
    field_name                TEXT    NOT NULL,
    expected_value               TEXT,
    actual_value                    TEXT,
    failure_type                      TEXT    NOT NULL,
    department_bucket                   TEXT,
    language                              TEXT,
    created_at                              TEXT    NOT NULL,
    CHECK (failure_type IN
           ('ocr_failure', 'budget_failure', 'district_failure',
            'tamil_parsing_failure', 'reference_misclassification',
            'table_extraction_failure', 'hallucination', 'other'))
);

CREATE INDEX idx_failures_type ON extraction_failures(failure_type);

CREATE INDEX idx_failures_field ON extraction_failures(field_name);

CREATE INDEX idx_failures_run ON extraction_failures(benchmark_run_id);

CREATE TABLE calibration_snapshots (
    id                     INTEGER PRIMARY KEY AUTOINCREMENT,
    benchmark_run_id       INTEGER NOT NULL REFERENCES certification_benchmark_runs(id),
    field_name               TEXT    NOT NULL,
    bucket_low                 REAL    NOT NULL,
    bucket_high                   REAL    NOT NULL,
    predictions_count                INTEGER NOT NULL,
    correct_count                       INTEGER NOT NULL,
    mean_stated_confidence                 REAL    NOT NULL,
    actual_accuracy                           REAL    NOT NULL,
    calibration_gap                              REAL    NOT NULL  -- actual - stated
);

CREATE INDEX idx_calibration_run ON calibration_snapshots(benchmark_run_id);

CREATE TRIGGER golden_annotations_no_delete
BEFORE DELETE ON golden_annotations
BEGIN
    SELECT RAISE(ABORT, 'golden_annotations is append-only; supersede instead of deleting');
END;

CREATE TRIGGER golden_documents_no_delete
BEFORE DELETE ON golden_documents
BEGIN
    SELECT RAISE(ABORT, 'a document cannot be removed from the certified golden set');
END;

CREATE TABLE states (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL UNIQUE,
    code            TEXT    NOT NULL UNIQUE,   -- e.g. 'TN'
    status          TEXT    NOT NULL DEFAULT 'NEW',
    active          INTEGER NOT NULL DEFAULT 1,
    launch_date     TEXT,
    created_at      TEXT    NOT NULL,
    CHECK (status IN ('NEW', 'CONFIGURED', 'ACTIVE', 'RETIRED')),
    CHECK (active IN (0, 1))
);

CREATE TABLE districts (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    state_id                INTEGER NOT NULL REFERENCES states(id),
    name                    TEXT    NOT NULL,
    code                    TEXT    NOT NULL,
    status                  TEXT    NOT NULL DEFAULT 'NEW',
    certification_status    TEXT    NOT NULL DEFAULT 'PENDING',
    publication_status      TEXT    NOT NULL DEFAULT 'NOT_PUBLISHED',
    published_by            TEXT,
    published_at            TEXT,
    created_at              TEXT    NOT NULL,
    UNIQUE (state_id, code),
    CHECK (status IN ('NEW', 'CONFIGURED', 'CERTIFYING', 'CERTIFIED', 'PUBLISHED')),
    CHECK (certification_status IN ('PENDING', 'CERTIFIED', 'PARTIALLY_CERTIFIED', 'FAILED')),
    CHECK (publication_status IN ('NOT_PUBLISHED', 'PUBLISHED'))
);

CREATE INDEX idx_districts_state ON districts(state_id);

CREATE TABLE departments (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL UNIQUE,
    bucket_key      TEXT,                       -- health|education|public_works|rural_development|NULL
    active          INTEGER NOT NULL DEFAULT 1,
    published_by    TEXT,
    published_at    TEXT,
    publication_status TEXT NOT NULL DEFAULT 'NOT_PUBLISHED',
    created_at      TEXT    NOT NULL,
    CHECK (active IN (0, 1)),
    CHECK (publication_status IN ('NOT_PUBLISHED', 'PUBLISHED'))
);

CREATE TABLE source_versions (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id           INTEGER NOT NULL REFERENCES sources(id),
    version             INTEGER NOT NULL,
    name                TEXT    NOT NULL,
    department          TEXT    NOT NULL,
    url                 TEXT    NOT NULL,
    discovery_method    TEXT,
    active              INTEGER NOT NULL,
    crawl_frequency     TEXT    NOT NULL,
    changed_by          TEXT    NOT NULL,
    changed_at          TEXT    NOT NULL,
    change_reason       TEXT,
    UNIQUE (source_id, version)
);

CREATE INDEX idx_source_versions_source ON source_versions(source_id);

CREATE TRIGGER source_versions_no_update
BEFORE UPDATE ON source_versions
BEGIN
    SELECT RAISE(ABORT, 'source_versions is append-only; a new edit creates a new version');
END;

CREATE TRIGGER source_versions_no_delete
BEFORE DELETE ON source_versions
BEGIN
    SELECT RAISE(ABORT, 'source_versions is append-only; version history is never removed');
END;

CREATE TABLE certification_jobs (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    state_id                INTEGER REFERENCES states(id),
    district_id             INTEGER REFERENCES districts(id),
    department_filter       TEXT,               -- JSON array of department bucket keys, or NULL for all
    status                  TEXT    NOT NULL DEFAULT 'QUEUED',
    documents_found         INTEGER NOT NULL DEFAULT 0,
    documents_downloaded    INTEGER NOT NULL DEFAULT 0,
    documents_parsed        INTEGER NOT NULL DEFAULT 0,
    documents_needs_ocr     INTEGER NOT NULL DEFAULT 0,
    documents_failed        INTEGER NOT NULL DEFAULT 0,
    sources_total           INTEGER NOT NULL DEFAULT 0,
    sources_completed       INTEGER NOT NULL DEFAULT 0,
    error                   TEXT,
    created_by              TEXT    NOT NULL,
    created_at              TEXT    NOT NULL,
    started_at              TEXT,
    finished_at             TEXT,
    CHECK (status IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED'))
);

CREATE INDEX idx_jobs_status ON certification_jobs(status);

CREATE TABLE escalations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id       INTEGER NOT NULL REFERENCES go_records(id),
    escalated_by    TEXT    NOT NULL,
    escalated_at    TEXT    NOT NULL,
    reason          TEXT    NOT NULL,
    resolved        INTEGER NOT NULL DEFAULT 0,
    resolved_by     TEXT,
    resolved_at     TEXT,
    resolution_note TEXT,
    CHECK (resolved IN (0, 1))
);

CREATE INDEX idx_escalations_record ON escalations(record_id);

CREATE INDEX idx_escalations_resolved ON escalations(resolved);

CREATE TABLE users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT    NOT NULL UNIQUE,
    password_hash   TEXT    NOT NULL,       -- scrypt, stdlib hashlib -- no new dependency
    role            TEXT    NOT NULL,
    -- Only meaningful for state_admin: scopes that user's writes to one state.
    state_id        INTEGER REFERENCES states(id),
    active          INTEGER NOT NULL DEFAULT 1,
    created_at      TEXT    NOT NULL,
    CHECK (role IN ('platform_admin', 'state_admin', 'reviewer', 'auditor', 'read_only')),
    CHECK (active IN (0, 1))
);

CREATE TABLE sessions (
    id              TEXT    PRIMARY KEY,    -- random token, also the cookie value
    user_id         INTEGER NOT NULL REFERENCES users(id),
    created_at      TEXT    NOT NULL,
    expires_at      TEXT    NOT NULL
);

CREATE INDEX idx_sessions_user ON sessions(user_id);

CREATE INDEX idx_sessions_expires ON sessions(expires_at);

CREATE TABLE crawl_evidences (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    crawl_run_id        INTEGER NOT NULL REFERENCES crawl_runs(id),
    url                 TEXT    NOT NULL,
    status_code         INTEGER,
    response_size       INTEGER,
    content_type        TEXT,
    response_time_ms    REAL,
    duration_ms         REAL,
    redirect_count      INTEGER DEFAULT 0,
    timestamp           TEXT    NOT NULL,
    user_agent          TEXT,
    proxy_used          TEXT,
    ssl_verified        INTEGER NOT NULL DEFAULT 1,
    error_message       TEXT,
    failure_category    TEXT, -- network_failure | discovery_failure | download_failure | parser_failure | ocr_failure | publication_failure | unknown_failure
    failure_subtype     TEXT  -- timeout | dns | ssl_error | http_403 | http_404 | http_500 | etc.
, last_successful_stage TEXT, failure_stage TEXT, confidence_level TEXT, exception_type TEXT, exception_message TEXT);

CREATE INDEX idx_crawl_evidences_run ON crawl_evidences(crawl_run_id);

CREATE INDEX idx_crawl_evidences_timestamp ON crawl_evidences(timestamp);

CREATE TABLE diagnostic_reports (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id           INTEGER NOT NULL REFERENCES sources(id),
    run_at              TEXT    NOT NULL,
    pages_visited       INTEGER NOT NULL DEFAULT 0,
    links_found         INTEGER NOT NULL DEFAULT 0,
    dept_pages_found    INTEGER NOT NULL DEFAULT 0,
    go_listings_found   INTEGER NOT NULL DEFAULT 0,
    pdf_links_found     INTEGER NOT NULL DEFAULT 0,
    downloaded_count    INTEGER NOT NULL DEFAULT 0,
    parsed_count        INTEGER NOT NULL DEFAULT 0,
    ocr_count           INTEGER NOT NULL DEFAULT 0,
    failures_count      INTEGER NOT NULL DEFAULT 0,
    error_message       TEXT,
    avg_response_time   REAL,
    report_text         TEXT    NOT NULL,
    created_at          TEXT    NOT NULL
);

CREATE INDEX idx_diagnostic_reports_source ON diagnostic_reports(source_id);

CREATE TABLE system_settings (
    key                 TEXT PRIMARY KEY,
    value               TEXT NOT NULL
);

CREATE TABLE network_connectivity_tests (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    target_name        TEXT NOT NULL,
    url                TEXT NOT NULL,
    timestamp          TEXT NOT NULL,
    status             TEXT NOT NULL,
    status_code        INTEGER,
    response_time_ms   REAL,
    duration_ms        REAL,
    response_size      INTEGER,
    content_type       TEXT,
    redirect_count     INTEGER,
    ssl_verified       INTEGER,
    user_agent         TEXT,
    failure_category   TEXT,
    failure_subtype    TEXT,
    error_message      TEXT,
    response_headers   TEXT,  -- JSON string
    response_html      TEXT   -- Snippet of HTML response
, last_successful_stage TEXT, failure_stage TEXT, confidence_level TEXT, exception_type TEXT, exception_message TEXT, comparison_conclusion TEXT);

CREATE TABLE network_diagnostic_runs (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    status             TEXT NOT NULL DEFAULT 'QUEUED',
    targets_total      INTEGER NOT NULL DEFAULT 0,
    targets_completed  INTEGER NOT NULL DEFAULT 0,
    created_by         TEXT NOT NULL,
    created_at         TEXT NOT NULL,
    started_at         TEXT,
    finished_at        TEXT,
    error              TEXT
);

CREATE TABLE agent_keys (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    label           TEXT    NOT NULL,
    key_hash        TEXT    NOT NULL UNIQUE,   -- sha256 hex of the raw token
    key_prefix      TEXT    NOT NULL,          -- first 12 chars, for display only
    created_by      TEXT    NOT NULL,
    created_at      TEXT    NOT NULL,
    revoked_at      TEXT,
    last_used_at    TEXT
);

CREATE TABLE agent_sync_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_key_id    INTEGER NOT NULL REFERENCES agent_keys(id),
    source_id       INTEGER REFERENCES sources(id),
    source_url      TEXT,
    document_id     INTEGER REFERENCES documents(id),
    go_record_id    INTEGER REFERENCES go_records(id),
    sha256          TEXT,
    byte_size       INTEGER,
    is_new_version  INTEGER NOT NULL DEFAULT 0,
    ok              INTEGER NOT NULL,
    error           TEXT,
    synced_at       TEXT    NOT NULL
);

CREATE INDEX idx_agent_sync_log_key ON agent_sync_log(agent_key_id);

CREATE INDEX idx_agent_sync_log_source ON agent_sync_log(source_id);

CREATE TABLE extraction_requests (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    state_id                INTEGER REFERENCES states(id),
    district_id             INTEGER REFERENCES districts(id),
    department_filter       TEXT,  -- JSON list of bucket names, or NULL for all
    status                  TEXT NOT NULL DEFAULT 'QUEUED',
    created_by              TEXT NOT NULL,
    created_at              TEXT NOT NULL,
    claimed_by_agent_key_id INTEGER REFERENCES agent_keys(id),
    claimed_at              TEXT,
    started_at              TEXT,
    finished_at             TEXT,
    sources_total           INTEGER NOT NULL DEFAULT 0,
    sources_completed       INTEGER NOT NULL DEFAULT 0,
    documents_found         INTEGER NOT NULL DEFAULT 0,
    documents_downloaded    INTEGER NOT NULL DEFAULT 0,
    documents_parsed        INTEGER NOT NULL DEFAULT 0,
    documents_failed        INTEGER NOT NULL DEFAULT 0,
    error                   TEXT, kind TEXT NOT NULL DEFAULT 'extraction',
    CHECK (status IN ('QUEUED', 'CLAIMED', 'RUNNING', 'COMPLETED', 'FAILED'))
);

CREATE INDEX idx_extraction_requests_status ON extraction_requests(status);

CREATE TABLE citizen_users (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name          TEXT    NOT NULL,
    email              TEXT    NOT NULL UNIQUE,
    mobile             TEXT,
    password_hash      TEXT    NOT NULL,
    terms_accepted_at  TEXT    NOT NULL,
    active             INTEGER NOT NULL DEFAULT 1,
    created_at         TEXT    NOT NULL
);

CREATE TABLE citizen_sessions (
    token       TEXT    PRIMARY KEY,
    citizen_id  INTEGER NOT NULL REFERENCES citizen_users(id),
    created_at  TEXT    NOT NULL,
    expires_at  TEXT    NOT NULL
);

CREATE INDEX idx_citizen_sessions_citizen ON citizen_sessions(citizen_id);

CREATE TABLE saved_searches (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    citizen_id         INTEGER NOT NULL REFERENCES citizen_users(id),
    label              TEXT,
    department_bucket  TEXT,
    district           TEXT,
    q                  TEXT,
    created_at         TEXT    NOT NULL
);

CREATE INDEX idx_saved_searches_citizen ON saved_searches(citizen_id);

CREATE TABLE saved_records (
    citizen_id  INTEGER NOT NULL REFERENCES citizen_users(id),
    record_id   INTEGER NOT NULL REFERENCES go_records(id),
    created_at  TEXT    NOT NULL,
    PRIMARY KEY (citizen_id, record_id)
);

CREATE TABLE download_log (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    citizen_id     INTEGER REFERENCES citizen_users(id),
    staff_user_id  INTEGER REFERENCES users(id),
    record_id      INTEGER NOT NULL REFERENCES go_records(id),
    format         TEXT    NOT NULL,   -- pdf | text | metadata
    downloaded_at  TEXT    NOT NULL,
    CHECK ((citizen_id IS NULL) != (staff_user_id IS NULL))
);

CREATE INDEX idx_download_log_citizen ON download_log(citizen_id);

CREATE TABLE document_blobs (
    document_id  INTEGER PRIMARY KEY REFERENCES documents(id),
    data         BLOB    NOT NULL,
    byte_size    INTEGER NOT NULL,
    created_at   TEXT    NOT NULL
);

CREATE TABLE engagement_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    visitor_id   TEXT    NOT NULL,
    event_type   TEXT    NOT NULL,
    path         TEXT    NOT NULL,
    district     TEXT,
    category     TEXT,
    record_id    INTEGER,
    query_used   INTEGER NOT NULL DEFAULT 0,
    occurred_at  TEXT    NOT NULL
);

CREATE INDEX idx_engagement_events_visitor ON engagement_events(visitor_id, occurred_at);

CREATE INDEX idx_engagement_events_type ON engagement_events(event_type, occurred_at);

CREATE INDEX idx_go_records_url_slug ON go_records(go_url_slug);

CREATE TABLE go_record_revisions (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id      INTEGER NOT NULL REFERENCES go_records(id),
    version        INTEGER NOT NULL,
    status         TEXT    NOT NULL DEFAULT 'REVISION_DRAFT',
    requested_by   TEXT    NOT NULL,
    requested_at   TEXT    NOT NULL,
    reason         TEXT    NOT NULL,
    changes        TEXT    NOT NULL,
    reviewed_by    TEXT,
    reviewed_at    TEXT,
    review_note    TEXT,
    republished_at TEXT,
    CHECK (status IN ('REVISION_DRAFT', 'REVISION_PENDING_REVIEW', 'REPUBLISHED', 'REJECTED'))
);

CREATE INDEX idx_go_record_revisions_record ON go_record_revisions(record_id, version);

CREATE TABLE backlog_campaigns (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at     TEXT    NOT NULL,
    started_by     TEXT    NOT NULL,
    starting_count INTEGER NOT NULL,
    target_count   INTEGER NOT NULL,
    ended_at       TEXT
);

CREATE INDEX idx_backlog_campaigns_active ON backlog_campaigns(ended_at);
