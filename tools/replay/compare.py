"""Document-by-document differences between two replay outputs.

  python compare.py <before.json> <after.json> [--csv out.csv]"""
import csv, json, sys


def view(r):
    out = {}
    for f in r["fields"]:
        out[("field", f["field_name"])] = f["value"]
    j = (r["jurisdiction"] or [None])[0]
    out[("jurisdiction", "type")] = j and j["jurisdiction_type"]
    out[("jurisdiction", "districts")] = "; ".join(sorted(d["district"] for d in r["districts"]))
    out[("jurisdiction", "conditions")] = "; ".join(
        f"{c.get('condition_type')}>{c.get('scope_type')}:{','.join(c.get('applies_to_names') or [])}"
        for c in json.loads((j or {}).get("conditions") or "[]"))
    for x in r["references"]:
        out[("reference", f"No.{x['ref_number']} {x['ref_date'] or ''}".strip())] = f"{x['relation_type']}/{x.get('relationship_type')}"
    for i, e in enumerate(r["financial"], 1):
        out[("financial", f"F{i} {float(e['amount_rupees']):,.0f} p{e['source_page']}")] = (
            f"{e['role_type']}{' operative' if e['is_operative'] else ''}")
    a = r["assessment"]
    out[("review", "routing")] = a["routing_outcome"]
    out[("review", "reasons")] = "; ".join(sorted(f"{q['code']}({q['severity']})" for q in a["reasons"]))
    return out


def differences(before, after):
    rows = []
    for doc in sorted(before, key=int):
        a, b = view(before[doc]), view(after[doc])
        for key in sorted(set(a) | set(b)):
            x, y = a.get(key), b.get(key)
            if x != y:
                kind = "added" if x in (None, "") else "removed" if y in (None, "") else "changed"
                rows.append({"doc": doc, "area": key[0], "item": key[1], "change": kind, "bp04": x or "", "bp05": y or ""})
    return rows


if __name__ == "__main__":
    load = lambda p: json.load(open(p, encoding="utf-8"))
    rows = differences(load(sys.argv[1]), load(sys.argv[2]))
    if "--csv" in sys.argv:
        with open(sys.argv[sys.argv.index("--csv") + 1], "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
    for r in rows:
        print(r["doc"], r["area"], r["item"], "|", r["bp04"][:90], "->", r["bp05"][:110])
