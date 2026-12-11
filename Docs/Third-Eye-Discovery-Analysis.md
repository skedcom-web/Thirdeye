# Third Eye: discovery analysis

_Prepared 11 December 2026 from the source in the Thirdeye folder. This was a read-only review. The test suite was run on a copy of the code._

## What it does
Third Eye collects Tamil Nadu Government Orders (GOs) from official tn.gov.in portals and pulls key details out of each one. A person reviews every record, and only approved records are shown to citizens. The core rule is "evidence first": every value has to point back to a page and a quote in the original PDF.

## How it's built
- One Python package, `goengine`, that runs as a FastAPI web app with server-rendered Jinja2 pages (about 136 routes), plus a `thirdeye` command-line tool.
- **Pipeline:** source registry with an allowlist of hosts → crawler with a TN portal adapter → download with SHA256 into a store that can't be overwritten → text extraction (pymupdf, then pdfplumber, then pypdf) → Tesseract OCR in English and Tamil → extraction of 7 fields (GO number, date, department, subject, budget, district, scheme), each with a confidence score → review queues → approved records → publishing.
- **Certification:** a "golden" set of hand-checked documents, precision/recall scoring, failure classification and confidence calibration.
- **Operations centre:** states and districts, a versioned source registry, 5 staff roles, audit log, health, quality, triage, bulk review and republish.
- **Citizen side:** landing page, `/orders`, `/go/{slug}`, `/my-area`, `/districts`, timeline, citizen accounts with saved searches, and engagement analytics.
- **Data:** about 45 SQLite tables. Database triggers block edits and deletes on documents, the audit log and source history.

## Running and deploying
- Set up for both Render (`render.yaml`, `Procfile`) and FastAPI Cloud (`main.py`, `pyproject.toml`).
- In production it uses a Turso (remote libSQL) database when `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN` are set; otherwise a local SQLite file.
- Render can't reach tn.gov.in, so crawling and OCR run on a **local agent** (`thirdeye agent-daemon`). The agent picks up jobs from a queue and sends results back through `/api/agent/*` using a token.

## Strengths
- Strong data-integrity rules, enforced by the database itself.
- A large test suite: 815 passed and 1 skipped. The only failure is a health test that expects Tesseract to be installed.
- The code is honest about what it hasn't proven yet.

## Risks and gaps
- **No git repo and no CI.** The only copy of the code is the project folder.
- **Very large files:** `cli.py` (85 KB), `operations_routes.py` (83 KB), `app.py` (63 KB).
- **README is out of date:** it stops at Phase 3.3, so the agent, citizen, quality and triage work isn't documented.
- **Security gaps the README itself lists:** no CSRF protection, no limit on login attempts, no password reset. These matter more now that there are public citizen accounts.
- **Background jobs run as threads:** a restart leaves a job stuck as RUNNING.
- **Unproven on real data:** accuracy has only been measured on synthetic GOs; the 200 real GOs and 10 certified sources haven't been done.
- **Tests and dependencies:** a few tests try to reach real sites, and `requirements.txt` and `pyproject.toml` have drifted apart.

## Enhancement candidates
1. Put the code in a private GitHub repo and add CI that runs the tests on every change.
2. Harden security before the citizen launch: CSRF tokens, login rate limits and password reset.
3. Make background jobs durable: save them in the database, resume or fail them cleanly on restart, and add retries.
4. Make the agent's sync fully reliable, so OCR results always reach the server (the cause of the 1,552 records missing a GO number).
5. Turn the "Search by area" placeholder on the landing page into a real district and department search.
6. Split the three oversized files into smaller modules.
7. Update the README for Phases 3.4 to 4.1.
8. Add an unauthenticated `/healthz` check for uptime monitoring.

Recommended starting point: 1 and 2.
