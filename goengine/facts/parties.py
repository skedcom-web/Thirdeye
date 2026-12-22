"""Organisations named in an order, each with the role the order's own words give
it (BP10 design 3.5).

- A role needs a quoted sentence. A name with no such sentence is not stored.
- No individuals: signature blocks, address lists and people's names are left
  out. An office title is kept only as an office, and only where the order says
  something is registered in its name.
- A firm is never called contractor or supplier here. "Named in the order" is
  all that is said, and the order's words are kept.
"""

from __future__ import annotations

import re

from ..extraction import structure as S

ROLES = ("SANCTIONING_DEPARTMENT", "PROJECT_BODY", "BUYER", "OPERATOR", "BENEFICIARY_ORGANISATION",
         "REGISTRATION_OFFICE", "IMPLEMENTING_BODY", "NAMED_FIRM")

_ORG_WORD = (r"(?:Corporation|Limited|Ltd\.?|Society|Mission|Project|Council|Authority|Board|Directorate|Hospital|"
             r"Company|Trust|Institute|Agency|Federation|University|Services|GHS|Insurance)")
_TOKEN = r"(?:[A-Z][A-Za-z&'\-]*\.?|\(?[A-Z]{2,8}\)?)"
_NAME = rf"{_TOKEN}(?:\s+(?:(?:of|and|for|the|&)\s+)?{_TOKEN}){{0,9}}"
_ORG = re.compile(rf"\b({_NAME})\b")
_FIRM = re.compile(r"\bM/s\.?\s*([A-Z][A-Za-z&.'\- ]{2,70}?(?:Pvt\.?\s*Ltd\.?|Private\s+Limited|Limited|Ltd\.?|Motors|Company|"
                   r"Industries|Enterprises|Agencies|Diagnostics?)?)(?=\s+(?:is|was|has|had|for|to|on|vide|dated|and)\b|[,.;(])")
_INSURER = re.compile(r"\b((?:[A-Z][A-Za-z]+\s+){1,5}Insurance\s+Company\s+Limited)")
_PERSON = re.compile(r"\b(?:Dr|Thiru|Tmt|Selvi|Mr|Mrs|Ms|Shri|Smt)\.?\s+[A-Z]")
_OFFICE = re.compile(r"\b((?:Joint|Deputy|Additional|Assistant)?\s*Director(?:\s+of\s+[A-Z][A-Za-z ]{2,40}?)?,\s*[A-Z][A-Za-z]+(?:\s[A-Z][a-z]+)?)")

_PUNCT = ".,;:()"


def clean(name: str) -> str:
    name = re.sub(r"\s+", " ", name).strip(" " + _PUNCT).strip()
    name = re.split(r"\.\s+(?=[A-Z])", name)[0]  # a name never runs into the next sentence
    if name.count("(") > name.count(")"):
        name = name[:name.rindex("(")]
    return re.sub(r"\s+(?:at|in|of|to|and|the)$", "", name).strip(" " + _PUNCT)


def _sentences(text: str):
    start = 0
    # Abbreviations ("Ltd.", "Pvt.", "No.") do not end a sentence; numbered and
    # lettered items of a list each start one.
    stop = r"(?<!Ltd)(?<!Pvt)(?<!Dr)(?<!No)(?<!Rs)(?<!Govt)(?<!Dt)(?<!Mr)(?<!Smt)(?<!Nos)"
    for m in re.finditer(stop + r"(?<=[a-z\)0-9])[.;]\s+(?=[A-Z0-9\[\(])|\n\s*\n|\n\s*(?:\d{1,2}|[ivxIVX]{1,4}|[a-z])\.\s", text):
        yield start, text[start:m.start() + 1]
        start = m.end()
    if start < len(text):
        yield start, text[start:]


def _orgs(fragment: str, require_org_word: bool = True) -> list[str]:
    out = []
    for m in _ORG.finditer(fragment):
        name = clean(m.group(1))
        words = name.split()
        if len(words) < 2 and not re.fullmatch(r"[A-Z]{3,8}", name):
            continue
        if require_org_word and not re.search(_ORG_WORD + r"\b|\([A-Z]{2,8}\)$", name):
            continue
        if _PERSON.search(name) or re.search(r"^(?:The|This|That|Government|Orders?|Rs)\b", name) and len(words) < 3:
            continue
        out.append(name)
    return out


def _title_head(name: str) -> str:
    """Drop a leading office title: "Project Director, X Project" keeps X Project."""
    return re.sub(r"^(?:(?:The\s+)?(?:Project|Managing|Mission|Joint|Deputy)\s+Director,?\s*)", "", name).strip()


def _role_hits(sentence: str) -> list[tuple[str, str, str]]:
    """(role, organisation, the words that establish it) found in one sentence."""
    hits: list[tuple[str, str, str]] = []
    for m in _FIRM.finditer(sentence):
        hits.append(("NAMED_FIRM", clean(m.group(1)), "M/s"))
    for m in _INSURER.finditer(sentence):
        hits.append(("NAMED_FIRM", clean(m.group(1)), "named as a party to the contract"))

    # "Project Director, Tamil Nadu Health Systems Project"
    for m in re.finditer(r"Project\s+Director,\s*(" + _NAME + r")", sentence):
        name = clean(m.group(1))
        if re.search(r"Project$", name):
            hits.append(("PROJECT_BODY", name, "Project Director of"))

    for m in re.finditer(r"([^.;]{0,160}?)\b(?:is|are)\s+(?:hereby\s+)?permitted\s+to\s+(procure|purchase)\b", sentence):
        for name in _orgs(_title_head(m.group(1))[-170:])[-1:]:
            hits.append(("BUYER", name, f"is permitted to {m.group(2)}"))
    for m in re.finditer(r"(?:procure|purchase)d?\s+through\s+(" + _NAME + ")", sentence):
        hits += [("BUYER", n, "procure through") for n in _orgs(m.group(1))[:1]]
    for m in re.finditer(r"(" + _NAME + r")\s+had\s+placed\s+an\s+order", sentence):
        hits += [("BUYER", n, "had placed an order") for n in _orgs(m.group(1))[-1:]]

    for pattern, words in ((r"hand(?:ed)?\s+over\s+[^.;]{0,80}?\bto\s+(" + _NAME + ")", "hand over to"),
                           (r"operated\s+and\s+maintained\s+by\s+(" + _NAME + ")", "operated and maintained by"),
                           (r"supply\s+the\s+same\s+to\s+(" + _NAME + ")", "supply the same to")):
        for m in re.finditer(pattern, sentence):
            hits += [("OPERATOR", n, words) for n in _orgs(m.group(1), require_org_word=False)[:1]]

    for m in re.finditer(r"permitted\s+to\s+implement", sentence):
        names = _orgs(_title_head(sentence[:m.start()])[-160:])
        if names:
            hits.append(("IMPLEMENTING_BODY", names[-1], "permitted to implement"))

    for m in re.finditer(r"regist\w+[^.;]{0,70}?in\s+the\s+name\s+of\s+(?:the\s+)?", sentence):
        office = _OFFICE.search(sentence[m.end():m.end() + 120])
        if office:
            vehicles = re.search(r"vehicle|ambulance|van\b|hearse", sentence, re.I)
            hits.append(("REGISTRATION_OFFICE", clean(office.group(1)),
                         "vehicles registered in the name of" if vehicles else "registered in the name of"))
    return hits


_DIRECTS = re.compile(r"\b(?:is|are)\s+(?:hereby\s+)?(?:permitted|directed|authori[sz]ed|requested)\b|\bshall\b|\bhereby\b|"
                      r"\baccords?\b|\bsanctions?\b(?!\s+(?:was|were))", re.I)
_TELLS = re.compile(r"\bwere\b|\bhas\s+been\b|\bhave\s+been\b|\bat\s+present\b|\bsince\s+\d", re.I)


def weight(sentence: str) -> int:
    """2: the sentence gives an order; 0: it tells what was or is (a recital);
    1: neither can be told."""
    if _TELLS.search(sentence):
        return 0
    return 2 if _DIRECTS.search(sentence) else 1


def find_parties(pages: list) -> list[dict]:
    pages = list(pages)
    structure = S.build(pages)
    seen: dict[tuple[str, str], dict] = {}
    for page in pages:
        text = page.text
        for offset, sentence in _sentences(text):
            region = structure.region(page.page_number, offset)
            if region in (S.SIGNATURE, S.ADDRESS) and "M/s" not in sentence:
                continue
            flat = re.sub(r"\s+", " ", sentence)
            for role, name, words in _role_hits(flat):
                if not name or _PERSON.search(name):
                    continue
                key = (re.sub(r"\W", "", name).upper(), role)
                # facts-1.2: a sentence that directs ("is permitted to procure
                # ... and hand over the vehicles to") decides a role; a recital
                # telling how earlier vehicles were handed over does not. The
                # first directing statement wins over any recital one.
                directs = weight(flat)
                if key in seen and directs <= seen[key]["directive"]:
                    continue
                seen[key] = {"name": name, "role": role, "role_words": words, "page": page.page_number,
                             "quote": flat.strip()[:400], "printed_text": name, "region": region,
                             "match_key": "|".join(key), "confidence": 0.7 if role != "NAMED_FIRM" else 0.8,
                             "directive": directs}
        # The department that issues the order, from its own heading.
        if page.page_number == 1:
            m = re.search(r"^[ \t]*([A-Z][A-Za-z,&\- ]{4,80}?\s+Department)[ \t]*$", text, re.M)
            if m:
                name = clean(m.group(1))
                seen.setdefault((re.sub(r"\W", "", name).upper(), "SANCTIONING_DEPARTMENT"), {
                    "name": name, "role": "SANCTIONING_DEPARTMENT", "role_words": "department heading of the order",
                    "page": 1, "quote": name, "printed_text": name, "region": S.HEADER, "directive": 1,
                    "match_key": f"{re.sub(r'[^A-Za-z0-9]', '', name).upper()}|SANCTIONING_DEPARTMENT", "confidence": 0.9})
    return list(seen.values())
