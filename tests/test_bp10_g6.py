"""BP10 G6: the fact review workspace, warnings, table-cell evidence and the
fuller decision history. Invented wording and numbers throughout."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from test_bp10_g3c import app, client_for, fact, ids, reviews  # noqa: F401  (fixtures)

from goengine.facts import review as fr
from goengine.facts import view


def test_the_workspace_filters_shows_progress_and_changes_nothing(app, conn, ids):
    first = fact(conn, ids[0])
    second = fact(conn, ids[0])
    fr.confirm(conn, ids[0], "go_parties", first, reviewer="person")
    client = client_for(app, conn, "reviewer")
    before = (len(reviews(conn)), conn.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"])

    def rows(query):
        page = client.get("/ops/review/facts?" + query)
        assert page.status_code == 200
        return page.text

    one = f"record={ids[0]}&category=go_parties"
    assert f"#fact-go_parties-{first}\"" in rows(one) and f"#fact-go_parties-{second}\"" in rows(one)
    unread = rows(one + "&state=unreviewed")
    assert f"#fact-go_parties-{second}\"" in unread and f"#fact-go_parties-{first}\"" not in unread
    assert "Human confirmed" in rows(one + "&state=confirmed")
    assert "No fact matches" in rows(one + "&page_no=999")
    assert "No fact matches" in rows(one + "&publication=published")
    assert "1 of " in rows("") and "Machine extracted, unreviewed" in rows("")
    for word in ("approve", "publish", "confirm"):
        assert f'action="/records/{ids[0]}/{word}' not in rows(one)
    assert 'method="post" action="/records' not in rows(one)
    assert before == (len(reviews(conn)), conn.execute("SELECT COUNT(*) AS n FROM audit_log").fetchone()["n"])


def test_the_workspace_is_for_staff_only(app, conn, ids):
    visitor = TestClient(app)
    assert visitor.get("/ops/review/facts", follow_redirects=False).status_code in (303, 401, 403)
    visitor.post("/register", data={"full_name": "A Citizen", "email": "c@example.test", "password": "password123",
                                    "confirm_password": "password123", "terms_accepted": "1"})
    assert visitor.get("/ops/review/facts", follow_redirects=False).status_code in (303, 401, 403)


def test_a_decision_returns_to_the_same_fact_and_records_what_it_replaced(app, conn, ids):
    fact_id = fact(conn, ids[0])
    client = client_for(app, conn, "reviewer")
    base = f"/records/{ids[0]}/facts/go_parties/{fact_id}"
    done = client.post(base + "/confirm", follow_redirects=False)
    assert done.headers["location"] == f"/records/{ids[0]}#fact-go_parties-{fact_id}"
    client.post(base + "/reject", data={"note": "not in the order"})
    events = [json.loads(r["detail"]) for r in conn.execute(
        "SELECT detail FROM audit_log WHERE action IN ('fact.confirmed', 'fact.rejected') ORDER BY id").fetchall()]
    sha = conn.execute("SELECT d.sha256 FROM go_records r JOIN documents d ON d.id = r.document_id WHERE r.id = ?",
                       (ids[0],)).fetchone()["sha256"]
    first, second = events
    assert first["document_sha256"] == sha and first["supersedes_review_id"] is None
    assert second["supersedes_review_id"] == first["review_id"] and second["previous_decision"] == "CONFIRMED"
    assert second["fact_page"] == 1 and second["fact_quote"]


def test_amounts_of_one_kind_that_differ_are_flagged_until_rejected(app, conn, ids):
    made = [fact(conn, ids[0], "go_amount_facts", amount_type="DEPOSIT", value_rupees=v) for v in (100, 200)]
    warned = lambda: [any("different amounts" in w for w in x["warnings"])
                      for x in view.staff(conn, ids[0])["go_amount_facts"]["rows"] if x["fact"]["id"] in made]
    assert warned() == [True, True]
    fr.reject(conn, ids[0], "go_amount_facts", made[1], reviewer="person", note="not the sanction")
    assert warned() == [False, False]


def test_a_line_of_a_continued_table_points_at_its_real_page(conn, ids):
    cell = lambda row, text: {"row": row, "col": 0, "text": text}
    joined = view.join_continued([
        {"page": 1, "index": 0, "n_rows": 2, "n_cols": 1, "cells": [cell(0, "Head"), cell(1, "first")]},
        {"page": 2, "index": 0, "n_rows": 1, "n_cols": 1, "continues_page": 1, "cells": [cell(0, "second")]}])
    found = view._source_cells(joined, {"table_page": 1, "table_index": 0, "row_index": 2})
    assert [(c["page"], c["index"], c["row"], c["text"]) for c in found] == [(2, 0, 0, "second")]
    assert view._source_cells(joined, {"table_page": 1, "table_index": 0, "row_index": 1})[0]["page"] == 1
