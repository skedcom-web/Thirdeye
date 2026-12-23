"""Automated governance screens (V008): the automation policy and exception
queue, and the central publication queue with batch publication.

Permissions are the existing ones, unchanged:
- the policy is changed only with PERM_MANAGE_USERS (platform administrator);
- publication, single or batch, only with PERM_PUBLISH;
- running the automation over pending records only with PERM_PUBLISH (it can
  approve, which a reviewer alone cannot do automatically for others);
- every signed-in staff role may look.
"""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote, urlencode

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import automation, publication_queue
from ..operations import auth
from .deps import Config, Conn, LoggedIn, RequirePublish, RequireUsers, templates

_FILTERS = ("q", "department", "district", "source", "jurisdiction", "date_from", "date_to", "readiness")


def register(app: FastAPI) -> None:
    _register_publication_queue(app)
    _register_automation(app)


def _filters(values: dict) -> dict:
    return {k: (values.get(k) or "").strip() for k in _FILTERS}


def _register_publication_queue(app: FastAPI) -> None:
    @app.get("/ops/publish", response_class=HTMLResponse)
    def publication_queue_page(request: Request, conn: Conn, current_user: LoggedIn, page: int = 1, page_size: int = 50,
                               message: str = "", error: str = ""):
        f = _filters(dict(request.query_params))
        page_size = page_size if page_size in (25, 50, 100, 200) else 50
        data = publication_queue.queue(conn, f, page=page, page_size=page_size)
        return templates.TemplateResponse(request, "ops_publish_queue.html", {
            "current_user": current_user, "can_publish": current_user.has_permission(auth.PERM_PUBLISH),
            "q": data, "f": f, "options": publication_queue.filter_options(conn), "qs": urlencode(f),
            "batches": publication_queue.recent_batches(conn), "message": message, "error": error,
            "policy": automation.current_policy(conn),
        })

    @app.post("/ops/publish")
    async def publication_queue_publish(request: Request, conn: Conn, current_user: RequirePublish):
        form = await request.form()
        f = _filters(dict(form))
        if not form.get("confirm"):
            return RedirectResponse("/ops/publish?" + urlencode({**f, "error": "Tick the confirmation box to publish."}),
                                    status_code=303)
        if form.get("scope") == "all":
            ids = publication_queue.eligible_ids(conn, f)
            selection = {"scope": "all eligible matching the filters", "filters": f}
        else:
            ids = [int(v) for v in form.getlist("record_ids") if str(v).isdigit()]
            selection = {"scope": "selected records"}
        try:
            batch_id = publication_queue.start_batch(conn, ids, publisher=current_user.username, selection=selection,
                                                     note=form.get("note"), confirmed=True)
        except publication_queue.BatchError as refused:
            return RedirectResponse("/ops/publish?" + urlencode({**f, "error": str(refused)}), status_code=303)
        publication_queue.process(conn, batch_id, publisher=current_user.username)
        return RedirectResponse(f"/ops/publish/batches/{batch_id}", status_code=303)

    @app.get("/ops/publish/batches/{batch_id}", response_class=HTMLResponse)
    def publication_batch_page(request: Request, batch_id: int, conn: Conn, current_user: LoggedIn):
        try:
            state = publication_queue.summary(conn, batch_id)
        except LookupError as missing:
            raise HTTPException(status_code=404, detail=str(missing)) from missing
        return templates.TemplateResponse(request, "ops_publish_batch.html", {
            "current_user": current_user, "can_publish": current_user.has_permission(auth.PERM_PUBLISH), "s": state})

    @app.post("/ops/publish/batches/{batch_id}/continue")
    def publication_batch_continue(batch_id: int, conn: Conn, current_user: RequirePublish):
        try:
            publication_queue.process(conn, batch_id, publisher=current_user.username)
        except LookupError as missing:
            raise HTTPException(status_code=404, detail=str(missing)) from missing
        return RedirectResponse(f"/ops/publish/batches/{batch_id}", status_code=303)


def _register_automation(app: FastAPI) -> None:
    @app.get("/ops/automation", response_class=HTMLResponse)
    def automation_page(request: Request, conn: Conn, settings: Config, current_user: LoggedIn, page: int = 1,
                        message: str = "", error: str = "", next_after: int = 0):
        policy = automation.current_policy(conn)
        size = 25
        page = max(1, page)
        pending = conn.execute("SELECT COUNT(*) AS n FROM go_records WHERE status = 'pending' "
                               "AND publication_status <> 'published'").fetchone()["n"]
        rows = conn.execute("SELECT id, canonical_go_id FROM go_records WHERE status = 'pending' "
                            "AND publication_status <> 'published' ORDER BY id LIMIT ? OFFSET ?",
                            (size, (page - 1) * size)).fetchall()
        queue = []
        for r in rows:
            g = automation.gate(conn, int(r["id"]), policy, settings=settings, check_file=False)
            queue.append({"id": int(r["id"]), "canonical_go_id": r["canonical_go_id"], **g})
        return templates.TemplateResponse(request, "ops_automation.html", {
            "current_user": current_user, "policy": policy, "history": automation.history(conn),
            "words": automation.SETTING_WORDS, "candidates": automation.INFORMATIONAL_CANDIDATES,
            "can_manage": current_user.has_permission(auth.PERM_MANAGE_USERS),
            "can_run": current_user.has_permission(auth.PERM_PUBLISH),
            "queue": queue, "pending": int(pending), "page": page, "pages": max(1, (int(pending) + size - 1) // size),
            "message": message, "error": error, "next_after": next_after,
        })

    @app.post("/ops/automation/policy")
    async def automation_policy_change(request: Request, conn: Conn, current_user: RequireUsers):
        form = await request.form()
        settings = {name: bool(form.get(name)) for name in
                    ("accept_validated_facts", "auto_approve", "accept_unstated_jurisdiction", "show_accepted_facts_publicly")}
        settings["informational_warnings"] = [c for c in form.getlist("informational_warnings")]
        try:
            automation.set_policy(conn, settings, actor=current_user.username, reason=str(form.get("reason") or ""),
                                  authorised=current_user.has_permission(auth.PERM_MANAGE_USERS))
        except automation.PolicyError as refused:
            return RedirectResponse("/ops/automation?error=" + quote(str(refused)), status_code=303)
        return RedirectResponse("/ops/automation?message=" + quote("Policy saved as a new version."), status_code=303)

    @app.post("/ops/automation/run")
    def automation_run(conn: Conn, settings: Config, current_user: RequirePublish,
                       after_id: Annotated[int, Form()] = 0):
        result = automation.run(conn, settings=settings, limit=200, after_id=after_id)
        if result["policy"] is None:
            return RedirectResponse("/ops/automation?error=" + quote("No automation policy is in force."), status_code=303)
        text = (f"Processed {result['processed']} pending record(s) under {result['policy']}: {result['accepted']} fact(s) "
                f"accepted, {result['approved']} record(s) approved automatically, {result['exceptions']} left for a person"
                + (f", {len(result['failed'])} failed" if result["failed"] else "")
                + (f". More remain after record #{result['next_after']}: run again." if result["next_after"] else "."))
        return RedirectResponse("/ops/automation?" + urlencode({"message": text, "next_after": result["next_after"] or 0}),
                                status_code=303)
