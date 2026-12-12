# OrchestrAI Enterprise OMG

# Docker Development & MilesWeb Production Deployment Manual

**Document type:** Reusable DevOps / infrastructure / deployment
runbook\
**Prepared:** 19 November 2026\
**Purpose:** A durable operational reference for future ChatGPT and
engineering sessions. It records how the laptop Docker environment and
MilesWeb Docker environment are intended to work, how to connect,
inspect, build, transfer, deploy, verify and recover --- without
repeatedly asking the user to log in, rediscover settings or share
screenshots.

> **Accuracy rule:** Values marked **Known** were present in the project
> history. Values marked **Verify once** were not available in the
> conversation and must be captured from the user's MilesWeb panel or
> local machine. Do not guess them. Credentials and private keys must
> never be stored in this document.

------------------------------------------------------------------------

# 1. Deployment architecture and operating model

## 1.1 Two-environment model

  -----------------------------------------------------------------------
  Environment             Purpose                 Authority
  ----------------------- ----------------------- -----------------------
  Developer laptop        Primary development,    Source of truth for
                          testing, tenant         application code and
                          cleanup, Docker builds  release image

  MilesWeb VPS            Public production       Production runtime and
                          hosting                 production data
  -----------------------------------------------------------------------

The intended release flow is:

``` text
Developer laptop
  ├─ Source repository
  ├─ Docker Compose development stack
  ├─ Development PostgreSQL / volumes
  ├─ Development tenant data
  └─ Tests and release validation
          |
          | Build once from verified source
          v
Immutable Docker image(s)
  ├─ Version tag
  ├─ Source commit metadata
  └─ SHA-256 / OCI image digest
          |
          | Secure push or image transfer
          v
MilesWeb VPS
  ├─ Docker Compose production stack
  ├─ Production frontend / backend / proxy
  ├─ Production PostgreSQL and volumes
  ├─ Production secrets and environment
  └─ Production customer data
```

**Core rule: promote the same image, not the development database.**

-   Laptop development is the source for application code and Docker
    image.
-   MilesWeb retains its own production `.env`, secrets, database
    volumes, uploads, backups, domain and TLS configuration.
-   Never restore the laptop development database over production.
-   Do not rebuild a different image on MilesWeb after building the
    release image on the laptop.
-   Verify image identity using immutable image digests, not only
    mutable tags.

## 1.2 Intended tenant composition

The intended customer tenant set is: 1. Dipankar -- BFSI Governance
Evaluation 2. Power Group Purchasing -- Chris Kechagias

Nine app-window-created test/demo tenants have been identified in the
production registry: `cert_tenant_a`, `cert_tenant_b`, `citibank`,
`final_cert_a`, `final_cert_b`, `full_gov_demo`, `parity_verify`,
`phase_e_test`, `wave_f_verify`.

The user wants development cleaned first and then production reconciled
to the intended customer-only state. Tenant deletion must use the
application's supported mechanism and must be explicitly authorised
after exact tenant IDs, dependencies and backups are verified. Do not
confuse application image promotion with database/tenant-data copying.

------------------------------------------------------------------------

# 2. MilesWeb VPS --- connection reference

## 2.1 Known server details

  ------------------------------------------------------------------------------------------------
  Setting                 Value                                            Status
  ----------------------- ------------------------------------------------ -----------------------
  Hosting provider        MilesWeb                                         Known

  VPS OS                  Ubuntu 24.04.5 LTS                               Reported; re-check if
                                                                           OS upgraded

  VPS public IP           `45.195.243.91`                                  Known from deployment
                                                                           session

  Hostname                `serv-e92bb109.localhost.com`                    Known

  SSH username used       `root`                                           Known

  SSH port                `22`                                             **Verify once**; 22 is
                                                                           the normal default, not
                                                                           independently recorded

  Production directory    `/opt/orchestrai-omg`                            Known

  Production domain       `aigovernance-omg.orchestrai.in`                 Known

  Login URL               `https://aigovernance-omg.orchestrai.in/login`   Known

  HTTPS port              `443`                                            Standard HTTPS
                                                                           endpoint; verify
                                                                           firewall/panel rules

  PostgreSQL container    `5432`                                           Known
  port                                                                     

  PostgreSQL host binding `127.0.0.1:5432`                                 Reported; verify
                                                                           current Compose

  VNC access              MilesWeb browser-based VNC console               Known

  MilesWeb client portal  Not captured                                     **Verify once**
  URL                                                                      

  VNC console URL / port  Not captured                                     **Verify once**

  VNC password / root     Not stored for security                          Never put in this
  password                                                                 manual
  ------------------------------------------------------------------------------------------------

**Do not guess the MilesWeb portal or VNC URL/port.** It must be copied
once from the MilesWeb customer portal or VPS console page and inserted
into the private local copy of this manual. The VNC web console may be
proxied through the MilesWeb portal, so a separate public VNC port may
not exist.

## 2.2 SSH connection from Windows

Open Windows PowerShell on the user's laptop.

If using the normal SSH port and root account:

``` powershell
ssh root@45.195.243.91
```

If MilesWeb uses a non-default SSH port, use the verified port:

``` powershell
ssh -p <VERIFIED_SSH_PORT> root@45.195.243.91
```

If using a dedicated key:

``` powershell
ssh -i "$HOME\.ssh\<PRIVATE_KEY_FILENAME>" -p <VERIFIED_SSH_PORT> root@45.195.243.91
```

Do not paste private key contents into ChatGPT, an app window or a
ticket. Prefer a named, dedicated deployment identity with least
privilege over permanent root SSH access.

### First connection / host-key verification

On first SSH connection, verify the server host-key fingerprint through
a trusted MilesWeb console or known-good channel before accepting it. Do
not blindly accept a changed host key.

## 2.3 MilesWeb VNC console

Known workflow: 1. Sign in to the MilesWeb customer portal using the
user's own credentials. 2. Open the VPS service/control panel. 3. Launch
the browser-based VNC/console function. 4. Use the console for emergency
access or when SSH is unavailable.

Important operational observation: - The browser-based VNC paste
mechanism previously truncated long JWT pastes because it simulated
keystrokes. - Do not use VNC to paste long secrets or bearer tokens. -
Use a native SSH terminal for normal administration. - VNC is a recovery
console, not the preferred routine deployment interface.

**One-time information to record from the portal:** - MilesWeb portal
sign-in URL: `[FILL FROM BROWSER BOOKMARK / PORTAL]` - VPS service
name/ID: `SM-L2` (reported; confirm in portal) - VNC launch navigation:
`[FILL EXACT MENU LABELS]` - VNC console port, if explicitly shown:
`[FILL ONLY IF SHOWN; OTHERWISE “PORTAL-PROXIED / NOT APPLICABLE”]` -
VPS reboot/power controls location: `[FILL MENU LABELS]` -
Snapshot/backup controls location: `[FILL MENU LABELS]`

Do not store portal password, OTP, VNC password or root password here.

------------------------------------------------------------------------

# 3. Network ports and service exposure

The following is the known/reasonable service map. Confirm actual
firewall and Compose bindings before changing firewall rules.

  -----------------------------------------------------------------------
  Port              Protocol          Purpose           Exposure guidance
  ----------------- ----------------- ----------------- -----------------
  22                TCP               SSH (assumed      Restrict to
                                      default; verify)  trusted source
                                                        IPs where
                                                        practical

  80                TCP               HTTP / redirect   Public web
                                      to HTTPS, if      
                                      configured        

  443               TCP               HTTPS application Public web
                                      / reverse proxy   

  5432              TCP               PostgreSQL        Keep bound to
                                                        `127.0.0.1`; do
                                                        not expose
                                                        publicly

  VNC port          Unknown           MilesWeb browser  May be
                                      console           portal-proxied;
                                                        do not open
                                                        firewall based on
                                                        guess
  -----------------------------------------------------------------------

Do not open PostgreSQL or Docker daemon ports to the public internet. Do
not expose Docker API port 2375/2376 unless a separately designed secure
management architecture explicitly requires it.

Useful read-only checks on VPS:

``` bash
ss -tulpn
```

``` bash
ufw status verbose
```

``` bash
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
```

``` bash
docker compose -f /opt/orchestrai-omg/docker-compose.yml ps
```

Run Compose commands from the deployment directory unless using `-f`
with the exact verified file path.

------------------------------------------------------------------------

# 4. Laptop development Docker environment

## 4.1 What is known

-   The user's laptop runs the Enterprise OMG development version using
    Docker.
-   It is the intended development source of truth.
-   The app-window-created test tenants have been used for development
    and future testing.
-   The user's intention is to clean development first, validate it,
    then build the release image.
-   The exact laptop project directory, Windows version, Docker Desktop
    version, Compose project name, local ports, container names, volumes
    and Git branch/commit were not captured in the available
    conversation.

These values should be discovered once and recorded below. Do not invent
a local path.

## 4.2 One-time laptop inventory commands

Run in Windows PowerShell, from the folder where the project is believed
to be located.

``` powershell
Get-Location
```

``` powershell
docker version
```

``` powershell
docker compose version
```

``` powershell
docker context show
```

``` powershell
docker ps -a
```

``` powershell
docker image ls
```

``` powershell
docker volume ls
```

From the actual project directory:

``` powershell
git status --short --branch
git rev-parse HEAD
```

``` powershell
docker compose config --services
```

``` powershell
docker compose ps
```

Record results in the private local copy:

  Laptop setting             Value to capture
  -------------------------- ----------------------------------------
  Windows version            `[FILL]`
  Docker Desktop version     `[FILL]`
  Docker Engine version      `[FILL]`
  Project directory          `[FILL EXACT PATH]`
  Git remote / repository    `[FILL; redact credentials from URLs]`
  Active branch              `[FILL]`
  Source commit              `[FILL]`
  Compose file path          `[FILL]`
  Compose project name       `[FILL]`
  Frontend local URL/port    `[FILL]`
  Backend local URL/port     `[FILL]`
  PostgreSQL local binding   `[FILL]`
  Docker volumes             `[FILL NAMES; no contents/secrets]`

Do not share `.env` contents. If configuration must be reviewed, share
only variable names and redact values.

## 4.3 Development data and cleanup

Before deleting development test tenants: 1. Read the development tenant
registry. 2. Identify exact tenant IDs, slugs and database mappings. 3.
Confirm Dipankar and Chris records are the intended two to preserve, if
those tenants exist in the laptop environment. 4. Confirm the nine test
tenants are disposable and app-window-created. 5. Take a recoverable
backup of any development data that must be retained. 6. Use the
existing supported application tenant decommissioning workflow. 7.
Verify tenant registry, database disposition, application startup and
core flows.

Do not use direct SQL `DELETE`, `DROP DATABASE` or volume removal as a
shortcut. Do not run `docker compose down -v` unless the user explicitly
intends to destroy all volumes and has verified backups.

------------------------------------------------------------------------

# 5. Production Docker environment --- MilesWeb

## 5.1 Known containers

Historical production observations:

  ------------------------------------------------------------------------
  Container                Image previously        Notes
                           observed                
  ------------------------ ----------------------- -----------------------
  `omg-frontend`           `omg-frontend:v5.1.2`   Frontend

  `omg-backend`            `omg-backend:v5.1.2`    Backend; process runs
                                                   as UID 100 / GID 101
                                                   (`omg`)

  `omg-proxy`              `nginx:1.27-alpine`     Reverse proxy;
                                                   previously reported
                                                   unhealthy

  `omg-backup-scheduler`   Not captured            Backup scheduler

  `omg-postgres`           `postgres:16-alpine`    PostgreSQL; host
                                                   binding reported
                                                   `127.0.0.1:5432`
  ------------------------------------------------------------------------

These are historical names/tags. Always inspect actual Compose config
and running containers before commands.

## 5.2 Basic read-only inspection

``` bash
cd /opt/orchestrai-omg
```

``` bash
docker compose ps
```

``` bash
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
```

``` bash
docker compose images
```

``` bash
docker compose config --services
```

``` bash
docker compose logs --tail=100 omg-backend
```

``` bash
docker compose logs --tail=100 omg-proxy
```

Do not print `.env` or use commands that dump secrets into terminal
output.

## 5.3 Application endpoints

Known: - Login: `https://aigovernance-omg.orchestrai.in/login` - Root
page previously returned HTTP 200. - `/api/health/ready` previously
returned HTTP 200. - Version endpoint previously reported
`gitCommit: 5bc4ede`.

Read-only checks:

``` bash
curl -sS -o /dev/null -w '%{http_code}\n' https://aigovernance-omg.orchestrai.in/
```

``` bash
curl -sS -o /dev/null -w '%{http_code}\n' https://aigovernance-omg.orchestrai.in/api/health/ready
```

Do not assume endpoint paths or output remain unchanged; verify against
current application routes.

------------------------------------------------------------------------

# 6. Image-based release and promotion procedure

This is the intended standard deployment approach.

## 6.1 Prepare development

-   Confirm correct source repository, branch and commit.
-   Ensure working tree state is understood.
-   Clean/validate development tenant state.
-   Confirm no production `.env`, credentials, database dumps or
    customer uploads are included in build context.
-   Review `.dockerignore`.
-   Confirm Dockerfiles and Compose production definitions.
-   Run only the tests required for the changed code and release gate.

## 6.2 Build once

Build the production image(s) on the laptop from the verified source
commit.

Use the repository's actual Dockerfiles and build arguments. Do not
assume service names or Dockerfile paths.

Example pattern only --- adapt after inspecting Compose:

``` powershell
docker compose build
```

Record: - Source Git commit. - Build timestamp. - Image
repository/name. - Immutable image digest. - Dockerfile path and
version. - Build result. - SBOM/security scan if the project uses one.

Inspect images:

``` powershell
docker image ls
```

``` powershell
docker image inspect <IMAGE:TAG> --format '{{json .RepoDigests}}'
```

A local image may not have a RepoDigest until pushed to a registry. In
that case record its image ID and then verify the registry digest after
push.

## 6.3 Tag and publish/transfer

Preferred approach: private container registry with least-privilege
credentials.

-   Tag with a release version and source commit.
-   Push the image once.
-   Record the registry's immutable digest.
-   On MilesWeb, pull by digest, not a mutable tag.
-   Do not store registry passwords in shell history.
-   Do not share registry credentials with ChatGPT.

Alternative: save and transfer image archive securely if a private
registry is not available. Verify archive checksum before and after
transfer, load it, and verify image ID. The actual registry/transfer
choice is **not yet recorded** and must be decided after inspecting the
current Compose and hosting constraints.

## 6.4 Deploy exact image on MilesWeb

Before deployment: - Confirm production control-plane and tenant backups
are fresh and recoverable. - Record current production image
digest(s). - Preserve current Compose and configuration snapshots. -
Check migration compatibility and rollback plan. - Ensure production
`.env` and secrets remain on the server and are not copied from laptop.

Deploy: - Pull/load the exact image digest built on laptop. - Update
only the intended image references in production Compose. - Apply
approved database migrations using the existing controlled process. -
Recreate only required services. - Do not run broad prune commands or
remove volumes. - Do not run `docker compose down -v`.

After deployment: - Verify each running container's image ID/digest. -
Verify application version/source commit. - Verify readiness, login and
customer tenant access. - Verify production database migration state and
existing customer data. - Verify proxy, scheduler and backup operation.

**Parity criterion:** The frontend/backend application image digest(s)
on MilesWeb must match the promoted release digest(s). PostgreSQL data
volumes and production environment variables are expected to differ from
development.

------------------------------------------------------------------------

# 7. Database, backup and migration operations

## 7.1 Production database

Known: - Container name: `omg-postgres` - Image: `postgres:16-alpine` -
Host binding reported: `127.0.0.1:5432` - Backend container process
identity: `uid=100(omg) gid=101(omg)`

Never expose PostgreSQL to the public internet.

## 7.2 Genuine customer tenant reference

  -----------------------------------------------------------------------------------------------------------------------
  Customer          Tenant ID                                Slug                       Database
  ----------------- ---------------------------------------- -------------------------- ---------------------------------
  Dipankar -- BFSI  `14991560-c0c0-421d-badc-83f6b0b9ad97`   `dipankar_bfsi_eval`       `tenant_dipankar_bfsi_eval`
  Governance                                                                            
  Evaluation                                                                            

  Power Group       `74bfd835-c429-4758-a909-f0c4a026744b`   `power_group_purchasing`   `tenant_power_group_purchasing`
  Purchasing --                                                                         
  Chris                                                                                 
  -----------------------------------------------------------------------------------------------------------------------

Both were reported migrated to:
`20261118180000_tenant_migration_reconciliation_state`

## 7.3 Controlled tenant migration endpoint

Existing operator endpoint:

``` text
POST /api/platform/tenants/:id/migrate
```

Controls reported: - `SUPER_ADMIN` role. - `ControlPlaneOnly` guard. -
Live user revalidation by service. - Backup freshness/checksum gate. -
Audit event for blocked, failed and successful outcomes. - Null body
accepted by controller.

Do not bypass this route's controls or invent a new migration endpoint.

## 7.4 Backup permission issue and fix

A backup-read defect was found: - Backup script `scripts/backup-db.sh`
sets dump file mode `600`. - Files are owned `root:root`. - Backend runs
as UID 100 / GID 101. - Compose bind mount `./backups:/app/backups:ro`
is read-only but does not override Unix permissions.

Host GID 101 is named `lxd`, not `omg`. Do not `chgrp 101` because that
creates an unintended relationship with the host's LXD group.

Approved fix applied to the two customer backup files only: - Installed
package `acl` version `2.3.2-1build1.1`. - Applied named group ACL
`g:101:r--`. - Ownership remained `root:root`. - Backend read both
backups and checksums matched original manifest.

Customer backup file names and checksums at the time: - Dipankar:
`tenant_dipankar_bfsi_eval_backup_20261119T111020Z.dump` ---
`c81d919ecb3f3f4e6ce3292ad6ae8263ce0db81172c2fba382edfe10539dfef7` -
Chris: `tenant_power_group_purchasing_backup_20261119T111020Z.dump` ---
`94e6ce2145ab3e6277a430639ab4d5a735572d0958566cb5ad43ec285c47dce0`

These are dated historical backups. Always inspect current backup
inventory and policy before relying on them for a future deployment.

A future `backup-db.sh` ACL change was discussed but **not
approved/applied**. Do not assume future backup files receive this ACL
automatically.

------------------------------------------------------------------------

# 8. Security and access management

## 8.1 Credentials

Never put any of the following in this manual: - MilesWeb password - VPS
root password - VNC password - SSH private key - JWT / bearer token -
Browser cookies - `.env` secret values - Registry credentials - SMTP
passwords

Keep secrets in the appropriate password manager or protected
environment/secret store.

Several SUPER_ADMIN JWTs and MilesWeb/root passwords were exposed during
the previous troubleshooting conversation. Treat those as compromised;
revoke exposed sessions/tokens and rotate passwords through official
interfaces.

## 8.2 Temporary SSH key

A temporary app-window-generated Ed25519 key was added to root's
`authorized_keys` with comment: `claude-omg-upgrade`

Reported fingerprint:
`SHA256:XA1ZUc9YzJn3KJ2wvAsHmzLovpO+THpDt8b7n7lTV0w`

Removal was still pending at the last recorded state. Remove only that
exact entry after verifying its fingerprint/comment. Preserve every
other key. Verify removal afterwards. Never overwrite the entire
`authorized_keys` file.

## 8.3 Access policy

-   Prefer a named deployment user with limited sudo permissions over
    permanent root SSH.
-   Restrict SSH source addresses if operationally practical.
-   Use key-based SSH, not password automation.
-   Do not enable passwordless unrestricted root access for convenience.
-   Keep Docker group membership limited: membership can effectively
    grant root-equivalent control.
-   Keep Docker socket private.
-   Keep PostgreSQL bound to localhost/private Docker network.
-   Rotate credentials after suspected exposure.

------------------------------------------------------------------------

# 9. Backup and recovery

Before every production release: 1. Back up control-plane DB. 2. Back up
each genuine customer tenant DB. 3. Verify backup files exist and are
non-zero. 4. Verify SHA-256 against manifest. 5. Verify the
backend/operator can read backup files if the migration gate needs to
inspect them. 6. Confirm backup retention and restore procedure. 7.
Record backup timestamp and exact file names.

Do not assume a checksum alone proves restoreability. Periodically test
restore to an isolated environment.

Rollback planning: - Preserve prior production image digest. - Preserve
Compose configuration snapshot. - Preserve production environment
configuration securely. - Preserve pre-deployment database backups. -
Check whether migrations are backward-compatible. - Never assume rolling
back an image rolls back database schema. - Never restore laptop
development data over production.

------------------------------------------------------------------------

# 10. Troubleshooting notes

## 10.1 VNC paste truncation

The MilesWeb browser-based VNC console previously truncated long pasted
strings because paste was simulated as keystrokes. Long JWTs were
truncated.

Resolution: - Use native Windows PowerShell/OpenSSH for normal
operations. - Use VNC only for recovery when SSH is unavailable. - Do
not paste secrets into VNC or screenshots.

## 10.2 `omg-proxy` unhealthy

Previously observed: - Container `omg-proxy` using `nginx:1.27-alpine`
reported unhealthy. - Logs showed SIGCHLD/child exits. - Health check
called `/` and received HTTP 301. - Suspected health-check false
positive, not proven.

Inspect actual health-check definition, Nginx config, container logs and
external HTTP/TLS behaviour before changing anything. Do not restart or
modify speculatively.

## 10.3 Backup EACCES

If backup verification reports EACCES: - Check file owner/mode and
ACL. - Check backend UID/GID. - Check bind mount. - Do not weaken the
migration gate. - Do not change file group to host GID 101 without
understanding that it maps to `lxd`. - Verify read/checksum from inside
backend container.

## 10.4 Docker cleanup hazards

Do not run casually:

``` bash
docker system prune -a --volumes
docker compose down -v
docker volume prune
```

These may destroy production or development database volumes and images
needed for rollback.

------------------------------------------------------------------------

# 11. One-time information capture checklist

This section exists so the user does not have to repeatedly log in,
inspect screens or send screenshots. Complete it once and maintain it
when infrastructure changes.

## MilesWeb portal and console

-   [ ] MilesWeb portal URL
-   [ ] VPS service ID/name (reported `SM-L2`)
-   [ ] Exact panel navigation to VNC console
-   [ ] VNC console port, if explicitly shown; otherwise note
    portal-proxied
-   [ ] SSH port confirmed
-   [ ] VPS public IP and hostname confirmed
-   [ ] Snapshot/backup UI location
-   [ ] Firewall/security-group UI location
-   [ ] Reboot/power controls UI location

## Laptop development

-   [ ] Windows edition/build
-   [ ] Docker Desktop version
-   [ ] Docker Engine and Compose versions
-   [ ] Exact project path
-   [ ] Git repository/remote (without embedded credentials)
-   [ ] Branch and commit
-   [ ] Compose file path and project name
-   [ ] Frontend/backend local ports
-   [ ] Database service and local port
-   [ ] Volume names
-   [ ] Image names/tags

## Image registry / artifact transfer

-   [ ] Registry provider and hostname
-   [ ] Image repository names
-   [ ] Authentication mechanism (never record secret)
-   [ ] Release tag convention
-   [ ] Image digest
-   [ ] Transfer method if not using a registry
-   [ ] Rollback image digest

Do not ask the user to provide passwords or tokens to fill this
checklist. Record only non-secret infrastructure metadata.

------------------------------------------------------------------------

# 12. Quick-start commands reference

## Windows PowerShell --- local development

``` powershell
docker version
docker compose version
docker context show
docker ps -a
docker image ls
docker volume ls
```

From project directory:

``` powershell
git status --short --branch
git rev-parse HEAD
docker compose config --services
docker compose ps
```

## Windows PowerShell --- connect to MilesWeb

``` powershell
ssh root@45.195.243.91
```

Use the verified port/key if not default. Prefer a restricted deployment
identity.

## Ubuntu VPS --- inspect production

``` bash
cd /opt/orchestrai-omg
hostname
whoami
docker compose ps
docker compose images
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'
ss -tulpn
ufw status verbose
```

## Production health

``` bash
curl -sS -o /dev/null -w '%{http_code}\n' https://aigovernance-omg.orchestrai.in/
curl -sS -o /dev/null -w '%{http_code}\n' https://aigovernance-omg.orchestrai.in/api/health/ready
```

Verify current health endpoint path before relying on it.

------------------------------------------------------------------------

# 13. Future-session instructions

When this manual is attached to a future ChatGPT session:

1.  Read this document fully before giving deployment advice.
2.  Treat it as the reusable DevOps and deployment reference, not merely
    a status report.
3.  Do not ask the user to rediscover known server, domain, directory,
    container, tenant or migration details.
4.  Do not invent missing portal/VNC URLs, ports, local project paths or
    registry details. Use the one-time capture checklist.
5.  Start by inspecting the laptop development Docker environment
    read-only.
6.  Follow the intended flow: development cleanup and validation → build
    once → record immutable image digest → deploy same image to
    MilesWeb.
7.  Preserve production environment variables, secrets, database volumes
    and customer data.
8.  Never copy the development database into production.
9.  Give the user one clear manual action at a time.
10. Conserve app-window tokens; avoid huge repeated prompts.
11. Do not run destructive Docker commands or delete tenants without
    explicit approval.
12. Update this manual when a verified infrastructure setting changes.

**Suggested opening instruction:**

> Read the attached
> `OrchestrAI_Enterprise_OMG_Docker_DevOps_and_MilesWeb_Deployment_Manual.md`
> completely. This is our reusable infrastructure and deployment
> runbook. Do not ask me to rediscover details already recorded. Our
> laptop Docker environment is development/source of truth; MilesWeb is
> production. We intend to clean and validate development, build one
> immutable Docker image, then deploy that exact image to MilesWeb while
> retaining production secrets and customer databases. Start with a
> read-only laptop Docker inventory. Ask only for values explicitly
> marked "Verify once" and do not guess them.
