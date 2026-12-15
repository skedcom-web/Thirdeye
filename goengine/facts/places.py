"""Places an order names, each with the role the order's own words give it
(BP10 design 3.6).

Place facts never change an order's districts: only the jurisdiction evidence
and a reviewer's decision do. A place named in a proposal, a request or a list
is only ever "mentioned" or, in an annexure list, a deployment candidate for a
person to decide; it is not made an approved location without the order saying so.
"""

from __future__ import annotations

import re

from .. import district_rules
from ..extraction import structure as S
from ..extraction.patterns import TN_DISTRICTS
from .parties import _sentences, clean

PLACE_ROLES = ("DEPLOYMENT", "APPLICABILITY", "REGISTRATION", "OFFICE", "MENTIONED")

_SPELLINGS = sorted({(s, d) for d in TN_DISTRICTS for s in district_rules.spellings(d)}, key=lambda x: -len(x[0]))
_DISTRICT = re.compile(r"(?<![A-Za-z])(" + "|".join(re.escape(s) for s, _ in _SPELLINGS) + r")(?![A-Za-z])", re.I)
_INSTITUTION = re.compile(r"((?:Government|Govt\.?|District|Taluk|Primary|Community|Urban)\s+[A-Za-z .&()'\-]{3,90}?"
                          r"(?:Hospital|College|Centre|Center|Institution|Office|Society)[A-Za-z .&()]{0,30}?),?\s*$")
_REGISTRATION = re.compile(r"regist\w+[^.;]{0,90}in\s+the\s+name\s+of", re.I)
_OFFICE = re.compile(r"(?:Director|Office|Collector|Commissioner|Officer)[^.;,]{0,60},?\s*$", re.I)
_DEPLOY = re.compile(r"\b(?:placed|posted|deployed|located|stationed|allotted|allocated|designated|handed\s+over|supplied|"
                     r"institution-?wise|placement|to\s+be\s+(?:established|set\s+up|located)|"
                     r"will\s+be\s+(?:stationed|deployed|placed)|shall\s+be\s+(?:stationed|deployed|placed))\b", re.I)
_LIST = re.compile(r"\b(?:list\s+of|names?\s+of)\b[^.\n]{0,60}\b(?:centres?|institutions?|hospitals?|blocks?)\b|institution-?wise", re.I)
_PROPOSAL = re.compile(r"\b(?:propos\w+|request\w*|recommend\w*|suggest\w*|has\s+(?:also\s+)?(?:stated|informed|sent))\b", re.I)
_PERMIT = re.compile(r"\b(?:Government,?\s+after\s+careful|have\s+accorded|hereby|permitted|sanction\w*|orders?\s+issued|"
                     r"accorded)\b", re.I)
_NOT_PLACE_CONTEXT = re.compile(r"Secretariat|Fort\s+St|\bChennai\s*[-–]\s*\d|\b6000\d\d\b", re.I)


def find_places(pages: list) -> list[dict]:
    pages = list(pages)
    structure = S.build(pages)
    seen: dict[str, dict] = {}
    for page in pages:
        for offset, sentence in _sentences(page.text):
            region = structure.region(page.page_number, offset)
            if region in (S.SIGNATURE, S.ADDRESS, S.REFERENCES):
                continue
            flat = re.sub(r"\s+", " ", sentence)
            for m in _DISTRICT.finditer(flat):
                printed = m.group(1)
                if _NOT_PLACE_CONTEXT.search(flat[max(0, m.start() - 40):m.end() + 20]):
                    continue
                before = flat[:m.start()]
                institution = _INSTITUTION.search(before[-130:])
                name = clean(f"{institution.group(1)}, {printed}") if institution else printed
                if _REGISTRATION.search(before[-160:]):
                    role, words = "REGISTRATION", "registered in the name of an office here"
                elif _OFFICE.search(before[-80:]):
                    role, words = "OFFICE", "the office named here"
                elif region == S.ANNEXURE and (_DEPLOY.search(flat) or _LIST.search(flat) or institution):
                    role, words = "DEPLOYMENT", "listed in an annexure; whether the order applies here is a reviewer's decision"
                elif _PROPOSAL.search(flat) and not _PERMIT.search(flat):
                    role, words = "MENTIONED", "named in a proposal or request"
                elif _DEPLOY.search(flat) and region == S.OPERATIVE:
                    role, words = "DEPLOYMENT", "deployment wording in the operative part"
                else:
                    role, words = "MENTIONED", "named in the order"
                key = f"{district_rules.canonical(printed) or printed}|{role}"
                if key in seen:
                    if len(name) > len(seen[key]["name"]) and seen[key]["page"] == page.page_number:
                        seen[key].update(name=name, printed_text=name)  # the fuller institution name
                    continue
                seen[key] = {"name": name, "district_printed": printed, "district": district_rules.canonical(printed),
                             "place_role": role, "role_words": words, "page": page.page_number, "quote": flat.strip()[:400],
                             "printed_text": name, "region": region, "match_key": key, "confidence": 0.6}
    return list(seen.values())
