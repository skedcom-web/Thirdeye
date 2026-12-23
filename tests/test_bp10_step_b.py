"""BP10 Step B: the Review menu, the queue filters and All Records. Every old
address keeps working and no role gains or loses a page."""

from __future__ import annotations

import re
from html.parser import HTMLParser

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import registers, review
from goengine.operations import auth
from goengine.operations import review as ops_review
from goengine.workbench.app import create_app

ROLES = [auth.ROLE_PLATFORM_ADMIN, auth.ROLE_REVIEWER, auth.ROLE_AUDITOR, auth.ROLE_READ_ONLY]
REVIEW_MENU = ["/ops/review", "/ops/review/districts", "/ops/review/facts", "/ops/publish", "/ops/automation",
               "/ops/registers?kind=queue", "/ops/registers?kind=all",
               "/ops/review/dashboard"]
SPECIALIST = ["/ops/failures", "/ops/review?queue=failure", "/ops/metadata-workbench", "/ops/ocr-recovery"]
OLD_ADDRESSES = [
    "/ops/review", "/ops/review/dashboard", "/ops/review/districts", "/ops/metadata-workbench", "/ops/ocr-recovery",
    "/ops/failures", "/ops/publication", "/ops/registers",
    *[f"/ops/review?queue={q}" for q in ("extraction", "ready_for_approval", "needs_correction", "likely_non_go",
                                        "ocr_issues", "ocr", "metadata", "failure")],
    *[f"/ops/registers?kind={k}" for k in ("pending", "approved", "rejected", "published", "queue", "exceptions")],
    "/ops/review?queue=ocr&page_size=50&page=2", "/ops/registers?kind=approved&q=health&sort=go_date&direction=asc&page=2",
    "/ops/review/districts?district=Salem", "/workbench",
]


@pytest.fixture
def app(conn, settings, parsed_documents):
    return create_app(settings)


@pytest.fixture
def ids(conn, app):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]


def client_for(app, conn, role):
    client = TestClient(app)
    login_as(client, conn, username=role, role=role)
    return client


class _Menus(HTMLParser):
    """The links under each drop-down button, by the button's id."""

    def __init__(self):
        super().__init__()
        self.menus, self.current, self.depth = {}, None, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "div":
            if "nav-group-menu" in (a.get("class") or ""):
                self.current, self.depth = a["aria-labelledby"], 0
                self.menus[self.current] = []
            if self.current:
                self.depth += 1
        if tag == "a" and self.current:
            self.menus[self.current].append(a["href"])

    def handle_endtag(self, tag):
        if tag == "div" and self.current:
            self.depth -= 1
            if self.depth == 0:
                self.current = None


def menus(client):
    parser = _Menus()
    parser.feed(client.get("/ops/review").text)
    return parser.menus


@pytest.mark.parametrize("role", ROLES)
def test_menu_is_the_same_for_every_role_and_every_entry_opens(app, conn, role):
    client = client_for(app, conn, role)
    found = menus(client)
    assert found["navReview"] == REVIEW_MENU
    assert found["navExtract"][-4:] == SPECIALIST
    assert "navRegisters" not in found
    for links in ("navReview", "navExtract"):
        for href in found[links]:
            assert client.get(href).status_code == 200, href


@pytest.mark.parametrize("url", OLD_ADDRESSES)
def test_every_old_address_still_works(app, conn, url):
    assert client_for(app, conn, auth.ROLE_READ_ONLY).get(url).status_code == 200


def test_old_addresses_need_sign_in_and_unknown_values_are_refused(app, conn):
    anonymous = TestClient(app)
    for url in ("/ops/registers?kind=all", "/ops/review", "/ops/review/dashboard"):
        assert anonymous.get(url, follow_redirects=False).status_code == 303
    client = client_for(app, conn, auth.ROLE_REVIEWER)
    assert client.get("/ops/registers?kind=nonsense").status_code == 404
    assert client.get("/ops/review?queue=nonsense").status_code == 400


def _counts(html):
    return {m[0]: int(m[1]) for m in re.findall(
        r'href="/ops/review\?queue=([a-z_]+)[^"]*"[^>]*>[^<]*<span class="qf-count">(\d+)</span>', html)}


def _rows(html):
    return len(re.findall(r'id="review-record-\d+-btn"', html))


def test_each_filter_count_equals_its_rows_and_keeps_department_and_page_size(app, conn, ids):
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'go_date'", (ids[0],))
    review.approve(conn, ids[1], reviewer="x", acknowledged=True, reason="checked in test")
    client = client_for(app, conn, auth.ROLE_REVIEWER)
    department = conn.execute("SELECT department FROM sources LIMIT 1").fetchone()["department"]
    for dept in (None, department):
        suffix = f"&department={dept}" if dept else ""
        counts = _counts(client.get(f"/ops/review?page_size=50{suffix}").text)
        assert set(counts) == {"extraction", "ocr", "metadata", "failure", *ops_review.SMART_QUEUES}
        for queue, count in counts.items():
            page = client.get(f"/ops/review?queue={queue}&page_size=50{suffix}").text
            assert _rows(page) == count, queue
            assert page.count('aria-current="true"') == 1
            link = re.search(r'id="review-queue-ocr-btn" href="([^"]+)"', page).group(1)
            assert "page_size=50" in link and (not dept or "department=" in link)


def test_all_records_tabs_match_the_database(app, conn, ids):
    approve_and_publish(conn, ids[0])
    review.approve(conn, ids[1], reviewer="x", acknowledged=True, reason="checked in test")
    review.reject(conn, ids[2], reviewer="x", reason="not a GO")
    counts = registers.counts(conn)
    total = conn.execute("SELECT COUNT(*) AS n FROM go_records").fetchone()["n"]
    assert counts["all"] == total == counts["pending"] + counts["approved"] + counts["rejected"]
    client = client_for(app, conn, auth.ROLE_AUDITOR)
    page = client.get("/ops/registers?kind=all&page_size=100").text
    assert {int(x) for x in re.findall(r'<a href="/records/(\d+)">', page)} == set(ids)
    assert list(registers.KINDS) == ["all", "pending", "approved", "rejected", "published", "queue", "exceptions"]
    assert '<h1 class="occ-page-title">All Records</h1>' in page
    waiting = client.get("/ops/registers?kind=queue").text
    assert '<h1 class="occ-page-title">Waiting to Publish</h1>' in waiting
    assert [int(x) for x in re.findall(r'<a href="/records/(\d+)">', waiting)] == [ids[1]]


def test_no_heading_still_uses_the_old_names(app, conn):
    client = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN)
    for url in ("/ops", "/ops/dashboard", "/ops/review", "/ops/review/dashboard", "/ops/registers?kind=all",
                "/ops/registers?kind=queue"):
        text = client.get(url).text
        for old in ("GO Registers", "Review Operations Dashboard", "Review Center", "Publication Queue"):
            assert old not in text, (url, old)
