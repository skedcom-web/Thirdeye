"""Structured, region-aware extraction of jurisdiction, finance and cited GOs (BP02).

Every result carries page, evidence snippet and the page region it came from.
Nothing here invents a value: an order whose applicability or operative
amount the text does not establish is reported UNKNOWN / without an operative
amount, for a human to decide.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import conditions as C
from . import finance as F
from . import patterns as P
from . import structure as S

STATEWIDE = "STATEWIDE"
SINGLE = "SINGLE_DISTRICT"
MULTI = "MULTI_DISTRICT"
UNKNOWN = "UNKNOWN"
NOT_APPLICABLE = "NOT_APPLICABLE"

WINDOW = 110


def _snip(text: str, start: int, end: int, pad: int = WINDOW) -> str:
    return re.sub(r"\s+", " ", text[max(0, start - pad // 2): min(len(text), end + pad)]).strip()


# ---------------------------------------------------------------------------
# Jurisdiction
# ---------------------------------------------------------------------------
@dataclass
class DistrictMention:
    district: str
    page: int
    text: str
    region: str


@dataclass
class Jurisdiction:
    jurisdiction_type: str
    districts: list[DistrictMention] = field(default_factory=list)
    evidence_page: int | None = None
    evidence_text: str | None = None
    evidence_region: str | None = None
    confidence: float = 0.0
    method: str = ""
    suppressed: list[DistrictMention] = field(default_factory=list)  # address/institution mentions, kept for review
    conditions: list[dict] = field(default_factory=list)  # BP03: conditional inclusion / exclusion / phasing


_NAMES = sorted(list(P.TN_DISTRICTS) + [a.title() for a in P.DISTRICT_ALIASES], key=len, reverse=True)
_NAME = "(?:" + "|".join(re.escape(n) for n in _NAMES) + ")"
# "Dharmapuri, Villupuram and Ariyalur Districts" / "Ramanathapuram and Virudhunagar Districts"
_LIST_THEN_DISTRICTS = re.compile(
    r"(?P<list>" + _NAME + r"(?:\s*(?:,|and|&)\s*" + _NAME + r")*)\s+Dist\w{2,6}\b", re.IGNORECASE
)
# "districts namely, A, B and C" / "in the districts of A and B"
_DISTRICTS_THEN_LIST = re.compile(
    r"\bDistricts?\s+(?:namely\s*,?\s*|of\s+)(?P<list>" + _NAME + r"(?:\s*(?:,|and|&)\s*" + _NAME + r")*)",
    re.IGNORECASE,
)
_NAME_RE = re.compile(_NAME, re.IGNORECASE)
# Tesseract often leaves a zero-width (non-)joiner after a Tamil word.
_ZW = "[\u200c\u200d]?"
_TA_NAME = "(?:" + "|".join(sorted(map(re.escape, P.TAMIL_DISTRICTS), key=len, reverse=True)) + ")" + _ZW
# "X, Y மற்றும் Z ஆகிய ..." / "X மற்றும் Y மாவட்டங்களில்" (namely X, Y and Z / in X and Y districts)
_TA_LIST = re.compile(r"(?P<list>" + _TA_NAME + r"(?:\s*(?:,|மற்றும்" + _ZW + r")\s*" + _TA_NAME + r")*)\s+(?:ஆகிய|மாவட்ட)")
_TA_STATEWIDE = re.compile(r"தமிழ்நாடு\s+முழுவதும்|அனைத்து\s+மாவட்ட|தமிழ்நாட்டில்\s+உள்ள")
_IMPLEMENT_ACROSS = re.compile(r"\b(?:implement\w*|extend\w*|cover\w*)\b[^.]{0,120}?\b(?:across|throughout)\s+(?:the\s+)?(?:State|Tamil\s+Nadu)\b", re.IGNORECASE)
_CONDITION = re.compile(r"subject\s+to|without\s+additional|no\s+additional|ratification|condition\s+that|excluding|except|in\s+(?:the\s+)?(?:first|second)\s+phase|phased\s+manner", re.IGNORECASE)


_STATEWIDE_CUE = re.compile(
    r"\b(?:all|every)\s+(?:the\s+)?(?:\d+\s+)?districts?\b|\bstate-?\s?wide\b", re.IGNORECASE,
)
# Looser phrasing counts only when the abstract itself says it.
_STATEWIDE_ABSTRACT_CUE = re.compile(
    r"\b(?:across|throughout)\s+(?:the\s+)?(?:State|Tamil\s+Nadu)\b|\bin\s+Tamil\s+Nadu\b", re.IGNORECASE)
# An official's title or table row before the name means an address, not applicability.
_OFFICIAL_BEFORE = re.compile(r"(?:Collector|Officer|Director|Commissioner|Dean|Superintendent|Branch|Secretary)\s*,?\s*$", re.IGNORECASE)


def _conditions(pages, structure, districts) -> list[dict]:
    return C.extract_conditions(C.sentences(pages, structure), [d.district for d in districts])


def _cited_spans(text: str) -> list[tuple[int, int]]:
    """Sentences that report what an earlier order did ("In G.O. ... dated ...,
    orders were issued ..."); districts named there are not this order's."""
    spans = []
    for m in re.finditer(r"\b(?:In|As\s+per|Vide|Already\s+in|Earlier,?\s+in)\s+(?:the\s+)?(?:G\.?\s*[O0]\.?|Government\s+Order)[^\n]{0,20}?"
                         r"[\s\S]{0,160}?\bdated\b", text):
        end = re.search(r"(?<=[a-z\)])\.\s+(?=[A-Z0-9])|$", text[m.end():])
        sentence_end = m.end() + (end.start() if end else 0)
        if not re.search(r"hereby|after\s+careful", text[m.start():sentence_end], re.I):
            spans.append((m.start(), sentence_end))
    return spans


def extract_jurisdiction(pages, structure: S.DocumentStructure) -> Jurisdiction:
    found: dict[str, DistrictMention] = {}
    suppressed: list[DistrictMention] = []
    for page in pages:
        text = page.text
        spans: list[tuple[int, int]] = []
        cited = _cited_spans(text)
        for pat in (_LIST_THEN_DISTRICTS, _DISTRICTS_THEN_LIST):
            for m in pat.finditer(text):
                region = structure.region(page.page_number, m.start())
                line_start = text.rfind("\n", 0, m.start()) + 1
                if _OFFICIAL_BEFORE.search(text[max(0, m.start() - 30): m.start()]) or \
                        re.match(r"\s*(?:\||\d+[.\]]\s*\[)", text[line_start: m.start() + 1]):
                    region = S.ADDRESS  # "District Collector, Chennai District": an address/table row
                if any(x <= m.start() < y for x, y in cited):
                    region = S.REFERENCES  # what an earlier order did
                elif re.search(r"(?:except|excluding|including|sanctioned\s+for)\s+(?:the\s+)?$", text[max(0, m.start() - 40): m.start()], re.I):
                    region = "exception"  # names the subject of a condition, not a coverage list
                for nm in _NAME_RE.finditer(m.group("list")):
                    canonical = P.normalize_district(nm.group(0))
                    if canonical is None:
                        continue
                    at = m.start("list") + nm.start()
                    spans.append((at, at + len(nm.group(0))))
                    mention = DistrictMention(canonical, page.page_number, _snip(text, m.start(), m.end()), region)
                    if region in S.CONTENT_REGIONS:
                        found.setdefault(canonical, mention)
                    else:
                        suppressed.append(mention)
        for m in _TA_LIST.finditer(text):
            region = structure.region(page.page_number, m.start())
            for nm in re.finditer(_TA_NAME, m.group("list")):
                canonical = P.TAMIL_DISTRICTS[nm.group(0).rstrip("\u200c\u200d")]
                mention = DistrictMention(canonical, page.page_number, _snip(text, m.start(), m.end()), region)
                if region in S.CONTENT_REGIONS:
                    found.setdefault(canonical, mention)
                else:
                    suppressed.append(mention)
        # Bare mentions (addresses, institution names, tables) never decide
        # jurisdiction; they are retained only as suppressed evidence.
        for m in _NAME_RE.finditer(text):
            if any(a <= m.start() < b for a, b in spans):
                continue
            canonical = P.normalize_district(m.group(0))
            if canonical:
                suppressed.append(
                    DistrictMention(canonical, page.page_number, _snip(text, m.start(), m.end()),
                                    structure.region(page.page_number, m.start()))
                )
    excepted = [d for d in suppressed if d.region == "exception"]
    background = lambda page, m: _describes_present_state(page.text, m.start(), m.end())
    if excepted and not found:
        for page in pages:
            m = next((m for m in _STATEWIDE_CUE.finditer(page.text)
                      if structure.region(page.page_number, m.start()) in S.CONTENT_REGIONS and not background(page, m)), None)
            if m:
                names = list({d.district: d for d in excepted}.values())
                return Jurisdiction(STATEWIDE, [], page.page_number, _snip(page.text, m.start(), m.end()),
                                    structure.region(page.page_number, m.start()), 0.7, "STATEWIDE_WITH_DISTRICT_EXCEPTION",
                                    suppressed, _conditions(pages, structure, names))
    if len(found) >= 2:
        first = next(iter(found.values()))
        page_no, text, region = first.page, first.text, first.region
        for st in C.district_statements(C.sentences(pages, structure)):
            if st["stage"] == C.DECISION and set(st["districts"]) == set(found):
                page_no, text, region = st["page"], st["text"], S.OPERATIVE
                break
        return Jurisdiction(MULTI, list(found.values()), page_no, text, region, 0.9,
                            "DISTRICT_LIST_PHRASE", suppressed, _conditions(pages, structure, list(found.values())))
    if len(found) == 1:
        d = next(iter(found.values()))
        return Jurisdiction(SINGLE, [d], d.page, d.text, d.region, 0.85, "EXPLICIT_DISTRICT_PHRASE", suppressed,
                            _conditions(pages, structure, [d]))
    for page in pages:
        for pat, method in ((_STATEWIDE_CUE, "STATEWIDE_CUE"), (_STATEWIDE_ABSTRACT_CUE, "STATEWIDE_CUE_ABSTRACT"),
                            (_IMPLEMENT_ACROSS, "STATEWIDE_CUE_IMPLEMENTATION"), (_TA_STATEWIDE, "STATEWIDE_CUE_TAMIL")):
            for m in pat.finditer(page.text):
                region = structure.region(page.page_number, m.start())
                if region in S.CONTENT_REGIONS and (method != "STATEWIDE_CUE_ABSTRACT" or region == S.ABSTRACT) \
                        and not background(page, m):
                    return Jurisdiction(STATEWIDE, [], page.page_number, _snip(page.text, m.start(), m.end()),
                                        region, 0.6, method, suppressed, _conditions(pages, structure, []))
    # Nothing in the content regions establishes applicability. Never guess.
    return Jurisdiction(UNKNOWN, [], None, None, None, 0.0, "NO_JURISDICTION_EVIDENCE", suppressed)


# facts-1.2: a sentence that describes how things stand or have stood ("at
# present 1,353 ambulances are operating across all 38 districts", "has been
# implementing ... since 2008") says where an existing service runs, not where
# this order applies. Such a sentence never makes an order statewide.
_PRESENT_STATE = re.compile(
    r"\bat\s+present\b|\bpresently\b|\bcurrently\b|\bare\s+(?:now\s+)?(?:operating|functioning|running|in\s+operation)\b|"
    r"\bha(?:s|ve)\s+been\s+(?:successfully\s+)?(?:implement|operat|function|running|expanded)\w*|"
    r"\bwas\s+(?:initially\s+)?launched\b|\bexisting\b|\bsince\s+\d{1,2}[./-]\d{1,2}[./-]\d{4}", re.I)
_DIRECTS = re.compile(r"\bsanction\w*\b|\bhereby\b|\bshall\b|\bis\s+permitted\b|\bdirect\w*\b|\borders?\b|\bwill\s+be\b", re.I)


def _sentence_at(text: str, start: int, end: int) -> str:
    left = max(text.rfind(". ", 0, start), text.rfind(".\n", 0, start))
    right = min([i for i in (text.find(". ", end), text.find(".\n", end)) if i >= 0] or [len(text)])
    return text[left + 1:right + 1]


def _describes_present_state(text: str, start: int, end: int) -> bool:
    sentence = _sentence_at(text, start, end)
    return bool(_PRESENT_STATE.search(sentence)) and not _DIRECTS.search(sentence)


# ---------------------------------------------------------------------------
# Finance (BP03: semantic role types)
# ---------------------------------------------------------------------------
APPROVED = "APPROVED_ALLOCATION"
ESTIMATED = "ESTIMATED_EXPENDITURE"
PROPOSED = "PROPOSED_AMOUNT"
RELEASED = "RELEASED_AMOUNT"
SANCTIONED = "SANCTIONED_AMOUNT"
REVISED = "REVISED_ALLOCATION"
UNIT = "UNIT_RATE"
PER_BENEFICIARY = "PER_BENEFICIARY_COST"
SALARY = "SALARY_OR_REMUNERATION"
DELEGATED = "DELEGATED_FINANCIAL_POWER"
REFERENCE = "REFERENCE_AMOUNT"
OTHER = "OTHER"
UNKNOWN_ROLE = "UNKNOWN"
# Roles that can ever be this order's operative allocation.
OPERATIVE_ROLES = (SANCTIONED, APPROVED, PROPOSED)
# Kept for schema compatibility: the BP02 `role` column.
LEGACY_ROLE = {APPROVED: "proposed", ESTIMATED: "proposed", PROPOSED: "proposed", RELEASED: "released",
               SANCTIONED: "sanctioned", REVISED: "revised", UNIT: "unit_rate", PER_BENEFICIARY: "unit_rate",
               SALARY: "salary", DELEGATED: "reference", REFERENCE: "reference", OTHER: "component", UNKNOWN_ROLE: "other"}
_STATUS = {APPROVED: "approved", ESTIMATED: "estimated", PROPOSED: "proposed", RELEASED: "released",
           SANCTIONED: "sanctioned", REVISED: "revised"}


@dataclass
class FinancialEntry:
    amount_text: str
    amount_rupees: float | None
    role: str
    purpose: str | None
    period: str | None
    status: str | None
    is_operative: bool
    page: int
    text: str
    region: str
    tier: int = 9  # lower = stronger operative claim
    role_type: str = UNKNOWN_ROLE
    funding_source: str | None = None
    partial_period: bool = False
    details: dict = field(default_factory=dict)  # BP04: unit basis, quantity, scope, context, sentence


_REF_BEFORE = re.compile(
    r"(?:first|second|third|fourth|fifth)\s+read\s+above|Government\s+Order\s+first|G\.?\s*[O0]\.?\s*\(?(?:Ms|D)\b|"
    r"\bvide\b|read\s+above", re.IGNORECASE)
_DECIDES = re.compile(r"decided|have\s+accorded|permitted|permission|hereby", re.IGNORECASE)
_DELEG = re.compile(r"sanction\s+up\s?to|delegated|financial\s+powers?|up\s?to\s*$", re.IGNORECASE)
_SAL = re.compile(r"per\s+month|monthly|remuneration|salary|stipend|honorarium|pay\s+of", re.IGNORECASE)
_PERSON = re.compile(r"per\s+(?:patient|beneficiary|child|student|person|family|head)|each\s+(?:nurse|beneficiary|student|patient)|தலா", re.IGNORECASE)
_PERUNIT = re.compile(r"per\s+(?:unit|test|pack|institution|structure|block|bed|centre|center|annum\s+per)|premium|unit\s+cost|@\s*$|\(\s*[0-9]+\s*\w*\s*@", re.IGNORECASE)
# Table rows listing posts with a per-person rate are remuneration.
_POSTS = re.compile(r"\b(?:nurses?|operators?|workers?|guards?|counsellors?|doctors?|assistants?|attendants?|pharmacists?|technicians?|cook)\b", re.IGNORECASE)
# Costs quoted while a department's proposal is being narrated are estimates.
_PROPOSAL_TALK = re.compile(r"recommend\w*|has\s+(?:also\s+)?stated|requested|proposal\s+(?:for|to)|works\s+out", re.IGNORECASE)
_WILL_SANCTION = re.compile(r"^[^.]{0,60}?\bshall\s+be\s+sanctioned", re.IGNORECASE)
_CENTRAL_GRANT = re.compile(r"grants?\s*-?\s*in\s*-?\s*aid", re.IGNORECASE)
_SPENT = re.compile(r"utili[sz]ed|spent|expenditure\s+incurred", re.IGNORECASE)
_ESTIMATE = re.compile(r"estimat\w+|works?\s+out\s+to|total\s+financial\s+requirement", re.IGNORECASE)
_TA_ESTIMATE = re.compile(r"^\W{0,6}(?:\S+\s+){0,2}மதிப்பீட்டில்")
_APPROVE = re.compile(r"approved\s+(?:a\s+sum|an\s+amount|the\s+\w+\s+cost)|has\s+approved|have\s+approved|approved\s+in\s+(?:the\s+)?(?:NHM\s+)?RoP", re.IGNORECASE)
_PROPOSE = re.compile(r"propos\w+|allocation|budget\s+provision|நிதி", re.IGNORECASE)
_REVISE = re.compile(r"revis\w+|additional\s+funds|RE\s*/\s*FMA", re.IGNORECASE)
_REL = re.compile(r"\breleased\b|central\s+share|grants?-?\s?in-?\s?aid", re.IGNORECASE)
_STATE_SHARE = re.compile(r"state\s+share", re.IGNORECASE)
_SANC = re.compile(r"sanction\w*|accord\w*", re.IGNORECASE)
_OUTLAY = re.compile(r"outlay|grand\s+total|overall\s+cost", re.IGNORECASE)
_ATCOST = re.compile(r"total\s+cost|at\s+a\s+cost|cost\s+of|total\s+of|total\s+amount|for\s+a\s+sum|sum\s+of", re.IGNORECASE)
_PERIOD = re.compile(r"(?:20\d{2}\s*[-–]\s*(?:20)?\d{2})|(?:for\s+(?:three|3|four|4|six|6|nine|9|twelve|12)\s+months)", re.IGNORECASE)
_SOURCE = re.compile(r"National\s+Health\s+Mission|NHM\b|Government\s+of\s+India|National\s+AYUSH\s+Mission|State\s+Government|World\s+Bank", re.IGNORECASE)
_SENTENCE = re.compile(r"(?<=[a-z\)\-])[.;]\s+(?=[A-Z0-9\[\(])|[.;]\s+(?=(?:The|In|Further|Government|He|Out)\b)")


def _role(region: str, before: str, after: str, line: str) -> tuple[str, int]:
    """(role_type, tier). Keywords only count inside the amount's own sentence.
    tier < 9 marks a candidate for the operative amount."""
    b = _SENTENCE.split(before)[-1]
    a = _SENTENCE.split(after)[0]
    if region in S.SUPPRESSED_REGIONS:
        return REFERENCE, 9
    if _DELEG.search(b[-70:]):
        return DELEGATED, 9
    if _WILL_SANCTION.search(a):
        return SANCTIONED, 3
    if _REF_BEFORE.search(b[-110:]) and not _DECIDES.search(b[-110:]):
        return REFERENCE, 9
    if _SAL.search(a[:45]) or _SAL.search(b[-45:]):
        return SALARY, 9
    if re.search(r"persons?\s+per|posts?\b|@\s*[0-9]", b[-80:], re.I) and _POSTS.search(before[-160:]):
        return SALARY, 9
    if re.search(r"works?\s+out\s+to\s*$", b, re.I):
        return ESTIMATED, 9  # a computed total, even when the unit rate precedes it
    if _PERSON.search(b[-45:]) or _PERSON.search(a[:35]):
        return PER_BENEFICIARY, 9
    if re.search(r"\bfees?\b|registration charges|insurance charges", b[-40:] + " | " + a[:40], re.I):
        return OTHER, 9
    if _PERUNIT.search(b[-35:]) or _PERUNIT.search(a[:30]):
        return UNIT, 9
    if "|" in line or re.match(r"\s*Sub-?\s?Total", line, re.I):
        return OTHER, 9
    if _TA_ESTIMATE.search(a):
        return ESTIMATED, 9
    if _STATE_SHARE.search(b[-80:] + " " + a[:170]) and _SANC.search(b[-170:]):
        return SANCTIONED, 3
    if _OUTLAY.search(b[-60:]):
        return SANCTIONED, 2
    if region == S.ABSTRACT and (_ATCOST.search(b[-60:]) or _SANC.search(b[-90:])):
        return SANCTIONED, 1
    if _REVISE.search(b[-90:]):
        return REVISED, 9
    if _SPENT.search(b[-60:] + " " + a[:40]):
        return OTHER, 9
    if _ESTIMATE.search(b[-90:]):
        return ESTIMATED, 9
    if _CENTRAL_GRANT.search(b[-90:] + " " + a[:80]) and not _SANC.search(b[-60:]):
        return RELEASED, 9
    if _APPROVE.search(b[-90:]) or _APPROVE.search(a[:60]):
        return APPROVED, 5
    if _REL.search(b[-110:]):
        return RELEASED, 9
    if _SANC.search(b[-90:]) and region == S.OPERATIVE:
        return SANCTIONED, 3
    if _ATCOST.search(b[-70:]) and (_ESTIMATE.search(b[-160:]) or (region == S.OPERATIVE and _PROPOSAL_TALK.search(before[-260:]) and not _DECIDES.search(b[-160:]))):
        return ESTIMATED, 9
    if re.search(r"total\s+cost|at\s+a\s+(?:total\s+)?cost", b[-90:], re.I):
        return SANCTIONED, 4
    if _PROPOSE.search(b[-90:]) or _PROPOSE.search(a[:40]):
        return PROPOSED, 7
    return UNKNOWN_ROLE, 9


_UNIT_BASIS = re.compile(r"per\s+(test|unit|institution|structure|month|beneficiary|patient|person|family|child|student|pack|bed|centre|center|annum)\b", re.I)
_QUANTITY = re.compile(r"([0-9][0-9,]{0,12})\s+(women|men|persons|beneficiaries|patients|students|children|tests|units|families|posts|centres|blocks|places)\b", re.I)
_PURPOSE = re.compile(r"(?:for\s+the\s+(?:implementation|establishment|procurement|engagement)\s+of|towards)\s+"
                      r"([^,.;]{4,110}?)(?=\s+(?:at\s+an?\s|under\s|namely\b|in\s+(?:four|five|six|[0-9]+)\s)|[,.;]|$)", re.I)


def _full_sentence(text: str, start: int, end: int) -> str:
    """The complete sentence (or table line run) holding text[start:end]."""
    bounds = [m.end() for m in _SENTENCE.finditer(text, max(0, start - 700), start)]
    left = bounds[-1] if bounds else max(0, start - 300)
    nxt = _SENTENCE.search(text, end, min(len(text), end + 700))
    right = nxt.start() + 1 if nxt else min(len(text), end + 700)
    return re.sub(r"\s+", " ", text[left:right]).strip()


def _details(text: str, start: int, end: int, role_type: str) -> dict:
    sentence = _full_sentence(text, start, end)
    out: dict = {"sentence": sentence, "current_order": role_type not in (DELEGATED, REFERENCE)}
    # a figure inside a quoted Tamil passage is the announcement being implemented, not this order's sanction
    for q in re.finditer(r'["“][^"“”]{10,900}["”]', text):
        if q.start() < start < q.end() and re.search(r"[\u0B80-\u0BFF]{4,}", q.group(0)):
            out["contextual"] = "figure quoted in a Tamil announcement"
            out["sentence"] = re.sub(r"\s+", " ", q.group(0)).strip()
            break
    basis = _UNIT_BASIS.search(sentence)
    if basis and role_type in (UNIT, PER_BENEFICIARY, SALARY, DELEGATED):
        out["unit_basis"] = "per " + basis.group(1).lower()
    elif role_type in (SANCTIONED, APPROVED, ESTIMATED, PROPOSED, RELEASED):
        out["unit_basis"] = "lump sum"
    quantities = [{"value": float(m.group(1).replace(",", "")), "of": m.group(2).lower()}
                  for m in _QUANTITY.finditer(sentence) if m.group(1).replace(",", "").isdigit()]
    if quantities:
        out["quantities"] = quantities
    scope = re.search(r"\b((?:two|three|four|five|six|seven|eight|nine|ten|all|[0-9]+)\s+(?:high[- ]burden\s+)?districts)\b", sentence, re.I)
    if scope:
        out["scope"] = scope.group(1)
    purpose = _PURPOSE.search(sentence)
    if purpose:
        out["purpose"] = purpose.group(1).strip()
    if role_type in (DELEGATED, REFERENCE):
        go = P.GO_NUMBER_FULL.search(sentence)
        if not go:
            found = list(P.GO_NUMBER_FULL.finditer(text[max(0, start - 500):start]))
            go = found[-1] if found else None
        if go:
            out["cited_go"] = go.group("number")
    return out


def extract_financials(pages, structure: S.DocumentStructure) -> list[FinancialEntry]:
    entries: list[FinancialEntry] = []
    previous_text = ""
    pages = list(pages)
    listed = F.read_items(pages)
    for number, page in enumerate(pages):
        text = page.text
        matches = list(P.MONEY_NUMERIC.finditer(text))
        carried, previous_text = F.carried_over(previous_text), text
        for index, m in enumerate(matches):
            try:
                amount = P.parse_amount(m.group("amount"))
            except ValueError:
                continue
            if amount <= 0:
                continue
            unit = (m.group("unit") or "").lower()
            rupees = round(amount * P.UNIT_MULTIPLIERS.get(unit, 1), 2)
            region = structure.region(page.page_number, m.start())
            line_start = text.rfind("\n", 0, m.start()) + 1
            line_end = text.find("\n", m.end())
            line = text[line_start: line_end if line_end != -1 else len(text)]
            before = re.sub(r"\s+", " ", text[max(0, m.start() - 260): m.start()])
            after = re.sub(r"\s+", " ", text[m.end(): m.end() + 170])
            role_type, tier = _role(region, before, after, line)
            own_b, own_a = _SENTENCE.split(before)[-1], _SENTENCE.split(after)[0]
            legacy = LEGACY_ROLE[role_type]
            # keep the finer BP02 labels beside the BP03 role type
            if role_type in (UNIT, PER_BENEFICIARY) and re.search(r"premium", own_b[-40:] + " " + own_a[:40], re.I):
                legacy = "premium"
            elif role_type == RELEASED and re.search(r"central\s+share|grants?\s*-?\s*in\s*-?\s*aid", own_b[-90:] + " " + own_a[:80], re.I):
                legacy = "central_share"
            elif role_type == OTHER and re.search(r"\bfees?\b|registration charges|insurance charges", own_b[-40:] + " | " + own_a[:40], re.I):
                legacy = "fee"
            elif role_type == SANCTIONED and _STATE_SHARE.search(own_b[-80:] + " " + own_a[:170]):
                legacy = "state_share"
            period = None
            sentence = _SENTENCE.split(before)[-1] + " " + m.group(0) + " " + _SENTENCE.split(after)[0]
            pm = _PERIOD.search(sentence)
            if pm:
                period = pm.group(0)
            source = _SOURCE.search(sentence)
            details = _details(text, m.start(), m.end(), role_type)
            details.update(F.describe(text, m.start(), m.end(), matches[index - 1].end() if index else 0,
                                      matches[index + 1].start() if index + 1 < len(matches) else len(text), role_type, region,
                                      carried, F.carried_on(pages[number + 1].text) if number + 1 < len(pages) else ""))
            cited = re.search(r"(?:letter|Government Order) (\w+) read above", details.get("cited_instrument", ""))
            if cited and cited.group(1) in listed:
                details["cited_instrument_text"] = listed[cited.group(1)][:300]
            entries.append(FinancialEntry(
                amount_text=m.group(0).strip(), amount_rupees=rupees, role=legacy, purpose=None,
                period=period, status=_STATUS.get(role_type), is_operative=False, page=page.page_number,
                text=_snip(text, m.start(), m.end()), region=region, tier=tier, role_type=role_type,
                funding_source=source.group(0) if source else None,
                partial_period=bool(re.search(r"for\s+(?:three|3|four|4|six|6|nine|9)\s+months", sentence, re.I)),
                details=details))
        for m in P.TAMIL_AMOUNT.finditer(text):
            rupees = float(m.group("a")) * P.UNIT_MULTIPLIERS[m.group("ua")]
            if m.group("b"):
                rupees += float(m.group("b")) * P.UNIT_MULTIPLIERS[m.group("ub")]
            rupees = round(rupees, 2)
            if any(x.page == page.page_number and abs(x.amount_rupees - rupees) < 1 for x in entries):
                continue
            region = structure.region(page.page_number, m.start())
            role_type = ESTIMATED if "மதிப்பீட்டில்" in text[m.end(): m.end() + 60] else UNKNOWN_ROLE
            details = _details(text, m.start(), m.end(), role_type)
            details["contextual"] = "figure quoted in a Tamil announcement"
            details.update(stage=F.ANNOUNCEMENT, event=F.ANNOUNCED)
            entries.append(FinancialEntry(
                amount_text=re.sub(r"\s+", " ", m.group(0)), amount_rupees=rupees, role=LEGACY_ROLE[role_type],
                purpose=None, period=None, status=_STATUS.get(role_type), is_operative=False, page=page.page_number,
                text=_snip(text, m.start(), m.end()), region=region, role_type=role_type, details=details))
    for e in entries:
        if e.details.get("contextual"):
            e.details.update(stage=F.ANNOUNCEMENT, event=F.ANNOUNCED)
    # BP05: the Central share a State share is measured against is Central
    # money, never a competing candidate for this order's own sanction
    for e in entries:
        if e.details.get("share_base") and e.role_type == SANCTIONED:
            e.details["keyword_role"] = e.role_type
            e.role_type, e.tier, e.status, e.role = RELEASED, 9, _STATUS.get(RELEASED), "central_share"
    _choose_operative(entries)
    # BP05: refine roles from the passage-level event, after the operative
    # amount has been chosen so that refinement never creates a candidate
    for e in entries:
        refined = F.refine_role(e.role_type, e.details)
        if refined != e.role_type:
            e.details["keyword_role"] = e.role_type
            e.role_type, e.status = refined, _STATUS.get(refined)
            if refined in (RELEASED, APPROVED, PROPOSED):
                e.details["current_order"] = True
    # an arrears year is not the period the money is implemented in
    for e in entries:
        arrears = e.details.get("arrears_year")
        if arrears and e.period and e.period[:4] == arrears[:4]:
            e.period = e.details.get("financial_year")
    F.set_transaction_scope(entries)
    return entries


def _choose_operative(entries: list[FinancialEntry]) -> None:
    """Operative amount only when the evidence supports exactly one reading:
    the strongest labelled tier holds one distinct value; below the abstract
    tier no larger sanctioned/approved amount competes with it; and a
    part-period figure does not stand for an order that also states a larger
    estimate. No selection by magnitude or repetition."""
    tiers = sorted({e.tier for e in entries if e.tier < 9})
    if not tiers:
        return
    tier = tiers[0]
    chosen = [e for e in entries if e.tier == tier]
    values = {e.amount_rupees for e in chosen}
    if len(values) != 1:
        return
    value = next(iter(values))
    if tier > 1 and any(e.role_type in (SANCTIONED, APPROVED) and e.amount_rupees > value + 1 for e in entries):
        return
    if any(e.partial_period for e in chosen) and any(e.role_type == ESTIMATED and e.amount_rupees > value for e in entries):
        return
    for e in entries:
        if e.amount_rupees == value and e.role_type in OPERATIVE_ROLES:
            e.is_operative = True


def financial_outcome(entries: list[FinancialEntry]) -> str:
    """OPERATIVE | NOT_STATED | AMBIGUOUS_REQUIRES_REVIEW"""
    if not entries:
        return "NOT_STATED"
    if any(e.is_operative for e in entries):
        return "OPERATIVE"
    candidates = [e for e in entries if e.role_type in (SANCTIONED, APPROVED, PROPOSED, ESTIMATED, REVISED, UNKNOWN_ROLE)]
    return "AMBIGUOUS_REQUIRES_REVIEW" if candidates else "NOT_STATED"


# ---------------------------------------------------------------------------
# Cited / parent GOs
# ---------------------------------------------------------------------------
@dataclass
class GoReference:
    ref_number: str
    ref_series: str | None
    ref_department: str | None
    ref_date: str | None
    relation_type: str
    page: int
    text: str
    region: str
    confidence: float
    method: str
    relationship_type: str = "REFERS_TO"  # BP03 vocabulary; relation_type keeps the BP02 one


# Relationship verbs, most specific first. A bare citation stays REFERS_TO.
_RELATIONS = (
    ("CORRIGENDUM_TO", re.compile(r"corrigendum|erratum", re.I)),
    ("SUPERSEDES", re.compile(r"supersed\w+|in\s+supersession", re.I)),
    ("REPLACES", re.compile(r"\bin\s+place\s+of\b|\breplaces?d?\b", re.I)),
    ("EXTENDS", re.compile(r"extension\s+of\s+the\s+(?:order|government)|extends?\s+the\s+(?:order|validity)", re.I)),
    ("IMPLEMENTS", re.compile(r"in\s+implementation\s+of|to\s+implement\s+the\s+(?:orders?|government\s+order)", re.I)),
)
# Tamil citation form: "அரசாணை (நிலை) எண். 123"
_TA_REF = re.compile(r"அரசாணை\s*(?:\((?P<series>[^)]{1,8})\))?\s*(?:எண்)\s*[.:]?\s*(?P<number>[0-9]{1,5})")


_REF_GO = re.compile(P.GO_NUMBER_FULL.pattern.replace("(?<![A-Za-z0-9])G", "(?<![A-Za-z0-9])[G6]", 1), P.GO_NUMBER_FULL.flags)
_REF_DATE = re.compile(r"dated\s*[:\-]?\s*(?P<d>[0-9]{1,2})[./-](?P<m>[0-9]{1,2})[./-](?P<y>(?:19|20)[0-9]{2})", re.IGNORECASE)
_AMEND_WORDS = re.compile(r"amendment|amended|amend\b", re.IGNORECASE)
_SUPERSEDE_WORDS = re.compile(r"supersed\w+|in\s+supersession|cancel+ed", re.IGNORECASE)
_CORRECT_WORDS = re.compile(r"corrigendum|correction\s+to", re.IGNORECASE)


def extract_references(pages, structure: S.DocumentStructure, *, own_number: str | None,
                       doc_text_has_amendment: bool, doc_has_corrigendum: bool) -> list[GoReference]:
    refs: list[GoReference] = []
    seen: set[tuple[str, str | None]] = set()
    first_in_read = True
    for page in pages:
        norm = P.normalize_tamil_numerals(page.text)
        for m in _REF_GO.finditer(norm):
            region = structure.region(page.page_number, m.start())
            if region == S.HEADER or region == S.ABSTRACT:
                continue  # the order's own number
            number = m.group("number")
            if int(number) == 0:
                continue
            if m.group(0).lstrip()[:1] == "6" and not (m.group("series") or m.group("series2")):
                continue  # "6.0" misread-G tolerance applies only with an explicit series
            series = (m.group("series") or m.group("series2") or "")
            series = P.GO_SERIES_LABELS.get(series.upper(), series) or None
            tail = page.text[m.end(): m.end() + 140]
            date = None
            dm = _REF_DATE.search(tail)
            if dm:
                date = f"{dm.group('y')}-{int(dm.group('m')):02d}-{int(dm.group('d')):02d}"
            dept = None
            for known in P.KNOWN_DEPARTMENTS:
                if known.lower() in tail.lower() or known.lower() in page.text[max(0, m.start() - 0): m.end() + 90].lower():
                    dept = known
                    break
            key = (number, date)
            if own_number and number == own_number and region != S.REFERENCES:
                continue  # running page footer "G.O.(Ms)No.424 ... Department" repeats the own number
            if key in seen:
                continue
            seen.add(key)
            ctx = page.text[max(0, m.start() - 160): m.end() + 100]
            relation = "refers_to"
            if doc_has_corrigendum and _CORRECT_WORDS.search(ctx + page.text[:400]):
                relation = "corrects"
            elif doc_text_has_amendment and region == S.REFERENCES and first_in_read:
                relation = "amends"
            elif doc_text_has_amendment and _AMEND_WORDS.search(ctx):
                relation = "amends"
            elif _SUPERSEDE_WORDS.search(ctx):
                relation = "supersedes"
            elif re.search(r"as\s+per|in\s+accordance|delegated|powers", ctx, re.I):
                relation = "refers_to"
            conf = 0.85 if region == S.REFERENCES else 0.6
            relationship = {"amends": "AMENDS", "corrects": "CORRIGENDUM_TO", "supersedes": "SUPERSEDES"}.get(relation, "REFERS_TO")
            if relationship == "REFERS_TO":
                relationship = next((name for name, pat in _RELATIONS if pat.search(ctx)), "REFERS_TO")
            refs.append(GoReference(number, series, dept, date, relation, page.page_number,
                                    _snip(page.text, m.start(), m.end()), region, conf,
                                    f"GO_NUMBER_FULL@{region}", relationship))
            if region == S.REFERENCES:
                first_in_read = False
        for m in _TA_REF.finditer(norm):
            region = structure.region(page.page_number, m.start())
            number = m.group("number")
            if region in (S.HEADER, S.ABSTRACT) or number == own_number or any(r.ref_number == number for r in refs):
                continue
            refs.append(GoReference(number, None, None, None, "refers_to", page.page_number,
                                    _snip(page.text, m.start(), m.end()), region, 0.5, f"TAMIL_GO_CITATION@{region}"))
    return refs
