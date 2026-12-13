"""BP08-LP02: the map builder keeps neighbours joined and refuses anything but
the approved files and the 38 districts, and the shapes the page uses cover
exactly those districts, each in its right place."""

from __future__ import annotations

import importlib.util
import json
import math
import re
import subprocess
import sys
from pathlib import Path

import pytest

from goengine.extraction.patterns import TN_DISTRICTS
from goengine.workbench.maps import map_shapes, search_names

TOOL = Path(__file__).resolve().parents[1] / "tools" / "maps" / "build_map_shapes.py"
if not TOOL.exists():
    pytest.skip("tools/ is not in this image, by design", allow_module_level=True)
spec = importlib.util.spec_from_file_location("build_map_shapes", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

SOURCE_NAMES = {
    "Kancheepuram": "Kanchipuram", "Nilgiris": "The Nilgiris", "Tiruvallur": "Thiruvallur",
    "Tiruvarur": "Thiruvarur", "Thoothukudi": "Tuticorin", "Viluppuram": "Villupuram",
}


def cell(x, y, size, steps=12):
    """A square with wavy sides that are the same for both neighbours."""
    def wave(a, b, t, across):
        return size * .08 * math.sin(math.pi * t) * math.sin(7 * t + a * 1.700 + b * .9 + across)
    side = [i / steps for i in range(steps)]
    ring = [(x + size * t, y + wave(x, y, t, 0)) for t in side]
    ring += [(x + size + wave(x + size, y, t, 1), y + size * t) for t in side]
    ring += [(x + size * (1 - t), y + size + wave(x, y + size, 1 - t, 0)) for t in side]
    ring += [(x + wave(x, y, 1 - t, 1), y + size * (1 - t)) for t in side]
    return [(round(a, 6), round(b, 6)) for a, b in ring]


def features(names):
    return [({"state_lgd": 33, "dtname": SOURCE_NAMES.get(n, n)}, [cell(1250. + (i % 6) * 80, 20. + (i // 6) * 80, 80.)])
            for i, n in enumerate(names)] + [({"state_lgd": 32, "dtname": "Elsewhere"}, [cell(0., 600., 600.)])]


def corners(path: str) -> set:
    points = set()
    for loop in re.findall(r"M[^Mz]+z?", path):
        numbers = [float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", loop)]
        x, y = numbers[:2]
        points.add((round(x, 1), round(y, 1)))
        for dx, dy in zip(numbers[2::2], numbers[3::2]):
            x, y = x + dx, y + dy
            points.add((round(x, 1), round(y, 1)))
    return points


def test_neighbours_share_the_same_simplified_border():
    states = {f"STATE {i}{j}": [cell(i * 600., j * 600., 600.)] for j in range(1, 6) for i in range(5)}
    states["TAMIL NADU"] = [cell(1200., 0., 600.)]
    shapes = tool.build(states, tool.tamil_nadu_districts(features(TN_DISTRICTS), TN_DISTRICTS))
    drawn = {d["name"]: corners(d["path"]) for d in shapes["tamil_nadu"]["districts"]}
    assert tuple(drawn) == TN_DISTRICTS
    assert len(drawn[TN_DISTRICTS[0]] & drawn[TN_DISTRICTS[1]]) >= 4
    # The outer edge uses only points the districts use.
    assert corners(shapes["tamil_nadu"]["outline"]) <= set().union(*drawn.values())


def test_the_six_source_spellings_become_the_canonical_names():
    assert {v: k for k, v in tool.CANONICAL.items()} == SOURCE_NAMES
    assert tuple(tool.tamil_nadu_districts(features(TN_DISTRICTS), TN_DISTRICTS)) == TN_DISTRICTS


@pytest.mark.parametrize("names", [
    tuple(d for d in TN_DISTRICTS if d != "Mayiladuthurai"), (*TN_DISTRICTS[:-1], "Atlantis"), (*TN_DISTRICTS, "Salem")])
def test_a_missing_unknown_or_repeated_district_is_refused(names):
    with pytest.raises(SystemExit):
        tool.tamil_nadu_districts(features(names), TN_DISTRICTS)


def test_any_other_source_file_is_refused(tmp_path):
    for name in ("states", "districts"):
        (tmp_path / name).write_text("{}\n")
    done = subprocess.run([sys.executable, str(TOOL), str(tmp_path / "states"), str(tmp_path / "districts"), "--out", str(tmp_path / "out")],
                          capture_output=True, text=True)
    assert done.returncode != 0 and "not the approved source files" in done.stderr and not (tmp_path / "out").exists()


# --- the shapes the page really uses -------------------------------------------------------------
def loops(path: str) -> list[list[tuple[float, float]]]:
    out = []
    for loop in re.findall(r"M[^M]+", path):
        n = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", loop)]
        x, y = n[:2]
        points = [(x, y)]
        for dx, dy in zip(n[2::2], n[3::2]):
            x, y = x + dx, y + dy
            points.append((x, y))
        out.append(points)
    return out


def inside(path: str, x: float, y: float) -> bool:
    odd = False
    for loop in loops(path):
        for (ax, ay), (bx, by) in zip(loop, loop[1:] + loop[:1]):
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                odd = not odd
    return odd


# Headquarters towns, approximate longitude and latitude.
TOWNS = {
    "Ariyalur": (79.078, 11.138), "Chengalpattu": (79.983, 12.692), "Chennai": (80.270, 13.083), "Coimbatore": (76.956, 11.017),
    "Cuddalore": (79.760, 11.748), "Dharmapuri": (78.158, 12.127), "Dindigul": (77.975, 10.362), "Erode": (77.717, 11.341),
    "Kallakurichi": (78.960, 11.738), "Kancheepuram": (79.704, 12.835), "Kanniyakumari": (77.412, 8.183), "Karur": (78.077, 10.960),
    "Krishnagiri": (78.214, 12.519), "Madurai": (78.120, 9.925), "Mayiladuthurai": (79.653, 11.103), "Nagapattinam": (79.835, 10.766),
    "Namakkal": (78.167, 11.219), "Nilgiris": (76.695, 11.410), "Perambalur": (78.880, 11.234), "Pudukkottai": (78.820, 10.380),
    "Ramanathapuram": (78.830, 9.364), "Ranipet": (79.333, 12.927), "Salem": (78.146, 11.664), "Sivaganga": (78.483, 9.847),
    "Tenkasi": (77.315, 8.959), "Thanjavur": (79.138, 10.787), "Theni": (77.476, 10.010), "Thoothukudi": (78.130, 8.764),
    "Tiruchirappalli": (78.687, 10.790), "Tirunelveli": (77.733, 8.713), "Tirupathur": (78.568, 12.495), "Tiruppur": (77.341, 11.108),
    "Tiruvallur": (79.908, 13.143), "Tiruvannamalai": (79.074, 12.226), "Tiruvarur": (79.637, 10.772), "Vellore": (79.133, 12.917),
    "Viluppuram": (79.493, 11.940), "Virudhunagar": (77.958, 9.585),
}


def test_shapes_come_from_the_approved_files_and_cover_the_38_districts():
    shapes = map_shapes()
    assert shapes["source_sha256"] == tool.APPROVED
    assert shapes["credit"] == "Local Government Directory, Government of India, via DataMeet. For illustration only."
    assert tuple(d["name"] for d in shapes["tamil_nadu"]["districts"]) == TN_DISTRICTS == tuple(sorted(TOWNS))
    assert len(shapes["india"]["states"]) == 34 and all(shapes["india"]["states"])  # 36, less Tamil Nadu and Lakshadweep's dots
    assert len(shapes["india"]["lakshadweep"]) >= 8


def test_every_town_is_inside_its_own_district_and_no_other():
    """Fixes the map to the ground: two places set scale and position, and all
    38 must then fall where they belong."""
    shapes = map_shapes()["tamil_nadu"]
    tn = [loop for d in shapes["districts"] for loop in loops(d["path"])]
    west, east = min(x for l in tn for x, _ in l), max(x for l in tn for x, _ in l)
    north, south = min(y for l in tn for _, y in l), max(y for l in tn for _, y in l)
    # Extremes of the State in the same projection: Nilgiris in the west, the
    # Tiruvallur coast in the east and north, Kanniyakumari in the south.
    left, right = tool.project(76.2330, 11.5692)[0], tool.project(80.3465, 13.3133)[0]
    top, bottom = tool.project(80.2687, 13.5646)[1], tool.project(77.5325, 8.0777)[1]
    for name, (lon, lat) in TOWNS.items():
        px, py = tool.project(lon, lat)
        x = west + (px - left) / (right - left) * (east - west)
        y = north + (top - py) / (top - bottom) * (south - north)
        assert [d["name"] for d in shapes["districts"] if inside(d["path"], x, y)] == [name]


def test_each_name_is_placed_inside_its_district():
    for d in map_shapes()["tamil_nadu"]["districts"]:
        assert inside(d["path"], d["x"], d["y"]), d["name"]


def test_search_accepts_source_spellings_and_common_names():
    everything = [(name, d) for d in TN_DISTRICTS for name in search_names(d)]
    assert len({name for name, _ in everything}) == len(everything)  # no name points at two districts
    found = dict(everything)
    for district, source in SOURCE_NAMES.items():
        assert found[source.lower()] == district
    for typed, district in {"trichy": "Tiruchirappalli", "kovai": "Coimbatore", "tanjore": "Thanjavur", "ooty": "Nilgiris"}.items():
        assert found[typed] == district
