"""BP10 B-E2 together: one order from extraction to publication and back,
through the web pages, with two real roles."""

from __future__ import annotations

import re

from conftest import login_as
from fastapi.testclient import TestClient

from goengine import audit, public, registers
from goengine.operations import auth, republish
from goengine.operations import dedup as ops_dedup
from goengine.operations import review as ops_review
from goengine.pipeline import parse_document
from goengine.workbench.app import create_app


def _listed(html):
    return [int(x) for x in re.findall(r'id="review-record-(\d+)-btn"', html)]


def _register(client, kind):
    return {int(x) for x in re.findall(r'<a href="/records/(\d+)">', client.get(
        f"/ops/registers?kind={kind}&page_size=100").text)}


def _counts_agree(conn, client):
    """Every filter and tab says as many as it lists, and as the database holds."""
    counts = ops_review.queue_counts(conn)
    for queue, count in counts.items():
        if queue in ("critical_extraction_failure",):
            continue
        assert len(_listed(client.get(f"/ops/review?queue={queue}&page_size=250").text)) == count, queue
    for kind, count in registers.counts(conn).items():
        assert len(_register(client, kind)) == count, kind
    by_status = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM go_records GROUP BY status").fetchall()}
    assert registers.counts(conn)["all"] == sum(by_status.values())
    for kind in ("pending", "approved", "rejected"):
        assert registers.counts(conn)[kind] == by_status.get(kind, 0)


def test_the_whole_lifecycle(conn, settings, parsed_documents):
    app = create_app(settings)
    reviewer, publisher = TestClient(app), TestClient(app)
    login_as(reviewer, conn, username="rita", role=auth.ROLE_REVIEWER)
    login_as(publisher, conn, username="pria", role=auth.ROLE_PLATFORM_ADMIN)
    record_id, other = [int(r["id"]) for r in conn.execute(
        "SELECT id FROM go_records ORDER BY id LIMIT 2").fetchall()]
    url = f"/records/{record_id}"

    # Extraction has produced pending records; this one gets a blocker.
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'subject'", (record_id,))
    assert record_id in _listed(reviewer.get("/ops/review?queue=needs_correction").text)
    assert 'id="approval-blocked"' in reviewer.get(url).text
    _counts_agree(conn, reviewer)

    # Correction changes the level at once; approval needs the warnings acknowledged.
    reviewer.post(f"{url}/correct", data={"field_name": "subject", "new_value": "Supply of hospital beds",
                                          "source_page": "1"})
    assert record_id in _listed(reviewer.get("/ops/review?queue=needs_judgement").text)
    reviewer.post(f"{url}/approve", data={"acknowledge": "1", "reason": "read the document"})
    assert record_id in _register(reviewer, "queue") and public.get(conn, record_id) is None
    _counts_agree(conn, reviewer)

    # Publication is a publisher's separate step.
    assert reviewer.post(f"{url}/publish", data={"confirm": "1"}).status_code == 403
    publisher.post(f"{url}/publish", data={"confirm": "1"})
    assert public.get(conn, record_id) is not None and record_id in _register(reviewer, "published")
    address = conn.execute("SELECT go_url_slug FROM go_records WHERE id = ?", (record_id,)).fetchone()["go_url_slug"]

    # Published: no direct change; a revision needs a second person who can publish.
    for path, form in (("correct", {"field_name": "subject", "new_value": "x"}), ("reject", {"reason": "x"}),
                       ("approve", {"acknowledge": "1", "reason": "x"}), ("reopen", {"reason": "x"})):
        response = publisher.post(f"{url}/{path}", data=form, follow_redirects=False)
        assert "error=" in response.headers["location"], path
    reviewer.post(f"{url}/revisions", data={"field_name": "subject", "new_value": "Supply of 40 hospital beds",
                                            "reason": "count was missing"})
    revision = republish.revision_history(conn, record_id)[0]["id"]
    second = TestClient(app)
    login_as(second, conn, username="ravi", role=auth.ROLE_REVIEWER)
    assert second.post(f"{url}/revisions/{revision}/approve").status_code == 403
    assert "error=" in reviewer.post(f"{url}/revisions/{revision}/approve",  # her own request
                                     follow_redirects=False).headers["location"]
    publisher.post(f"{url}/revisions/{revision}/approve", data={"acknowledge": "1", "reason": "checked the count"})
    assert public.get(conn, record_id).subject == "Supply of 40 hospital beds"

    # Withdraw, re-open, correct, approve and publish again at the same address.
    publisher.post(f"{url}/withdraw", data={"reason": "amount to be checked"})
    assert public.get(conn, record_id) is None
    publisher.post(f"{url}/reopen", data={"reason": "amount to be checked"})
    reviewer.post(f"{url}/correct", data={"field_name": "subject", "new_value": "Supply of 45 hospital beds",
                                          "source_page": "1"})
    reviewer.post(f"{url}/approve", data={"acknowledge": "1", "reason": "checked the amount"})
    publisher.post(f"{url}/publish", data={"confirm": "1"})
    assert public.get_by_slug(conn, address).subject == "Supply of 45 hospital beds"

    # Rejection and its re-opening.
    reviewer.post(f"/records/{other}/reject", data={"reason": "not for publication"})
    assert other in _register(reviewer, "rejected") and other not in _listed(reviewer.get("/ops/review").text)
    assert "not for publication" not in reviewer.get("/ops/failures").text
    publisher.post(f"/records/{other}/reopen", data={"reason": "rejected in error"})
    assert other in _listed(reviewer.get("/ops/review").text)
    _counts_agree(conn, reviewer)

    # Every step is on the record, in order, with who did it.
    steps = [(e.action, e.actor) for e in reversed(audit.trail(conn, entity_type="go_record", entity_id=record_id,
                                                               limit=500))
             if e.action.startswith("record.") and e.action != "record.assessed"]
    assert steps == [
        ("record.approved", "rita"), ("record.published", "pria"), ("record.republished", "pria"),
        ("record.withdrawn", "pria"), ("record.reopened", "pria"), ("record.approved", "rita"),
        ("record.published", "pria")]

    # A later re-extraction and clean-up never takes any of the worked-on records.
    for worked in (record_id, other):
        document = conn.execute("SELECT document_id FROM go_records WHERE id = ?", (worked,)).fetchone()["document_id"]
        parse_document(conn, settings, document)
    ops_dedup.run_cleanup(conn, actor="pria")
    for worked in (record_id, other):
        assert conn.execute("SELECT COUNT(*) AS n FROM go_records WHERE id = ?", (worked,)).fetchone()["n"] == 1
