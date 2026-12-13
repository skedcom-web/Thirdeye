"""Draw the landing page's maps from the Local Government Directory boundaries.

    python tools/maps/build_map_shapes.py LGD_States.geojsonl LGD_Districts.geojsonl

(inside the application image, or anywhere its Python packages are installed).

Reads the two approved files (see Docs/modernisation/BP08-public-pages for
their source, licence and known differences) and writes
goengine/workbench/map_shapes.json. Standard library only, run by hand; the
application never reads the source files and never contacts a map service.
Files whose SHA-256 is not the approved one are refused.

Borders shared by two areas are simplified once, so neighbours always meet
exactly. Islands too small to see are marked with a dot of fixed size at
their true position, never moved or enlarged as if that were their shape.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "goengine" / "workbench" / "map_shapes.json"
INDIA_HEIGHT, TN_HEIGHT = 1000.0, 1000.0
CREDIT = "Local Government Directory, Government of India, via DataMeet. For illustration only."
APPROVED = {
    "states": "d06e613eee7af30b00486f28024aa38b024ff5af89b83411d6a12aaf26495228",
    "districts": "26953e847281ac8e27ea29bd9c49b521726ddc8ab8ba8e3081009517e86397be",
}
# The six districts the source spells differently from Third Eye.
CANONICAL = {
    "Kanchipuram": "Kancheepuram", "The Nilgiris": "Nilgiris", "Thiruvallur": "Tiruvallur",
    "Thiruvarur": "Tiruvarur", "Tuticorin": "Thoothukudi", "Villupuram": "Viluppuram",
}


def project(lon: float, lat: float) -> tuple[float, float]:
    """Lambert conformal conic, the usual projection for maps of India."""
    r, n, f = math.radians, _N, _F
    rho, turn = f / math.tan(math.pi / 4 + r(lat) / 2) ** n, n * r(lon - 80)
    return rho * math.sin(turn), -rho * math.cos(turn)


def _cone(a: float = math.radians(12.472944), b: float = math.radians(35.172806)) -> tuple[float, float]:
    t = [math.tan(math.pi / 4 + v / 2) for v in (a, b)]
    n = math.log(math.cos(a) / math.cos(b)) / math.log(t[1] / t[0])
    return n, math.cos(a) * t[0] ** n / n


_N, _F = _cone()


def load(path: Path) -> list[tuple[dict, list]]:
    areas = []
    for line in path.read_text(encoding="utf-8").splitlines():
        shape = json.loads(line)
        geometry = shape["geometry"]
        parts = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
        areas.append((shape["properties"], [[project(p[0], p[1]) for p in ring] for part in parts for ring in part]))
    return areas


def area(ring) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]))) / 2


def simplify(points, tolerance):
    """Douglas-Peucker, without recursion."""
    keep, stack = {0, len(points) - 1}, [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (ax, ay), (bx, by) = points[a], points[b]
        dx, dy = bx - ax, by - ay
        length, best, at = (dx * dx + dy * dy) or 1e-12, 0.0, None
        for i in range(a + 1, b):
            px, py = points[i][0] - ax, points[i][1] - ay
            t = max(0.0, min(1.0, (px * dx + py * dy) / length))
            d = (px - t * dx) ** 2 + (py - t * dy) ** 2
            if d > best:
                best, at = d, i
        if at is not None and best > tolerance * tolerance:
            keep.add(at)
            stack += [(a, at), (at, b)]
    return [points[i] for i in sorted(keep)]


class Layer:
    """Areas drawn into a box `height` units tall, sharing their borders."""

    def __init__(self, areas: dict[str, list], box, height: float, tolerance: float, smallest: float, decimals: int):
        x0, y0, x1, y1 = box
        self.k = height / (y1 - y0)
        self.width, self.height, self.decimals = (x1 - x0) * self.k, height, decimals
        self.x0, self.y1, self.tolerance = x0, y1, tolerance
        self.rings: dict[str, list] = {}
        for name, rings in areas.items():
            placed = []
            for ring in rings:
                out = []
                for x, y in ring:
                    p = (round((x - x0) * self.k, 3), round((y1 - y) * self.k, 3))
                    if not out or out[-1] != p:
                        out.append(p)
                if len(out) > 1 and out[0] == out[-1]:
                    out.pop()
                if len(out) > 2:
                    placed.append(out)
            placed.sort(key=area, reverse=True)
            self.rings[name] = placed[:1] + [r for r in placed[1:] if area(r) >= smallest]
        near, owners = defaultdict(set), defaultdict(set)
        for name, rings in self.rings.items():
            for ring in rings:
                for i, p in enumerate(ring):
                    near[p] |= {ring[i - 1], ring[(i + 1) % len(ring)]}
                    owners[p].add(name)
        self.joins = {p for p, n in near.items() if len(n) > 2}
        self.users, self.cache = defaultdict(int), {}
        self.arcs = {name: [self._split(r) for r in rings] for name, rings in self.rings.items()}
        for rings in self.arcs.values():
            for arcs in rings:
                for arc in arcs:
                    self.users[self._key(arc)] += 1

    @staticmethod
    def _key(arc):
        # The same border walked either way; the middle tells apart two
        # borders that join the same pair of points.
        return min(tuple(arc), tuple(reversed(arc)))

    def _split(self, ring):
        at = [i for i, p in enumerate(ring) if p in self.joins]
        if not at:
            half = max(range(len(ring)), key=lambda i: (ring[i][0] - ring[0][0]) ** 2 + (ring[i][1] - ring[0][1]) ** 2)
            return [ring[:half + 1], ring[half:] + ring[:1]]
        ring = ring[at[0]:] + ring[:at[0]]
        at = [i - at[0] for i in at] + [len(ring)]
        closed = ring + ring[:1]
        return [closed[a:b + 1] for a, b in zip(at, at[1:])]

    def _arc(self, arc):
        key = self._key(arc)
        if key not in self.cache:
            self.cache[key] = simplify(list(key), self.tolerance)
        line = self.cache[key]
        return line if key[0] == arc[0] and tuple(arc) == key else line[::-1]

    def _draw(self, points, close) -> str:
        scale = 10 ** self.decimals
        grid, last = [], None
        for x, y in points:
            p = (round(x * scale), round(y * scale))
            if p != last:
                grid.append(p)
            last = p
        if close and len(grid) > 1 and grid[0] == grid[-1]:
            grid.pop()
        if len(grid) < (3 if close else 2):
            return ""

        def n(v):
            return f"{v / scale:.{self.decimals}f}".rstrip("0").rstrip(".") if self.decimals else str(v)

        text, (px, py) = f"M{n(grid[0][0])} {n(grid[0][1])}l", grid[0]
        steps = []
        for x, y in grid[1:]:
            steps.append(f"{n(x - px)} {n(y - py)}")
            px, py = x, y
        return (text + " ".join(steps)).replace(" -", "-") + ("z" if close else "")

    def path(self, name) -> str:
        out = []
        for arcs in self.arcs[name]:
            points = []
            for arc in arcs:
                points += self._arc(arc)[0 if not points else 1:]
            out.append(self._draw(points, True))
        return "".join(out)

    def outline(self) -> str:
        """Every border that belongs to one area only, as whole loops."""
        lines = [self._arc(a) for rings in self.arcs.values() for arcs in rings for a in arcs if self.users[self._key(a)] == 1]
        starts = defaultdict(list)
        for line in lines:
            starts[line[0]].append(line)
        out, used = [], set()
        for line in lines:
            if id(line) in used:
                continue
            used.add(id(line))
            run = list(line)
            while run[0] != run[-1]:
                follow = next((c for c in starts[run[-1]] if id(c) not in used), None)
                if follow is None:
                    break
                used.add(id(follow))
                run += follow[1:]
            out.append(self._draw(run, run[0] == run[-1]))
        return "".join(out)

    def label(self, name) -> tuple[float, float]:
        """A point well inside the area's largest ring."""
        ring = self.rings[name][0]
        xs, ys = [p[0] for p in ring], [p[1] for p in ring]
        edges = list(zip(ring, ring[1:] + ring[:1]))[:: max(1, len(ring) // 400)]
        best, at = -1.0, (sum(xs) / len(xs), sum(ys) / len(ys))
        for i in range(1, 24):
            for j in range(1, 24):
                x, y = min(xs) + (max(xs) - min(xs)) * i / 24, min(ys) + (max(ys) - min(ys)) * j / 24
                inside = False
                for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
                    if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                        inside = not inside
                if inside:
                    d = min((x - p[0]) ** 2 + (y - p[1]) ** 2 for p, _ in edges)
                    if d > best:
                        best, at = d, (x, y)
        return round(at[0], 1), round(at[1], 1)


def bounds(areas, margin=0.0):
    xs = [p[0] for rings in areas.values() for r in rings for p in r]
    ys = [p[1] for rings in areas.values() for r in rings for p in r]
    m = (max(ys) - min(ys)) * margin
    return min(xs) - m, min(ys) - m, max(xs) + m, max(ys) + m


def small_islands(rings, box, k, visible: float, apart: float) -> list[tuple[float, float]]:
    """Where to put a dot for islands too small to draw, one per close group."""
    dots: list[tuple[float, float]] = []
    for ring in sorted(rings, key=area, reverse=True):
        if area(ring) * k * k >= visible:
            continue
        x = (sum(p[0] for p in ring) / len(ring) - box[0]) * k
        y = (box[3] - sum(p[1] for p in ring) / len(ring)) * k
        if all((x - a) ** 2 + (y - b) ** 2 >= apart * apart for a, b in dots):
            dots.append((round(x, 1), round(y, 1)))
    return dots


def build(states: dict[str, list], districts: dict[str, list]) -> dict:
    """`states` by name as in the source, `districts` by Third Eye's names."""
    box = bounds(states, .012)
    k = INDIA_HEIGHT / (box[3] - box[1])
    dots = small_islands(states.get("LAKSHADWEEP", []), box, k, 12, 5)
    india = Layer({n: r for n, r in states.items() if n != "LAKSHADWEEP"}, box, INDIA_HEIGHT, .55, .35, 1)
    tn_box = bounds(districts, .012)
    tn = Layer(districts, tn_box, TN_HEIGHT, 1.1, 5, 0)
    return {
        "credit": CREDIT,
        "india": {"width": round(india.width), "height": round(india.height),
                  "states": [india.path(n) for n in sorted(india.arcs) if n != "TAMIL NADU"],
                  "tamil_nadu": india.path("TAMIL NADU"), "outline": india.outline(), "lakshadweep": dots},
        # Where the district map sits inside the India map, so that zooming in
        # on Tamil Nadu lands exactly on it.
        "tamil_nadu": {"width": round(tn.width), "height": round(tn.height),
                       "x": round((tn_box[0] - box[0]) * india.k, 2), "y": round((box[3] - tn_box[3]) * india.k, 2),
                       "scale": round(india.k / tn.k, 6),
                       "districts": [{"name": d, "path": tn.path(d), "x": tn.label(d)[0], "y": tn.label(d)[1]} for d in districts],
                       "outline": tn.outline()},
    }


def tamil_nadu_districts(features, expected) -> dict[str, list]:
    """Exactly the expected districts under their canonical names, or stop."""
    found: dict[str, list] = {}
    for row, rings in features:
        if row["state_lgd"] == 33:
            name = CANONICAL.get(row["dtname"], row["dtname"])
            if name in found:
                sys.exit(f"{name} appears twice")
            found[name] = rings
    if set(found) != set(expected):
        sys.exit(f"Not a match for the districts. Unknown: {sorted(set(found) - set(expected))}. Missing: {sorted(set(expected) - set(found))}")
    return {name: found[name] for name in expected}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("states", type=Path)
    parser.add_argument("districts", type=Path)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    digests = {kind: hashlib.sha256(getattr(args, kind).read_bytes()).hexdigest() for kind in APPROVED}
    if digests != APPROVED:
        sys.exit(f"These are not the approved source files: {digests}")
    sys.path.insert(0, str(ROOT))
    from goengine.extraction.patterns import TN_DISTRICTS

    states = {row["STNAME"]: rings for row, rings in load(args.states)}
    result = {"source_sha256": digests, **build(states, tamil_nadu_districts(load(args.districts), TN_DISTRICTS))}
    args.out.write_text(json.dumps(result, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    print(f"{args.out}: {args.out.stat().st_size // 1024} KB, {len(states)} states and territories, {len(TN_DISTRICTS)} districts, "
          f"{len(result['india']['lakshadweep'])} island dots")


if __name__ == "__main__":
    main()
