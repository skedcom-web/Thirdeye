"""Build the file the landing page uses to turn a position into a district.

    python tools/maps/build_match_file.py LGD_Districts.geojsonl

(inside the application image, or anywhere its Python packages are installed).

Takes only the approved Local Government Directory district file (the same
checksum rule as build_map_shapes.py) and writes
goengine/workbench/static/tn-districts-match.json: the 38 Tamil Nadu districts
as longitude and latitude rings, simplified to 100 metres with every shared
border simplified once. The browser reads it; no server code does.

Rings are integers of 1/100000 degree: the first pair, then steps. Holes and
islands are separate rings, counted even-odd. The data is not officially
certified.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_map_shapes as shapes  # noqa: E402

OUT = shapes.ROOT / "goengine" / "workbench" / "static" / "tn-districts-match.json"
SCALE, TOLERANCE_M = 100_000, 100.0
_KX, _KY = 111_320 * math.cos(math.radians(11)), 110_574  # metres per degree in Tamil Nadu


def load(path: Path, expected) -> dict[str, list]:
    """District rings in longitude and latitude under Third Eye's names."""
    features = []
    for line in path.read_text(encoding="utf-8").splitlines():
        shape = json.loads(line)
        geometry = shape["geometry"]
        parts = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
        features.append((shape["properties"], [[(p[0], p[1]) for p in ring] for part in parts for ring in part]))
    return shapes.tamil_nadu_districts(features, expected)


def build(districts: dict[str, list]) -> list[dict]:
    """`districts` in longitude and latitude; shared borders stay identical."""
    metres = {n: [[(x * _KX, y * _KY) for x, y in ring] for ring in rings] for n, rings in districts.items()}
    box = shapes.bounds(metres)
    layer = shapes.Layer(metres, box, box[3] - box[1], TOLERANCE_M, 0, 0)  # one unit is one metre
    out = []
    for name in districts:
        rings = []
        for arcs in layer.arcs[name]:
            points: list = []
            for arc in arcs:
                points += layer._arc(arc)[0 if not points else 1:]
            grid: list = []
            for x, y in points:
                p = (round((x / layer.k + layer.x0) / _KX * SCALE), round((layer.y1 - y / layer.k) / _KY * SCALE))
                if not grid or grid[-1] != p:
                    grid.append(p)
            if len(grid) > 1 and grid[0] == grid[-1]:
                grid.pop()
            if len(grid) > 2:
                flat = list(grid[0])
                for (ax, ay), (bx, by) in zip(grid, grid[1:]):
                    flat += [bx - ax, by - ay]
                rings.append(flat)
        out.append({"name": name, "rings": rings})
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("districts", type=Path)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    digest = hashlib.sha256(args.districts.read_bytes()).hexdigest()
    if digest != shapes.APPROVED["districts"]:
        sys.exit(f"This is not the approved district file: {digest}")
    sys.path.insert(0, str(shapes.ROOT))
    from goengine.extraction.patterns import TN_DISTRICTS

    result = {"version": 1, "scale": SCALE, "tolerance_m": TOLERANCE_M, "source_sha256": digest, "credit": shapes.CREDIT,
              "districts": build(load(args.districts, TN_DISTRICTS))}
    args.out.write_text(json.dumps(result, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    print(f"{args.out}: {args.out.stat().st_size // 1024} KB, {len(result['districts'])} districts")


if __name__ == "__main__":
    main()
