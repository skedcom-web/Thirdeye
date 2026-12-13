"""BP08 package 2: the landing page shows published orders only, says so
plainly when there are none, and its numbers match the lists behind them."""

from __future__ import annotations

import re

import pytest
from conftest import approve_and_publish
from fastapi.testclient import TestClient

from goengine import intelligence, public
from goengine.extraction.patterns import TN_DISTRICTS
from goengine.workbench.app import create_app


@pytest.fixture
def client(conn, settings, parsed_documents):
    return TestClient(create_app(settings))


def _publish_all(conn):
    ids = [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]
    for record_id in ids:
        approve_and_publish(conn, record_id)
    return ids


def test_empty_state_is_plain_and_shows_no_card(client):
    html = client.get("/").text
    assert "No orders are published yet." in html and "data-order-card" not in html and "Browse by subject" not in html
    chosen = client.get("/", params={"district": "Salem"}).text
    assert "No published order names Salem yet." in chosen


def test_all_38_districts_can_be_chosen(client):
    html = client.get("/").text
    assert re.findall(r'<option value="([^"]+)"', html) == list(TN_DISTRICTS) and len(TN_DISTRICTS) == 38


def test_a_chosen_district_shows_its_orders_under_the_public_name(client, conn):
    _publish_all(conn)
    html = client.get("/", params={"district": "madurai"}).text
    section = html[html.index('id="district"'):html.index('id="recent-actions"')]
    assert "Orders that name Madurai" in section and "1 published order names this district." in section
    assert section.count("data-order-card") == 1 and "/my-area?district=Madurai" in section
    assert '<option value="Madurai" selected>' in html


@pytest.mark.parametrize("value", ["Atlantis", "<script>alert(1)</script>", "NOT_APPLICABLE", ""])
def test_anything_else_is_ignored(client, value):
    response = client.get("/", params={"district": value})
    assert response.status_code == 200 and 'id="district"' not in response.text and "alert(1)" not in response.text


def test_pending_orders_never_appear(client, conn):
    ids = _publish_all(conn)[:1]
    conn.execute("UPDATE go_records SET publication_status = 'unpublished' WHERE id <> ?", (ids[0],))
    html = client.get("/").text
    assert re.findall(r'data-order-card href="/orders/(\d+)"', html) == [str(ids[0])]


def test_category_numbers_match_the_list_they_open(client, conn):
    _publish_all(conn)
    categories = intelligence.citizen_category_counts(conn)
    assert categories
    html = client.get("/").text
    for c in categories:
        assert f'href="/orders?cat={c["key"]}"' in html
        listed = client.get("/orders", params={"cat": c["key"]}).text
        assert int(re.search(r"(\d+) verified Government Order", listed).group(1)) == c["count"]
        assert public.search(conn, category=c["key"])[1] == c["count"]
    assert "3 verified Government Orders" in client.get("/orders", params={"cat": "unknown"}).text


def test_wording_makes_no_promise_the_app_cannot_keep(client):
    html = client.get("/").text.lower()
    for claim in ("what happened", "been delivered", "receive updates", "coming soon", "near you"):
        assert claim not in html
