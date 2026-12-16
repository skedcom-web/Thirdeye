"""BP10 G3c: the seven V006 tables, parties and places, fact review (confirm,
correct, reject, add), re-extraction after review, public visibility, ownership
and the migration with its rollback. Invented wording and numbers throughout."""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path

import psycopg
import pytest
from conftest import approve_and_publish, login_as
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from goengine import audit, cli, migrations, record_publication, review
from goengine.extraction.text import PageText
from goengine.facts import READER_VERSION, store
from goengine.facts import review as fr
from goengine.facts import view
from goengine.facts.parties import find_parties
from goengine.facts.places import find_places
from goengine.operations import auth
from goengine.operations import dedup as ops_dedup
from goengine.workbench.app import create_app

TABLES = ("procurement_references", "procurement_reference_occurrences", "go_amount_facts", "go_cost_lines",
          "go_parties", "go_places", "fact_reviews")


@pytest.fixture
def app(conn, settings, parsed_documents):
    return create_app(settings)


@pytest.fixture
def ids(conn, app):
    return [int(r["id"]) for r in conn.execute("SELECT id FROM go_records ORDER BY id").fetchall()]


def client_for(app, conn, role, username=None):
    c = TestClient(app)
    login_as(c, conn, username=username or role, role=role)
    return c


def _extraction(conn, record_id):
    return conn.execute("SELECT extraction_id FROM go_records WHERE id = ?", (record_id,)).fetchone()["extraction_id"]


def fact(conn, record_id, table="go_parties", **over):
    """One software-made fact, inserted directly."""
    key = f"k{uuid.uuid4().hex[:10]}"
    base = {"record_id": record_id, "extraction_id": _extraction(conn, record_id), "page_number": 1,
            "quote": "The Project Director, Example Health Project is permitted to procure vehicles.",
            "printed_text": "Example Health Project", "match_key": key, "method": "test", "method_version": "test-1",
            "confidence": 0.7, "origin": "extracted", "created_at": "2026-12-15T00:00:00+00:00", "created_by": "system"}
    extra = {
        "go_parties": {"name": "Example Health Project", "role": "PROJECT_BODY", "role_words": "Project Director of"},
        "go_places": {"name": "Salem", "place_role": "MENTIONED", "district_printed": "Salem"},
        "go_amount_facts": {"amount_type": "SANCTION", "value_rupees": 512000, "unit_as_printed": "Rs.5,12,000/-"},
        "procurement_references": {"kind": "TENDER", "kind_group": "PROCUREMENT", "groups": "[]"},
        "go_cost_lines": {"table_page": 1, "table_index": 0, "row_index": 1, "row_kind": "ITEM", "description": "Vans",
                          "quantity": 10, "unit_price": 20000, "line_total": 200000, "cells": "{}"},
    }[table]
    row = {**base, **extra, **over}
    cur = conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})", list(row.values()))
    return int(cur.lastrowid)


def reviews(conn, record_id=None):
    return [dict(r) for r in conn.execute("SELECT * FROM fact_reviews ORDER BY id").fetchall()]


# -- the tables and their rules -----------------------------------------------

def test_all_seven_tables_exist_and_schema_is_v006(conn):
    names = {r["table_name"] for r in conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'").fetchall()}
    assert set(TABLES) <= names
    assert migrations.head() >= 6 and 6 in migrations.applied(conn.raw)


@pytest.mark.parametrize("over", [
    {"kind": "NOT_A_KIND"}, {"kind_group": "ELSEWHERE"}, {"confidence": 1.5}, {"origin": "robot"}, {"quote": "  "},
    {"page_number": 0}, {"confidence": None}, {"match_key": ""},
])
def test_a_reference_must_be_well_formed(conn, ids, over):
    with pytest.raises(Exception):
        fact(conn, ids[0], "procurement_references", **over)


@pytest.mark.parametrize("table,over", [
    ("go_amount_facts", {"amount_type": "BONUS"}), ("go_amount_facts", {"value_rupees": -1}),
    ("go_cost_lines", {"row_kind": "HEADING"}), ("go_parties", {"role": "CONTRACTOR"}), ("go_parties", {"name": ""}),
    ("go_places", {"place_role": "APPROVED_SITE"}),
])
def test_each_table_refuses_values_outside_its_lists(conn, ids, table, over):
    with pytest.raises(Exception):
        fact(conn, ids[0], table, **over)


def test_a_fact_belongs_to_its_own_records_extraction_and_a_real_page(conn, ids):
    with pytest.raises(Exception, match="own record"):
        fact(conn, ids[0], extraction_id=_extraction(conn, ids[1]))
    pages = conn.execute("SELECT page_count FROM extractions WHERE id = ?", (_extraction(conn, ids[0]),)).fetchone()[0]
    with pytest.raises(Exception, match="beyond the document"):
        fact(conn, ids[0], page_number=pages + 1)
    with pytest.raises(Exception):
        fact(conn, 999999)


def test_one_reading_is_stored_once(conn, ids):
    fact(conn, ids[0], match_key="same")
    with pytest.raises(Exception):
        fact(conn, ids[0], match_key="same")
    fact(conn, ids[0], match_key="same", method_version="test-2")  # a newer reader may add its own


def test_a_fact_is_never_updated_and_a_reviewed_one_never_deleted(conn, ids):
    plain, reviewed = fact(conn, ids[0]), fact(conn, ids[0])
    with pytest.raises(Exception, match="append-only"):
        conn.execute("UPDATE go_parties SET name = 'Changed' WHERE id = ?", (plain,))
    fr.confirm(conn, ids[0], "go_parties", reviewed, reviewer="rita")
    with pytest.raises(Exception, match="review decision"):
        conn.execute("DELETE FROM go_parties WHERE id = ?", (reviewed,))
    conn.execute("DELETE FROM go_parties WHERE id = ?", (plain,))  # no decision: it may go


def test_review_history_is_append_only(conn, ids):
    f = fact(conn, ids[0])
    fr.confirm(conn, ids[0], "go_parties", f, reviewer="rita")
    with pytest.raises(Exception, match="append-only"):
        conn.execute("UPDATE fact_reviews SET reviewer = 'x'")
    with pytest.raises(Exception, match="append-only"):
        conn.execute("DELETE FROM fact_reviews")


@pytest.mark.parametrize("sql", [
    "INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, reviewer, reviewed_at, seen_value)"
    " VALUES ({r}, 'go_parties', {f}, 'CORRECTED', 'x', 'now', '{{}}')",
    "INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, corrected, page_number, quote, reviewer, reviewed_at, seen_value)"
    " VALUES ({r}, 'go_parties', {f}, 'CORRECTED', '{{}}', 1, 'words', 'x', 'now', '{{}}')",  # no reason
    "INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, reviewer, reviewed_at, seen_value)"
    " VALUES ({r}, 'go_parties', {f}, 'REJECTED', 'x', 'now', '{{}}')",
    "INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, reviewer, reviewed_at, seen_value)"
    " VALUES ({r}, 'go_parties', {f}, 'MAYBE', 'x', 'now', '{{}}')",
    "INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, reviewer, reviewed_at, seen_value)"
    " VALUES ({r}, 'go_parties', {f}, 'CONFIRMED', '  ', 'now', '{{}}')",
    "INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, reviewer, reviewed_at, seen_value)"
    " VALUES ({r}, 'users', {f}, 'CONFIRMED', 'x', 'now', '{{}}')",
])
def test_the_database_itself_refuses_an_incomplete_decision(conn, ids, sql):
    f = fact(conn, ids[0])
    with pytest.raises(Exception):
        conn.execute(sql.format(r=ids[0], f=f))


def test_a_decision_names_a_real_fact_of_the_same_record_and_a_real_page(conn, ids):
    f = fact(conn, ids[0])
    base = ("INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, reviewer, reviewed_at, seen_value)"
            " VALUES (?, 'go_parties', ?, 'CONFIRMED', 'x', 'now', '{}')")
    with pytest.raises(Exception, match="another record"):
        conn.execute(base, (ids[1], f))
    with pytest.raises(Exception, match="there is no fact"):
        conn.execute(base, (ids[0], 987654))
    pages = conn.execute("SELECT page_count FROM extractions WHERE id = ?", (_extraction(conn, ids[0]),)).fetchone()[0]
    with pytest.raises(Exception, match="beyond the document"):
        conn.execute("INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, corrected, page_number, quote,"
                     " reviewer, reviewed_at, note, seen_value) VALUES (?, 'go_parties', ?, 'CORRECTED', '{}', ?, 'w', 'x', 'now', 'r', '{}')",
                     (ids[0], f, pages + 1))


def test_a_published_orders_facts_cannot_be_reviewed(conn, ids):
    f = fact(conn, ids[0])
    approve_and_publish(conn, ids[0])
    with pytest.raises(fr.FactReviewError, match="published"):
        fr.confirm(conn, ids[0], "go_parties", f, reviewer="rita")
    with pytest.raises(Exception, match="published"):  # and the database says so too
        conn.execute("INSERT INTO fact_reviews (record_id, fact_table, fact_id, decision, reviewer, reviewed_at, seen_value)"
                     " VALUES (?, 'go_parties', ?, 'CONFIRMED', 'x', 'now', '{}')", (ids[0], f))
    assert reviews(conn) == []
    record_publication.withdraw(conn, ids[0], actor="p", reason="check")
    fr.confirm(conn, ids[0], "go_parties", f, reviewer="rita")


# -- confirm, correct, reject, add ---------------------------------------------

def test_confirm_keeps_who_when_and_what_was_seen(conn, ids):
    f = fact(conn, ids[0])
    fr.confirm(conn, ids[0], "go_parties", f, reviewer="rita", note="read page 1")
    (r,) = reviews(conn)
    assert (r["decision"], r["reviewer"], r["note"], r["fact_id"], r["record_id"]) == ("CONFIRMED", "rita", "read page 1", f, ids[0])
    assert json.loads(r["seen_value"])["name"] == "Example Health Project" and r["reviewed_at"]
    entry = [e for e in audit.trail(conn, entity_type="go_record", entity_id=ids[0]) if e.action == "fact.confirmed"]
    assert len(entry) == 1 and entry[0].actor == "rita" and entry[0].detail["fact_id"] == f


def test_a_correction_needs_page_words_and_reason_and_never_erases_the_original(conn, ids):
    f = fact(conn, ids[0])
    before = dict(conn.execute("SELECT * FROM go_parties WHERE id = ?", (f,)).fetchone())
    for bad in ({"page": None}, {"quote": ""}, {"note": ""}, {"page": 99}, {"changes": {}}, {"changes": {"role": "BOSS"}},
                {"changes": {"quote": "x"}}):
        args = {"changes": {"role": "BUYER"}, "page": 1, "quote": "is permitted to procure", "note": "the order says buy", **bad}
        with pytest.raises(fr.FactReviewError):
            fr.correct(conn, ids[0], "go_parties", f, reviewer="rita", **args)
    assert reviews(conn) == []
    fr.correct(conn, ids[0], "go_parties", f, reviewer="rita", changes={"role": "BUYER", "name": "Example Health Project Ltd"},
               page=1, quote="is permitted to  procure", note="the order says buy")
    (r,) = reviews(conn)
    assert json.loads(r["corrected"]) == {"role": "BUYER", "name": "Example Health Project Ltd"}
    assert (r["page_number"], r["quote"]) == (1, "is permitted to procure")
    assert json.loads(r["seen_value"])["role"] == "PROJECT_BODY"  # what the software had
    assert dict(conn.execute("SELECT * FROM go_parties WHERE id = ?", (f,)).fetchone()) == before


def test_reject_needs_a_reason_and_the_latest_decision_wins_with_history_kept(conn, ids):
    f = fact(conn, ids[0])
    with pytest.raises(fr.FactReviewError, match="reason"):
        fr.reject(conn, ids[0], "go_parties", f, reviewer="rita", note=" ")
    fr.reject(conn, ids[0], "go_parties", f, reviewer="rita", note="not an organisation")
    fr.confirm(conn, ids[0], "go_parties", f, reviewer="pria", note="on second reading it is")
    (item,) = view.staff(conn, ids[0])["go_parties"]["rows"]
    assert item["state"] == "confirmed" and [h["decision"] for h in item["history"]] == ["REJECTED", "CONFIRMED"]
    assert len(reviews(conn)) == 2


def test_add_is_a_human_entry_confirmed_by_its_author(conn, ids):
    new = fr.add(conn, ids[0], "go_places", reviewer="rita", values={"name": "Erode", "place_role": "DEPLOYMENT"}, page=1,
                 quote="to be placed at Erode")
    row = conn.execute("SELECT * FROM go_places WHERE id = ?", (new,)).fetchone()
    assert (row["origin"], row["confidence"], row["created_by"], row["method"]) == ("human", None, "rita", "human_entry")
    assert row["extraction_id"] == _extraction(conn, ids[0]) and row["quote"] == "to be placed at Erode"
    (r,) = reviews(conn)
    assert r["decision"] == "CONFIRMED" and r["fact_id"] == new
    assert {e.action for e in audit.trail(conn, entity_type="go_record", entity_id=ids[0])} >= {"fact.added", "fact.confirmed"}
    for bad in ({"values": {"name": "Erode"}}, {"page": 0}, {"quote": ""}, {"values": {"name": "E", "place_role": "NOWHERE"}}):
        args = {"values": {"name": "Erode", "place_role": "DEPLOYMENT"}, "page": 1, "quote": "words", **bad}
        with pytest.raises(fr.FactReviewError):
            fr.add(conn, ids[0], "go_places", reviewer="rita", **args)


def test_a_fact_of_another_record_cannot_be_reviewed_through_this_one(conn, ids):
    other = fact(conn, ids[1])
    with pytest.raises(fr.FactReviewError, match="does not belong"):
        fr.confirm(conn, ids[0], "go_parties", other, reviewer="rita")
    with pytest.raises(fr.FactReviewError, match="unknown kind"):
        fr.confirm(conn, ids[0], "users", 1, reviewer="rita")
    assert reviews(conn) == []


def test_there_is_no_bulk_or_confirm_all_route(app):
    paths = [r.path for r in app.routes if "/facts/" in getattr(r, "path", "")]
    assert paths and not [p for p in paths if "all" in p.rsplit("/", 1)[-1] or "bulk" in p]
    assert {p.rsplit("/", 1)[-1] for p in paths} == {"confirm", "correct", "reject", "add", "unresolved"}


# -- reading, and reading again after a person has decided --------------------

def test_facts_are_read_once_and_a_second_reading_adds_nothing(conn, ids):
    first = store.read_record(conn, ids[0])
    again = store.read_record(conn, ids[0])
    assert sum(first.values()) >= 0 and sum(again.values()) == 0
    assert [e for e in audit.trail(conn, entity_type="go_record", entity_id=ids[0]) if e.action == "facts.read"]


def test_a_new_reader_version_cannot_overwrite_a_human_decision(conn, ids, monkeypatch):
    f = fact(conn, ids[0], method_version=READER_VERSION, match_key="E1/AB/2026")
    fr.correct(conn, ids[0], "go_parties", f, reviewer="rita", changes={"name": "Corrected Name"}, page=1,
               quote="the words", note="the order says so")
    before = dict(conn.execute("SELECT * FROM go_parties WHERE id = ?", (f,)).fetchone())
    monkeypatch.setattr(store, "READER_VERSION", READER_VERSION + "-next")
    monkeypatch.setattr("goengine.facts.READER_VERSION", READER_VERSION + "-next")
    store.read_record(conn, ids[0])
    assert dict(conn.execute("SELECT * FROM go_parties WHERE id = ?", (f,)).fetchone()) == before
    assert len(reviews(conn)) == 1 and view.staff(conn, ids[0])["go_parties"]["rows"][0]["state"] == "corrected"
    # the reviewed fact is flagged for a person if the new reading no longer finds it
    note = [e for e in audit.trail(conn, entity_type="go_record", entity_id=ids[0]) if e.action == "facts.read"][0]
    assert note.detail["reviewed_facts_not_matched_by_this_reading"] == [f"go_parties#{f}"]


def test_reading_writes_only_the_new_tables(conn, ids):
    watched = ("go_records", "go_fields", "go_jurisdiction", "go_financial_entries", "go_references", "record_assessments")
    before = {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()] for t in watched}
    store.read_record(conn, ids[0])
    assert {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()] for t in watched} == before


def test_the_pipeline_reads_facts_and_a_failure_never_blocks_extraction(conn, settings, fetcher, source_id, monkeypatch):
    from goengine.pipeline import run_all
    run_all(conn, settings, fetcher, only_due=False)
    assert conn.execute("SELECT COUNT(*) AS n FROM audit_log WHERE action = 'facts.read'").fetchone()["n"] >= 1

    def boom(*a, **k):
        raise RuntimeError("reader exploded")

    monkeypatch.setattr(store, "read_record", boom)
    from goengine.pipeline import parse_document
    document = conn.execute("SELECT id FROM documents ORDER BY id").fetchone()["id"]
    new = parse_document(conn, settings, document)
    assert conn.execute("SELECT status FROM go_records WHERE id = ?", (new,)).fetchone()["status"] == "pending"
    assert conn.execute("SELECT COUNT(*) AS n FROM audit_log WHERE action = 'facts.failed'").fetchone()["n"] == 1


def test_the_command_reads_facts_without_touching_records(conn, settings, ids, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_settings", lambda args: settings)
    import argparse
    assert cli.cmd_facts_read(argparse.Namespace(record=ids[0])) == 0
    assert "facts read for 1 record(s)" in capsys.readouterr().out


# -- screens, permissions and the public page ---------------------------------

def test_roles_and_the_staff_panel(app, conn, ids):
    f = fact(conn, ids[0])
    page = client_for(app, conn, auth.ROLE_REVIEWER).get(f"/records/{ids[0]}").text
    for text in ("Facts read from this order", "facts-go_parties", "Example Health Project", "Machine extracted, unreviewed",
                 f"/records/{ids[0]}/facts/go_parties/{f}/confirm", "Add a missing"):
        assert text in page
    assert "confirm all" not in page.lower()
    for role in (auth.ROLE_AUDITOR, auth.ROLE_READ_ONLY):
        viewer = client_for(app, conn, role)
        shown = viewer.get(f"/records/{ids[0]}").text
        assert "Example Health Project" in shown and f"/facts/go_parties/{f}/confirm" not in shown
        assert viewer.post(f"/records/{ids[0]}/facts/go_parties/{f}/confirm").status_code == 403
    assert reviews(conn) == []


def test_web_decisions_and_their_refusals(app, conn, ids):
    f = fact(conn, ids[0])
    c = client_for(app, conn, auth.ROLE_REVIEWER, "rita")
    base = f"/records/{ids[0]}/facts/go_parties/{f}"
    assert c.post(base + "/confirm", data={"note": "ok"}, follow_redirects=False).headers["location"] == f"/records/{ids[0]}#fact-go_parties-{f}"
    bad = c.post(base + "/correct", data={"role": "BUYER", "page": "1", "quote": "", "note": "x"}, follow_redirects=False)
    assert "error=" in bad.headers["location"]
    good = c.post(base + "/correct", data={"role": "BUYER", "page": "1", "quote": "permitted to procure", "note": "buys"},
                  follow_redirects=False)
    assert "error=" not in good.headers["location"]
    assert "error=" in c.post(base + "/reject", data={"note": ""}, follow_redirects=False).headers["location"]
    other = fact(conn, ids[1])
    assert "error=" in c.post(f"/records/{ids[0]}/facts/go_parties/{other}/confirm", follow_redirects=False).headers["location"]
    assert c.post(f"/records/{ids[0]}/facts/go_parties/999999/confirm", follow_redirects=False).headers["location"].count("error=") == 1
    added = c.post(f"/records/{ids[0]}/facts/go_places/add", data={"name": "Erode", "place_role": "DEPLOYMENT", "page": "1",
                                                                   "quote": "placed at Erode"}, follow_redirects=False)
    assert "error=" not in added.headers["location"]
    assert [r["decision"] for r in reviews(conn)] == ["CONFIRMED", "CORRECTED", "CONFIRMED"]
    page = c.get(f"/records/{ids[0]}").text
    assert "corrected" in page and "rita" in page


def test_a_published_order_shows_only_reviewed_facts_and_only_what_a_person_decided(app, conn, ids):
    confirmed = fact(conn, ids[0], "go_parties", name="Confirmed Body", printed_text="Confirmed Body", match_key="a")
    corrected = fact(conn, ids[0], "go_parties", name="Wrong Name", printed_text="Wrong Name", match_key="b")
    rejected = fact(conn, ids[0], "go_parties", name="Rejected Body", printed_text="Rejected Body", match_key="c")
    fact(conn, ids[0], "go_parties", name="Unreviewed Body", printed_text="Unreviewed Body", match_key="d")
    firm = fact(conn, ids[0], "go_parties", name="Khan Motors", printed_text="Khan Motors", match_key="e", role="NAMED_FIRM")
    amount = fact(conn, ids[0], "go_amount_facts", match_key="f")
    unreviewed_amount = fact(conn, ids[0], "go_amount_facts", value_rupees=777777, match_key="g")
    ref = fact(conn, ids[0], "procurement_references", printed_text="E1/AB/2026", match_key="E1/AB/2026")
    fr.confirm(conn, ids[0], "go_parties", confirmed, reviewer="rita")
    fr.correct(conn, ids[0], "go_parties", corrected, reviewer="rita", changes={"name": "Right Name"}, page=1,
               quote="Right Name Project", note="misread")
    fr.reject(conn, ids[0], "go_parties", rejected, reviewer="rita", note="not a party")
    fr.confirm(conn, ids[0], "go_parties", firm, reviewer="rita")
    fr.confirm(conn, ids[0], "go_amount_facts", amount, reviewer="rita")
    fr.confirm(conn, ids[0], "procurement_references", ref, reviewer="rita")
    anonymous = TestClient(app)

    assert anonymous.get(f"/orders/{ids[0]}").status_code == 404  # not published: no page, no facts
    approve_and_publish(conn, ids[0])
    page = anonymous.get(f"/orders/{ids[0]}").text
    for shown in ("Confirmed Body", "Right Name", "Khan Motors", "Named in the order", "E1/AB/2026", "512,000.00",
                  "checked against the order by a person", "do not show that a contract was awarded"):
        assert shown in page, shown
    for hidden in ("Wrong Name", "Rejected Body", "Unreviewed Body", "777,777"):
        assert hidden not in page, hidden
    assert "contractor" not in page.lower().split("details checked against")[1].split("</section>")[0]
    assert "Details checked against this order" in anonymous.get(f"/go/{conn.execute('SELECT go_url_slug FROM go_records WHERE id = ?', (ids[0],)).fetchone()[0]}").text
    # nothing of another order leaks in
    assert "Confirmed Body" not in anonymous.get("/orders").text
    assert view.public(conn, ids[1]) == {} and unreviewed_amount


def test_a_page_without_reviewed_facts_has_no_section_and_text_is_escaped(app, conn, ids):
    approve_and_publish(conn, ids[0])
    assert "Details checked against" not in TestClient(app).get(f"/orders/{ids[0]}").text
    record_publication.withdraw(conn, ids[0], actor="p", reason="x")
    fr.add(conn, ids[0], "go_parties", reviewer="rita", values={"name": "<script>alert(1)</script> Ltd", "role": "NAMED_FIRM"},
           page=1, quote="<b>bold</b> words")
    record_publication.publish(conn, ids[0], publisher="p", confirmed=True)
    page = TestClient(app).get(f"/orders/{ids[0]}").text
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;alert(1)&lt;/script&gt; Ltd" in page


def test_district_review_shows_facts_waiting(app, conn, ids):
    base = store.waiting_counts(conn, ids[:1])[ids[0]]  # what the pipeline already read for it
    fact(conn, ids[0])
    f2 = fact(conn, ids[0])
    fr.confirm(conn, ids[0], "go_parties", f2, reviewer="rita")
    assert store.waiting_counts(conn, ids[:1])[ids[0]] == base + 1
    district = conn.execute("SELECT district FROM go_jurisdiction_districts LIMIT 1").fetchone()
    if district is not None:
        page = client_for(app, conn, auth.ROLE_AUDITOR).get(f"/ops/review/districts?district={district[0]}").text
        assert "Facts waiting" in page


# -- duplicate protection -----------------------------------------------------

def test_a_record_with_a_reviewed_fact_is_never_removed_as_a_duplicate(conn, settings, ids):
    from goengine.pipeline import parse_document
    f = fact(conn, ids[0])
    document = conn.execute("SELECT document_id FROM go_records WHERE id = ?", (ids[0],)).fetchone()["document_id"]
    assert ops_dedup.protection_reasons(conn, ids[0]) == []
    fr.confirm(conn, ids[0], "go_parties", f, reviewer="rita")
    assert "A reviewer decided on one of its facts" in ops_dedup.protection_reasons(conn, ids[0])
    parse_document(conn, settings, document)
    ops_dedup.run_cleanup(conn, actor="admin")
    assert conn.execute("SELECT COUNT(*) AS n FROM go_records WHERE id = ?", (ids[0],)).fetchone()["n"] == 1
    assert conn.execute("SELECT COUNT(*) AS n FROM go_parties WHERE id = ?", (f,)).fetchone()["n"] == 1


def test_an_untouched_duplicate_takes_its_facts_with_it(conn, settings, ids):
    from goengine.pipeline import parse_document
    f = fact(conn, ids[0])
    document = conn.execute("SELECT document_id FROM go_records WHERE id = ?", (ids[0],)).fetchone()["document_id"]
    parse_document(conn, settings, document)
    ops_dedup.run_cleanup(conn, actor="admin")
    assert conn.execute("SELECT COUNT(*) AS n FROM go_parties WHERE id = ?", (f,)).fetchone()["n"] == 0


# -- parties and places: what the words establish -----------------------------

def pages(*texts):
    return [PageText(i + 1, t) for i, t in enumerate(texts)]


ORDER = """ABSTRACT
Ambulances - Procurement - Orders issued.
HEALTH AND FAMILY WELFARE DEPARTMENT
G.O.(Ms) No.1 Dated 01.01.2026
ORDER:
In the letter read above, the Project Director, Example Health Project has stated that the Example Medical Services
Corporation Ltd. (EMSC) had placed an order for two vans from M/s Khan Motors and that the vans had been allotted to the
Government Hospital at Salem.
2. The Government after careful examination have decided as follows:
i. The Managing Director, Example Medical Services Corporation Limited is permitted to procure ten vans.
ii. The vans shall be handed over to Sample Emergency Society through the Project and operated and maintained by Sample Emergency Society.
iii. One van is designated for the Government Hospital, Erode and the vans shall be registered in the name of the Joint Director of Health Services, Madurai.
(BY ORDER OF THE GOVERNOR)
A. NAME
SECRETARY TO GOVERNMENT
To
The Dr. Some Person, Collector, Coimbatore - 641 001.
Copy to:
The Chief Minister's Office, Chennai - 600 009.
"""


def test_parties_come_only_with_a_role_and_a_sentence():
    found = {(p["role"], p["name"]) for p in find_parties(pages(ORDER))}
    assert ("PROJECT_BODY", "Example Health Project") in found
    assert ("BUYER", "Example Medical Services Corporation Limited") in found
    assert ("NAMED_FIRM", "Khan Motors") in found
    assert ("OPERATOR", "Sample Emergency Society") in found
    assert ("REGISTRATION_OFFICE", "Joint Director of Health Services, Madurai") in found
    assert ("SANCTIONING_DEPARTMENT", "HEALTH AND FAMILY WELFARE DEPARTMENT") not in found  # capitals are not a heading name
    for p in find_parties(pages(ORDER)):
        assert p["quote"] and p["page"] == 1 and p["role"] in __import__("goengine.facts.parties", fromlist=["ROLES"]).ROLES


def test_no_individual_and_no_address_list_is_stored():
    names = " ".join(p["name"] for p in find_parties(pages(ORDER)))
    assert "Some Person" not in names and "Collector" not in names and "Chief Minister" not in names


def test_a_firm_is_only_named_never_called_supplier_or_contractor():
    firms = [p for p in find_parties(pages(ORDER)) if p["role"] == "NAMED_FIRM"]
    assert [f["role_words"] for f in firms] == ["M/s"]
    for p in find_parties(pages(ORDER)):
        assert not {"SUPPLIER", "CONTRACTOR", "AWARDEE"} & {p["role"]}


def test_a_proposed_place_is_not_an_approved_one_and_an_office_is_not_a_deployment():
    places = {(p["place_role"], p["district_printed"]): p for p in find_places(pages(ORDER))}
    assert ("MENTIONED", "Salem") in places and ("DEPLOYMENT", "Salem") not in places  # named in what the Project Director stated
    assert ("DEPLOYMENT", "Erode") in places
    assert ("REGISTRATION", "Madurai") in places and ("DEPLOYMENT", "Madurai") not in places
    assert not [k for k in places if k[1] in ("Coimbatore",)]  # the address block is not evidence
    assert all(p["quote"] and p["page"] == 1 for p in places.values())


def test_a_list_in_an_annexure_is_only_a_candidate_for_a_person_to_decide():
    annexure = "ANNEXURE-I\nList of the 3 centres\n1. Government Hospital, Namakkal\n2. Government Hospital, Karur\n"
    annexed = [p for p in find_places(pages(ORDER, annexure)) if p["district_printed"] in ("Namakkal", "Karur")]
    assert annexed and all(p["page"] == 2 for p in annexed)
    assert all("reviewer's decision" in p["role_words"] for p in annexed if p["place_role"] == "DEPLOYMENT")


def test_places_never_change_the_orders_districts(conn, ids):
    before = [tuple(r) for r in conn.execute("SELECT * FROM go_jurisdiction_districts ORDER BY id").fetchall()]
    fr.add(conn, ids[0], "go_places", reviewer="rita", values={"name": "Theni", "place_role": "DEPLOYMENT"}, page=1, quote="at Theni")
    assert [tuple(r) for r in conn.execute("SELECT * FROM go_jurisdiction_districts ORDER BY id").fetchall()] == before


# -- migration and rollback ---------------------------------------------------

def _admin():
    url = os.environ.get("THIRDEYE_TEST_ADMIN_DATABASE_URL")
    if not url:
        pytest.skip("needs the disposable PostgreSQL")
    return url


def _snapshot(raw, names):
    out = {}
    for t in names:
        cols = [r[0] for r in raw.execute("SELECT column_name FROM information_schema.columns WHERE table_name = %s "
                                          "ORDER BY ordinal_position", (t,)).fetchall()]
        rows = raw.execute(f'SELECT * FROM "{t}"').fetchall()
        out[t] = (cols, sorted(str(r) for r in rows))
    return out


def test_v006_applies_over_v005_data_and_rolls_back_cleanly():
    admin, name = _admin(), f"te_mig_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    try:
        with psycopg.connect(make_conninfo(admin, dbname=name), autocommit=True) as raw:
            for m in migrations.discover():
                if m.version <= 5:
                    raw.execute(m.sql)
            raw.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version BIGINT PRIMARY KEY, name TEXT NOT NULL,"
                        " checksum TEXT NOT NULL, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())")
            for m in migrations.discover():
                if m.version <= 5:
                    raw.execute("INSERT INTO schema_migrations (version, name, checksum) VALUES (%s, %s, %s)",
                                (m.version, m.name, m.checksum))
            v5_tables = [r[0] for r in raw.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'"
                " ORDER BY 1").fetchall()]
            assert not set(TABLES) & set(v5_tables)
            before = _snapshot(raw, v5_tables)
            v6 = next(m for m in migrations.discover() if m.version == 6)
            raw.execute(v6.sql)
            now = {r[0] for r in raw.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
            assert set(TABLES) <= now and "review_overrides" in now
            assert _snapshot(raw, v5_tables) == before  # additive: every V005 table, column and row identical
            # the rollback printed in the migration's own header
            header = v6.sql.split("-- Rollback", 1)[1].split("-- fact_reviews and review_overrides have no delete", 1)[0]
            statements = "\n".join(l[3:] for l in header.splitlines() if l.startswith("--   "))
            for statement in [s.strip() for s in statements.split(";") if s.strip()]:
                if statement.startswith("DELETE FROM schema_migrations"):
                    continue
                raw.execute(statement)
            after = {r[0] for r in raw.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")}
            assert not (set(TABLES) | {"review_overrides"}) & after and _snapshot(raw, v5_tables) == before
            functions = {r[0] for r in raw.execute("SELECT proname FROM pg_proc WHERE proname LIKE 'te_fact%' OR proname IN ('te_review_check', 'te_override_check')")}
            assert functions == set()
    finally:
        with psycopg.connect(admin, autocommit=True) as c:
            c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def test_the_migration_is_recorded_with_its_checksum(conn):
    v6 = next(m for m in migrations.discover() if m.version == 6)
    assert migrations.applied(conn.raw)[6][1] == v6.checksum
    migrations.assert_at_head(conn.raw)
