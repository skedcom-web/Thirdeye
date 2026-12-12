"""BP05: ruled-table reconstruction from the page image.

Flattened OCR text loses which cell a word belonged to. This module finds the
ruling lines of a table on the rendered page, builds the grid (including merged
cells), and OCRs each cell on its own, so a row/column association comes from
layout and not from reading order. The page text in `extraction_pages` is left
untouched.

Limits, deliberately: only ruled tables are detected. A table drawn without
lines is not reported at all, never guessed.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..config import OCR_DPI
from ..db import utcnow
from . import ocr as O

DETECTOR_VERSION = "ruled-grid-1.0"
_DARK = 170          # grey level below which a pixel counts as ink
_MIN_H = 0.05        # shortest horizontal rule, as a share of page width
_MIN_V_PX = 90       # shortest vertical rule at 300 dpi (taller than a glyph)
_GAP = 9             # lines closer than this (px) are the same grid position
LOW_CONFIDENCE = 0.6


def _deskew_angle(gray) -> float:
    """Angle (degrees) that makes horizontal rules horizontal."""
    import numpy as np
    from PIL import Image

    small = Image.fromarray(gray).reduce(3)
    best, best_score = 0.0, -1.0
    for tenth in range(-20, 21, 2):
        rot = small.rotate(tenth / 10, resample=Image.NEAREST, fillcolor=255)
        profile = (np.asarray(rot) < _DARK).sum(axis=1).astype(float)
        score = float((profile ** 2).sum())
        if score > best_score * 1.0005 or (abs(tenth / 10) < abs(best) and score >= best_score):
            best, best_score = tenth / 10, max(score, best_score)
    return best


def _segments(ink, min_len: int) -> list[tuple[int, int, int]]:
    """Long horizontal runs of ink as (row, start, end), merged over thickness."""
    import numpy as np

    # tolerate a little residual skew and broken scan lines
    thick = ink.copy()
    for k in (1, 2):
        thick[k:] |= ink[:-k]
        thick[:-k] |= ink[k:]
    runs: list[list[int]] = []
    for y in np.flatnonzero(thick.sum(axis=1) >= min_len):
        row = np.concatenate(([0], thick[y].view(np.int8), [0]))
        edges = np.flatnonzero(np.diff(row))
        for x0, x1 in zip(edges[::2], edges[1::2]):
            if x1 - x0 >= min_len:
                runs.append([int(y), int(x0), int(x1)])
    merged: list[list[int]] = []  # [y_first, y_last, x0, x1]
    for y, x0, x1 in runs:
        for m in reversed(merged):
            if y - m[1] <= 2 and x0 < m[3] and x1 > m[2]:
                m[1], m[2], m[3] = y, min(m[2], x0), max(m[3], x1)
                break
        else:
            merged.append([y, y, x0, x1])
    return [((a + b) // 2, x0, x1) for a, b, x0, x1 in merged if b - a <= 25]


def _cluster(values: list[int]) -> list[int]:
    groups: list[list[int]] = []
    for v in sorted(values):
        if groups and v - groups[-1][-1] <= _GAP * 2:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [sum(g) // len(g) for g in groups]


def _find(parent: dict, i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def detect_grids(gray) -> list[dict]:
    """[{xs, ys, cells: [(row, col, rowspan, colspan, rectangular)]}] in pixels."""
    ink = gray < _DARK
    horizontal = _segments(ink, int(gray.shape[1] * _MIN_H))           # (y, x0, x1)
    vertical = _segments(ink.T, _MIN_V_PX)                             # (x, y0, y1)
    nodes = [("h", s) for s in horizontal] + [("v", s) for s in vertical]
    parent = {i: i for i in range(len(nodes))}
    for i, (_, (y, x0, x1)) in enumerate(nodes[:len(horizontal)]):
        for j, (_, (x, y0, y1)) in enumerate(nodes[len(horizontal):], start=len(horizontal)):
            if x0 - _GAP * 2 <= x <= x1 + _GAP * 2 and y0 - _GAP * 2 <= y <= y1 + _GAP * 2:
                parent[_find(parent, i)] = _find(parent, j)
    groups: dict = {}
    for i, node in enumerate(nodes):
        groups.setdefault(_find(parent, i), []).append(node)

    grids = []
    for members in groups.values():
        hs = [s for k, s in members if k == "h"]
        vs = [s for k, s in members if k == "v"]
        if len(hs) < 2 or len(vs) < 2:
            continue
        xs = _cluster([v[0] for v in vs])
        ys = [y for y in _cluster([h[0] for h in hs] + [v[1] for v in vs] + [v[2] for v in vs])]
        if len(xs) < 3 or len(ys) < 2 or xs[-1] - xs[0] < gray.shape[1] * 0.3:
            continue  # a box or a single column is not a table
        rows, cols = len(ys) - 1, len(xs) - 1

        def has_vertical(x, top, bottom):
            need = (bottom - top) * 0.6
            return sum(max(0, min(bottom, y1) - max(top, y0)) for vx, y0, y1 in vs if abs(vx - x) <= _GAP * 2) >= need

        def has_horizontal(y, left, right):
            need = (right - left) * 0.6
            return sum(max(0, min(right, x1) - max(left, x0)) for hy, x0, x1 in hs if abs(hy - y) <= _GAP * 2) >= need

        up = {(r, c): (r, c) for r in range(rows) for c in range(cols)}
        for r in range(rows):
            for c in range(cols):
                if c + 1 < cols and not has_vertical(xs[c + 1], ys[r], ys[r + 1]):
                    up[_find(up, (r, c))] = _find(up, (r, c + 1))
                if r + 1 < rows and not has_horizontal(ys[r + 1], xs[c], xs[c + 1]):
                    up[_find(up, (r, c))] = _find(up, (r + 1, c))
        merged: dict = {}
        for key in up:
            merged.setdefault(_find(up, key), []).append(key)
        cells = []
        for keys in merged.values():
            r0, r1 = min(k[0] for k in keys), max(k[0] for k in keys)
            c0, c1 = min(k[1] for k in keys), max(k[1] for k in keys)
            cells.append((r0, c0, r1 - r0 + 1, c1 - c0 + 1, len(keys) == (r1 - r0 + 1) * (c1 - c0 + 1)))
        grids.append({"xs": xs, "ys": ys, "cells": sorted(cells)})
    return sorted(grids, key=lambda g: g["ys"][0])


def _numericish(text: str) -> bool:
    compact = re.sub(r"\s", "", text)
    return len(compact) <= 4 or sum(ch.isdigit() for ch in compact) >= len(compact) * 0.6


def _digits_only(image) -> tuple[str, float]:
    """A second reading of a numbers-only cell: enlarged, digits and separators only."""
    import pytesseract
    from PIL import Image

    big = image.resize((image.width * 2, image.height * 2), resample=Image.LANCZOS)
    data = pytesseract.image_to_data(big, lang="eng", config="--psm 7 -c tessedit_char_whitelist=0123456789.,/-",
                                     output_type=pytesseract.Output.DICT)
    words = [(w, float(c) / 100) for w, c in zip(data["text"], data["conf"]) if w.strip() and float(c) >= 0]
    return (" ".join(w for w, _ in words), sum(c for _, c in words) / len(words)) if words else ("", 0.0)


def _cell_text(crop) -> tuple[str, float, str]:
    """OCR one cell; English first, the Tamil model only when English is unsure."""
    import pytesseract
    from PIL import ImageOps

    O._configure()
    image = ImageOps.expand(crop, border=20, fill=255)
    best = ("", 0.0)
    for lang, psm in (("eng", 6), ("eng+tam", 6), ("eng", 7)):
        data = pytesseract.image_to_data(image, lang=lang, config=f"--psm {psm}", output_type=pytesseract.Output.DICT)
        lines: dict = {}
        confs = []
        for i, word in enumerate(data["text"]):
            conf = float(data["conf"][i])
            if word.strip() and conf >= 0:
                lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(word)
                confs.append(conf / 100)
        text = "\n".join(" ".join(w) for _, w in sorted(lines.items()))
        score = sum(confs) / len(confs) if confs else 0.0
        if score > best[1]:
            best = (text, score)
        if best[1] >= 0.75:
            break
    other = ""
    if _numericish(best[0]):
        again = _digits_only(image)
        short = len(best[0].strip()) <= 4
        if again[0] and (not best[0] or (short and again[1] > best[1])):
            best = again
        elif again[0] and not short and re.sub(r"\D", "", again[0]) != re.sub(r"\D", "", best[0]):
            other = again[0]  # two readings of the same digits disagree: keep both
    return best[0], best[1], other


def _drop_blank_rows(cells: list[dict]) -> list[dict]:
    """Rows with no text at all (double rules, underlines) are not table rows."""
    kept = sorted({c["row"] for c in cells if c["text"]} )
    number = {row: i for i, row in enumerate(kept)}
    out = []
    for c in cells:
        covered = [number[r] for r in range(c["row"], c["row"] + c["rowspan"]) if r in number]
        if covered:
            out.append({**c, "row": covered[0], "rowspan": len(covered)})
    return out


def read_page(page_image, page_number: int, dpi: int = OCR_DPI) -> list[dict]:
    import io

    os.environ.setdefault("OMP_THREAD_LIMIT", "1")  # one thread per cell process

    import numpy as np
    from PIL import Image

    # encoded image bytes, or a grey array already rendered
    image = Image.open(io.BytesIO(page_image)).convert("L") if isinstance(page_image, bytes) else Image.fromarray(page_image)
    # most pages carry no rule at all: skip the deskew and grid work for them
    if len(_segments((np.asarray(image) < _DARK).T, _MIN_V_PX // 2)) < 2:
        return []
    angle = _deskew_angle(np.asarray(image))
    if angle:
        image = image.rotate(angle, resample=Image.BICUBIC, fillcolor=255)
    gray = np.asarray(image)
    scale = 72 / dpi
    tables = []
    for index, grid in enumerate(detect_grids(gray)):
        xs, ys = grid["xs"], grid["ys"]
        def read(spec):
            r, c, rowspan, colspan, rectangular = spec
            box = (xs[c] + 6, ys[r] + 5, xs[c + colspan] - 6, ys[r + rowspan] - 4)
            text, conf, other = "", 0.0, ""
            inked = False
            if box[2] - box[0] > 12 and box[3] - box[1] > 12:
                crop = image.crop(box)
                inked = int((np.asarray(crop) < _DARK).sum()) > 60
                if inked:
                    text, conf, other = _cell_text(crop)
            return {"row": r, "col": c, "rowspan": rowspan, "colspan": colspan,
                    "bbox": [round(v * scale, 1) for v in (xs[c], ys[r], xs[c + colspan], ys[r + rowspan])],
                    "text": text, "confidence": round(conf, 3),
                    "uncertain": bool(not rectangular or other or (inked and conf < LOW_CONFIDENCE)),
                    **({"alternative": other} if other else {})}

        # each cell is its own Tesseract process, so they can run side by side
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
            cells = list(pool.map(read, grid["cells"]))
        if sum(1 for cell in cells if cell["text"]) < 3:
            continue
        cells = _drop_blank_rows(cells)
        tables.append({"page": page_number, "index": index, "detector": DETECTOR_VERSION, "deskew_degrees": angle,
                       "bbox": [round(v * scale, 1) for v in (xs[0], ys[0], xs[-1], ys[-1])],
                       "page_height": round(gray.shape[0] * scale, 1),
                       "column_positions": [round(x * scale, 1) for x in xs],
                       "n_rows": 1 + max(c["row"] for c in cells), "n_cols": len(xs) - 1, "cells": cells})
    return tables


def link_continuations(tables: list[dict]) -> list[dict]:
    """A table at the top of a page with the same columns as the last table of
    the previous page is the same table carried over."""
    previous: dict[int, dict] = {}
    for t in tables:
        previous.setdefault(t["page"], t)
    for t in tables:
        t["continues_page"] = None
        if previous[t["page"]] is not t or t["bbox"][1] > t["page_height"] * 0.2:
            continue
        before = [b for b in tables if b["page"] == t["page"] - 1]
        if not before:
            continue
        last = before[-1]
        if last["n_cols"] == t["n_cols"] and last["bbox"][3] > last["page_height"] * 0.75 and all(
                abs((a - last["column_positions"][0]) - (b - t["column_positions"][0])) < 12
                for a, b in zip(last["column_positions"], t["column_positions"])):
            t["continues_page"] = last["page"]
    return tables


def read_pdf(path: Path, page_numbers: list[int] | None = None) -> list[dict]:
    import numpy as np
    import pymupdf
    from PIL import Image

    tables: list[dict] = []
    with pymupdf.open(path) as doc:
        for n in page_numbers or range(1, doc.page_count + 1):
            page = doc[n - 1]
            # a ruled line is either drawn or part of a scanned image; a page with neither cannot hold one
            if not page.get_images() and not page.get_drawings():
                continue
            # no PNG round trip; the grey conversion stays the one the cells were checked with
            pix = page.get_pixmap(dpi=OCR_DPI, alpha=False)
            grey = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")
            tables += read_page(np.asarray(grey), n)
    return link_continuations(tables)


def store(conn: sqlite3.Connection, extraction_id: int, tables: list[dict]) -> None:
    for t in tables:
        conn.execute(
            "INSERT INTO extraction_tables (extraction_id, page_number, table_index, structure, detector_version, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (extraction_id, t["page"], t["index"], json.dumps(t, ensure_ascii=False), t.get("detector", DETECTOR_VERSION), utcnow()))


def load(conn: sqlite3.Connection, extraction_id: int) -> list[dict]:
    rows = conn.execute("SELECT structure FROM extraction_tables WHERE extraction_id = ? ORDER BY page_number, table_index",
                        (extraction_id,)).fetchall()
    return [json.loads(r["structure"]) for r in rows]


def apply_to_extraction(conn: sqlite3.Connection, extraction_id: int, path: Path) -> int:
    """Detect and store tables once per extraction. Returns the number found."""
    if load(conn, extraction_id) or not O.is_available():
        return 0
    tables = read_pdf(path)
    store(conn, extraction_id, tables)
    return len(tables)
