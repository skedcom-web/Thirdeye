"""BP04: order-wide sentences, their decision stage, district statements and
conditions linked to the entity they govern.

A condition belongs to what its own clause governs ("... no additional funds
shall be sanctioned FOR X"), not to every district named in the sentence or
paragraph. Where the clause does not say what it governs, the scope is UNKNOWN
and a person decides."""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import patterns as P
from . import structure as S

_NAMES = sorted(list(P.TN_DISTRICTS) + [a.title() for a in P.DISTRICT_ALIASES], key=len, reverse=True)
_NAME = "(?:" + "|".join(re.escape(n) for n in _NAMES) + ")"
_NAME_RE = re.compile(r"\b" + _NAME + r"\b", re.IGNORECASE)
_LIST = _NAME + r"(?:\s*(?:,|and|&)\s*(?:the\s+)?" + _NAME + r")*"

# Stages of a decision, in the words orders use.
ANNOUNCEMENT, PROPOSAL, EXTERNAL_APPROVAL, DECISION, CITATION, BACKGROUND = (
    "announcement", "proposal", "external_approval", "decision", "cited_order", "background")

_ABBREV = r"(?<!\bRs)(?<!\bNo)(?<!\bG\.O)(?<!\bMs)(?<!\bDr)(?<!\bSt)(?<!\bDt)(?<!\bvs)(?<!\b[A-Z])"
_SENT_END = re.compile(
    _ABBREV + r"(?<=[a-z\)\"”’%0-9\-/])\.[\"”]?\s+(?=[A-Z0-9“\"\(])"
    r"|\n\s*(?=[0-9]{1,2}\.\s+[A-Z])|\n\s*(?=ORDER\b)")


@dataclass
class Sentence:
    page: int
    text: str        # whitespace-normalised, complete
    stage: str
    region: str


def _stage(text: str) -> str:
    if len(re.findall(r"[஀-௿]{3,}", text)) >= 4 and len(re.findall(r"[A-Za-z]{4,}", text)) < 8:
        return ANNOUNCEMENT
    if (re.search(r"G\.?\s*[O0]\.?\s*[({\[]?\s*(?:Ms|D|Rt)", text) and re.search(r"dated", text, re.I)
            and not re.search(r"hereby|after\s+careful", text, re.I)):
        return CITATION
    if re.search(r"(?:The\s+)?Government\b[^.]{0,80}?\b(?:have|has|hereby|after\s+careful)\b[^.]{0,160}?"
                 r"\b(?:accord\w*|decided|permit\w*|sanction\w*|order\w*)|\bhereby\s+(?:accord|sanction|permit|order)", text, re.I):
        return DECISION
    if re.search(r"\bCommittee\b[^.]{0,40}?\bproposed\b", text):
        return PROPOSAL
    if re.search(r"Government\s+of\s+India\b[^.]{0,80}?\bapproved", text, re.I):
        return EXTERNAL_APPROVAL
    if re.search(r"\b(?:propos\w+|requested|has\s+(?:also\s+)?stated|have\s+stated|has\s+sent|recommend\w*)\b", text, re.I):
        return PROPOSAL
    if re.search(r"\bAnnouncement\b.{0,60}\b(?:made|under)\b", text):
        return ANNOUNCEMENT
    return BACKGROUND


def sentences(pages, structure: "S.DocumentStructure | None" = None) -> list[Sentence]:
    """Complete sentences of the order's own content (address, signature,
    annexure and Read blocks left out), in reading order."""
    pages = list(pages)
    structure = structure or S.build(pages)
    out: list[Sentence] = []
    for page in pages:
        start = 0
        cuts = [(m.start() + (1 if m.group(0).startswith(".") else 0), m.end()) for m in _SENT_END.finditer(page.text)]
        cuts.append((len(page.text), len(page.text)))
        for end, nxt in cuts:
            raw = page.text[start:end]
            if raw.strip():
                lead = len(raw) - len(raw.lstrip())
                region = structure.region(page.page_number, start + lead)
                if region in (S.HEADER, S.ABSTRACT, S.OPERATIVE):
                    text = re.sub(r"\s+", " ", raw).strip()
                    out.append(Sentence(page.page_number, text, _stage(text), region))
            start = nxt
    # a sentence cut by the page break continues on the next page
    joined: list[Sentence] = []
    for s in out:
        if (joined and s.page == joined[-1].page + 1 and not re.search(r"[.:;\"”]$", joined[-1].text)
                and not re.match(r"[0-9]{1,2}\.\s", s.text)):
            prev = joined.pop()
            text = prev.text + " " + re.sub(r"^\d{1,3}\s+", "", s.text)
            joined.append(Sentence(prev.page, text, _stage(text), prev.region))
        else:
            joined.append(s)
    return joined


def names_in(text: str) -> list[str]:
    found: list[str] = []
    for m in _NAME_RE.finditer(text):
        name = P.normalize_district(m.group(0))
        if name and name not in found:
            found.append(name)
    return found


# ---------------------------------------------------------------------------
# Conditions
# ---------------------------------------------------------------------------
_CUES: tuple[tuple[str, re.Pattern], ...] = (
    ("funding", re.compile(r"\bno\s+(?:additional\s+|extra\s+)?funds?\b|within\s+the\s+(?:funds?|allocation|amount)\s+(?:already\s+)?(?:approved|sanctioned)|without\s+(?:any\s+)?(?:additional|extra)\s+(?:funds?|financial)", re.I)),
    ("approval", re.compile(r"\bratification\b|\bprior\s+(?:approval|concurrence)\b|subject\s+to\s+(?:the\s+)?(?:approval|concurrence|ratification)|based\s+on\s+the\s+approval", re.I)),
    ("eligibility", re.compile(r"\beligib\w+", re.I)),
    ("exclusion", re.compile(r"\bexcept(?:ing)?\b|\bexcluding\b|shall\s+not\s+(?:be\s+)?(?:apply|cover|include)", re.I)),
    ("expansion", re.compile(r"(?:expand|extend)\w*\b[^.]{0,80}?\bother\s+districts?\b|other\s+districts?\b[^.]{0,60}?phased", re.I)),
    ("implementation_phase", re.compile(r"\bin\s+the\s+(?:first|second|third)\s+phase\b|\bin\s+a\s+phased\s+manner\b", re.I)),
    ("reporting", re.compile(r"utili[sz]ation\s+certificate|shall\s+(?:submit|furnish)\s+(?:a\s+)?report", re.I)),
    ("time_limit", re.compile(r"\bwithin\s+(?:a\s+period\s+of\s+)?[0-9]+\s+(?:days|weeks|months|years)\b", re.I)),
    ("procedural", re.compile(r"subject\s+to\s+the\s+(?:following\s+)?conditions?\b|on\s+the\s+condition\s+that", re.I)),
)
_CLAUSE = re.compile(r"\bsubject\s+to\s+the\s+condition\s+that\b|\bprovided\s+that\b|\band\s+(?=ratification\b|no\s|to\s+expand|also\s)|;|\bbut\s+(?=within|no\s|not\s|subject)", re.I)
_GOVERNED = re.compile(r"\b(?:for|including|include|in|except|excluding|excepting|to)\s+(?:the\s+)?(?P<list>" + _LIST + r")(?:\s+Dist\w*)?", re.IGNORECASE)
_ALL_DISTRICTS = re.compile(r"\ball\s+(?:the\s+)?(?:above\s+|said\s+|these\s+)?(?:(?:[0-9]+|two|three|four|five|six|seven|eight|nine|ten)\s+)?(?:identified\s+)?(?:\w+[- ]\w+\s+)?districts\b", re.I)
_INSTITUTION = re.compile(r"\b(?:for|to|by)\s+(?:the\s+)?((?:[A-Z][\w&.'-]*\s+){0,6}(?:Department|Hospital|College|Institution|Corporation|Society|Directorate|Mission))\b")
_BOILERPLATE = re.compile(r"delegated|sanction\s+up\s?to|financial\s+powers", re.I)


def _dependency(clause: str) -> "str | None":
    m = re.search(r"ratification\s+of\s+(?:the\s+)?([A-Z][\w ]{2,40}?)(?=\s+shall|\s+is|\s+for|,|\.|$)", clause)
    if m:
        return f"{m.group(1).strip()} ratification"
    m = re.search(r"(?:approval|concurrence)\s+of\s+(?:the\s+)?([A-Z][\w &-]{2,60}?)(?=\s+shall|\s+is|\s+for|,|\.|$)", clause)
    if m:
        return f"{m.group(1).strip()} approval"
    if re.search(r"availability\s+of\s+funds", clause, re.I):
        return "availability of funds"
    return None


def extract_conditions(sents: list[Sentence], districts: list[str]) -> list[dict]:
    """Conditions stated in the order, each attached only to what it governs."""
    out: list[dict] = []
    seen: set[tuple] = set()
    listed = list(districts)
    for s in sents:
        if s.stage == CITATION or _BOILERPLATE.search(s.text):
            continue
        pieces, last = [], 0
        for m in _CLAUSE.finditer(s.text):
            pieces.append(s.text[last:m.start()])
            last = m.end()
        pieces.append(s.text[last:])
        previous = ""
        for clause in (p.strip(" ,") for p in pieces):
            cues = [name for name, pat in _CUES if pat.search(clause)]
            if not cues:
                previous = clause
                continue
            if "procedural" in cues and len(cues) > 1:
                cues.remove("procedural")
            if "exclusion" in cues and not names_in(clause) and not re.search(r"\bdistricts?\b", clause, re.I):
                cues.remove("exclusion")  # "excluding registration charges" is about cost, not coverage
                if not cues:
                    previous = clause
                    continue
            if "expansion" in cues:  # a later expansion "based on the approval of ..." is one condition about expansion
                cues.insert(0, cues.pop(cues.index("expansion")))
            ctype = cues[0]
            names, scope, applies, method, confidence = [], "UNKNOWN", "unknown", "NO_TARGET_IN_CLAUSE", 0.2
            governed = [n for m in _GOVERNED.finditer(clause) for n in names_in(m.group("list"))]
            added = re.search(r"\bin\s+(?P<list>" + _LIST + r")(?:\s+Dist\w*)?\s+in\s+addition\s+to\b", previous + " " + clause, re.I)
            if ctype == "expansion":
                scope, applies, method, confidence = "PROGRAMME", "districts_not_yet_listed", "EXPANSION_CLAUSE", 0.85
            elif _ALL_DISTRICTS.search(clause):
                names, scope, applies, method, confidence = listed, "ALL_LISTED_DISTRICTS", "district", "ALL_DISTRICTS_STATED", 0.9
            elif governed:
                names = sorted(set(governed), key=governed.index)
                scope = "ALL_LISTED_DISTRICTS" if len(listed) > 1 and set(names) == set(listed) else "SPECIFIC_DISTRICT"
                applies, method = "district", "GOVERNED_PHRASE"
                confidence = 0.75 if ctype == "implementation_phase" else 0.9
            elif ctype == "funding" and added:
                names, scope, applies, method, confidence = names_in(added.group("list")), "SPECIFIC_DISTRICT", "district", "ADDED_IN_ADDITION_TO", 0.75
            elif ctype == "implementation_phase" and names_in(clause):
                names = names_in(clause)
                scope = "ALL_LISTED_DISTRICTS" if len(names) > 1 else "SPECIFIC_DISTRICT"
                applies, method, confidence = "district", "PHASE_OF_LISTED", 0.7
            else:
                inst = _INSTITUTION.search(clause)
                if inst:
                    names, scope, applies, method, confidence = [inst.group(1)], "SPECIFIC_INSTITUTION", "institution", "NAMED_INSTITUTION", 0.6
                elif P.MONEY_NUMERIC.search(clause):
                    scope, applies, method, confidence = "SPECIFIC_AMOUNT", "amount", "AMOUNT_IN_CLAUSE", 0.5
            key = (ctype, scope, tuple(names), s.stage)
            previous = clause
            if key in seen:
                continue
            seen.add(key)
            phase = re.search(r"\b(?:first|second|third)\s+phase\b|phased\s+manner", clause, re.I)
            out.append({
                "condition_id": f"C{len(out) + 1}", "condition_type": ctype, "condition_text": s.text, "clause": clause,
                "condition_subject": applies, "applies_to_type": applies, "applies_to_names": names,
                "districts": names if applies == "district" else [], "scope_type": scope, "scope_evidence": clause,
                "page": s.page, "source_region": s.region, "stage": s.stage,
                "effective_phase": phase.group(0) if phase else None, "dependency": _dependency(clause),
                "extraction_method": method, "extraction_confidence": 0.85, "relationship_confidence": confidence,
                "review_status": "pending",
            })
    return out


def district_statements(sents: list[Sentence]) -> list[dict]:
    """Every list of two or more districts, with the stage at which it is
    stated, so that proposal, approval and decision can be compared."""
    out = []
    for s in sents:
        for m in re.finditer(r"(?P<list>" + _LIST + r")(?:\s+Dist\w*)?", s.text, re.I):
            names = names_in(m.group("list"))
            if len(names) >= 2:
                out.append({"stage": s.stage, "districts": names, "page": s.page, "text": s.text})
    return out
