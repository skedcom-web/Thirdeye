"""BP10 Step A: only a pending record can be decided, a published order's
revision needs publish permission, buttons follow the role, redirects stay on
this site, and the drop-down menus are readable."""

from __future__ import annotations

import argparse
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import cli, record_publication, review
from goengine.operations import auth, geography, republish
from goengine.workbench.app import create_app

STATIC = Path(__file__).resolve().parents[1] / "goengine" / "workbench" / "static"


@pytest.fixture
def app(conn, settings, parsed_documents):
    return create_app(settings)


@pytest.fixture
def ids(conn, app):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]


def _client(app, conn, role, username=None):
    client = TestClient(app)
    login_as(client, conn, username=username or role, role=role,
             state_id=_state_id(conn) if role == auth.ROLE_STATE_ADMIN else None)
    return client


def _state_id(conn):
    return geography.add_state(conn, name="Testland", code="TL", actor="test")


def _status(conn, record_id):
    return conn.execute("SELECT status FROM go_records WHERE id = ?", (record_id,)).fetchone()["status"]


def _actions(conn, record_id):
    return [(r["action"], r["actor"]) for r in conn.execute(
        "SELECT action, actor FROM audit_log WHERE entity_type = 'go_record' AND entity_id = ? ORDER BY id",
        (record_id,)).fetchall()]


class _Forms(HTMLParser):
    def __init__(self):
        super().__init__()
        self.posts = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and (a.get("method") or "").lower() == "post" and a.get("action") != "/logout":
            self.posts.append(a.get("action"))
        if a.get("formaction"):
            self.posts.append(a["formaction"])


def _posts(client, url):
    response = client.get(url)
    assert response.status_code == 200, url
    forms = _Forms()
    forms.feed(response.text)
    return forms.posts


# -- state transitions -------------------------------------------------------

def _reject(conn, record_id):
    review.reject(conn, record_id, reviewer="first", reason="bad scan")


def _approve(conn, record_id):
    review.approve(conn, record_id, reviewer="first", acknowledged=True, reason="checked in test")


def test_a_rejected_record_cannot_be_approved_by_any_route(app, conn, ids, settings, monkeypatch, capsys):
    record_id = ids[0]
    _reject(conn, record_id)
    client = _client(app, conn, auth.ROLE_PLATFORM_ADMIN)
    with pytest.raises(review.ReviewError, match="Re-open it"):
        _approve(conn, record_id)
    response = client.post(f"/records/{record_id}/approve", data={"acknowledge": "1", "reason": "checked in test"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"].startswith(f"/records/{record_id}?error=")
    client.post("/records/bulk-approve", data={"record_ids": record_id, "confirm": "1"})
    monkeypatch.setattr(cli, "_settings", lambda args: settings)
    args = argparse.Namespace(record_id=record_id, reviewer="cli", note=None, acknowledge_warnings=True, reason="x")
    assert cli.cmd_approve(args) == 2 and "rejected" in capsys.readouterr().err
    assert _status(conn, record_id) == "rejected"
    assert not [a for a, _ in _actions(conn, record_id) if a == "record.approved"]


def test_an_approved_record_cannot_be_rejected_by_any_route(app, conn, ids, settings, monkeypatch, capsys):
    record_id = ids[0]
    _approve(conn, record_id)
    client = _client(app, conn, auth.ROLE_PLATFORM_ADMIN)
    with pytest.raises(review.ReviewError, match="Re-open it"):
        _reject(conn, record_id)
    response = client.post(f"/records/{record_id}/reject", data={"reason": "x"}, follow_redirects=False)
    assert response.headers["location"].startswith(f"/records/{record_id}?error=")
    response = client.post("/records/bulk-reject", data={"record_ids": record_id, "reason": "Other"},
                           follow_redirects=False)
    assert "bulk_rejected=0&bulk_skipped=1" in response.headers["location"]
    monkeypatch.setattr(cli, "_settings", lambda args: settings)
    assert cli.cmd_reject(argparse.Namespace(record_id=record_id, reviewer="cli", reason="x")) == 2
    assert _status(conn, record_id) == "approved"


@pytest.mark.parametrize("decide,verb", [(_approve, "approved"), (_reject, "rejected")])
def test_a_decision_cannot_be_overwritten_by_repeating_it(conn, ids, decide, verb):
    decide(conn, ids[0])
    with pytest.raises(review.ReviewError, match=f"already {verb}"):
        decide(conn, ids[0])


@pytest.mark.parametrize("first,then,final", [(_reject, "approve", "approved"), (_approve, "reject", "rejected")])
def test_reopen_then_decide_again(app, conn, ids, first, then, final):
    record_id = ids[0]
    first(conn, record_id)
    reviewer = _client(app, conn, auth.ROLE_REVIEWER)
    publisher = _client(app, conn, auth.ROLE_PLATFORM_ADMIN)
    url = f"/records/{record_id}/reopen"
    assert reviewer.post(url, data={"reason": "x"}, follow_redirects=False).status_code == 403
    assert "error=" in publisher.post(url, data={"reason": "  "}, follow_redirects=False).headers["location"]
    publisher.post(url, data={"reason": "decided in error"}, follow_redirects=False)
    assert _status(conn, record_id) == "pending"
    form = {"acknowledge": "1", "reason": "checked"} if then == "approve" else {"reason": "duplicate"}
    reviewer.post(f"/records/{record_id}/{then}", data=form, follow_redirects=False)
    assert _status(conn, record_id) == final
    actions = _actions(conn, record_id)
    assert ("record.reopened", auth.ROLE_PLATFORM_ADMIN) in actions
    assert (f"record.{final}", auth.ROLE_REVIEWER) in actions


def test_reapproval_is_still_subject_to_the_missing_field_check(conn, ids):
    record_id = ids[0]
    _reject(conn, record_id)
    record_publication.reopen_record(conn, record_id, actor="admin", reason="x")
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'subject'", (record_id,))
    with pytest.raises(review.ReviewError, match="MISSING_CRITICAL_FIELD"):
        review.approve(conn, record_id, reviewer="x", acknowledged=True, reason="checked in test")


def test_a_published_or_pending_record_cannot_be_reopened(conn, ids):
    with pytest.raises(record_publication.PublicationError, match="only an approved or rejected"):
        record_publication.reopen_record(conn, ids[0], actor="admin", reason="x")
    approve_and_publish(conn, ids[0])
    with pytest.raises(record_publication.PublicationError, match="withdraw"):
        record_publication.reopen_record(conn, ids[0], actor="admin", reason="x")
    assert _status(conn, ids[0]) == "approved"


def test_record_page_offers_only_the_valid_actions(app, conn, ids):
    pending, approved, rejected = ids[0], ids[1], ids[2]
    _approve(conn, approved)
    _reject(conn, rejected)
    client = _client(app, conn, auth.ROLE_PLATFORM_ADMIN)
    decide = lambda i: {p.rsplit("/", 1)[1] for p in _posts(client, f"/records/{i}") if "/facts/" not in p} & {"approve", "reject", "reopen"}
    assert decide(pending) == {"approve", "reject"}
    assert decide(approved) == {"reopen"}
    assert decide(rejected) == {"reopen"}
    reviewer = _client(app, conn, auth.ROLE_REVIEWER)
    for record_id in (approved, rejected):
        found = {p.rsplit("/", 1)[1] for p in _posts(reviewer, f"/records/{record_id}") if "/facts/" not in p}
        assert not found & {"approve", "reject", "reopen"}


# -- revisions of a published order ------------------------------------------

def _request_revision(conn, record_id, editor):
    return republish.request_revision(conn, record_id, editor=editor, changes={"subject": "Corrected"}, reason="typo")


def _subject(conn, record_id):
    return conn.execute("SELECT normalized_value FROM go_fields WHERE record_id = ? AND field_name = 'subject'"
                        " AND superseded_by IS NULL", (record_id,)).fetchone()["normalized_value"]


def test_revision_needs_a_publisher_who_did_not_request_it(app, conn, ids):
    record_id = ids[0]
    approve_and_publish(conn, record_id)
    before = _subject(conn, record_id)
    reviewer = _client(app, conn, auth.ROLE_REVIEWER, "rita")
    other_reviewer = _client(app, conn, auth.ROLE_REVIEWER, "ravi")
    publisher = _client(app, conn, auth.ROLE_PLATFORM_ADMIN, "pria")
    reviewer.post(f"/records/{record_id}/revisions",
                  data={"field_name": "subject", "new_value": "Corrected", "reason": "typo"})
    revision = republish.revision_history(conn, record_id)[0]["id"]
    url = f"/records/{record_id}/revisions/{revision}/approve"

    response = other_reviewer.post(url, follow_redirects=False)
    assert response.status_code == 403 and _subject(conn, record_id) == before
    assert url not in _posts(other_reviewer, f"/records/{record_id}")
    assert "needs someone who can publish" in other_reviewer.get(f"/records/{record_id}").text

    assert url in _posts(publisher, f"/records/{record_id}")
    assert publisher.post(url, follow_redirects=False, data={"acknowledge": "1", "reason": "checked"}).status_code == 303
    assert _subject(conn, record_id) == "Corrected"
    actions = _actions(conn, record_id)
    assert ("revision.requested", "rita") in actions and ("record.republished", "pria") in actions


def test_a_publisher_cannot_approve_their_own_revision(app, conn, ids):
    record_id = ids[0]
    approve_and_publish(conn, record_id)
    publisher = _client(app, conn, auth.ROLE_PLATFORM_ADMIN, "pria")
    revision = _request_revision(conn, record_id, "pria")
    url = f"/records/{record_id}/revisions/{revision}/approve"
    assert url not in _posts(publisher, f"/records/{record_id}")
    assert "error=" in publisher.post(url, follow_redirects=False).headers["location"]
    assert republish.revision_history(conn, record_id)[0]["status"] == republish.STATUS_DRAFT


def test_withdrawn_and_unpublished_orders(conn, ids, settings):
    withdrawn, unpublished = ids[0], ids[1]
    approve_and_publish(conn, withdrawn)
    draft = _request_revision(conn, withdrawn, "a")
    record_publication.withdraw(conn, withdrawn, actor="admin", reason="check")
    with pytest.raises(republish.RepublishPermissionError):
        republish.approve_revision(conn, draft, settings, reviewer="b")
    # BP10 G4b (H3): a withdrawn order is re-opened and approved again, not revised
    with pytest.raises(republish.RepublishError, match="fresh approval"):
        republish.approve_revision(conn, draft, settings, reviewer="b", can_publish=True, acknowledged=True, reason="checked")
    with pytest.raises(republish.RepublishError, match="fresh approval"):
        _request_revision(conn, withdrawn, "a")
    _approve(conn, unpublished)
    with pytest.raises(republish.RepublishError, match="only a published order"):
        _request_revision(conn, unpublished, "a")


def test_a_revision_cannot_change_a_reopened_record(conn, ids, settings):
    approve_and_publish(conn, ids[0])
    revision = _request_revision(conn, ids[0], "a")
    record_publication.withdraw(conn, ids[0], actor="admin", reason="x")
    record_publication.reopen_record(conn, ids[0], actor="admin", reason="x")
    with pytest.raises(republish.RepublishError, match="re-opened"):
        republish.approve_revision(conn, revision, settings, reviewer="b", can_publish=True, acknowledged=True, reason="checked")


# -- roles -------------------------------------------------------------------

@pytest.fixture
def work(conn, ids):
    """Something for every list to act on: a record missing three core fields,
    one missing a single field, and one already approved."""
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name IN ('go_number', 'go_date', 'subject')",
                 (ids[0],))
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'go_date'", (ids[1],))
    _approve(conn, ids[2])
    return ids


PAGES = ["/ops/review", "/ops/review?queue=ready_for_approval", "/ops/review?queue=needs_correction",
         "/ops/metadata-workbench", "/ops/failures", "/ops/review/dashboard"]


@pytest.mark.parametrize("role", [auth.ROLE_AUDITOR, auth.ROLE_READ_ONLY])
def test_viewers_see_no_action_and_the_server_refuses_each(app, conn, work, role):
    client = _client(app, conn, role)
    for url in PAGES + [f"/records/{i}" for i in work[:3]]:
        assert _posts(client, url) == [], url
        assert "↻ Retry" not in client.get(url).text
    record_id = work[1]
    for path, form in [
        (f"/records/{record_id}/approve", {"override": "1"}), (f"/records/{record_id}/reject", {"reason": "x"}),
        (f"/records/{record_id}/reprocess", {}), (f"/records/{record_id}/reopen", {"reason": "x"}),
        ("/records/bulk-approve", {"record_ids": record_id, "confirm": "1"}),
        ("/records/bulk-reject", {"record_ids": record_id, "reason": "Other"}),
        ("/records/bulk-reprocess", {"record_ids": record_id}),
        ("/ops/review/dashboard/campaign/start", {"target_count": "1"}),
    ]:
        assert client.post(path, data=form, follow_redirects=False).status_code == 403, path
    assert _status(conn, record_id) == "pending"
    assert client.get(f"/documents/1/pdf").status_code == 200  # evidence stays readable


def test_reviewers_and_publishers_keep_their_actions(app, conn, work):
    reviewer = _client(app, conn, auth.ROLE_REVIEWER)
    assert "/records/bulk-approve" in _posts(reviewer, "/ops/review")
    workbench = _posts(reviewer, "/ops/metadata-workbench")  # a record missing a field is blocked
    assert f"/records/{work[1]}/reprocess" in workbench and f"/records/{work[1]}/approve" not in workbench
    assert "/records/bulk-reprocess" in _posts(reviewer, "/ops/failures")
    assert f"/records/{work[0]}/reject" in _posts(reviewer, "/ops/review/dashboard")
    assert not [p for p in _posts(reviewer, "/ops/review/dashboard") if "campaign" in p]
    assert "↻ Retry" not in reviewer.get("/ops/failures").text  # starting a run needs run_certification
    assert not [p for p in _posts(reviewer, f"/records/{work[2]}") if p.endswith(("/publish", "/reopen"))]
    state_admin = _client(app, conn, auth.ROLE_STATE_ADMIN)
    assert f"/records/{work[2]}/reopen" in _posts(state_admin, f"/records/{work[2]}")
    assert "Review &amp; publish" in state_admin.get(f"/records/{work[2]}").text


# -- redirects ---------------------------------------------------------------

@pytest.mark.parametrize("target", ["/ops/failures", "/ops/review/dashboard", "/ops/review?queue=ocr"])
def test_bulk_reprocess_follows_a_local_path(app, conn, ids, target):
    client = _client(app, conn, auth.ROLE_REVIEWER)
    response = client.post("/records/bulk-reprocess", data={"redirect_to": target}, follow_redirects=False)
    assert response.headers["location"].startswith(target)


@pytest.mark.parametrize("target", [
    "//external.example", "//external.example/ops/failures", "https://external.example/", "/\\external.example",
    "/%2F%2Fexternal.example", "/\t/external.example", "javascript:alert(1)", "external.example", "",
])
def test_bulk_reprocess_refuses_anything_else(app, conn, ids, target):
    client = _client(app, conn, auth.ROLE_REVIEWER)
    response = client.post("/records/bulk-reprocess", data={"redirect_to": target}, follow_redirects=False)
    assert response.headers["location"].startswith("/ops/failures?")


def test_single_rejection_returns_to_the_record_with_a_message(app, conn, ids):
    record_id = ids[0]
    client = _client(app, conn, auth.ROLE_REVIEWER)
    response = client.post(f"/records/{record_id}/reject", data={"reason": "bad scan"}, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == f"/records/{record_id}?done=rejected"
    assert f"Record #{record_id} has been rejected" in client.get(response.headers["location"]).text
    assert "outcome-banner" not in client.get(f"/records/{ids[1]}?done=rejected").text


# -- menu contrast (the rendered check is done in a browser) -----------------

def _theme(css, name):
    pattern = r":root\s*\{(.*?)\n\}" if name == "light" else rf':root\[data-theme="{name}"\]\s*\{{(.*?)\n\}}'
    return dict(re.findall(r"--([\w-]+):\s*([^;]+);", re.search(pattern, css, re.S).group(1)))


def _rgba(value):
    value = value.strip()
    if value.startswith("#"):
        return [int(value[i:i + 2], 16) for i in (1, 3, 5)] + [1.0]
    parts = [float(x) for x in re.findall(r"[\d.]+", value)]
    return parts[:3] + [parts[3] if len(parts) > 3 else 1.0]


def _over(top, under):
    return [top[i] * top[3] + under[i] * (1 - top[3]) for i in range(3)] + [1.0]


def _contrast(a, b):
    def lum(c):
        f = lambda v: v / 255 / 12.92 if v / 255 <= .04045 else ((v / 255 + .055) / 1.055) ** 2.4
        return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2])
    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + .05) / (lo + .05)


@pytest.mark.parametrize("theme", ["light", "dark", "glass"])
def test_menu_text_meets_contrast_in_every_theme(theme):
    css = (STATIC / "theme.css").read_text(encoding="utf-8")
    assert "header.app-header .nav-group-menu a { color: var(--ink); }" in css
    assert "header.app-header .nav-group-menu a:hover," in css
    values = _theme(css, "light") if theme == "light" else {**_theme(css, "light"), **_theme(css, theme)}
    panel = _rgba(values["panel"])
    if theme == "glass":  # the menu's own, nearly solid, background over the darkest thing behind it
        override = re.search(r':root\[data-theme="glass"\] \.nav-group-menu \{ background: ([^;]+); \}', css).group(1)
        panel = _over(_rgba(override), [0, 0, 0, 1.0])
    assert _contrast(_rgba(values["ink"]), panel) >= 4.5
    hover_ink = _rgba(values.get("menu-hover-ink", values["accent"]))
    assert _contrast(hover_ink, _over(_rgba(values["accent-soft"]), panel)) >= 4.5


@pytest.mark.parametrize("theme", ["light", "dark", "glass"])
def test_the_dimmed_advanced_menu_button_stays_readable(theme):
    css = (STATIC / "theme.css").read_text(encoding="utf-8")
    opacity = float(re.search(r"\.nav-group-advanced \.nav-group-toggle \{ opacity: ([\d.]+);", css).group(1))
    values = _theme(css, "light") if theme == "light" else {**_theme(css, "light"), **_theme(css, theme)}
    bar = _rgba(values["header-bg"])
    if bar[3] < 1:  # glass: the bar is translucent over the page gradient
        bar = _over(bar, _rgba("#dbe4ff"))
    ink = _over(_rgba(values["header-ink"])[:3] + [opacity], bar)
    assert _contrast(ink, bar) >= 4.5
