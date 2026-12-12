"""BP04: relationships between financial facts, and reconciliation findings.

Nothing is corrected or rounded: two different source figures stay two
figures, and the difference is stated with both passages."""

from __future__ import annotations

import itertools
import re

from . import finance as F
from . import semantics as SEM

WITHIN = "WITHIN_APPROVED_ALLOCATION"
DERIVED = "DERIVED_FROM_UNIT_RATE"
COMPONENT = "COMPONENT_OF_TOTAL"
SHARE = "MATCHING_SHARE_OF"
RELEASED_AGAINST = "RELEASED_AGAINST"
REVISED_FROM = "REVISED_FROM"
LIMIT = "DELEGATED_LIMIT_FOR"
REFERENCE_ONLY = "REFERENCE_ONLY"
HISTORICAL = "HISTORICAL_AMOUNT"
UNRESOLVED = "UNRESOLVED_RELATIONSHIP"
PROVIDES = "ADDITIONAL_PROVISION_FOR"
RESTATES = "RESTATES"
SAME_FIGURE = "SAME_FIGURE_AS"

# "Rs.213-12" or "Rs.5.67. lakh": a figure the OCR has visibly broken.
_DAMAGED = re.compile(r"(?:Rs\.?|₹)\s*[0-9]+-[0-9]{2}\b|(?:Rs\.?|₹)\s*[0-9][0-9,]*\.[0-9]+\.\s*(?:lakh|crore)", re.I)


def _rel(kind: str, other: "str | None", note: str) -> dict:
    return {"type": kind, "other": other, "note": note}


def link(entries: list) -> list:
    """Assigns ids F1.. and records relationships in each entry's details."""
    for i, e in enumerate(entries, start=1):
        e.details["fact_id"] = f"F{i}"
        e.details["relationships"] = []
    fid = lambda e: e.details["fact_id"]
    add = lambda e, r: r in e.details["relationships"] or e.details["relationships"].append(r)
    current = [e for e in entries if e.details.get("current_order", True)]
    units = [e for e in current if e.role_type in (SEM.UNIT, SEM.PER_BENEFICIARY)]
    quantities = {q["value"] for e in entries for q in e.details.get("quantities", [])}
    # only an estimate can be "derived" from a rate; a rounded announcement is not
    for t in (e for e in current if e.role_type == SEM.ESTIMATED and not e.details.get("contextual") and e.amount_rupees):
        for u in units:
            for q in quantities:
                if u.amount_rupees and q > 1 and abs(u.amount_rupees * q - t.amount_rupees) <= 0.0001 * t.amount_rupees:
                    add(t, _rel(DERIVED, fid(u), f"{u.amount_rupees:,.0f} x {q:,.0f} = {u.amount_rupees * q:,.0f}"))
    for e in entries:
        if e.role_type == SEM.DELEGATED:
            add(e, _rel(LIMIT, None, "a sanctioning limit, not an allocation of this order"))
        elif e.role_type == SEM.REFERENCE:
            add(e, _rel(HISTORICAL if e.details.get("cited_go") else REFERENCE_ONLY, None, "amount quoted from an earlier order"))
    # components that add up to a stated total (same order, distinct values)
    values = sorted({round(e.amount_rupees, 2): e for e in current
                     if e.amount_rupees and e.role_type in (SEM.SANCTIONED, SEM.APPROVED, SEM.OTHER, SEM.PROPOSED)
                    and not e.details.get("accounting")}.items(),
                    key=lambda kv: kv[0], reverse=True)
    for total_value, total in values:
        rest = [(v, e) for v, e in values if v < total_value][:12]
        for size in (2, 3):
            hit = next((c for c in itertools.combinations(rest, size)
                        if abs(sum(v for v, _ in c) - total_value) <= 0.0005 * total_value), None)
            if hit:
                for _, part in hit:
                    add(part, _rel(COMPONENT, fid(total), "parts add up to the stated total"))
                break
    operative = next((e for e in entries if e.is_operative), None)
    for part in (e for e in entries if e.details.get("accounting")):
        a = part.details["accounting"]
        add(part, _rel(COMPONENT, fid(operative) if operative else None,
                       f"accounting head {a['position']} of {a['count']} under the schedule total {a['schedule_total']:,.0f}"
                       + (", which the heads add up to" if a["rows_add_up"] else ", which the heads as read do not add up to")))
    _shares(entries, add, fid)
    for r in (e for e in current if e.role_type == SEM.REVISED):
        base = next((e for e in current if e.is_operative), None) or next(
            (e for e in current if e.role_type in (SEM.SANCTIONED, SEM.APPROVED) and e.amount_rupees != r.amount_rupees), None)
        if base is not None and r.details.get("event") == F.ADDITIONAL:
            add(r, _rel(PROVIDES, fid(base), "additional funds to be provided; this does not replace the sanctioned amount"))
        else:
            add(r, _rel(REVISED_FROM if base else UNRESOLVED, fid(base) if base else None, "revised figure"))
    _restatements(entries, add, fid)
    approved = [e for e in current if e.role_type == SEM.APPROVED]
    for est in (e for e in current if e.role_type == SEM.ESTIMATED and not e.details.get("contextual")):
        other = next((a for a in approved if a.amount_rupees != est.amount_rupees
                      and a.details.get("share") == est.details.get("share")), None)
        if other:
            add(est, _rel(UNRESOLVED, fid(other),
                          f"estimate and approved allocation differ by {abs(est.amount_rupees - other.amount_rupees):,.0f}"))
    return entries


def _shares(entries, add, fid) -> None:
    """A State share and the Central share it matches (40:60 unless stated)."""
    state = [e for e in entries if e.details.get("share") == "state" and e.amount_rupees]
    central = [e for e in entries if e.details.get("share") == "central" and e.amount_rupees]
    for s in state:
        sp = s.details.get("share_percent", 40)
        if not 0 < sp < 100:
            continue
        wanted = s.amount_rupees * (100 - sp) / sp
        matches = [c for c in central if abs(c.amount_rupees - wanted) <= 0.0005 * wanted
                   and c.details.get("tranche") in (None, s.details.get("tranche"), c.details.get("tranche") if s.details.get("tranche") is None else None)]
        if not matches:
            continue
        # prefer the occurrence in the same sentence, then on the same page
        match = next((c for c in matches if c.details.get("sentence") == s.details.get("sentence")),
                     next((c for c in matches if c.page == s.page), matches[0]))
        add(s, _rel(SHARE, fid(match),
                    f"{sp}:{100 - sp} State to Central; {match.amount_rupees:,.0f} x {sp}/{100 - sp} = "
                    f"{match.amount_rupees * sp / (100 - sp):,.2f}"))


def _restatements(entries, add, fid) -> None:
    """The same figure appearing again: kept, and linked to its first passage."""
    seen: list = []
    for e in entries:
        key = (e.amount_rupees, e.details.get("share"), e.details.get("tranche"))
        first = next((x for x, k in seen if k[0] == key[0] and k[1] in (None, key[1] if k[1] else None, key[1])
                      and (k[2] is None or key[2] is None or k[2] == key[2])), None)
        if first is None:
            seen.append((e, key))
            continue
        # what an occurrence does not say itself is pointed to, never copied onto it
        if first.details.get("tranche") and not e.details.get("tranche"):
            e.details["tranche_from"] = {"fact": fid(first), "tranche": first.details["tranche"]}
        if first.details.get("cited_instrument") and not e.details.get("cited_instrument"):
            e.details["source_from"] = {"fact": fid(first), "instrument": first.details["cited_instrument"],
                                        "text": first.details.get("cited_instrument_text", "")}
        same = first.details.get("event") == e.details.get("event")
        add(e, _rel(RESTATES if same else SAME_FIGURE, fid(first),
                    "the same event stated again" if same else
                    f"same figure, different passage role ({e.details.get('event') or 'not stated'} "
                    f"against {first.details.get('event') or 'not stated'})"))


def _evidence(e: dict) -> dict:
    return {"page": e["source_page"], "text": e["details"].get("sentence") or e["source_text"], "fact": e["details"].get("fact_id")}


def findings(entries: list[dict], conditions: list[dict], page_texts: dict[int, str], statements: list[dict]) -> list[dict]:
    """entries: stored financial rows with decoded `details`."""
    out: list[dict] = []

    def add(code, severity, message, evidence, field="budget", relationship=None):
        out.append({"code": code, "severity": severity, "field": field, "relationship": relationship,
                    "page": evidence[0]["page"] if evidence else None, "snippet": evidence[0]["text"] if evidence else None,
                    "evidence": evidence, "message": message})

    current = [e for e in entries if e["details"].get("current_order", True)]
    approved = [e for e in current if e["role_type"] == SEM.APPROVED]
    estimates = [e for e in current if e["role_type"] == SEM.ESTIMATED and not e["details"].get("contextual")]
    pairs = [(a, e) for a in approved for e in estimates if a["details"].get("share") == e["details"].get("share")]
    if pairs:
        a, b = max(pairs, key=lambda p: float(p[1]["amount_rupees"]))
        diff = float(b["amount_rupees"]) - float(a["amount_rupees"])
        if diff and abs(diff) <= 0.05 * float(a["amount_rupees"]):
            add("ESTIMATE_DIFFERS_FROM_ALLOCATION", "warn",
                f"Approved allocation {float(a['amount_rupees']):,.0f} and estimated expenditure {float(b['amount_rupees']):,.0f} "
                f"differ by {abs(diff):,.0f}. Both are kept as stated.", [_evidence(a), _evidence(b)],
                relationship="allocation vs estimate")
        elif diff > 0:
            add("ESTIMATE_EXCEEDS_ALLOCATION", "warn", f"Estimated expenditure exceeds the approved allocation by {diff:,.0f}.",
                [_evidence(a), _evidence(b)], relationship="allocation vs estimate")
    for c in conditions:
        if c.get("condition_type") == "funding" and c.get("scope_type") == "SPECIFIC_DISTRICT":
            add("DISTRICT_ADDED_WITHOUT_FUNDS", "warn", f"{', '.join(c['districts'])} is included without additional funds.",
                [{"page": c["page"], "text": c["condition_text"]}] + ([_evidence(approved[0])] if approved else []),
                field="district", relationship="district inclusion vs funding")
            break
    for c in conditions:
        if (c.get("dependency") and c.get("condition_type") == "approval" and c.get("scope_type") == "SPECIFIC_DISTRICT"
                and c.get("stage") == "decision"):
            add("JURISDICTION_DEPENDS_ON_APPROVAL", "warn",
                f"Inclusion of {', '.join(c['districts'])} depends on {c['dependency']}, which this order does not show as obtained.",
                [{"page": c["page"], "text": c["condition_text"]}], field="district", relationship="inclusion vs dependency")
            break
    unresolved = [c for c in conditions if c.get("scope_type") == "UNKNOWN"]
    if unresolved:
        add("CONDITION_SCOPE_UNRESOLVED", "warn", "The order states a condition but not what it applies to.",
            [{"page": c["page"], "text": c["condition_text"]} for c in unresolved[:2]], field="district")
    for e in entries:
        if e["is_operative"] and e["role_type"] in (SEM.DELEGATED, SEM.REFERENCE, SEM.UNIT, SEM.PER_BENEFICIARY, SEM.SALARY):
            add("NON_ALLOCATION_PROMOTED", "block",
                f"A {e['role_type'].lower().replace('_', ' ')} is marked as the operative amount.", [_evidence(e)])
    damaged = [{"page": page, "text": re.sub(r"\s+", " ", text[max(0, m.start() - 80): m.end() + 80]).strip()}
               for page, text in page_texts.items() for m in _DAMAGED.finditer(text)]
    if damaged:
        add("TABLE_AMOUNT_UNCERTAIN", "warn", "A table amount is damaged by OCR; check it on the page.", damaged[:3])
    by_stage: dict[str, set] = {}
    for st in statements:
        by_stage.setdefault(st["stage"], set()).update(st["districts"])
    decided = by_stage.get("decision")
    for stage in ("external_approval", "proposal", "announcement"):
        other = by_stage.get(stage)
        if decided and other and other != decided:
            ev = [next(s for s in statements if s["stage"] == "decision"), next(s for s in statements if s["stage"] == stage)]
            add("DIFFERENT_SCOPE_BETWEEN_STAGES", "info",
                f"The {stage.replace('_', ' ')} names {len(other)} districts and the decision {len(decided)}; "
                "different stages, not a contradiction.",
                [{"page": s["page"], "text": s["text"]} for s in ev], field="district", relationship=f"{stage} vs decision")
            break
    return out
