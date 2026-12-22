"""Procurement and file references (BP10 design 3.1).

A reference is shown exactly as the page prints it. Its kind comes only from the
words attached to that occurrence. It proves nothing but that the order prints
it: no award, contract or contractor is ever implied.
"""

from __future__ import annotations

import re

PROCUREMENT_KINDS = ("TENDER", "RATE_CONTRACT", "LOA", "PURCHASE_ORDER", "WORK_ORDER", "QUOTATION")
FILE_KINDS = ("PROPOSAL", "LETTER", "PROCEEDINGS", "FINANCE_FILE", "UNKNOWN")

# One segment of a reference, and the slash that joins two (OCR may space it or
# break the line there).
# A segment may break after a hyphen at the end of a line ("...2026-\nNAM").
_SEG = r"(?:[A-Za-z0-9&](?:[A-Za-z0-9&.]|-(?:[ \t]*\n[ \t]*(?=[A-Za-z0-9]))?)*(?:\(\d{1,3}\))?)"
_JOIN = r"[ \t]?/[ \t]*\n?[ \t]*"
_SLASHED = re.compile(rf"(?<![\w/]){_SEG}(?:{_JOIN}{_SEG}){{1,8}}")

# Words that announce a reference, so that one with a single slash still counts.
_LABEL = re.compile(
    r"(?:LOA[\s\-]*Ref(?:erence)?\.?\s*No|E[\s\-]?TENDER\s*NO|Online\s+Tender|contract\s+ref|Ref\.?\s*No|Ref\s*:|LOA\s*Ref|"
    r"letter\s*(?:Ref\.?\s*)?(?:F\.?\s*)?No|[e@][\.\s\-]{0,2}file[\.\s]*No|Proceedings\s*(?:No|Rc\.?\s*No)|Lr\.?\s*No|Ref|No)"
    r"\s*[.:]*\s*\n?\s*$", re.I)
_STRONG_LABEL = re.compile(r"(?:Ref|Tender|letter|[e@][\.\s\-]{0,2}file|Proceedings|Lr)[\s\S]{0,14}$", re.I)

# The nearest of these before the reference names its kind.
_CUES = (
    ("RATE_CONTRACT", r"rate\s+contract"), ("LOA", r"\bLOA\b|letter\s+of\s+acceptance"),
    ("TENDER", r"\b(?:e-?)?tender\b"), ("PURCHASE_ORDER", r"purchase\s+order"), ("WORK_ORDER", r"work\s+order"),
    ("QUOTATION", r"\bquotation\b"), ("FINANCE_FILE", r"[e@][\.\s\-]{0,2}file"), ("PROCEEDINGS", r"proceedings"),
    ("LETTER", r"\bletter\b|\bLr\.|Ref\.?\s*No|\bRef\b"),
)
_DATE_AFTER = re.compile(r"^[\s,;)]*(?:dated|dt)\s*[.:;]*\s*(\d{1,2})\s*[.\-/]\s*(\d{1,2})\s*[.\-/]\s*(\d{4})", re.I)
_DATE_ONLY = re.compile(r"^\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}$")
_BODIES = ("TNMSC", "TNHSP", "NHM", "NHM-TN", "NRHM", "TNUHSP", "NAM")


def match_key(printed: str) -> str:
    """For comparing only, never for display: case, spacing and dash style are
    ignored; the suffix stays."""
    key = re.sub(r"\s+", "", printed).upper()
    key = re.sub(r"[‐-―−]", "-", key)
    return key.rstrip(".,;:-/)")


def display_form(printed: str) -> str:
    """facts-1.2: the reference with OCR and line-break spacing around its
    slashes removed ("E1314/VEH/RC/TNMSC/ ENGG/2025-1" -> "E1314/VEH/RC/TNMSC/ENGG/2025-1").
    Case and every character are kept; the printed form is stored unchanged."""
    return re.sub(r"\s+", " ", re.sub(r"\s*/\s*", "/", printed or "")).strip()


def parts(printed: str) -> dict:
    """What the reference's own segments say. Parsing never fails; a part it
    cannot tell is left empty."""
    segments = [s.strip() for s in match_key(printed).split("/") if s.strip()]
    out = {"prefix": None, "serial": None, "groups": [], "body": None, "year": None, "suffix": None}
    if not segments:
        return out
    first = re.match(r"^([A-Z]{0,4})-?(\d+)", segments[0])
    if first:
        out["prefix"], out["serial"] = first.group(1) or None, first.group(2)
    else:
        out["body"] = segments[0] if segments[0] in _BODIES else None
    for segment in segments[1:]:
        year = re.match(r"^(20\d{2})(?:-(.+))?$", segment)
        if year:
            out["year"], out["suffix"] = year.group(1), year.group(2)
        elif segment in _BODIES and not out["body"]:
            out["body"] = segment
        elif segment.isdigit() and out["serial"] is None:
            out["serial"] = segment
        else:
            out["groups"].append(segment)
    named = [b for b in ("TNMSC", "TNHSP", "TNUHSP") if b in segments]
    if named and out["body"] != named[0]:
        out["groups"] = [g for g in out["groups"] if g != named[0]] + ([out["body"]] if out["body"] else [])
        out["body"] = named[0]
    return out


def _is_reference(candidate: str, before: str) -> bool:
    compact = re.sub(r"\s+", "", candidate)
    slashes = compact.count("/")
    if not re.search(r"\d", compact) or _DATE_ONLY.match(compact) or re.match(r"^[\d,./\-]+-$", compact):
        return False
    if re.search(r"(?:Rs\.?|₹)\s*$", before) or re.match(r"^\d{1,3}(?:,\d{2,3})+", compact):
        return False
    labelled = bool(_LABEL.search(before[-40:])) and bool(_STRONG_LABEL.search(before[-40:]))
    if labelled:
        return True
    # Unlabelled text must look like a file number: two slashes, a segment with
    # letters, and a year or a long serial.
    return slashes >= 2 and bool(re.search(r"[A-Za-z]{2}", compact)) and bool(re.search(r"(?:20\d{2}|\d{3,})", compact))


def _kind(before: str) -> str:
    window = before[-90:]
    best, position = "UNKNOWN", -1
    for kind, pattern in _CUES:
        for m in re.finditer(pattern, window, re.I):
            # "Ref" alone is the weakest cue: a named instrument before it wins
            weight = m.end() - (60 if kind == "LETTER" and not re.search(r"letter|Lr", m.group(0), re.I) else 0)
            if weight > position:
                best, position = kind, weight
    if best == "LETTER" and re.search(r"proposal", before[-200:], re.I) and not re.search(r"\bletter\s*no", window[-30:], re.I):
        best = "PROPOSAL"
    return best


def _described(before: str) -> str | None:
    """The words that introduce the reference, as printed ("TNMSC rate Contract ref")."""
    tail = re.sub(r"\s+", " ", before[-60:]).strip()
    m = re.search(r"(?:[A-Z][\w.\-]*\s+){0,4}(?:rate\s+contract\s+ref\w*|LOA[\s\-]*Ref\w*\.?\s*No|Ref\.?\s*No|"
                  r"[e@]\.?\s*file\s*No|Lr\.?\s*No|Proceedings\s*No)\W*$", tail, re.I)
    return m.group(0).strip(" :.") if m else None


def _quote(text: str, start: int, end: int) -> str:
    return re.sub(r"\s+", " ", text[max(0, start - 70):min(len(text), end + 40)]).strip()


def find_references(pages: list) -> list[dict]:
    """One entry per distinct reference on the order, with every place it is
    printed. If the places name it differently, its kind is left for a person."""
    found: dict[str, dict] = {}
    for page in pages:
        text = page.text
        for m in _SLASHED.finditer(text):
            printed = m.group(0).rstrip(".,;:-")
            before = text[max(0, m.start() - 220):m.start()]
            # A label can sit inside the match's own first segment ("No.123/AB/2026")
            head = re.match(r"^(?:e?\.?file\.?)?(?:(?:Ref|No|Lr)\.?(?=\d))+|^(?:(?:F|Ref|No|Lr)\.)+", printed, re.I)
            if head:
                before, printed = before + head.group(0), printed[head.end():]
            if not _is_reference(printed, before):
                continue
            date = _DATE_AFTER.match(text[m.start() + len(m.group(0).rstrip(".,;:-")):][:60])
            described = _kind(before)
            printed = re.sub(r"[ \t]*\n[ \t]*", " ", printed)
            entry = found.setdefault(match_key(printed), {
                "match_key": match_key(printed), "printed_text": printed, "occurrences": [], **parts(printed)})
            entry["occurrences"].append({
                "page": page.page_number, "printed_text": printed, "quote": _quote(text, m.start(), m.end()),
                "kind_suggested": described, "described_as": _described(before),
                "date_printed": f"{date.group(3)}-{int(date.group(2)):02d}-{int(date.group(1)):02d}" if date else None})
    out = []
    for entry in found.values():
        said = {o["kind_suggested"] for o in entry["occurrences"]}
        procurement = said & set(PROCUREMENT_KINDS)
        entry["kind_reason"] = None
        if procurement == {"RATE_CONTRACT", "LOA"}:
            # facts-1.2: a letter of acceptance under a rate contract is cited by
            # the contract's own number. The reference is the rate contract;
            # each place keeps the words it was printed with.
            kind, group = "RATE_CONTRACT", "PROCUREMENT"
            pages_rc = sorted({o["page"] for o in entry["occurrences"] if o["kind_suggested"] == "RATE_CONTRACT"})
            pages_loa = sorted({o["page"] for o in entry["occurrences"] if o["kind_suggested"] == "LOA"})
            entry["kind_reason"] = (f"named a rate contract on page {', '.join(map(str, pages_rc))} and cited as the LOA "
                                    f"reference on page {', '.join(map(str, pages_loa))}: the LOA is cited by the rate "
                                    f"contract's number")
        elif procurement:
            kind = procurement.pop() if len(procurement) == 1 else "UNKNOWN"
            group = "PROCUREMENT"
        else:
            named = said - {"UNKNOWN", "LETTER"} or said - {"UNKNOWN"}
            kind, group = (sorted(named)[0] if named else "UNKNOWN"), "FILE"
        entry["kind"], entry["kind_group"] = kind, group
        entry["kinds_disagree"] = len(said & set(PROCUREMENT_KINDS)) > 1 and not entry["kind_reason"]
        entry["display"] = display_form(entry["printed_text"])
        entry["date"] = next((o["date_printed"] for o in entry["occurrences"] if o["date_printed"]), None)
        out.append(entry)
    return out
