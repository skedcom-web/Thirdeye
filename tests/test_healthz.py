"""Container readiness probe: unauthenticated, ok/error only."""

from __future__ import annotations

import shutil

from fastapi.testclient import TestClient

from goengine.workbench.app import create_app


def test_healthz_ok_without_login(settings):
    client = TestClient(create_app(settings))
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_healthz_reports_error_without_detail_when_data_dir_unusable(settings):
    client = TestClient(create_app(settings))
    shutil.rmtree(settings.data_dir)
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"status": "error"}
