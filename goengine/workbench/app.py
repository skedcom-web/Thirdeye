"""Modules 7 & 11 -- Validation Workbench + Operations Control Center (FastAPI).

Every route requires an authenticated session (Module 11) except /login and
/setup. Write actions carry a specific permission requirement on top of
that. The authenticated username replaces what used to be a free-text
"reviewer"/"annotator"/"added by" form field in Phase 1/2 -- that field was
spoofable by design (anyone could type any name); the session identity is not.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from urllib.parse import urlencode
from typing import Annotated

from fastapi import FastAPI, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .. import assessment, audit, district_rules, intelligence, pipeline, public, record_publication, registers, registry, repository, review
from ..certification import calibration as calib
from ..certification import categorize
from ..certification import failures as failure_intel
from ..certification import golden, run_full_certification
from ..certification.sources import certification_summary, certify_source
from ..config import COOKIE_SECURE, Settings
from ..db import init_db
from ..discovery import crawler
from ..extraction import metadata as meta
from ..extraction import tables as tableengine
from ..extraction.patterns import TN_DISTRICTS
from ..extraction.text import load_pages
from ..fetching import FetchError
from ..operations import auth
from .. import overrides as overrides_mod
from ..operations import citizen as ops_citizen
from ..operations import engagement as ops_engagement
from ..operations import republish as ops_republish
from ..facts import review as fact_review
from ..facts import view as facts_view
from ..facts import validation as facts_validation
from .deps import (
    CITIZEN_SESSION_COOKIE,
    Config,
    Conn,
    CurrentCitizen,
    CurrentUser,
    FetcherDep,
    LoggedIn,
    RequireCertify,
    RequireCitizen,
    RequireEscalate,
    RequirePublish,
    RequireReview,
    SESSION_COOKIE,
    STATIC_DIR,
    VisitorCookieMiddleware,
    VisitorId,
    get_fetcher,
    templates,
)
from . import delivery
from .maps import map_shapes, search_names
from .security import LoginLimiter, safe_next


def _jurisdiction_conditions(conn: sqlite3.Connection, record_id: int) -> list:
    row = conn.execute("SELECT conditions FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    return json.loads(row["conditions"]) if row is not None and row["conditions"] else []


def _financial_view(conn: sqlite3.Connection, record_id: int) -> dict:
    """BP04: financial facts with their decoded details, and what each empty
    optional field actually means (never a bare "not found")."""
    facts = [dict(r) for r in conn.execute(
        "SELECT * FROM go_financial_entries WHERE record_id = ? ORDER BY id", (record_id,)).fetchall()]
    for f in facts:
        f["details"] = json.loads(f["details"] or "{}")
    operative = next((f for f in facts if f["is_operative"]), None)
    label = {"APPROVED_ALLOCATION": "approved allocation", "SANCTIONED_AMOUNT": "sanctioned amount",
             "PROPOSED_AMOUNT": "proposed amount"}.get(operative["role_type"] if operative else None, "operative amount")
    jur = conn.execute("SELECT jurisdiction_type FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    jtype = jur["jurisdiction_type"] if jur is not None else None
    own = [f for f in facts if f["details"].get("current_order", True)
           and f["role_type"] in ("SANCTIONED_AMOUNT", "APPROVED_ALLOCATION", "PROPOSED_AMOUNT", "ESTIMATED_EXPENDITURE", "UNKNOWN")]
    budget = ("AMBIGUOUS", "Several amounts compete; none is selected. See Financial entries.") if own else \
             ("NOT_STATED", "The order states no allocation of its own.")
    district = {
        "MULTI_DISTRICT": ("NOT_APPLICABLE", "Several districts apply, so no single district field. See Jurisdiction."),
        "STATEWIDE": ("NOT_APPLICABLE", "Statewide, so no single district field. See Jurisdiction."),
    }.get(jtype, ("UNKNOWN", "The order does not establish which district applies."))
    return {"facts": facts, "budget_label": label,
            "empty_status": {"budget": budget, "district": district,
                             "scheme_name": ("NOT_STATED", "No scheme is named."),
                             "programme_name": ("NOT_STATED", "No specific programme is named.")}}


def _understanding_view(conn: sqlite3.Connection, record_id: int) -> dict:
    """BP05: what the order does, and its reconstructed tables as grids."""
    row = conn.execute("SELECT payload FROM record_understanding WHERE record_id = ? ORDER BY id DESC LIMIT 1", (record_id,)).fetchone()
    data = json.loads(row["payload"]) if row is not None else None
    grids = []
    stored = conn.execute(
        "SELECT t.structure FROM extraction_tables t JOIN go_records r ON r.extraction_id = t.extraction_id"
        " WHERE r.id = ? ORDER BY t.page_number, t.table_index", (record_id,)).fetchall()
    for found in stored:
        table = json.loads(found["structure"])
        rows: dict[int, list] = {}
        for cell in table["cells"]:
            rows.setdefault(cell["row"], []).append(cell)
        grids.append({**table, "rows": [sorted(rows[k], key=lambda c: c["col"]) for k in sorted(rows)],
                      "uncertain_cells": sum(c["uncertain"] for c in table["cells"])})
    added = {(m["page"], m["office"]) for t in (data or {}).get("committees") or [] for m in t["members"] if m.get("added_by_this_order")}
    for grid in grids:
        for cells in grid["rows"]:
            text = " ".join(" ".join(c["text"].split()) for c in cells)
            if any(page == grid["page"] and office in text for page, office in added):
                for c in cells:
                    c["highlight"] = True
    return {"data": data, "tables": grids}


# What the record page lists as its decision history.
_DECISION_ACTIONS = frozenset({
    "record.approved", "record.rejected", "record.reopened", "record.published", "record.withdrawn",
    "record.republished", "field.corrected", "field.status_set", "jurisdiction.decided",
    "record.blockers_overridden",
})


def _record_error_redirect(record_id: int, message: str) -> RedirectResponse:
    """A rejected decision (missing core field, empty reason, etc.) is an
    expected, correctable outcome -- not a server error -- so it belongs
    back on the record page as a readable banner, not a raw JSON 400 the
    browser renders as a blank page with no way back."""
    from urllib.parse import quote

    return RedirectResponse(f"/records/{record_id}?error={quote(message)}", status_code=303)


def _post_login_destination(user: auth.User) -> str:
    """Where a role lands after authenticating with no specific `next` in
    hand -- Phase 3.1's role routing. `/` is the public landing page, so it
    is never a sensible post-login target."""
    if user.role == auth.ROLE_REVIEWER:
        return "/ops/review"
    if user.role == auth.ROLE_AUDITOR:
        return "/audit"
    return "/ops/dashboard"  # platform_admin, state_admin, read_only


def _client_address(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _login_wait_message(seconds: int) -> str:
    minutes = max(1, (seconds + 59) // 60)
    return f"Too many sign-in attempts. Please try again in {minutes} minute{'s' if minutes != 1 else ''}."


def _audit_login_wait(conn: sqlite3.Connection, realm: str, began: list[str], user_id: int | None) -> None:
    """One entry per wait, not per failure. Never records what was typed:
    people sometimes type a password into the name box."""
    for limit in began:
        audit.record(
            conn, action="login.wait_started", entity_type="user" if realm == "staff" else "citizen_user",
            entity_id=user_id if limit != "address" else None, actor="login-limiter",
            detail={"login": realm, "limit": limit, "known_account": user_id is not None},
        )


def _landing_stats(conn: sqlite3.Connection, settings: Settings) -> dict:
    """Phase 3.6 Initiative C -- the landing page's repository statistics.
    Reuses operations/analytics.py's homepage_statistics() (the same
    definitions /ops/repository's Analytics Center uses) rather than a
    second set of queries that could drift out of sync with it. Previously
    this mixed real numbers with one dead placeholder tile ("Citizens
    Connected") that had no data source and always rendered "--"; replaced
    outright rather than carried forward, per "only real repository data
    may be shown.\""""
    from ..operations import analytics as ops_analytics

    return ops_analytics.homepage_statistics(conn)


def _bootstrap_admin_from_env(settings: Settings) -> None:
    """If the DB has no users yet and THIRDEYE_ADMIN_USERNAME/PASSWORD are
    set, create the first platform_admin automatically instead of forcing a
    human through /setup on every deploy. This matters specifically on
    platforms where the DB file doesn't survive a redeploy (e.g. no
    persistent disk actually attached) -- without it, every deploy locks
    everyone out until someone manually re-runs /setup. No-op (falls back to
    the manual /setup flow) if the env vars aren't set, so no default
    credential is ever baked into the app itself."""
    import os

    username = os.environ.get("THIRDEYE_ADMIN_USERNAME")
    password = os.environ.get("THIRDEYE_ADMIN_PASSWORD")
    if not username or not password:
        return

    conn = init_db(settings)
    try:
        if auth.has_any_users(conn):
            return
        try:
            auth.create_user(
                conn, username=username.strip(), password=password,
                role=auth.ROLE_PLATFORM_ADMIN, actor="startup-bootstrap",
            )
        except auth.AuthError:
            pass  # e.g. password too short -- leave it to manual /setup rather than crash startup
    finally:
        conn.close()


def _bootstrap_agent_key_from_env(settings: Settings) -> None:
    """If THIRDEYE_BOOTSTRAP_AGENT_KEY is set, guarantees it's always a
    valid agent key -- the same reasoning as _bootstrap_admin_from_env
    above: Render env vars survive a redeploy even though the database
    doesn't, so the local agent's saved key never goes stale after a reset
    and never needs to be regenerated by hand. No-op if the env var isn't
    set, so no key is ever baked into the app itself."""
    import os

    from ..operations import agent_auth

    token = os.environ.get("THIRDEYE_BOOTSTRAP_AGENT_KEY")
    if not token:
        return

    conn = init_db(settings)
    try:
        agent_auth.ensure_key(conn, token, label="Bootstrap Agent Key", created_by="startup-bootstrap")
    finally:
        conn.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings.load()
    resolved.ensure_dirs()
    # Create the schema once at startup so a fresh checkout can serve
    # immediately; per-request connections stay short-lived.
    init_db(resolved).close()
    _bootstrap_admin_from_env(resolved)
    _bootstrap_agent_key_from_env(resolved)

    app = FastAPI(title="Thirdeye Operations Control Center", version="0.3.1")
    app.state.settings = resolved
    app.state.login_limiter = LoginLimiter()
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.add_middleware(VisitorCookieMiddleware)
    delivery.install(app)

    # -----------------------------------------------------------------------
    # Container readiness probe (Docker HEALTHCHECK / compose healthcheck).
    # Unauthenticated on purpose, so it reveals nothing beyond ok/error: the
    # detailed, login-only view stays at /api/health.
    # -----------------------------------------------------------------------
    @app.get("/healthz")
    def healthz(request: Request):
        import tempfile

        from .. import migrations, pg
        from ..db import _database_url

        current = request.app.state.settings
        try:
            # A direct (unpooled) probe with a short connect timeout, so a
            # down database answers 503 quickly instead of waiting on the pool.
            probe = pg.connect_url(_database_url(current), pooled=False)
            try:
                probe.execute("SELECT 1").fetchone()
                # Real readiness: the schema this code expects, not merely an
                # open port or a reachable server.
                migrations.assert_at_head(probe)
            finally:
                probe.close()
            current.repository_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=current.repository_dir, prefix=".healthz-"):
                pass
        except Exception:
            return JSONResponse({"status": "error"}, status_code=503)
        return JSONResponse({"status": "ok"})

    # -----------------------------------------------------------------------
    # Module 11 -- Auth: first-run setup, login, logout
    # -----------------------------------------------------------------------
    @app.get("/setup", response_class=HTMLResponse)
    def setup_form(request: Request, conn: Conn):
        if auth.has_any_users(conn):
            return RedirectResponse("/login", status_code=303)
        return templates.TemplateResponse(request, "setup.html", {})

    @app.post("/setup")
    def setup_submit(
        request: Request,
        conn: Conn,
        username: Annotated[str, Form()],
        password: Annotated[str, Form()],
        confirm_password: Annotated[str, Form()],
    ):
        if auth.has_any_users(conn):
            return RedirectResponse("/login", status_code=303)
        if password != confirm_password:
            return templates.TemplateResponse(
                request, "setup.html", {"error": "Passwords do not match"}, status_code=400
            )
        try:
            user_id = auth.create_user(
                conn, username=username.strip(), password=password,
                role=auth.ROLE_PLATFORM_ADMIN, actor="setup",
            )
        except auth.AuthError as exc:
            return templates.TemplateResponse(
                request, "setup.html", {"error": str(exc)}, status_code=400
            )
        user = auth.get_user(conn, user_id)
        token = auth.create_session(conn, user)
        response = RedirectResponse(_post_login_destination(user), status_code=303)
        response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
        return response

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request, conn: Conn, next: str = ""):
        if not auth.has_any_users(conn):
            return RedirectResponse("/setup", status_code=303)
        return templates.TemplateResponse(request, "login.html", {"next": safe_next(next) or ""})

    @app.post("/login")
    def login_submit(
        request: Request,
        conn: Conn,
        username: Annotated[str, Form()],
        password: Annotated[str, Form()],
        next: Annotated[str, Form()] = "",
    ):
        limiter, address = request.app.state.login_limiter, _client_address(request)
        wait = limiter.attempt("staff", username, address)
        if wait:
            return templates.TemplateResponse(
                request, "login.html", {"error": _login_wait_message(wait), "next": safe_next(next) or ""},
                status_code=429, headers={"Retry-After": str(wait)},
            )
        user = auth.authenticate(conn, username.strip(), password)
        if user is None:
            began = limiter.failed("staff", username, address)
            if began:
                row = conn.execute("SELECT id FROM users WHERE username = ?", (username.strip(),)).fetchone()
                _audit_login_wait(conn, "staff", began, int(row["id"]) if row else None)
            return templates.TemplateResponse(
                request, "login.html", {"error": "Invalid username or password", "next": safe_next(next) or ""},
                status_code=401,
            )
        limiter.succeeded("staff", username, address)
        token = auth.create_session(conn, user)
        # `next` is only trusted when it's a real deep link a protected page
        # redirected from (require_login sets it to request.url.path); an
        # empty value, or literally "/" -- the public landing page -- means
        # "no specific destination", so route by role instead.
        # It arrives in a link or form, so it must also be a path on this site.
        target = safe_next(next)
        destination = target if target and target != "/" else _post_login_destination(user)
        response = RedirectResponse(destination, status_code=303)
        response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
        return response

    @app.post("/logout")
    def logout(request: Request, conn: Conn):
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            auth.delete_session(conn, token)
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(SESSION_COOKIE)
        return response

    # -----------------------------------------------------------------------
    # Phase 3.1 -- public landing page and role-routed /admin entry point
    # -----------------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def landing(
        request: Request, conn: Conn, config: Config, current_user: CurrentUser, current_citizen: CurrentCitizen,
        district: str | None = None,
    ):
        """Everything shown comes from published orders. A district is only
        ever the visitor's own choice in the form, never inferred."""
        district = district_rules.canonical(district)
        if district not in TN_DISTRICTS:
            district = None
        counts = {c["key"]: c["count"] for c in intelligence.citizen_category_counts(conn)}
        return templates.TemplateResponse(
            request, "landing.html",
            {
                "current_user": current_user,
                "current_citizen": current_citizen,
                "stats": _landing_stats(conn, config),
                "districts": TN_DISTRICTS,
                "selected_district": district or "",
                "district_total": public.search_count(conn, district=district) if district else 0,
                "district_orders": intelligence.timeline_feed(conn, district=district, limit=4) if district else [],
                "recent_actions": intelligence.timeline_feed(conn, limit=6),
                # Every subject group, with its real count (0 when no published
                # order matches), so the page keeps its shape while empty.
                "subjects": [{"key": key, "label": label, "count": counts.get(key, 0)}
                             for key, label in intelligence.CATEGORY_LABELS.items()],
                "shapes": map_shapes(),
                "spellings": {d: "|".join(search_names(d)) for d in TN_DISTRICTS},
                "district_counts": {r["district"]: r["project_count"] for r in intelligence.district_ranking(conn)},
            },
        )

    @app.get("/admin")
    def admin_entry(current_user: LoggedIn):
        return RedirectResponse(_post_login_destination(current_user), status_code=303)

    # -----------------------------------------------------------------------
    # Public Government Order browse/search -- the Verified GO Database,
    # open to any visitor. Strictly scoped to approved records (see
    # goengine/public.py); never shares a route or template with the
    # reviewer-only /records/{id}.
    # -----------------------------------------------------------------------
    @app.get("/taluks", response_class=HTMLResponse)
    def public_taluks(request: Request, current_user: CurrentUser, current_citizen: CurrentCitizen):
        return templates.TemplateResponse(
            request, "taluks.html", {"current_user": current_user, "current_citizen": current_citizen},
        )

    @app.get("/villages", response_class=HTMLResponse)
    def public_villages(request: Request, current_user: CurrentUser, current_citizen: CurrentCitizen):
        return templates.TemplateResponse(
            request, "villages.html", {"current_user": current_user, "current_citizen": current_citizen},
        )

    @app.get("/orders", response_class=HTMLResponse)
    def public_orders(
        request: Request,
        conn: Conn,
        current_user: CurrentUser,
        current_citizen: CurrentCitizen,
        visitor_id: VisitorId,
        department: str | None = None,
        district: str | None = None,
        q: str | None = None,
        cat: str | None = None,
        scope: str | None = None,
        page: int = 1,
    ):
        page = max(page, 1)
        limit = 20
        district = district_rules.canonical(district)
        cat = cat if cat in intelligence.CATEGORY_LABELS else None
        records, total = public.search(
            conn,
            department_bucket=department or None,
            district=district or None,
            q=q or None,
            category=cat,
            statewide=scope == "statewide",
            limit=limit,
            offset=(page - 1) * limit,
        )
        if current_user is None:
            # A `cat=` click-through from a category card is category
            # engagement, not the citizen typing a search, so it must not
            # also count as "Search Usage" (query_used stays False for it).
            ops_engagement.log_event(
                conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_ORDERS_VIEW,
                path="/orders", query_used=bool(q) and not cat,
            )
            if cat:
                ops_engagement.log_event(
                    conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_CATEGORY_CLICK,
                    path="/orders", category=cat,
                )
        return templates.TemplateResponse(
            request,
            "orders_list.html",
            {
                "current_user": current_user,
                "current_citizen": current_citizen,
                "records": records,
                "total": total,
                "page": page,
                "limit": limit,
                "has_next": page * limit < total,
                "filters": public.filter_options(conn),
                "selected_department": department or "",
                "selected_district": district or "",
                "q": q or "",
                "selected_category": cat or "",
                "selected_scope": "statewide" if scope == "statewide" else "",
                "category_label": intelligence.CATEGORY_LABELS.get(cat or "", ""),
            },
        )

    @app.get("/timeline", response_class=HTMLResponse)
    def timeline_explorer(
        request: Request, conn: Conn, current_user: CurrentUser, current_citizen: CurrentCitizen,
        visitor_id: VisitorId, view: str = "year", department: str | None = None, district: str | None = None,
        q: str | None = None,
    ):
        """Phase 3.6 Initiative D -- browse published GOs by year, department,
        or GO type without needing to search. Reuses public.search() exactly
        as /orders does (same department-bucket/district/q filters, no new
        query capability) and groups the *same* result set into sections in
        Python -- no new storage, no architecture change. "GO Type" reads
        the series code already embedded in canonical_go_id (e.g.
        "HFW-MS-GO41/2022" -> "MS") rather than adding a column for it."""
        view = view if view in ("year", "department", "go_type") else "year"
        district = district_rules.canonical(district)
        # A generous single page rather than /orders' 20-per-page limit --
        # grouping needs the whole matching set to make sense as sections,
        # not just one page of it. Fine at this repository's current scale;
        # would need real pagination if that scale changes materially.
        records, total = public.search(
            conn, department_bucket=department or None, district=district or None, q=q or None, limit=500,
        )

        groups: dict[str, list] = {}
        for record in records:
            if view == "year":
                key = record.go_date[:4] if record.go_date else "Unknown Year"
            elif view == "department":
                key = record.department or "Unknown Department"
            else:  # go_type
                canonical = conn.execute(
                    "SELECT canonical_go_id FROM go_records WHERE id = ?", (record.record_id,)
                ).fetchone()
                parts = (canonical["canonical_go_id"] or "").split("-") if canonical else []
                key = parts[1] if len(parts) >= 2 else "Unknown Type"
            groups.setdefault(key, []).append(record)

        sorted_groups = sorted(groups.items(), key=lambda kv: kv[0], reverse=(view == "year"))

        if current_user is None:
            ops_engagement.log_event(
                conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_ORDERS_VIEW,
                path="/timeline", query_used=bool(q),
            )

        return templates.TemplateResponse(
            request, "timeline.html",
            {
                "current_user": current_user,
                "current_citizen": current_citizen,
                "view": view,
                "groups": sorted_groups,
                "total": total,
                "shown": len(records),
                "filters": public.filter_options(conn),
                "selected_department": department or "",
                "selected_district": district or "",
                "q": q or "",
            },
        )

    @app.get("/my-area", response_class=HTMLResponse)
    def my_area(
        request: Request, conn: Conn, current_user: CurrentUser, current_citizen: CurrentCitizen,
        visitor_id: VisitorId, district: str | None = None,
    ):
        """Third Eye 4.0 Phase 1: My Area Dashboard + District Intelligence
        (as this district's scorecard) + Financial Intelligence + Timeline
        Intelligence, all computed from real approved go_records -- see
        goengine/intelligence.py's module docstring for the trust boundary
        and what's deliberately NOT fabricated (project status, locations
        finer than district, generated summaries)."""
        district = district_rules.canonical(district)
        summary = intelligence.area_summary(conn, district=district)
        timeline = intelligence.timeline_feed(conn, district=district, limit=30) if summary else []
        finance = intelligence.financial_breakdown(conn, district=district) if summary else None

        if current_user is None:
            ops_engagement.log_event(
                conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_MY_AREA_VIEW,
                path="/my-area",
            )
            # Timeline/Financial Intelligence are sections *within* this one
            # page (4.0's own IA decision), not separate routes -- these are
            # only logged when the section actually had real content to
            # show, so they're a genuine signal, not just "= my_area_view".
            if timeline:
                ops_engagement.log_event(
                    conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_TIMELINE_VIEW,
                    path="/my-area",
                )
            if finance:
                ops_engagement.log_event(
                    conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_FINANCIAL_VIEW,
                    path="/my-area",
                )

        return templates.TemplateResponse(
            request, "my_area.html",
            {
                "current_user": current_user,
                "current_citizen": current_citizen,
                "districts": public.filter_options(conn)["districts"],
                "selected_district": district or "",
                "summary": summary,
                "categories": intelligence.citizen_category_counts(conn, district=district) if summary else [],
                "finance": finance,
                "timeline": timeline,
                "empty_message": intelligence.EMPTY_STATE_MESSAGE,
                "statewide_total": public.search_count(conn, statewide=True) if district else 0,
                "statewide_orders": public.search(conn, statewide=True, limit=3)[0] if district else [],
            },
        )

    @app.get("/districts", response_class=HTMLResponse)
    def districts_ranking(
        request: Request, conn: Conn, current_user: CurrentUser, current_citizen: CurrentCitizen,
        visitor_id: VisitorId, sort: str = "funds",
    ):
        sort = sort if sort in ("funds", "projects") else "funds"
        if current_user is None:
            ops_engagement.log_event(
                conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_DISTRICTS_VIEW, path="/districts",
            )
        return templates.TemplateResponse(
            request, "districts_ranking.html",
            {
                "current_user": current_user,
                "current_citizen": current_citizen,
                "rankings": intelligence.district_ranking(conn, sort=sort),
                "selected_sort": sort,
            },
        )

    def _order_detail_response(
        request: Request, record, record_id: int, conn: sqlite3.Connection, config: Settings,
        current_user, current_citizen, visitor_id: str, ref: str | None,
    ):
        """Shared by /orders/{record_id} and /go/{slug} -- both resolve to a
        PublicRecord differently but render the identical page."""
        from ..operations import quality as ops_quality

        if current_user is None:
            ops_engagement.log_event(
                conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_GO_DETAIL_VIEW,
                path=f"/orders/{record_id}", record_id=record_id,
            )
            if ref == "timeline":
                ops_engagement.log_event(
                    conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_TIMELINE_CLICK,
                    path=f"/orders/{record_id}", record_id=record_id,
                )
        return templates.TemplateResponse(
            request,
            "orders_detail.html",
            {
                "current_user": current_user,
                "current_citizen": current_citizen,
                "record": record,
                "core_fields": meta.CORE_FIELDS,
                "optional_fields": meta.OPTIONAL_FIELDS,
                "district_evidence": district_rules.evidence(conn, record_id),
                "statewide_evidence": conn.execute(
                    "SELECT evidence_page, evidence_text FROM go_jurisdiction WHERE record_id = ?", (record_id,)
                ).fetchone() if record.statewide else None,
                "is_saved": ops_citizen.is_saved(conn, current_citizen.id, record_id) if current_citizen else False,
                # Phase 3.6 Initiative E -- citizen-friendly label only, the
                # numeric Quality Score behind it never reaches this template.
                "confidence_label": ops_quality.publication_confidence(conn, config, record_id),
                # Phase 3.9 Initiatives 6 & 7 -- version + date only, no
                # reviewer identity or before/after values (those stay
                # admin-only on /records/{id}).
                "public_facts": facts_view.public(conn, record_id),
                "republish_status": ops_republish.republish_status(conn, record_id),
                "republish_history": [
                    {"version": r["version"], "republished_at": r["republished_at"]}
                    for r in ops_republish.revision_history(conn, record_id)
                    if r["status"] == ops_republish.STATUS_REPUBLISHED
                ],
            },
        )

    @app.get("/orders/{record_id}", response_class=HTMLResponse)
    def public_order_detail(
        request: Request, record_id: int, conn: Conn, config: Config, current_user: CurrentUser,
        current_citizen: CurrentCitizen, visitor_id: VisitorId, ref: str | None = None,
    ):
        record = public.get(conn, record_id)
        if record is None:
            raise HTTPException(status_code=404, detail="no such Government Order")
        return _order_detail_response(
            request, record, record_id, conn, config, current_user, current_citizen, visitor_id, ref,
        )

    @app.get("/go/{slug}", response_class=HTMLResponse)
    def public_order_detail_by_slug(
        request: Request, slug: str, conn: Conn, config: Config, current_user: CurrentUser,
        current_citizen: CurrentCitizen, visitor_id: VisitorId, ref: str | None = None,
    ):
        """Permanent, shareable GO URL -- e.g. /go/HFW-MS-GO41-2022 -- built
        from the record's already-unique canonical_go_id (see
        goengine/go_identity.py). /orders/{record_id} keeps working exactly
        as before; this is an additional, preferred link, not a replacement."""
        record = public.get_by_slug(conn, slug)
        if record is None:
            raise HTTPException(status_code=404, detail="no such Government Order")
        return _order_detail_response(
            request, record, record.record_id, conn, config, current_user, current_citizen, visitor_id, ref,
        )

    @app.get("/orders/{record_id}/pdf")
    def public_order_pdf(record_id: int, config: Config, conn: Conn):
        located = public.document_id_for(conn, record_id)
        if located is None:
            raise HTTPException(status_code=404, detail="no such Government Order")
        document_id, file_name = located
        payload = repository.read_bytes(config, conn, document_id)
        if payload is None:
            raise HTTPException(status_code=410, detail="file missing from repository")
        safe_name = file_name.replace('"', "")
        return Response(
            content=payload,
            media_type="application/pdf",
            headers={"content-disposition": f'inline; filename="{safe_name}"'},
        )

    # -----------------------------------------------------------------------
    # Phase 4A -- Citizen accounts: registration, login/logout, dashboard,
    # saved searches, bookmarks, and gated downloads. A fully separate
    # identity system from staff auth above -- see CITIZEN_SESSION_COOKIE's
    # docstring in deps.py and schema_citizen.sql's header comment for why.
    # -----------------------------------------------------------------------
    # /register and /citizen/login render the same citizen_auth.html modal --
    # a Log In/Register tab switcher inside one popup, matching a real
    # reference product exactly rather than two separate full pages.
    # default_tab picks which tab/panel starts active; each tab is a real
    # link to the other route (not JS-only), so it degrades correctly
    # without JavaScript and a direct link to either URL always renders the
    # right starting state server-side.
    @app.get("/register", response_class=HTMLResponse)
    def citizen_register_form(request: Request, current_citizen: CurrentCitizen, next: str = ""):
        if current_citizen is not None:
            return RedirectResponse("/dashboard", status_code=303)
        return templates.TemplateResponse(request, "citizen_auth.html", {"next": safe_next(next) or "", "default_tab": "register"})

    @app.post("/register")
    def citizen_register_submit(
        request: Request,
        conn: Conn,
        full_name: Annotated[str, Form()],
        email: Annotated[str, Form()],
        mobile: Annotated[str, Form()] = "",
        password: Annotated[str, Form()] = "",
        confirm_password: Annotated[str, Form()] = "",
        terms_accepted: Annotated[str, Form()] = "",
        next: Annotated[str, Form()] = "",
    ):
        if password != confirm_password:
            return templates.TemplateResponse(
                request, "citizen_auth.html",
                {"error": "Passwords do not match", "next": safe_next(next) or "", "default_tab": "register"}, status_code=400,
            )
        try:
            citizen_id = ops_citizen.register(
                conn, full_name=full_name, email=email, mobile=mobile or None,
                password=password, terms_accepted=bool(terms_accepted),
            )
        except ops_citizen.CitizenError as exc:
            return templates.TemplateResponse(
                request, "citizen_auth.html",
                {"error": str(exc), "next": safe_next(next) or "", "default_tab": "register"}, status_code=400,
            )
        new_citizen = ops_citizen.get_citizen(conn, citizen_id)
        token = ops_citizen.create_session(conn, new_citizen)
        target = safe_next(next)
        destination = target if target and target != "/" else "/dashboard"
        response = RedirectResponse(destination, status_code=303)
        response.set_cookie(CITIZEN_SESSION_COOKIE, token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
        return response

    @app.get("/citizen/login", response_class=HTMLResponse)
    def citizen_login_form(request: Request, current_citizen: CurrentCitizen, next: str = ""):
        if current_citizen is not None:
            return RedirectResponse("/dashboard", status_code=303)
        return templates.TemplateResponse(request, "citizen_auth.html", {"next": safe_next(next) or "", "default_tab": "login"})

    @app.post("/citizen/login")
    def citizen_login_submit(
        request: Request,
        conn: Conn,
        email: Annotated[str, Form()],
        password: Annotated[str, Form()],
        next: Annotated[str, Form()] = "",
    ):
        limiter, address = request.app.state.login_limiter, _client_address(request)
        wait = limiter.attempt("citizen", email, address)
        if wait:
            return templates.TemplateResponse(
                request, "citizen_auth.html",
                {"error": _login_wait_message(wait), "next": safe_next(next) or "", "default_tab": "login"},
                status_code=429, headers={"Retry-After": str(wait)},
            )
        found = ops_citizen.authenticate(conn, email, password)
        if found is None:
            began = limiter.failed("citizen", email, address)
            if began:
                row = conn.execute("SELECT id FROM citizen_users WHERE email = ?", (email.strip().lower(),)).fetchone()
                _audit_login_wait(conn, "citizen", began, int(row["id"]) if row else None)
            return templates.TemplateResponse(
                request, "citizen_auth.html",
                {"error": "Invalid email or password", "next": safe_next(next) or "", "default_tab": "login"},
                status_code=401,
            )
        limiter.succeeded("citizen", email, address)
        token = ops_citizen.create_session(conn, found)
        target = safe_next(next)
        destination = target if target and target != "/" else "/dashboard"
        response = RedirectResponse(destination, status_code=303)
        response.set_cookie(CITIZEN_SESSION_COOKIE, token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
        return response

    @app.post("/citizen/logout")
    def citizen_logout(request: Request, conn: Conn):
        token = request.cookies.get(CITIZEN_SESSION_COOKIE)
        if token:
            ops_citizen.delete_session(conn, token)
        response = RedirectResponse("/", status_code=303)
        response.delete_cookie(CITIZEN_SESSION_COOKIE)
        return response

    @app.get("/dashboard", response_class=HTMLResponse)
    def citizen_dashboard(request: Request, conn: Conn, current_citizen: RequireCitizen):
        return templates.TemplateResponse(
            request,
            "citizen_dashboard.html",
            {
                "current_citizen": current_citizen,
                "recent_downloads": ops_citizen.recent_downloads(conn, current_citizen.id),
                "saved_records": ops_citizen.list_saved_records(conn, current_citizen.id),
                "saved_searches": ops_citizen.list_saved_searches(conn, current_citizen.id),
            },
        )

    @app.post("/orders/{record_id}/save")
    def citizen_toggle_save(record_id: int, conn: Conn, current_citizen: RequireCitizen):
        if public.get(conn, record_id) is None:
            raise HTTPException(status_code=404, detail="no such Government Order")
        ops_citizen.toggle_saved_record(conn, current_citizen.id, record_id)
        return RedirectResponse(f"/orders/{record_id}", status_code=303)

    @app.post("/dashboard/saved-searches")
    def citizen_save_search(
        conn: Conn,
        current_citizen: RequireCitizen,
        label: Annotated[str, Form()] = "",
        department: Annotated[str, Form()] = "",
        district: Annotated[str, Form()] = "",
        q: Annotated[str, Form()] = "",
    ):
        ops_citizen.save_search(
            conn, current_citizen.id, label=label or None,
            department_bucket=department or None, district=district or None, q=q or None,
        )
        return RedirectResponse("/dashboard", status_code=303)

    @app.post("/dashboard/saved-searches/{search_id}/delete")
    def citizen_delete_search(search_id: int, conn: Conn, current_citizen: RequireCitizen):
        ops_citizen.delete_saved_search(conn, current_citizen.id, search_id)
        return RedirectResponse("/dashboard", status_code=303)

    def _require_any_login(request: Request, current_user: CurrentUser, current_citizen: CurrentCitizen):
        """Downloads accept *either* audience -- the blueprint says
        'authenticated users', not 'citizens only'. Neither cookie present
        means genuinely anonymous, so send them to register/login."""
        if current_user is None and current_citizen is None:
            raise HTTPException(
                status_code=303, headers={"Location": f"/citizen/login?next={request.url.path}"},
            )
        return current_user, current_citizen

    @app.get("/orders/{record_id}/download/pdf")
    def download_pdf(record_id: int, request: Request, conn: Conn, config: Config, current_user: CurrentUser, current_citizen: CurrentCitizen, visitor_id: VisitorId):
        current_user, current_citizen = _require_any_login(request, current_user, current_citizen)
        located = public.document_id_for(conn, record_id)
        if located is None:
            raise HTTPException(status_code=404, detail="no such Government Order")
        document_id, file_name = located
        payload = repository.read_bytes(config, conn, document_id)
        if payload is None:
            raise HTTPException(status_code=410, detail="file missing from repository")
        ops_citizen.log_download(
            conn, record_id=record_id, format="pdf",
            citizen_id=current_citizen.id if current_citizen else None,
            staff_user_id=current_user.id if current_user else None,
        )
        if current_user is None:
            ops_engagement.log_event(
                conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_DOWNLOAD,
                path=f"/orders/{record_id}/download/pdf", record_id=record_id,
            )
        safe_name = file_name.replace('"', "")
        return Response(
            content=payload, media_type="application/pdf",
            headers={"content-disposition": f'attachment; filename="{safe_name}"'},
        )

    @app.get("/orders/{record_id}/download/text")
    def download_text(record_id: int, request: Request, conn: Conn, current_user: CurrentUser, current_citizen: CurrentCitizen, visitor_id: VisitorId):
        current_user, current_citizen = _require_any_login(request, current_user, current_citizen)
        text = public.get_full_text(conn, record_id)
        if text is None:
            raise HTTPException(status_code=404, detail="no such Government Order")
        ops_citizen.log_download(
            conn, record_id=record_id, format="text",
            citizen_id=current_citizen.id if current_citizen else None,
            staff_user_id=current_user.id if current_user else None,
        )
        if current_user is None:
            ops_engagement.log_event(
                conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_DOWNLOAD,
                path=f"/orders/{record_id}/download/text", record_id=record_id,
            )
        return Response(
            content=text, media_type="text/plain",
            headers={"content-disposition": f'attachment; filename="go-{record_id}-extracted-text.txt"'},
        )

    @app.get("/orders/{record_id}/download/metadata")
    def download_metadata(record_id: int, request: Request, conn: Conn, current_user: CurrentUser, current_citizen: CurrentCitizen, visitor_id: VisitorId):
        current_user, current_citizen = _require_any_login(request, current_user, current_citizen)
        record = public.get(conn, record_id)
        if record is None:
            raise HTTPException(status_code=404, detail="no such Government Order")
        ops_citizen.log_download(
            conn, record_id=record_id, format="metadata",
            citizen_id=current_citizen.id if current_citizen else None,
            staff_user_id=current_user.id if current_user else None,
        )
        if current_user is None:
            ops_engagement.log_event(
                conn, visitor_id=visitor_id, event_type=ops_engagement.EVENT_DOWNLOAD,
                path=f"/orders/{record_id}/download/metadata", record_id=record_id,
            )
        payload = json.dumps(asdict(record), indent=2, ensure_ascii=False)
        return Response(
            content=payload, media_type="application/json",
            headers={"content-disposition": f'attachment; filename="go-{record_id}-metadata.json"'},
        )

    # -----------------------------------------------------------------------
    # Validation Workbench dashboard (Phase 1). Lives at /workbench, not /:
    # `/` is the public landing page (Phase 3.1) and must not require login.
    # -----------------------------------------------------------------------
    @app.get("/workbench", response_class=HTMLResponse)
    def dashboard(request: Request, conn: Conn, config: Config, current_user: LoggedIn):
        return templates.TemplateResponse(
            request,
            "dashboard.html",
            {
                "sources": registry.list_sources(conn),
                "discovery_counts": crawler.counts_by_status(conn),
                "review_counts": review.counts_by_status(conn),
                "repo_stats": repository.stats(config, conn),
                "pending": review.queue(conn, limit=50),
                "recent_audit": audit.trail(conn, limit=25),
                "current_user": current_user,
            },
        )

    # -----------------------------------------------------------------------
    # Review one record
    # -----------------------------------------------------------------------
    @app.get("/records/{record_id}", response_class=HTMLResponse)
    def record_detail(
        request: Request, record_id: int, conn: Conn, current_user: LoggedIn, error: str | None = None,
        done: str | None = None,
    ):
        from ..operations import review as ops_review

        try:
            summary = review.get_summary(conn, record_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        candidates: dict[str, list[sqlite3.Row]] = {}
        for row in conn.execute(
            """
            SELECT * FROM go_field_candidates
             WHERE record_id = ?
             ORDER BY field_name, confidence DESC
            """,
            (record_id,),
        ).fetchall():
            candidates.setdefault(row["field_name"], []).append(row)

        return templates.TemplateResponse(
            request,
            "record.html",
            {
                "record": summary,
                "pages": load_pages(conn, summary.extraction_id),
                "core_fields": meta.CORE_FIELDS,
                "optional_fields": meta.OPTIONAL_FIELDS,
                "candidates": candidates,
                "trail": audit.trail(conn, entity_type="go_record", entity_id=record_id),
                "provenance": audit.document_provenance(conn, summary.document_id),
                "current_user": current_user,
                "can_review": current_user.has_permission(auth.PERM_REVIEW_RECORDS),
                "can_escalate": current_user.has_permission(auth.PERM_ESCALATE_RECORDS),
                "escalations": ops_review.escalations_for_record(conn, record_id),
                "error": error,
                "done": done,
                # Phase 3.9 Initiatives 6 & 7 -- only meaningful once published.
                "revision_editable_fields": ops_republish.EDITABLE_FIELDS,
                "revisions": ops_republish.revision_history(conn, record_id),
                "revision_previews": {
                    int(rv["id"]): ops_republish.preview_readiness(conn, int(rv["id"]), current_user.username)
                    for rv in ops_republish.revision_history(conn, record_id)
                    if rv["status"] == ops_republish.STATUS_PENDING_REVIEW},
                # BP02
                "readiness": (ready := assessment.readiness(conn, record_id)),
                "can_override": current_user.has_permission(auth.PERM_PUBLISH),
                "overrides": overrides_mod.history(conn, record_id),
                "assessment": ready["assessment"],
                "facts": (staff_facts := facts_view.staff(conn, record_id)),
                "facts_waiting": facts_view.waiting_total(staff_facts),
                # facts-1.2: computed, never stored; changes no decision or permission
                "validation": facts_validation.record_summary(conn, record_id, staff_facts),
                "fact_states": facts_view.STATES,
                "fact_roles": facts_view,
                "decisions": [e for e in reversed(audit.trail(conn, entity_type="go_record", entity_id=record_id,
                                                             limit=1000)) if e.action in _DECISION_ACTIONS],
                "jurisdiction": conn.execute("SELECT * FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone(),
                "jurisdiction_conditions": _jurisdiction_conditions(conn, record_id),
                "all_districts": TN_DISTRICTS,
                "named_districts": district_rules.districts_by_record(conn, [record_id]).get(record_id, []),
                "finance": _financial_view(conn, record_id),
                "understanding": _understanding_view(conn, record_id),
                "jurisdiction_districts": conn.execute(
                    "SELECT jd.* FROM go_jurisdiction_districts jd JOIN go_jurisdiction j ON j.id = jd.jurisdiction_id "
                    "WHERE j.record_id = ? ORDER BY jd.district", (record_id,)).fetchall(),
                "financial_entries": conn.execute(
                    "SELECT * FROM go_financial_entries WHERE record_id = ? ORDER BY is_operative DESC, id", (record_id,)).fetchall(),
                "go_references": conn.execute("SELECT * FROM go_references WHERE record_id = ? ORDER BY id", (record_id,)).fetchall(),
                "publication": record_publication.eligibility(conn, record_id),
                "pub_row": conn.execute(
                    "SELECT publication_status, published_at, published_by, withdrawn_at, withdrawn_by, withdrawn_reason "
                    "FROM go_records WHERE id = ?", (record_id,)).fetchone(),
                "can_publish": current_user.has_permission(auth.PERM_PUBLISH),
                "field_status_values": review.NON_VALUE_STATUSES,
            },
        )

    # -----------------------------------------------------------------------
    # BP02: publication lifecycle (approval never publishes)
    # -----------------------------------------------------------------------
    @app.get("/records/{record_id}/publish", response_class=HTMLResponse)
    def publish_confirm_page(request: Request, record_id: int, conn: Conn, current_user: RequirePublish):
        try:
            summary = review.get_summary(conn, record_id)
            elig = record_publication.eligibility(conn, record_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return templates.TemplateResponse(request, "publish_confirm.html", {
            "record": summary, "elig": elig, "current_user": current_user,
            "refs": conn.execute("SELECT * FROM go_references WHERE record_id = ?", (record_id,)).fetchall(),
        })

    @app.post("/records/{record_id}/publish")
    def post_publish(record_id: int, conn: Conn, current_user: RequirePublish,
                     note: Annotated[str | None, Form()] = None, confirm: Annotated[str | None, Form()] = None):
        try:
            record_publication.publish(conn, record_id, publisher=current_user.username, note=note,
                                       confirmed=bool(confirm))
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except record_publication.PublicationError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/withdraw")
    def post_withdraw(record_id: int, conn: Conn, current_user: RequirePublish, reason: Annotated[str, Form()] = ""):
        try:
            record_publication.withdraw(conn, record_id, actor=current_user.username, reason=reason)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except record_publication.PublicationError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/reopen")
    def post_reopen(record_id: int, conn: Conn, current_user: RequirePublish, reason: Annotated[str, Form()] = ""):
        try:
            record_publication.reopen_record(conn, record_id, actor=current_user.username, reason=reason)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except record_publication.PublicationError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/fields/{field_name}/accept")
    def post_accept_field(record_id: int, field_name: str, conn: Conn, current_user: RequireReview):
        try:
            review.accept_field(conn, record_id, field_name, reviewer=current_user.username)
            assessment.assess_and_store(conn, record_id, actor=current_user.username)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except review.ReviewError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/override")
    def post_override_blockers(
        record_id: int, conn: Conn, current_user: RequirePublish,
        blocker: Annotated[list[str] | None, Form()] = None,
        reason: Annotated[str | None, Form()] = None,
        evidence_page: Annotated[str | None, Form()] = None,
        evidence_quote: Annotated[str | None, Form()] = None,
        confirm: Annotated[str | None, Form()] = None,
    ):
        """BP10 G4b: a human exception. Only an account with publish permission
        reaches this (RequirePublish); the service checks it again."""
        try:
            page = int(evidence_page) if (evidence_page or "").strip() else None
        except ValueError:
            return _record_error_redirect(record_id, "The page must be a number.")
        try:
            overrides_mod.override_blockers(
                conn, record_id, actor=current_user.username, can_publish=True, reason=reason,
                selected=blocker or [], confirmed=bool(confirm), evidence_page=page, evidence_quote=evidence_quote)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except review.ReviewError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}#decision-panel", status_code=303)

    @app.post("/records/{record_id}/fields/{field_name}/status")
    def post_field_status(record_id: int, field_name: str, conn: Conn, current_user: RequireReview,
                          status: Annotated[str, Form()], note: Annotated[str | None, Form()] = None):
        try:
            review.mark_field_status(conn, record_id, field_name, status, reviewer=current_user.username, note=note)
            assessment.assess_and_store(conn, record_id, actor=current_user.username)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except review.ReviewError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/jurisdiction")
    def post_jurisdiction(record_id: int, conn: Conn, current_user: RequireReview, scope: Annotated[str, Form()],
                          districts: Annotated[list[str], Form()] = [], page: Annotated[str, Form()] = "",
                          quote: Annotated[str, Form()] = "", note: Annotated[str, Form()] = ""):
        try:
            review.decide_jurisdiction(conn, record_id, scope, reviewer=current_user.username, districts=districts,
                                       page=int(page) if page.strip().isdecimal() else None, quote=quote, note=note.strip() or None)
            assessment.assess_and_store(conn, record_id, actor=current_user.username)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except review.ReviewError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}#jurisdiction-decision", status_code=303)

    # -----------------------------------------------------------------------
    # BP10 G3c: review of the facts read from an order (references, amounts,
    # cost lines, parties, places). One decision per fact; no "confirm all".
    # -----------------------------------------------------------------------
    def _fact_done(record_id: int, table: str, error: str | None = None, fact_id: int | None = None):
        if error:
            return _record_error_redirect(record_id, error)
        anchor = f"fact-{table}-{fact_id}" if fact_id else f"facts-{table}"
        return RedirectResponse(f"/records/{record_id}#{anchor}", status_code=303)

    def _fact_action(record_id: int, table: str, action, fact_id: int | None = None):
        try:
            action()
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except fact_review.FactReviewError as exc:
            return _fact_done(record_id, table, str(exc))
        except Exception as exc:  # a database rule that refuses it, in plain words
            if type(exc).__name__ == "IntegrityError":
                return _fact_done(record_id, table, str(exc).splitlines()[0][:240])
            raise
        return _fact_done(record_id, table, fact_id=fact_id)

    @app.post("/records/{record_id}/facts/{table}/{fact_id}/confirm")
    def post_fact_confirm(record_id: int, table: str, fact_id: int, conn: Conn, current_user: RequireReview,
                          note: Annotated[str | None, Form()] = None):
        return _fact_action(record_id, table, lambda: fact_review.confirm(
            conn, record_id, table, fact_id, reviewer=current_user.username, note=note), fact_id)

    @app.post("/records/{record_id}/facts/{table}/{fact_id}/correct")
    async def post_fact_correct(record_id: int, table: str, fact_id: int, request: Request, conn: Conn,
                                current_user: RequireReview):
        form = await request.form()
        fields = fact_review.FIELDS.get(table, {})
        changes = {name: form.get(name, "") for name in fields}
        return _fact_action(record_id, table, lambda: fact_review.correct(
            conn, record_id, table, fact_id, reviewer=current_user.username, changes=changes,
            page=form.get("page"), quote=str(form.get("quote", "")), note=str(form.get("note", ""))), fact_id)

    @app.post("/records/{record_id}/facts/{table}/{fact_id}/reject")
    def post_fact_reject(record_id: int, table: str, fact_id: int, conn: Conn, current_user: RequireReview,
                         note: Annotated[str, Form()] = ""):
        return _fact_action(record_id, table, lambda: fact_review.reject(
            conn, record_id, table, fact_id, reviewer=current_user.username, note=note), fact_id)

    @app.post("/records/{record_id}/facts/{table}/{fact_id}/unresolved")
    def post_fact_unresolved(record_id: int, table: str, fact_id: int, conn: Conn, current_user: RequireReview,
                             note: Annotated[str, Form()] = ""):
        return _fact_action(record_id, table, lambda: fact_review.unresolved(
            conn, record_id, table, fact_id, reviewer=current_user.username, note=note), fact_id)

    @app.post("/records/{record_id}/facts/{table}/add")
    async def post_fact_add(record_id: int, table: str, request: Request, conn: Conn, current_user: RequireReview):
        form = await request.form()
        values = {name: form.get(name, "") for name in fact_review.FIELDS.get(table, {})}
        return _fact_action(record_id, table, lambda: fact_review.add(
            conn, record_id, table, reviewer=current_user.username, values=values, page=form.get("page"),
            quote=str(form.get("quote", "")), note=str(form.get("note", "")) or None))

    # -----------------------------------------------------------------------
    # BP10 G6: every fact of every order, filtered, so that review can be
    # resumed. Read only: decisions are made one at a time on the record.
    # -----------------------------------------------------------------------
    @app.get("/ops/review/facts", response_class=HTMLResponse)
    def fact_workspace(
        request: Request, conn: Conn, current_user: LoggedIn, record: str = "", category: str = "",
        state: str = "", warnings: str = "", page_no: str = "", readiness: str = "", publication: str = "",
        page: int = 1,
    ):
        orders, found = [], []
        for r in conn.execute("SELECT id, canonical_go_id, status, publication_status FROM go_records"
                              " ORDER BY id").fetchall():
            sections = facts_view.staff(conn, int(r["id"]))
            order = {**dict(r), "readiness": assessment.readiness(conn, int(r["id"]))["level"],
                     "progress": facts_view.summary(sections)}
            orders.append(order)
            if ((record and record != str(order["id"])) or (readiness and readiness != order["readiness"])
                    or (publication and publication != order["publication_status"])):
                continue
            for table, section in sections.items():
                if category and category != table:
                    continue
                for x in section["rows"]:
                    if ((state and state != x["state"]) or (warnings == "yes" and not x["warnings"])
                            or (warnings == "no" and x["warnings"])
                            or (page_no and page_no != str(x["fact"]["page_number"]))):
                        continue
                    found.append({"order": order, "table": table, "title": section["title"], "x": x})
        size = 50
        pages = max(1, (len(found) + size - 1) // size)
        page = min(max(page, 1), pages)
        filters = {"record": record, "category": category, "state": state, "warnings": warnings, "page_no": page_no,
                   "readiness": readiness, "publication": publication}
        return templates.TemplateResponse(request, "ops_review_facts.html", {
            "current_user": current_user, "orders": orders, "items": found[(page - 1) * size:page * size],
            "total": len(found), "page": page, "pages": pages, "filters": filters,
            "query": urlencode({k: v for k, v in filters.items() if v}), "categories": fact_review.SECTIONS,
            "state_words": facts_view.STATE_WORDS,
            "overall": {k: sum(o["progress"][k] for o in orders)
                        for k in (*facts_view.STATES, "total", "reviewed", "outstanding")},
        })

    # -----------------------------------------------------------------------
    # BP02: GO registers (staff only)
    # -----------------------------------------------------------------------
    @app.get("/ops/registers", response_class=HTMLResponse)
    def go_registers(
        request: Request, conn: Conn, current_user: LoggedIn, kind: str = "pending", q: str = "",
        department: str = "", doc_type: str = "", jurisdiction: str = "", date_from: str = "", date_to: str = "",
        status: str = "", publication: str = "", sort: str = "id", direction: str = "desc", page: int = 1,
        page_size: int = 25,
    ):
        if kind not in registers.KINDS:
            raise HTTPException(status_code=404, detail="no such register")
        page_size = page_size if page_size in (10, 25, 50, 100) else 25
        rows, total = registers.search(
            conn, kind, q=q or None, department=department or None, doc_type=doc_type or None,
            jurisdiction=jurisdiction or None, date_from=date_from or None, date_to=date_to or None,
            status=status or None, publication=publication or None, sort=sort, desc=(direction != "asc"),
            page=page, page_size=page_size, with_eligibility=(kind == "queue"),
        )
        return templates.TemplateResponse(request, "registers.html", {
            "kinds": registers.KINDS, "kind": kind, "meta": registers.KINDS[kind], "counts": registers.counts(conn),
            "rows": rows, "total": total, "page": max(1, page), "page_size": page_size,
            "pages": max(1, (total + page_size - 1) // page_size), "options": registers.filter_options(conn),
            "f": {"q": q, "department": department, "doc_type": doc_type, "jurisdiction": jurisdiction,
                  "date_from": date_from, "date_to": date_to, "status": status, "publication": publication,
                  "sort": sort, "direction": direction},
            "current_user": current_user, "can_publish": current_user.has_permission(auth.PERM_PUBLISH),
            "can_review": current_user.has_permission(auth.PERM_REVIEW_RECORDS),
        })

    # -----------------------------------------------------------------------
    # The original PDF, served from the repository
    # -----------------------------------------------------------------------
    @app.get("/documents/{document_id}/pdf")
    def document_pdf(
        document_id: int, conn: Conn, config: Config, current_user: LoggedIn, download: bool = False,
    ):
        row = conn.execute(
            "SELECT file_name FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="document not found")
        payload = repository.read_bytes(config, conn, document_id)
        if payload is None:
            raise HTTPException(status_code=410, detail="file missing from repository")
        # Default "inline" so the reviewer sees the original beside the
        # extracted fields; ?download=1 (the Document Library's Download
        # link) switches to "attachment" so the browser saves it instead.
        safe_name = row["file_name"].replace('"', "")
        disposition = "attachment" if download else "inline"
        return Response(
            content=payload,
            media_type="application/pdf",
            headers={"content-disposition": f'{disposition}; filename="{safe_name}"'},
        )

    @app.get("/records/{record_id}/tables/{page}/{index}/cells/{row}/{col}.png")
    def table_cell_image(record_id: int, page: int, index: int, row: int, col: int, conn: Conn, config: Config,
                         current_user: LoggedIn):
        """BP05: the piece of the page a table value was read from."""
        found = conn.execute(
            "SELECT t.structure, r.document_id FROM extraction_tables t JOIN go_records r ON r.extraction_id = t.extraction_id"
            " WHERE r.id = ? AND t.page_number = ? AND t.table_index = ?", (record_id, page, index)).fetchone()
        if found is None:
            raise HTTPException(status_code=404, detail="table not found")
        table = json.loads(found["structure"])
        cell = next((c for c in table["cells"] if c["row"] == row and c["col"] == col), None)
        if cell is None:
            raise HTTPException(status_code=404, detail="cell not found")
        payload = repository.read_bytes(config, conn, found["document_id"])
        if payload is None:
            raise HTTPException(status_code=410, detail="file missing from repository")
        return Response(content=tableengine.cell_image(payload, table, cell), media_type="image/png")

    @app.get("/documents/{document_id}/verify")
    def document_verify(document_id: int, conn: Conn, config: Config, current_user: LoggedIn):
        ok, message = repository.verify_document(config, conn, document_id)
        return JSONResponse({"document_id": document_id, "ok": ok, "message": message})

    # -----------------------------------------------------------------------
    # Decisions
    # -----------------------------------------------------------------------
    @app.post("/records/{record_id}/correct")
    def post_correct(
        record_id: int,
        conn: Conn,
        current_user: RequireReview,
        field_name: Annotated[str, Form()],
        new_value: Annotated[str, Form()],
        source_page: Annotated[int | None, Form()] = None,
        note: Annotated[str | None, Form()] = None,
    ):
        try:
            review.correct_field(
                conn, record_id, field_name, new_value.strip(),
                reviewer=current_user.username, source_page=source_page, note=note,
            )
            assessment.assess_and_store(conn, record_id, actor=current_user.username)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except review.ReviewError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/reprocess")
    def post_reprocess(record_id: int, conn: Conn, config: Config, current_user: RequireReview):
        """Re-runs text+OCR+metadata extraction for this record's already-
        archived document (pipeline.parse_document -- the same function the
        bulk CLI --reparse flag already uses), producing a fresh pending
        go_records row rather than mutating the old one, per the write-once
        pattern the rest of this schema follows. The old record is left
        exactly as it was; the reviewer lands on the new one."""
        row = conn.execute("SELECT document_id, status FROM go_records WHERE id = ?", (record_id,)).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="no such record")
        # Reprocessing is non-destructive by design: it creates a NEW pending
        # record and leaves this one (and any human corrections) untouched.
        # BP02 makes the explicit request auditable.
        audit.record(conn, action="record.reprocess_requested", entity_type="go_record", entity_id=record_id,
                     actor=current_user.username, detail={"status": row["status"]})
        new_record_id = pipeline.parse_document(
            conn, config, int(row["document_id"]), actor=current_user.username,
        )
        return RedirectResponse(f"/records/{new_record_id}", status_code=303)

    @app.post("/records/{record_id}/approve")
    def post_approve(
        record_id: int,
        conn: Conn,
        current_user: RequireReview,
        note: Annotated[str | None, Form()] = None,
        acknowledge: Annotated[str | None, Form()] = None,
        reason: Annotated[str | None, Form()] = None,
    ):
        try:
            review.approve(
                conn, record_id, reviewer=current_user.username, note=note,
                acknowledged=bool(acknowledge), reason=reason,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except review.ReviewError as exc:
            # A failed validation (e.g. a core field still missing) is a
            # normal, expected outcome of clicking Approve here -- not a
            # server error, so it belongs back on the record page as a
            # readable banner the reviewer can act on, not a raw JSON 400.
            return _record_error_redirect(record_id, str(exc))
        # Back to the same record with its Publication panel in view. Nothing
        # is published and no confirmation is opened.
        return RedirectResponse(f"/records/{record_id}#publication-panel", status_code=303)

    @app.post("/records/bulk-approve", response_class=HTMLResponse)
    def post_bulk_approve(
        request: Request,
        conn: Conn,
        current_user: RequireReview,
        record_ids: Annotated[list[int], Form()] = [],
        queue: Annotated[str, Form()] = "extraction",
        department: Annotated[str | None, Form()] = None,
        confirm: Annotated[str | None, Form()] = None,
    ):
        """BP02: eligibility-gated bulk approval.

        Step 1 (no `confirm`): a PREVIEW listing every selected record as
        eligible or blocked with its exact reasons; nothing changes.
        Step 2 (`confirm=1`): approves only records that are eligible at that
        moment (re-assessed), one per-record audit event each, never
        publishing anything. Already-decided records are skipped, so a
        retry is idempotent. Confidence is not consulted; eligibility is the
        record's fresh READY_FOR_REVIEW assessment."""
        decisions = []
        for rid in dict.fromkeys(record_ids):
            ok, why = assessment.bulk_eligibility(conn, rid)
            decisions.append({"record_id": rid, "eligible": ok, "reasons": why})
        if not confirm:
            return templates.TemplateResponse(request, "bulk_approve_preview.html", {
                "decisions": decisions, "queue": queue, "department": department, "current_user": current_user,
                "eligible_count": sum(1 for d in decisions if d["eligible"]),
                "blocked_count": sum(1 for d in decisions if not d["eligible"]),
            })
        processed = 0
        skipped: list[tuple[int, str]] = []
        failed: list[tuple[int, str]] = []
        for d in decisions:
            if not d["eligible"]:
                skipped.append((d["record_id"], "; ".join(d["reasons"])))
                continue
            try:
                review.approve(conn, d["record_id"], reviewer=current_user.username, note="bulk approval (eligibility-checked)")
                processed += 1
            except (review.ReviewError, LookupError) as exc:
                skipped.append((d["record_id"], str(exc)))
            except Exception as exc:  # one bad record must never abort the batch
                failed.append((d["record_id"], str(exc)))
        qs = f"queue={queue}"
        if department:
            qs += f"&department={department}"
        qs += f"&bulk_approved={processed}&bulk_skipped={len(skipped)}&bulk_failed={len(failed)}"
        return RedirectResponse(f"/ops/review?{qs}", status_code=303)

    @app.post("/records/bulk-reject")
    def post_bulk_reject(
        conn: Conn,
        current_user: RequireReview,
        reason: Annotated[str, Form()],
        record_ids: Annotated[list[int], Form()] = [],
        queue: Annotated[str, Form()] = "extraction",
        department: Annotated[str | None, Form()] = None,
    ):
        """Bulk Reject (Refinement 3.7/8): mirrors bulk-approve exactly --
        same per-record review.reject() call already used for a single
        rejection (same required reason, same audit trail), same
        skip-not-fail batch behavior. `reason` is one of
        review.BULK_REJECT_REASONS, chosen once for the whole selection and
        stored on every rejected record."""
        if reason not in review.BULK_REJECT_REASONS:
            raise HTTPException(status_code=400, detail="unknown rejection reason")
        processed = 0
        skipped: list[tuple[int, str]] = []
        failed: list[tuple[int, str]] = []
        for record_id in record_ids:
            try:
                review.reject(conn, record_id, reviewer=current_user.username, reason=reason)
                processed += 1
            except (review.ReviewError, LookupError) as exc:
                skipped.append((record_id, str(exc)))
            except Exception as exc:
                failed.append((record_id, str(exc)))

        qs = f"queue={queue}"
        if department:
            qs += f"&department={department}"
        qs += f"&bulk_rejected={processed}&bulk_skipped={len(skipped)}&bulk_failed={len(failed)}"
        return RedirectResponse(f"/ops/review?{qs}", status_code=303)

    @app.post("/records/bulk-reprocess")
    def post_bulk_reprocess(
        conn: Conn,
        config: Config,
        current_user: RequireReview,
        record_ids: Annotated[list[int], Form()] = [],
        redirect_to: Annotated[str, Form()] = "/ops/failures",
    ):
        """Bulk Reprocess (Refinement 3): reuses the exact single-record
        reprocess path (pipeline.parse_document against the already-archived
        document) per selected record -- no new extraction workflow. Each
        reprocess creates a fresh pending go_records row and leaves the
        original untouched, same as the single-record route. Available from
        the Failure Workbench, the Critical Extraction Failure section, and
        the Metadata Workbench, so `redirect_to` carries the caller back to
        wherever it was triggered from."""
        processed = 0
        skipped: list[tuple[int, str]] = []
        failed: list[tuple[int, str]] = []
        for record_id in record_ids:
            row = conn.execute("SELECT document_id FROM go_records WHERE id = ?", (record_id,)).fetchone()
            if row is None:
                skipped.append((record_id, "no such record"))
                continue
            try:
                pipeline.parse_document(conn, config, int(row["document_id"]), actor=current_user.username)
                processed += 1
            except Exception as exc:
                failed.append((record_id, str(exc)))

        safe_redirect = safe_next(redirect_to) or "/ops/failures"
        separator = "&" if "?" in safe_redirect else "?"
        qs = f"bulk_reprocessed={processed}&bulk_skipped={len(skipped)}&bulk_failed={len(failed)}"
        return RedirectResponse(f"{safe_redirect}{separator}{qs}", status_code=303)

    @app.post("/records/{record_id}/reject")
    def post_reject(
        record_id: int,
        conn: Conn,
        current_user: RequireReview,
        reason: Annotated[str, Form()],
    ):
        try:
            review.reject(conn, record_id, reviewer=current_user.username, reason=reason.strip())
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except review.ReviewError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}?done=rejected", status_code=303)

    # -----------------------------------------------------------------------
    # Phase 3.9 Initiatives 6 & 7 -- Published GO Edit & Republish Workflow
    # -----------------------------------------------------------------------
    @app.post("/records/{record_id}/revisions")
    def post_request_revision(
        record_id: int,
        conn: Conn,
        current_user: RequireReview,
        field_name: Annotated[list[str], Form()],
        new_value: Annotated[list[str], Form()],
        reason: Annotated[str, Form()],
    ):
        changes = {name: value.strip() for name, value in zip(field_name, new_value) if value.strip()}
        try:
            ops_republish.request_revision(
                conn, record_id, editor=current_user.username, changes=changes, reason=reason.strip(),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ops_republish.RepublishError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/revisions/{revision_id}/submit")
    def post_submit_revision(record_id: int, revision_id: int, conn: Conn, current_user: RequireReview):
        try:
            ops_republish.submit_for_review(conn, revision_id, editor=current_user.username)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ops_republish.RepublishError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/revisions/{revision_id}/approve")
    def post_approve_revision(
        record_id: int, revision_id: int, conn: Conn, config: Config, current_user: RequireReview,
        acknowledge: Annotated[str | None, Form()] = None,
        reason: Annotated[str | None, Form()] = None,
        override_blocker: Annotated[list[str] | None, Form()] = None,
        override_reason: Annotated[str | None, Form()] = None,
        override_page: Annotated[str | None, Form()] = None,
        override_quote: Annotated[str | None, Form()] = None,
        override_confirm: Annotated[str | None, Form()] = None,
    ):
        try:
            page = int(override_page) if (override_page or "").strip() else None
        except ValueError:
            return _record_error_redirect(record_id, "The evidence page must be a number.")
        try:
            ops_republish.approve_revision(
                conn, revision_id, config, reviewer=current_user.username,
                can_publish=current_user.has_permission(auth.PERM_PUBLISH),
                acknowledged=bool(acknowledge), reason=reason,
                override=({"selected": override_blocker, "reason": override_reason, "confirmed": bool(override_confirm),
                           "evidence_page": page, "evidence_quote": override_quote} if override_blocker else None),
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ops_republish.RepublishPermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ops_republish.RepublishError, review.ReviewError) as exc:
            # The approval is all or nothing (BP10 H2): nothing was changed.
            return _record_error_redirect(record_id, f"The revision was not applied and nothing was changed. {exc}")
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/revisions/{revision_id}/reject")
    def post_reject_revision(
        record_id: int, revision_id: int, conn: Conn, current_user: RequireReview,
        reason: Annotated[str, Form()],
    ):
        try:
            ops_republish.reject_revision(conn, revision_id, reviewer=current_user.username, reason=reason.strip())
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ops_republish.RepublishError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    @app.post("/records/{record_id}/escalate")
    def post_escalate(
        record_id: int,
        conn: Conn,
        current_user: RequireEscalate,
        reason: Annotated[str, Form()],
    ):
        from ..operations import review as ops_review

        try:
            ops_review.escalate(conn, record_id, escalated_by=current_user.username, reason=reason.strip())
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ops_review.OperationsError as exc:
            return _record_error_redirect(record_id, str(exc))
        return RedirectResponse(f"/records/{record_id}", status_code=303)

    # -----------------------------------------------------------------------
    # Module 3 -- Golden Dataset Workbench
    # -----------------------------------------------------------------------
    @app.get("/golden", response_class=HTMLResponse)
    def golden_list(request: Request, conn: Conn, current_user: LoggedIn):
        return templates.TemplateResponse(
            request,
            "golden_list.html",
            {
                "progress": categorize.acquisition_progress(conn),
                "summary": golden.golden_set_summary(conn),
                "documents": golden.list_golden_documents(conn),
                "candidates": golden.candidates_for_golden_set(conn, limit=30),
                "scored_fields": golden.SCORED_FIELDS,
                "current_user": current_user,
                "can_review": current_user.has_permission(auth.PERM_REVIEW_RECORDS),
            },
        )

    @app.post("/golden/add")
    def golden_add(
        conn: Conn,
        current_user: RequireReview,
        document_id: Annotated[int, Form()],
        notes: Annotated[str | None, Form()] = None,
    ):
        try:
            golden_id = golden.add_to_golden_set(
                conn, document_id, added_by=current_user.username, notes=notes
            )
        except (golden.GoldenSetError, LookupError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return RedirectResponse(f"/golden/{golden_id}", status_code=303)

    @app.get("/golden/{golden_document_id}", response_class=HTMLResponse)
    def golden_detail(request: Request, golden_document_id: int, conn: Conn, current_user: LoggedIn):
        try:
            doc = golden.get_golden_document(conn, golden_document_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

        # The machine's own extracted fields are shown as a reference/starting
        # point only -- the annotation itself is a separate, independently
        # stored judgement, never auto-filled from it.
        record_row = conn.execute(
            "SELECT id FROM go_records WHERE document_id = ? ORDER BY id DESC LIMIT 1",
            (doc.document_id,),
        ).fetchone()
        machine_fields = meta.load_fields(conn, int(record_row["id"])) if record_row else {}

        extraction_row = conn.execute(
            "SELECT id FROM extractions WHERE document_id = ? ORDER BY id DESC LIMIT 1",
            (doc.document_id,),
        ).fetchone()
        pages = load_pages(conn, int(extraction_row["id"])) if extraction_row else []

        return templates.TemplateResponse(
            request,
            "golden_annotate.html",
            {
                "doc": doc,
                "machine_fields": machine_fields,
                "pages": pages,
                "scored_fields": golden.SCORED_FIELDS,
                "all_fields": golden.ALL_GOLDEN_FIELDS,
                "current_user": current_user,
                "can_review": current_user.has_permission(auth.PERM_REVIEW_RECORDS),
            },
        )

    @app.post("/golden/{golden_document_id}/annotate")
    def golden_annotate(
        golden_document_id: int,
        conn: Conn,
        current_user: RequireReview,
        field_name: Annotated[str, Form()],
        value: Annotated[str | None, Form()] = None,
        absent: Annotated[str | None, Form()] = None,
        note: Annotated[str | None, Form()] = None,
    ):
        try:
            golden.annotate_field(
                conn, golden_document_id, field_name, None if absent else value,
                annotator=current_user.username, note=note,
            )
        except (golden.GoldenSetError, LookupError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return RedirectResponse(f"/golden/{golden_document_id}", status_code=303)

    # -----------------------------------------------------------------------
    # Module 9 -- Certification Dashboard
    # -----------------------------------------------------------------------
    @app.get("/certification", response_class=HTMLResponse)
    def certification_dashboard(request: Request, conn: Conn, config: Config, current_user: LoggedIn):
        source_rows = conn.execute(
            """
            SELECT id, name, department, url, certification_status, certification_date,
                   last_crawl_success_at, last_crawl_failure_at
              FROM sources
             ORDER BY id
            """
        ).fetchall()

        latest = conn.execute(
            "SELECT * FROM certification_benchmark_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        latest_summary = json.loads(latest["summary"]) if latest else None

        ocr_count = conn.execute(
            "SELECT COUNT(*) AS n FROM extractions WHERE ocr_applied = 1"
        ).fetchone()["n"]

        calibration_buckets = calib.latest_calibration(conn)
        calibration_error = calib.overall_calibration_error(
            [
                calib.CalibrationBucket(
                    field_name=r["field_name"], bucket_low=r["bucket_low"], bucket_high=r["bucket_high"],
                    predictions_count=r["predictions_count"], correct_count=r["correct_count"],
                    mean_stated_confidence=r["mean_stated_confidence"], actual_accuracy=r["actual_accuracy"],
                )
                for r in calibration_buckets
            ]
        ) if calibration_buckets else None

        return templates.TemplateResponse(
            request,
            "certification.html",
            {
                "source_certification_summary": certification_summary(conn),
                "sources": source_rows,
                "discovery_counts": crawler.counts_by_status(conn),
                "repo_stats": repository.stats(config, conn),
                "ocr_count": ocr_count,
                "golden_summary": golden.golden_set_summary(conn),
                "acquisition_progress": categorize.acquisition_progress(conn),
                "latest_run": latest,
                "latest_summary": latest_summary,
                "run_history": conn.execute(
                    "SELECT id, run_at, documents_scored FROM certification_benchmark_runs ORDER BY id DESC LIMIT 10"
                ).fetchall(),
                "top_failure_types": failure_intel.top_failure_types(conn),
                "failure_trend": failure_intel.failure_trend(conn),
                "department_failures": failure_intel.department_failure_counts(conn),
                "language_failures": failure_intel.language_failure_counts(conn),
                "open_issues": failure_intel.list_failures(conn, limit=25),
                "calibration_buckets": calibration_buckets,
                "calibration_error": calibration_error,
                "current_user": current_user,
                "can_certify": current_user.has_permission(auth.PERM_RUN_CERTIFICATION),
            },
        )

    @app.post("/certification/sources/{source_id}/certify")
    def certify_one_source(source_id: int, conn: Conn, config: Config, fetcher: FetcherDep, current_user: RequireCertify):
        from ..operations import geography
        from ..operations.sources import advance_lifecycle_on_certification

        try:
            result = certify_source(conn, config, fetcher, source_id, actor=current_user.username)
            advance_lifecycle_on_certification(conn, source_id, result.result)
            # A source's certification result is what districts.certification_status
            # is computed from -- refresh every district this source counts
            # toward now, so Publication Control reflects it immediately
            # instead of staying stuck on PENDING until someone separately
            # remembers to click "Refresh Certification" on the Districts page.
            for district_id in geography.districts_affected_by_source(conn, source_id):
                geography.refresh_district_certification(conn, district_id, actor=current_user.username)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FetchError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return RedirectResponse("/certification", status_code=303)

    @app.post("/certification/benchmark/run")
    def run_benchmark(conn: Conn, current_user: RequireCertify):
        run_full_certification(conn, actor=current_user.username)
        return RedirectResponse("/certification", status_code=303)

    # -----------------------------------------------------------------------
    # Verified output + audit
    # -----------------------------------------------------------------------
    @app.get("/api/verified")
    def api_verified(conn: Conn, current_user: LoggedIn, limit: int = 500):
        return JSONResponse(review.verified_records(conn, limit=limit))

    @app.get("/api/audit")
    def api_audit(
        conn: Conn,
        current_user: LoggedIn,
        entity_type: str | None = None,
        entity_id: int | None = None,
        limit: int = 200,
    ):
        entries = audit.trail(conn, entity_type=entity_type, entity_id=entity_id, limit=limit)
        return JSONResponse([entry.__dict__ for entry in entries])

    @app.get("/audit", response_class=HTMLResponse)
    def audit_page(request: Request, conn: Conn, current_user: LoggedIn, limit: int = 300, action: str | None = None, entity_type: str | None = None):
        entries = audit.trail(conn, entity_type=entity_type, limit=limit)
        if action:
            entries = [e for e in entries if e.action == action]
        actions = sorted({e.action for e in audit.trail(conn, limit=2000)})
        return templates.TemplateResponse(
            request, "audit.html",
            {
                "entries": entries, "actions": actions, "selected_action": action,
                "selected_entity_type": entity_type, "current_user": current_user,
            },
        )

    _register_operations_routes(app)
    _register_agent_routes(app)
    _register_governance_routes(app)

    return app


def _register_operations_routes(app: FastAPI) -> None:
    """Phase 3 routes, split out to keep this module from growing without bound."""
    from . import operations_routes

    operations_routes.register(app)


def _register_governance_routes(app: FastAPI) -> None:
    """V008: automation policy, exception queue and the central publication queue."""
    from . import governance_routes

    governance_routes.register(app)


def _register_agent_routes(app: FastAPI) -> None:
    """Phase 3.4 -- Local Extraction Agent sync API."""
    from . import agent_routes

    agent_routes.register(app)


def __getattr__(name: str):
    """`goengine.workbench.app:app` (uvicorn's target) is created on first
    access instead of at import time, so importing this module never opens a
    database connection or touches the data directory."""
    if name == "app":
        instance = create_app()
        globals()["app"] = instance
        return instance
    raise AttributeError(name)
