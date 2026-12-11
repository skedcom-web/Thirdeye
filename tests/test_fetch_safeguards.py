"""Pilot safeguards (Sitha, 11 Dec 2026): robots.txt compliance, a tn.gov.in-
only allowlist that can only narrow the default, and strict stop-on-violation.
All HTTP here is mocked (httpx.MockTransport) -- no network access."""

from __future__ import annotations

import hashlib

import httpx
import pytest

from goengine import acquisition, fetching, registry
from goengine.discovery import crawler
from goengine.fetching import FetchError, HttpFetcher, OfflineFetcher, PolicyStop

ROBOTS_OK = b"User-agent: *\nDisallow: /private/\n"
LISTING = "https://www.tn.gov.in/go.php?dep_id=MTE=&year=MjAyNg=="


@pytest.fixture
def mock_http(monkeypatch):
    """Route every httpx.Client the fetcher creates through a handler map
    {url-or-path: (status, body, headers)}; records the URLs requested."""
    routes: dict[str, tuple[int, bytes, dict]] = {}
    seen: list[str] = []
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen.append(url)
        status, body, headers = routes.get(url, routes.get(request.url.path, (404, b"not found", {})))
        return httpx.Response(status, content=body, headers=headers)

    def client_factory(*args, **kwargs):
        kwargs.pop("proxy", None)
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", client_factory)
    sleeps: list[float] = []
    monkeypatch.setattr(fetching.time, "sleep", lambda s: sleeps.append(s))
    return routes, seen, sleeps


@pytest.fixture
def pilot_env(monkeypatch):
    monkeypatch.setenv("THIRDEYE_ALLOWED_HOST_SUFFIXES", "tn.gov.in")
    monkeypatch.setenv("THIRDEYE_STOP_ON_POLICY_VIOLATION", "1")


# --------------------------------------------------------------------------- robots.txt
def test_robots_allows_and_is_fetched_once_with_sha256_logged(mock_http):
    routes, seen, _ = mock_http
    routes["https://www.tn.gov.in/robots.txt"] = (200, ROBOTS_OK, {})
    routes[LISTING] = (200, b"<html></html>", {"content-type": "text/html"})
    f = HttpFetcher(delay_seconds=0)
    assert f.get(LISTING).status_code == 200
    f.get(LISTING)
    assert seen.count("https://www.tn.gov.in/robots.txt") == 1  # cached per host per run
    d = f.robots_log[0]
    assert (d.status, d.rule, d.sha256) == (200, "parsed", hashlib.sha256(ROBOTS_OK).hexdigest())


def test_robots_disallow_refuses_and_records(mock_http):
    routes, seen, _ = mock_http
    routes["https://www.tn.gov.in/robots.txt"] = (200, ROBOTS_OK, {})
    f = HttpFetcher(delay_seconds=0)
    with pytest.raises(FetchError, match="robots.txt disallows"):
        f.get("https://www.tn.gov.in/private/go.pdf")
    assert "https://www.tn.gov.in/private/go.pdf" not in seen  # never requested


def test_robots_disallow_stops_the_run_in_strict_mode(mock_http, pilot_env):
    routes, _, _ = mock_http
    routes["https://www.tn.gov.in/robots.txt"] = (200, b"User-agent: *\nDisallow: /\n", {})
    with pytest.raises(PolicyStop, match="robots.txt disallows"):
        HttpFetcher(delay_seconds=0).get(LISTING)


def test_robots_404_means_allow_all(mock_http):
    routes, _, _ = mock_http
    routes[LISTING] = (200, b"<html></html>", {})
    f = HttpFetcher(delay_seconds=0)
    assert f.get(LISTING).status_code == 200
    assert f.robots_log[0].rule == "allow-all (404/410)"


@pytest.mark.parametrize("status", [500, 503, 403])
def test_robots_5xx_or_other_failure_means_disallow(mock_http, status):
    routes, seen, _ = mock_http
    routes["https://www.tn.gov.in/robots.txt"] = (status, b"oops", {})
    routes[LISTING] = (200, b"<html></html>", {})
    f = HttpFetcher(delay_seconds=0)
    with pytest.raises(FetchError, match="treated as disallow"):
        f.get(LISTING)
    assert LISTING not in seen
    assert f.robots_log[0].rule.startswith("disallow-all")


def test_robots_unavailable_stops_in_strict_mode(mock_http, pilot_env):
    routes, _, _ = mock_http
    routes["https://www.tn.gov.in/robots.txt"] = (502, b"bad gateway", {})
    with pytest.raises(PolicyStop, match="unavailable"):
        HttpFetcher(delay_seconds=0).get(LISTING)


def test_crawl_delay_longer_than_ours_is_honoured(mock_http):
    routes, _, sleeps = mock_http
    routes["https://www.tn.gov.in/robots.txt"] = (200, b"User-agent: *\nCrawl-delay: 5\nAllow: /\n", {})
    routes[LISTING] = (200, b"<html></html>", {})
    f = HttpFetcher(delay_seconds=1.5)
    f.get(LISTING)
    f.get(LISTING)
    assert f.robots_log[0].crawl_delay == 5.0
    assert sleeps and max(sleeps) > 4.0  # waited for Crawl-delay, not our 1.5 s


def test_shorter_crawl_delay_keeps_our_1_5_seconds(mock_http):
    routes, _, sleeps = mock_http
    routes["https://www.tn.gov.in/robots.txt"] = (200, b"User-agent: *\nCrawl-delay: 0.5\n", {})
    routes[LISTING] = (200, b"<html></html>", {})
    f = HttpFetcher(delay_seconds=1.5)
    f.get(LISTING)
    f.get(LISTING)
    assert max(sleeps) > 1.0


# --------------------------------------------------------------------------- host restriction
@pytest.mark.parametrize("url", [
    "https://egazette.nic.in/x.pdf", "https://www.india.gov.in/go.pdf", "https://www.tnega.org/a.pdf",
    "https://example.com/a.pdf",
])
def test_pilot_flag_rejects_everything_outside_tn_gov_in(pilot_env, url):
    with pytest.raises(registry.SourceRejected):
        registry.assert_approved(url)


def test_pilot_flag_keeps_tn_gov_in_and_its_subdomains(pilot_env):
    assert registry.assert_approved("https://www.tn.gov.in/go.php") == "www.tn.gov.in"
    assert registry.assert_approved("https://cms.tn.gov.in/a.pdf") == "cms.tn.gov.in"


def test_default_allowlist_unchanged_without_the_flag(monkeypatch):
    monkeypatch.delenv("THIRDEYE_ALLOWED_HOST_SUFFIXES", raising=False)
    assert registry.is_approved("https://egazette.nic.in/x.pdf")
    assert registry.is_approved("https://www.tnega.org/a.pdf")


def test_flag_can_only_narrow_never_widen(monkeypatch):
    monkeypatch.setenv("THIRDEYE_ALLOWED_HOST_SUFFIXES", "tn.gov.in,example.com")
    with pytest.raises(ValueError, match="only narrow"):
        registry.assert_approved("https://www.tn.gov.in/")


def test_registration_outside_tn_gov_in_refused_under_flag(conn, pilot_env):
    with pytest.raises(registry.SourceRejected):
        registry.add_source(conn, name="x", department="y", url="https://egazette.nic.in/", source_type="go_portal")


def test_off_domain_redirect_stops_the_run(mock_http, pilot_env):
    routes, seen, _ = mock_http
    routes["https://www.tn.gov.in/robots.txt"] = (200, b"User-agent: *\nAllow: /\n", {})
    routes["https://www.tn.gov.in/go/1.pdf"] = (302, b"", {"location": "https://egazette.nic.in/1.pdf"})
    routes["https://egazette.nic.in/1.pdf"] = (200, b"%PDF-1.4", {})
    with pytest.raises(PolicyStop, match="left the approved hosts"):
        HttpFetcher(delay_seconds=0).get("https://www.tn.gov.in/go/1.pdf")


def test_off_domain_redirect_without_strict_mode_is_recorded_not_followed(mock_http, monkeypatch):
    monkeypatch.setenv("THIRDEYE_ALLOWED_HOST_SUFFIXES", "tn.gov.in")
    routes, _, _ = mock_http
    routes["https://www.tn.gov.in/robots.txt"] = (200, b"User-agent: *\nAllow: /\n", {})
    routes["https://www.tn.gov.in/go/1.pdf"] = (302, b"", {"location": "https://egazette.nic.in/1.pdf"})
    with pytest.raises(FetchError, match="redirect left approved sources"):
        HttpFetcher(delay_seconds=0).get("https://www.tn.gov.in/go/1.pdf")


def test_off_domain_pdf_link_on_listing_stops_the_run(conn, pilot_env):
    sid = registry.add_source(conn, name="Health", department="Health and Family Welfare",
                              url=LISTING, source_type="department_site", adapter="tn_go_portal")
    offline = OfflineFetcher()
    offline.add_html(LISTING, "<html><body><table><tr><th>G.O. No</th><th>Subject</th></tr>"
                              "<tr><td>1</td><td><a href='https://egazette.nic.in/go1.pdf'>G.O. 1 pdf</a></td></tr>"
                              "</table></body></html>")
    with pytest.raises(PolicyStop, match="outside the approved hosts"):
        crawler.crawl_source(conn, offline, registry.get_source(conn, sid), max_pages=1)


def test_off_domain_download_url_stops_in_strict_mode(conn, settings, monkeypatch):
    sid = registry.add_source(conn, name="Health", department="Health and Family Welfare",
                              url=LISTING, source_type="department_site", adapter="tn_go_portal")
    run_id = conn.execute("INSERT INTO crawl_runs (source_id, started_at, status) VALUES (?, 'now', 'running')",
                          (sid,)).lastrowid
    conn.execute(
        "INSERT INTO discovered_documents (source_id, url, link_text, found_on_url, discovered_at, "
        "first_crawl_run_id, last_seen_at, status) "
        "VALUES (?, 'https://egazette.nic.in/x.pdf', 'x', ?, 'now', ?, 'now', 'new')", (sid, LISTING, run_id))
    did = conn.execute("SELECT id FROM discovered_documents").fetchone()["id"]
    monkeypatch.setenv("THIRDEYE_ALLOWED_HOST_SUFFIXES", "tn.gov.in")
    monkeypatch.setenv("THIRDEYE_STOP_ON_POLICY_VIOLATION", "1")
    with pytest.raises(PolicyStop, match="download URL outside"):
        acquisition.acquire_one(conn, settings, OfflineFetcher(), did)
