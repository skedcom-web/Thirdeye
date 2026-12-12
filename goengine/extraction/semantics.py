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
                            "DISTRICT_LIST_PHRASE", suppressed)
    if len(found) == 1:
        d = next(iter(found.values()))
        return Jurisdiction(SINGLE, [d], d.page, d.text, d.region, 0.85, "EXPLICIT_DISTRICT_PHRASE", suppressed)
    for page in pages:
        for pat, method in ((_STATEWIDE_CUE, "STATEWIDE_CUE"), (_STATEWIDE_ABSTRACT_CUE, "STATEWIDE_CUE_ABSTRACT")):
            for m in pat.finditer(page.text):
                region = structure.region(page.page_number, m.start())
                if region in S.CONTENT_REGIONS and (method == "STATEWIDE_CUE" or region == S.ABSTRACT):
                    return Jurisdiction(STATEWIDE, [], page.page_number, _snip(page.text, m.start(), m.end()),
                                        region, 0.6, method, suppressed)
    # Nothing in the content regions establishes applicability. Never guess.
    return Jurisdiction(UNKNOWN, [], None, None, None, 0.0, "NO_JURISDICTION_EVIDENCE", suppressed)


# ---------------------------------------------------------------------------
# Finance
# ---------------------------------------------------------------------------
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


_REF_BEFORE = re.compile(
    r"(?:first|second|third|fourth|fifth)\s+read\s+above|Government\s+Order\s+first|G\.?\s*[O0]\.?\s*\(?(?:Ms|D)\b|"
    r"\bvide\b|read\s+above", re.IGNORECASE)
_SALARY = re.compile(r"per\s+month|monthly|remuneration|salary|stipend|honorarium|pay\s+of", re.IGNORECASE)
_PREMIUM = re.compile(r"premium", re.IGNORECASE)
_UNIT = re.compile(r"per\s+(?:unit|test|pack|family|head|person|institution|structure|block|bed|patient)|@\s*Rs|per\s+\w+\s+basis", re.IGNORECASE)
_FEE = re.compile(r"\bfees?\b|registration charges|insurance charges", re.IGNORECASE)
_LIMIT = re.compile(r"sanction\s+upto|powers|delegated|upto\s+Rs", re.IGNORECASE)
_STATE_SHARE = re.compile(r"state\s+share", re.IGNORECASE)
_CENTRAL = re.compile(r"central\s+share|grants?-?\s?in-?\s?aid|Government\s+of\s+India", re.IGNORECASE)
_RELEASED = re.compile(r"\breleased\b", re.IGNORECASE)
_SANCTION = re.compile(r"sanction(?:ed|\s+and\s+release)?|accord(?:ed)?\s+(?:administrative\s+)?sanction", re.IGNORECASE)
_OUTLAY = re.compile(r"outlay|grand\s+total|overall\s+cost|total\s+cost|total\s+of|total\s+amount|at\s+a\s+cost\s+of", re.IGNORECASE)
_PROPOSED = re.compile(r"propos\w+|estimat\w+|approved\s+(?:a\s+sum|by\s+the\s+Government\s+of\s+India)", re.IGNORECASE)
_REVISED = re.compile(r"revis\w+", re.IGNORECASE)
_PERIOD = re.compile(r"(?:20\d{2}\s*[-–]\s*(?:20)?\d{2})|(?:for\s+(?:three|3|six|6|twelve|12)\s+months)", re.IGNORECASE)


def _role(region: str, before: str, after: str, line: str) -> tuple[str, int, str | None]:
    """(role, tier, status). tier < 9 marks a candidate for the operative amount."""
    ctx = (before + " " + after)
    # Keywords only count inside the same sentence/clause as the amount.
    before = before_full = before
    clause_b = re.split(r"[.;]\s+(?=[A-Z])", before)[-1]
    clause_a = re.split(r"[.;]\s+(?=[A-Z])", after)[0]
    if region == S.REFERENCES or (region in S.SUPPRESSED_REGIONS):
        return "reference", 9, None
    if _REF_BEFORE.search(clause_b[-110:]) and not re.search(r"decided|have\s+accorded|permitted|permission", clause_b[-110:], re.I):
        return "reference", 9, "referenced"
    if _SALARY.search(clause_a[:60]) or _SALARY.search(clause_b[-40:]):
        return "salary", 9, None
    if _PREMIUM.search(clause_b[-40:]) or _PREMIUM.search(clause_a[:40]):
        return "premium", 9, None
    if _UNIT.search(clause_b[-30:]) or _UNIT.search(clause_a[:40]):
        return "unit_rate", 9, None
    if _FEE.search(clause_b[-40:]) or _FEE.search(clause_a[:40]):
        return "fee", 9, None
    if _LIMIT.search(clause_b[-60:]):
        return "reference", 9, "delegated limit"
    if re.search(r"\|", line) or re.match(r"\s*Sub-?\s?Total", line, re.I):
        return "component", 9, None
    if _STATE_SHARE.search(clause_b[-80:] + " " + clause_a[:170]) and _SANCTION.search(clause_b[-160:]):
        return "state_share", 3, "sanctioned"
    if re.search(r"central\s+share|grants?-?\s?in-?\s?aid", clause_b[-70:], re.I):
        return "central_share", 9, "released"
    if _CENTRAL.search(clause_b[-100:]) and _RELEASED.search(clause_b[-120:] + clause_a[:60]):
        return "central_share", 9, "released"
    if region == S.ABSTRACT and (_OUTLAY.search(clause_b[-60:]) or _SANCTION.search(clause_b[-80:])):
        return "sanctioned", 1, "sanctioned"
    if re.search(r"outlay|grand\s+total", clause_b[-50:], re.I):
        return "total", 2, "sanctioned"
    if _SANCTION.search(clause_b[-80:]) and region == S.OPERATIVE:
        return "sanctioned", 3, "sanctioned"
    if _OUTLAY.search(clause_b[-90:]):
        return "total", 4, None
    if _REVISED.search(ctx[-120:]):
        return "revised", 9, "revised"
    if _PROPOSED.search(clause_b[-100:]):
        return "proposed", 9, "proposed"
    return "other", 9, None


def extract_financials(pages, structure: S.DocumentStructure) -> list[FinancialEntry]:
    entries: list[FinancialEntry] = []
    for page in pages:
        text = page.text
        for m in P.MONEY_NUMERIC.finditer(text):
            raw = m.group("amount").replace(",", "")
            try:
                amount = float(raw)
            except ValueError:
                continue
            if amount <= 0:
                continue
            unit = (m.group("unit") or "").lower()
            rupees = amount * P.UNIT_MULTIPLIERS.get(unit, 1)
            region = structure.region(page.page_number, m.start())
            line_start = text.rfind("\n", 0, m.start()) + 1
            line_end = text.find("\n", m.end())
            line = text[line_start: line_end if line_end != -1 else len(text)]
            before = re.sub(r"\s+", " ", text[max(0, m.start() - 220): m.start()])
            after = re.sub(r"\s+", " ", text[m.end(): m.end() + 120])
            role, tier, status = _role(region, before, after, line)
            period = None
            pm = _PERIOD.search(before[-120:] + " " + after[:80])
            if pm:
                period = pm.group(0)
            entries.append(FinancialEntry(
                amount_text=m.group(0).strip(), amount_rupees=rupees, role=role, purpose=None, period=period,
                status=status, is_operative=False, page=page.page_number, text=_snip(text, m.start(), m.end()),
                region=region, tier=tier))
    # Operative amount, only when the evidence supports exactly one reading:
    # the strongest labelled tier must hold one distinct amount; below the
    # abstract tier, a larger competing non-reference amount (a possible total)
    # makes it ambiguous. No selection by magnitude or repetition.
    pool = [e for e in entries if e.role in ("sanctioned", "total", "state_share", "proposed", "revised", "other")]
    tiers = sorted({e.tier for e in entries if e.tier < 9})
    for tier in tiers:
        winners = {round(e.amount_rupees or 0, 2) for e in entries if e.tier == tier}
        larger = [e for e in pool if round(e.amount_rupees or 0, 2) > max(winners)]
        if len(winners) == 1 and (tier == 1 or not larger):
            for e in entries:
                if e.tier == tier:
                    e.is_operative = True
        break
    if not any(e.is_operative for e in entries):
        distinct = {round(e.amount_rupees or 0, 2) for e in pool}
        if len(distinct) == 1 and pool:
            for e in pool:
                e.is_operative = True  # the only non-reference, non-incidental amount in the order
    return entries


def financial_outcome(entries: list[FinancialEntry]) -> str:
    """OPERATIVE | NOT_STATED | AMBIGUOUS_REQUIRES_REVIEW"""
    if not entries:
        return "NOT_STATED"
    if any(e.is_operative for e in entries):
        return "OPERATIVE"
    candidates = [e for e in entries if e.role in ("sanctioned", "total", "state_share", "proposed", "revised", "other")]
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
            refs.append(GoReference(number, series, dept, date, relation, page.page_number,
                                    _snip(page.text, m.start(), m.end()), region, conf,
                                    f"GO_NUMBER_FULL@{region}"))
            if region == S.REFERENCES:
                first_in_read = False
    return refs
