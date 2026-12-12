"""Module 6 -- Metadata Extraction Engine.

Every value this module emits is a `FieldCandidate` carrying the page it came
from, the surrounding source text, character offsets and a confidence score.
There is deliberately no code path that produces a bare value: if a field
cannot be evidenced, it is simply absent, and the workbench shows it as
missing rather than guessing.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Iterable

from .. import audit
from ..db import utcnow
from . import finance as FINANCE
from . import patterns as P
from . import reconcile as RECONCILE
from . import schemes as SCHEMES
from . import semantics as SEM
from . import structure as STRUCT
from . import tables as TABLES
from . import understanding as UNDERSTAND
from .text import PageText, load_pages

# Record identity key (go_records UNIQUE(extraction_id, extractor_version)).
# Deliberately unchanged in BP02 so that no existing document is re-extracted
# into a second record; re-extraction must be an explicit, audited action.
EXTRACTOR_VERSION = "rules-1.0"
# Revision of the rules themselves, recorded in assessments and audit detail.
EXTRACTOR_REVISION = "rules-1.5-bp05"

CORE_FIELDS = ("go_number", "go_date", "department", "subject")
OPTIONAL_FIELDS = ("budget", "district", "scheme_name", "programme_name")
ALL_FIELDS = CORE_FIELDS + OPTIONAL_FIELDS

# Characters of context kept around a match as displayable evidence.
EVIDENCE_WINDOW = 120


@dataclass
class FieldCandidate:
    field_name: str
    value: str
    normalized_value: str
    source_page: int
    source_text: str
    char_start: int
    char_end: int
    confidence: float
    method: str


@dataclass
class ExtractedMetadata:
    fields: dict[str, FieldCandidate] = field(default_factory=dict)
    candidates: list[FieldCandidate] = field(default_factory=list)
    jurisdiction: "SEM.Jurisdiction | None" = None
    financials: list = field(default_factory=list)
    references: list = field(default_factory=list)
    understanding: dict = field(default_factory=dict)

    def value(self, name: str) -> str | None:
        found = self.fields.get(name)
        return found.normalized_value if found else None

    @property
    def missing_core_fields(self) -> list[str]:
        return [name for name in CORE_FIELDS if name not in self.fields]


def _evidence(text: str, start: int, end: int) -> str:
    left = max(0, start - EVIDENCE_WINDOW // 2)
    right = min(len(text), end + EVIDENCE_WINDOW)
    snippet = text[left:right].strip()
    return re.sub(r"\s+", " ", snippet)


def _page_weight(page_number: int) -> float:
    """Header fields live on page 1; a later-page match is likelier a citation
    of some *other* order, so it is scored down rather than trusted equally."""
    if page_number == 1:
        return 1.0
    if page_number == 2:
        return 0.75
    return 0.5


HEADER = "header"
REFERENCES = "references"
BODY = "body"

# How much a match in each region is trusted, per field. The "Read:" block
# cites other orders, so a GO number or date found there is almost certainly
# not this order's own -- the single biggest source of false positives on real
# GOs, and the reason region beats raw pattern precision in the scoring.
SUPPRESSED = 0.05  # address / signature / annexure text: kept as an alternative, never trusted
REGION_WEIGHTS: dict[str, dict[str, float]] = {
    "go_number": {HEADER: 1.0, REFERENCES: 0.22, BODY: 0.55, "signature": SUPPRESSED, "address": SUPPRESSED, "annexure": SUPPRESSED},
    "go_date": {HEADER: 1.0, REFERENCES: 0.22, BODY: 0.55, "signature": SUPPRESSED, "address": SUPPRESSED, "annexure": SUPPRESSED},
    "department": {HEADER: 1.0, REFERENCES: 0.45, BODY: 0.70, "signature": 0.2, "address": 0.1, "annexure": 0.2},
    "subject": {HEADER: 1.0, REFERENCES: 0.80, BODY: 0.80, "signature": 0.3, "address": 0.3, "annexure": 0.3},
}
DEFAULT_REGION_WEIGHT = {HEADER: 1.0, REFERENCES: 0.85, BODY: 1.0, "signature": 0.3, "address": 0.3, "annexure": 0.5}

# Region names recorded in `method` keep the historical vocabulary
# (header / references / body); the new structure adds signature/address/annexure.
_LEGACY_REGION = {
    STRUCT.HEADER: HEADER, STRUCT.ABSTRACT: HEADER, STRUCT.REFERENCES: REFERENCES,
    STRUCT.OPERATIVE: BODY, STRUCT.SIGNATURE: "signature", STRUCT.ADDRESS: "address", STRUCT.ANNEXURE: "annexure",
}


def page_regions(text: str) -> tuple[int | None, int | None]:
    """Offsets where the Read block and the ORDER body begin, if present."""
    read_match = P.READ_MARKER.search(text)
    order_match = P.ORDER_MARKER.search(text)
    return (
        read_match.start() if read_match else None,
        order_match.start() if order_match else None,
    )


def region_at(position: int, bounds: tuple[int | None, int | None], default: str = HEADER) -> str:
    read_start, order_start = bounds
    if order_start is not None and position >= order_start:
        return BODY
    if read_start is not None and position >= read_start:
        return REFERENCES
    return default


def _region_weight(field_name: str, region: str) -> float:
    return REGION_WEIGHTS.get(field_name, DEFAULT_REGION_WEIGHT)[region]


def _document_region_state(pages: list[PageText]) -> "STRUCT.DocumentStructure":
    """BP02: full region structure (header/abstract/references/operative/
    signature/address/annexure) with page-to-page carry."""
    return STRUCT.build(pages)


def _legacy_document_region_state(pages: list[PageText]) -> dict[int, tuple[tuple[int | None, int | None], str]]:
    """Per-page (read_start, order_start) bounds plus the region carried in
    from the end of the previous page.

    The "Read:" citation block and the operative ORDER: text routinely run
    on past a single OCR page, but the literal marker word only appears on
    the page where it starts -- every later page of that same block has no
    marker of its own, so without carrying the region forward it silently
    fell back to HEADER (full trust) for the rest of the document. That let
    OCR-garbled reference numbers on page 2+ outscore the real header value
    on page 1, confirmed on a real GO where a garbled Read-block digit run
    briefly outranked the true "No.300" header match.
    """
    state: dict[int, tuple[tuple[int | None, int | None], str]] = {}
    carry = HEADER
    for page in pages:
        bounds = page_regions(page.text)
        state[page.page_number] = (bounds, carry)
        read_start, order_start = bounds
        if order_start is not None:
            carry = BODY
        elif read_start is not None:
            carry = REFERENCES
    return state


def _positional_weight(
    field_name: str,
    page: PageText,
    position: int,
    region_state: "STRUCT.DocumentStructure",
) -> tuple[float, str]:
    """Combined page + region multiplier, and the region name for the audit."""
    region = _LEGACY_REGION[region_state.region(page.page_number, position)]
    return _page_weight(page.page_number) * _region_weight(field_name, region), region


# ---------------------------------------------------------------------------
# Field extractors
# ---------------------------------------------------------------------------
def extract_go_number(pages: Iterable[PageText]) -> list[FieldCandidate]:
    """Matches run against a Tamil-numeral-normalized copy of each page's
    text (see patterns.normalize_tamil_numerals) so a Tamil digit glyph
    inside a G.O. number line doesn't silently defeat the pattern -- but
    every stored evidence snippet still slices the page's ORIGINAL text.
    The normalization is a 1:1 character substitution, so match offsets are
    valid against both strings; this preserves the real OCR text as
    evidence per Third Eye's zero-hallucination principle while still
    recovering the number itself."""
    pages = list(pages)
    region_state = _document_region_state(pages)
    found: list[FieldCandidate] = []
    for page in pages:
        normalized_text = P.normalize_tamil_numerals(page.text)
        for match in P.GO_NUMBER_FULL.finditer(normalized_text):
            number = match.group("number")
            series_raw = match.group("series") or match.group("series2") or ""
            series = P.GO_SERIES_LABELS.get(series_raw.upper(), series_raw)
            # Sliced from the ORIGINAL page text at the same offsets (the
            # normalization is 1:1, so this is always valid) rather than
            # match.group(0) off the normalized copy, so a Tamil-digit
            # source line is never silently rewritten in the stored value.
            value = page.text[match.start():match.end()].strip()
            normalized = f"G.O.({series}) No.{number}" if series else f"G.O. No.{number}"

            # An explicit series is the strongest signal that this is the
            # order's own number rather than a reference to another one.
            base = 0.98 if series else 0.86
            weight, region = _positional_weight("go_number", page, match.start(), region_state)
            found.append(
                FieldCandidate(
                    field_name="go_number",
                    value=value,
                    normalized_value=normalized,
                    source_page=page.page_number,
                    source_text=_evidence(page.text, match.start(), match.end()),
                    char_start=match.start(),
                    char_end=match.end(),
                    confidence=round(base * weight, 4),
                    method=f"GO_NUMBER_FULL{'+series' if series else ''}@{region}",
                )
            )
        for match in P.GO_NUMBER_DOUBLE_MISREAD.finditer(normalized_text):
            number = match.group("number")
            series = P.GO_SERIES_LABELS.get(match.group("series").upper(), match.group("series"))
            weight, region = _positional_weight("go_number", page, match.start(), region_state)
            found.append(
                FieldCandidate(
                    field_name="go_number",
                    value=page.text[match.start():match.end()].strip(),
                    normalized_value=f"G.O.({series}) No.{number}",
                    source_page=page.page_number,
                    source_text=_evidence(page.text, match.start(), match.end()),
                    char_start=match.start(),
                    char_end=match.end(),
                    # Lower than GO_NUMBER_FULL's series tier (0.98): both
                    # letters of "G.O." being misread as digits is a weaker
                    # signal than one, even with the mandatory series+"No."
                    # context that rules out an ordinary decimal number.
                    confidence=round(0.80 * weight, 4),
                    method=f"GO_NUMBER_DOUBLE_MISREAD+series@{region}",
                )
            )
        if not found:
            for match in P.ORDER_NUMBER_LOOSE.finditer(page.text):
                weight, region = _positional_weight("go_number", page, match.start(), region_state)
                found.append(
                    FieldCandidate(
                        field_name="go_number",
                        value=match.group(0).strip(),
                        normalized_value=f"Order No.{match.group('number')}",
                        source_page=page.page_number,
                        source_text=_evidence(page.text, match.start(), match.end()),
                        char_start=match.start(),
                        char_end=match.end(),
                        confidence=round(0.55 * weight, 4),
                        method=f"ORDER_NUMBER_LOOSE@{region}",
                    )
                )
    return found


def _build_date(day: int, month: int, year: int) -> date | None:
    if year < 100:
        year += 2000 if year < 70 else 1900
    try:
        return date(year, month, day)
    except ValueError:
        return None


def extract_go_date(pages: Iterable[PageText]) -> list[FieldCandidate]:
    pages = list(pages)
    region_state = _document_region_state(pages)
    found: list[FieldCandidate] = []
    specs: tuple[tuple[re.Pattern[str], str, float, bool], ...] = (
        (P.DATE_NUMERIC_LABELLED, "DATE_NUMERIC_LABELLED", 0.97, False),
        (P.DATE_TEXTUAL_LABELLED, "DATE_TEXTUAL_LABELLED", 0.97, True),
        (P.DATE_NUMERIC_BARE, "DATE_NUMERIC_BARE", 0.62, False),
        (P.DATE_TEXTUAL_BARE, "DATE_TEXTUAL_BARE", 0.62, True),
    )
    for page in pages:
        for pattern, method, base, textual_month in specs:
            for match in pattern.finditer(page.text):
                day = int(match.group("day"))
                month_raw = match.group("month")
                month = P.MONTHS[month_raw.lower()] if textual_month else int(month_raw)
                parsed = _build_date(day, month, int(match.group("year")))
                if parsed is None:
                    continue
                # A GO cannot be dated in the future; that is a parse error
                # (usually a day/month swap) rather than a real value.
                if parsed > date.today():
                    continue
                weight, region = _positional_weight("go_date", page, match.start(), region_state)
                found.append(
                    FieldCandidate(
                        field_name="go_date",
                        value=match.group(0).strip(),
                        normalized_value=parsed.isoformat(),
                        source_page=page.page_number,
                        source_text=_evidence(page.text, match.start(), match.end()),
                        char_start=match.start(),
                        char_end=match.end(),
                        confidence=round(base * weight, 4),
                        method=f"{method}@{region}",
                    )
                )
    return found


def extract_department(pages: Iterable[PageText]) -> list[FieldCandidate]:
    pages = list(pages)
    region_state = _document_region_state(pages)
    found: list[FieldCandidate] = []
    for page in pages:
        for match in P.DEPARTMENT_HEADING.finditer(page.text):
            normalized = P.normalize_department(match.group("name"))
            if not normalized:
                continue
            base = 0.98 if P.is_known_department(normalized) else 0.80
            weight, region = _positional_weight("department", page, match.start(), region_state)
            found.append(
                FieldCandidate(
                    field_name="department",
                    value=re.sub(r"\s+", " ", match.group(0)).strip(" _|"),
                    normalized_value=normalized,
                    source_page=page.page_number,
                    source_text=_evidence(page.text, match.start(), match.end()),
                    char_start=match.start(),
                    char_end=match.end(),
                    confidence=round(base * weight, 4),
                    method=f"DEPARTMENT_HEADING@{region}",
                )
            )
        for match in P.DEPARTMENT_IN_ABSTRACT.finditer(page.text):
            normalized = P.normalize_department(match.group("name"))
            if not normalized or not P.is_known_department(normalized):
                continue
            weight, region = _positional_weight("department", page, match.start(), region_state)
            found.append(
                FieldCandidate(
                    field_name="department",
                    value=re.sub(r"\s+", " ", match.group(0)).strip(),
                    normalized_value=normalized,
                    source_page=page.page_number,
                    source_text=_evidence(page.text, match.start(), match.end()),
                    char_start=match.start(),
                    char_end=match.end(),
                    confidence=round(0.90 * weight, 4),
                    method=f"DEPARTMENT_IN_ABSTRACT@{region}",
                )
            )
    return found


_NOISE_TAIL_WORDS = re.compile(r"[\u0B80-\u0BFF]|\b(?:ee|se|ne|sm|pt|lk|sp|fp|pe|te|my|en|om|op|td)\b", re.IGNORECASE)


def clean_subject(raw: str) -> str:
    """BP02: the displayed subject ends where the abstract ends. The abstract
    closes with "Orders - Issued."; anything after it (dashed-line OCR noise,
    the department heading, signature text) is not part of the subject. The
    raw text stays in the evidence snippet."""
    text = re.sub(r"\s+", " ", raw).strip(" -–—\n_|")
    ends = list(P.ORDERS_ISSUED_TAIL.finditer(text))
    if ends:
        return text[: ends[0].end()].strip(" -–—")
    # No closing phrase: drop a trailing department heading and junk tokens.
    text = re.sub(r"\s*[A-Z][A-Z&.,'()\[\]\-/ ]{3,80}DEPARTMENT\s*$", "", text)
    words = text.split(" ")
    while words and _NOISE_TAIL_WORDS.search(words[-1]):
        words.pop()
    return " ".join(words).strip(" -–—")


def extract_subject(pages: Iterable[PageText]) -> list[FieldCandidate]:
    found: list[FieldCandidate] = []
    for page in pages:
        match = P.ABSTRACT_BLOCK.search(page.text)
        if match:
            body = clean_subject(match.group("body"))
            if body:
                found.append(
                    FieldCandidate(
                        field_name="subject",
                        value=body,
                        normalized_value=body,
                        source_page=page.page_number,
                        source_text=_evidence(page.text, match.start("body"), match.end("body")),
                        char_start=match.start("body"),
                        char_end=match.end("body"),
                        confidence=round(0.95 * _page_weight(page.page_number), 4),
                        method="ABSTRACT_BLOCK",
                    )
                )
                continue

        # No ABSTRACT label: fall back to the paragraph closing with
        # "Orders issued", which is the abstract in practice.
        tail = P.ORDERS_ISSUED_TAIL.search(page.text)
        if tail:
            start = page.text.rfind("\n\n", 0, tail.start())
            start = 0 if start == -1 else start + 2
            body = re.sub(r"\s+", " ", page.text[start : tail.end()]).strip(" -–—")
            if 15 <= len(body) <= 1200:
                found.append(
                    FieldCandidate(
                        field_name="subject",
                        value=body,
                        normalized_value=body,
                        source_page=page.page_number,
                        source_text=_evidence(page.text, start, tail.end()),
                        char_start=start,
                        char_end=tail.end(),
                        confidence=round(0.72 * _page_weight(page.page_number), 4),
                        method="ORDERS_ISSUED_TAIL",
                    )
                )
    return found


def extract_budget(pages: Iterable[PageText]) -> list[FieldCandidate]:
    """BP02: budget candidates come from structured financial entries with
    roles (sanctioned / total / state share ...). Salaries, premiums, unit
    rates, fees, component lines and amounts cited from older GOs are never
    candidates. Magnitude and repetition play no part: only an entry the
    structured pass identified as the *operative* amount gets the "+operative"
    marker that makes it eligible as the record's budget."""
    pages = list(pages)
    found: list[FieldCandidate] = []
    for e in SEM.extract_financials(pages, STRUCT.build(pages)):
        if e.role_type not in SEM.OPERATIVE_ROLES or e.amount_rupees is None:
            continue
        found.append(
            FieldCandidate(
                field_name="budget",
                value=e.amount_text,
                normalized_value=f"{e.amount_rupees:.2f}",
                source_page=e.page,
                source_text=e.text,
                char_start=0,
                char_end=0,
                confidence=0.95 if e.is_operative else 0.40,
                method=f"MONEY_{e.role_type}@{_LEGACY_REGION.get(e.region, e.region)}" + ("+operative" if e.is_operative else ""),
            )
        )
    return found


def extract_district(pages: Iterable[PageText]) -> list[FieldCandidate]:
    """BP02: the legacy single `district` field is produced only for an order
    that explicitly applies to exactly one district. Multi-district and
    statewide orders carry their jurisdiction in go_jurisdiction instead;
    address, institution and annexure mentions never become a district."""
    pages = list(pages)
    j = SEM.extract_jurisdiction(pages, STRUCT.build(pages))
    if j.jurisdiction_type != SEM.SINGLE or not j.districts:
        return []
    d = j.districts[0]
    return [
        FieldCandidate(
            field_name="district", value=d.district, normalized_value=d.district, source_page=d.page,
            source_text=d.text, char_start=0, char_end=0, confidence=round(j.confidence, 4),
            method="JURISDICTION_EXPLICIT_DISTRICT",
        )
    ]


_GENERIC_SCHEME_NAMES = {
    "project", "mission", "scheme", "programme", "thittam", "yojana", "plan scheme", "the project", "the mission",
    "centrally sponsored plan scheme", "centrally sponsored scheme", "state scheme",
}


def _abstract_reading(pages):
    subjects = [c for c in extract_subject(pages) if c.method == "ABSTRACT_BLOCK"]
    if not subjects:
        return None, None
    s = subjects[0]
    return s, SCHEMES.read_abstract(s.value)


def _from_abstract(field_name, value, subject, method, confidence):
    return FieldCandidate(field_name=field_name, value=value, normalized_value=value, source_page=subject.source_page,
                          source_text=subject.source_text if value in subject.source_text else subject.value[:400],
                          char_start=subject.char_start, char_end=subject.char_end, confidence=confidence, method=method)


def extract_programme_name(pages: Iterable[PageText]) -> list[FieldCandidate]:
    """BP03: the specific activity named in the abstract (distinct from the
    broader scheme or mission)."""
    subject, reading = _abstract_reading(list(pages))
    if reading is None or not reading.programme:
        return []
    squash = lambda t: re.sub(r"[^a-z]", "", t.lower())
    programme = UNDERSTAND.concise_programme(reading.programme)
    if reading.parent_scheme and squash(reading.parent_scheme) in squash(programme):
        return []  # an action on the scheme itself, not a separate programme
    return [_from_abstract("programme_name", programme, subject, "ABSTRACT_SEGMENT", 0.8)]


def extract_scheme_name(pages: Iterable[PageText]) -> list[FieldCandidate]:
    """BP02: scheme/programme from the abstract (strongest) or operative text.
    Letter-writer projects in the Read block, addressee organisations,
    committee tables, address blocks and generic words ("Project") are not
    schemes."""
    pages = list(pages)
    subject, reading = _abstract_reading(pages)
    if reading is not None and reading.parent_scheme:
        return [_from_abstract("scheme_name", reading.parent_scheme, subject, "ABSTRACT_SCHEME", 0.9)]
    structure = STRUCT.build(pages)
    found: list[FieldCandidate] = []
    for page in pages:
        for match in P.SCHEME_NAME.finditer(page.text):
            region = structure.region(page.page_number, match.start())
            if region in (STRUCT.REFERENCES, STRUCT.SIGNATURE, STRUCT.ADDRESS, STRUCT.ANNEXURE):
                continue
            value = (match.group("name") or match.group("name2") or "").strip()
            while True:
                stripped = P.SCHEME_LEADING_FILLER.sub("", value)
                if stripped == value:
                    break
                value = stripped
            value = re.sub(r"^(?:From|To)\s+the\s+", "", re.sub(r"^ABSTRACT\s+", "", re.sub(r"\s+", " ", value))).strip()
            if len(value) < 6 or value.lower() in _GENERIC_SCHEME_NAMES or value.lower().startswith(("abstract ", "member ", "mission directorate", "directorate")):
                continue
            line_start = page.text.rfind("\n", 0, match.start()) + 1
            if re.match(r"\s*(?:The\s+)?(?:Project|Mission|Managing)\s+Director", page.text[line_start:match.start()] + value, re.I) and region != STRUCT.ABSTRACT:
                continue  # an official's title, not a scheme
            keyword = bool(re.search(r"\b(Scheme|Thittam|Mission|Yojana|Programme|Project)\b", value, re.I))
            base = 0.85 if region == STRUCT.ABSTRACT else 0.55
            if not keyword:
                base -= 0.2
            found.append(
                FieldCandidate(
                    field_name="scheme_name", value=value, normalized_value=value,
                    source_page=page.page_number, source_text=_evidence(page.text, match.start(), match.end()),
                    char_start=match.start(), char_end=match.end(), confidence=round(base, 4),
                    method=f"SCHEME_NAME@{_LEGACY_REGION.get(region, region)}" + ("+keyword" if keyword else "+quoted"),
                )
            )
    return found


EXTRACTORS: dict[str, Callable[[Iterable[PageText]], list[FieldCandidate]]] = {
    "go_number": extract_go_number,
    "go_date": extract_go_date,
    "department": extract_department,
    "subject": extract_subject,
    "budget": extract_budget,
    "district": extract_district,
    "scheme_name": extract_scheme_name,
    "programme_name": extract_programme_name,
}


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------
def _agreement_adjust(candidates: list[FieldCandidate]) -> list[FieldCandidate]:
    """Reward corroboration, penalise contradiction.

    Several matches normalizing to the same value is evidence the reading is
    right. Several matches disagreeing means the extractor is guessing, and
    the winner's confidence should reflect that so it surfaces for review.
    """
    if not candidates:
        return candidates
    tally: dict[str, int] = {}
    strongest: dict[str, float] = {}
    for candidate in candidates:
        key = candidate.normalized_value
        tally[key] = tally.get(key, 0) + 1
        strongest[key] = max(strongest.get(key, 0.0), candidate.confidence)

    adjusted: list[FieldCandidate] = []
    for candidate in candidates:
        confidence = candidate.confidence
        support = tally[candidate.normalized_value]
        if support > 1:
            confidence = min(confidence + min((support - 1) * 0.02, 0.06), 0.99)

        # Penalise by how CLOSE the best rival reading is, not by how many
        # rivals exist. A GO that cites five other orders is not ambiguous;
        # one with a single equally-plausible alternative genuinely is.
        rival = max(
            (score for value, score in strongest.items() if value != candidate.normalized_value),
            default=0.0,
        )
        if rival > 0 and candidate.confidence > 0:
            ratio = min(rival / candidate.confidence, 1.0)
            confidence *= 1.0 - 0.15 * ratio

        adjusted.append(
            FieldCandidate(**{**candidate.__dict__, "confidence": round(confidence, 4)})
        )
    return adjusted


def select_best(candidates: list[FieldCandidate]) -> FieldCandidate | None:
    if not candidates:
        return None
    ranked = _agreement_adjust(candidates)
    # Ties break toward the earliest page, then the earliest position.
    return max(
        ranked,
        key=lambda c: (c.confidence, -c.source_page, -c.char_start),
    )


_HEADER_ONLY_FIELDS = ("go_number", "go_date")


def _add_accounting_components(financials: list, schedules: list[dict]) -> None:
    """BP05: every head of account that makes up the sanction is its own entry,
    traced to its table cell. Lines printed without "Rs." are otherwise lost."""
    for part in FINANCE.accounting_components(schedules):
        cell = part["cell"]
        entry = next((e for e in financials if e.page == cell["page"] and e.amount_rupees == part["amount"] and not e.is_operative), None)
        if entry is None:
            entry = SEM.FinancialEntry(
                amount_text=part["as_read"], amount_rupees=part["amount"], role="component", purpose=None, period=None, status=None,
                is_operative=False, page=cell["page"], text=part["label"], region="operative", role_type="OTHER",
                details={"sentence": f"{part['label']} : {part['as_read']}", "current_order": True})
            financials.append(entry)
        entry.role, entry.role_type, entry.status = "component", "OTHER", None
        entry.details.update(stage=FINANCE.SCHEDULE, event=FINANCE.ACCOUNTING, table_cell=cell, accounting_head=part["label"],
                             accounting={k: part[k] for k in ("position", "count", "schedule_total", "rows_add_up")})


def extract_metadata(pages: list[PageText], tables: "list[dict] | None" = None) -> ExtractedMetadata:
    """Run every field extractor over the page text.

    BP02 rules on top of the per-field extractors:
    - go_number / go_date winners must come from the header region. Matches in
      the Read block, operative text, address, signature or annexure remain
      candidates (alternatives for the reviewer) but can never be the order's
      own number or date: BP01 record 11's cited 2009 GO-245 became the
      identity when the header match failed.
    - budget is set only from an operative amount, never forced.
    """
    pages = list(pages)
    result = ExtractedMetadata()
    for field_name, extractor in EXTRACTORS.items():
        candidates = _agreement_adjust(extractor(pages))
        result.candidates.extend(candidates)
        eligible = candidates
        if field_name in _HEADER_ONLY_FIELDS:
            eligible = [c for c in candidates if c.method.endswith("@" + HEADER)]
        elif field_name == "budget":
            eligible = [c for c in candidates if "+operative" in c.method]
        best = select_best(eligible)
        if best is not None:
            result.fields[field_name] = best
    structure = STRUCT.build(pages)
    result.jurisdiction = SEM.extract_jurisdiction(pages, structure)
    financials = SEM.extract_financials(pages, structure)
    subject = result.fields.get("subject")
    subject_text = subject.value if subject else ""
    own = result.fields.get("go_number")
    own_number = re.sub(r"[^0-9]", "", own.normalized_value.split("No.")[-1]) if own else None
    result.references = SEM.extract_references(
        pages, structure, own_number=own_number,
        doc_text_has_amendment=bool(re.search(r"\bamendment\b|\bamended\b", subject_text, re.I)),
        doc_has_corrigendum=bool(re.search(r"corrigendum", subject_text, re.I)),
    )
    # BP05: what the order does. Tables may mark a figure as a schedule row, so
    # relationships between figures are recorded after it.
    department = result.fields.get("department")
    result.understanding = UNDERSTAND.analyse(
        pages, structure, tables=tables or [], references=result.references, financials=financials, jurisdiction=result.jurisdiction,
        department=department.value if department else None,
        doc_is_amendment=bool(re.search(r"\bamendment\b|\bamended\b|corrigendum", subject_text, re.I)))
    _add_accounting_components(financials, result.understanding["schedules"])
    result.financials = RECONCILE.link(financials)
    # A garbled section code is held apart in understanding["department"]; the
    # field keeps the printed heading and its normalized value names only the
    # department.
    return result


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
def _persist_normalized_pages(conn: sqlite3.Connection, extraction_id: int, pages: list[PageText]) -> None:
    """Audit trail for Tamil numeral normalization (Phase 3): writes
    `extraction_pages.normalized_text` for any page where normalization
    actually changed something, so both the original OCR text (`text`,
    never touched) and the normalized text extraction ran against are
    visible side by side. Idempotent -- re-running recomputes the same
    value."""
    for page in pages:
        normalized = P.normalize_tamil_numerals(page.text)
        if normalized == page.text:
            continue
        conn.execute(
            "UPDATE extraction_pages SET normalized_text = ? WHERE extraction_id = ? AND page_number = ?",
            (normalized, extraction_id, page.page_number),
        )


def extract_and_store(
    conn: sqlite3.Connection,
    extraction_id: int,
    *,
    actor: str = audit.SYSTEM_ACTOR,
) -> int:
    """Build a GO record with evidence-bound fields. Returns the record id."""
    row = conn.execute(
        """
        SELECT e.document_id, d.source_id
          FROM extractions e
          JOIN documents d ON d.id = e.document_id
         WHERE e.id = ?
        """,
        (extraction_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no extraction with id {extraction_id}")

    existing = conn.execute(
        "SELECT id FROM go_records WHERE extraction_id = ? AND extractor_version = ?",
        (extraction_id, EXTRACTOR_VERSION),
    ).fetchone()
    if existing is not None:
        return int(existing["id"])

    pages = load_pages(conn, extraction_id)
    _persist_normalized_pages(conn, extraction_id, pages)
    metadata = extract_metadata(pages, TABLES.load(conn, extraction_id))

    cur = conn.execute(
        """
        INSERT INTO go_records
            (extraction_id, document_id, source_id, extractor_version, status, created_at)
        VALUES (?, ?, ?, ?, 'pending', ?)
        """,
        (
            extraction_id,
            int(row["document_id"]),
            int(row["source_id"]),
            EXTRACTOR_VERSION,
            utcnow(),
        ),
    )
    record_id = int(cur.lastrowid)

    now = utcnow()
    for candidate in metadata.fields.values():
        conn.execute(
            """
            INSERT INTO go_fields
                (record_id, field_name, value, normalized_value, source_page, source_text,
                 char_start, char_end, confidence, method, origin, created_at, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'extracted', ?, ?)
            """,
            (
                record_id,
                candidate.field_name,
                candidate.value,
                candidate.normalized_value,
                candidate.source_page,
                candidate.source_text,
                candidate.char_start,
                candidate.char_end,
                candidate.confidence,
                candidate.method,
                now,
                actor,
            ),
        )

    from .. import go_identity

    go_identity.compute_identity(conn, record_id)

    winners = {(c.field_name, c.normalized_value) for c in metadata.fields.values()}
    for candidate in metadata.candidates:
        if (candidate.field_name, candidate.normalized_value) in winners:
            continue
        conn.execute(
            """
            INSERT INTO go_field_candidates
                (record_id, field_name, value, source_page, source_text, confidence, method)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record_id,
                candidate.field_name,
                candidate.value,
                candidate.source_page,
                candidate.source_text,
                candidate.confidence,
                candidate.method,
            ),
        )

    audit.record(
        conn,
        action="metadata.extracted",
        entity_type="go_record",
        entity_id=record_id,
        actor=actor,
        detail={
            "extraction_id": extraction_id,
            "extractor_version": EXTRACTOR_VERSION,
            "extractor_revision": EXTRACTOR_REVISION,
            "fields_found": sorted(metadata.fields),
            "missing_core_fields": metadata.missing_core_fields,
        },
    )
    persist_structured(conn, record_id, metadata)
    conn.execute("INSERT INTO record_understanding (record_id, revision, payload, created_at) VALUES (?, ?, ?, ?)",
                 (record_id, UNDERSTAND.REVISION, json.dumps(metadata.understanding, ensure_ascii=False), utcnow()))
    from .. import assessment

    assessment.assess_and_store(conn, record_id, actor=actor)
    return record_id


def persist_structured(conn: sqlite3.Connection, record_id: int, metadata: ExtractedMetadata) -> None:
    """Writes jurisdiction, financial entries and cited-GO references for a
    record. Human-corrected jurisdiction (origin='corrected') is never
    overwritten; the system rows for the other tables are only written on
    first extraction (callers must not call this for an existing record)."""
    now = utcnow()
    j = metadata.jurisdiction
    if j is not None:
        existing = conn.execute("SELECT id, origin FROM go_jurisdiction WHERE record_id = ?", (record_id,)).fetchone()
        if existing is None:
            cur = conn.execute(
                """
                INSERT INTO go_jurisdiction
                    (record_id, jurisdiction_type, evidence_page, evidence_text, evidence_region,
                     confidence, method, origin, created_at, conditions)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'extracted', ?, ?)
                """,
                (record_id, j.jurisdiction_type, j.evidence_page, j.evidence_text, j.evidence_region,
                 j.confidence, j.method, now, json.dumps(j.conditions, ensure_ascii=False)),
            )
            jid = int(cur.lastrowid)
            for d in j.districts:
                conn.execute(
                    "INSERT INTO go_jurisdiction_districts (jurisdiction_id, district, source_page, source_text, region)"
                    " VALUES (?, ?, ?, ?, ?)",
                    (jid, d.district, d.page, d.text, d.region),
                )
    for e in metadata.financials:
        conn.execute(
            """
            INSERT INTO go_financial_entries
                (record_id, amount_text, amount_rupees, currency, role, purpose, period, status,
                 is_operative, source_page, source_text, region, created_at, role_type, funding_source, details)
            VALUES (?, ?, ?, 'INR', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (record_id, e.amount_text, e.amount_rupees, e.role, e.purpose, e.period, e.status,
             bool(e.is_operative), e.page, e.text, e.region, now, e.role_type, e.funding_source, json.dumps(e.details, ensure_ascii=False)),
        )
    for r in metadata.references:
        conn.execute(
            """
            INSERT INTO go_references
                (record_id, ref_number, ref_series, ref_department, ref_date, relation_type,
                 source_page, source_text, region, confidence, method, created_at, relationship_type)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (record_id, r.ref_number, r.ref_series, r.ref_department, r.ref_date, r.relation_type,
             r.page, r.text, r.region, r.confidence, r.method, now, r.relationship_type),
        )


def load_fields(conn: sqlite3.Connection, record_id: int) -> dict[str, sqlite3.Row]:
    """Current (non-superseded) field rows, keyed by field name."""
    rows = conn.execute(
        """
        SELECT * FROM go_fields
         WHERE record_id = ? AND superseded_by IS NULL
         ORDER BY field_name, id
        """,
        (record_id,),
    ).fetchall()
    return {r["field_name"]: r for r in rows}
