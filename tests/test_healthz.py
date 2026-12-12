"""Container readiness probe: unauthenticated, ok/error only, and it checks
real readiness (database reachable AND at the expected schema version)."""

from __future__ import annotations

import dataclasses

import psycopg
import pytest
from fastapi.testclient import TestClient

from goengine import db
from goengine.workbench.app import create_app

UNREACHABLE = "host=127.0.0.1 port=1 dbname=none user=none connect_timeout=1"


def test_healthz_ok_without_login(settings):
    client = TestClient(create_app(settings))
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_healthz_reports_error_without_detail_when_database_unreachable(settings):
    client = TestClient(create_app(settings))
    client.app.state.settings = dataclasses.replace(settings, database_url=UNREACHABLE)
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"status": "error"}


def test_healthz_reports_error_when_schema_not_at_head(settings, _pg_database):
    client = TestClient(create_app(settings))
    with psycopg.connect(_pg_database, autocommit=True) as raw:
        raw.execute("UPDATE schema_migrations SET checksum = 'drifted' WHERE version = 1")
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"status": "error"}


def test_app_refuses_to_start_on_an_unmigrated_database(settings, _pg_database):
    with psycopg.connect(_pg_database, autocommit=True) as raw:
        raw.execute("DROP TABLE schema_migrations")
    with pytest.raises(db.SchemaNotReady):
        create_app(settings)
