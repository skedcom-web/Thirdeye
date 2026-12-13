"""BP08 package 1: compression, caching, security headers and the public shell."""

from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from goengine.workbench.app import create_app
from goengine.workbench.delivery import STATIC_DIR, asset

PUBLIC = ["/", "/orders", "/my-area", "/districts", "/timeline", "/taluks", "/villages"]
FORMS = ["/register", "/citizen/login"]


@pytest.fixture
def client(conn, settings):
    return TestClient(create_app(settings))


@pytest.mark.parametrize("path", PUBLIC + FORMS)
def test_public_pages_use_no_outside_resource_and_no_inline_script(client, path):
    response = client.get(path)
    html = response.text
    assert "script-src 'self';" in response.headers["content-security-policy"]
    assert not re.search(r"<script(?![^>]*\bsrc=)", html) and not re.search(r"\son[a-z]+=\"", html)
    assert not re.search(r"<(?:link|script|img|iframe)[^>]+(?:href|src)=\"(?:https?:)?//", html)
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
    assert "geolocation=(self)" in response.headers["permissions-policy"]


@pytest.mark.parametrize("path", PUBLIC)
def test_public_pages_share_one_header_with_landmarks(client, path):
    html = client.get(path).text
    assert html.count('<main id="main"') == 1 and html.count("</main>") == 1
    assert html.index('class="skip-link" href="#main"') < html.index("<header") < html.index('<main id="main"') < html.index("<footer")
    assert html.count('class="site-header"') == 1 and "/taluks" not in html[html.index("<header"):html.index("</header>")]


def test_staff_pages_keep_working_inline_scripts(client, conn):
    from conftest import login_as

    login_as(client, conn)
    policy = client.get("/ops/dashboard").headers["content-security-policy"]
    assert "script-src 'self' 'unsafe-inline'" in policy


def test_static_files_are_cached_by_content_and_set_no_cookie(client):
    for name in ("theme.css", "theme.js", "theme-init.js"):
        response = client.get(asset(name))
        assert response.headers["cache-control"] == "public, max-age=31536000, immutable"
        assert "set-cookie" not in response.headers
        assert response.content.replace(b"\r\n", b"\n") == (STATIC_DIR / name).read_bytes().replace(b"\r\n", b"\n")
        assert asset(name) in client.get("/").text
    assert "immutable" not in client.get("/static/theme.css").headers["cache-control"]
    assert "immutable" not in client.get("/static/missing.css?v=1").headers["cache-control"]


def test_text_is_compressed_and_pdfs_are_not(client, conn, parsed_documents):
    from conftest import approve_and_publish

    record_id = conn.execute("SELECT MIN(id) AS id FROM go_records").fetchone()["id"]
    approve_and_publish(conn, record_id)
    assert client.get("/").headers["content-encoding"] == "gzip"
    assert client.get(asset("theme.css")).headers["content-encoding"] == "gzip"
    pdf = client.get(f"/orders/{record_id}/pdf")
    assert pdf.status_code == 200 and "content-encoding" not in pdf.headers and pdf.content.startswith(b"%PDF")


def test_counters_are_real_without_javascript(client, conn, parsed_documents):
    from conftest import approve_and_publish

    for row in conn.execute("SELECT id FROM go_records").fetchall():
        approve_and_publish(conn, row["id"])
    assert re.search(r'data-count-to="3">3</div>\s*<div class="metric-l">[^<]*Total Published GOs', client.get("/").text)


def test_every_sign_in_password_box_gets_a_show_button(client, conn):
    """theme.js adds the button to each password box in an .auth-field-icon."""
    from goengine.operations import auth

    script = (STATIC_DIR / "theme.js").read_text(encoding="utf-8")
    assert "wirePasswordToggle();" in script and """'.auth-field-icon input[type="password"]'""" in script
    assert client.get("/setup").text.count('type="password"') == 2
    auth.create_user(conn, username="a", password="testpass123", role=auth.ROLE_PLATFORM_ADMIN)
    for path, count in (("/login", 1), ("/citizen/login", 3), ("/register", 3)):
        html = client.get(path).text
        assert html.count('type="password"') == count
        assert len(re.findall(r'class="auth-field-icon">\s*<svg(?:(?!</svg>).)*</svg>\s*<input[^>]*type="password"', html, re.S)) == count
        assert asset("theme.js") in html
