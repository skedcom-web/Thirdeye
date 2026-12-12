# OrchestrAI Academy — MilesWeb Production Deployment Manual

**Document type:** Production deployment, Docker release-promotion, operations, backup and recovery runbook  
**Prepared:** 2 December 2026  
**Target:** OrchestrAI Academy on MilesWeb VPS  
**Status:** Planning/runbook baseline — deployment has NOT been performed  
**Primary principle:** One codebase, one certified application, one set of promoted Docker images; environment-specific configuration and data.

---

## 0. Purpose and operating contract

This manual is the durable reference for completing the future OrchestrAI Academy deployment to MilesWeb. It is based on the Enterprise OMG MilesWeb deployment manual, the Academy's current deployment documentation and readiness records, and the latest project decisions.

The deployment must promote the **same certified frontend and backend Docker images** that passed local development and end-to-end certification. Do not create a separate production codebase or re-implement application features for production.

### Non-negotiable rules

1. **One codebase and one application.** Development and production run the same application release.
2. **Build once, promote the exact images.** Record source commit, image IDs and immutable digests. Do not rebuild different images on the VPS.
3. **Environment configuration differs; application behaviour does not.** Production has its own database, secrets, domain, SMTP settings, storage, backup location and operational controls.
4. **Development and production PostgreSQL are separate.** Never copy the local development database over production.
5. **Never run the Development Database Reset in production.** It is a development-only destructive tool and must fail closed when `NODE_ENV`/environment is production.
6. **Never run `docker compose down -v`, delete volumes, prune production images/volumes, or drop a production database as routine deployment steps.**
7. **Never deploy before final E2E certification and explicit owner go-ahead.**
8. **No real learner emails, external AI calls, certificate issuance, production data changes or deployment actions without the required owner authorization.**
9. Preserve all existing learning content, learner journeys, Admin workflows, RBAC, authentication, assessments, capstone, AI review, human decisions, email and certificate behaviour. No redesign or feature invention during deployment.
10. Keep secrets, private keys, database dumps and real learner data out of Git, Docker build contexts, this manual and ChatGPT messages.

## 1. Deployment architecture

### 1.1 Environment model

| Environment | Purpose | Database | Authority |
|---|---|---|---|
| Developer laptop | Development, E2E, defect fixes, release certification and image build | Local development PostgreSQL and volumes | Source of truth for source code and release artifact |
| MilesWeb VPS | Public production | Independent production PostgreSQL and persistent volumes | Production runtime and real learner data |

### 1.2 Release promotion flow

```text
Developer laptop
  ├─ Git repository and certified source commit
  ├─ Docker Compose development stack
  ├─ Development PostgreSQL (never promoted)
  ├─ E2E and regression evidence
  └─ Production Docker images built once
          |
          | Tag + source commit + image digest + checksum
          v
Private registry OR secure image archive transfer
          |
          v
MilesWeb VPS — Ubuntu 24.04 LTS (reported; verify at deployment)
  ├─ Production Docker Compose stack
  ├─ Same promoted frontend image
  ├─ Same promoted backend image
  ├─ Independent production PostgreSQL + persistent volume
  ├─ Production environment secrets
  ├─ Domain + TLS + reverse proxy
  ├─ Private uploads/storage volume, if used by the certified release
  └─ Off-server backups and recovery process
```

**Parity rule:** frontend/backend image digests on MilesWeb must match the digests built and certified from the release commit. Production environment variables, database and persistent data are expected to differ.

### 1.3 Current Academy topology (verify against the final release)

The latest project completion report states that the production Compose file is a standalone three-service stack:

- `postgres` — PostgreSQL; no public host port in production Compose.
- `backend` — application API and backend services.
- `frontend` — built React application served by Nginx, including `/api` reverse proxying to the backend.

The development Compose topology has additional development-only services, including `postgres-verify`; do not deploy development-only services to MilesWeb.

The production Compose file is named `docker-compose.prod.yml` in the current project documentation. Verify its exact service names, image/build definitions, health checks, volumes, networks and bind addresses from the certified repository before executing commands. Do not rely on historical service names or this manual over the actual release files.

### 1.4 Application stack and persistence

Known project architecture:

- Frontend: React + TypeScript + Vite, built into static assets and served by Nginx.
- Backend: Node.js 20 LTS + TypeScript / Express API (verify exact runtime from final Dockerfile/package metadata).
- Database: PostgreSQL with 29 migrations reported as applied successfully on fresh disposable databases during the December 2026 close-out.
- Containers: Docker Compose.
- Domain target: `orchestrai-academy.orchestrai.in`.
- Public IP historically recorded for the MilesWeb VPS: `45.195.243.91`.
- OS historically reported: Ubuntu 24.04 LTS.

The exact PostgreSQL image/version, persistent volume names, storage mounts and production service ports must be read from the certified `docker-compose.prod.yml`; do not infer them from OMG or old Academy documentation.

## 2. MilesWeb server reference

| Setting | Known / reported value | Status |
|---|---|---|
| Provider | MilesWeb | Known |
| VPS public IP | `45.195.243.91` | Historical project record; verify DNS and VPS panel before deployment |
| OS | Ubuntu 24.04 LTS | Reported; verify on VPS |
| Target domain | `orchestrai-academy.orchestrai.in` | Project target; verify DNS before TLS |
| Intended application directory | `/opt/orchestrai-academy` | Present in Academy deployment guide; verify and standardize |
| SSH username | Not confirmed for Academy deployment | Verify; do not assume root |
| SSH port | Not confirmed | Verify; do not assume port 22 without checking |
| VPS CPU/RAM/disk | Not captured in the available Academy readiness record | Must inspect before sizing |
| Docker / Compose versions | Not confirmed on VPS | Must inspect |
| Existing services on 80/443 | Not confirmed | Must inspect before configuring proxy/TLS |
| Firewall policy | Not confirmed | Must inspect |
| MilesWeb portal/VNC URL | Not captured | Use owner’s portal; do not guess |

**Accuracy rule:** do not copy Enterprise OMG-specific values (OMG directory, domain, container names, tenants, database names, users or credentials) into the Academy deployment.

### 2.1 SSH access from Windows PowerShell

Use the verified username, host and port supplied by the owner/MilesWeb:

```powershell
ssh <VERIFIED_USER>@45.195.243.91
```

If a non-default SSH port is confirmed:

```powershell
ssh -p <VERIFIED_SSH_PORT> <VERIFIED_USER>@45.195.243.91
```

If a dedicated private key is used:

```powershell
ssh -i "$HOME\.ssh\<PRIVATE_KEY_FILENAME>" -p <VERIFIED_SSH_PORT> <VERIFIED_USER>@45.195.243.91
```

Verify the SSH host-key fingerprint through a trusted MilesWeb console/channel on first connection and whenever it changes unexpectedly. Prefer a dedicated least-privilege deployment identity. Do not paste private key contents, passwords, OTPs or tokens into ChatGPT or this manual.

### 2.2 One-time read-only VPS inventory

Run only after the owner authorizes read-only VPS inspection. These commands do not install or modify software:

```bash
# OS and kernel
lsb_release -a
uname -a

# CPU, memory and disk
nproc
free -h
df -h

# Docker versions and current containers
docker --version 2>/dev/null || echo "Docker not installed"
docker compose version 2>/dev/null || echo "Docker Compose not installed"
docker ps -a

# Listening ports and firewall
ss -tulnp
ufw status verbose 2>/dev/null || true

# Existing web services
systemctl list-units --type=service --state=running | grep -iE 'nginx|apache|httpd|docker' || true

# Candidate directories
ls -la /opt /srv /var/www 2>/dev/null
```

Record sanitized output in a private deployment record. Do not publish secrets or full environment files.

## 3. Domain, DNS, network and TLS

### 3.1 DNS

Target hostname:

```text
orchestrai-academy.orchestrai.in
```

Expected A record target from the historical readiness document:

```text
45.195.243.91
```

Before deployment, verify the current public A record using a trusted DNS resolver and confirm it points to the intended MilesWeb VPS. Do not assume the historical wildcard DNS record remains active.

### 3.2 Public exposure policy

| Port | Purpose | Policy |
|---|---|---|
| 22 or verified SSH port | Administration | Restrict source IPs where practical; use key authentication |
| 80/TCP | HTTP and ACME challenge / HTTPS redirect | Public if required by selected TLS method |
| 443/TCP | HTTPS application | Public |
| PostgreSQL port | Database | Never publicly exposed; Docker-private network only or loopback-only if an explicit operational need exists |
| Backend internal port | API | Not directly public; route through frontend/reverse proxy |
| Docker API | Container control | Never expose publicly |

Check the final production Compose file: frontend/backend host bindings should be loopback-only when a host-level reverse proxy is used, or otherwise deliberately exposed only through the approved edge architecture. PostgreSQL must not have a public host binding.

### 3.3 Reverse proxy and TLS decision

The Academy deployment guide documents a host-level Nginx + Certbot pattern:

- Host Nginx terminates TLS on 443.
- Host Nginx forwards requests to the frontend container bound to `127.0.0.1`.
- The frontend container's Nginx serves the SPA and proxies `/api/*` to the backend service on the Docker network.

This pattern is appropriate if the VPS does not already have a hosting control panel or web server owning ports 80/443. Before installing or enabling host Nginx, inspect existing listeners and provider services. Do not replace an existing site's proxy configuration.

The repository has referenced `nginx/host-orchestrai-academy.conf.example`; verify that this file still exists and matches the final Compose port bindings before installation. Do not reconstruct it from memory.

If host Nginx is already installed or another supported edge proxy is in use, coordinate with that configuration rather than installing a competing listener.

After DNS is correct and HTTP routing works, provision TLS using the selected supported method (the documented plan uses Certbot with the Nginx plugin). Verify automatic renewal with a dry run. Never place private TLS keys in Git or Docker images.

## 4. Local release readiness — before building images

This section begins only after the final E2E certification is complete and the owner authorizes preparation of a release candidate.

### 4.1 Source control gate

From the actual Academy repository:

```powershell
git status --short --branch
git rev-parse HEAD
git log -1 --oneline
```

Requirements:

- Correct repository and approved release branch.
- No unexplained modified, staged or untracked files.
- All approved changes committed and pushed, if owner-authorized.
- Local HEAD and intended remote commit agree.
- No `.env`, secrets, production dumps, learner exports, private keys, `node_modules`, build output or temporary test artifacts included unintentionally.
- Record the exact release commit SHA.

Do not run `git add .` or `git add -A` as a shortcut. Do not commit/push without owner authorization.

### 4.2 Certification gate

The release candidate must have:

- Final E2E certification report.
- Frontend build and typecheck results.
- Backend build/typecheck results.
- Relevant automated test results.
- Database migration verification against a fresh disposable PostgreSQL database.
- Docker Compose production configuration validation.
- Evidence that tests did not connect to the live development or production database.
- Explicit disposition of any known pre-existing test failures.
- No unresolved production-blocking defect.

Do not hide or relabel failures. A known test harness fixture gap is not a product pass; it must be clearly documented and either corrected/verified or explicitly accepted by the owner with risk documented before production.

### 4.3 Content and workflow preservation gate

Confirm the certified release preserves:

- All six learning modules and approved instructional content.
- Module 7 capstone and certification workflows.
- Learner registration, login and optional international mobile number behaviour.
- Duplicate mobile numbers across different email accounts, as supported by the current design.
- Mobile OTP remains disabled unless the owner explicitly changes this decision.
- Learner progress and assessment persistence.
- Capstone catalogue, submission, versioning and resubmission.
- AI review and human approval separation.
- Existing Admin and RBAC workflows.
- SMTP/email workflows and certificate generation/verification.

### 4.4 Production configuration review

Inspect the actual `.env.production.example`, production Compose file, backend environment schema and deployment docs. Create the real production environment file only on the VPS or through a secure secret-management method.

The following are configuration categories, not a claim that every variable name below exists. Use exact names from the certified repository:

| Category | Production requirement |
|---|---|
| Environment mode | Explicit production mode; fail closed on missing required values |
| Database | Production-only PostgreSQL host, database, role and strong credentials |
| Public URL | `PUBLIC_APP_URL=https://orchestrai-academy.orchestrai.in` if this remains the current required variable |
| CORS / allowed origin | Exact production origin only; no wildcard unless specifically justified |
| SMTP | MilesWeb-approved SMTP host, port, TLS mode, sender and credentials |
| AI provider | Owner-approved provider credentials and usage controls; do not expose secrets to frontend |
| GitHub/evidence integration | Only required server-side credentials/scopes; never bake tokens into images |
| Session/auth | Strong production secrets, secure cookies, correct proxy/HTTPS awareness |
| Storage | Persistent private storage with correct ownership and permissions |
| Logging | Bounded log rotation and no secrets/learner-sensitive payloads in logs |
| Backups | Protected backup destination, retention, encryption and alerting |

Do not invent SMTP hostnames, ports, sender addresses, API keys or secret values. Obtain exact values from MilesWeb and the owner. Do not use development secrets in production.

### 4.5 Secret hygiene

- Keep `.env.production` and backend production secret files out of Git.
- Verify `.gitignore` and `.dockerignore` exclude all secret files and backup folders.
- Never pass secrets as Docker build arguments or bake them into image layers.
- Use least-privilege database credentials for the application runtime.
- Keep administrative database credentials separate from the application role.
- Restrict file permissions on VPS secret files (for example `chmod 600`, after confirming the deployment user/group model).
- Rotate any credential suspected to have been exposed.

## 5. Build once and create immutable release artifacts

### 5.1 Inspect actual production Compose configuration

From the repository root, inspect and validate the production file. Use the exact final file and required variable names:

```powershell
docker compose -f docker-compose.prod.yml config --services
```

Validate with a secure environment file available locally only if necessary. Do not paste resolved config output if it contains secrets. A sanitized structural validation is preferred.

Do not assume a development Compose file can be used for production. The current project documentation specifies `docker-compose.prod.yml` as a standalone production configuration.

### 5.2 Build the production images on the laptop

Build from the approved, clean, certified commit. Use the production Dockerfiles and the repository's documented build process. Example command (verify service names and build definitions first):

```powershell
docker compose -f docker-compose.prod.yml build
```

If production Compose requires runtime secrets, do not make them available to the build unless a documented build step genuinely requires a non-secret build argument. Runtime secrets should remain runtime-only.

Record for each application image:

- Image name and release tag.
- Source Git commit SHA.
- Build date/time (UTC).
- Dockerfile path.
- Local image ID.
- Registry digest or archive SHA-256.
- Build result and security/SBOM evidence if the project uses these tools.

Inspect images without printing secret environment values:

```powershell
docker image ls
```

```powershell
docker image inspect <IMAGE:TAG> --format '{{.Id}} {{json .RepoDigests}}'
```

### 5.3 Tagging and transfer strategy

Preferred: a private container registry with a least-privilege deployment token.

- Use a unique release tag that includes the release version and/or commit identifier.
- Push once and record the immutable registry digest.
- Configure MilesWeb to pull the exact digest.
- Do not rely on `latest` as the release identity.
- Do not put registry passwords in command history or this manual.

Alternative: secure image archive transfer when a private registry is not available.

Example pattern (adapt image names to the actual build output):

```powershell
docker save <FRONTEND_IMAGE:TAG> <BACKEND_IMAGE:TAG> -o academy-release.tar
Get-FileHash .\academy-release.tar -Algorithm SHA256
```

Transfer the archive using an approved secure channel (for example SCP over verified SSH). On the VPS, calculate SHA-256 before loading:

```bash
sha256sum academy-release.tar
docker load -i academy-release.tar
```

Compare the checksum with the laptop value. Record loaded image IDs. Remove the archive only after the deployment is verified and the owner approves cleanup; retain a protected copy according to release-retention policy.

Do not transfer development PostgreSQL volumes or local database dumps as part of application image promotion.

## 6. MilesWeb initial preparation

Only execute this section after explicit owner authorization for VPS changes.

### 6.1 Confirm resources and existing services

Use the read-only inventory in §2.2. Confirm:

- CPU, RAM and disk are adequate for frontend, backend, PostgreSQL, backups and logs.
- Docker Engine and Compose plugin are installed and supported.
- Ports 80/443 are available or their existing owner is understood.
- Firewall allows only required inbound traffic.
- Persistent storage location and free capacity are adequate.
- Existing websites/services will not be disrupted.
- DNS points to the correct server.

Do not proceed if disk space, memory, port ownership or existing hosting-panel interactions are unclear.

### 6.2 Install or update packages only if needed

Do not blindly run a broad upgrade or overwrite existing services. First inspect installed versions and the provider's supported Ubuntu configuration. If Docker, Compose, Nginx or Certbot are missing, use the official supported installation instructions for the verified Ubuntu release and record package versions.

Do not install a second Nginx if another supported reverse proxy/control panel already owns the public web ports.

### 6.3 Create application directory and permissions

The documented target is `/opt/orchestrai-academy`; verify it is appropriate and not already used by another deployment. Use a dedicated deployment user where practical. Restrict access to production secrets, backups and uploads. Do not recursively change ownership of existing system or hosting-panel directories.

### 6.4 Transfer deployment assets

Transfer only the approved release assets:

- Production Compose file and required proxy configuration.
- Release image(s), or access to the private registry.
- Non-secret deployment scripts and documentation needed for operations.
- A production environment template, not populated secrets.

Do not clone or copy unreviewed development files onto production. Do not transfer `.env`, learner exports, development backups or test fixtures.

## 7. Production database provisioning and migrations

### 7.1 Separate production PostgreSQL

Provision a new independent production PostgreSQL instance using the exact version and configuration specified by the certified production Compose file. The production database must have:

- A persistent Docker volume or approved persistent disk mount.
- Strong database-admin and application-role credentials.
- Application role with only required privileges.
- No public port exposure.
- Health check and restart policy.
- Disk monitoring and backup coverage.

Never point production backend at the laptop database or development database. Never restore the development reset backup into production.

### 7.2 First deployment and migration order

Before applying migrations:

1. Confirm production database identity and hostname from inside the production network.
2. Confirm the database is empty/new or that its existing data status is explicitly understood.
3. Take a pre-migration backup if any production data already exists.
4. Review the migration list and the exact migration runner used by the certified release.
5. Confirm migration ordering and compatibility.
6. Confirm the application runtime role has the required migration permissions only for the migration operation, if the architecture separates roles.
7. Apply migrations once through the documented application procedure.
8. Verify migration ledger and schema state.
9. Start/recreate application services only in the approved order.

The Academy project has reported 29 migrations successfully applied on fresh disposable PostgreSQL databases. Verify the exact count and migration IDs in the release being deployed; do not hardcode 29 as a permanent future count.

Do not edit an already-applied migration. Add a new forward migration when a schema change is approved.

### 7.3 Migration safety and rollback

An image rollback does not reverse database schema changes. Before each production release, classify migrations as backward-compatible or requiring a maintenance window/forward-fix plan.

- Prefer expand → deploy compatible code → backfill if needed → contract in a later release.
- Do not automatically run destructive down migrations in production.
- Keep a verified pre-deployment database backup.
- If a migration fails, stop and preserve logs/state; do not repeatedly rerun blindly.
- Restore only under an explicit incident-recovery decision, after verifying the target database and backup.

## 8. First production launch

Use the actual certified production Compose file and exact image references. Do not invent service names or assume `--build` is appropriate on the VPS; images should already have been built and certified on the laptop.

A typical command pattern, after verifying paths, environment-file names and Compose service names:

```bash
cd /opt/orchestrai-academy
docker compose -f docker-compose.prod.yml --env-file .env.production config --services
docker compose -f docker-compose.prod.yml --env-file .env.production up -d
```

If the project requires a distinct backend runtime environment file, use its exact documented location and variable mapping. Ensure no secret values are printed to the terminal transcript.

Check status:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production ps
```

Inspect recent logs without dumping secrets:

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=100 frontend

docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=150 backend

docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=100 postgres
```

Use actual service names if they differ. Confirm health checks pass before routing public traffic.

## 9. Reverse proxy and TLS activation

Only after the containers pass local health checks on the VPS:

1. Verify frontend container's loopback binding and internal port.
2. Verify backend is reachable only over the Docker network and is not public.
3. Verify the frontend Nginx handles SPA routes and `/api/*` proxying.
4. Install/enable the approved host reverse-proxy site configuration.
5. Run the proxy's syntax test before reload.
6. Reload, do not blindly restart unrelated web services.
7. Obtain TLS certificate for `orchestrai-academy.orchestrai.in` after DNS and HTTP challenge routing are correct.
8. Verify HTTPS and certificate chain.
9. Verify automated certificate renewal using a dry run.

Do not overwrite unrelated Nginx sites or panel-managed configuration. Keep a copy of the prior proxy configuration and a rollback command before changing it.

## 10. Production application configuration and smoke tests

### 10.1 URL and security configuration

Confirm the final release's exact environment variable names. In particular:

- Public application URL should be `https://orchestrai-academy.orchestrai.in` if `PUBLIC_APP_URL` remains the configured variable.
- CORS/allowed origin should be the exact HTTPS production origin.
- Secure cookies, proxy trust and HTTPS-aware session settings must match the proxy topology.
- No localhost fallback should be active for production public URLs.
- No development credentials or debug settings should be enabled.
- Registration remains global, mobile optional, and mobile OTP disabled according to the current owner decision unless explicitly changed later.

### 10.2 Health and routing checks

Use actual health endpoint paths from the certified backend routes. The historical guide used `/api/health`; verify that route still exists.

Example checks:

```bash
curl -fsS -o /dev/null -w '%{http_code}\n' https://orchestrai-academy.orchestrai.in/
```

```bash
curl -fsS -o /dev/null -w '%{http_code}\n' https://orchestrai-academy.orchestrai.in/api/health
```

A 200 response alone does not certify the application. Also verify:

- Frontend assets load without console errors.
- API calls route through the intended proxy.
- Backend health/readiness passes.
- Database connectivity is healthy.
- Migration ledger matches the release.
- No public PostgreSQL/backend bypass exists.
- Existing production data is present and unchanged where applicable.

### 10.3 Controlled smoke tests

After owner approval, use a designated production test account or an explicitly approved smoke-test procedure. Do not create unnecessary public learner accounts or send real emails during smoke testing.

Verify a minimal safe set:

- Landing page and navigation.
- Learner login (no destructive changes).
- Learner dashboard and read-only module access.
- Admin login and role boundaries.
- Read-only capstone catalogue.
- Health/readiness and database connectivity.
- Certificate verification for a known approved test certificate, if one exists and owner authorizes access.

Do not submit capstones, change learner progress, issue certificates or send emails as production smoke tests unless separately approved.

## 11. Production backup and recovery strategy

### 11.1 Critical distinction: backup is not reset

The existing Admin **Reset Development Database** capability is for development testing. It is not a production backup/restore console and must remain unavailable/blocked in production.

Production must never expose a routine destructive reset action. A production backup/recovery capability is a separate operational concern, but it should reuse the same application/database technology where safely possible—not create a second Academy application.

### 11.2 Backup scope

A complete recovery set must include all persistent state required to restore the service:

- PostgreSQL database dump, including schema, data, roles/ownership strategy as appropriate, and migration ledger.
- Private uploaded files/storage volume, if the deployed release uses one.
- Production Compose file and non-secret deployment configuration.
- Secret/configuration recovery procedure (secrets themselves stored in a secure password manager/secret store, not inside the backup archive unless encrypted under a separate key policy).
- TLS/proxy configuration and certificate recovery procedure, while protecting private keys.

Do not assume backing up PostgreSQL alone is sufficient if private files live in a separate volume.

### 11.3 Backup policy

Before public launch, agree and record:

- Backup frequency (for example daily full database backup, with more frequent backups/WAL archiving if the required RPO demands it).
- Retention period and number of copies.
- Encryption at rest and in transit.
- Off-server destination (object storage or a separate secure backup host).
- Access control and key custody.
- Monitoring and failure alerts.
- Restore-point objective (RPO) and recovery-time objective (RTO).

A backup stored only on the same VPS/disk is not sufficient protection against VPS loss, compromise or disk failure. MilesWeb provider snapshots can be an additional layer, not the only database backup.

### 11.4 Existing Academy backup scripts — verify before use

The Academy `DEPLOYMENT.md` has documented:

- `server/scripts/db-backup.sh`
- `server/scripts/db-restore.sh`
- a `backend_uploads` volume archive in addition to the database dump
- retention via `BACKUP_RETENTION_DAYS`

These names and behaviours must be verified against the certified repository at deployment time. Do not assume they remain unchanged or that they are production-certified merely because they appear in older documentation.

Before using a script on production:

1. Inspect its source and all invoked commands.
2. Verify target Compose project, container, database and volume identities.
3. Confirm it does not point to development defaults or print secrets.
4. Confirm output path, ownership, permissions and available disk.
5. Test against a disposable database and isolated file volume.
6. Verify checksum and perform an isolated restore test.
7. Confirm off-server copy and alerting.

### 11.5 Backup verification and restore testing

A successful dump command or checksum is not proof of recoverability. Regularly restore to an isolated, disposable PostgreSQL instance and verify:

- Database starts and accepts connections.
- Expected schemas/tables exist.
- Migration ledger is intact.
- Representative row counts and relationships are plausible.
- Authentication records and critical learner/capstone/certificate records are present.
- Private file archive restores and file counts/checksums match.
- The application can connect to the restored isolated environment.

**Never test restore by overwriting the live production database.**

### 11.6 Production restore authorization

A production restore is a controlled disaster-recovery operation, not an ordinary Admin click. Require:

- Explicit owner authorization.
- Incident reason and selected restore point.
- Verified backup checksum and successful isolated restore evidence.
- Exact target hostname/database/container confirmation.
- Fresh pre-restore snapshot/backup where feasible.
- Maintenance window and user communication plan.
- Documented recovery steps and rollback/abort criteria.
- Post-restore data-integrity and application verification.

No production restore or reset may be initiated by an automated prompt or routine test without explicit owner approval.

## 12. Production monitoring and routine operations

At minimum monitor:

- VPS CPU, RAM, disk and inode usage.
- PostgreSQL volume growth and connection health.
- Container health/restart count.
- Application/API error rate and response time.
- Reverse-proxy 4xx/5xx rates.
- TLS expiry and renewal.
- Backup job success, age of latest off-server backup and restore-test date.
- SMTP delivery failures and notification ledger.
- AI provider usage, rate limits and cost exposure.
- Authentication anomalies and Admin/security audit events.
- Docker/container logs with rotation and retention.

Avoid logging passwords, tokens, session cookies, full private learner submissions or unnecessary personal information.

Set up alerts for disk exhaustion, failed backups, unhealthy services, repeated backend crashes, TLS expiry and unusual API/AI usage.

## 13. Release deployment and update procedure

For every future release:

1. Complete development work and regression tests.
2. Complete relevant E2E/regression certification.
3. Obtain owner release authorization.
4. Commit/push approved source changes as authorized.
5. Build frontend/backend images once from the approved commit.
6. Record image IDs/digests and checksums.
7. Transfer/publish the images securely.
8. Inspect current MilesWeb production state and running image digests.
9. Take and verify a fresh production backup (database and private files).
10. Review migration compatibility and rollback/forward-fix plan.
11. Pull/load the exact approved image digest.
12. Apply approved migrations using the controlled process.
13. Recreate only the required frontend/backend services; preserve PostgreSQL and persistent volumes.
14. Verify container health, proxy, TLS, API, database and migration state.
15. Run approved, non-destructive production smoke tests.
16. Compare running image digests with the release manifest.
17. Monitor logs/metrics and backup status.
18. Record deployment time, source commit, image digests, migrations and outcome.

Do not run broad `docker compose down` if it creates avoidable downtime; prefer targeted service recreation after understanding dependencies. Never use `down -v` in production.

## 14. Rollback and incident response

### 14.1 Application image rollback

If the new application image is unhealthy and the database migration is backward-compatible:

1. Stop further rollout.
2. Preserve logs and deployment evidence.
3. Re-point Compose to the previously recorded image digest.
4. Recreate only the affected application services.
5. Verify health, API, frontend and database connectivity.
6. Record the incident and root cause.

### 14.2 Database migration incompatibility

Do not assume image rollback reverses schema changes. If a migration is not backward-compatible, follow the pre-approved recovery plan. Prefer a forward fix when safe. Database restore requires the explicit production recovery authorization in §11.6.

### 14.3 Incident safeguards

- Do not delete volumes or run Docker prune as an emergency reflex.
- Do not overwrite production `.env` with a local file.
- Do not restore development data into production.
- Do not change DNS until the rollback target and TLS plan are understood.
- Preserve database dumps, logs and image artifacts needed for investigation.

## 15. Troubleshooting reference

### 15.1 Container unhealthy

```bash
docker compose -f docker-compose.prod.yml --env-file .env.production ps

docker compose -f docker-compose.prod.yml --env-file .env.production logs --tail=150 <SERVICE>
```

Check health-check command, environment validation, DB readiness, network aliases, permissions and resource exhaustion. Do not print environment values.

### 15.2 Frontend loads but API fails

Check:

- Frontend Nginx `/api` proxy target and path rewrite.
- Backend service name/port on Docker network.
- Backend health and logs.
- Production CORS/allowed origin.
- Public URL and proxy trust settings.
- Whether host proxy forwards the original Host and HTTPS headers correctly.

Do not expose the backend port publicly as a workaround.

### 15.3 Database connection fails

Check:

- PostgreSQL container health.
- Compose network and database service hostname.
- Database name and application role.
- Secret consistency between Compose and backend runtime.
- Migration state and database permissions.
- Disk space and PostgreSQL logs.

Never solve a connection issue by opening PostgreSQL to the internet.

### 15.4 Disk space pressure

Inspect Docker usage and filesystem before cleanup:

```bash
df -h
docker system df
docker ps -a
docker image ls
docker volume ls
```

Do not prune volumes or remove previous release images/backups until the owner-approved retention and rollback policy is checked.

## 16. Production go-live checklist

### Release and certification
- [ ] Final Academy E2E certification completed and report accepted.
- [ ] All production-blocking defects closed.
- [ ] Known test failures explicitly resolved or owner-accepted with documented risk.
- [ ] Approved source commit identified and pushed.
- [ ] Working tree clean at release commit.
- [ ] Production Docker Compose validated.
- [ ] Exact frontend/backend image digests recorded.
- [ ] No secrets or learner data in images/artifacts.

### VPS and networking
- [ ] MilesWeb VPS identity and OS verified.
- [ ] CPU/RAM/disk capacity checked.
- [ ] Existing services and ports 80/443 checked.
- [ ] Docker/Compose versions checked.
- [ ] SSH identity and host key verified.
- [ ] DNS A record points to intended VPS.
- [ ] Firewall permits only required inbound ports.
- [ ] PostgreSQL and backend are not publicly exposed.

### Production configuration and database
- [ ] Production environment variables reviewed against code.
- [ ] Strong unique secrets configured securely.
- [ ] SMTP configuration verified with owner-approved test.
- [ ] AI/GitHub credentials configured only if required and authorized.
- [ ] Production PostgreSQL provisioned independently.
- [ ] Persistent volumes and permissions verified.
- [ ] Migration plan reviewed and approved.
- [ ] Migrations applied and ledger verified.
- [ ] Development reset is blocked in production.

### TLS, backup and recovery
- [ ] Reverse proxy configured without disrupting existing sites.
- [ ] HTTPS certificate issued and valid.
- [ ] Renewal dry run successful.
- [ ] Database and private-file backup process verified.
- [ ] Off-server encrypted backup destination configured.
- [ ] Isolated restore test successful.
- [ ] RPO/RTO and retention agreed.
- [ ] Production restore authorization procedure documented.

### Launch verification
- [ ] Frontend and backend healthy.
- [ ] Public landing page and static assets load.
- [ ] API health/readiness passes.
- [ ] Learner and Admin authentication verified safely.
- [ ] RBAC and learner isolation verified.
- [ ] Database and migrations healthy.
- [ ] No Firebase dependency or Firebase runtime configuration.
- [ ] Production image digests match certified release manifest.
- [ ] Logs rotate and monitoring/alerts are active.
- [ ] Owner explicitly authorizes public go-live.

## 17. One-time information to capture and keep privately

| Item | Value to record |
|---|---|
| MilesWeb portal URL | Verify from owner's bookmark/portal |
| VPS service ID/name | Verify from MilesWeb panel |
| VPS IP | Verify current value; historical `45.195.243.91` |
| OS/kernel | Capture from VPS |
| CPU/RAM/disk | Capture from VPS |
| SSH user and port | Verify; never record password/private key |
| Project directory | Confirm `/opt/orchestrai-academy` or approved alternative |
| Docker/Compose versions | Capture from VPS |
| Existing Nginx/control panel | Capture current owner and configuration |
| DNS A record | Verify `orchestrai-academy.orchestrai.in` |
| Production Compose services | Capture exact names from release |
| Image registry/transfer method | Decide and record |
| PostgreSQL image/version | Read from certified Compose |
| Persistent volume names | Read from certified Compose and VPS |
| Production secret storage | Record location/method, never values |
| SMTP host/port/TLS/sender | Obtain from MilesWeb/owner; never record password |
| Backup destination | Choose secure off-server destination |
| Backup retention | Owner-approved policy |
| RPO/RTO | Owner-approved targets |
| Release commit and image digests | Record for each deployment |

## 18. Future-session instructions

Any future assistant or engineering session using this manual must:

1. Read this manual before proposing MilesWeb commands.
2. Preserve the one-codebase / same-certified-images promotion model.
3. Treat all server facts marked unverified as requiring confirmation, not guesses.
4. Use the current repository's Dockerfiles, Compose files, scripts and environment schema as the authority for exact commands.
5. Never import Enterprise OMG-specific paths, containers, domains, database names or tenant assumptions into Academy.
6. Never perform deployment, DNS changes, production migrations, backup restore, email sends, AI calls, certificate issuance or destructive operations without explicit owner authorization.
7. Keep development and production data separate.
8. Keep the Development Database Reset blocked in production.
9. Prefer a single controlled deployment runbook over repeated speculative audits or unnecessary architecture redesign.
10. Record evidence, image digests, migration IDs and deployment outcomes.

---

## 19. Current status and deployment boundary (2 December 2026)

| Area | Current known status |
|---|---|
| Firebase legacy removal | Reported complete and committed/pushed |
| Global registration enhancement | Reported complete and committed/pushed |
| Latest reported Academy commit | `3dc21a86dea712abfae7708c8b5df1cd1f3bbb95` |
| Local Docker application | Rebuilt/recreated and registration UI verified |
| Development database reset | Owner executed successfully; reset report showed 2,337 records removed, 43 post-conditions and 3 health checks passed |
| E2E certification | In progress; not yet certified at time this manual was prepared |
| MilesWeb VPS inspection | Not performed / unverified in the available Academy readiness records |
| MilesWeb production deployment | Not performed |
| Production backup/restore | Must be verified and operationalized before go-live |

The commit SHA above is the latest one reported in the project conversation; verify the actual repository HEAD and remote before any future release. Do not treat this manual as proof that the VPS has been configured or deployment has occurred.

**Next milestone:** complete and accept the final E2E certification. Then perform a controlled, owner-authorized MilesWeb readiness inspection and production deployment using this manual. Do not deploy while E2E remains incomplete.

---

**End of manual — OrchestrAI Academy / MilesWeb**
