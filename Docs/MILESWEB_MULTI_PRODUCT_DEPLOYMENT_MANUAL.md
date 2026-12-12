# MilesWeb Multi-Product Deployment Manual
## Reusable enterprise / SaaS application hosting standard for OrchestrAI

**Document type:** Operational deployment standard and reusable runbook  
**Version:** 1.0  
**Prepared:** 7 December 2026  
**Platform baseline:** MilesWeb VPS, Ubuntu 24.04 LTS, Docker Engine and Docker Compose  
**Reference implementation:** Existing Enterprise OMG + planned OrchestrAI Academy deployment  
**Intended users:** OrchestrAI owner, app-window coding agents, deployment engineers, QA and operations reviewers

---

## 0. Purpose and operating contract

This is the reusable, authoritative deployment manual for onboarding, operating, upgrading, recovering and decommissioning multiple independent OrchestrAI products on one MilesWeb VPS.

Its purpose is to prevent future deployments from repeating the infrastructure discovery, architecture debates, Docker/network investigations, Nginx design work, migration-tool discovery, image-transfer problems, backup analysis and operational decisions already completed for the OMG/Academy hosting programme.

A future app window or engineer receiving this document must understand the target architecture and execute the applicable runbook without redesigning it from scratch.

### 0.1 Core outcome

Host multiple independent enterprise/SaaS applications on one VPS while sharing only deliberately selected infrastructure:

- One public ingress / TLS-terminating Nginx gateway.
- One host firewall policy.
- One Docker daemon and host operating system.
- One optional off-server backup destination, partitioned by application.
- One common operational monitoring approach.

Every product remains independently deployable and recoverable, with its own:

- Source repository and release identity.
- Docker Compose project.
- Frontend, backend and database services as applicable.
- Private Docker network.
- Persistent volumes.
- Production environment/secrets.
- Database migration lifecycle.
- Backup and restore process.
- Resource limits and health checks.
- Domain, TLS certificate and gateway configuration file.
- Release history and rollback procedure.

**Shared infrastructure is not shared application state.** Do not merge application databases, credentials, volumes, backend processes, business logic or release cycles.

### 0.2 Mandatory preservation principles

1. Never modify an existing product's database, volumes, secrets, containers or application workflows merely to onboard another product.
2. Never replace the existing shared gateway with a new proxy stack as part of routine onboarding.
3. Never expose application databases to the public internet.
4. Only the application component that must receive gateway traffic (normally its frontend/reverse-proxy container) joins the shared gateway network. Its backend and database stay on the application's private network unless a separately reviewed architecture explicitly requires otherwise.
5. Never build production application images on the VPS. Build and certify on the approved build machine, transfer the images, and run those exact images on the VPS.
6. Use immutable release tags based on the approved source commit. Do not use `latest` as a release identity.
7. Do not run migrations automatically on every backend start.
8. Never assume a migration can be rolled back. Inspect actual migration code and use a controlled recovery procedure.
9. Backups are not proven until restore has been tested.
10. Every shared-gateway change must be validated before application and followed by a health check of every already-hosted product.
11. Preserve existing product UI, learning content, RBAC, workflows and data unless the product owner explicitly authorizes a change.
12. Report evidence and actual state. Never convert a proposed design, successful build, or container start into a claim of production certification.

### 0.3 Execution and approval boundary

This manual defines the standard approach; it is not blanket authorization to perform every live or destructive operation.

An app window should proceed with safe, reversible, product-local preparation and testing. It must stop for explicit owner approval before any action that:
- Changes the shared live Nginx gateway.
- Interrupts or restarts the Docker daemon or existing applications.
- Changes firewall, SSH access, DNS or live TLS routing.
- Drops, overwrites, restores or irreversibly changes production data.
- Recreates or restarts another product's containers.
- Deletes backups, images, volumes, keys or production resources.
- Sends real customer/learner emails, invokes billable/external AI services, or performs other externally visible actions not already authorized.

When an approval is needed, isolate that specific action. Continue independent, safe work rather than suspending the entire deployment.

---

## 1. Reference MilesWeb environment

The following facts were verified during the December 2026 hosting-readiness work. They are a **historical reference baseline**, not a substitute for a fresh read-only inventory before a later deployment.

| Item | Verified reference state | Operational treatment |
|---|---|---|
| VPS | MilesWeb VPS, Ubuntu 24.04.5 LTS | Reconfirm OS and capacity before onboarding |
| Public IP | `45.195.243.91` | Reconfirm DNS and provider allocation |
| CPU / RAM / disk | 2 vCPU / about 7.8 GiB RAM / about 98 GB disk | Re-measure current usage and remaining headroom |
| Docker | Engine 29.9.2; Compose v5.6.1 at audit time | Record current versions; don't upgrade as part of an app deploy without approval |
| Existing product | Enterprise OMG | Treat as live and protected |
| Shared ingress | Container `omg-proxy`, Nginx `1.27-alpine`, owns host ports 80/443 | Extend its configuration; do not replace it |
| Host Nginx | None found at audit time | Do not assume host-level Nginx exists |
| Firewall | UFW default-deny inbound; 22/80/443 allowed | Reconfirm; new apps do not need extra public ports |
| TLS renewal | Certbot and `certbot.timer` active | Reuse the established renewal mechanism; verify new cert is included |
| OMG domain | `aigovernance-omg.orchestrai.in` | Existing service must remain healthy |
| Academy domain | `orchestrai-academy.orchestrai.in` | Planned/target deployment domain; verify current DNS |
| Academy VPS path | `/opt/orchestrai-academy` | Reference path; verify actual path |
| OMG proxy healthcheck | Historical false-positive due to HTTP redirect/TLS hostname mismatch in its local wget check | Real domain response was working; do not conflate healthcheck status with public service availability |
| OMG backups | Daily local backups of main DB plus 11 tenant DBs verified at audit time | Off-server copy and restore evidence remain separate controls |
| Off-server backup | Not configured in the verified baseline | Do not claim disaster recovery until provisioned and restore-tested |

### 1.1 Mandatory pre-deployment inventory

Run and record read-only checks before every new product, major upgrade or shared infrastructure change. Commands below are examples; adapt paths only after inspecting the actual host.

```bash
date -Is
hostnamectl
uname -a
df -h
free -h
nproc
docker version
docker compose version
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
docker network ls
docker volume ls
docker stats --no-stream
sudo ufw status verbose
systemctl status certbot.timer --no-pager
```

Inspect the shared gateway without changing it:

```bash
docker inspect omg-proxy
docker exec omg-proxy nginx -T
docker inspect omg-proxy --format '{{json .NetworkSettings.Networks}}'
```

Inspect each existing product's Compose project, containers, networks and volumes using its actual deployment directory and Compose file. Do not infer backend or database reachability from a successful homepage response. Test each required path explicitly.

Record:
- Current product domains and HTTP/TLS responses.
- Current running containers, images, health and restart policies.
- Compose project names and exact Compose files.
- Docker network names and aliases.
- Named volumes and mount destinations.
- Gateway config tree and certificate paths.
- Existing backup jobs, destinations, retention and last successful restore.
- Host CPU, RAM, disk and Docker log usage.
- Existing ports and firewall rules.
- Any known pre-existing defects, so they are not misreported as regressions.

**No-go:** If the inventory cannot distinguish current production resources from proposed/new resources, stop before making changes.

---

## 2. Target multi-product architecture

### 2.1 Shared infrastructure layer

The shared host provides:

1. **Nginx gateway:** existing `omg-proxy` container; TLS termination and host-based routing.
2. **Host firewall:** UFW; normally only SSH (22), HTTP (80) and HTTPS (443) inbound.
3. **Docker Engine:** shared runtime; products use separate Compose projects.
4. **Certbot renewal:** existing timer and certificate workflow, verified for each domain.
5. **Off-server backup destination:** optional common storage target, but with separate product namespaces and credentials.
6. **Host monitoring and log policy:** common infrastructure, introduced with explicit change control because daemon-level changes can affect all products.

### 2.2 Per-product isolation layer

Each product has its own independent stack. Example:

```text
Internet
   |
UFW (22 / 80 / 443 only)
   |
omg-proxy (Nginx TLS gateway)
   |             |                  |
OMG vhost    Academy vhost      Future app vhost
   |             |                  |
gateway network (public-facing frontend aliases only)
   |             |                  |
OMG frontend  Academy frontend   Future frontend
   |             |                  |
OMG private   Academy private   Future private
network       network           network
   |             |                  |
backend       backend            backend
   |             |                  |
database      database           database

Separate per-product:
- Compose project
- named volumes
- .env / secrets
- migration lifecycle
- backup script and namespace
- immutable images and release records
- resource limits and health checks
```

The diagram is logical, not proof of the current live network topology. Inspect actual Docker networks and service attachments before applying any configuration.

### 2.3 Network membership rule

- The gateway joins a shared Docker network named `gateway` (or the exact established name verified on the host).
- Each product's frontend service joins:
  - its own product-private network; and
  - the shared gateway network with a unique, explicit alias.
- Product backend and database services remain only on the product-private network.
- Do not connect the database to `gateway`.
- Do not attach the backend to `gateway` merely for convenience.
- Do not assume a Compose network's actual Docker name from its YAML key. Compose project prefixes may change the effective name. Inspect it.
- If an existing product has a different topology, document the exception and verify it rather than silently changing it.

Example conceptual Compose fragment (adapt to the application's actual Compose file and verified network name):

```yaml
services:
  frontend:
    networks:
      product-private:
      gateway:
        aliases:
          - academy-frontend

  backend:
    networks:
      - product-private

  postgres:
    networks:
      - product-private

networks:
  product-private:
    driver: bridge
  gateway:
    external: true
    name: gateway
```

The `gateway` network name above is a standard target name, not a claim that the network already exists. Create or adopt it only through the approved shared-gateway implementation and verify the live name before use.

---

## 3. Naming, paths and release identity

### 3.1 Naming standard

Use stable, lowercase, hyphenated names.

| Resource | Pattern | Example |
|---|---|---|
| Product slug | `<product>` | `orchestrai-academy` |
| Deployment path | `/opt/<product>` | `/opt/orchestrai-academy` |
| Compose project | exact fixed slug | `orchestrai-academy` |
| Private Docker network | `<product>-private` (or Compose-generated equivalent) | `orchestrai-academy-private` |
| Frontend gateway alias | `<product>-frontend` | `academy-frontend` |
| Gateway file | numbered product file | `10-academy.conf` |
| Backend image | `<product>-backend:<git-sha>` | `orchestrai-academy-backend:<sha>` |
| Frontend image | `<product>-frontend:<git-sha>` | `orchestrai-academy-frontend:<sha>` |
| Migration image | `<product>-migrate:<git-sha>` | `orchestrai-academy-migrate:<sha>` |
| Backup namespace | `/<product>/` | `/academy/` |
| Domain | product-specific FQDN | `orchestrai-academy.orchestrai.in` |

### 3.2 Always pin the Compose project name

Compose derives a default project name from the directory basename if no explicit project name is set. Laptop and VPS paths can differ (for example, `Orchestrai Academy` vs `/opt/orchestrai-academy`), producing different default image tags and resource names.

Therefore:
- Choose one stable project slug.
- Pass `-p <product-slug>` on every Compose command.
- Use the same `-p` value in deployment, status, logs, backup, restore, migration and rollback procedures.
- Consider adding a top-level Compose `name:` only if deliberately adopted and tested; do not rely on directory names.
- Confirm effective images and project name with `docker compose config` / `docker compose config --images`.

Example:

```bash
docker compose -f docker-compose.prod.yml \
  --env-file .env.production \
  -p orchestrai-academy config --images
```

### 3.3 Git release identity

Every production release must identify:
- Repository URL/name.
- Approved branch and exact commit SHA.
- Git tag/release label if used.
- Clean/dirty working tree status.
- Build tool versions.
- Test/build results.
- Image IDs and archive checksums.
- Deployment timestamp and operator.

Never deploy from an uncommitted working tree or an unidentified local build.

---

## 4. Shared Nginx gateway standard

### 4.1 One gateway, one configuration file per product

The existing gateway is extended, not replaced.

Target organization:

```text
nginx configuration tree
  conf.d/
    00-omg.conf
    10-academy.conf
    20-thirdeye.conf
    30-future-product.conf
```

The exact include structure and live file locations must be discovered with `nginx -T` and container inspection. Do not create a `conf.d` directory or move files based only on this illustrative layout.

Rules:
- One product owns one clearly named server-block file.
- Never edit another product's file during routine onboarding.
- Existing OMG blocks are preserved byte-for-byte when first refactoring the current single-file configuration, except for the explicitly approved structural move.
- Keep a dated backup of the entire live configuration tree before every change.
- Each product gets its own HTTP and HTTPS server blocks as required.
- ACME challenge routing and HTTP-to-HTTPS redirect behaviour must be tested.
- TLS certificates remain per-domain/per-product; the gateway terminates TLS but is not a product's certificate authority or general secret store.
- Preserve existing security headers, proxy headers, timeouts, request-size settings and SSE behaviour where applicable.

### 4.2 Server-block template (illustrative)

The following is a structural example only. Replace domain, upstream alias, certificate paths and application-specific routes with verified values. Confirm the complete Nginx syntax and upstream reachability before use.

```nginx
server {
    listen 80;
    server_name <product-domain>;

    location ^~ /.well-known/acme-challenge/ {
        root <verified-acme-webroot>;
    }

    location / {
        return 301 https://$host$request_uri;
    }
}

server {
    listen 443 ssl http2;
    server_name <product-domain>;

    ssl_certificate     <verified-fullchain-path>;
    ssl_certificate_key <verified-private-key-path>;

    location / {
        proxy_pass http://<product-frontend-alias>:80;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Forwarded-Host $host;
    }
}
```

Do not copy this template blindly. In particular:
- The actual gateway's ACME webroot and certificate mounts must be inspected.
- The correct `listen` directives must match the existing Nginx build/configuration.
- SSE/WebSocket applications need their own correct upgrade, buffering and timeout directives.
- The gateway's `X-Forwarded-For` behaviour must prevent client-supplied values from being blindly trusted. The existing OMG gateway used overwrite-style `$remote_addr`; preserve that security property unless a separately verified proxy chain requires another design.
- The application frontend may itself proxy to its backend. Review the full forwarded-header chain and backend trusted-proxy implementation. Do not assume changing only the gateway is sufficient.
- Never configure a broad trusted-proxy wildcard without a documented need and verified network boundary.

### 4.3 Complete configuration validation

Before a live gateway change:
1. Copy the complete live Nginx configuration tree out of the gateway container.
2. Make proposed edits in a separate staging copy.
3. Provide dummy/test certificate and webroot material only in the disposable test environment where required.
4. Test the complete configuration tree in a disposable container pinned to the same Nginx version as production (reference: `nginx:1.27-alpine`).
5. Run `nginx -t`.
6. Run `nginx -T` and retain the full output.
7. Check each domain/listen-port combination, not merely the number of occurrences of each `server_name`.
8. Verify ACME challenge and HTTP redirect blocks.
9. Diff the effective OMG server blocks against the pre-change baseline; explain every difference.
10. Confirm all upstream names resolve on the intended Docker network in a test topology. Syntax success alone does not prove live upstream reachability.
11. Record the test container image/version and exact configuration hash.

### 4.4 Live gateway application

A live gateway change requires explicit owner approval and a maintenance/rollback plan.

1. Confirm the current gateway is responding and record each hosted product's baseline response.
2. Back up the full live Nginx configuration tree, including metadata and a checksum.
3. Apply only the already-validated configuration.
4. Run `nginx -t` inside the live container.
5. Apply a graceful reload (`nginx -s reload`), not an unnecessary container restart.
6. Verify each hosted product's domain independently, including the existing OMG domain.
7. Verify TLS, redirect, application route and any backend/SSE route relevant to the product.
8. If any existing product regresses, restore the saved configuration and gracefully reload. Recheck all products.
9. Record before/after checks and final config hash.

A successful `nginx -t` does not prove upstream reachability, correct application behaviour or correct TLS delivery. Those require separate tests.

### 4.5 Gateway rollback

- Restore the exact backed-up configuration tree.
- Run `nginx -t`.
- Gracefully reload.
- Verify every previously hosted product, not only the product being onboarded.
- Do not remove application containers or databases as a gateway rollback.
- If the old config cannot be restored cleanly, stop and use the host/provider recovery route; do not improvise repeated live edits.

---

## 5. DNS, ports and TLS

### 5.1 DNS

For each new product:
1. Owner confirms the intended FQDN.
2. Create/verify its A record against the current VPS public IP.
3. Check authoritative and recursive DNS resolution.
4. Check for stale AAAA records if the VPS is not configured for IPv6.
5. Confirm the hostname reaches the expected VPS before requesting a certificate.
6. Record DNS TTL and observed answers.

Never invent a domain or assume wildcard DNS is sufficient.

### 5.2 Public ports

- Normally only 22, 80 and 443 are exposed on the host.
- Product frontend/backend/database ports must not be published publicly.
- If a product requires a temporary diagnostic binding, require explicit approval, bind to loopback where possible, time-limit it, document it and remove it immediately after use.
- PostgreSQL should remain private to its product network. Do not publish port 5432 as a deployment shortcut.

### 5.3 TLS issuance and renewal

Reuse the existing Certbot installation, webroot pattern, certificate mounts and `certbot.timer` only after verifying their current configuration.

For each product:
1. Confirm DNS and ACME challenge routing.
2. Verify the exact webroot mount/path used by the gateway and Certbot.
3. Issue the certificate using the established webroot method.
4. Verify the certificate's SAN includes the product domain and its validity dates.
5. Confirm the gateway can read the certificate/key at the mounted path.
6. Run Nginx syntax test and graceful reload after certificate integration.
7. Verify external HTTPS and HTTP-to-HTTPS redirect.
8. Run `certbot renew --dry-run` when appropriate.
9. Confirm the existing renewal timer covers the new certificate; do not create duplicate timers without reason.
10. Record renewal ownership and alerting.

Do not claim renewal is monitored merely because `certbot.timer` is active. Timer execution and successful renewal outcome are separate checks.

---

## 6. Application container and Compose standard

### 6.1 Service model

Typical product stack:
- `frontend`: public-facing UI or product-specific reverse proxy; joins product-private and shared gateway networks.
- `backend`: application API; joins product-private network only.
- `postgres` or other database: product-private network only; no public port.
- Optional workers/queues: remain product-private unless there is a documented network need.

A product may have a different service topology. Review the actual architecture; do not force a three-service pattern where it is inappropriate.

### 6.2 Compose requirements

- Unique Compose project name.
- Unique container names only if deliberately managed; avoid collisions.
- Product-specific named volumes.
- Product-specific private network.
- External gateway network only for the public-facing frontend.
- Restart policies appropriate to the application.
- Health checks that test actual service readiness rather than a misleading redirect.
- Resource limits based on measured use and host headroom.
- No hardcoded production secrets.
- No public database port.
- Logs configured with bounded rotation where supported.
- No migration or admin-bootstrap task automatically run by every application replica at startup.

Validate the resolved Compose model before deployment:

```bash
docker compose -f docker-compose.prod.yml \
  --env-file .env.production \
  -p <product-slug> config

docker compose -f docker-compose.prod.yml \
  --env-file .env.production \
  -p <product-slug> config --images
```

Inspect the resolved networks, image names, volumes, ports, environment variable names and health checks. Do not print secret values into retained logs.

### 6.3 Production secrets

- Keep production environment files outside Git and outside the Docker build context where possible.
- Set restrictive ownership and permissions (normally root-owned, mode `600`, subject to the actual deployment user model).
- Never bake secrets into image layers or build arguments.
- Never paste passwords into prompts, reports, source code or shell command history.
- Prefer a protected env file or controlled secret-injection mechanism over placing full credentials in a command string.
- Avoid commands that echo or print secret values.
- Use distinct secrets for each product and environment.
- Rotate a secret if it is exposed in a log, transcript, shell history, image or repository.
- Keep SMTP credentials and AI-provider credentials separate from database credentials.

### 6.4 Forwarded headers and trusted proxies

Review the complete path:

`Internet client → shared Nginx gateway → product frontend proxy → product backend`

For every hop:
- Identify which component sets or overwrites `X-Forwarded-For`, `X-Real-IP`, `X-Forwarded-Proto` and host headers.
- Prevent untrusted client-supplied forwarding headers from being accepted as authoritative.
- Confirm the backend's trusted proxy list matches the actual immediate proxy address/network.
- Use the narrowest trust configuration supported by the framework.
- Test client-IP logging, secure-cookie behaviour, redirects and rate limiting through the real public route.
- Do not assume a framework default such as `frontend` matches the live Docker DNS alias.
- Record the exact trusted proxy values and why they are trusted.

### 6.5 Resource limits

- Measure the product's local/staging stack with representative workflows (`docker stats --no-stream` and application metrics).
- Measure the VPS's current aggregate use before onboarding.
- Include all running products, OS overhead, Docker, database cache, backup jobs and expected bursts.
- Do not allocate more CPU than the host physically has or assume container limits create capacity.
- Define warning and critical thresholds for CPU, memory, disk, database storage and restart/OOM events.
- If projected combined load exceeds available headroom, reduce scope, optimize or move the new product to a separate VPS.
- Re-measure after deployment under realistic load.

---

## 7. Build, certify, transfer and promote immutable images

### 7.1 Release build location

Build application images on the approved developer/build machine or controlled CI runner, never on the production VPS.

Before building:
- Confirm approved branch/tag and exact commit.
- Confirm clean Git status.
- Confirm lockfiles are present and respected.
- Confirm build context does not contain `.env`, secrets, local databases, backups, `node_modules` or unrelated artifacts.
- Run tests, type checks, lint/build checks appropriate to the repository.
- Build the production images from that exact commit.
- Record toolchain versions and build logs.

### 7.2 Immutable image tags

Example for Academy:

```bash
docker build \
  -t orchestrai-academy-backend:<git-sha> \
  -f server/Dockerfile ./server

docker build \
  -t orchestrai-academy-frontend:<git-sha> \
  -f Dockerfile .

docker build --target build \
  -t orchestrai-academy-migrate:<git-sha> \
  -f server/Dockerfile ./server
```

The migration image is only appropriate if the repository's build stage actually contains the migration tooling and scripts. Inspect the Dockerfile and package manifest for each product.

For another product, substitute its stable slug, actual Dockerfile and verified build targets. Do not assume every app has frontend/backend/migration images.

### 7.3 Image identity terminology

Keep these distinct:
- **Git commit SHA:** identifies the source revision.
- **Docker image ID (`docker image inspect ... .Id`):** identifies the local image configuration/content identity.
- **Registry digest / RepoDigest:** identifies a registry-published manifest when available.
- **Archive SHA-256:** verifies the transferred `docker save` tar archive.

Do not call an image ID a registry digest. Record all available identities with correct labels.

### 7.4 Certification before promotion

At minimum:
- Full relevant automated test suites pass.
- Production builds pass.
- Static type checks pass.
- Database migrations are tested against a fresh disposable database.
- Runtime image starts and passes health checks.
- Security-sensitive configuration and secrets are reviewed.
- Application workflows are tested.
- Image tags are tied to the approved commit.
- Any known skipped tests, flaky tests or unverified integrations are explicitly recorded.

For schema changes, test both fresh-database creation and upgrade from a representative prior schema/data snapshot where applicable.

### 7.5 Transfer via Docker archive

Example:

```bash
docker save \
  orchestrai-academy-backend:<git-sha> \
  orchestrai-academy-frontend:<git-sha> \
  orchestrai-academy-migrate:<git-sha> \
  -o orchestrai-academy-<git-sha>.tar

sha256sum orchestrai-academy-<git-sha>.tar
```

Transfer using a protected channel such as `scp` or `rsync` over authenticated SSH. Verify the archive checksum on both machines:

```bash
sha256sum orchestrai-academy-<git-sha>.tar
```

Then load on the VPS:

```bash
docker load -i orchestrai-academy-<git-sha>.tar
```

Verify image IDs on the VPS against the recorded build-machine image IDs:

```bash
docker image inspect orchestrai-academy-backend:<git-sha> \
  --format '{{.Id}}'
```

Repeat for each image. Archive checksum verifies transfer integrity; image ID comparison verifies the loaded image identity. Keep both records.

A private registry is a valid alternative if the owner provisions it and access controls are verified. Do not invent registry credentials or assume a registry exists.

### 7.6 Guarantee no production-side build

A Compose file containing `build:` can still cause build behaviour depending on invocation and configuration. Do not assume that loading an image with a familiar tag alone guarantees that Compose will never build.

Before deployment:
1. Inspect the actual Compose file and resolved image names.
2. Pin the project name.
3. Verify the exact image names Compose expects.
4. Use a verified no-build deployment invocation (for example, Compose's `--no-build` option where supported by the installed version), or a reviewed Compose override that references the immutable images directly.
5. Test the exact deployment command in a disposable environment.
6. Record the command and output proving no build was invoked.

If a temporary Compose alias is required because the production file only has `build:` entries, treat it as an ephemeral convenience alias, not a release identity. Keep the immutable SHA-tagged image as the source of truth. Recreate the alias from the selected immutable image for every deployment and rollback.

Never use `docker compose build` on the VPS.

### 7.7 Rollback image retention

Retain a defined number of previously certified image sets locally on the VPS and in the controlled build/archive store. Do not prune images needed for rollback.

A rollback selects a previous, known-good immutable release and redeploys it using the same fixed Compose project and no-build mechanism. Database rollback is a separate matter and must follow the data recovery procedure in §9.

---

## 8. Database migration and administrator bootstrap

### 8.1 Separate migration execution from application startup

Do not make every backend container run migrations on startup. This can create races, duplicate execution, uncontrolled schema changes and difficult recovery.

Use a deliberate, one-off migration task:
- A dedicated migration image built from the approved commit, or
- A separately reviewed CI/CD migration runner with equivalent network and secret controls.

For the Academy reference implementation, repository inspection found:
- The Dockerfile has a build stage with full development dependencies.
- `node-pg-migrate` and `ts-node` were development dependencies.
- The production runtime stage uses `npm ci --omit=dev`, so those tools are absent from the runtime image.
- The Compose Postgres service did not publish a host port.
- The build stage was therefore proposed as a one-off migration/admin-bootstrap image, run on the VPS's private product network.

This is an Academy-specific finding, not a universal assumption. Inspect every product's actual package scripts, Dockerfile, working directory and migration engine.

### 8.2 One-off migration container pattern

Conceptual example only; confirm the actual network, container DNS name, image entrypoint, working directory, migration command and connection variables before running:

```bash
docker run --rm \
  --network <verified-product-private-network> \
  --env-file <protected-runtime-env-file> \
  <product>-migrate:<git-sha> \
  <verified-migration-command>
```

Do not place the full database URL/password directly into a retained shell command or prompt. Use a protected env file with restrictive permissions or an approved secret-injection method. Ensure the migration image can read only the secrets it needs.

For Academy, the investigated proposal used the existing Dockerfile build stage and a one-off container on the private Academy network, connecting to the existing Postgres container by its verified container name. The exact CLI syntax must be validated against the current `package.json` and `node-pg-migrate` version before production execution.

### 8.3 Migration pre-flight

Before any production migration:
1. Confirm exact source commit and image tag.
2. Confirm the exact production database target; never infer from a variable name alone.
3. Determine the exact pending migrations from the migration tool's status/dry-run capability.
4. Inspect every pending `up()` and `down()` implementation.
5. Identify destructive operations, irreversible migrations, data rewrites, long locks and external dependencies.
6. Run all migrations against a fresh disposable database.
7. Test upgrade from a representative prior schema and data set.
8. Understand the migration tool's transaction semantics for the actual command and migration set. Do not assume a default without checking the version and configuration.
9. Verify a fresh pre-migration backup and its checksum.
10. Verify that the backup can be restored into an isolated test database.
11. Schedule a maintenance window if the migration can interrupt service or lock important tables.
12. Obtain explicit approval for destructive or irreversible production changes.

### 8.4 Migration execution and verification

- Execute once through the approved one-off runner.
- Capture complete output and exit status.
- Do not run the same command repeatedly after a failure without determining the database state.
- Verify migration-history records and expected schema objects independently.
- Verify row counts/data invariants for affected tables.
- Start/redeploy the backend only after schema verification.
- Check application health and relevant workflows.
- Record migration start/end, commit, image, pending migration list, output, schema verification and operator.

### 8.5 Migration failure recovery

**Never assume `migrate:down` is a safe universal recovery command.**

Academy repository inspection found at least two migrations whose `down()` deliberately throws because the migration is not safely reversible in the presence of issued certificate snapshots. This is a concrete example of why every product's migration code must be inspected.

On failure:
1. Stop the deployment sequence.
2. Preserve the full error output.
3. Do not blindly retry.
4. Do not automatically run `migrate:down`.
5. Determine whether the migration transaction rolled back, partially applied, or committed earlier migrations.
6. Inspect migration history and actual schema/data state read-only.
7. Compare the database with the pre-migration backup and expected state.
8. Decide whether a forward corrective migration is safe.
9. Restore only when the owner explicitly approves, using a verified backup and a documented recovery plan.
10. After recovery, independently verify schema, data invariants and application health.
11. Document the root cause and prevention before attempting another release.

A documented transaction default is not proof that the exact production run was atomic. Test the actual migration set and command with a deliberately failing disposable migration where feasible.

### 8.6 Administrator bootstrap

- Use the application's existing supported bootstrap mechanism.
- Do not insert administrator rows directly into the database unless the application explicitly documents that as its supported process.
- Run bootstrap as a separate, one-time task after successful migrations and when the application can support it.
- Pass bootstrap credentials only for that invocation; do not leave a standing bootstrap password or environment variable in production configuration.
- Confirm exactly one intended initial admin account is created.
- Verify login and existing RBAC/admin workflow through the real UI.
- Remove temporary bootstrap inputs and files.
- Never include the actual password in deployment reports.

---

## 9. Backup, restore and disaster recovery

### 9.1 Per-product backup boundary

Each product must have its own:
- Database backup command/script.
- Persistent-file backup process, if the application stores uploads or generated artifacts.
- Backup namespace/directory.
- Encryption key or credential.
- Retention policy.
- Restore procedure.
- Restore test record.

A shared destination may be used, but each product's credential must be scoped to its own namespace where supported. One product must not be able to delete/read another product's backups.

### 9.2 Backup layers

Maintain:
1. **Local operational backup:** fast recovery on the VPS.
2. **Off-server backup:** protects against VPS loss, disk failure, compromise or accidental deletion.
3. **Configuration backup:** Compose files, Nginx product config, deployment manifests and non-secret operational metadata.
4. **Secret recovery plan:** securely escrowed/recoverable secrets; never include plaintext secrets in ordinary backups or Git.

Versioning alone is not immutability. For stronger protection use:
- A destination credential that cannot delete prior objects, or
- Object Lock / immutable retention with enforcement enabled and verified.

Do not claim immutability based only on bucket versioning.

### 9.3 Backup execution and integrity

For each backup:
- Record timestamp, source database/product, command and exit code.
- Verify output file exists and is non-empty.
- Record size and SHA-256 checksum.
- Verify format/magic bytes or use the database tool's own validation.
- Confirm backup job logs show successful completion.
- Confirm off-server transfer completed and object can be read back.
- Alert on failure; never silently skip a failed backup.
- Ensure retention/pruning does not delete the only known-good copy.

### 9.4 Restore testing

A backup is not certified by successful creation alone.

At onboarding and periodically:
1. Restore the backup to an isolated database or test environment.
2. Do not overwrite production during a restore test.
3. Verify database opens and expected schema exists.
4. Verify representative row counts and key data invariants.
5. Verify application can connect to the restored copy in isolation.
6. Verify uploads/files are present if included in the backup.
7. Record duration and observed recovery point.
8. Retain the test evidence and defects.

### 9.5 Retention and objectives

For each product, owner must define:
- Backup frequency.
- Local retention.
- Off-server retention.
- Recovery Point Objective (maximum acceptable data loss).
- Recovery Time Objective (maximum acceptable service restoration time).
- Encryption and key recovery.
- Restore-test frequency.
- Who receives failure alerts.

Do not invent these values. Record them as owner decisions.

### 9.6 Restore to production

Production restore is destructive. Require explicit approval and:
- Confirm exact target.
- Confirm backup identity and integrity.
- Preserve a fresh copy of current production before overwrite where feasible.
- Stop or isolate writes as required.
- Execute documented restore.
- Verify schema/data and application workflows.
- Re-enable traffic only after checks pass.
- Record the incident, data-loss window and final state.

---

## 10. Monitoring, logging and capacity

### 10.1 Minimum per-product monitoring

Monitor:
- Container running/restarting/OOM status.
- Application health endpoint.
- Database health and storage.
- CPU and memory.
- Disk space and Docker log growth.
- TLS certificate expiry and renewal outcome.
- Backup job completion and off-server transfer.
- Failed authentication and material security events.
- External dependencies (email, AI services, payment services) where applicable.

A homepage returning HTTP 200 is not enough to certify backend, database, queue or external integration health.

### 10.2 Docker logging

Use bounded log rotation for new containers and define how existing containers will be brought into compliance.

Important:
- Docker daemon defaults are read at daemon startup.
- Changing `/etc/docker/daemon.json` may require a Docker daemon restart.
- Restarting Docker can interrupt all products on the VPS.
- Existing containers may need recreation to adopt new logging options.
- Treat daemon restart and recreation of existing OMG containers as separate, explicitly approved operations.
- Do not bundle host-wide logging changes into an unrelated app deployment without approval and a maintenance plan.

### 10.3 Capacity thresholds

Set warning/critical thresholds for:
- CPU sustained usage.
- Memory and swap.
- Disk usage and inode usage.
- Docker image/log growth.
- Database size and connection count.
- Request latency/error rates.
- Backup duration/failure.
- Certificate renewal.

Measure actual load after each onboarding. A 2-vCPU VPS has finite capacity; container limits do not create additional physical CPU or RAM.

### 10.4 Second-VPS trigger

Before onboarding, estimate combined demand. If the next product would consume the required safety headroom or violate agreed response/availability targets, do not squeeze it onto the same host. Recommend a separate VPS or a deliberate capacity upgrade with an owner-approved migration plan.

---

## 11. Security and access management

### 11.1 SSH

- Use individual keys for each person/automation purpose.
- Maintain an inventory of key fingerprint, owner, purpose, creation date and intended expiry.
- Do not share private keys.
- Do not remove a key until an alternate access path is verified and owner approves.
- Before changing SSH config, inspect effective configuration with `sshd -T`; literal config lines may be overridden by included files or Match blocks.
- Test from a second open session before closing the known-good session.
- Retain provider console/VNC recovery route.
- Remove temporary keys after the task is accepted and approved.

The December 2026 reference audit found root login permitted and password authentication effectively disabled, despite conflicting literal file values. Reconfirm current effective policy; do not rely on this historical state.

### 11.2 Firewall

- Reuse the existing default-deny policy.
- Do not open per-product application ports.
- Any temporary rule must be explicitly approved, time-bounded and removed.
- Verify firewall after changes.

### 11.3 Product separation

- Separate database users and credentials.
- Separate environment files and secret stores.
- Separate Docker volumes and networks.
- Separate backup credentials/namespaces.
- Separate application admin identities and RBAC.
- Do not reuse OMG credentials for Academy or future products.
- Gateway access must not imply database access.

### 11.4 Security review

For each product:
- Review authentication and session configuration.
- Review CORS and allowed origins.
- Review secure cookies and proxy trust.
- Review rate limiting and brute-force protection.
- Review file upload paths and permissions.
- Review secrets, tokens and API keys.
- Review dependency vulnerabilities and image provenance.
- Review database privileges.
- Review audit logging and sensitive-data exposure.
- Review backup access and encryption.

Do not redesign a product's authentication/RBAC during infrastructure deployment unless a separately approved security workstream requires it.

---

## 12. Repeatable onboarding runbook for the next product

Use this checklist for Third Eye and every future OrchestrAI product.

### Phase A — Intake and read-only discovery

- [ ] Confirm product name, slug, owner and domain.
- [ ] Confirm source repository, branch and release candidate.
- [ ] Identify app architecture and service dependencies.
- [ ] Inspect Dockerfiles, Compose files, environment examples and package scripts.
- [ ] Identify database, migration engine, persistent uploads and queues.
- [ ] Identify external services (SMTP, AI, payment, OAuth, storage).
- [ ] Inventory current VPS state and every already-hosted product.
- [ ] Measure current host capacity and product's representative local resource use.
- [ ] Confirm the product's required workflows and preservation constraints.
- [ ] Identify any missing manual/configuration/source material; do not invent it.

### Phase B — Product deployment design

- [ ] Assign unique Compose project name and deployment path.
- [ ] Define product-private Docker network.
- [ ] Define one unique frontend alias on shared gateway network.
- [ ] Confirm backend/database do not join gateway.
- [ ] Define named volumes and data ownership.
- [ ] Define production secrets and safe provisioning.
- [ ] Define image names and immutable release tags.
- [ ] Define migration runner and admin bootstrap.
- [ ] Define health checks and resource limits from measurement.
- [ ] Define local/off-server backups and restore test.
- [ ] Define product gateway file and TLS approach.
- [ ] Define rollback and acceptance criteria.

### Phase C — Local certification

- [ ] Clean approved Git commit recorded.
- [ ] Tests/type checks/lint/build pass.
- [ ] Fresh database migration test passes.
- [ ] Upgrade migration test passes where applicable.
- [ ] Migration failure/recovery behaviour understood.
- [ ] Application images built locally.
- [ ] Migration image built if needed.
- [ ] Image IDs and archive checksum recorded.
- [ ] Compose project/image names resolved and verified.
- [ ] No secrets included in image/build context.
- [ ] Functional workflows tested.
- [ ] Resource use measured.

### Phase D — Shared gateway preparation

- [ ] Live Nginx config tree backed up.
- [ ] New product config drafted separately.
- [ ] Full Nginx tree validated in disposable pinned container.
- [ ] OMG config diff reviewed.
- [ ] Upstream DNS/network path verified.
- [ ] Forwarded-header chain reviewed.
- [ ] ACME path and certificate mount verified.
- [ ] Owner approval obtained for live gateway change.
- [ ] Graceful reload applied.
- [ ] Every existing product verified after reload.
- [ ] Rollback evidence retained.

### Phase E — Product deployment

- [ ] DNS verified.
- [ ] Product directory and Compose configuration prepared.
- [ ] Secrets provisioned with restrictive permissions.
- [ ] Gateway network attachment configured.
- [ ] Images transferred and loaded.
- [ ] Image identities match build record.
- [ ] Fixed project name used.
- [ ] No-build deployment command verified and used.
- [ ] Pre-migration backup verified.
- [ ] Migration executed once using approved one-off runner.
- [ ] Schema/data verification passes.
- [ ] Admin bootstrap completed and temporary credentials removed.
- [ ] Product services healthy.
- [ ] TLS certificate issued and HTTPS verified.
- [ ] Existing products still healthy.

### Phase F — Acceptance and handover

- [ ] Product owner performs visual login and UI verification.
- [ ] Critical workflows tested end-to-end.
- [ ] Persistence verified across container restart.
- [ ] Backup created and isolated restore tested.
- [ ] External integrations tested only with approval.
- [ ] Monitoring and alerts configured or gaps accepted/documented.
- [ ] Rollback release retained and procedure tested/reviewed.
- [ ] Final report and evidence bundle produced.
- [ ] Repository changes committed/tagged as authorized.
- [ ] Deferred risks and owner decisions recorded.

---

## 13. Upgrade and routine release runbook

For an already-hosted product:

1. Read the previous release record and current production status.
2. Confirm no unrelated working-tree changes.
3. Record current commit, image IDs, Compose config, running containers and health.
4. Confirm backup freshness and restore readiness.
5. Inspect schema changes and migration reversibility.
6. Build and certify immutable images off-VPS.
7. Transfer and verify images.
8. Use the same fixed Compose project name and verified no-build invocation.
9. Apply migrations as a one-off task if required.
10. Deploy only the selected product's services.
11. Verify its health and critical workflows.
12. Verify all other hosted products remain healthy if any shared component was touched.
13. Retain previous images and record rollback.
14. Do not prune old images or backups until retention rules and rollback safety are satisfied.

**Routine product release must not modify the shared gateway unless routing, domain or TLS actually changes.**

---

## 14. Decommissioning a product

Decommissioning is a destructive owner decision.

1. Confirm product owner authorization and retention/legal obligations.
2. Record product domain, Compose project, containers, networks, volumes, images, secrets, backups and external dependencies.
3. Take final verified database and file backups.
4. Confirm off-server copy and restore/readability.
5. Disable or redirect DNS only after owner approval.
6. Remove only that product's Nginx file; validate full config; gracefully reload; verify all remaining products.
7. Stop only that product's Compose project.
8. Preserve data volumes until retention/restore obligations expire.
9. Revoke only that product's credentials, API keys and backup access.
10. Remove its TLS certificate only when no longer needed and approved.
11. Remove images/volumes/networks only after explicit approval and retention checks.
12. Record final disposition and prove other products remain healthy.

Never use broad commands such as `docker compose down -v`, `docker system prune --volumes` or global cleanup commands on a multi-product host without a separately reviewed scope and explicit approval.

---

## 15. Troubleshooting principles

### 15.1 Domain returns 502/504

Check in order:
- DNS points to the intended VPS.
- Gateway Nginx syntax and active config.
- Gateway container is running.
- Gateway is attached to the expected network.
- Frontend alias exists and resolves from gateway.
- Frontend container is healthy and listening on the expected port.
- Frontend can reach backend on its private network.
- Backend health and database connectivity.
- Logs for the specific product only.

Do not restart every product or the Docker daemon as a first response.

### 15.2 HTTPS/certificate failure

Check:
- DNS and ACME challenge reachability.
- Correct webroot and mount.
- Certificate SAN and expiry.
- Certificate path inside gateway.
- File permissions.
- Nginx syntax and reload result.
- Existing certificate timer and renewal logs.

Do not replace all certificates or reconfigure the shared gateway without evidence.

### 15.3 Container starts then exits

Inspect:
- `docker compose ps`
- `docker compose logs <service>`
- container exit code and OOM state
- environment variable names (without exposing values)
- volume permissions and mount paths
- health-check command
- database availability/migration state

Restart only the affected service after understanding the cause.

### 15.4 Database/migration issue

Stop deployment. Preserve logs. Inspect migration history and schema read-only. Do not blindly rerun, roll back or restore. Follow §8.5.

### 15.5 Disk pressure

Identify actual consumers:
- `df -h`
- `docker system df`
- Docker container logs
- image versions
- backup archives
- database volume growth

Do not run global prune commands. Identify retention and ownership first. Never delete a volume or only-known-good backup to free space.

---

## 16. Final production acceptance standard

A product is not production-certified merely because:
- Docker images built.
- Containers are running.
- A health endpoint returns 200.
- The homepage loads.
- Nginx syntax passes.
- A backup file exists.

Production acceptance requires evidence across the relevant layers:

| Layer | Required evidence |
|---|---|
| Source | Approved branch, commit SHA, clean status |
| Build | Tests, type checks, production build logs |
| Images | Immutable tags, image IDs, archive checksums |
| Transfer | Matching archive checksum and loaded image IDs |
| Compose | Fixed project name, resolved config, no-build proof |
| Network | Gateway/frontend path and private backend/database boundaries |
| Gateway | Complete config validation, graceful reload, every product checked |
| DNS/TLS | Correct DNS, valid certificate, HTTPS and redirect |
| Database | Backup, migration output, schema/data verification |
| Admin/security | Real UI login, RBAC, secrets and access boundaries |
| Workflows | Critical end-to-end product workflows |
| Persistence | Data survives expected container restarts |
| Backup/restore | Verified backup and isolated restore evidence |
| Operations | Health, capacity, logs, TLS and backup monitoring |
| Rollback | Prior immutable images retained; rollback steps documented |
| Preservation | Existing products, workflows, data and content unchanged |

### 16.1 Final deployment report template

Every deployment app window must return:

```text
PRODUCT:
DOMAIN:
VPS:
DEPLOYMENT PATH:
COMPOSE PROJECT:
SOURCE REPOSITORY:
SOURCE BRANCH:
DEPLOYED COMMIT:
DEPLOYMENT TIMESTAMP:

IMAGES:
- frontend image/tag/ID:
- backend image/tag/ID:
- migration image/tag/ID (if applicable):
- archive SHA-256:
- VPS image ID verification:

DEPLOYMENT:
- Compose resolved configuration:
- no-build proof:
- services and health:
- networks and aliases:
- volumes:
- exposed ports:

GATEWAY / TLS:
- Nginx config file:
- disposable validation:
- live reload approval/reference:
- DNS:
- certificate:
- HTTPS result:
- existing product checks:

DATABASE:
- backup identity/checksum:
- pending migrations:
- migration command/image:
- migration result:
- schema/data verification:
- admin bootstrap:
- restore test:

FUNCTIONAL TESTS:
- login:
- Admin/RBAC:
- critical user journeys:
- persistence:
- external integrations (approval reference):

OPERATIONS:
- resource usage:
- disk/log usage:
- backup schedule/destination:
- monitoring/alerts:
- rollback image and procedure:

PRESERVATION:
- existing products checked:
- source/data/workflow changes:
- learning content/admin/RBAC preservation where applicable:

OPEN ITEMS:
- defects:
- deferred safeguards:
- owner decisions:
- risks accepted:

GIT:
- files changed:
- commits/tags:
- final git status:
```

---

## 17. App-window instruction block — use this manual as the deployment standard

When this manual is supplied to a future app window, the following instruction applies:

> Treat `MILESWEB_MULTI_PRODUCT_DEPLOYMENT_MANUAL.md` as the authoritative reusable hosting and deployment standard.
>
> First inspect the target repository and current VPS state read-only. Reuse the architecture and procedures in this manual; do not restart infrastructure design or repeat already documented analysis without a specific evidence gap.
>
> Identify which steps are already implemented, which are product-specific, and which require owner approval. Do not assume the Academy or OMG configuration is identical to the new product.
>
> Preserve the target product's existing business functionality, data, content, UI, Admin workflows and RBAC. Do not invent features or redesign its application.
>
> Build and certify immutable images away from the production VPS. Transfer and verify them. Pin the Compose project name and prove the deployment command will not build on the VPS.
>
> Keep the product isolated: its own Compose project, private network, database, volumes, secrets, migrations, backups and rollback. Only its public-facing frontend joins the shared gateway network.
>
> Extend the existing Nginx gateway using one product-specific configuration file. Validate the complete configuration tree in a disposable container before any live change. Preserve every existing product's gateway behaviour. Obtain explicit owner approval before live gateway changes and verify every existing product after reload.
>
> Use controlled one-off migrations and administrator bootstrap. Never run migrations automatically on every backend startup. Never assume `migrate:down` is safe. Verify backups and test restores.
>
> Do not perform destructive production operations, Docker daemon restarts, firewall/SSH changes, database restores, broad cleanup or externally visible actions without the required explicit approval.
>
> Where visual verification is required, run the application in the authorized pilot environment, provide a reachable URL, and wait for the owner to log in and verify the actual screens. Automated tests do not replace owner-led visual verification.
>
> Complete the final report in §16.1 with evidence, exact commit/image identities, test results, unresolved issues and rollback instructions. Clearly distinguish verified facts, proposed changes, completed work and owner-approved exceptions.
>
> The goal is repeatable deployment, not another architecture exercise.

---

## 18. Change control and manual maintenance

This manual is a living operational standard.

Update it only when:
- A deployment reveals a reusable technical fact or failure mode.
- The shared hosting architecture is deliberately changed.
- A security or operational standard is improved and tested.
- A tool/version change invalidates a documented command.
- An owner approves a change to the hosting standard.

Every revision must:
- Record date and version.
- State the reason for change.
- Identify affected sections.
- Distinguish verified implementation from proposed guidance.
- Preserve a revision history.
- Avoid silently replacing product-specific facts with generic assumptions.

### Revision history

| Version | Date | Change |
|---|---|---|
| 1.0 | 2026-12-07 | Consolidated the verified MilesWeb multi-product architecture, OMG/Academy deployment findings, gateway design, isolation rules, image promotion, migration/admin bootstrap, backup/restore, security, onboarding, upgrade, rollback and acceptance procedures into one reusable manual. |

---

## Appendix A — Current product register (reference snapshot)

This is a December 2026 reference snapshot, not a live inventory. Update it after each deployment.

| Product | Status at preparation | Domain | Hosting treatment |
|---|---|---|---|
| Enterprise OMG | Existing live product on MilesWeb | `aigovernance-omg.orchestrai.in` | Preserve; existing gateway owner |
| OrchestrAI Academy | Deployment target; not yet confirmed live in this manual | `orchestrai-academy.orchestrai.in` | Independent Compose project and data; gateway frontend alias |
| Third Eye | Future product; not yet onboarded | To be decided | Use full onboarding runbook |
| Future SaaS products | Not yet registered | Product-specific | Use this manual without redesigning shared foundation |

## Appendix B — Facts that must never be assumed

Before each deployment, verify:
- Current VPS IP, operating system, capacity and Docker versions.
- Actual gateway container name, image version, mounts, include paths and networks.
- Actual gateway Docker network name and product aliases.
- Existing product's exact Compose project name.
- Backend and database network reachability.
- Certificate and ACME webroot paths.
- Current DNS and TLS state.
- Current firewall and SSH effective policy.
- Exact image names Compose expects.
- Whether Compose will build or use a loaded image.
- Actual migration command, dependencies, transaction behaviour and reversibility.
- Backup freshness, integrity, off-server presence and restore readiness.
- Current SMTP sender identity and external integration configuration.
- Current product resource use and remaining host headroom.

**The manual removes repeated architectural discovery. It does not remove the requirement to verify live state before changing production.**
