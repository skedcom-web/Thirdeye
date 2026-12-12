"""Structured, region-aware extraction of jurisdiction, finance and cited GOs (BP02).

Every result carries page, evidence snippet and the page region it came from.
Nothing here invents a value: an order whose applicability or operative
amount the text does not establish is reported UNKNOWN / without an operative
amount, for a human to decide.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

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


def _conditions(pages, structure, districts) -> list[dict]:
    """Sentences in the order's own content that qualify the inclusion of a
    named district (or of the named set)."""
    names = {d.district for d in districts}
    out, seen = [], set()
    for page in pages:
        flat = re.sub(r"\s+", " ", page.text)
        offset = 0
        for sentence in re.split(r"(?<=[a-z\)])\.\s+(?=[A-Z0-9])", flat):
            start = flat.find(sentence, offset)
            offset = start + len(sentence)
            cues = [c for c in _CONDITION.finditer(sentence)
                    # boilerplate of delegated financial powers is not a jurisdiction condition
                    if not re.search(r"sanction\s+up\s?to|delegated", sentence[max(0, c.start() - 200): c.start()], re.I)]
            if not cues:
                continue
            # the district must be named close to the qualifying words
            near = " ".join(sentence[max(0, c.start() - 260): c.end() + 260] for c in cues)
            mentioned = sorted({P.normalize_district(m.group(0)) for m in _NAME_RE.finditer(near)} - {None})
            if not (set(mentioned) & names):
                continue
            key = re.sub(r"\W", "", sentence.lower())[:80]
            if key in seen:
                continue
            seen.add(key)
            out.append({"districts": [m for m in mentioned if m in names], "condition_text": sentence.strip()[:600], "page": page.page_number})
    return out
_STATEWIDE_CUE = re.compile(
    r"\b(?:all|every)\s+(?:the\s+)?(?:\d+\s+)?districts?\b|\bstate-?\s?wide\b", re.IGNORECASE,
)
# Looser phrasing counts only when the abstract itself says it.
_STATEWIDE_ABSTRACT_CUE = re.compile(
    r"\b(?:across|throughout)\s+(?:the\s+)?(?:State|Tamil\s+Nadu)\b|\bin\s+Tamil\s+Nadu\b", re.IGNORECASE)
# An official's title or table row before the name means an address, not applicability.
_OFFICIAL_BEFORE = re.compile(r"(?:Collector|Officer|Director|Commissioner|Dean|Superintendent|Branch|Secretary)\s*,?\s*$", re.IGNORECASE)


def extract_jurisdiction(pages, structure: S.DocumentStructure) -> Jurisdiction:
    found: dict[str, DistrictMention] = {}
    suppressed: list[DistrictMention] = []
    for page in pages:
        text = page.text
        spans: list[tuple[int, int]] = []
        for pat in (_LIST_THEN_DISTRICTS, _DISTRICTS_THEN_LIST):
            for m in pat.finditer(text):
                region = structure.region(page.page_number, m.start())
                line_start = text.rfind("\n", 0, m.start()) + 1
                if _OFFICIAL_BEFORE.search(text[max(0, m.start() - 30): m.start()]) or \
                        re.match(r"\s*(?:\||\d+[.\]]\s*\[)", text[line_start: m.start() + 1]):
                    region = S.ADDRESS  # "District Collector, Chennai District": an address/table row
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
    if len(found) >= 2:
        first = next(iter(found.values()))
        return Jurisdiction(MULTI, list(found.values()), first.page, first.text, first.region, 0.9,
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
                if region in S.CONTENT_REGIONS and (method != "STATEWIDE_CUE_ABSTRACT" or region == S.ABSTRACT):
                    return Jurisdiction(STATEWIDE, [], page.page_number, _snip(page.text, m.start(), m.end()),
                                        region, 0.6, method, suppressed)
    # Nothing in the content regions establishes applicability. Never guess.
    return Jurisdiction(UNKNOWN, [], None, None, None, 0.0, "NO_JURISDICTION_EVIDENCE", suppressed)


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


def extract_financials(pages, structure: S.DocumentStructure) -> list[FinancialEntry]:
    entries: list[FinancialEntry] = []
    for page in pages:
        text = page.text
        for m in P.MONEY_NUMERIC.finditer(text):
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
            entries.append(FinancialEntry(
                amount_text=m.group(0).strip(), amount_rupees=rupees, role=legacy, purpose=None,
                period=period, status=_STATUS.get(role_type), is_operative=False, page=page.page_number,
                text=_snip(text, m.start(), m.end()), region=region, tier=tier, role_type=role_type,
                funding_source=source.group(0) if source else None,
                partial_period=bool(re.search(r"for\s+(?:three|3|four|4|six|6|nine|9)\s+months", sentence, re.I))))
    _choose_operative(entries)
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
