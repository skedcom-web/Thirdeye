# Third Eye — Stage 1 Infrastructure Independence & Local Docker Certification

## Execution instruction

You are working on the existing Third Eye application repository. This is a controlled infrastructure migration only.

The objective is to remove dependence on third-party application hosting and managed runtime infrastructure, package the existing application into Docker containers, run it locally, and provide the owner with a reachable local URL for manual verification.

**Do not begin UI modernization, feature enhancements, workflow redesign, database redesign, or MilesWeb deployment in this stage.**

The uploaded source archive has been reviewed as an initial reference. The live working repository is authoritative. Begin by inspecting the actual repository and its current Git state; do not assume the archive and working tree are identical.

---

## 1. Non-negotiable scope boundaries

1. Preserve all existing Third Eye capabilities, workflows, screens, routes, user journeys, roles, permissions, authentication behaviour, operational controls, and business rules.
2. Preserve the evidence-first operating principles:
   - approved government source restrictions and redirect checks;
   - source and document provenance;
   - original-document retention and write-once protections;
   - content hashes and canonical GO identity;
   - extraction confidence and OCR traceability;
   - review, approval, publication and audit history.
3. Preserve both English and Tamil extraction/OCR capability.
4. Preserve existing citizen-facing and operational workbench functionality.
5. Do not redesign the UI, navigation, dashboards, authentication, RBAC, admin workflows, or data model.
6. Do not remove a feature merely because its implementation is inconvenient to containerize.
7. Do not silently change behaviour, defaults, permissions, retention policies, or security controls.
8. Do not use this stage to add PostgreSQL, Redis, a new queue, a new frontend framework, or other architectural upgrades unless a verified blocker makes one strictly necessary. If a blocker exists, document it and request approval before expanding scope.
9. Do not deploy to MilesWeb, Render, or any other hosted environment.
10. Do not push commits, merge branches, or deploy production unless separately authorized.

The owner will perform visual and workflow verification after the local application is running. Automated tests are not a substitute for this manual acceptance.

## 2. Phase 1 — Repository discovery and baseline

Before changing files:

1. Record:
   - current branch and HEAD commit;
   - working-tree status;
   - uncommitted changes;
   - project structure;
   - Python/runtime version;
   - application entry point and startup lifecycle;
   - all routes and major feature modules;
   - existing test and build commands;
   - all environment variables and configuration files;
   - all persistent data locations.
2. Identify every external service, managed platform, deployment integration, credential, SDK, and runtime network dependency.
3. Search the complete repository, including hidden files, scripts, templates, documentation, CI configuration and deployment manifests, for:
   - Firebase and Firestore;
   - Render;
   - Turso and libSQL;
   - cloud database URLs and tokens;
   - remote document/blob storage;
   - external authentication or identity services;
   - hosted schedulers, queues, workers, email services and monitoring;
   - hard-coded hosted application URLs;
   - agent-to-server synchronization dependencies.
4. Classify each finding as:
   - active runtime dependency;
   - deployment-only configuration;
   - optional integration;
   - development/test dependency;
   - ordinary library dependency;
   - external public source required by the product.
5. Do not confuse third-party Python libraries with third-party managed infrastructure. Keep necessary libraries such as FastAPI, HTTP clients, PDF parsers and OCR bindings unless there is a specific approved replacement.
6. Establish a baseline test run before modifying anything. Record exact pass/fail/skip counts and existing failures. Do not claim a clean baseline if it was not achieved.

### Known findings from the supplied archive — verify against the live repository

- `render.yaml` defines a Render web service and persistent disk.
- `Procfile` contains a hosted startup command.
- `goengine/db.py` selects local SQLite unless `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are supplied.
- `goengine/turso_db.py` implements a remote Turso/libSQL compatibility layer.
- `libsql-client` is listed in dependency manifests.
- `goengine/config.py` already supports `THIRDEYE_DATA_DIR`, with the SQLite database at `thirdeye.db` and document repository under `documents`.
- The README refers to Firebase/Firestore as a future migration, but the inspected archive did not reveal an active Firebase SDK integration. Verify this in the live repository; do not invent Firebase components or claim to have removed an integration that does not exist.
- OCR configuration expects Tesseract and English/Tamil trained data.
- Some local-agent/server synchronization features may assume a hosted portal. Trace their actual behaviour and preserve them or document a verified limitation. Do not silently delete them.

## 3. Phase 2 — Data and persistence architecture

The target for this stage is a self-contained local Docker deployment with durable host-backed storage.

Preferred initial architecture:

- One application container running the existing FastAPI application.
- Local SQLite database stored on a persistent Docker volume or bind-mounted data directory.
- Original documents and repository blobs stored on persistent storage.
- OCR runtime (Tesseract) and required English/Tamil language data available inside the application container.
- No required Render service.
- No required Turso/libSQL service.
- No Firebase/Firestore service dependency if none exists in the live repository.
- No external managed database or object store required to run the local application.

### Persistence requirements

1. Use the application's existing SQLite path and data-access layer wherever possible.
2. Remove the production decision path that selects Turso/libSQL, after tracing and safely migrating any required data.
3. Remove `libsql-client` and the Turso compatibility module only after proving there are no remaining imports, runtime callers, tests or workflows that require them.
4. Do not merely remove credentials while leaving an ambiguous remote-database fallback.
5. Establish a clearly documented, persistent data root inside the container, mapped to durable host storage.
6. Ensure the SQLite database, document repository, generated files, OCR-related persistent artefacts, backups and any other required runtime state survive:
   - application container restart;
   - container recreation;
   - image rebuild;
   - `docker compose down` followed by `docker compose up`.
7. Do not use `docker compose down -v` during normal validation.
8. Review SQLite WAL behaviour, file permissions, transaction handling, backups and restore procedures.
9. Ensure database records and original document files remain consistent. A database row without its original file, or a file without its expected provenance record, must not be treated as a successful migration.
10. If the current live installation contains Turso data or document blobs, create and verify a backup/export and migration plan before switching the runtime. Preserve IDs, hashes, relationships, timestamps, audit history and document bytes. Do not access or modify a production database without explicit authorization.
11. If the live environment has no production dataset available, state that clearly and test with a controlled local dataset. Do not fabricate production-data migration evidence.

### Important distinction

Removing managed infrastructure does not mean removing all network access. Third Eye must still be able to reach approved Tamil Nadu Government sources when its acquisition workflows are run. Preserve approved-host restrictions, redirect validation, timeouts, request throttling and source-scoping safeguards.

## 4. Phase 3 — Docker implementation

Create a production-conscious local Docker foundation appropriate to the existing Python application.

Expected artefacts, subject to repository conventions:

- Root `Dockerfile`.
- `docker-compose.yml` or `compose.yaml`.
- `.dockerignore`.
- Sanitized `.env.example`.
- Container startup/entrypoint configuration if needed.
- Persistent volume/bind-mount configuration.
- Health check.
- Updated local run instructions.

### Container requirements

1. Use a supported Python version compatible with the repository.
2. Install only the required application dependencies.
3. Install Tesseract OCR in the container and verify both English and Tamil language packs.
4. Preserve the application's existing PDF extraction backends and fallback behaviour.
5. Run the application using a reliable production ASGI server configuration.
6. Bind to `0.0.0.0` inside the container and expose a documented local host port.
7. Configure graceful startup and shutdown.
8. Add a meaningful health endpoint/check based on actual application readiness, not merely an open TCP port.
9. Run with the least privilege practical for this application. Ensure the process can write only to the required persistent directories.
10. Do not bake secrets, local user credentials, production tokens or private data into the image.
11. Do not commit actual `.env` files or credentials.
12. Use deterministic and documented image/dependency choices; avoid unnecessary packages.
13. Keep logs accessible through `docker compose logs`.
14. Make container rebuilds reproducible.
15. Ensure a clean clone can be started by following the documented commands.

Do not introduce a reverse proxy or extra services unless required for the local acceptance target. Keep the initial deployment simple and explain any additional container.

## 5. Phase 4 — Remove obsolete hosting integrations safely

Remove or retire only integrations proven obsolete for the new local Docker runtime.

Potential targets, after dependency tracing:

- Render deployment manifest and Render-specific configuration.
- Render-specific environment assumptions and hosted startup instructions.
- Turso/libSQL connection selection and compatibility implementation.
- Turso-specific dependency declarations.
- Hosted-only blob-storage logic, if the replacement has been proven to preserve the same document-retention guarantees.
- Hard-coded Render URLs in CLI defaults, templates, help text and documentation.
- Environment variables and secrets that are no longer used.

Do not perform a blind repository-wide text replacement. A comment, test fixture, historical release note or diagnostic label is not necessarily an active integration. Update documentation accurately without destroying useful historical context.

For each removed integration, record:
- files changed;
- runtime path affected;
- replacement behaviour;
- tests added or changed;
- evidence that no active references remain.

## 6. Phase 5 — Functional and regression certification

Run the full existing automated test suite after the migration.

At minimum, verify:

### Application and access
- Application starts in Docker.
- Login and logout work using the existing authentication flow.
- Existing user roles and permissions remain unchanged.
- Existing routes and navigation work.
- Existing error handling and session behaviour remain intact.

### Government Order pipeline
- Source registry loads.
- Approved-source restrictions remain enforced.
- Crawler and acquisition workflows remain available.
- PDF download and original-document retention work.
- Hashing and duplicate detection work.
- GO extraction, metadata and canonical identity remain correct.
- Tamil and English OCR work.
- Extraction confidence and provenance remain traceable.

### Governance and operations
- Review and approval workflows work.
- Publication and public-facing GO pages work.
- Audit records are generated correctly.
- Dashboards and operational diagnostics load.
- Existing citizen functionality works.
- Agent-related functionality is tested and any environment-dependent limitation is documented.

### Persistence and recovery
- Create or use a controlled test record and document.
- Verify database and document files are written to the intended persistent storage.
- Restart the application container.
- Confirm the same records and documents remain accessible.
- Recreate the container using the built image and verify persistence again.
- Exercise backup and restore on a disposable test dataset.
- Confirm no test action overwrites or deletes real user data.

### Security and configuration
- No production secrets are embedded in the image or repository.
- No accidental public exposure of database or document storage.
- Correct cookie/session behaviour for local HTTP.
- No unexpected debug mode or development server in the intended runtime.
- Existing access controls remain enforced.

Report exact test results. A passing build alone is not certification.

If a test fails, investigate and fix only defects caused by this migration or pre-existing defects that block the agreed local acceptance. Do not expand into unrelated enhancements. Distinguish pre-existing failures from migration regressions.

## 7. Phase 6 — Build, launch and owner-led manual verification

This is a mandatory acceptance gate.

1. Build the Docker image.
2. Start the application with Docker Compose.
3. Confirm container health and inspect startup logs.
4. Verify the actual host port and URL.
5. Provide the owner with:
   - local URL, for example `http://localhost:<verified-port>`;
   - exact Docker startup command;
   - login instructions using the existing local authentication setup;
   - any necessary one-time setup steps;
   - how to view logs;
   - how to stop and restart safely;
   - where persistent application data is stored.
6. Keep the local application running if the environment supports it.
7. Do not report a URL as working until it has been opened or otherwise verified from the host environment.
8. Do not ask the owner to edit multiple environment files or invent new credentials if the existing local authentication setup can be retained.
9. If a one-time configuration change is genuinely essential, explain exactly why, which file is authoritative, which values are needed, and which values must remain secret.
10. Wait for the owner to log in and manually inspect the application.

### Owner-led manual verification

The owner must be able to check the actual screens and workflows, including:

- login and navigation;
- existing dashboards;
- source registry;
- document and GO records;
- extraction and OCR screens;
- review and publication workflows;
- citizen-facing pages;
- operational and audit screens.

Provide a concise manual verification checklist. Record the owner's observations and fix only agreed migration-related defects.

**Do not declare Stage 1 accepted merely because automated tests pass. Wait for explicit owner acceptance of the running local application.**

## 8. Phase 7 — Documentation and close-out

Produce a factual infrastructure migration report containing:

1. Baseline repository commit and working-tree state.
2. Actual third-party dependencies found.
3. Dependencies removed and why.
4. Dependencies retained and why.
5. Docker architecture and container details.
6. Persistent storage mapping.
7. Data migration/backup status.
8. OCR and language-pack verification.
9. Build results.
10. Automated test results with exact counts.
11. Manual smoke-test results.
12. Known limitations and unresolved issues.
13. Local URL and startup/shutdown commands.
14. Files changed and rationale.
15. Git commit status.

Update README/local setup documentation to reflect the Docker-based local environment. Remove inaccurate hosted-runtime instructions where appropriate.

Do not claim that production deployment, MilesWeb configuration, production data migration or owner-led manual acceptance has happened unless it actually has.

## 9. Explicit completion gates

The stage is complete only when all applicable conditions are met:

- [ ] Live repository inspected and baseline recorded.
- [ ] External runtime dependencies fully inventoried.
- [ ] Render hosting dependency removed from the local runtime.
- [ ] Turso/libSQL dependency removed from the local runtime, with data implications addressed.
- [ ] Firebase/Firestore absence or removal verified accurately.
- [ ] Docker image builds successfully.
- [ ] Docker Compose starts the application successfully.
- [ ] SQLite and document storage are persistent.
- [ ] Tesseract English and Tamil OCR are verified.
- [ ] Existing automated regression suite completed and results documented.
- [ ] Critical existing workflows smoke-tested.
- [ ] Local URL verified and shared with the owner.
- [ ] Owner has completed manual visual/workflow verification.
- [ ] Owner has explicitly accepted the local infrastructure stage.
- [ ] Migration report and setup instructions completed.

If any gate is blocked, state the exact blocker. Do not mark it complete by assumption.

## 10. Strictly out of scope — future stage

After the owner accepts the Docker-based local application, we will separately plan:

- UI/UX modernization;
- dashboard and navigation enhancements;
- usability and accessibility improvements;
- performance and scalability improvements;
- security hardening beyond migration necessities;
- production architecture decisions;
- MilesWeb VPS deployment on Ubuntu;
- production domain, TLS, backups, monitoring and operational readiness;
- production certification.

Do not start these tasks in this stage. Do not make speculative improvements while performing the infrastructure migration.

## Final instruction

First return the repository discovery report and proposed change plan. Then execute the approved infrastructure-only scope.

Preserve the existing Third Eye product. Make it independent of Render and Turso, containerized, persistent and locally testable. Give the owner a real working URL and wait for manual acceptance.

**The immediate deliverable is a working, Docker-based local Third Eye application — not a redesigned application and not a MilesWeb deployment.**
