"""Automated, exception-based governance (V008): automatic fact acceptance,
the record gate and automatic approval, and the central publication queue with
batch publication. Invented wording and numbers throughout; the GO1232 and
GO336 regressions on real data are run separately against a copy of the
database (see the report)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from test_bp10_g3c import app, client_for, fact, ids  # noqa: F401  (fixtures)

from goengine import assessment, audit, automation, publication_queue, record_publication, review
from goengine.facts import review as fr
from goengine.facts import validation
from goengine.facts import view
from goengine.operations import auth

ON = {"accept_validated_facts": True, "auto_approve": True}


def policy(conn, **settings):
    return automation.set_policy(conn, {**ON, **settings}, actor="admin", reason="test policy", authorised=True)


def acceptances(conn, record_id=None):
    sql = "SELECT * FROM fact_acceptances" + (" WHERE record_id = ?" if record_id else "") + " ORDER BY id"
    return [dict(r) for r in conn.execute(sql, (record_id,) if record_id else ()).fetchall()]


def state_of(conn, record_id, table, fact_id):
    return next(x for x in view.staff(conn, record_id)[table]["rows"] if x["fact"]["id"] == fact_id)


def status(conn, record_id):
    r = conn.execute("SELECT status, publication_status, reviewed_by FROM go_records WHERE id = ?", (record_id,)).fetchone()
    return dict(r)


def clear_facts(conn, record_id):
    """The sample orders' own facts, removed so a test controls exactly which
    facts a record has (none of them has a decision yet)."""
    for table in ("procurement_reference_occurrences",):
        conn.execute(f"DELETE FROM {table} WHERE reference_id IN (SELECT id FROM procurement_references WHERE record_id = ?)",
                     (record_id,))
    for table in ("procurement_references", "go_amount_facts", "go_cost_lines", "go_parties", "go_places"):
        conn.execute(f"DELETE FROM {table} WHERE record_id = ?", (record_id,))


@pytest.fixture
def levels(conn, ids):
    """The samples give one record with a warning and two clean ones; the last
    is made blocked (no subject)."""
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'subject'", (ids[2],))
    out = {"judgement": ids[0], "ready": ids[1], "blocked": ids[2]}
    for level, record_id in out.items():
        assert assessment.readiness(conn, record_id)["level"] == level
    return out


# -- 0. the policy itself --------------------------------------------------------

def test_without_a_policy_nothing_is_automated(conn, settings, levels):
    party = fact(conn, levels["ready"])
    result = automation.process_record(conn, levels["ready"], settings=settings)
    assert result["skipped"] == "no automation policy"
    assert acceptances(conn) == [] and status(conn, levels["ready"])["status"] == "pending"
    assert state_of(conn, levels["ready"], "go_parties", party)["state"] == "unreviewed"
    assert automation.run(conn, settings=settings)["policy"] is None


def test_the_policy_is_versioned_append_only_and_only_an_administrator_changes_it(conn):
    with pytest.raises(automation.PolicyError, match="platform administrator"):
        automation.set_policy(conn, ON, actor="sam", reason="x", authorised=False)
    with pytest.raises(automation.PolicyError, match="reason"):
        automation.set_policy(conn, ON, actor="admin", reason=" ", authorised=True)
    with pytest.raises(automation.PolicyError, match="person"):
        automation.set_policy(conn, ON, actor="system:automation:x", reason="x", authorised=True)
    with pytest.raises(automation.PolicyError, match="needs automatic fact acceptance"):
        automation.set_policy(conn, {"auto_approve": True}, actor="admin", reason="x", authorised=True)
    with pytest.raises(automation.PolicyError, match="only these warnings"):
        automation.set_policy(conn, {"informational_warnings": ["JURISDICTION_UNRESOLVED"]}, actor="admin", reason="x",
                              authorised=True)
    with pytest.raises(automation.PolicyError, match="unknown"):
        automation.set_policy(conn, {"publish_automatically": True}, actor="admin", reason="x", authorised=True)
    first = policy(conn)
    second = policy(conn, accept_unstated_jurisdiction=True)
    assert (first["version"], second["version"]) == (1, 2) and automation.current_policy(conn)["version"] == 2
    with pytest.raises(Exception):
        conn.execute("UPDATE automation_policies SET settings = '{}'")
    with pytest.raises(Exception):
        conn.execute("DELETE FROM automation_policies")
    changes = [e for e in audit.trail(conn, entity_type="automation_policy") if e.action == automation.ACTION_POLICY]
    assert len(changes) == 2 and all(e.actor == "admin" for e in changes)


# -- 1. automatic acceptance with full provenance ----------------------------------

def test_a_validated_fact_is_accepted_by_the_system_actor_with_its_provenance(conn, settings, levels):
    record_id = levels["ready"]
    party = fact(conn, record_id)
    p = policy(conn, auto_approve=False)
    out = automation.accept_facts(conn, record_id, p)
    assert out["accepted"] >= 1
    a = next(x for x in acceptances(conn, record_id) if x["fact_table"] == "go_parties" and x["fact_id"] == party)
    doc = conn.execute("SELECT d.id, d.sha256, r.extraction_id FROM go_records r JOIN documents d ON d.id = r.document_id "
                       "WHERE r.id = ?", (record_id,)).fetchone()
    assert a["actor"] == "system:automation:default-v1" and a["policy_id"] == p["id"]
    assert (a["document_id"], a["document_sha256"], a["extraction_id"]) == (doc["id"], doc["sha256"], doc["extraction_id"])
    assert a["reader_version"] == "test-1" and a["page_number"] == 1 and "permitted to procure" in a["evidence"]
    assert a["criterion"] == "P1" and "Project Director of" in a["validation"] and a["accepted_at"]
    event = conn.execute("SELECT * FROM audit_log WHERE id = ?", (a["audit_id"],)).fetchone()
    detail = json.loads(event["detail"])
    assert event["action"] == "fact.auto_accepted" and detail["policy"] == "default-v1"
    assert "not a human confirmation" in detail["note"]
    # shown as accepted automatically, never as a person's confirmation
    x = state_of(conn, record_id, "go_parties", party)
    assert x["state"] == "accepted" and "not a human confirmation" in x["state_words"] and x["decision"] is None
    assert validation.validate(conn, record_id, view.staff(conn, record_id))["go_parties"][party]["status"] == "accepted"
    # once only
    automation.accept_facts(conn, record_id, p)
    assert sum(1 for x in acceptances(conn, record_id) if x["fact_id"] == party and x["fact_table"] == "go_parties") == 1


def test_acceptances_are_append_only_and_the_database_checks_them(conn, settings, levels):
    record_id = levels["ready"]
    party = fact(conn, record_id)
    p = policy(conn, auto_approve=False)
    automation.accept_facts(conn, record_id, p)
    a = next(x for x in acceptances(conn, record_id) if x["fact_id"] == party)
    with pytest.raises(Exception):
        conn.execute("UPDATE fact_acceptances SET criterion = 'X' WHERE id = ?", (a["id"],))
    with pytest.raises(Exception):
        conn.execute("DELETE FROM fact_acceptances WHERE id = ?", (a["id"],))
    with pytest.raises(Exception):
        conn.execute("DELETE FROM go_parties WHERE id = ?", (party,))  # an accepted fact is kept
    other = fact(conn, levels["judgement"])
    for wrong in ({"record_id": record_id}, {"document_sha256": "0" * 64}, {"actor": "rita"}):
        row = {"record_id": levels["judgement"], "fact_table": "go_parties", "fact_id": other,
               "extraction_id": conn.execute("SELECT extraction_id FROM go_records WHERE id = ?",
                                             (levels["judgement"],)).fetchone()["extraction_id"],
               "reader_version": "t", "document_id": a["document_id"], "document_sha256": a["document_sha256"],
               "page_number": 1, "evidence": "e", "criterion": "P1", "validation": "v", "policy_id": p["id"],
               "actor": "system:automation:default-v1", "accepted_at": "now", "audit_id": a["audit_id"], **wrong}
        with pytest.raises(Exception):
            conn.execute(f"INSERT INTO fact_acceptances ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})",
                         list(row.values()))


# -- 2. exceptions are routed, never accepted -------------------------------------

def test_uncertain_or_contradictory_facts_go_to_the_exception_queue(conn, settings, levels):
    record_id = levels["ready"]
    firm = fact(conn, record_id, role="NAMED_FIRM", name="Acme Motors Pvt Ltd", role_words="supplied by")
    unclear = fact(conn, record_id, "go_amount_facts", amount_type="UNCLASSIFIED")
    one = fact(conn, record_id, "go_amount_facts", value_rupees=500000, unit_as_printed="Rs.5,00,000/-")
    two = fact(conn, record_id, "go_amount_facts", value_rupees=700000, unit_as_printed="Rs.7,00,000/-")
    p = policy(conn)
    automation.accept_facts(conn, record_id, p)
    accepted = {(x["fact_table"], x["fact_id"]) for x in acceptances(conn, record_id)}
    for key in (("go_parties", firm), ("go_amount_facts", unclear), ("go_amount_facts", one), ("go_amount_facts", two)):
        assert key not in accepted
    g = automation.gate(conn, record_id, p, settings=settings)
    reasons = " ".join(e["message"] for e in g["exceptions"] if e["code"] == "FACT_EXCEPTION")
    assert "firm" in reasons and "do not say what this amount is" in reasons and "different sanctioned amounts" in reasons
    assert not g["auto_approvable"]
    assert automation.auto_approve(conn, record_id, p, settings=settings)["approved"] is False
    assert status(conn, record_id)["status"] == "pending"


def test_an_accepted_fact_whose_evidence_no_longer_validates_is_an_exception_again(conn, settings, levels):
    record_id = levels["ready"]
    clear_facts(conn, record_id)
    sanction = fact(conn, record_id, "go_amount_facts", amount_type="ESTIMATE", value_rupees=500000)
    p = policy(conn, auto_approve=False)
    automation.accept_facts(conn, record_id, p)
    assert state_of(conn, record_id, "go_amount_facts", sanction)["state"] == "accepted"
    # a second, different estimate is not a contradiction, but a second sanction makes
    # sanctions disagree: a sanction added now is an exception and nothing hides it
    fact(conn, record_id, "go_amount_facts", value_rupees=1, unit_as_printed="Rs.1/-")
    fact(conn, record_id, "go_amount_facts", value_rupees=2, unit_as_printed="Rs.2/-")
    g = automation.gate(conn, record_id, p, settings=settings)
    assert any(e["code"] == "FACT_EXCEPTION" for e in g["exceptions"])


# -- 3. a person's decisions are preserved -------------------------------------------

def test_a_persons_decision_wins_and_is_never_overwritten(conn, settings, levels):
    record_id = levels["ready"]
    confirmed = fact(conn, record_id)
    corrected = fact(conn, record_id)
    later = fact(conn, record_id)
    fr.confirm(conn, record_id, "go_parties", confirmed, reviewer="rita")
    fr.correct(conn, record_id, "go_parties", corrected, reviewer="rita", changes={"name": "Example Health Society"},
               page=1, quote="The Project Director, Example Health Project", note="name as printed")
    p = policy(conn, auto_approve=False)
    automation.accept_facts(conn, record_id, p)
    accepted = {x["fact_id"] for x in acceptances(conn, record_id) if x["fact_table"] == "go_parties"}
    assert confirmed not in accepted and corrected not in accepted and later in accepted
    assert state_of(conn, record_id, "go_parties", corrected)["effective"]["value"]["name"] == "Example Health Society"
    # a person rejects a fact the system accepted: the person wins
    fr.reject(conn, record_id, "go_parties", later, reviewer="rita", note="not a party to this order")
    assert state_of(conn, record_id, "go_parties", later)["state"] == "rejected"
    # the record carries a person's work, so it is never re-read over it
    from goengine.operations import reread
    with pytest.raises(reread.RereadRefused, match="person's work"):
        reread.check_allowed(conn, record_id)


def test_automatic_acceptance_alone_does_not_stop_a_re_read(conn, settings, levels, monkeypatch):
    from goengine.operations import reread

    record_id = levels["ready"]
    fact(conn, record_id)
    automation.accept_facts(conn, record_id, policy(conn, auto_approve=False))
    monkeypatch.setattr("goengine.facts.READER_VERSION", "facts-next")
    reread.check_allowed(conn, record_id)  # no person's work: allowed


# -- 4. the record gate and automatic approval ----------------------------------------

def _accept_all(conn, record_id, p):
    automation.accept_facts(conn, record_id, p)
    g = automation.gate(conn, record_id, p, check_file=False)
    assert not [e for e in g["exceptions"] if e["code"] in ("FACT_EXCEPTION", "FACTS_NOT_ACCEPTED")], g["exceptions"]


def test_a_clean_record_is_approved_automatically_and_recorded_as_such(conn, settings, levels):
    record_id = levels["ready"]
    clear_facts(conn, record_id)
    fact(conn, record_id)
    p = policy(conn)
    result = automation.process_record(conn, record_id, settings=settings)
    assert result["approved"] is True, result
    s = status(conn, record_id)
    assert s["status"] == "approved" and s["publication_status"] == "unpublished"  # never published
    assert s["reviewed_by"] == "system:automation:default-v1" and automation.is_automatic_approval(s["reviewed_by"])
    event = [e for e in audit.trail(conn, entity_type="go_record", entity_id=record_id) if e.action == "record.approved"][0]
    assert event.actor == "system:automation:default-v1" and event.detail["automatic"] is True
    assert event.detail["policy"] == "default-v1" and event.detail["policy_id"] == p["id"]
    assert "fields" in event.detail
    assert not any(e.action == "record.published" for e in audit.trail(conn, entity_type="go_record", entity_id=record_id))


def test_records_with_blockers_warnings_or_unaccepted_facts_need_a_person(conn, settings, levels):
    p = policy(conn)
    for level in ("judgement", "blocked"):
        result = automation.process_record(conn, levels[level], settings=settings, policy=p)
        assert result["approved"] is False and status(conn, levels[level])["status"] == "pending"
    g = automation.gate(conn, levels["blocked"], p, settings=settings)
    assert any(b["code"] == "MISSING_CRITICAL_FIELD" for b in g["blockers"])
    g = automation.gate(conn, levels["judgement"], p, settings=settings)
    assert g["exceptions"] and not g["blockers"]
    # acceptance off: validated facts are not accepted, so nothing is approved
    off = automation.set_policy(conn, {"accept_validated_facts": False}, actor="admin", reason="off", authorised=True)
    clear_facts(conn, levels["ready"])
    fact(conn, levels["ready"])
    g = automation.gate(conn, levels["ready"], off, settings=settings)
    assert any(e["code"] == "FACTS_NOT_ACCEPTED" for e in g["exceptions"]) and not g["auto_approvable"]


def test_an_unstated_jurisdiction_stays_unknown_and_only_the_policy_lets_it_proceed(conn, settings, levels):
    record_id = levels["ready"]
    clear_facts(conn, record_id)
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'district'", (record_id,))
    jid = conn.execute("SELECT id FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    if jid:
        conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id = ?", (jid["id"],))
        conn.execute("UPDATE go_jurisdiction SET jurisdiction_type = 'UNKNOWN', method = 'NO_JURISDICTION_EVIDENCE', "
                     "evidence_page = NULL, evidence_text = NULL WHERE id = ?", (jid["id"],))
    else:
        conn.execute("INSERT INTO go_jurisdiction (record_id, jurisdiction_type, method, origin) "
                     "VALUES (?, 'UNKNOWN', 'NO_JURISDICTION_EVIDENCE', 'extracted')", (record_id,))
    assert [w["code"] for w in assessment.readiness(conn, record_id)["warnings"]] == ["JURISDICTION_UNRESOLVED"]
    strict = policy(conn)
    g = automation.gate(conn, record_id, strict, settings=settings)
    assert [e["code"] for e in g["exceptions"]] == ["JURISDICTION_UNRESOLVED"] and not g["auto_approvable"]
    lenient = policy(conn, accept_unstated_jurisdiction=True)
    result = automation.process_record(conn, record_id, settings=settings, policy=lenient)
    assert result["approved"] is True
    assert [i["code"] for i in result["information"]] == ["JURISDICTION_UNRESOLVED"]
    j = conn.execute("SELECT jurisdiction_type FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    assert j["jurisdiction_type"] == "UNKNOWN"  # recorded as it is; nothing inferred
    assert not conn.execute("SELECT 1 FROM go_fields WHERE record_id = ? AND field_name = 'district' "
                            "AND superseded_by IS NULL", (record_id,)).fetchone()
    event = [e for e in audit.trail(conn, entity_type="go_record", entity_id=record_id) if e.action == "record.approved"][0]
    assert event.detail["information"] == ["JURISDICTION_UNRESOLVED"]


def test_a_jurisdiction_with_contrary_evidence_is_never_information(conn, settings, levels):
    record_id = levels["ready"]
    jid = conn.execute("SELECT id FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    if jid is None:
        pytest.skip("sample has no jurisdiction row")
    conn.execute("UPDATE go_jurisdiction SET jurisdiction_type = 'UNKNOWN', method = 'CONFLICTING_MENTIONS' WHERE id = ?",
                 (jid["id"],))
    g = automation.gate(conn, record_id, policy(conn, accept_unstated_jurisdiction=True), settings=settings)
    assert any(e["code"] == "JURISDICTION_UNRESOLVED" for e in g["exceptions"])


def test_a_human_exception_or_a_broken_document_is_never_approved_automatically(conn, settings, levels):
    from goengine import overrides

    p = policy(conn)
    record_id = levels["blocked"]
    overrides.override_blockers(conn, record_id, actor="admin", can_publish=True, reason="subject is on the cover page",
                                selected=["MISSING_CRITICAL_FIELD|subject"], confirmed=True)
    g = automation.gate(conn, record_id, p, settings=settings)
    assert any(e["code"] == "HUMAN_EXCEPTION" for e in g["exceptions"]) and not g["auto_approvable"]
    # a stored document whose bytes no longer match its SHA-256
    ready = levels["ready"]
    clear_facts(conn, ready)
    doc = conn.execute("SELECT document_id FROM go_records WHERE id = ?", (ready,)).fetchone()["document_id"]
    from goengine import repository
    monkey = repository.verify_document
    try:
        repository.verify_document = lambda settings, conn, document_id: (False, "hash mismatch")
        g = automation.gate(conn, ready, p, settings=settings)
    finally:
        repository.verify_document = monkey
    assert any(e["code"] == "DOCUMENT_INTEGRITY" for e in g["exceptions"]) and doc


def test_the_run_is_paged_resumable_and_one_failure_does_not_stop_the_others(conn, settings, levels, monkeypatch):
    policy(conn)
    real = automation.process_record

    def flaky(c, rid, **kw):
        if rid == levels["judgement"]:
            raise RuntimeError("injected")
        return real(c, rid, **kw)

    monkeypatch.setattr(automation, "process_record", flaky)
    first = automation.run(conn, settings=settings, limit=1)
    assert first["next_after"] == levels["judgement"] and first["failed"]
    rest = automation.run(conn, settings=settings, limit=50, after_id=first["next_after"])
    assert rest["next_after"] is None and rest["processed"] >= 1
    assert any(e.action == "automation.failed" for e in audit.trail(conn, entity_type="go_record",
                                                                    entity_id=levels["judgement"]))


# -- 5-9. the publication queue and batches -------------------------------------------

@pytest.fixture
def approved(conn, ids):
    """Two approved, eligible records and one approved record later blocked
    (its subject removed after approval)."""
    for record_id in ids[:3]:
        review.approve(conn, record_id, reviewer="rita", acknowledged=True, reason="checked")
    conn.execute("DELETE FROM go_fields WHERE record_id = ? AND field_name = 'subject'", (ids[2],))
    assert not record_publication.eligibility(conn, ids[2])["eligible"]
    for record_id in ids[:3]:
        assessment.assess_and_store(conn, record_id)
    return {"eligible": [ids[0], ids[1]], "blocked": ids[2]}


def test_the_queue_lists_eligible_and_blocked_apart_with_reasons(conn, approved):
    q = publication_queue.queue(conn, {})
    eligible = {r["id"] for r in q["rows"] if r["eligible"]}
    blocked = {r["id"]: r for r in q["rows"] if not r["eligible"]}
    assert eligible == set(approved["eligible"]) and set(blocked) == {approved["blocked"]}
    assert any(b["code"] == "MISSING_CRITICAL_FIELD" for b in blocked[approved["blocked"]]["blockers"])
    assert (q["eligible_count"], q["blocked_count"]) == (2, 1)
    assert set(publication_queue.eligible_ids(conn, {})) == set(approved["eligible"])
    assert publication_queue.queue(conn, {"readiness": "blocked"})["total"] == 1
    assert publication_queue.queue(conn, {"department": "No Such Department"})["total"] == 0


def test_select_all_eligible_publishes_each_with_its_own_audit_event(conn, app, approved):
    client = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN, "admin")
    page = client.get("/ops/publish").text
    assert 'id="eligible-table"' in page and 'id="blocked-table"' in page and 'value="all"' in page
    response = client.post("/ops/publish", data={"scope": "all", "confirm": "1", "note": "weekly"})
    batch_id = int(response.url.path.rsplit("/", 1)[1])
    state = publication_queue.summary(conn, batch_id)
    assert state["counts"]["published"] == 2 and state["batch"]["status"] == "finished"
    for record_id in approved["eligible"]:
        assert status(conn, record_id)["publication_status"] == "published"
        events = [e for e in audit.trail(conn, entity_type="go_record", entity_id=record_id) if e.action == "record.published"]
        assert len(events) == 1 and events[0].actor == "admin" and events[0].detail["batch_id"] == batch_id
    assert status(conn, approved["blocked"])["publication_status"] == "unpublished"
    assert "published" in client.get(f"/ops/publish/batches/{batch_id}").text


def test_blocked_pending_rejected_and_withdrawn_records_are_never_published(conn, approved):
    pending = conn.execute("SELECT id FROM go_records WHERE status = 'pending' ORDER BY id").fetchone()
    record_publication.publish(conn, approved["eligible"][0], publisher="admin", confirmed=True)
    record_publication.withdraw(conn, approved["eligible"][0], actor="admin", reason="test withdrawal")
    ids = [approved["blocked"], approved["eligible"][0]] + ([int(pending["id"])] if pending else [])
    batch_id = publication_queue.start_batch(conn, ids, publisher="admin", selection={"scope": "test"}, note=None,
                                             confirmed=True)
    state = publication_queue.process(conn, batch_id, publisher="admin")
    assert state["counts"]["published"] == 0 and state["counts"]["not_eligible"] == len(ids)
    reasons = {i["record_id"]: i["reason"] for i in state["items"]}
    assert "MISSING_CRITICAL_FIELD" in reasons[approved["blocked"]] and "withdrawn" in reasons[approved["eligible"][0]]
    if pending:
        assert "NOT_APPROVED" in reasons[int(pending["id"])]
    assert status(conn, approved["eligible"][0])["publication_status"] == "withdrawn"


def test_a_record_is_never_published_twice(conn, approved):
    rid = approved["eligible"][0]
    first = publication_queue.start_batch(conn, approved["eligible"], publisher="admin", selection={}, note=None, confirmed=True)
    publication_queue.process(conn, first, publisher="admin")
    second = publication_queue.start_batch(conn, approved["eligible"], publisher="admin", selection={}, note=None, confirmed=True)
    state = publication_queue.process(conn, second, publisher="admin")
    assert state["counts"]["already_published"] == 2 and state["counts"]["published"] == 0
    assert record_publication.publish(conn, rid, publisher="admin", confirmed=True) is False
    events = [e for e in audit.trail(conn, entity_type="go_record", entity_id=rid) if e.action == "record.published"]
    assert len(events) == 1
    with pytest.raises(Exception):
        conn.execute("UPDATE publication_batch_items SET outcome = 'waiting' WHERE batch_id = ?", (first,))
    with pytest.raises(Exception):
        conn.execute("DELETE FROM publication_batch_items WHERE batch_id = ?", (first,))


def test_one_failure_is_reported_and_an_interrupted_batch_resumes(conn, approved, monkeypatch):
    real = record_publication.publish
    bad, good = approved["eligible"]

    def failing(c, record_id, **kw):
        if record_id == bad:
            raise RuntimeError("disk went away")
        return real(c, record_id, **kw)

    batch_id = publication_queue.start_batch(conn, [bad, good], publisher="admin", selection={}, note=None, confirmed=True)
    monkeypatch.setattr(record_publication, "publish", failing)
    state = publication_queue.process(conn, batch_id, publisher="admin", limit=1)   # interrupted after one
    assert state["counts"] == {"waiting": 1, "published": 0, "already_published": 0, "not_eligible": 0, "failed": 1}
    assert state["batch"]["status"] == "open" and status(conn, bad)["publication_status"] == "unpublished"
    state = publication_queue.process(conn, batch_id, publisher="admin")            # resumed
    assert state["counts"]["published"] == 1 and state["counts"]["failed"] == 1 and state["counts"]["waiting"] == 0
    assert state["batch"]["status"] == "finished"
    failed = next(i for i in state["items"] if i["record_id"] == bad)
    assert "disk went away" in failed["reason"]
    monkeypatch.setattr(record_publication, "publish", real)
    # the failed one is published by a new, deliberate batch
    again = publication_queue.start_batch(conn, [bad], publisher="admin", selection={}, note=None, confirmed=True)
    assert publication_queue.process(conn, again, publisher="admin")["counts"]["published"] == 1


def test_publication_is_never_automatic_and_needs_confirmation(conn, approved):
    with pytest.raises(publication_queue.BatchError):
        publication_queue.start_batch(conn, approved["eligible"], publisher="system:automation:default-v1", selection={},
                                      note=None, confirmed=True)
    with pytest.raises(publication_queue.BatchError):
        publication_queue.start_batch(conn, approved["eligible"], publisher="admin", selection={}, note=None, confirmed=False)
    with pytest.raises(record_publication.PublicationError):
        record_publication.publish(conn, approved["eligible"][0], publisher="system:automation:default-v1", confirmed=True)


# -- 10. roles and permissions (unchanged) ---------------------------------------------

def test_roles_and_permissions(conn, app, approved):
    reviewer = client_for(app, conn, auth.ROLE_REVIEWER, "rita")
    assert reviewer.get("/ops/publish").status_code == 200
    assert 'name="record_ids"' not in reviewer.get("/ops/publish").text
    assert reviewer.post("/ops/publish", data={"scope": "all", "confirm": "1"}).status_code == 403
    assert reviewer.post("/ops/automation/policy", data={"reason": "x", **{k: "1" for k in ON}}).status_code == 403
    assert reviewer.post("/ops/automation/run", data={}).status_code == 403
    from conftest import login_as

    from goengine.operations import geography

    state_admin = TestClient(app)
    login_as(state_admin, conn, username="sasha", role=auth.ROLE_STATE_ADMIN,
             state_id=geography.add_state(conn, name="Testland", code="TL", actor="test"))
    assert state_admin.post("/ops/automation/policy", data={"reason": "x", **{k: "1" for k in ON}}).status_code == 403
    assert automation.current_policy(conn) is None
    read_only = client_for(app, conn, auth.ROLE_READ_ONLY, "rob")
    assert read_only.post("/ops/publish", data={"scope": "all", "confirm": "1"}).status_code == 403
    assert TestClient(app).get("/ops/publish", follow_redirects=False).status_code in (302, 303, 307, 401)
    admin = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN, "admin")
    response = admin.post("/ops/automation/policy", data={"reason": "start", **{k: "1" for k in ON}})
    assert response.status_code == 200 and automation.current_policy(conn)["created_by"] == "admin"
    assert "default version 1" in admin.get("/ops/automation").text
    for record_id in approved["eligible"]:
        assert status(conn, record_id)["publication_status"] == "unpublished"  # nothing published by any of this


def test_the_confirmation_box_is_required_over_http(conn, app, approved):
    admin = client_for(app, conn, auth.ROLE_PLATFORM_ADMIN, "admin")
    response = admin.post("/ops/publish", data={"scope": "all"})
    assert "Tick the confirmation box" in response.text
    assert all(status(conn, r)["publication_status"] == "unpublished" for r in approved["eligible"])


# -- 11. public pages say how a fact was checked ------------------------------------------

def test_public_pages_label_automatically_accepted_facts(conn, settings, levels):
    record_id = levels["ready"]
    clear_facts(conn, record_id)
    party = fact(conn, record_id)
    automation.accept_facts(conn, record_id, policy(conn, auto_approve=False))
    review.approve(conn, record_id, reviewer="rita", acknowledged=True, reason="checked")
    record_publication.publish(conn, record_id, publisher="admin", confirmed=True)
    assert view.public(conn, record_id) == {}  # the policy does not show accepted facts publicly
    policy(conn, auto_approve=False, show_accepted_facts_publicly=True)
    shown = view.public(conn, record_id)
    assert shown["automatic"] and not shown["by_person"] and shown["parties"][0]["automatic"] and party


# -- 12. nothing else changes ----------------------------------------------------------------

def test_processing_one_record_changes_no_other_record(conn, settings, levels):
    policy(conn)
    others = [r for k, r in levels.items() if k != "ready"]

    def snapshot():
        return [dict(r) for r in conn.execute(
            "SELECT * FROM go_records WHERE id IN (?, ?) ORDER BY id", others).fetchall()], \
            [dict(r) for r in conn.execute("SELECT * FROM fact_acceptances WHERE record_id IN (?, ?)", others).fetchall()]

    before = snapshot()
    automation.process_record(conn, levels["ready"], settings=settings)
    assert snapshot() == before


# -- 11. regressions shaped like GO336/2026 and GO1232/2026 (invented values) --------------

SEVEN = ("Kallakurichi", "Villupuram", "Cuddalore", "Tiruvannamalai", "Vellore", "Ranipet", "Tirupathur")


def make_go336_shape(conn, record_id):
    """An approved order whose stored budget is a remuneration amount and whose
    single district field shows one of the seven districts the order names."""
    from goengine.db import utcnow

    now = utcnow()

    def put(name, value):
        old = conn.execute("SELECT id FROM go_fields WHERE record_id = ? AND field_name = ? AND superseded_by IS NULL",
                           (record_id, name)).fetchone()
        new = conn.execute(
            "INSERT INTO go_fields (record_id, field_name, value, normalized_value, source_page, source_text, confidence, "
            "method, origin, created_at, created_by) VALUES (?, ?, ?, ?, 1, ?, 0.9, 'regex', 'extracted', ?, 'system')",
            (record_id, name, value, value, value, now)).lastrowid
        if old is not None:
            conn.execute("UPDATE go_fields SET superseded_by = ? WHERE id = ?", (new, old["id"]))

    put("budget", "21000")
    put("district", "Kallakurichi")
    conn.execute("INSERT INTO go_financial_entries (record_id, amount_text, amount_rupees, role, is_operative, source_page, "
                 "source_text, region, created_at) VALUES (?, 'Rs.21,000/- per month', 21000, 'salary', FALSE, 1, "
                 "'a remuneration of Rs.21,000/- per month', 'body', ?)", (record_id, now))
    jur = conn.execute("SELECT id FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id = ?", (jur["id"],))
    for name in SEVEN:
        conn.execute("INSERT INTO go_jurisdiction_districts (jurisdiction_id, district, source_page, source_text, region) "
                     "VALUES (?, ?, 1, ?, 'body')", (jur["id"], name, name))
    return record_id


def test_go336_shape_is_detected_and_never_published_or_approved(conn, settings, ids):
    approved_id, pending_id = ids[0], ids[1]
    review.approve(conn, approved_id, reviewer="rita", acknowledged=True, reason="approved before the defects were seen")
    make_go336_shape(conn, approved_id)
    make_go336_shape(conn, pending_id)
    for record_id in (approved_id, pending_id):
        codes = {b["code"] for b in assessment.readiness(conn, record_id)["blockers"]}
        assert {"BUDGET_NOT_SCHEME_AMOUNT", "DISTRICT_FIELD_INCOMPLETE"} <= codes, codes
    p = policy(conn, accept_unstated_jurisdiction=True, informational_warnings=["OCR_LOW_CONFIDENCE"])
    # automation never approves the pending one
    assert automation.process_record(conn, pending_id, settings=settings, policy=p)["approved"] is False
    assert status(conn, pending_id)["status"] == "pending"
    # the approved one is listed as blocked with both reasons, and a batch that names it skips it
    assessment.assess_and_store(conn, approved_id)
    q = publication_queue.queue(conn, {})
    row = next(r for r in q["rows"] if r["id"] == approved_id)
    assert not row["eligible"] and {"BUDGET_NOT_SCHEME_AMOUNT", "DISTRICT_FIELD_INCOMPLETE"} <= {b["code"] for b in row["blockers"]}
    assert approved_id not in publication_queue.eligible_ids(conn, {})
    batch_id = publication_queue.start_batch(conn, [approved_id], publisher="admin", selection={}, note=None, confirmed=True)
    state = publication_queue.process(conn, batch_id, publisher="admin")
    assert state["counts"]["not_eligible"] == 1 and "BUDGET_NOT_SCHEME_AMOUNT" in state["items"][0]["reason"]
    assert status(conn, approved_id)["publication_status"] == "unpublished"
    with pytest.raises(record_publication.PublicationError):
        record_publication.publish(conn, approved_id, publisher="admin", confirmed=True)


def test_go1232_shape_unknown_jurisdiction_is_kept_and_is_a_blocker_only_by_policy(conn, settings, ids):
    """No district named anywhere: jurisdiction stays UNKNOWN. A strict policy
    leaves the order for a person; the lenient one approves it with UNKNOWN
    recorded. A material blocker is never passed by either."""
    record_id = ids[1]
    clear_facts(conn, record_id)
    conn.execute("UPDATE go_fields SET superseded_by = id WHERE record_id = ? AND field_name = 'district' "
                 "AND superseded_by IS NULL", (record_id,))
    jur = conn.execute("SELECT id FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    conn.execute("DELETE FROM go_jurisdiction_districts WHERE jurisdiction_id = ?", (jur["id"],))
    conn.execute("UPDATE go_jurisdiction SET jurisdiction_type = 'UNKNOWN', method = 'NO_JURISDICTION_EVIDENCE' WHERE id = ?",
                 (jur["id"],))
    strict = policy(conn)
    assert automation.process_record(conn, record_id, settings=settings, policy=strict)["approved"] is False
    lenient = policy(conn, accept_unstated_jurisdiction=True)
    # a material blocker as well: still never approved, whatever the jurisdiction option
    conn.execute("UPDATE go_fields SET superseded_by = id WHERE record_id = ? AND field_name = 'subject' "
                 "AND superseded_by IS NULL", (record_id,))
    g = automation.gate(conn, record_id, lenient, settings=settings)
    assert g["blockers"] and not g["auto_approvable"]
    assert status(conn, record_id)["status"] == "pending"
    assert conn.execute("SELECT jurisdiction_type FROM go_jurisdiction WHERE id = ?", (jur["id"],)).fetchone()[0] == "UNKNOWN"


def test_the_record_page_shows_automatic_acceptance_and_approval_as_the_systems(conn, app, settings, levels):
    record_id = levels["ready"]
    clear_facts(conn, record_id)
    fact(conn, record_id)
    policy(conn)
    assert automation.process_record(conn, record_id, settings=settings)["approved"] is True
    page = client_for(app, conn, auth.ROLE_REVIEWER, "rita").get(f"/records/{record_id}")
    assert page.status_code == 200
    assert "Accepted automatically under the automation policy (not a human confirmation)" in page.text
    assert "system:automation:default-v1" in page.text and "APPROVED AUTOMATICALLY" in page.text
    assert "a person's decision always wins" in page.text


PUBLIC_WORDING = ("Government Orders are checked against their original documents. Details validated by software are "
                  "labelled accordingly. Orders requiring further human review are identified separately.")


def test_public_wording_never_claims_every_order_was_checked_by_a_person(conn, app):
    public = TestClient(app)
    for path in ("/", "/orders"):
        text = public.get(path).text
        assert PUBLIC_WORDING in text, path
        assert "checked by a person" not in text.lower(), path
