"""BP09: "Use my location". The boundary file covers exactly the 38 districts
in the right places, the page asks for nothing on arrival, the scripts have
no way to send or keep a position, and no citizen page records a district."""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import approve_and_publish
from fastapi.testclient import TestClient

from goengine.extraction.patterns import TN_DISTRICTS
from goengine.operations import engagement
from goengine.workbench.app import create_app
from goengine.workbench.delivery import STATIC_DIR, asset

TOOLS = Path(__file__).resolve().parents[1] / "tools" / "maps"
needs_tools = pytest.mark.skipif(not TOOLS.exists(), reason="tools/ is not in this image, by design")
APPROVED = "26953e847281ac8e27ea29bd9c49b521726ddc8ab8ba8e3081009517e86397be"
MATCH = json.loads((STATIC_DIR / "tn-districts-match.json").read_text(encoding="utf-8"))
TOWNS = json.loads((Path(__file__).parent / "js" / "towns.json").read_text(encoding="utf-8"))


@pytest.fixture
def client(conn, settings, parsed_documents):
    return TestClient(create_app(settings))


def _rings(district):
    for flat in district["rings"]:
        x = y = 0
        ring = []
        for i in range(0, len(flat), 2):
            x, y = x + flat[i], y + flat[i + 1]
            ring.append((x / MATCH["scale"], y / MATCH["scale"]))
        yield ring


def _inside(district, x, y):
    odd = False
    for ring in _rings(district):
        for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                odd = not odd
    return odd


def test_the_boundary_file_is_the_approved_source_and_names_38_districts():
    assert MATCH["version"] == 1 and MATCH["source_sha256"] == APPROVED
    assert MATCH["credit"] == "Local Government Directory, Government of India, via DataMeet. For illustration only."
    assert tuple(d["name"] for d in MATCH["districts"]) == TN_DISTRICTS


def test_every_town_is_inside_its_own_district_and_no_other():
    """A second point-in-polygon, independent of the browser's."""
    assert tuple(sorted(TOWNS)) == TN_DISTRICTS
    for name, (lon, lat) in TOWNS.items():
        assert [d["name"] for d in MATCH["districts"] if _inside(d, lon, lat)] == [name]


@needs_tools
def test_the_builder_refuses_any_other_source(tmp_path):
    (tmp_path / "other").write_text("{}\n")
    done = subprocess.run([sys.executable, str(TOOLS / "build_match_file.py"), str(tmp_path / "other"), "--out", str(tmp_path / "out")],
                          capture_output=True, text=True)
    assert done.returncode != 0 and "not the approved district file" in done.stderr and not (tmp_path / "out").exists()


@needs_tools
def test_the_builder_keeps_neighbours_joined():
    spec = importlib.util.spec_from_file_location("build_match_file", TOOLS / "build_match_file.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    left = [(78.0, 11.0), (78.1, 11.0), (78.1, 11.03), (78.102, 11.05), (78.1, 11.1), (78.0, 11.1)]
    right = [(78.1, 11.0), (78.2, 11.0), (78.2, 11.1), (78.1, 11.1), (78.102, 11.05), (78.1, 11.03)]
    built = {d["name"]: d for d in tool.build({"A": [left], "B": [right]})}
    points = {n: {(round(x, 5), round(y, 5)) for ring in _rings(d) for x, y in ring} for n, d in built.items()}
    assert len(points["A"] & points["B"]) >= 3  # both ends and the bend of the shared side


def test_arrival_asks_for_nothing(client):
    html = client.get("/").text
    # The file's address is only an attribute; no script or preload fetches it.
    assert f'data-boundaries="{asset("tn-districts-match.json")}"' in html
    assert not re.search(r"<(?:script|link)[^>]+tn-districts-match", html)
    assert len(re.findall(r"<button[^>]*data-locate hidden", html)) == 2  # shown only by the script
    assert re.search(r"data-locate-panel[^>]* hidden>", html)
    assert asset("location-match.js") in html and asset("location.js") in html


def test_the_boundary_file_is_served_compressed_and_cached(client):
    response = client.get(asset("tn-districts-match.json"), headers={"Accept-Encoding": "gzip"})
    assert response.status_code == 200 and response.headers["content-encoding"] == "gzip"
    assert "immutable" in response.headers["cache-control"] and len(response.json()["districts"]) == 38


def test_the_location_scripts_cannot_send_keep_or_log_a_position():
    matching = (STATIC_DIR / "location-match.js").read_text(encoding="utf-8")
    panel = (STATIC_DIR / "location.js").read_text(encoding="utf-8")
    for script in (matching, panel):
        for word in ("Storage", "sendBeacon", "XMLHttpRequest", "WebSocket", "console.", "cookie", "watchPosition", "history.", "location.href", "location.search", "Image("):
            assert word not in script, word
    assert "fetch(" not in matching and "document" not in matching
    # One request for a position, and one for the boundary file, whose address
    # comes from the page and never from anything measured.
    assert panel.count("getCurrentPosition(") == 1 and panel.count("fetch(") == 1 and 'fetch(url, { credentials: "same-origin" })' in panel
    assert panel.count("position.coords.") == 3
    assert "enableHighAccuracy: false, timeout: ASK_MS, maximumAge: 0" in panel


def test_no_citizen_page_records_a_district_and_views_are_still_counted(client, conn):
    ids = [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]
    for record_id in ids:
        approve_and_publish(conn, record_id)
    paths = ["/", "/?district=Madurai", "/my-area?district=Madurai", "/orders?district=Madurai", "/orders?district=Madurai&cat=roads",
             "/timeline?district=Madurai", "/districts", f"/orders/{ids[0]}", f"/orders/{ids[0]}?ref=timeline"]
    for path in paths:
        assert client.get(path).status_code == 200
    rows = conn.execute("SELECT event_type, district FROM engagement_events").fetchall()
    kinds = [r["event_type"] for r in rows]
    assert all(r["district"] is None for r in rows)
    assert kinds.count("orders_view") == 3 and kinds.count("my_area_view") == 1 and kinds.count("districts_view") == 1
    assert kinds.count("go_detail_view") == 2 and kinds.count("category_click") == 1 and kinds.count("timeline_click") == 1
    assert engagement.district_popularity(conn) == []


def test_log_event_takes_no_district(conn):
    with pytest.raises(TypeError):
        engagement.log_event(conn, visitor_id="v", event_type="orders_view", path="/orders", district="Salem")
