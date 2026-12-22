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

DETECTOR_VERSION = "ruled-grid-2.1"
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


def _build_grid(hs: list, vs: list, width: int, coverage: float = 0.6, ends_are_rows: bool = True) -> dict | None:
    """The grid made by one set of horizontal and vertical rules. A cell
    boundary exists where a rule covers `coverage` of the cell's side."""
    if len(hs) < 2 or len(vs) < 2:
        return None
    xs = _cluster([v[0] for v in vs])
    ends = [v[1] for v in vs] + [v[2] for v in vs]
    if not ends_are_rows:  # broken verticals: only the table's own top and bottom bound a row
        ends = [min(v[1] for v in vs), max(v[2] for v in vs)]
    ys = _cluster([h[0] for h in hs] + ends)
    if len(xs) < 3 or len(ys) < 2 or xs[-1] - xs[0] < width * 0.3:
        return None  # a box or a single column is not a table
    rows, cols = len(ys) - 1, len(xs) - 1

    def has_vertical(x, top, bottom):
        need = (bottom - top) * 0.6
        return sum(max(0, min(bottom, y1) - max(top, y0)) for vx, y0, y1 in vs if abs(vx - x) <= _GAP * 2) >= need

    def has_horizontal(y, left, right):
        need = (right - left) * coverage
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
    return {"xs": xs, "ys": ys, "cells": sorted(cells)}


def _bridge(ink, gap: int = 21):
    """Join the dashes of a broken horizontal rule: gaps up to 2 x `gap` px in a
    row are filled. Lines of text stay recognisably thick and are not rules."""
    import numpy as np

    def spread(a):
        total = np.cumsum(np.pad(a, ((0, 0), (gap + 1, gap))), axis=1, dtype=np.int32)
        return (total[:, 2 * gap + 1:] - total[:, :-(2 * gap + 1)]) > 0

    return ~spread(~spread(ink))


def _frames(vertical: list, width: int) -> list[list]:
    """Sets of vertical rules that stand side by side: the columns of one table,
    whether or not its horizontal rules survived the scan."""
    inside = [v for v in vertical if width * 0.03 < v[0] < width * 0.97]
    parent = {i: i for i in range(len(inside))}
    for i, (_, a0, a1) in enumerate(inside):
        for j, (_, b0, b1) in enumerate(inside[:i]):
            if min(a1, b1) - max(a0, b0) >= 0.6 * min(a1 - a0, b1 - b0):
                parent[_find(parent, i)] = _find(parent, j)
    groups: dict = {}
    for i, v in enumerate(inside):
        groups.setdefault(_find(parent, i), []).append(v)
    out = []
    for vs in groups.values():
        xs = _cluster([v[0] for v in vs])
        if len(xs) >= 3 and xs[-1] - xs[0] >= width * 0.3 and max(v[2] for v in vs) - min(v[1] for v in vs) >= 150:
            out.append(vs)
    return out


def detect_grids(gray) -> list[dict]:
    """[{xs, ys, cells: [(row, col, rowspan, colspan, rectangular)]}] in pixels.

    First the grids whose rules connect. Where the vertical rules show a wider
    or taller table than that found (broken or dashed horizontal rules split it
    or lose it), the table is rebuilt from its vertical rules."""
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
        grid = _build_grid([s for k, s in members if k == "h"], [s for k, s in members if k == "v"], gray.shape[1])
        if grid:
            grids.append(grid)

    def area(x0, y0, x1, y1):
        return max(0, x1 - x0) * max(0, y1 - y0)

    for vs in _frames(vertical, gray.shape[1]):
        xs = [v[0] for v in vs]
        left, right = min(xs), max(xs)
        top, bottom = min(v[1] for v in vs), max(v[2] for v in vs)
        inside = [g for g in grids
                  if area(max(left, g["xs"][0]), max(top, g["ys"][0]), min(right, g["xs"][-1]), min(bottom, g["ys"][-1])) > 0]
        covered = sum(area(max(left, g["xs"][0]), max(top, g["ys"][0]), min(right, g["xs"][-1]), min(bottom, g["ys"][-1]))
                      for g in inside)
        ragged = sum(not c[4] for g in inside for c in g["cells"])
        whole = covered >= 0.9 * area(left, top, right, bottom)
        if whole and not ragged:
            continue  # already read as a table
        y0, x0 = max(0, top - 20), max(0, left - 20)
        pieces = [(y + y0, a + x0, b + x0) for y, a, b in _segments(_bridge(ink[y0: bottom + 20, x0: right + 20]), 90)]
        grid = _build_grid(pieces, vs, gray.shape[1], coverage=0.35, ends_are_rows=False)
        # A table already read whole is only replaced by a reading with fewer
        # ragged cells that loses none of them.
        if grid and whole and not (len(inside) == 1 and not any(not c[4] for c in grid["cells"])
                                   and len(grid["cells"]) >= len(inside[0]["cells"])
                                   and len(grid["ys"]) <= 1.5 * len(inside[0]["ys"])):
            grid = None
        if grid:
            grid["rebuilt"] = True
            grids = [g for g in grids if g not in inside] + [grid]
    return sorted(grids, key=lambda g: g["ys"][0])


def _numericish(text: str) -> bool:
    if "\n" in text.strip():
        return False  # a figure with a note under it is read as words
    compact = re.sub(r"\s", "", text)
    if len(compact) <= 4:
        return True
    letters_and_digits = [ch for ch in compact if ch.isalnum()]
    return bool(letters_and_digits) and sum(ch.isdigit() for ch in letters_and_digits) >= 0.8 * len(letters_and_digits)


def _tesseract(image, lang: str, psm: int) -> tuple[str, float]:
    import pytesseract
    from PIL import ImageOps

    data = pytesseract.image_to_data(ImageOps.expand(image, border=20, fill=255), lang=lang, config=f"--psm {psm}",
                                     output_type=pytesseract.Output.DICT)
    lines: dict = {}
    confs = []
    for i, word in enumerate(data["text"]):
        conf = float(data["conf"][i])
        if word.strip() and conf >= 0:
            lines.setdefault((data["block_num"][i], data["par_num"][i], data["line_num"][i]), []).append(word)
            confs.append(conf / 100)
    text = "\n".join(" ".join(w) for _, w in sorted(lines.items()))
    return text, (sum(confs) / len(confs) if confs else 0.0)


def _tesseract_figures(image) -> list[tuple[str, float]]:
    """A figure read with only digits and separators allowed, at its own size
    and at twice the size."""
    from PIL import Image

    out = []
    for factor, border in ((1, 20), (1, 0), (2, 20)):
        sized = image if factor == 1 else image.resize((image.width * factor, image.height * factor), Image.LANCZOS)
        text, conf = _tesseract_cfg(sized, "--psm 7 -c tessedit_char_whitelist=0123456789,./-", border)
        out.append((" ".join(w for w in text.split() if any(ch.isdigit() for ch in w)), conf))
    return out


def _tesseract_cfg(image, config: str, border: int = 20) -> tuple[str, float]:
    import pytesseract
    from PIL import ImageOps

    data = pytesseract.image_to_data(ImageOps.expand(image, border=border, fill=255) if border else image, lang="eng", config=config,
                                     output_type=pytesseract.Output.DICT)
    words = [(w, float(c)) for w, c in zip(data["text"], data["conf"]) if w.strip() and float(c) >= 0]
    return " ".join(w for w, _ in words), (sum(c for _, c in words) / len(words) / 100 if words else 0.0)


def _trim(crop, *, black_and_white: bool = True):
    """The ink of a cell without what is left of its borders. Soft grey scan
    edges, clipped comma tails and large blank areas around a short value
    ("1.", "2.") were the causes of misread cells."""
    import numpy as np
    from PIL import Image

    grey = np.array(crop)
    height, width = grey.shape
    dark = grey < _DARK
    for y in np.flatnonzero(dark.mean(axis=1) > 0.6):
        if y < 14 or y >= height - 14:
            grey[max(0, y - 1): y + 2, :] = 255
    for x in np.flatnonzero(dark.mean(axis=0) > 0.6):
        if x < 14 or x >= width - 14:
            grey[:, max(0, x - 1): x + 2] = 255
    dark = grey < _DARK
    rows, cols = np.flatnonzero(dark.sum(axis=1) >= 2), np.flatnonzero(dark.sum(axis=0) >= 2)
    if not rows.size or not cols.size:
        return Image.new("L", (8, 8), 255)
    if black_and_white:
        grey = np.where(grey < _DARK, 0, 255).astype(np.uint8)
    return Image.fromarray(grey[max(0, rows[0] - 4): rows[-1] + 5, max(0, cols[0] - 4): cols[-1] + 5])


_NUMBER = re.compile(r"(?:\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3})\s*(?:/-|\.)?")


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _as_words(crop) -> tuple[str, float]:
    """A cell of words: English first, the Tamil model only when English is unsure."""
    best = ("", 0.0)
    for lang, psm in (("eng", 6), ("eng+tam", 6), ("eng", 7)):
        reading = _tesseract(crop, lang, psm)
        if reading[1] > best[1]:
            best = reading
        if best[1] >= 0.75:
            break
    return best


def _figure(wide, inner, text: str, conf: float) -> dict | None:
    """Read a cell of a number column from three preparations of the image and
    keep the reading most of them share. Where they do not agree the cell is
    marked uncertain and the other reading is kept. No sum or neighbouring
    value takes part. None: not a figure after all, keep the words."""
    prepared = [_trim(wide), _trim(inner), _trim(wide, black_and_white=False)]
    readings = []
    for image in prepared:
        value, score = _tesseract(image, "eng", 7)
        value = " ".join(line for line in value.splitlines() if any(ch.isalnum() for ch in line))  # rule remnants
        if _digits(value) and _numericish(value):
            readings.append((value, score))
    if _numericish(text) and _digits(text):
        readings.append((text, conf))
    if not readings or readings == [(text, conf)] or max(len(_digits(t)) for t, _ in readings) < 0.8 * len(_digits(text)):
        return None  # nothing to add to the first reading
    votes: dict[str, list] = {}
    for reading in readings:
        votes.setdefault(_digits(reading[0]), []).append(reading)
    ranked = sorted(votes.values(), key=lambda v: (len(v), any(_NUMBER.fullmatch(t.strip()) for t, _ in v), max(c for _, c in v)),
                    reverse=True)
    winner = ranked[0]
    if len(winner) < 2 and any(ch.isalpha() for ch in text) and len(text.strip()) > 2:
        return None  # one stray digit reading does not overturn words
    best = max(winner, key=lambda r: (bool(_NUMBER.fullmatch(r[0].strip())), r[1]))
    original = _digits(text)
    changed = _digits(best[0]) != original
    if changed and _NUMBER.fullmatch(text.strip()) and len(winner) < 3:
        # the first reading was already a clean number: two others do not displace it
        winner, best, changed = votes.get(original, [(text, conf)]), (text, conf), False
        ranked = [winner] + [v for k, v in votes.items() if k != original]
    value = best[0].strip()
    if not changed and re.search(r"₹|\bRs\b", text):
        value = text.strip()  # keep the currency mark the cell prints
    out = {"text": value, "confidence": max(c for _, c in winner), "agreement": f"{len(winner)}/{len(readings)}"}
    # ruled-grid-2.1: every distinct reading stays with the cell, so a later
    # arithmetic check can say which one the table's own figures support. Two
    # more readings, figures only, at the cell's size and at twice its size,
    # are added as evidence; they do not vote, so the reading chosen above is
    # the one ruled-grid-2.0 chose. None is invented.
    extra = [t for image in (_trim(wide), _trim(inner), _trim(inner, black_and_white=False))
             for t, _ in _tesseract_figures(image) if _digits(t)]
    distinct = list(dict.fromkeys([t.strip() for t, _ in readings if _digits(t)] + extra))
    if len(distinct) > 1:
        out["readings"] = distinct
    if changed and original and _NUMBER.fullmatch(text.strip()):
        out["doubt"] = f"first read as {text.strip()}"
        out["alternative"] = text.strip()
        return out
    if len(winner) < 2:
        out["doubt"] = "only one preparation of the image gave this number" if len(ranked) == 1 else "no two readings of this number agree"
    if len(ranked) > 1:
        out["alternative"] = ranked[1][0][0].strip()
    return out


def _number_columns(found: list[dict]) -> set[int]:
    """Columns that hold numbers (serials, amounts, counts): mostly numbers, or
    only very short values of which at least one is a number."""
    seen: dict[int, list[str]] = {}
    for cell in found:
        if cell["colspan"] == 1 and cell["inked"]:
            seen.setdefault(cell["col"], []).append(cell["words"][0].replace("\n", " "))
    out = set()
    for col, texts in seen.items():
        numbers = sum(bool(_digits(t)) and _numericish(t) for t in texts)
        if numbers and (numbers >= 0.5 * len(texts) or all(len(re.sub(r"\s", "", t)) <= 4 for t in texts)):
            out.add(col)
    return out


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


def _text_left_out(gray, grid: dict) -> bool:
    """Is there writing beside the table, level with it, that the grid does not
    take in? Then columns may be missing and the table is marked incomplete."""
    xs, ys = grid["xs"], grid["ys"]
    width = gray.shape[1]
    top, bottom = ys[0] + 12, ys[-1] - 12
    if bottom - top < 40:
        return False
    for left, right in ((int(width * 0.06), xs[0] - 30), (xs[-1] + 30, int(width * 0.94))):
        if right - left < 40:
            continue
        strip = gray[top:bottom, left:right] < _DARK
        # scan shadows and punch holes are solid or tiny; writing is in between
        if 0.012 < strip.mean() < 0.3 and strip.sum() > 2500:
            return True
    return False


def _rule_across(gray, y: int, x0: int, x1: int) -> bool:
    """Is there a ruling line at height `y` between x0 and x1? Dashed and faint
    scanned rules count when they cover half the width."""
    band = gray[max(0, y - 6): y + 7, x0 + 4: max(x0 + 5, x1 - 4)] < _DARK
    return band.size == 0 or float(band.any(axis=0).mean()) >= 0.5


def _repair_spans(first: list[dict], grid: dict, gray, read) -> list[dict]:
    """ruled-grid-2.1: two kinds of merged cell the rule-following grid gets wrong
    when a scanned rule is broken.

    1. A cell of irregular shape that runs across a column boundary the rest of
       the table keeps: each column part is read on its own.
    2. Inside a numbered group (a serial cell spanning several rows), a column
       whose pieces have no rule between them is one cell that spans the group
       ("Proposed Activity" beside several "Justification" rows): it is read
       once, whole, instead of as fragments.
    Nothing is read that is not on the page; a repair that finds no text keeps
    the original cells."""
    xs, ys = grid["xs"], grid["ys"]
    out: list[dict] = []
    for cell in first:
        if not cell["rectangular"] and cell["colspan"] > 1:
            parts = [read((cell["row"], c, cell["rowspan"], 1, True)) for c in range(cell["col"], cell["col"] + cell["colspan"])]
            if sum(1 for p in parts if p["inked"] and p["words"][0].strip()) >= 2:
                for p in parts:
                    p["repair"] = "split from an irregular merged cell"
                out += [p for p in parts if p["inked"]]
                continue
        out.append(cell)
    groups = [c for c in out if c["col"] == 0 and c["rowspan"] >= 3]
    for group in groups:
        top, bottom = group["row"], group["row"] + group["rowspan"]
        for col in range(1, len(xs) - 1):
            pieces = sorted((c for c in out if c["col"] == col and c["colspan"] == 1
                             and top <= c["row"] and c["row"] + c["rowspan"] <= bottom), key=lambda c: c["row"])
            if len(pieces) < 2 or any(not p["words"][0].strip() or _numericish(p["words"][0]) for p in pieces):
                continue
            first_row, last_row = pieces[0]["row"], pieces[-1]["row"] + pieces[-1]["rowspan"]
            # the pieces must tile the span without a rule between any two of them
            covered = sum(p["rowspan"] for p in pieces)
            if covered != last_row - first_row or any(
                    _rule_across(gray, ys[p["row"]], xs[col], xs[col + 1]) for p in pieces[1:]):
                continue
            whole = read((first_row, col, last_row - first_row, 1, True))
            if whole["inked"] and whole["words"][0].strip():
                whole["repair"] = f"one cell spanning rows {first_row}-{last_row - 1}; the grid had split it"
                out = [c for c in out if c not in pieces] + [whole]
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
            left, top, right, bottom = xs[c], ys[r], xs[c + colspan], ys[r + rowspan]
            out = {"row": r, "col": c, "rowspan": rowspan, "colspan": colspan, "rectangular": rectangular, "inked": False,
                   "bbox": [round(v * scale, 1) for v in (left, top, right, bottom)], "words": ("", 0.0)}
            if right - left > 24 and bottom - top > 21:
                inner = image.crop((left + 6, top + 5, right - 6, bottom - 4))
                out["inked"] = int((np.asarray(inner) < _DARK).sum()) > 60
                if out["inked"]:
                    out["words"] = _as_words(inner)
                    # `wide` reaches just past the lower rule so the tails of commas survive
                    out["images"] = (image.crop((left + 4, top + 3, right - 4, bottom + 2)), inner)
            return out

        def finish(cell):
            text, conf = cell.pop("words")
            found = {"text": text, "confidence": conf}
            images = cell.pop("images", None)
            compact = re.sub(r"\s", "", text)
            long_figure = len(_digits(text)) >= 5 and _numericish(text) and "\n" not in text.strip()
            in_column = cell["col"] in columns and (_numericish(text.replace("\n", " ")) or len(compact) <= 3
                                                    or (conf < 0.6 and len(_digits(text)) >= 4))
            if images and (long_figure or in_column):
                found = _figure(*images, text, conf) or found
            inked, rectangular = cell.pop("inked"), cell.pop("rectangular")
            if cell.get("repair"):
                found.setdefault("note", cell.pop("repair"))
            doubts = []
            if not rectangular:
                doubts.append("merged cell of irregular shape")
            if found.get("doubt"):
                doubts.append(found["doubt"])
            if inked and found["confidence"] < LOW_CONFIDENCE:
                doubts.append(f"low OCR confidence ({found['confidence']:.2f})")
            if inked and not found["text"]:
                doubts.append("ink present but nothing could be read")
            cell.update(text=found["text"], confidence=round(found["confidence"], 3), uncertain=bool(doubts))
            for key in ("agreement", "alternative", "readings", "note"):
                if found.get(key):
                    cell[key] = found[key]
            if doubts:
                cell["doubt"] = "; ".join(doubts)
            return cell

        # each reading is its own Tesseract process, so cells can run side by side
        O._configure()
        with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as pool:
            first = list(pool.map(read, grid["cells"]))
            first = _repair_spans(first, grid, gray, read)
            columns = _number_columns(first)
            cells = list(pool.map(finish, first))
        if sum(1 for cell in cells if cell["text"]) < 3:
            continue
        cells = _drop_blank_rows(cells)
        tables.append({"page": page_number, "index": index, "detector": DETECTOR_VERSION, "deskew_degrees": angle,
                       "incomplete": _text_left_out(gray, grid),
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
            continue
        # ruled-grid-2.1: the carried-over part may merge columns the first part
        # keeps apart (one wide "item" cell where page one had "activity" and
        # "justification"). It continues the table when every one of its column
        # rules is one of the earlier part's, both outer edges agree, it starts
        # at the top of its page without a heading row, and the earlier part
        # runs to the foot of its page.
        mapping = _column_map(last["column_positions"], t["column_positions"])
        if mapping is not None and last["bbox"][3] > last["page_height"] * 0.75 and not _has_heading_row(t):
            t["continues_page"] = last["page"]
            t["column_map"] = mapping
    return tables


def _column_map(earlier: list[float], later: list[float], tolerance: float = 12) -> dict | None:
    """{later column: earlier column}, or None if a later rule has no partner."""
    if len(later) > len(earlier) or len(later) < 3:
        return None
    if abs(earlier[0] - later[0]) > tolerance or abs(earlier[-1] - later[-1]) > tolerance:
        return None
    index = []
    for x in later:
        near = [i for i, e in enumerate(earlier) if abs(e - x) <= tolerance]
        if not near:
            return None
        index.append(near[0])
    return {c: index[c] for c in range(len(later) - 1)} | {"_edges": index}


def _has_heading_row(table: dict) -> bool:
    words = " ".join(c["text"] for c in table["cells"] if c["row"] == 0)
    return bool(re.search(r"S\.?\s*No|Particulars|Description|Amount|Unit\s+cost|Budget", words, re.I))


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


def cell_image(pdf: bytes, table: dict, cell: dict) -> bytes:
    """The cell as it appears on the page (same deskew as when it was read)."""
    import io

    import pymupdf
    from PIL import Image

    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        pix = doc[table["page"] - 1].get_pixmap(dpi=OCR_DPI, alpha=False)
    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if table.get("deskew_degrees"):
        image = image.rotate(table["deskew_degrees"], resample=Image.BICUBIC, fillcolor=(255, 255, 255))
    x0, y0, x1, y1 = (round(v * OCR_DPI / 72) for v in cell["bbox"])
    out = io.BytesIO()
    image.crop((max(0, x0 - 8), max(0, y0 - 8), x1 + 8, y1 + 8)).save(out, format="PNG")
    return out.getvalue()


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
