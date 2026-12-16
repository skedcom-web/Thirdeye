"""Multi-signal record assessment and review recommendation (BP02).

This is *not* an approval decision and not a probability of correctness. It
turns separately-kept signals (document type, evidence presence, cross-field
checks, contradictions, jurisdiction and financial resolution, OCR quality)
into an explainable queue state. Every reason names the field, page and
snippet it came from. No single scalar confidence is ever a gate.

Computed assessments are appended to `record_assessments` (never updated);
the latest row wins. A human correction followed by a re-assessment can clear
a contradiction without any historical evidence being overwritten.
"""

from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from . import audit
from .extraction import conditions as cond
from .extraction import reconcile
from .extraction.text import PageText
from .db import utcnow

ASSESSOR_VERSION = "assess-1.3-bp05"

READY = "READY_FOR_REVIEW"
REVIEW_REQUIRED = "REVIEW_REQUIRED"
BLOCKED_NON_GO = "BLOCKED_NON_GO"
BLOCKED_CONTRADICTION = "BLOCKED_CONTRADICTION"
BLOCKED_MISSING = "BLOCKED_MISSING_CRITICAL_EVIDENCE"
DUPLICATE_REVIEW = "DUPLICATE_REVIEW"
EXTRACTION_FAILED = "EXTRACTION_FAILED"

EXCEPTION_RECOMMENDATIONS = frozenset(
    {BLOCKED_NON_GO, BLOCKED_CONTRADICTION, BLOCKED_MISSING, DUPLICATE_REVIEW, EXTRACTION_FAILED, REVIEW_REQUIRED}
)
GO_FAMILY = ("GO", "AMENDMENT", "CORRIGENDUM")
CORE_FIELDS = ("go_number", "go_date", "department", "subject")

_URL_NUMBER = re.compile(r"[_/-](?:e[_-])?(\d{1,5})[_-]+(?:Ms|MS|D|Rt|RT|P)[_.-]", re.IGNORECASE)
_FILE_NUMBER = re.compile(r"GO[-_ ]?(\d{1,5})", re.IGNORECASE)


def _reason(code: str, severity: str, message: str, *, field: str | None = None,
            page: int | None = None, snippet: str | None = None) -> dict[str, Any]:
    return {"code": code, "severity": severity, "field": field, "page": page, "snippet": snippet, "message": message}


ROUTING = ("READY_FOR_APPROVAL", "NEEDS_REVIEW", "QUARANTINED", "NOT_A_GO")


def routing_outcome(recommendation: str) -> str:
    """BP03 routing. A recommendation only: nothing is approved or published."""
    if recommendation == READY:
        return "READY_FOR_APPROVAL"
    if recommendation == BLOCKED_NON_GO:
        return "NOT_A_GO"
    if recommendation in (EXTRACTION_FAILED, BLOCKED_CONTRADICTION):
        return "QUARANTINED"
    return "NEEDS_REVIEW"


def _supported(value: str, page_text: str) -> bool:
    """Does the cited page actually contain the value's own words or digits?"""
    norm = lambda t: re.sub(r"[^0-9a-z\u0B80-\u0BFF]", "", (t or "").lower())
    v = norm(value)[:40]
    return bool(v) and v in norm(page_text)


def _machine_read(f) -> bool:
    """A value the software read and nobody changed. Accepting it ("yes, that is
    what the page says") confirms it; it does not turn it into a correction, so
    the findings about it stand until the value is really changed or a person
    with the authority passes them on purpose (BP10 G4b)."""
    return f["origin"] == "extracted" or f["method"] == "human_accepted"


def _current_fields(conn, record_id: int) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT * FROM go_fields WHERE record_id = ? AND superseded_by IS NULL ORDER BY id", (record_id,)
    ).fetchall()
    return {r["field_name"]: r for r in rows}


def _number_of(value: str | None) -> str | None:
    if not value:
        return None
    m = re.search(r"No\.?\s*([0-9]{1,5})", value)
    return m.group(1) if m else None


def classify_document_type(fields: dict, page1_text: str, subject: str | None) -> tuple[str, float]:
    """Pipeline-gate document classification (not the advisory UI triage)."""
    has_number = "go_number" in fields
    has_dept = "department" in fields
    has_abstract = bool(re.search(r"^\s*ABSTRACT\s*$", page1_text or "", re.I | re.M))
    if not has_number and not has_dept and not has_abstract:
        return "NON_GO", 0.8
    if not has_number:
        return "UNKNOWN", 0.4
    text = subject or ""
    if re.search(r"corrigendum", text, re.I):
        return "CORRIGENDUM", 0.85
    if re.search(r"\bamendment\b|\bamended\b", text, re.I):
        return "AMENDMENT", 0.85
    if re.search(r"\bcircular\b", (page1_text or "")[:600], re.I) and not re.search(r"G\.?\s*[O0]\.", page1_text or ""):
        return "CIRCULAR_OTHER", 0.6
    return "GO", 0.9 if has_dept and has_abstract else 0.7


def _understanding_reasons(understood: dict) -> list[dict[str, Any]]:
    """BP05: unresolved points from amendments and reconstructed tables."""
    out: list[dict[str, Any]] = []
    change = understood.get("amendment")
    if change:
        if not change["actions"] or change["parent"] is None:
            out.append(_reason("AMENDMENT_ACTION_UNRESOLVED", "warn",
                               "The order amends or corrects another, but " + "; ".join(change["unresolved"]) + ".",
                               field="reference_gos"))
        elif any(a["previous_value"] is None for a in change["actions"]):
            out.append(_reason("AMENDMENT_PREVIOUS_VALUE_UNAVAILABLE", "info",
                               "The earlier wording is in the parent order, which this order does not reproduce.",
                               field="reference_gos", page=change["actions"][0]["page"], snippet=change["actions"][0]["text"]))
        uncertain = [m for t in understood.get("committees") or [] for m in t["members"] if m["uncertain"]]
        if uncertain:
            out.append(_reason("COMMITTEE_ROWS_UNCERTAIN", "warn",
                               f"{len(uncertain)} committee row(s) could not be read with confidence; check them on the page.",
                               field="reference_gos", page=uncertain[0]["page"], snippet=uncertain[0]["office"]))
    for schedule in understood.get("schedules") or []:
        failed = [c for c in schedule["checks"] if not c["ok"]]
        if failed:
            c = failed[0]
            out.append(_reason(
                "SCHEDULE_TOTAL_MISMATCH", "warn",
                f"Table on page {schedule['page']}: '{c['label']}' states {c['stated']:,} but its rows as read add to "
                f"{c['computed']:,} ({c['uncertain_rows']} row(s) read with doubt). Nothing is corrected; check the page.",
                field="budget", page=schedule["page"], snippet=c["label"]))
        shares = [c for c in schedule["share_checks"] if not c["ok"]]
        if shares:
            out.append(_reason(
                "SHARE_ARITHMETIC_MISMATCH", "warn",
                f"Table on page {schedule['page']}: {len(shares)} row(s) do not show the 40:60 share as read "
                f"(first: {shares[0]['label']}).", field="budget", page=schedule["page"], snippet=shares[0]["label"]))
    return out


def assess_record(conn: sqlite3.Connection, record_id: int) -> dict[str, Any]:
    rec = conn.execute(
        """
        SELECT r.id, r.extraction_id, r.canonical_go_id, r.document_id, d.source_url, d.file_name,
               s.department AS source_department, e.char_count, e.page_count
          FROM go_records r
          JOIN documents d ON d.id = r.document_id
          JOIN sources s ON s.id = r.source_id
          JOIN extractions e ON e.id = r.extraction_id
         WHERE r.id = ?
        """,
        (record_id,),
    ).fetchone()
    if rec is None:
        raise LookupError(f"no record {record_id}")
    fields = _current_fields(conn, record_id)
    pages = conn.execute(
        "SELECT page_number, text FROM extraction_pages WHERE extraction_id = ? ORDER BY page_number",
        (rec["extraction_id"],),
    ).fetchall()
    page1 = pages[0]["text"] if pages else ""
    reasons: list[dict[str, Any]] = []
    subject = fields["subject"]["value"] if "subject" in fields else None
    doc_type, doc_conf = classify_document_type(fields, page1, subject)

    ocr = conn.execute(
        "SELECT AVG(mean_word_confidence) AS m FROM ocr_runs WHERE extraction_id = ?", (rec["extraction_id"],)
    ).fetchone()
    ocr_conf = float(ocr["m"]) if ocr and ocr["m"] is not None else None

    jur = conn.execute("SELECT * FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
    fin = conn.execute("SELECT * FROM go_financial_entries WHERE record_id = ? ORDER BY id", (record_id,)).fetchall()
    refs = conn.execute("SELECT * FROM go_references WHERE record_id = ? ORDER BY id", (record_id,)).fetchall()

    # --- classification / failure -------------------------------------------------
    if not pages or sum(len((p["text"] or "").strip()) for p in pages) == 0:
        reasons.append(_reason("EXTRACTION_NO_TEXT", "block", "No text could be extracted from the PDF."))
    if doc_type == "NON_GO":
        reasons.append(_reason("NOT_A_GO", "block",
                               "No GO number, department heading or ABSTRACT was found; this does not look like a Government Order.",
                               page=1, snippet=re.sub(r"\s+", " ", page1)[:140] or None))
    elif doc_type in ("UNKNOWN", "CIRCULAR_OTHER"):
        reasons.append(_reason("DOCUMENT_TYPE_UNCERTAIN", "warn", f"Document type classified as {doc_type}.", page=1))

    # --- critical fields ---------------------------------------------------------------
    if doc_type != "NON_GO":
        for name in CORE_FIELDS:
            if name not in fields:
                reasons.append(_reason("MISSING_CRITICAL_FIELD", "missing", f"No evidence-backed {name} was extracted.", field=name))

    # --- contradictions ---------------------------------------------------------------
    gn = fields.get("go_number")
    own = _number_of(gn["value"]) if gn is not None else None
    if gn is not None:
        m = _URL_NUMBER.search(rec["source_url"] or "") or _FILE_NUMBER.search(rec["file_name"] or "")
        if m and own and int(m.group(1)) != int(own):
            reasons.append(_reason(
                "GO_NUMBER_URL_MISMATCH", "block",
                f"PDF header number {own} differs from the number {int(m.group(1))} in the source URL/file name. "
                "The PDF is the authority; verify the page.", field="go_number", page=int(gn["source_page"]),
                snippet=gn["source_text"]))
        if int(gn["source_page"]) > 1 and gn["origin"] == "extracted":
            reasons.append(_reason("GO_NUMBER_NOT_ON_FIRST_PAGE", "warn",
                                   "GO number was found after page 1.", field="go_number", page=int(gn["source_page"]),
                                   snippet=gn["source_text"]))
        for r in refs:
            if r["ref_number"] == own and r["source_page"] == gn["source_page"] and _machine_read(gn) \
                    and r["region"] not in ("header", "abstract"):
                reasons.append(_reason("CURRENT_GO_IS_CITED_GO", "block",
                                       "The selected GO number is also a cited reference.", field="go_number",
                                       page=int(gn["source_page"]), snippet=gn["source_text"]))
    understood_row = conn.execute("SELECT payload FROM record_understanding WHERE record_id = ? ORDER BY id DESC LIMIT 1",
                                  (record_id,)).fetchone()
    understood = json.loads(understood_row["payload"]) if understood_row else {}
    garbled = (understood.get("department") or {}).get("section_code_status") == "garbled"
    dept = fields.get("department")
    if dept is not None:
        if garbled or re.search(r"[஀-௿]", dept["value"] or ""):
            reasons.append(_reason("DEPARTMENT_CODE_GARBLED", "warn",
                                   "The department heading section code contains OCR-garbled characters.",
                                   field="department", page=int(dept["source_page"]), snippet=dept["source_text"]))
        sd = (rec["source_department"] or "").strip().lower()
        if sd and sd not in ("all departments",) and dept["normalized_value"].lower() not in sd and sd not in dept["normalized_value"].lower():
            reasons.append(_reason("DEPARTMENT_SOURCE_MISMATCH", "warn",
                                   f"Document department '{dept['normalized_value']}' differs from the source department '{rec['source_department']}'.",
                                   field="department", page=int(dept["source_page"]), snippet=dept["source_text"]))
    if subject is not None and (len(subject) < 20 or re.search(r"[஀-௿]", subject)):
        reasons.append(_reason("SUBJECT_SUSPECT", "warn", "Subject is very short or contains non-English OCR noise.",
                               field="subject", page=int(fields["subject"]["source_page"])))
    if "district" in fields and jur is not None and jur["jurisdiction_type"] == "STATEWIDE":
        reasons.append(_reason("STATEWIDE_VS_DISTRICT", "block", "Statewide wording conflicts with a district assignment.",
                               field="district"))

    # --- extracted values that the structured evidence does not support -------------------
    jdistricts = {r["district"] for r in conn.execute(
        "SELECT jd.district FROM go_jurisdiction j JOIN go_jurisdiction_districts jd ON jd.jurisdiction_id = j.id "
        "WHERE j.record_id = ?", (record_id,)).fetchall()}
    dist = fields.get("district")
    if dist is not None and _machine_read(dist) and (dist["normalized_value"] or "") not in jdistricts:
        reasons.append(_reason(
            "UNSUPPORTED_DISTRICT", "block",
            f"District '{dist['normalized_value']}' is not supported by an explicit applicability statement "
            "(it may come from an address, institution or table mention). Correct it, mark it not applicable, or record "
            "a human exception.",
            field="district", page=int(dist["source_page"]), snippet=dist["source_text"]))
    bud = fields.get("budget")
    if bud is not None and _machine_read(bud) and fin:
        try:
            amount = float(bud["normalized_value"])
        except (TypeError, ValueError):
            amount = None
        if amount is not None:
            match = [e for e in fin if e["amount_rupees"] is not None and abs(float(e["amount_rupees"]) - amount) < 1]
            operative = [e for e in fin if e["is_operative"]]
            incidental = [e for e in match if e["role"] in ("salary", "premium", "unit_rate", "fee", "reference", "component")]
            if incidental and not any(e["is_operative"] for e in match):
                reasons.append(_reason(
                    "BUDGET_NOT_SCHEME_AMOUNT", "block",
                    f"The stored budget {bud['value']} is a {incidental[0]['role'].replace('_', ' ')} amount, not the scheme budget.",
                    field="budget", page=int(bud["source_page"]), snippet=bud["source_text"]))
            elif operative and not match:
                reasons.append(_reason(
                    "BUDGET_NOT_OPERATIVE", "block",
                    f"The stored budget {bud['value']} differs from the operative amount {operative[0]['amount_text']}.",
                    field="budget", page=int(bud["source_page"]), snippet=bud["source_text"]))

    # --- jurisdiction and finance ------------------------------------------------------
    jtype = jur["jurisdiction_type"] if jur is not None else None
    if doc_type != "NON_GO":
        if jur is not None and jur["method"].startswith("STATEWIDE_CUE"):
            reasons.append(_reason("STATEWIDE_INFERRED", "warn",
                                   "Statewide applicability was inferred from a phrase; verify against the order.",
                                   field="district", page=jur["evidence_page"], snippet=jur["evidence_text"]))
        if jur is None or jtype == "UNKNOWN":
            reasons.append(_reason("JURISDICTION_UNRESOLVED", "warn",
                                   "The text does not establish which district(s) this order applies to; reviewer to decide.",
                                   field="district"))
        operative = [e for e in fin if e["is_operative"]]
        candidates = [e for e in fin if e["role"] in ("sanctioned", "total", "state_share", "proposed", "revised", "other")]
        if candidates and not operative:
            reasons.append(_reason("FINANCE_AMBIGUOUS", "warn",
                                   f"{len(candidates)} amounts found but none could be identified as the operative amount.",
                                   field="budget", page=int(candidates[0]["source_page"]), snippet=candidates[0]["source_text"]))
        if doc_type == "AMENDMENT" and not any(r["relation_type"] == "amends" for r in refs):
            reasons.append(_reason("AMENDMENT_WITHOUT_PARENT", "warn", "Amendment with no identified parent GO.", field="reference_gos"))

    # --- BP03: semantic completeness and evidence support ---------------------------------
    conditions = json.loads(jur["conditions"]) if jur is not None and jur["conditions"] else []
    qualifying = [c for c in conditions
                  if c.get("condition_type") not in ("expansion", "implementation_phase", "reporting", "time_limit")
                  and c.get("applies_to_type", "district") == "district"]
    other = [c for c in conditions if c.get("applies_to_type") in ("institution", "amount")]
    if other:
        reasons.append(_reason("ORDER_CONDITIONS", "info", "The order sets conditions on an institution or amount.",
                               page=other[0]["page"], snippet=other[0]["condition_text"]))
    if qualifying:
        targets = sorted({d for c in qualifying for d in c.get("districts", [])})
        reasons.append(_reason(
            "CONDITIONAL_JURISDICTION", "warn",
            "The order attaches a condition" + (f" to {', '.join(targets)}" if targets else "")
            + "; a district list alone is incomplete.",
            field="district", page=qualifying[0]["page"], snippet=qualifying[0]["condition_text"]))
    facts = [dict(e) for e in fin]
    for e in facts:
        e["details"] = json.loads(e["details"] or "{}")
    statements = cond.district_statements(cond.sentences([PageText(p["page_number"], p["text"]) for p in pages])) if pages else []
    findings = reconcile.findings(facts, conditions, {p["page_number"]: p["text"] for p in pages}, statements)
    reasons.extend(findings)
    reasons.extend(_understanding_reasons(understood))
    heading = fields.get("department")
    if heading is not None and re.search(r"[A-Z]{2,}[.\-](?:1|11|1I|I1)[.\-/]", heading["value"] or ""):
        reasons.append(_reason("DEPARTMENT_CODE_SUSPECT", "warn",
                               "The section code may have Roman numerals read as digits; check the heading.",
                               field="department", page=int(heading["source_page"]), snippet=heading["source_text"]))
    if dist is not None and _machine_read(dist) and len(jdistricts) > 1:
        reasons.append(_reason(
            "DISTRICT_FIELD_INCOMPLETE", "block",
            f"The single district field shows '{dist['normalized_value']}' but the order names {len(jdistricts)} districts.",
            field="district", page=int(dist["source_page"]), snippet=dist["source_text"]))
    page_text = {p["page_number"]: p["text"] for p in pages}
    supported = {}
    for name, f in fields.items():
        if f["origin"] != "extracted" or name in ("budget", "district"):
            continue
        ok = _supported(f["value"], page_text.get(f["source_page"], ""))
        supported[name] = ok
        if not ok:
            reasons.append(_reason("EVIDENCE_NOT_SUPPORTING", "warn",
                                   f"Page {f['source_page']} does not contain the extracted {name} as written.",
                                   field=name, page=int(f["source_page"]), snippet=f["source_text"]))

    # --- duplicates --------------------------------------------------------------------
    canon = rec["canonical_go_id"]
    if canon and re.search(r"-R\d+$", canon):
        reasons.append(_reason("DUPLICATE_CANONICAL_ID", "duplicate", f"Canonical id collision: {canon}."))

    # --- OCR quality ---------------------------------------------------------------------
    if ocr_conf is not None and ocr_conf < 0.8:
        reasons.append(_reason("OCR_LOW_CONFIDENCE", "warn", f"Mean OCR word confidence is {ocr_conf:.2f}."))

    sev = {r["severity"] for r in reasons}
    if "block" in sev and any(r["code"] == "EXTRACTION_NO_TEXT" for r in reasons):
        recommendation = EXTRACTION_FAILED
    elif doc_type == "NON_GO":
        recommendation = BLOCKED_NON_GO
    elif "duplicate" in sev:
        recommendation = DUPLICATE_REVIEW
    elif "block" in sev:
        recommendation = BLOCKED_CONTRADICTION
    elif "missing" in sev:
        recommendation = BLOCKED_MISSING
    elif "warn" in sev:
        recommendation = REVIEW_REQUIRED
    else:
        recommendation = READY

    covered = sum(1 for n in CORE_FIELDS if n in fields and (fields[n]["source_text"] or "").strip())
    core_present = sum(1 for n in CORE_FIELDS if n in fields)
    signals = {
        "routing_outcome": routing_outcome(recommendation),
        "evidence_supported_fields": f"{sum(supported.values())}/{len(supported)}",
        "structural_location": {n: (f["method"].split("@")[-1] if "@" in f["method"] else f["method"]) for n, f in fields.items()},
        "contradictions": [r["code"] for r in reasons if r["severity"] == "block"],
        "ambiguities": [r["code"] for r in reasons if r["severity"] == "warn"],
        "record_completeness": f"{core_present}/{len(CORE_FIELDS)}",
        "jurisdiction_conditions": len(conditions),
        "condition_targets_resolved": f"{sum(1 for c in conditions if c.get('scope_type', 'UNKNOWN') != 'UNKNOWN')}/{len(conditions)}",
        "relationship_confidence_min": min((c.get("relationship_confidence", 0) for c in conditions), default=None),
        "financial_role_resolved": f"{sum(1 for e in fin if e['role_type'] and e['role_type'] != 'UNKNOWN')}/{len(fin)}",
        "evidence_complete_amounts": f"{sum(1 for e in facts if e['details'].get('sentence'))}/{len(fin)}",
        "cross_field_findings": [f["code"] for f in findings],
        "tables_reconstructed": len(understood.get("schedules") or []) + len(understood.get("committees") or []),
        "schedule_checks_passed": "{}/{}".format(
            sum(c["ok"] for s in understood.get("schedules") or [] for c in s["checks"]),
            sum(len(s["checks"]) for s in understood.get("schedules") or [])),
        "amendment_action_identified": bool((understood.get("amendment") or {}).get("actions")),
        "document_type_confidence": doc_conf,
        "ocr_mean_word_confidence": None if ocr_conf is None else round(ocr_conf, 3),
        "core_field_evidence_coverage": f"{covered}/{len(CORE_FIELDS)}",
        "field_extraction_confidence": {n: round(float(f["confidence"]), 3) for n, f in fields.items()},
        "jurisdiction_type": jtype,
        "financial_entries": len(fin),
        "financial_operative_found": any(e["is_operative"] for e in fin),
        "references": len(refs),
        "note": "Separate signals for reviewer context; not a probability of correctness and not an approval decision.",
    }
    return {"record_id": record_id, "document_type": doc_type, "document_type_confidence": doc_conf,
            "recommendation": recommendation, "routing_outcome": routing_outcome(recommendation),
            "reasons": reasons, "signals": signals}


def assess_and_store(conn: sqlite3.Connection, record_id: int, *, actor: str = audit.SYSTEM_ACTOR) -> dict[str, Any]:
    result = assess_record(conn, record_id)
    conn.execute(
        """
        INSERT INTO record_assessments
            (record_id, assessed_at, assessor_version, document_type, document_type_confidence,
             recommendation, reasons, signals, routing_outcome)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (record_id, utcnow(), ASSESSOR_VERSION, result["document_type"], result["document_type_confidence"],
         result["recommendation"], json.dumps(result["reasons"], ensure_ascii=False),
         json.dumps(result["signals"], ensure_ascii=False), result["routing_outcome"]),
    )
    audit.record(conn, action="record.assessed", entity_type="go_record", entity_id=record_id, actor=actor,
                 detail={"recommendation": result["recommendation"], "document_type": result["document_type"],
                         "reason_codes": [r["code"] for r in result["reasons"]], "assessor_version": ASSESSOR_VERSION})
    return result


def latest(conn: sqlite3.Connection, record_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM record_assessments WHERE record_id = ? ORDER BY id DESC LIMIT 1", (record_id,)
    ).fetchone()
    if row is None:
        return None
    return {
        "record_id": record_id, "assessed_at": row["assessed_at"], "assessor_version": row["assessor_version"],
        "document_type": row["document_type"], "document_type_confidence": row["document_type_confidence"],
        "recommendation": row["recommendation"], "reasons": json.loads(row["reasons"]),
        "signals": json.loads(row["signals"]),
    }


def current(conn: sqlite3.Connection, record_id: int) -> dict[str, Any]:
    """Freshly computed assessment (reads current, possibly human-corrected,
    fields). Does not write. Used for gating so a stale stored row can never
    decide eligibility."""
    return assess_record(conn, record_id)


# ---------------------------------------------------------------------------
# BP10 C: the one readiness rule. The queue, the record page, single and bulk
# approval, the command line and publication all read it from here.
# ---------------------------------------------------------------------------
LEVEL_READY, LEVEL_JUDGEMENT, LEVEL_BLOCKED = "ready", "judgement", "blocked"
LEVEL_OVERRIDDEN = "overridden"
LEVEL_LABELS = {LEVEL_READY: "Ready", LEVEL_JUDGEMENT: "Needs judgement", LEVEL_BLOCKED: "Blocked",
                LEVEL_OVERRIDDEN: "Overridden \u2014 Human Exception"}
BLOCKING_SEVERITIES = ("block", "missing", "duplicate")


def blockers_in(a: dict[str, Any]) -> list[dict[str, Any]]:
    """The findings that stop both approval and publication."""
    found: list[dict[str, Any]] = []
    if a["document_type"] not in GO_FAMILY:
        found.append({"code": "DOCUMENT_TYPE", "message": f"document type is {a['document_type']}"})
    found += [{"code": r["code"], "message": r["message"], "field": r.get("field"), "page": r.get("page")}
              for r in a["reasons"] if r["severity"] in BLOCKING_SEVERITIES]
    return found


def warnings_in(a: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"code": r["code"], "message": r["message"], "field": r.get("field"), "page": r.get("page")}
            for r in a["reasons"] if r["severity"] == "warn"]


def readiness(conn: sqlite3.Connection, record_id: int) -> dict[str, Any]:
    """Computed fresh from the record as it stands now; a stored assessment is
    never consulted. Information notes do not count."""
    from . import overrides  # overrides reads assessment

    a = assess_record(conn, record_id)
    blockers, warnings = blockers_in(a), warnings_in(a)
    # BP10 G4b: findings a person with authority has passed on purpose, for the
    # values as they stand now. They are listed, never dropped, and only the
    # selected ones: a blocker that appears later is not covered.
    passed, blockers = overrides.split_blockers(conn, record_id, blockers)
    level = (LEVEL_BLOCKED if blockers else LEVEL_OVERRIDDEN if passed
             else LEVEL_JUDGEMENT if warnings else LEVEL_READY)
    return {"level": level, "label": LEVEL_LABELS[level], "blockers": blockers, "warnings": warnings,
            "overridden": passed, "assessment": a}


def bulk_eligibility(conn: sqlite3.Connection, record_id: int) -> tuple[bool, list[str]]:
    """Record-by-record bulk-approval eligibility. A record is eligible only
    when it is still pending and its fresh assessment is READY_FOR_REVIEW:
    no warning or block of any kind (contradiction, unresolved jurisdiction,
    ambiguous finance, uncertain type, missing evidence, duplicate suspicion).
    Confidence is deliberately not consulted."""
    row = conn.execute("SELECT status FROM go_records WHERE id = ?", (record_id,)).fetchone()
    if row is None:
        return False, ["record not found"]
    if row["status"] != "pending":
        return False, [f"record is already {row['status']}"]
    r = readiness(conn, record_id)
    if r["level"] == LEVEL_READY:
        return True, []
    codes = [x["code"] for x in r["blockers"] + r["overridden"] + r["warnings"]]
    return False, [f"{r['assessment']['recommendation']}: " + "; ".join(codes)]
