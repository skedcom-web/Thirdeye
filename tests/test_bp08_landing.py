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
    assert "No orders are published yet." in html and "data-order-card" not in html and html.count("No orders yet") == 6 and "/orders?cat=" not in html
    chosen = client.get("/", params={"district": "Salem"}).text
    assert "No published order names Salem yet." in chosen


def test_all_38_districts_can_be_chosen(client):
    html = client.get("/").text
    assert re.findall(r'<option value="([^"]+)"', html) == list(TN_DISTRICTS) and len(TN_DISTRICTS) == 38


def test_a_chosen_district_shows_its_orders_under_the_public_name(client, conn):
    _publish_all(conn)
    html = client.get("/", params={"district": "madurai"}).text
    section = html[html.index('id="district"'):html.index('id="recent-actions"')]
    assert "Orders that name Madurai" in re.sub(r"<[^>]+>", "", section) and "1 published order names this district." in section
    assert section.count("data-order-card") == 1 and "/my-area?district=Madurai" in section
    assert re.search(r'<option value="Madurai"[^>]* selected>', html)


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


# --- BP08-LP01: the visual redesign changes presentation, never the data -------------------------
def test_every_subject_is_shown_with_its_real_count(client, conn):
    _publish_all(conn)
    html = client.get("/").text
    counts = {c["key"]: c["count"] for c in intelligence.citizen_category_counts(conn)}
    for key, label in intelligence.CATEGORY_LABELS.items():
        card = html[html.index(f"subj-{key}"):][:900]
        assert label.replace("&", "&amp;") in card
        assert (f"{counts[key]} order" if key in counts else "No orders yet") in card
    assert html.count("/orders?cat=") == len(counts)


def test_district_chips_carry_the_ranking_counts(client, conn):
    _publish_all(conn)
    html = client.get("/").text
    start = html.index('class="lp-chips"')
    chips = html[start:html.index("</ul>", start)]
    assert chips.count("<li>") == 38
    shown = {d: int(n) for d, n in re.findall(r">([A-Za-z]+)<b>(\d+)<", chips)}
    assert shown == {r["district"]: r["project_count"] for r in intelligence.district_ranking(conn)}


def test_the_poster_s_sample_content_is_nowhere_on_the_page(client):
    html = client.get("/").text
    for sample in ("GO1992", "GO1081", "GO743", "2,000", "500 orders", "148 published", "1,60,49,371", "02 Nov 2026"):
        assert sample not in html
    assert "not a government website" in html


def test_header_actions_follow_the_login(client, conn):
    from conftest import login_as

    html = client.get("/").text
    assert 'href="/login"' in html and 'href="/citizen/login"' in html and 'href="/register"' in html
    assert all(f'data-theme-btn="{t}"' in html for t in ("light", "dark", "glass"))
    login_as(client, conn)
    signed_in = client.get("/").text
    assert 'href="/admin"' in signed_in and 'href="/register"' not in signed_in


def test_only_the_landing_page_loads_the_new_design(client):
    assert "/static/landing.css" in client.get("/").text
    for path in ("/orders", "/my-area", "/districts", "/timeline", "/login", "/register"):
        html = client.get(path).text
        assert "/static/landing.css" not in html and 'class="lp"' not in html and "nav-ico" not in html


# --- BP08-LP02: India, Tamil Nadu, district -------------------------------------------------------
def _map(html: str, which: str) -> str:
    start = html.index(f'class="{which}"')
    return html[start:html.index("</svg>", start)]


@pytest.mark.parametrize("which", ["map-stage", "map-flat"])
def test_each_map_links_all_districts_to_the_existing_choice(client, conn, which):
    _publish_all(conn)
    links = re.findall(r'<a class="map-d([^"]*)" href="([^"]+)" data-district="([^"]+)" data-count="(\d+)"', _map(client.get("/").text, which))
    assert sorted(name for _, _, name, _ in links) == sorted(TN_DISTRICTS)
    assert all(href == f"/?district={name}#district" for _, href, name, _ in links)
    ranking = {r["district"]: r["project_count"] for r in intelligence.district_ranking(conn)}
    assert {name: int(n) for _, _, name, n in links if int(n)} == ranking
    assert all(("has-orders" in cls) == (name in ranking) for cls, _, name, _ in links)


def test_the_map_opens_on_india_and_a_chosen_district_opens_tamil_nadu(client):
    html = client.get("/").text
    assert 'data-view="india"' in html and 'aria-current="true"' not in _map(html, "map-stage")
    assert html.count('class="map-home"') == 1  # Tamil Nadu is the only state that can be chosen
    chosen = client.get("/", params={"district": "Trichy"}).text
    assert 'data-view="tn"' in chosen
    assert re.findall(r'data-district="(\w+)"[^>]*aria-current="true"', _map(chosen, "map-stage")) == ["Tiruchirappalli"]


def test_older_spellings_can_be_searched(client):
    html = client.get("/").text
    for name, also in (("Tiruchirappalli", "trichy"), ("Thoothukudi", "tuticorin"), ("Kanniyakumari", "kanyakumari")):
        assert also in re.search(rf'<option value="{name}" data-also="([^"]*)"', html).group(1).split("|")


def test_the_page_contacts_no_other_site(client):
    html = client.get("/").text
    assert not re.findall(r'(?:src|href)="(?:https?:)?//', html) 
    assert "Map boundaries: Local Government Directory, Government of India, via DataMeet. For illustration only." in html
