"""Scheme (broader mission) versus programme (the specific activity) from the
ABSTRACT, which a Government Order writes as dash-separated segments:

  "Announcement - National Health Mission-Tamil Nadu - Establishment of
   HPV-DNA Testing programme in five districts - Permission Accorded - Orders - Issued."

Nothing is inferred beyond the words of the abstract; if it names no scheme,
none is reported."""

from __future__ import annotations

import re
from dataclasses import dataclass

_SPLIT = re.compile(r"\s+[-–—]{1,2}\s+|\s*[–—]\s*|\s+-(?=[A-Z])")
_BOILER = re.compile(r"^(?:announcement(?:\s+made.*)?|on the floor.*|orders?(?:\s+issued)?\.?|issued\.?|sanction(?:ed)?|permission accorded|"
                     r"administrative sanction(?: accorded)?|amendment|corrigendum|orders?\s*[-–]?\s*issued\.?)$", re.IGNORECASE)
_ACTIVITY = re.compile(r"^(?:establishment|implementation|upgradation|engagement|procurement|strengthening|constitution|"
                       r"continuation|construction|creation|introduction|conduct|sanction and release|administrative sanction)\b", re.IGNORECASE)
_SCHEME = re.compile(r"((?:[A-Z][A-Za-z'’.&-]*\s+(?:(?:of|and|for)\s+)?){1,7}(?:Mission|Scheme|Yojana|Thittam|Project))\b")
_GENERIC = re.compile(r"^(?:the\s+)?(?:plan|centrally sponsored(?: plan)?|state)?\s*(?:scheme|mission|project|programme)$|^Mission Director", re.IGNORECASE)
_PREFIX = re.compile(r"^(?:Schemes? approved by )?(?:the )?(?:Mission Directorate of |Directorate of )", re.IGNORECASE)
_LEAD = re.compile(r"^(?:Implementation of|Establishment of|Strengthening of|Continuation of|under|the)\s+", re.IGNORECASE)


@dataclass
class SchemeReading:
    parent_scheme: str | None
    programme: str | None


def _scheme_names(segment: str) -> list[str]:
    out = []
    for m in _SCHEME.finditer(segment):
        name = re.sub(r"\s+", " ", m.group(1)).strip()
        name = _PREFIX.sub("", name)
        while True:
            stripped = _LEAD.sub("", name)
            if stripped == name:
                break
            name = stripped
        name = re.sub(r"^.*\bMission Directorate of\s+", "", name)
        if len(name) >= 8 and not _GENERIC.match(name):
            out.append(name)
    return out


def read_abstract(abstract: str) -> SchemeReading:
    text = re.sub(r"\s+", " ", abstract or "").strip()
    segments = [s.strip(" .") for s in _SPLIT.split(text) if s and s.strip(" .")]
    segments = [s for s in segments if not _BOILER.match(s)]
    activity_at = next((i for i, s in enumerate(segments) if _ACTIVITY.match(s)), None)
    before = segments[:activity_at] if activity_at is not None else segments
    parents = [n for s in before for n in _scheme_names(s)]
    parent = parents[-1] if parents else None
    if parent is None:
        anywhere = [n for s in segments for n in _scheme_names(s)]
        parent = anywhere[0] if anywhere else None
    programme = None
    if activity_at is not None:
        programme = segments[activity_at]
    else:
        programme = next((s for s in segments if re.search(r"\b(Programme|Award|Thittam)\b", s)), None)
    if programme and parent and programme.strip() == parent.strip():
        programme = None
    return SchemeReading(parent, programme[:200] if programme else None)
