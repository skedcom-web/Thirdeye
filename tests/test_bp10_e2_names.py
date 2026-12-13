"""BP10 E2: rejections are not failures, and each kind of problem has one name."""

from __future__ import annotations

import pytest
from conftest import login_as
from fastapi.testclient import TestClient

from goengine import audit, review
from goengine.operations import failures
from goengine.workbench.app import create_app

PAGES = ["/ops/review", "/ops/review?queue=ocr", "/ops/review?queue=metadata", "/ops/review?queue=failure",
         "/ops/review?queue=ocr_issues", "/ops/metadata-workbench", "/ops/quality", "/ops/review/dashboard", "/ops",
         "/ops/failures", "/ops/registers?kind=queue"]
OLD = ["Failed Documents", "Missing Metadata", "Metadata Review", "OCR Review", "OCR Issues", "Publication Blockers"]
NEW = ["Benchmark Mismatches", "Missing Fields", "Low-confidence Fields", "Scanned Documents", "Poor OCR"]


@pytest.fixture
def client(conn, settings, parsed_documents):
    c = TestClient(create_app(settings))
    login_as(c, conn)
    return c


@pytest.fixture
def rejected(conn, client):
    record_id = int(conn.execute("SELECT MIN(id) AS id FROM go_records").fetchone()["id"])
    review.reject(conn, record_id, reviewer="admin", reason="this is the reason shown")
    return record_id


def test_old_names_are_gone_and_new_ones_shown(client):
    seen = ""
    for url in PAGES:
        response = client.get(url)
        assert response.status_code == 200, url
        for old in OLD:
            assert old not in response.text, (url, old)
        seen += response.text
    for new in NEW:
        assert new in seen, new


def test_a_rejected_record_is_not_a_failure_but_stays_findable(client, conn, rejected):
    assert failures.pipeline_failures(conn) == []
    assert "this is the reason shown" not in client.get("/ops/failures").text
    listed = client.get("/ops/registers?kind=rejected").text
    assert "this is the reason shown" in listed and f'href="/records/{rejected}"' in listed


def test_the_old_publication_stage_address_explains_itself(client, rejected):
    page = client.get("/ops/failures?stage=Publication")
    assert page.status_code == 200 and 'id="publication-stage-note"' in page.text
    assert 'href="/ops/registers?kind=rejected"' in page.text and "this is the reason shown" not in page.text
    assert 'id="publication-stage-note"' not in client.get("/ops/failures?stage=OCR").text
    assert client.get("/ops/failures?stage=Nonsense").status_code == 400


def test_real_pipeline_and_critical_failures_are_still_listed(client, conn):
    source = conn.execute("SELECT MIN(document_id) AS d, MIN(id) AS r FROM go_records").fetchone()
    audit.record(conn, action="parse.failed", entity_type="document", entity_id=source["d"],
                 detail={"error": "the parser stopped here"})
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name IN ('go_number', 'go_date', 'subject')",
                 (source["r"],))
    page = client.get("/ops/failures").text
    assert "the parser stopped here" in page and f'href="/records/{source["r"]}"' in page
    assert {r["stage"] for r in failures.pipeline_failures(conn)} == {failures.STAGE_PARSING}


def test_every_old_address_for_the_renamed_lists_still_works(client):
    for url in ("/ops/review?queue=failure", "/ops/review?queue=ocr", "/ops/review?queue=ocr_issues",
                "/ops/review?queue=metadata", "/ops/metadata-workbench", "/ops/failures?stage=Publication"):
        assert client.get(url).status_code == 200, url
