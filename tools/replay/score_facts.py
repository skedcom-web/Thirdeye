"""Scores the G3b fact readers against a golden set (BP10 design 11).

  python score_facts.py <corpus.json> <golden.csv> [report.json]

corpus.json: {"<document id>": {"pages": [{"page", "text"}], "tables": [...]}}.
golden.csv: the columns of BP10-design/golden_set_draft.csv. Nothing is stored
and no database is used. Each expected row is reported as found, wrong type,
uncertain or missed; references nobody listed are reported as invented.
"""

import collections
import csv
import json
import re
import sys
from pathlib import Path

from goengine.extraction.text import PageText
from goengine.facts import read_facts
from goengine.facts.references import match_key

_SCALE = {"crore": 10000000, "lakh": 100000, "lakhs": 100000}


def document_key(name: str) -> str:
    m = re.match(r"#(\d+)", name)
    if m:
        return m.group(1)
    return {"GO 591": "go591", "GO 936": "go936", "NF1808": "nf1808", "NF1807": "nf1807", "Quotation 170": "q170"}[
        next(k for k in ("GO 591", "GO 936", "NF1808", "NF1807", "Quotation 170") if name.startswith(k))]


def rupees(text: str) -> float | None:
    m = re.search(r"Rs\.?\s*([\d,]+(?:\.\d+)?)\s*(crore|lakhs?)?", text or "") or re.match(r"\s*([\d,]{3,})()", text or "")
    if not m:
        return None
    return round(float(m.group(1).replace(",", "")) * _SCALE.get((m.group(2) or "").lower(), 1), 2)


def line_total(text: str) -> float | None:
    for pattern in (r"total\s+([\d.]+)", r"=\s*([\d.]+)", r"Rs\.?\s*([\d,]+)"):
        m = re.search(pattern, text or "")
        if m:
            return float(m.group(1).replace(",", ""))
    m = re.search(r"([\d.]+)\s*(?:units\s*)?x\s*([\d.]+)", text or "")
    return float(m.group(1)) * float(m.group(2)) if m else None


def amount_types(item: str) -> set[str]:
    named = item.replace("amount", "", 1).strip()
    if "PER_BENEFICIARY" in named:
        return {"UNIT_PRICE"}
    if "earlier CENTRAL" in named:
        return {"CENTRAL_SHARE", "RELEASE"}
    if "earlier STATE_SHARE" in named:
        return {"STATE_SHARE"}
    if "HR estimate" in named:
        return {"ESTIMATE"}
    if named.startswith("SANCTION") or "part " in named:
        return {"SANCTION", "OTHER", "UNCLASSIFIED"} if "part " in named else {"SANCTION"}
    for name in ("ANNOUNCED", "CENTRAL_APPROVAL", "REMUNERATION", "UNIT_PRICE", "EARMARK", "ESTIMATE", "PROPOSAL",
                 "CENTRAL_SHARE", "DELEGATED_LIMIT", "TENDER_VALUE", "EMD"):
        if name in named:
            return {{"PROPOSAL": "PROPOSED", "EMD": "DEPOSIT"}.get(name, name)}
    return set()  # "total", "additional funds": any type


def expected_keys(value: str) -> list[str]:
    return [match_key(x) for x in re.findall(r"[A-Za-z0-9&\-.()]+(?:/[A-Za-z0-9&\-.()]+)+", value)]


def score(corpus: dict, rows: list[dict]) -> dict:
    facts = {key: read_facts([PageText(p["page"], p["text"]) for p in doc["pages"]], doc.get("tables"))
             for key, doc in corpus.items()}
    results, matched_refs = [], collections.defaultdict(set)
    for row in rows:
        key, item, expected = document_key(row["document"]), row["item"], row["expected"]
        if key not in facts:
            continue
        found = facts[key]
        outcome, got = None, None
        if item.startswith(("procurement reference", "other reference")):
            group = "procurement" if item.startswith("procurement") else "other"
            keys = expected_keys(expected)
            if not keys and expected.strip().lower().startswith("none"):
                continue  # counted through "invented"
            if not keys and "same reference" in expected:
                keys = sorted(k for k in matched_refs[key])[:1]
            if not keys:
                continue
            hit = next((r for r in found["references"] if r["match_key"] in keys), None)
            if hit is None:
                outcome = "missed"
            else:
                matched_refs[key].add(hit["match_key"])
                pages = {o["page"] for o in hit["occurrences"]}
                right_page = not row["page"].isdigit() or int(row["page"]) in pages
                right_group = group == "other" or hit["kind_group"] == "PROCUREMENT"
                outcome = "found" if right_page and right_group else "wrong"
                got = f"{hit['printed_text']} [{hit['kind']}] p{sorted(pages)}"
            category = group + " reference"
        elif item.startswith("amount") and not item.startswith("amounts"):
            value = rupees(expected)
            if value is None:
                continue
            same = [a for a in found["amounts"] if abs(a["value_rupees"] - value) < 1]
            types = amount_types(item)
            if not same:
                in_table = [l for l in found["cost_lines"] if l["line_total_rupees"] and abs(l["line_total_rupees"] - value) < 1]
                outcome, got = ("found in a table only", "cost line") if in_table else ("missed", None)
            elif not types or types & {a["amount_type"] for a in same}:
                outcome, got = "found", "/".join(sorted({a["amount_type"] for a in same}))
            else:
                outcome, got = "wrong type", "/".join(sorted({a["amount_type"] for a in same}))
            category = "amount"
        elif item.startswith(("cost line", "line ", "subtotal", "grand total")):
            value = line_total(expected) or rupees(expected)
            if value is None:
                continue
            hit = next((l for l in found["cost_lines"] if l["line_total_rupees"] is not None
                        and abs(l["line_total_rupees"] - value) < 1), None)
            if hit is None:
                price = re.search(r"x\s*([\d.]+)", expected) or re.search(r"unit\s+([\d.]+)", expected)
                near = price and next((l for l in found["cost_lines"] if l["unit_price"] is not None
                                       and abs(l["unit_price"] - float(price.group(1))) < 1), None)
                outcome = "row found, total unreadable and so marked" if near and near["line_total"] is None else "missed"
                got = near["total_printed"] if near else None
            else:
                outcome = "found" if hit["certain"]["line_total"] else "found, marked uncertain"
                got = hit["total_printed"]
            category = "cost line"
        else:
            continue
        results.append({"document": row["document"], "item": item, "category": category, "expected": expected,
                        "outcome": outcome, "got": got})
    listed = collections.defaultdict(set)
    for row in rows:
        if "reference" in row["item"] or row["item"] == "GO citation":
            listed[document_key(row["document"])].update(expected_keys(row["expected"]))
    invented = [{"document": key, "printed": r["printed_text"], "kind": r["kind"], "group": r["kind_group"]}
                for key, f in facts.items() for r in f["references"] if r["match_key"] not in listed[key]]
    checks = collections.Counter(c["result"] for f in facts.values() for c in f["checks"])
    mismatches = [{"document": key, **c} for key, f in facts.items() for c in f["checks"] if c["result"] == "mismatch"]
    summary = collections.defaultdict(collections.Counter)
    for r in results:
        summary[r["category"]][r["outcome"]] += 1
    return {"summary": {k: dict(v) for k, v in summary.items()}, "rows": results, "unlisted_references": invented,
            "checks": dict(checks), "mismatches": mismatches,
            "facts_per_document": {k: {n: len(f[n]) for n in ("references", "amounts", "cost_lines", "checks")}
                                   for k, f in facts.items()}}


def main(corpus_path: str, golden_path: str, out_path: str | None = None) -> None:
    corpus = json.loads(Path(corpus_path).read_text(encoding="utf-8"))
    with open(golden_path, encoding="utf-8-sig", newline="") as handle:
        report = score(corpus, list(csv.DictReader(handle)))
    if out_path:
        Path(out_path).write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["summary"], indent=1))
    print("checks:", report["checks"])
    for r in report["rows"]:
        if r["outcome"] != "found":
            print(f"  {r['outcome']:24} {r['document'][:14]:14} {r['item'][:34]:34} {r['expected'][:44]:44} {r['got'] or ''}")
    for r in report["unlisted_references"]:
        print("  unlisted", r["document"], r["group"], r["kind"], r["printed"])
    for m in report["mismatches"]:
        print("  mismatch", m["document"], m["check"], "stated", m.get("stated"), "computed", m.get("computed"), "p", m.get("page"))


if __name__ == "__main__":
    main(*sys.argv[1:])
