"""Publish navigation, post-approval navigation and published counts.

"Published" has one definition (review.published_where). Approved-but-
unpublished, withdrawn, rejected and pending records are never counted."""

from __future__ import annotations

import re

import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient

from goengine import record_publication, registers, review
from goengine.operations import analytics, quality
from goengine.pipeline import run_all
from goengine.workbench.app import create_app


@pytest.fixture
def staff(conn, settings, fetcher, source_id):
    run_all(conn, settings, fetcher, only_due=False)
    conn.commit()
    c = TestClient(create_app(settings))
    login_as(c, conn)
    return c


def _ids(conn):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id")]


def _href(html: str, element_id: str) -> str:
    tag = re.search(rf'<a\b[^>]*id="{element_id}"[^>]*>', html).group(0)
    return re.search(r'href="([^"]+)"', tag).group(1)


def _counts(conn, settings) -> dict:
    home = analytics.homepage_statistics(conn)
    repo = analytics.repository_analytics(conn, settings)
    return {
        "register": registers.counts(conn)["published"],
        "landing": home["total_published"],
        "landing_years": home["years_covered"],
        "landing_departments": home["departments_covered"],
        "repo_total": repo["totals"]["total_published"],
        "repo_pdfs": repo["totals"]["total_pdfs"],
        "repo_today": repo["totals"]["published_today"],
        "repo_year": repo["totals"]["published_this_year"],
        "by_department": sum(d["go_count"] for d in repo["by_department"]),
        "by_year": sum(y["go_count"] for y in repo["by_year"]),
        "funnel": quality.extraction_funnel(conn)["published"],
        "coverage": quality.department_coverage(conn)["covered"],
        "certification": sum(r["records_published"] for r in quality.department_certification(conn, settings)),
    }


# --- navigation destinations ---------------------------------------------------------------
def test_dashboard_publish_links_open_the_go_publication_queue(staff):
    html = staff.get("/ops/dashboard").text
    assert _href(html, "dash-publish-btn") == "/ops/registers?kind=queue"
    assert _href(html, "dash-wf-publish-btn") == "/ops/registers?kind=queue"


def test_area_publication_keeps_its_route_under_the_new_name(staff):
    html = staff.get("/ops/dashboard").text
    assert '<a href="/ops/publication" class="nav-link">Area Publication</a>' in html
    page = staff.get("/ops/publication")
    assert page.status_code == 200 and "Publish districts" in page.text


# --- post-approval navigation ------------------------------------------------------------------
def test_approve_returns_to_the_record_publication_panel_without_publishing(conn, staff):
    rid = _ids(conn)[0]
    response = staff.post(f"/records/{rid}/approve", data={"acknowledge": "1", "reason": "checked in test"}, follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == f"/records/{rid}#publication-panel"
    page = staff.get(f"/records/{rid}").text
    assert 'id="publication-panel"' in page
    assert "APPROVED · NOT PUBLISHED" in page and "Approval does not publish" in page
    assert "Publication blockers" in page or "eligible for publication" in page
    row = conn.execute("SELECT publication_status FROM go_records WHERE id = ?", (rid,)).fetchone()
    assert row["publication_status"] == "unpublished"
    assert conn.execute("SELECT COUNT(*) AS n FROM audit_log WHERE action = 'record.published'").fetchone()["n"] == 0


# --- published counts ---------------------------------------------------------------------------
def test_approved_unpublished_rejected_and_pending_count_as_zero_everywhere(conn, settings, staff):
    a, b = _ids(conn)[:2]
    review.approve(conn, a, reviewer="admin", acknowledged=True, reason="checked in test")
    review.reject(conn, b, reviewer="admin", reason="x")
    counts = _counts(conn, settings)
    assert set(counts.values()) == {0}, counts
    assert analytics.homepage_statistics(conn)["latest_publication_date"] is None
    landing = TestClient(create_app(settings)).get("/").text
    assert re.search(r'data-count-to="0"[^>]*>0</div>\s*<div class="metric-l">[^<]*Total Published GOs', landing)


def test_published_counts_follow_publish_and_withdraw(conn, settings, staff):
    a, b = _ids(conn)[:2]
    approve_and_publish(conn, a, reviewer="admin")
    review.approve(conn, b, reviewer="admin", acknowledged=True, reason="checked in test")  # approved, not published
    counts = _counts(conn, settings)
    for key in ("register", "landing", "repo_total", "repo_pdfs", "repo_today", "repo_year", "funnel", "certification",
                "by_department", "by_year", "coverage", "landing_departments", "landing_years"):
        assert counts[key] == 1, (key, counts)
    record_publication.withdraw(conn, a, actor="admin", reason="test")
    counts = _counts(conn, settings)
    assert set(counts.values()) == {0}, counts
