"""Exception-based governance: what the software may do on its own, and what it
must leave to a person.

Four separate states, never confused:

- machine-validated: a fact meets a written evidence criterion
  (facts/validation.py). Computed, never stored.
- automatically accepted: a validated fact accepted by the system actor under the
  policy in force (fact_acceptances). Not a human confirmation, and never shown
  as one. A person's decision on the same fact always wins.
- approved: the record passed the approval policy, either by a person (as
  before) or automatically by the system actor under the policy (record.approved
  with `automatic: true`).
- published: released to the public by an authorised person
  (record_publication.publish), one record or a batch. Never automatic.

The policy (automation_policies) is versioned and append-only. With no policy
row, nothing here does anything: the system behaves as it did before V008.
Changing the policy needs the platform administrator's permission
(PERM_MANAGE_USERS, which only that role holds); no role gains a permission.

What blocks what
- PUBLICATION BLOCKERS: the assessment's blockers (contradiction, missing core
  field, duplicate, not a GO). They stop approval and publication, as before.
- EXCEPTIONS: everything the policy does not let the software settle. They stop
  automatic approval only; a person may still approve with the existing
  acknowledgement and reason, or correct the record.
- INFORMATION: findings the policy names as not material. They are kept, shown
  and recorded on the approval, and stop nothing.
Nothing is inferred to clear an exception: an unstated jurisdiction stays
UNKNOWN; at most the policy may say an order that states none can proceed.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import audit
from .db import utcnow

POLICY_KEY = "default"
ACTION_POLICY = "automation.policy_changed"
ACTION_ACCEPTED = "fact.auto_accepted"

# Warnings a policy may name as information. Only findings that do not touch a
# GO's identity, money or jurisdiction: the PDF is the authority over a source
# label, and every fact is checked against its own evidence whatever the OCR
# confidence. Everything else stays an exception.
INFORMATIONAL_CANDIDATES = {
    "OCR_LOW_CONFIDENCE": "Mean OCR word confidence is low (facts are still checked one by one against their evidence).",
    "DEPARTMENT_SOURCE_MISMATCH": "The department printed in the order differs from the source's label (the order is the authority).",
}

DEFAULTS: dict[str, Any] = {
    "accept_validated_facts": False,
    "auto_approve": False,
    "accept_unstated_jurisdiction": False,
    "informational_warnings": [],
    "show_accepted_facts_publicly": False,
}

SETTING_WORDS = {
    "accept_validated_facts": "Accept facts that pass the evidence criteria automatically",
    "auto_approve": "Approve records automatically when nothing needs a person",
    "accept_unstated_jurisdiction": "An order that states no district or area may proceed, recorded as UNKNOWN",
    "informational_warnings": "Warnings treated as information only",
    "show_accepted_facts_publicly": "Show automatically accepted facts on public pages, labelled as such",
}


class PolicyError(ValueError):
    pass


class AutomationRefused(ValueError):
    pass


# ---------------------------------------------------------------------------
# The policy
# ---------------------------------------------------------------------------
def current_policy(conn: sqlite3.Connection, key: str = POLICY_KEY) -> dict | None:
    row = conn.execute("SELECT * FROM automation_policies WHERE policy_key = ? ORDER BY version DESC LIMIT 1",
                       (key,)).fetchone()
    if row is None:
        return None
    return {"id": int(row["id"]), "key": row["policy_key"], "version": int(row["version"]),
            "settings": {**DEFAULTS, **json.loads(row["settings"])}, "created_by": row["created_by"],
            "created_at": row["created_at"], "reason": row["reason"]}


def history(conn: sqlite3.Connection, key: str = POLICY_KEY) -> list[dict]:
    return [{**dict(r), "settings": json.loads(r["settings"])} for r in conn.execute(
        "SELECT * FROM automation_policies WHERE policy_key = ? ORDER BY version DESC", (key,)).fetchall()]


def policy_ref(policy: dict) -> str:
    return f"{policy['key']}-v{policy['version']}"


def actor_for(policy: dict) -> str:
    return f"system:automation:{policy_ref(policy)}"


def _clean_settings(settings: dict) -> dict:
    unknown = set(settings) - set(DEFAULTS)
    if unknown:
        raise PolicyError("unknown policy settings: " + ", ".join(sorted(unknown)))
    out = {**DEFAULTS, **settings}
    for name in ("accept_validated_facts", "auto_approve", "accept_unstated_jurisdiction", "show_accepted_facts_publicly"):
        if not isinstance(out[name], bool):
            raise PolicyError(f"{name} must be true or false")
    codes = out["informational_warnings"]
    if not isinstance(codes, list) or any(c not in INFORMATIONAL_CANDIDATES for c in codes):
        raise PolicyError("only these warnings may be information: " + ", ".join(INFORMATIONAL_CANDIDATES))
    out["informational_warnings"] = sorted(set(codes))
    if out["auto_approve"] and not out["accept_validated_facts"]:
        raise PolicyError("automatic approval needs automatic fact acceptance: a record is approved only when "
                          "every fact is accepted or decided")
    return out


def set_policy(conn: sqlite3.Connection, settings: dict, *, actor: str, reason: str, authorised: bool,
               key: str = POLICY_KEY) -> dict:
    """A new version of the policy. Only a platform administrator (the caller
    checks the permission and says so with `authorised`)."""
    from .transactions import atomic

    if not authorised:
        raise PolicyError("only a platform administrator can change the automation policy")
    if not actor or actor.startswith("system:"):
        raise PolicyError("a person's identity is required to change the policy")
    if not (reason or "").strip():
        raise PolicyError("a reason is required to change the policy")
    clean = _clean_settings(settings)
    with atomic(conn):
        before = current_policy(conn, key)
        version = (before["version"] + 1) if before else 1
        audit_id = audit.record(conn, action=ACTION_POLICY, entity_type="automation_policy", entity_id=version,
                                actor=actor, before_value=json.dumps(before["settings"]) if before else None,
                                after_value=json.dumps(clean), detail={"key": key, "version": version,
                                                                       "reason": reason.strip()})
        conn.execute("INSERT INTO automation_policies (policy_key, version, settings, created_by, created_at, reason, "
                     "audit_id) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (key, version, json.dumps(clean), actor, utcnow(), reason.strip(), audit_id))
    return current_policy(conn, key)


# ---------------------------------------------------------------------------
# Automatic fact acceptance
# ---------------------------------------------------------------------------
def accept_facts(conn: sqlite3.Connection, record_id: int, policy: dict | None) -> dict:
    """Accept, as the system actor, every fact of the current reading that is
    machine-validated now and that no person has decided. Idempotent: a fact is
    accepted once. Returns {"accepted": n, "exceptions": n}."""
    from .facts import validation
    from .facts import view as facts_view
    from .transactions import atomic

    if policy is None or not policy["settings"]["accept_validated_facts"]:
        return {"accepted": 0, "exceptions": 0, "skipped": "the policy does not accept facts automatically"}
    record = conn.execute(
        "SELECT r.id, r.status, r.publication_status, r.extraction_id, r.document_id, d.sha256 "
        "FROM go_records r JOIN documents d ON d.id = r.document_id WHERE r.id = ?", (record_id,)).fetchone()
    if record is None:
        raise LookupError(f"no record {record_id}")
    if record["publication_status"] == "published" or record["status"] == "rejected":
        return {"accepted": 0, "exceptions": 0, "skipped": f"the record is {record['status']}/{record['publication_status']}"}
    sections = facts_view.staff(conn, record_id)
    states = validation.validate(conn, record_id, sections)
    actor = actor_for(policy)
    accepted = exceptions = 0
    with atomic(conn):
        for table, section in sections.items():
            for x in section["rows"]:
                f, state = x["fact"], states[table].get(x["fact"]["id"])
                if state is None:
                    continue
                if state["status"] == validation.EXCEPTION:
                    exceptions += 1
                    continue
                # accept only the software's own reading, of the current
                # extraction, that nobody has decided and nothing has accepted
                if (state["status"] != validation.VALIDATED or x["decision"] is not None or f["origin"] != "extracted"
                        or int(f["extraction_id"]) != int(record["extraction_id"]) or x.get("acceptance")):
                    continue
                evidence = (f.get("quote") or f.get("printed_text") or "").strip() or f"page {f['page_number']}"
                if table == "go_cost_lines" and x.get("source_cells"):
                    evidence = "; ".join(f"p{c['page']} table {c['index']} row {c['row']} col {c['col']}: {c['text']}"
                                         for c in x["source_cells"])[:1000] or evidence
                audit_id = audit.record(
                    conn, action=ACTION_ACCEPTED, entity_type="go_record", entity_id=record_id, actor=actor,
                    detail={"fact_table": table, "fact_id": int(f["id"]), "criterion": state["criterion"],
                            "validation": state["reason"], "policy": policy_ref(policy), "policy_id": policy["id"],
                            "extraction_id": int(f["extraction_id"]), "reader_version": f["method_version"],
                            "document_id": int(record["document_id"]), "document_sha256": record["sha256"],
                            "page": int(f["page_number"]),
                            "note": "accepted automatically under the policy; not a human confirmation"})
                conn.execute(
                    "INSERT INTO fact_acceptances (record_id, fact_table, fact_id, extraction_id, reader_version, document_id, "
                    "document_sha256, page_number, evidence, criterion, validation, policy_id, actor, accepted_at, audit_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (fact_table, fact_id) DO NOTHING",
                    (record_id, table, int(f["id"]), int(f["extraction_id"]), f["method_version"], int(record["document_id"]),
                     record["sha256"], int(f["page_number"]), evidence, state["criterion"], state["reason"], policy["id"],
                     actor, utcnow(), audit_id))
                accepted += 1
    return {"accepted": accepted, "exceptions": exceptions}


# ---------------------------------------------------------------------------
# The record gate: may the software approve this record on its own?
# ---------------------------------------------------------------------------
def gate(conn: sqlite3.Connection, record_id: int, policy: dict | None, *, settings=None,
         check_file: bool = True) -> dict:
    """Read-only. Classifies everything that stands in the way:

    blockers       stop approval and publication (the assessment's own)
    exceptions     stop automatic approval; a person decides
    information    named by the policy as not material; recorded, stop nothing
    """
    from . import assessment, repository
    from .facts import validation
    from .facts import view as facts_view

    record = conn.execute(
        "SELECT r.id, r.status, r.publication_status, r.document_id, d.sha256 FROM go_records r "
        "JOIN documents d ON d.id = r.document_id WHERE r.id = ?", (record_id,)).fetchone()
    if record is None:
        raise LookupError(f"no record {record_id}")
    s = (policy or {}).get("settings") or DEFAULTS
    blockers: list[dict] = []
    exceptions: list[dict] = []
    information: list[dict] = []

    def exc(code: str, message: str, **more):
        exceptions.append({"code": code, "message": message, **more})

    # 1. identity and integrity of the document
    if not (record["sha256"] or "").strip():
        exc("DOCUMENT_NO_HASH", "The document has no stored SHA-256.")
    elif check_file and settings is not None:
        ok, why = repository.verify_document(settings, conn, int(record["document_id"]))
        if not ok:
            exc("DOCUMENT_INTEGRITY", f"The stored document does not match its SHA-256: {why}.")

    # 2. the assessment, freshly computed
    ready = assessment.readiness(conn, record_id)
    blockers += [{**b, "severity": "blocker"} for b in ready["blockers"]]
    if ready["overridden"]:
        exc("HUMAN_EXCEPTION", "Blockers were passed by a person's override; only a person can approve it.",
            codes=sorted({b["code"] for b in ready["overridden"]}))
    jur = conn.execute("SELECT jurisdiction_type, method, origin FROM go_jurisdiction WHERE record_id = ?",
                       (record_id,)).fetchone()
    district_field = conn.execute("SELECT 1 FROM go_fields WHERE record_id = ? AND field_name = 'district' "
                                  "AND superseded_by IS NULL", (record_id,)).fetchone()
    informational = set(s["informational_warnings"])
    for w in ready["warnings"]:
        if w["code"] == "JURISDICTION_UNRESOLVED":
            # The source states no district or area. Never inferred: either the
            # policy lets such an order proceed as UNKNOWN, or a person decides.
            unstated = (jur is not None and jur["jurisdiction_type"] == "UNKNOWN"
                        and jur["method"] == "NO_JURISDICTION_EVIDENCE" and district_field is None)
            if s["accept_unstated_jurisdiction"] and unstated:
                information.append({**w, "message": "The order states no district or area; recorded as UNKNOWN "
                                                    "(policy: such an order may proceed)."})
            else:
                exc(w["code"], w["message"], page=w.get("page"))
        elif w["code"] in informational:
            information.append({**w, "message": INFORMATIONAL_CANDIDATES[w["code"]]})
        else:
            exc(w["code"], w["message"], page=w.get("page"), field=w.get("field"))
    for r in ready["assessment"]["reasons"]:
        if r["severity"] == "info":
            information.append({"code": r["code"], "message": r["message"], "page": r.get("page")})

    # 3. provenance of the core fields: a page and the words, for each
    for f in conn.execute("SELECT field_name, source_page, source_text FROM go_fields WHERE record_id = ? AND "
                          "superseded_by IS NULL AND field_name IN ('go_number', 'go_date', 'department', 'subject')",
                          (record_id,)).fetchall():
        if not f["source_page"] or not (f["source_text"] or "").strip():
            exc("FIELD_NO_EVIDENCE", f"The {f['field_name']} has no page and words recorded as its evidence.",
                field=f["field_name"])

    # 4. facts: each one accepted, decided by a person, or information
    sections = facts_view.staff(conn, record_id)
    states = validation.validate(conn, record_id, sections)
    waiting = 0
    for table, section in sections.items():
        for x in section["rows"]:
            state = states[table].get(x["fact"]["id"])
            if state is None:
                continue
            if state["status"] == validation.EXCEPTION:
                exc("FACT_EXCEPTION", state["reason"], fact_table=table, fact_id=int(x["fact"]["id"]),
                    page=x["fact"]["page_number"], section=section["title"])
            elif state["status"] == validation.VALIDATED:
                waiting += 1
    if waiting:
        exc("FACTS_NOT_ACCEPTED", f"{waiting} validated fact(s) are not yet accepted (the policy does not accept facts "
                                  "automatically, or acceptance has not run).")

    status_ok = record["status"] == "pending" and record["publication_status"] != "published"
    allowed = bool(policy) and s["auto_approve"]
    return {"record_id": record_id, "status": record["status"], "publication_status": record["publication_status"],
            "blockers": blockers, "exceptions": exceptions, "information": information,
            "readiness": ready["level"], "policy": policy_ref(policy) if policy else None,
            "auto_approvable": allowed and status_ok and not blockers and not exceptions}


def auto_approve(conn: sqlite3.Connection, record_id: int, policy: dict | None, *, settings=None) -> dict:
    """Approve one record as the system actor, if and only if the gate allows it
    now. Returns the gate, with `approved`."""
    from . import review
    from .transactions import atomic

    with atomic(conn):
        g = gate(conn, record_id, policy, settings=settings)
        if not g["auto_approvable"]:
            return {**g, "approved": False}
        review.approve_automatically(conn, record_id, actor=actor_for(policy), policy=policy, gate=g)
    return {**g, "approved": True}


def process_record(conn: sqlite3.Connection, record_id: int, *, settings=None, policy: dict | None = None) -> dict:
    """Acceptance, then approval, for one record. Nothing at all without a policy."""
    policy = policy if policy is not None else current_policy(conn)
    if policy is None:
        return {"record_id": record_id, "skipped": "no automation policy"}
    accepted = accept_facts(conn, record_id, policy)
    result = auto_approve(conn, record_id, policy, settings=settings) if policy["settings"]["auto_approve"] else \
        {**gate(conn, record_id, policy, settings=settings), "approved": False}
    return {**result, "accepted": accepted}


def run(conn: sqlite3.Connection, *, settings=None, limit: int = 200, after_id: int = 0) -> dict:
    """Processes pending, unpublished records in id order, `limit` at a time
    (keyset paging: resumable from `next_after`). One record's failure is
    recorded and does not stop the others."""
    policy = current_policy(conn)
    if policy is None:
        return {"policy": None, "processed": 0, "approved": 0, "exceptions": 0, "failed": [], "next_after": None}
    rows = conn.execute("SELECT id FROM go_records WHERE status = 'pending' AND publication_status <> 'published' "
                        "AND id > ? ORDER BY id LIMIT ?", (after_id, limit)).fetchall()
    out = {"policy": policy_ref(policy), "processed": 0, "approved": 0, "accepted": 0, "exceptions": 0,
           "failed": [], "next_after": None, "records": []}
    for r in rows:
        rid = int(r["id"])
        try:
            result = process_record(conn, rid, settings=settings, policy=policy)
        except Exception as error:  # recorded; the next record goes on
            audit.record(conn, action="automation.failed", entity_type="go_record", entity_id=rid,
                         actor=actor_for(policy), detail={"error": f"{type(error).__name__}: {error}"[:300]})
            out["failed"].append({"record_id": rid, "error": f"{type(error).__name__}: {error}"[:300]})
            continue
        out["processed"] += 1
        out["accepted"] += result["accepted"]["accepted"]
        out["approved"] += 1 if result.get("approved") else 0
        out["exceptions"] += 0 if result.get("approved") else 1
        out["records"].append({"record_id": rid, "approved": bool(result.get("approved")),
                               "blockers": [b["code"] for b in result.get("blockers", [])],
                               "exceptions": [e["code"] for e in result.get("exceptions", [])],
                               "information": [i["code"] for i in result.get("information", [])]})
    if len(rows) == limit:
        out["next_after"] = int(rows[-1]["id"])
    return out


def acceptances(conn: sqlite3.Connection, record_id: int) -> dict:
    """{(table, fact id): acceptance row with its policy}, for one record."""
    return {(r["fact_table"], int(r["fact_id"])): dict(r) for r in conn.execute(
        "SELECT a.*, p.policy_key, p.version AS policy_version FROM fact_acceptances a "
        "JOIN automation_policies p ON p.id = a.policy_id WHERE a.record_id = ? ORDER BY a.id", (record_id,)).fetchall()}


def is_automatic_approval(reviewed_by: str | None) -> bool:
    return bool(reviewed_by) and reviewed_by.startswith("system:automation:")
