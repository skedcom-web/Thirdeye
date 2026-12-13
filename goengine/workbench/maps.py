"""The map outlines on the landing page, and the names its search accepts.

Drawn once from the Local Government Directory boundaries by
tools/maps/build_map_shapes.py; nothing is fetched at run time. Counts and
orders never come from here: they come from the published orders."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from .. import district_rules

# Other names people type for a district: the map source's spellings and
# common older names. For the landing page's search box only; they change
# neither what extraction reads nor how orders are filtered.
_ALSO: dict[str, tuple[str, ...]] = {
    "Coimbatore": ("kovai",),
    "Kancheepuram": ("kancheepuram", "kanchi"),
    "Nilgiris": ("the nilgiris", "ooty", "udhagamandalam"),
    "Ranipet": ("ranipettai",),
    "Sivaganga": ("sivagangai",),
    "Thanjavur": ("tanjore",),
    "Theni": ("teni",),
    "Tirunelveli": ("nellai",),
    "Tirupathur": ("tirupattur", "thirupathur"),
    "Tiruppur": ("thiruppur",),
    "Tiruvallur": ("thiruvallur",),
    "Tiruvannamalai": ("thiruvannamalai",),
    "Tiruvarur": ("thiruvarur",),
}


def search_names(district: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys((*district_rules.spellings(district), *_ALSO.get(district, ()))))


@lru_cache(maxsize=1)
def map_shapes() -> dict:
    return json.loads((Path(__file__).resolve().parent / "map_shapes.json").read_text(encoding="utf-8"))
