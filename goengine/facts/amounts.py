"""Typed amounts (BP10 design 3.4): each figure under the meaning the order gives
it. Built on the existing reading of amounts (extraction/semantics.py), whose
roles and sentence events decide the type; a few instruments it does not name
are recognised here. The existing budget field is untouched.
"""

from __future__ import annotations

import re

from ..extraction import semantics as SEM
from ..extraction import structure as STRUCT

TYPES = ("SANCTION", "EARMARK", "ESTIMATE", "PROPOSED", "ANNOUNCED", "CENTRAL_APPROVAL", "STATE_SHARE",
         "CENTRAL_SHARE", "UNIT_PRICE", "TAX", "TENDER_VALUE", "ORDER_VALUE", "RELEASE", "PAYMENT",
         "REMUNERATION", "DELEGATED_LIMIT", "DEPOSIT", "OTHER", "UNCLASSIFIED")

_BY_ROLE = {SEM.DELEGATED: "DELEGATED_LIMIT", SEM.UNIT: "UNIT_PRICE", SEM.PER_BENEFICIARY: "UNIT_PRICE",
            SEM.SALARY: "REMUNERATION"}
_GOI = r"Government\s+of\s+India|\bGoI\b|\bPIP\b|\bRoP\b"


def _amount_in(sentence: str, amount_text: str) -> tuple[str, str]:
    """The words just before and just after the figure, in its own sentence."""
    digits = re.sub(r"(?:Rs\.?|₹)\s*", "", amount_text or "").split("/")[0].strip()
    at = sentence.find(digits) if digits else -1
    if at < 0:
        return sentence[:200], sentence[:200]
    return sentence[max(0, at - 160):at], sentence[at + len(digits):at + len(digits) + 90]


def classify(entry) -> str:
    """The type the order's own words give this figure; UNCLASSIFIED when they
    give none."""
    details = entry.details or {}
    sentence = details.get("sentence") or entry.text or ""
    before, after = _amount_in(sentence, entry.amount_text)
    event, stage, share = details.get("event"), details.get("stage"), details.get("share")

    if re.search(r"\bEMD\b|earnest\s+money|security\s+deposit", before[-90:], re.I):
        return "DEPOSIT"
    if re.search(r"value\s+put\s+to\s+tender|tender\s+value", before, re.I):
        return "TENDER_VALUE"
    if re.search(r"(?:purchase|work)\s+order\s+value|value\s+of\s+the\s+order", before, re.I):
        return "ORDER_VALUE"
    if re.search(r"\b(?:GST|tax)\s+(?:of|amount(?:ing)?\s+to)\s*(?:Rs\.?)?\s*$", before, re.I):
        return "TAX"
    if entry.role_type in _BY_ROLE:
        return _BY_ROLE[entry.role_type]
    # facts-1.2: the price of one item ("Cost of one ... is Rs.20.71 lakh")
    figure = re.sub(r"(?:Rs\.?|₹)\s*", "", entry.amount_text or "").split("/")[0].strip()
    if figure and re.search(r"\bcost\s+of\s+(?:one|each|a\s+single|1)\b(?:(?!\.\s+[A-Z]|\btotal\b|(?:Rs\.?|₹)\s*\d)[\s\S]){0,260}?(?:Rs\.?|₹)?\s*"
                            + re.escape(figure), sentence, re.I):
        return "UNIT_PRICE"
    # facts-1.2: what a proposer or a committee asks for, reported in the
    # recitals, is proposed, not sanctioned by this order: "the Committee
    # recommended for procurement ... for a total cost of Rs.X", "... for a sum
    # of Rs.Y which will be sanctioned by" another body, "in addition 150
    # monitors for cost of Rs.Z". The total the recitals work out stays an
    # estimate (handled below).
    if not entry.is_operative and not re.search(r"works?\s+out\s*(?:to\s*)?(?:Rs\.?|₹)?\s*$", before, re.I) and (
            re.search(r"\brecommend\w*\b", sentence, re.I)
            or re.search(r"^\W{0,4}which\s+will\s+be\s+sanctioned\s+by|^\W{0,4}to\s+be\s+sanctioned\s+by", after, re.I)
            or re.search(r"\bfor\s+(?:a\s+)?(?:total\s+)?cost\s+of\s*(?:Rs\.?|₹)?\s*$", before[-90:], re.I)):
        return "PROPOSED"
    # An announced figure: the legislature announcement being implemented,
    # usually quoted in Tamil ("... மதிப்பீட்டில்", at an estimate of).
    if stage == SEM_ANNOUNCEMENT or re.search(r"மதிப்பீட்டில்|ஒன்றிற்கு|ஒதுக்கீடு", sentence) \
            or re.search(r"\bannounc\w+", before[-120:], re.I):
        return "ANNOUNCED"
    if re.search(r"(?:from|out\s+of)\s+the\s+(?:available|above)\b[^.]{0,60}(?:cost|amount|fund)", sentence, re.I) \
            and re.search(r"shall\s+be\s+sanctioned|for\s+an\s+amount\s+of|a\s+sum\s+of", before[-120:], re.I):
        return "EARMARK"
    if re.search(r"works?\s+out\s*(?:to\s*)?(?:Rs\.?|₹)?\s*$|estimated?\s+(?:cost|expenditure|amount)?[^.]{0,30}$", before, re.I):
        return "ESTIMATE"
    if entry.role_type == SEM.APPROVED and re.search(_GOI, sentence, re.I) and event != "sanctioned":
        return "CENTRAL_APPROVAL"
    if re.search(_GOI, sentence, re.I) and re.search(r"(?:has\s+)?approved[^.]{0,80}$", before, re.I):
        return "CENTRAL_APPROVAL"
    if share == "central":
        return "CENTRAL_SHARE"
    if event in ("sanctioned", "sanctioned and released") or re.search(
            r"(?:accord\w*|hereby)\s+(?:its\s+)?(?:administrative\s+)?(?:and\s+financial\s+)?sanction|"
            r"at\s+(?:a|an)\s+(?:total\s+)?(?:cost|outlay)\s+of\s*(?:Rs\.?|₹)?\s*$|sanction(?:ed)?[^.]{0,60}$", before, re.I):
        return "SANCTION"
    if share == "state":
        return "STATE_SHARE"
    if entry.role_type == SEM.RELEASED or event == "released":
        return "RELEASE"
    if entry.role_type == SEM.PROPOSED or event == "requested" or re.search(r"propos\w+", before[-100:], re.I):
        return "PROPOSED"
    if entry.role_type == SEM.ESTIMATED or event in ("estimated", "calculated"):
        return "ESTIMATE"
    if entry.role_type == SEM.APPROVED:
        return "CENTRAL_APPROVAL" if re.search(_GOI, sentence, re.I) else "UNCLASSIFIED"
    if entry.role_type == SEM.SANCTIONED:
        return "SANCTION"
    if re.search(r"\bpaid\b|payment\s+of\s*(?:Rs\.?)?\s*$", before[-60:], re.I):
        return "PAYMENT"
    return "UNCLASSIFIED"


SEM_ANNOUNCEMENT = "announcement being implemented"


# A tender or quotation table prints its value without "Rs": "... (Approx.) 16,50,000/-".
_TENDER_VALUE = re.compile(r"value\s+put\s+to[\s\S]{0,400}?(?<![\d,])(\d{1,2}(?:,\d{2})+,\d{3})\s*/\s*-(?![\s\S]{0,3}Rs)", re.I)


def _tender_values(pages: list, seen: set) -> list[dict]:
    out = []
    for page in pages:
        for m in _TENDER_VALUE.finditer(page.text):
            value = float(m.group(1).replace(",", ""))
            if (page.page_number, value) not in seen:
                out.append({"amount_type": "TENDER_VALUE", "value_rupees": value, "unit_as_printed": m.group(1) + "/-",
                            "stage": None, "page": page.page_number, "operative": False,
                            "quote": re.sub(r"\s+", " ", m.group(0))[-300:]})
    return out


_SUBJECT_END = re.compile(r"Orders?\s*[-–—]\s*Issued", re.I)


def _context(entry, pages_by_number: dict) -> str:
    """Where in the order the figure stands: the subject line at the head of the
    order, the operative orders, or the recitals before them."""
    page = pages_by_number.get(entry.page)
    if entry.page == 1 and page is not None:
        # positions compared without spaces: the sentence as the reader quotes it
        # against the page as printed
        flat = re.sub(r"\s+", "", page.text)
        end = _SUBJECT_END.search(flat)
        sentence = re.sub(r"\s+", "", (entry.details or {}).get("sentence") or entry.text or "")
        amount = re.sub(r"\s+", "", entry.amount_text or "")
        at = flat.find(sentence) if sentence else -1
        if end and at >= 0 and amount and 0 <= flat.find(amount, at) < end.start():
            return "subject line"
    return "operative order" if entry.is_operative else "recital"


def link_repeats(amounts: list[dict]) -> None:
    """facts-1.2: the same figure stated more than once. Each statement keeps its
    own type and context; a repeat points at the statement that carries the
    figure's authority (the operative order, then a sanction, then the first),
    so a subject line or a recital that restates a sanction is never counted as
    a second sanction."""
    by_value: dict = {}
    for i, a in enumerate(amounts):
        by_value.setdefault(a["value_rupees"], []).append(i)
    rank = lambda i: (amounts[i]["context"] != "operative order", amounts[i]["amount_type"] != "SANCTION", i)
    for indexes in by_value.values():
        if len(indexes) < 2:
            continue
        lead = min(indexes, key=rank)
        for i in indexes:
            amounts[i]["repeats"] = None if i == lead else {"page": amounts[lead]["page"], "amount_type": amounts[lead]["amount_type"],
                                                            "context": amounts[lead]["context"]}
            amounts[i]["times_stated"] = len(indexes)


def amount_facts(pages: list) -> list[dict]:
    """Every amount the text states, once per place it is stated. Equal figures
    are never merged: the same number can mean different things. A repeat is
    linked to its leading statement (link_repeats), not merged into it."""
    pages = list(pages)
    by_number = {p.page_number: p for p in pages}
    out = []
    for e in SEM.extract_financials(pages, STRUCT.build(pages)):
        if e.amount_rupees is None:
            continue
        out.append({"amount_type": classify(e), "value_rupees": e.amount_rupees, "unit_as_printed": e.amount_text,
                    "stage": (e.details or {}).get("stage"), "page": e.page, "context": _context(e, by_number),
                    "quote": re.sub(r"\s+", " ", (e.details or {}).get("sentence") or e.text or "")[:300],
                    "operative": bool(e.is_operative), "repeats": None, "times_stated": 1})
    out += [{**t, "context": "recital", "repeats": None, "times_stated": 1}
            for t in _tender_values(pages, {(a["page"], a["value_rupees"]) for a in out})]
    link_repeats(out)
    return out
