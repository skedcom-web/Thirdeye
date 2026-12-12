"""Page-region classification for Government Orders (BP02).

A GO has a predictable layout: a header (ABSTRACT, department heading,
number/date), a "Read:" block citing other orders, the operative ORDER text,
a signature block, then To/Copy-to address blocks, then often annexures.
A flat keyword match anywhere in the PDF confuses those regions (BP01: a
"Chennai" in the To/Copy-to block became the district; a cited 2009 GO became
the order's own number). This module labels every character offset of every
page with one region so extractors can weigh or suppress evidence by region.

Regions: header, abstract, references, operative, signature, address,
annexure. Region state carries from one page to the next, because the Read
block, operative text, address block and annexures all routinely span pages
while the marker word appears only once.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

HEADER = "header"
ABSTRACT = "abstract"
REFERENCES = "references"
OPERATIVE = "operative"
SIGNATURE = "signature"
ADDRESS = "address"
ANNEXURE = "annexure"

# Regions whose text can legitimately say what this order is about.
CONTENT_REGIONS = frozenset({HEADER, ABSTRACT, OPERATIVE})
# Regions that must never supply this order's own identity or jurisdiction.
SUPPRESSED_REGIONS = frozenset({REFERENCES, SIGNATURE, ADDRESS, ANNEXURE})

_ABSTRACT = re.compile(r"^[ \t]*ABSTRACT[ \t]*$", re.IGNORECASE | re.MULTILINE)
_READ = re.compile(r"^[ \t]*Read[ \t]*[:\-]", re.IGNORECASE | re.MULTILINE)
_ORDER = re.compile(r"^[ \t]*ORDER[ \t]*[:\-]", re.MULTILINE)
# Only the formal sign-off opens the signature block. "Secretary to
# Government" also appears inside committee tables, so the bare title counts
# only in capitals on a line of its own.
_SIGNATURE = re.compile(
    r"\(?\s*BY\s+ORDER\s+OF\s+THE\s+GOVERNOR\s*\)?|(?-i:^[ \t]*SECRETARY\s+TO\s+GOVERNMENT[ \t]*$)",
    re.IGNORECASE | re.MULTILINE,
)
_ADDRESS = re.compile(r"^[ \t]*(?:To|Copy\s+to)\s*:?[ \t]*$", re.IGNORECASE | re.MULTILINE)
_FORWARDED = re.compile(r"//\s*FORWARDED", re.IGNORECASE)
# The department heading line ends the abstract and opens the header lines.
_DEPT_LINE = re.compile(r"^[ \t]*[^\n]*DEPARTMENT[ \t]*$", re.MULTILINE)
_DASHES = re.compile(r"^[ \t]*[-_=]{6,}[ \t]*$", re.MULTILINE)


@dataclass
class PageMarks:
    # (offset, region) transitions in ascending order; text before the first
    # transition belongs to the carried-in region.
    transitions: list[tuple[int, str]]
    carry_in: str


class DocumentStructure:
    """Region lookup for one document's pages."""

    def __init__(self, pages) -> None:
        self._marks: dict[int, PageMarks] = {}
        carry = HEADER
        for page in pages:
            text = page.text
            marks: list[tuple[int, str]] = []
            m = _ABSTRACT.search(text)
            if m:
                marks.append((m.end(), ABSTRACT))
                end = None
                for pat in (_DASHES, _DEPT_LINE):
                    e = pat.search(text, m.end())
                    if e and (end is None or e.start() < end):
                        end = e.start()
                if end is not None:
                    marks.append((end, HEADER))
            for pat, region in (
                (_READ, REFERENCES),
                (_ORDER, OPERATIVE),
                (_SIGNATURE, SIGNATURE),
                (_ADDRESS, ADDRESS),
                (_FORWARDED, ADDRESS),
            ):
                for hit in pat.finditer(text):
                    # A signature/address marker only means anything once the
                    # operative text has begun (or on a later page).
                    marks.append((hit.start(), region))
            marks.sort()
            # "Copy to:" after a "To" block stays ADDRESS; the last marker of a
            # page decides the carry into the next page.
            self._marks[page.page_number] = PageMarks(marks, carry)
            if marks:
                last = marks[-1][1]
                carry = last
            # Pages after the signature/address block are annexures unless a
            # new marker says otherwise (handled via the carry rule below).
            if carry in (SIGNATURE, ADDRESS):
                carry = ANNEXURE if _ends_with_order_text(text, marks) else carry

    def region(self, page_number: int, position: int) -> str:
        pm = self._marks.get(page_number)
        if pm is None:
            return HEADER
        region = pm.carry_in
        for offset, name in pm.transitions:
            if offset <= position:
                region = name
            else:
                break
        if region == SIGNATURE and any(
            off <= position and nm == ADDRESS for off, nm in pm.transitions
        ):
            region = ADDRESS
        return region


def _ends_with_order_text(text: str, marks: list[tuple[int, str]]) -> bool:
    """True when this page's last marker is a signature/address block, i.e.
    whatever follows on the next page is annexure material."""
    return bool(marks) and marks[-1][1] in (SIGNATURE, ADDRESS)


def build(pages) -> DocumentStructure:
    return DocumentStructure(list(pages))
