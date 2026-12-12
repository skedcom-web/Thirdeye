"""BP05: what an order does, to what, and with whom.

Built only from the order's own sentences and reconstructed tables. Every item
carries the page and passage it came from; anything the text does not
establish is left unset or marked unavailable (a previous value that exists
only in a parent order is never reconstructed).
"""

from __future__ import annotations

import re

from . import conditions as C
from . import finance as F
from . import patterns as P
from . import structure as S

REVISION = "understanding-1.1-bp05"

_GAZE = re.compile(r"[஀-௿]")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _ev(page: int, text: str) -> dict:
    return {"page": page, "text": _clean(text)[:700]}


# ---------------------------------------------------------------------------
# Department and section code
# ---------------------------------------------------------------------------
_HEADING = re.compile(r"^(?P<name>[^\n(\[]+?)\s*[(\[](?P<code>[^)\]\n]{1,14})[)\]]\s*DEPARTMENT", re.I)


def split_department(value: str) -> dict:
    """Name and section code, held apart. The printed heading is kept."""
    raw = _clean(value)
    m = _HEADING.match(raw)
    if not m:
        return {"raw": raw, "name": raw, "section_code": None, "section_code_status": "not printed"}
    code = m.group("code").strip()
    if _GAZE.search(code) or not re.search(r"[A-Za-z]", code):
        status = "garbled"
    elif re.search(r"[A-Z]{2,}[.\-](?:1|11|1I|I1)[.\-/]", value):
        status = "suspect (Roman numerals may have been read as digits)"
    else:
        status = "as printed"
    return {"raw": raw, "name": _clean(m.group("name")) + " DEPARTMENT", "section_code": code, "section_code_status": status}


# ---------------------------------------------------------------------------
# Committee and membership tables
# ---------------------------------------------------------------------------
_ROLE = re.compile(r"^(?:co[- ]?)?(?:chair(?:man|person|woman)?|member(?:[\s-]+(?:secretary|convener))?|convener)\b", re.I)


def committees(tables: list[dict]) -> list[dict]:
    out = []
    for t in F.join_continued(tables):
        rows: dict[int, list[dict]] = {}
        for c in t["cells"]:
            rows.setdefault(c["row"], []).append(c)
        members = []
        for _, cells in sorted(rows.items()):
            cells = sorted(cells, key=lambda c: c["col"])
            if len(cells) < 2 or not _ROLE.match(_clean(cells[-1]["text"])):
                continue
            numbered = len(cells) > 2
            serial = re.match(r"(\d{1,2})\b", _clean(cells[0]["text"])) if numbered and not cells[0]["uncertain"] else None
            body = cells[1:-1] if numbered else cells[:-1]
            where = lambda c: {"page": c.get("page", t["page"]), "table": c.get("table_index", t["index"]), "row": c.get("table_row_number", c["row"]), "col": c["col"]}
            members.append({"serial": int(serial.group(1)) if serial else None,
                            # the serial number is judged apart from the office and role
                            "serial_status": "not numbered" if not numbered else ("read" if serial else "uncertain"),
                            "serial_reading": _clean(cells[0]["text"]) if numbered else None,
                            "serial_confidence": cells[0]["confidence"] if numbered else None,
                            "office_confidence": min(c["confidence"] for c in body), "role_confidence": cells[-1]["confidence"],
                            "cells": [where(c) for c in ([cells[0]] if numbered else []) + body + [cells[-1]]],
                            "office": _clean(" ".join(c["text"] for c in body)),
                            "role": _clean(cells[-1]["text"]), "page": cells[-1]["page"],
                            "uncertain": any(c["uncertain"] for c in body + [cells[-1]])})
        if len(members) < 3:
            continue
        # a serial that could not be read is left empty, never filled in by counting
        out.append({"pages": t["pages"], "table_index": t["index"], "members": members,
                    "serials_unread": sum(1 for m in members if m["serial"] is None)})
    return out


# ---------------------------------------------------------------------------
# Amendments
# ---------------------------------------------------------------------------
_ACTIONS = (
    ("substitute", re.compile(r"\bshall\s+be\s+substituted\b|\bfor\s+the\s+(?:words?|figures?|entry|entries)\b.{0,200}?\bread\b", re.I)),
    ("insert", re.compile(r"\bshall\s+be\s+(?:inserted|added)\b|\bis\s+(?:inserted|added)\b", re.I)),
    ("delete", re.compile(r"\bshall\s+be\s+(?:deleted|omitted)\b|\bis\s+(?:deleted|omitted)\b", re.I)),
    ("correct", re.compile(r"\bshall\s+be\s+read\s+as\b|\bmay\s+be\s+read\s+as\b|\bcorrigendum\b", re.I)),
    ("extend", re.compile(r"\b(?:is|are|shall\s+be)\s+extended\b|\bextension\s+of\s+(?:the\s+)?(?:period|time)\b", re.I)),
    ("cancel", re.compile(r"\b(?:is|are|stands?)\s+(?:hereby\s+)?(?:cancelled|rescinded|withdrawn)\b", re.I)),
    ("supersede", re.compile(r"\bin\s+supersession\s+of\b|\b(?:is|are)\s+superseded\b", re.I)),
    ("modify", re.compile(r"\bshall\s+be\s+modified\b|\bis\s+modified\b|\bfollowing\s+modifications?\b|\bamendment\s+is\s+issued\b", re.I)),
)
_TARGET = re.compile(r"\b(table\s*-?\s*[0-9IVX]+|para(?:graph)?\s*-?\s*[0-9]+(?:\s*\([a-z0-9]+\))?|annexure\s*-?\s*[0-9IVX]*|"
                     r"(?:serial|sl\.?)\s*(?:number|no\.?)\s*[0-9]+|clause\s*\(?[a-z0-9]+\)?)", re.I)
_INCLUDING = re.compile(r"\bby\s+including\s+(?:the\s+)?(?P<who>.{5,160}?)\s+as\s+(?:one\s+of\s+)?(?:the\s+|a\s+)?"
                        r"(?P<role>Member(?:\s+(?:Secretary|convener))?|Chair\w*)\s+(?:of|in)\s+(?:the\s+)?(?P<body>[A-Z][\w\s\-]{3,90}?Committee)", re.I)
_FOR_READ = re.compile(r"\bfor\s+the\s+(?:words?|figures?|expression)\s+[\"“'](?P<old>.{1,200}?)[\"”']\s*,?\s*(?:the\s+(?:words?|figures?|expression)\s+)?"
                       r"[\"“'](?P<new>.{1,200}?)[\"”']\s+shall\s+be\s+(?:substituted|read)", re.I)
_EFFECTIVE = re.compile(r"\b(?:with\s+effect\s+from|w\.e\.f\.?|effective\s+from)\s+([0-9]{1,2}[./-][0-9]{1,2}[./-](?:19|20)[0-9]{2})", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z]", "", re.sub(r"\([A-Z]{2,8}\)", "", s).lower())


def amendment(pages, structure, references, doc_is_amendment: bool, committee_tables: list[dict]) -> dict | None:
    """The change this order itself makes, kept apart from the parent order's
    context. None when the order changes no earlier order."""
    text = [(p.page_number, p.text) for p in pages]
    operative = []
    for page, body in text:
        content = "".join(ch for i, ch in enumerate(body) if structure.region(page, i) == S.OPERATIVE)
        if content:
            operative.append((page, content))
    found = []
    for page, content in operative:
        flat = _clean(content)
        for action, pattern in _ACTIONS:
            m = pattern.search(flat)
            if not m:
                continue
            left = max((e.end() for e in re.finditer(r"(?<=[a-z\)\-:])[.]\s+|:-\s*", flat[:m.start()])), default=0)
            right = re.search(r"[.](?:\s|$)|:-", flat[m.end():])
            sentence = flat[left: m.end() + (right.end() if right else 200)]
            target = _TARGET.search(sentence)
            entry = {"action": action, "target": _clean(target.group(1)) if target else None, **_ev(page, sentence),
                     "previous_value": None, "previous_value_status": "not available: held only in the earlier order"}
            exact = _FOR_READ.search(sentence)
            if exact:
                entry.update(previous_value=exact.group("old"), previous_value_status="stated in this order",
                             new_value=exact.group("new"))
            found.append(entry)
    parent = next((r for r in references if r.relation_type in ("amends", "corrects", "supersedes")), None)
    if not found and not (doc_is_amendment and parent):
        return None
    if not (doc_is_amendment or parent):
        return None  # "shall be read" inside an ordinary order is not an amendment
    change = None
    for page, content in operative:
        m = _INCLUDING.search(_clean(content))
        if m:
            who, body = _clean(m.group("who")), _clean(m.group("body"))
            change = {"change": "include", "subject": who, "role": m.group("role").capitalize(), "body": body,
                      "summary": f"Include the {who} as {m.group('role').capitalize()} of the {body}",
                      **_ev(page, _clean(content)[max(0, m.start() - 220): m.end() + 20])}
            for t in committee_tables:
                for member in t["members"]:
                    member["added_by_this_order"] = _norm(who)[:24] in _norm(member["office"]) and bool(_norm(who))
            break
    effective = next((m.group(1) for _, content in operative for m in [_EFFECTIVE.search(content)] if m), None)
    unresolved = []
    if parent is None:
        unresolved.append("the order being changed could not be identified")
    if not found:
        unresolved.append("the exact change (insert, replace, delete) is not stated in a recognised form")
    if found and not any(a["previous_value"] for a in found):
        unresolved.append("the previous wording is not reproduced in this order")
    return {"parent": None if parent is None else {"number": parent.ref_number, "series": parent.ref_series,
                                                   "department": parent.ref_department, "date": parent.ref_date,
                                                   "page": parent.page, "evidence": _clean(parent.text)[:300]},
            "relation": parent.relation_type if parent else None, "actions": found, "stated_change": change,
            "effective_date": effective, "unresolved": unresolved}


def reference_uses(pages, structure, references) -> list[dict]:
    """How the operative text uses each cited order. A Read-block listing on
    its own is not a relationship beyond citation."""
    sentences = C.sentences(list(pages), structure)
    order_of_read = sorted((r for r in references if r.region == S.REFERENCES), key=lambda r: (r.page, r.text.find(f".{r.ref_number}")))
    ordinals = ("first", "second", "third", "fourth", "fifth", "sixth")
    out = []
    for i, r in enumerate(references):
        rank = next((ordinals[k] for k, x in enumerate(order_of_read[:6]) if x is r), None)
        hits = [s for s in sentences if s.region == S.OPERATIVE and (
            re.search(rf"No\.?\s*{r.ref_number}\b", s.text) or (rank and re.search(rf"Government\s+Order\s+{rank}\s+read", s.text, re.I)))]
        if r.relation_type in ("amends", "corrects", "supersedes"):
            use = {"amends": "amended by this order", "corrects": "corrected by this order", "supersedes": "superseded by this order"}[r.relation_type]
        elif any(re.search(r"deleg|powers?\b|sanction\s+up\s?to", s.text, re.I) for s in hits):
            use = "cited as authority for a delegated power"
        elif any(re.search(r"orders?\s+(?:have|has|were|was)\s+(?:been\s+)?issued|sanction\w*|accord\w*|permi\w+", s.text, re.I) for s in hits):
            use = "cited as an earlier action"
        elif hits:
            use = "mentioned in the order"
        else:
            use = "listed for reference; the order text does not say how it is used"
        out.append({"number": r.ref_number, "date": r.ref_date, "use": use, "relationship": r.relationship_type,
                    **(_ev(hits[0].page, hits[0].text) if hits else _ev(r.page, r.text))})
    return out


# ---------------------------------------------------------------------------
# Schemes, programmes, missions, organisations
# ---------------------------------------------------------------------------
_WORD = r"(?:[A-Z][A-Za-z'’.\-]*|\([A-Za-z]+\))"
_JOIN = r"(?:\s+(?:of|and|for|the)\b)?"
_NAMED = re.compile(rf"\b(?P<name>(?:{_WORD}{_JOIN}\s+){{1,9}}(?:Scheme|Mission|Yojana|Thittam|Project|Programme|Corporation(?:\s+Limited)?|Committee|Society))\b"
                    r"(?P<suffix>-Tamil\s+Nadu)?")
_NOISE_LEAD = re.compile(r"^(?:.*\bABSTRACT\s+|From\s+(?:the\s+)?|(?:Grants[- ]in[- ])?Aid\s+for\s+|Current\s+|Packages\s+for\s+|"
                         r"FMR\s+Code\s+|[A-Z]{2,3}\s+(?=[A-Z][a-z]))")
_LEAD = re.compile(r"^(?:(?:The|In|A|An|Under|Implementation|Establishment|Continuation|Strengthening|Sanction|Constitution|Managing|Director|"
                   r"Mission Director|Project Director|Announcement|Orders|Amendment|Government|Administrative|Member|Secretary)\s+(?:of\s+|for\s+|the\s+)?)+", re.I)
_TYPES = (("committee", r"Committee$"), ("organisation", r"Corporation(?:\s+Limited)?$|Society$"), ("project", r"Project$"),
          ("mission", r"Mission$"), ("programme", r"Programme$"), ("scheme", r"Scheme$|Yojana$|Thittam$"))
_GENERIC = re.compile(r"^(?:(?:this|the|a|said|above|centrally sponsored(?: plan)?|state|national|programme|scheme)\s*)*"
                      r"(?:scheme|mission|programme|project|committee|society|corporation)$", re.I)
_ACTIVITY = re.compile(r"(?:implementation\s+of|under)\s+(?P<name>(?:[A-Z][A-Za-z\-]+\s+){0,5}[A-Z][A-Za-z\-]+)"
                       r"(?=\s*(?:\(\d+\))?\s*,?\s+(?:a\s+Centrally|during|a\s+programme))")
_EXECUTES = re.compile(r"\b(?P<who>(?:Mission Director|Project Director|Managing Director|Director|Commissioner|Dean)[^.;]{0,90}?)"
                       r"\s+(?:is|are)\s+(?:also\s+)?(?P<what>authori[sz]ed|directed|permitted)\b")


class _Part:
    def __init__(self, name: str, start: int, end: int) -> None:
        self.name, self.start, self._end = name, start, end

    def end(self) -> int:
        return self._end


def _parts(m) -> list[_Part]:
    """"X Committee and Y Committee" names two committees."""
    name = m.group("name")
    split = re.match(r"(?P<a>.+?Committee)\s+and\s+(?P<b>.+Committee)$", name)
    if not split:
        return [_Part(name, m.start("name"), m.end())]
    return [_Part(split.group("a"), m.start("name"), m.start("name") + split.end("a")),
            _Part(split.group("b"), m.start("name") + split.start("b"), m.end())]


def _entity_type(name: str) -> str:
    return next(kind for kind, pattern in _TYPES if re.search(pattern, name, re.I))


def district_stages(pages, structure, jurisdiction) -> list[dict]:
    """Which districts an earlier approval named and which the decision adds,
    with the conditions on each. Empty unless the order reports an approval."""
    statements = C.district_statements(C.sentences(list(pages), structure))
    approval = next((s for s in statements if s["stage"] == C.EXTERNAL_APPROVAL), None)
    decision = next((s for s in statements if s["stage"] == C.DECISION), None)
    if not approval or not decision or jurisdiction is None:
        return []
    out = []
    for district in decision["districts"]:
        conditions = [c for c in jurisdiction.conditions if district in c.get("districts", [])
                      and c.get("condition_type") in ("funding", "approval") and c.get("stage") == C.DECISION]
        approved = district in approval["districts"]
        out.append({"district": district, "in_earlier_approval": approved, "approval_page": approval["page"],
                    "approval_text": approval["text"][:500], "decision_page": decision["page"],
                    "conditions": [{"type": c["condition_type"], "text": c.get("clause") or c["condition_text"],
                                    "dependency": c.get("dependency"), "page": c["page"]} for c in conditions],
                    "status": "covered by the earlier approval" if approved and not conditions else
                    ("covered by the earlier approval, with conditions" if approved else
                     "added by this decision, with conditions" if conditions else "added by this decision")})
    return out


def entities(pages, structure, offices: list[str] | None = None, change: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Named things and the relationships a sentence actually states."""
    found: dict[str, dict] = {}
    relations: list[dict] = []
    sentences = [s for s in C.sentences(list(pages), structure)]

    def keep(name: str, page: int, text: str, region: str) -> str | None:
        name = _NOISE_LEAD.sub("", _clean(name).strip(" .,-"))
        while True:
            shorter = _LEAD.sub("", name)
            if shorter == name:
                break
            name = shorter
        if not name or _GENERIC.match(name) or " " not in name:
            return None
        key = _norm(name)
        if key not in found:
            found[key] = {"name": name, "type": _entity_type(name), "mentions": 0, "in_abstract": False, **_ev(page, text)}
        found[key]["mentions"] += 1
        found[key]["in_abstract"] |= region == S.ABSTRACT
        return found[key]["name"]

    def relate(subject, predicate, obj, sentence):
        if subject and obj and subject != obj and not any(
                r["subject"] == subject and r["predicate"] == predicate and r["object"] == obj for r in relations):
            relations.append({"subject": subject, "predicate": predicate, "object": obj, **_ev(sentence.page, sentence.text)})

    for s in sentences:
        names = []
        for m in [p for found_name in _NAMED.finditer(s.text) for p in _parts(found_name)]:
            if re.match(r"\s*,?\s*Director\b", s.text[m.end():]):
                continue  # part of an official's title
            name = keep(m.name, s.page, s.text, s.region)
            if name:
                names.append((m.start, m.end(), name))
        for i, (start, end, name) in enumerate(names[:-1]):
            next_start, _, other = names[i + 1]
            between = s.text[end:max(end, next_start + len(names[i + 1][2]) - len(other))]
            if re.search(r"^\W*(?:is\s+)?integrated\s+with\b", between, re.I):
                relate(name, "integrated with", other, s)
        for i, (start, end, name) in enumerate(names):
            tail = s.text[end:end + 60]
            m = re.match(r"\W*integrated\s+with\s+(?P<o>(?:[A-Z][A-Za-z\-]+\s+){1,9}(?:Yojana|Scheme|Thittam|Mission))", tail)
            if m:
                relate(name, "integrated with", keep(m.group("o"), s.page, s.text, s.region), s)
            if _entity_type(name) == "committee":
                m = re.search(r"Committee\s+(?:for|of)\s+(?:the\s+)?(?:continuation\s+of\s+|implementation\s+of\s+)?", s.text[start:])
                target = next((n for st, _, n in names if m and st >= start + m.end() - 2), None)
                if target:
                    relate(name, "committee for", target, s)
        activity = _ACTIVITY.search(s.text)
        mission = next((n for _, _, n in names if _entity_type(n) == "mission"), None)
        if activity and not _NAMED.search(activity.group("name")):
            key = _norm(activity.group("name"))
            found.setdefault(key, {"name": _clean(activity.group("name")), "type": "activity or component", "mentions": 0,
                                   "in_abstract": s.region == S.ABSTRACT, **_ev(s.page, s.text)})
            found[key]["mentions"] += 1
            if mission:
                relate(found[key]["name"], "activity under", mission, s)
        for m in _EXECUTES.finditer(s.text):
            office = _clean(m.group("who"))
            relations.append({"subject": office, "predicate": f"{m.group('what')} by this order", "object": None, **_ev(s.page, s.text)})
    # a name printed with and without its last words is one entity
    for key in sorted(found, key=len):
        longer = next((k for k in found if k != key and k.startswith(key) and found[k]["type"] == found[key]["type"]), None)
        if longer:
            found[longer]["mentions"] += found[key]["mentions"]
            found[longer]["in_abstract"] |= found[key]["in_abstract"]
            del found[key]
    offices = offices or []
    stated = (change or {}).get("stated_change")
    for key, entity in found.items():
        inside = [o for o in offices if key in _norm(o)]
        if stated and key in _norm(stated["subject"]):
            entity["role"] = "its officer is added to the committee by this order"
        elif stated and key == _norm(stated["body"]):
            entity["role"] = "the committee this order changes"
        elif inside and not entity["in_abstract"] and entity["type"] in ("mission", "project", "organisation"):
            entity["role"] = "named in a committee member's office"
        elif stated and entity["type"] == "committee" and entity["in_abstract"]:
            entity["role"] = "named in the title; not the committee this order changes"
    for r in relations:
        if r["predicate"] == "integrated with":
            for name, role in ((r["subject"], "primary scheme"), (r["object"], "integrated scheme")):
                if _norm(name) in found:
                    found[_norm(name)].setdefault("role", role)
    if stated:
        who = re.search(r"request\s+of\s+(?:the\s+)?(?P<who>[A-Z][^.]{5,90}?)\s+in\s+the\s+letter", stated["text"])
        if who:
            for key, entity in found.items():
                if key in _norm(who.group("who")):
                    entity["role"] = "its officer requested this change" + (" and is a committee member" if any(key in _norm(o) for o in offices) else "")
            relations.append({"subject": _clean(who.group("who")), "predicate": "requested this change to", "object": stated["body"],
                              "page": stated["page"], "text": stated["text"]})
        relations.append({"subject": stated["subject"], "predicate": f"added as {stated['role']} of", "object": stated["body"],
                          "page": stated["page"], "text": stated["text"]})
    unique = {(r["subject"], r["predicate"], r["object"]): r for r in relations}
    return sorted(found.values(), key=lambda e: (not e["in_abstract"], -e["mentions"])), list(unique.values())


_DOING = re.compile(r"\b(implementation|establishment|strengthening|procurement|engagement|conduct|upgradation)\s+of\s+(?:the\s+)?", re.I)


def concise_programme(value: str) -> str:
    """The activity inside a long abstract segment; the segment stays in the
    subject and evidence. A purchase or engagement keeps its verb."""
    text = _clean(value)
    verbs = list(_DOING.finditer(text))
    if len(text) <= 60 or not verbs:
        return text
    first = verbs[0]
    m = re.match(r"(?P<n>[A-Z0-9“\"][^,.;]{2,80}?)(?=\s*(?:[,;.]|$|\bin\b|\bat\b|\bunder\b|\bduring\b|\bfor\b|\bthrough\b|\bwith\b))",
                 text[first.end():].replace("“", "").replace("”", ""))
    if not m or (len(verbs) > 1 and first.group(1).lower() == "upgradation"):
        return text  # two activities, or no clear object: keep the whole phrase
    name = m.group("n").strip()
    rest = text[first.end():].replace("“", "").replace("”", "")[m.end():]
    named = re.match(r"\s+under\s+(?P<t>(?:[A-Z][A-Za-z\-]+\s+){1,4}(?:Thittam|Programme))\b", rest)
    if named:
        name = f"{name} under {named.group('t')}"  # the named programme it belongs to
    if first.group(1).lower() in ("procurement", "engagement", "upgradation"):
        return f"{first.group(1).capitalize()} of {name}"
    return name


# ---------------------------------------------------------------------------
# Operative action
# ---------------------------------------------------------------------------
_PREAMBLE = re.compile(r"^.*?\bGovernment\b.{0,200}?\b(?=(?:have\s+decided|have\s+accorded|accord\b|hereby|decided\s+to|order\b|permit))", re.I)
_VERBS = ("sanction", "release", "permit", "include", "constitute", "engage", "establish", "procure", "implement", "substitute", "extend")


def operative_action(pages, structure, change: dict | None, financial_years: dict) -> dict | None:
    """The sentence in which the Government decides, without its preamble."""
    if change and change.get("stated_change"):
        c = change["stated_change"]
        parent = change.get("parent")
        where = ""
        action = change["actions"][0] if change["actions"] else None
        if parent and action:
            where = (f" ({action['action']}s {action['target'] or 'the text'} of G.O.({parent['series'] or ''}) "
                     f"No.{parent['number']})")
        return {"text": c["summary"] + where, "actions": ["include"], "authority": F.STATE, "page": c["page"],
                "evidence": c["text"], **financial_years}
    sentences = C.sentences(list(pages), structure)
    decisions = [i for i, s in enumerate(sentences) if s.stage == C.DECISION
                 and re.search(r"decided|accord|permi|sanction|order", s.text, re.I)]
    if not decisions:
        return None
    # an earlier order recounted ("... read above, the Government have sanctioned") is not this decision
    def strength(i):
        t = sentences[i].text
        deciding = bool(re.search(r"decided|hereby|after\s+careful|accordingly", t, re.I))
        acting = bool(re.search(r"sanction|permi|accord|release", t, re.I))
        recounted = bool(re.search(r"read\s+above", t, re.I)) and not deciding
        return (not recounted, deciding, acting)
    i = max(decisions, key=lambda k: (strength(k), -k))
    s = sentences[i]
    text = s.text
    if re.search(r"(?:as\s+follows|following\s+orders?)\W*[a-z0-9.)]{0,4}\s*$", text, re.I) and i + 1 < len(sentences):
        text = f"{text} {sentences[i + 1].text}"
    body = _clean(_PREAMBLE.sub("", re.sub(r"^\d{1,2}\s*\.\s*", "", text)))
    body = re.sub(r"\(\s*Rupees\b[^)]{0,220}\)", "", body)
    body = re.sub(r"\s+(?:and\s+)?order\s+accordingly\.?$", "", body)
    body = re.sub(r"\s+[a-z]\.$", "", body)
    if re.match(r"(?:have|has|accord|hereby|order|permit|decided)\b", body, re.I):
        body = "The Government " + body
    main = re.split(r"\bsubject\s+to\b|\bprovided\s+that\b", body, maxsplit=1, flags=re.I)[0]
    verbs = [v for v in _VERBS if re.search(rf"\b{v}\w*", main, re.I)]
    return {"text": _clean(body)[:600], "actions": verbs, "authority": F.STATE, "page": s.page, "evidence": s.text[:900],
            **financial_years}


def years_of(financials) -> dict:
    """Financial and arrears year of the operative amount, when its passage
    states them."""
    op = next((e for e in financials if e.is_operative), None)
    d = op.details if op else {}
    return {k: d[k] for k in ("financial_year", "arrears_year") if d.get(k)}


def schedules(tables: list[dict], financials) -> list[dict]:
    out = [s for s in (F.read_schedule(t) for t in F.join_continued(tables)) if s]
    operative = {int(e.amount_rupees) for e in financials if e.is_operative}
    for s in out:
        total = list((s["grand_total"] or {}).values())
        s["matches_operative_amount"] = bool(operative & set(total)) if operative and total else None
    return out


def analyse(pages, structure, *, tables: list[dict], references, financials, department: str | None,
            doc_is_amendment: bool, jurisdiction=None) -> dict:
    found = committees(tables)
    change = amendment(pages, structure, references, doc_is_amendment, found)
    tabled = schedules(tables, financials)
    F.mark_schedule(financials, tabled)
    named, relations = entities(pages, structure, [m["office"] for t in found for m in t["members"]], change)
    return {
        "revision": REVISION,
        "department": split_department(department) if department else None,
        "operative_action": operative_action(pages, structure, change, years_of(financials)),
        "amendment": change,
        "reference_uses": reference_uses(pages, structure, references),
        "entities": named[:25],
        "relationships": relations[:30],
        "committees": found,
        "district_stages": district_stages(pages, structure, jurisdiction),
        "schedules": tabled,
    }
