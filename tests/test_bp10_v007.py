"""BP10 G6, V007: the UNRESOLVED decision. Invented wording and numbers."""

from __future__ import annotations

import json
import os
import uuid

import psycopg
import pytest
from conftest import approve_and_publish
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo
from test_bp10_g3c import _snapshot, app, client_for, fact, ids, reviews  # noqa: F401  (fixtures)

from goengine import assessment, migrations, overrides, record_publication
from goengine.facts import review as fr
from goengine.facts import store, view
from goengine.operations import auth
from goengine.operations import dedup as ops_dedup


def _state(conn, record_id, fact_id):
    return next(x for x in view.staff(conn, record_id)["go_parties"]["rows"] if x["fact"]["id"] == fact_id)["state"]


def test_v007_is_applied_and_recorded(conn):
    # V008 (automated governance) follows V007; V007 stays applied and recorded
    assert migrations.head() >= 7 and 7 in migrations.applied(conn.raw)
    migrations.assert_at_head(conn.raw)


@pytest.mark.parametrize("note, corrected", [(None, None), ("   ", None), ("why", '{"name": "x"}')])
def test_the_database_refuses_an_unresolved_row_without_a_reason_or_with_a_value(conn, ids, note, corrected):
    fact_id = fact(conn, ids[0])
    with pytest.raises(Exception):
        conn.execute("INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, corrected, reviewer,"
                     " reviewed_at, note, seen_value) VALUES (?, 'go_parties', ?, 'UNRESOLVED', ?, 'p', 'now', ?, '{}')",
                     (ids[0], fact_id, corrected, note))


def test_unresolved_keeps_value_reviewer_reason_and_document(conn, ids):
    fact_id = fact(conn, ids[0])
    before = dict(conn.execute("SELECT * FROM go_parties WHERE id = ?", (fact_id,)).fetchone())
    with pytest.raises(fr.FactReviewError):
        fr.unresolved(conn, ids[0], "go_parties", fact_id, reviewer="person", note="  ")
    assert reviews(conn) == []
    fr.unresolved(conn, ids[0], "go_parties", fact_id, reviewer="person", note="the scan is unclear")
    [row] = reviews(conn)
    assert (row["decision"], row["reviewer"], row["note"], row["corrected"]) == (
        "UNRESOLVED", "person", "the scan is unclear", None)
    assert row["reviewed_at"] and json.loads(row["seen_value"])["name"] == before["name"]
    assert dict(conn.execute("SELECT * FROM go_parties WHERE id = ?", (fact_id,)).fetchone()) == before
    event = conn.execute("SELECT * FROM audit_log WHERE action = 'fact.unresolved'").fetchone()
    detail = json.loads(event["detail"])
    assert event["actor"] == "person" and event["after_value"] == "UNRESOLVED"
    assert detail["document_sha256"] and detail["fact_quote"] == before["quote"] and detail["fact_page"] == 1


def test_only_a_new_decision_replaces_it_and_history_stays(conn, ids):
    fact_id = fact(conn, ids[0])
    args = (conn, ids[0], "go_parties", fact_id)
    fr.unresolved(*args, reviewer="a", note="unclear")
    fr.confirm(*args, reviewer="b")
    assert _state(conn, ids[0], fact_id) == "confirmed"
    fr.unresolved(*args, reviewer="a", note="doubt again")
    fr.reject(*args, reviewer="b", note="not there")
    fr.unresolved(*args, reviewer="a", note="and again")
    fr.correct(*args, reviewer="b", changes={"role": "BUYER"}, page=1, quote="permitted to procure", note="buys")
    assert [r["decision"] for r in reviews(conn)] == ["UNRESOLVED", "CONFIRMED", "UNRESOLVED", "REJECTED",
                                                      "UNRESOLVED", "CORRECTED"]
    for sql in ("UPDATE fact_reviews SET note = 'x'", "DELETE FROM fact_reviews"):
        with pytest.raises(Exception):
            conn.execute(sql)


def test_it_stays_outstanding_in_every_count(app, conn, ids):
    record = ids[0]
    first, second = fact(conn, record), fact(conn, record)
    total = view.summary(view.staff(conn, record))
    waiting = store.waiting_counts(conn, [record])[record]
    fr.unresolved(conn, record, "go_parties", first, reviewer="p", note="unclear")
    now = view.summary(view.staff(conn, record))
    assert now["unresolved"] == 1 and now["unreviewed"] == total["unreviewed"] - 1
    assert (now["reviewed"], now["outstanding"]) == (total["reviewed"], total["outstanding"])
    assert store.waiting_counts(conn, [record])[record] == waiting
    assert view.staff(conn, record)["go_parties"]["unresolved"] == 1
    fr.confirm(conn, record, "go_parties", first, reviewer="p")
    assert store.waiting_counts(conn, [record])[record] == waiting - 1
    fr.unresolved(conn, record, "go_parties", first, reviewer="p", note="doubt")
    assert store.waiting_counts(conn, [record])[record] == waiting

    client = client_for(app, conn, auth.ROLE_REVIEWER)
    base = f"/ops/review/facts?record={record}&category=go_parties&state="
    shown = client.get(base + "unresolved").text
    assert f'#fact-go_parties-{first}"' in shown and f'#fact-go_parties-{second}"' not in shown
    assert f'#fact-go_parties-{first}"' not in client.get(base + "unreviewed").text
    assert f'#fact-go_parties-{first}"' not in client.get(base + "confirmed").text
    assert "1 unresolved." in client.get("/ops/review/facts").text
    page = client.get(f"/records/{record}").text
    assert "Unresolved, needs judgement" in page and "1 unresolved" in page
    assert 'class="pill warn" style="white-space:normal;">Unresolved' in page


def test_the_web_action_needs_a_reason_and_the_review_permission(app, conn, ids):
    fact_id = fact(conn, ids[0])
    url = f"/records/{ids[0]}/facts/go_parties/{fact_id}/unresolved"
    for role in (auth.ROLE_AUDITOR, auth.ROLE_READ_ONLY):
        assert client_for(app, conn, role).post(url, data={"note": "x"}).status_code == 403
    assert TestClient(app).post(url, data={"note": "x"}, follow_redirects=False).status_code in (303, 401, 403)
    reviewer = client_for(app, conn, auth.ROLE_REVIEWER, "rita")
    assert "error=" in reviewer.post(url, data={"note": ""}, follow_redirects=False).headers["location"]
    assert reviews(conn) == []
    done = reviewer.post(url, data={"note": "unclear"}, follow_redirects=False)
    assert done.headers["location"] == f"/records/{ids[0]}#fact-go_parties-{fact_id}"
    page = reviewer.get(f"/records/{ids[0]}").text
    for text in ("unclear", "rita", f"{fact_id}/confirm", f"{fact_id}/correct", f"{fact_id}/reject"):
        assert text in page
    admin = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN, "ada")
    assert "error=" not in admin.post(url, data={"note": "still"}, follow_redirects=False).headers["location"]


def test_it_changes_no_readiness_override_or_record_and_is_never_public(app, conn, ids):
    record = ids[0]
    fact_id = fact(conn, record, name="Hidden Example Body")
    fr.confirm(conn, record, "go_parties", fact_id, reviewer="p")

    def governed():
        ready = assessment.readiness(conn, record)
        return (ready["level"], sorted(b["code"] for b in ready["blockers"]), overrides.history(conn, record),
                overrides.fingerprint(conn, record), record_publication.eligibility(conn, record)["eligible"],
                dict(conn.execute("SELECT * FROM go_records WHERE id = ?", (record,)).fetchone()))

    before = governed()
    fr.unresolved(conn, record, "go_parties", fact_id, reviewer="p", note="withheld")
    assert governed() == before
    approve_and_publish(conn, record)
    assert "parties" not in view.public(conn, record)
    page = TestClient(app).get(f"/orders/{record}")
    assert page.status_code == 200 and "Hidden Example Body" not in page.text
    with pytest.raises(fr.FactReviewError):
        fr.unresolved(conn, record, "go_parties", fact_id, reviewer="p", note="late")


def test_rereading_and_duplicate_removal_leave_it_alone(conn, ids):
    fact_id = fact(conn, ids[0])
    fr.unresolved(conn, ids[0], "go_parties", fact_id, reviewer="p", note="unclear")
    store.read_record(conn, ids[0])
    assert _state(conn, ids[0], fact_id) == "unresolved"
    assert "A reviewer decided on one of its facts" in ops_dedup.protection_reasons(conn, ids[0])
    with pytest.raises(Exception):
        conn.execute("DELETE FROM go_parties WHERE id = ?", (fact_id,))


def test_migration_from_v006_keeps_data_and_rolls_back_only_while_unused():
    admin = os.environ["THIRDEYE_TEST_ADMIN_DATABASE_URL"]
    name = f"te_v007_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    try:
        with psycopg.connect(make_conninfo(admin, dbname=name), autocommit=True) as raw:
            raw.execute("CREATE TABLE schema_migrations (version BIGINT PRIMARY KEY, name TEXT NOT NULL,"
                        " checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            for m in migrations.discover():
                if m.version <= 6:
                    raw.execute(m.sql)
                    raw.execute("INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                                (m.version, m.name, m.checksum))
            tables = [r[0] for r in raw.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                " AND table_type = 'BASE TABLE' AND table_name <> 'schema_migrations' ORDER BY 1").fetchall()]

            def schema():
                return raw.execute("SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
                                   " WHERE connamespace = 'public'::regnamespace ORDER BY 1, 2").fetchall()

            def apply_v007():
                # V007 on its own (V008 follows it and is tested by itself)
                m = next(m for m in migrations.discover() if m.version == 7)
                with raw.transaction():
                    raw.execute(m.sql)
                    raw.execute("INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                                (m.version, m.name, m.checksum))
                return [7]

            data, before = _snapshot(raw, tables), schema()
            assert apply_v007() == [7]
            assert _snapshot(raw, tables) == data and raw.execute("SELECT count(*) FROM fact_reviews").fetchone()[0] == 0
            header = next(m for m in migrations.discover() if m.version == 7).sql.split("-- Rollback", 1)[1]
            rollback = "\n".join(l[3:] for l in header.splitlines() if l.startswith("--   "))
            with raw.transaction():
                raw.execute(rollback)
            assert schema() == before and _snapshot(raw, tables) == data
            assert apply_v007() == [7]
            # one unresolved row (guards for its parents are off only to seed it)
            raw.execute("ALTER TABLE fact_reviews DISABLE TRIGGER fact_reviews_check")
            raw.execute("SET session_replication_role = replica")
            raw.execute("INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, reviewer, reviewed_at,"
                        " note, seen_value) VALUES (1, 'go_parties', 1, 'UNRESOLVED', 'p', 'now', 'unclear', '{}')")
            raw.execute("SET session_replication_role = origin")
            after = schema()
            with pytest.raises(psycopg.errors.CheckViolation):
                with raw.transaction():
                    raw.execute(rollback)
            assert schema() == after and 7 in migrations.applied(raw)
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_the_reason_box_wraps_and_still_posts_the_same_required_field(app, conn, ids):
    fact_id = fact(conn, ids[0])
    client = client_for(app, conn, auth.ROLE_REVIEWER, "rita")
    page = client.get(f"/records/{ids[0]}").text
    form = page.split(f'{fact_id}/unresolved" class="unresolved-form">', 1)[1].split("</form>", 1)[0]
    assert '<textarea name="note" rows="2"' in form and "required" in form and "Mark unresolved" in form
    long_reason = "the figure is printed twice and the two do not agree " * 4
    client.post(f"/records/{ids[0]}/facts/go_parties/{fact_id}/unresolved", data={"note": long_reason})
    assert reviews(conn)[0]["note"] == long_reason.strip()
    css = client.get("/static/theme.css").text
    assert ".unresolved-form textarea" in css and "flex-direction: column" in css
