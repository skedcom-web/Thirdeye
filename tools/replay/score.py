"""Scores a replay output against the PROVISIONAL expected answers.
Figures are agreement with unverified engineer-read answers, not accuracy.

  python score.py <corpus_dir> <expected.json> <replay.json> [--csv out.csv]"""
import csv, json, re, sys
from collections import Counter

ROLE_MAP = {"sanctioned": "SANCTIONED_AMOUNT", "total": "SANCTIONED_AMOUNT", "state_share": "SANCTIONED_AMOUNT",
            "central_share": "RELEASED_AMOUNT", "released": "RELEASED_AMOUNT", "proposed": "PROPOSED_AMOUNT",
            "revised": "REVISED_ALLOCATION", "salary": "SALARY_OR_REMUNERATION", "unit_rate": "UNIT_RATE",
            "premium": "UNIT_RATE", "fee": "OTHER", "reference": "REFERENCE_AMOUNT", "component": "OTHER", "other": "UNKNOWN"}


def norm(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(p, 3), "recall": round(r, 3), "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0}


def score(corpus, expected, replay):
    exp = expected["documents"]
    pages = {str(d["id"]): {p["page"]: p["text"] for p in d["pages"]} for d in corpus}
    rows, tot, calib = [], Counter(), Counter()
    money = Counter(); dist = Counter(); refs = Counter(); roles = Counter(); classes = Counter()

    def add(doc, field, want, got, ok, note="", page=None):
        rows.append({"doc": doc, "field": field, "expected": want, "actual": got, "result": ok, "evidence_page": page or "",
                     "adjudication": "not_applicable" if want in (None, "not_applicable") else
                     ("not_stated" if want == "not_stated" else ("ambiguous_requires_adjudication" if want == "ambiguous" else "pending_visual_verification")),
                     "note": note})
        tot[(field, ok)] += 1

    for doc, e in exp.items():
        r = replay[doc]
        a = r["assessment"]
        fields = {f["field_name"]: f for f in r["fields"]}
        dt = a["document_type"]
        add(doc, "document_class", e["document_class"], dt, "correct" if dt == e["document_class"] else "wrong")
        want_non = e["document_class"] == "NON_GO"
        classes["tp" if want_non and dt == "NON_GO" else "fp" if dt == "NON_GO" else "fn" if want_non else "tn"] += 1
        if want_non:
            continue
        gn = fields.get("go_number")
        got = re.sub(r"[^0-9]", "", gn["normalized_value"].split("No.")[-1]) if gn else None
        add(doc, "go_number", e["go_number"], got, "correct" if got == e["go_number"] else ("missed" if got is None else "wrong"), page=gn and gn["source_page"])
        gd = fields.get("go_date")
        add(doc, "go_date", e["go_date"], gd and gd["normalized_value"], "correct" if gd and gd["normalized_value"] == e["go_date"] else ("missed" if not gd else "wrong"), page=gd and gd["source_page"])
        dp = fields.get("department")
        ok = "missed" if not dp else ("correct" if norm(dp["value"]) == norm(e["department"]) else ("partial" if "HEALTHANDFAMILYWELFARE" in norm(dp["value"]) else "wrong"))
        add(doc, "department_with_section", e["department"], dp and dp["value"], ok, page=dp and dp["source_page"])
        sj = fields.get("subject")
        ok = "missed" if not sj else ("correct" if norm(sj["value"]).startswith(norm(e["subject_start"])[:12]) and re.search(r"Issued\.?$", sj["value"]) else "partial")
        add(doc, "subject", e["subject_start"] + "…Issued", sj and sj["value"], ok, page=sj and sj["source_page"])
        for key, fname in (("parent_scheme", "scheme_name"), ("programme", "programme_name")):
            want = e[key]; f = fields.get(fname); got = f and f["normalized_value"]
            if want is None:
                add(doc, key, "not_stated", got, "correct_abstained" if not got else "extra")
            else:
                add(doc, key, want, got, "missed" if not got else ("correct" if want.lower() in got.lower() else "wrong"), page=f and f["source_page"])
        j = (r["jurisdiction"] or [None])[0]
        jt = j["jurisdiction_type"] if j else None
        want = e["jurisdiction_type"]
        ok = "correct" if jt == want else ("abstained" if jt == "UNKNOWN" else "wrong")
        add(doc, "jurisdiction_type", want + ("" if e["jurisdiction_explicit"] else " (not stated explicitly)"), jt, ok, page=j and j.get("evidence_page"))
        got_d = {d["district"] for d in r["districts"]}
        single = fields.get("district")
        want_d = set(e["districts"])
        dist["tp"] += len(got_d & want_d); dist["fp"] += len(got_d - want_d); dist["fn"] += len(want_d - got_d)
        if want_d:
            add(doc, "district_set", "; ".join(sorted(want_d)), "; ".join(sorted(got_d)), "correct" if got_d == want_d else ("missed" if not got_d else "partial"))
        if single is not None:
            add(doc, "single_district_field", "none" if len(want_d) != 1 else next(iter(want_d)), single["normalized_value"], "wrong")
        if e["conditions"]:
            text = " ".join(c["condition_text"] for x in r["jurisdiction"] for c in json.loads(x.get("conditions") or "[]"))
            hit = sum(1 for c in e["conditions"] if c.lower() in text.lower())
            add(doc, "conditions", "; ".join(e["conditions"]), text[:200], "correct" if hit == len(e["conditions"]) else ("partial" if hit else "missed"))
        want_m = {m["amount"]: m["role"] for m in e["money"]}
        got_m = {}
        for x in r["financial"]:
            amt = round(float(x["amount_rupees"] or 0), 2)
            got_m.setdefault(amt, set()).add(x.get("role_type") or ROLE_MAP.get(x["role"], x["role"]))
        match = {k: next((g for g in got_m if abs(g - k) < 1), None) for k in want_m}
        money["tp"] += sum(1 for v in match.values() if v is not None)
        money["fn"] += sum(1 for v in match.values() if v is None)
        money["fp"] += sum(1 for g in got_m if not any(abs(g - k) < 1 for k in want_m))
        for k, g in match.items():
            if g is None:
                add(doc, "financial_mention", f"{k:.2f} {want_m[k]}", None, "missed")
                continue
            ok = want_m[k] in got_m[g]
            roles["correct" if ok else "wrong"] += 1
            add(doc, "financial_role", f"{k:.2f} {want_m[k]}", "/".join(sorted(got_m[g])), "correct" if ok else "wrong")
        for g in got_m:
            if not any(abs(g - k) < 1 for k in want_m):
                add(doc, "financial_mention", "none", f"{g:.2f} {'/'.join(sorted(got_m[g]))}", "spurious")
        ops = sorted({round(float(x["amount_rupees"]), 2) for x in r["financial"] if x["is_operative"]})
        bud = fields.get("budget")
        want = e["operative"]
        if isinstance(want, str):
            add(doc, "operative_amount", want, ops[0] if ops else None, "correct_abstained" if not ops and not bud else "forced")
        else:
            add(doc, "operative_amount", want, ops[0] if ops else None, "correct" if len(ops) == 1 and abs(ops[0] - want) < 1 else ("missed" if not ops else "wrong"))
        want_r = {x["number"]: x["relation"] for x in e["references"]}
        got_r = {}
        for x in r["references"]:
            got_r[x["ref_number"]] = (x.get("relationship_type") or {"amends": "AMENDS", "corrects": "CORRIGENDUM_TO", "supersedes": "SUPERSEDES", "refers_to": "REFERS_TO", "implements": "IMPLEMENTS"}.get(x["relation_type"], x["relation_type"]))
        refs["tp"] += len(set(want_r) & set(got_r)); refs["fn"] += len(set(want_r) - set(got_r)); refs["fp"] += len(set(got_r) - set(want_r))
        for n, rel in want_r.items():
            add(doc, "cited_go", f"{n} {rel}", got_r.get(n) and f"{n} {got_r[n]}", "correct" if got_r.get(n) == rel else ("missed" if n not in got_r else "wrong_relation"))
        for f in r["fields"]:
            text = pages[doc].get(f["source_page"], "")
            key = {"go_number": re.sub(r"[^0-9]", "", f["normalized_value"].split("No.")[-1]), "go_date": f["value"]}.get(f["field_name"], f["value"])
            supported = norm(str(key)[:40]) in norm(text) or f["field_name"] in ("budget",) and norm(str(f["value"]))[:6] in norm(text)
            tot[("evidence_supported", "yes" if supported else "no")] += 1
            if f["field_name"] in ("go_number", "go_date", "department", "scheme_name"):
                row = next((x for x in rows if x["doc"] == doc and x["field"] == {"department": "department_with_section", "scheme_name": "parent_scheme"}.get(f["field_name"], f["field_name"])), None)
                if row:
                    band = "0.9+" if f["confidence"] >= 0.9 else "0.7-0.9" if f["confidence"] >= 0.7 else "<0.7"
                    calib[(band, "correct" if row["result"] == "correct" else "not")] += 1
    summary = {}
    for (field, res), n in tot.items():
        summary.setdefault(field, {})[res] = n
    routing = Counter(r["assessment"].get("routing_outcome") or r["assessment"]["recommendation"] for r in replay.values())
    return {"fields": summary, "non_go_detection": dict(classes), "district": prf(dist["tp"], dist["fp"], dist["fn"]),
            "financial_mentions": prf(money["tp"], money["fp"], money["fn"]), "financial_role_on_matched": dict(roles),
            "cited_go": prf(refs["tp"], refs["fp"], refs["fn"]), "calibration": {f"{b} {r}": n for (b, r), n in sorted(calib.items())},
            "routing": dict(routing), "extraction_ms_total": round(sum(r["ms"] for r in replay.values()), 1)}, rows


if __name__ == "__main__":
    corpus = json.load(open(sys.argv[1] + "/corpus.json", encoding="utf-8"))
    summary, rows = score(corpus, json.load(open(sys.argv[2], encoding="utf-8")), json.load(open(sys.argv[3], encoding="utf-8")))
    print(json.dumps(summary, indent=1))
    if "--csv" in sys.argv:
        with open(sys.argv[sys.argv.index("--csv") + 1], "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
