"""BP07: logins never forward off-site, and wrong passwords are limited."""

from __future__ import annotations

import json

import pytest
from conftest import login_as
from fastapi.testclient import TestClient

from goengine.operations import auth, citizen
from goengine.workbench import security
from goengine.workbench.app import create_app
from goengine.workbench.security import LoginLimiter, safe_next

OFF_SITE = [
    "https://example.invalid", "HTTPS://example.invalid/x", "//example.invalid", "///example.invalid", "/\\example.invalid",
    "\\\\example.invalid", "/%2fexample.invalid", "%2f%2fexample.invalid", "/%252fexample.invalid", "/%5cexample.invalid",
    "javascript:alert(1)", "/\t/example.invalid", "/\r\nLocation: https://example.invalid", "/%0d%0aX: y", " //example.invalid",
    "example.invalid", "http:/example.invalid",
]
PASSWORD = "testpass123"


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def client(conn, settings):
    auth.create_user(conn, username="admin", password=PASSWORD, role=auth.ROLE_PLATFORM_ADMIN)
    auth.create_user(conn, username="reviewer", password=PASSWORD, role=auth.ROLE_REVIEWER)
    auth.create_user(conn, username="auditor", password=PASSWORD, role=auth.ROLE_AUDITOR)
    citizen.register(conn, full_name="C", email="c@example.com", mobile=None, password=PASSWORD, terms_accepted=True)
    app = create_app(settings)
    app.state.login_limiter = LoginLimiter(clock=Clock())
    return TestClient(app, follow_redirects=False)


def _staff(client, username="admin", password=PASSWORD, **extra):
    return client.post("/login", data={"username": username, "password": password, **extra})


def _citizen(client, email="c@example.com", password=PASSWORD, **extra):
    return client.post("/citizen/login", data={"email": email, "password": password, **extra})


@pytest.mark.parametrize("target", OFF_SITE)
def test_no_login_form_leaves_the_site(client, target):
    assert safe_next(target) is None
    assert _staff(client, next=target).headers["location"] == "/ops/dashboard"
    assert _citizen(client, next=target).headers["location"] == "/dashboard"
    client.cookies.clear()
    registered = client.post("/register", data={"full_name": "N", "email": "n@example.com", "password": PASSWORD,
                                                "confirm_password": PASSWORD, "terms_accepted": "1", "next": target})
    assert registered.headers["location"] == "/dashboard"
    client.cookies.clear()
    for path in ("/login", "/citizen/login", "/register"):
        assert "example.invalid" not in client.get(path, params={"next": target}).text


@pytest.mark.parametrize("target", ["/workbench", "/orders?district=Salem&q=hospital%20bed&page=2", "/orders/11/download/pdf", "/go/HFW-MS-GO41-2022"])
def test_paths_on_this_site_still_work(client, target):
    assert _staff(client, next=target).headers["location"] == target
    assert _citizen(client, next=target).headers["location"] == target


def test_the_next_path_survives_the_login_register_tabs(client):
    page = client.get("/citizen/login", params={"next": "/orders?district=Salem&q=x"}).text
    assert "/register?next=/orders%3Fdistrict%3DSalem%26q%3Dx" in page


@pytest.mark.parametrize("username,home", [("admin", "/ops/dashboard"), ("reviewer", "/ops/review"), ("auditor", "/audit")])
def test_roles_land_where_they_did(client, username, home):
    assert _staff(client, username=username).headers["location"] == home
    client.cookies.clear()
    assert _staff(client, username=username, next="/").headers["location"] == home


def test_a_citizen_sent_to_a_staff_page_still_meets_the_staff_login(client):
    assert _citizen(client, next="/audit").headers["location"] == "/audit"
    assert client.get("/audit").headers["location"].startswith("/login")


@pytest.mark.parametrize("attempt,account,other,realm", [(_staff, "admin", "reviewer", "staff"), (_citizen, "c@example.com", "d@example.com", "citizen")])
def test_the_sixth_attempt_waits_even_with_the_right_password(client, conn, attempt, account, other, realm):
    before = conn.execute("SELECT COUNT(*) AS n FROM audit_log WHERE action = 'login.wait_started'").fetchone()["n"]
    assert [attempt(client, account, "wrong").status_code for _ in range(5)] == [401] * 5
    refused = attempt(client, account, PASSWORD)
    assert refused.status_code == 429 and int(refused.headers["retry-after"]) == security.WAIT_SECONDS
    assert "Please try again in 15 minutes" in refused.text
    for _ in range(3):
        attempt(client, account, "wrong")
    entries = conn.execute("SELECT * FROM audit_log WHERE action = 'login.wait_started'").fetchall()
    assert len(entries) == before + 1
    assert json.loads(entries[-1]["detail"]) == {"login": realm, "limit": "account and address", "known_account": True}
    # Another account, and the other kind of login, are unaffected.
    assert attempt(client, other, "wrong").status_code == 401
    assert (_citizen if attempt is _staff else _staff)(client).status_code == 303
    client.app.state.login_limiter._clock.now += security.WAIT_SECONDS + 1
    assert attempt(client, account, PASSWORD).status_code == 303


@pytest.mark.parametrize("attempt", [_staff, _citizen])
def test_unknown_accounts_look_the_same_and_are_never_recorded(client, conn, attempt):
    known = "admin" if attempt is _staff else "c@example.com"
    unknown = "my-secret-typed-here" if attempt is _staff else "my-secret-typed-here@example.com"

    def run(name):
        out = [attempt(client, name, "wrong") for _ in range(6)]
        return [(r.status_code, r.headers.get("retry-after"), r.text) for r in out]

    assert run(known) == run(unknown)
    log = " ".join(str(dict(r)) for r in conn.execute("SELECT * FROM audit_log").fetchall())
    assert "my-secret-typed-here" not in log and "wrong" not in log


def test_refused_attempts_skip_the_password_check(client, monkeypatch):
    for _ in range(5):
        _staff(client, password="wrong")
        _citizen(client, password="wrong")

    def boom(*_args, **_kwargs):
        raise AssertionError("password was checked")

    monkeypatch.setattr(auth, "verify_password", boom)
    assert _staff(client).status_code == 429 and _citizen(client).status_code == 429


def test_success_clears_the_count_and_failures_expire():
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    for _ in range(4):
        assert limiter.attempt("staff", "a", "1") == 0
    assert limiter.attempt("staff", "a", "1") == 0
    limiter.succeeded("staff", "a", "1")
    for _ in range(4):
        assert limiter.attempt("staff", "a", "1") == 0
    clock.now += security.WINDOW_SECONDS
    for _ in range(5):
        assert limiter.attempt("staff", "a", "1") == 0
    clock.now += 60
    assert limiter.attempt("staff", "a", "1") == security.WAIT_SECONDS - 60
    assert limiter.attempt("staff", "a", "2") == 0


def test_the_wider_limits():
    limiter = LoginLimiter(clock=Clock())
    assert [limiter.attempt("staff", "a", f"10.0.0.{i}") for i in range(30)] == [0] * 30
    assert limiter.failed("staff", "a", "10.0.0.29") == ["account"] and limiter.failed("staff", "a", "10.0.0.29") == []
    assert limiter.attempt("staff", "A ", "10.9.9.9") > 0
    assert [limiter.attempt("staff", f"user{i}", "10.1.1.1") for i in range(50)] == [0] * 50
    assert limiter.attempt("staff", "someone", "10.1.1.1") > 0
    assert limiter.attempt("citizen", "someone", "10.1.1.1") == 0


def test_memory_is_bounded():
    limiter = LoginLimiter(clock=Clock(), max_keys=100)
    for i in range(2000):
        limiter.attempt("staff", f"invented{i}", f"10.0.{i // 250}.{i % 250}")
    assert len(limiter._entries) <= 100


def test_sessions_survive_a_wait(client):
    assert _staff(client).status_code == 303
    for _ in range(6):
        _staff(client, password="wrong")
    assert client.get("/audit").status_code == 200
