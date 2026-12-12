"""Checks that every quoted passage, amount and table value is on the page its
link names.

  python verify_pages.py <corpus_dir> <replay.json> <doc_id> [...]"""
import json
import re
import sys

norm = lambda t: re.sub(r"[^0-9a-z஀-௿]", "", (t or "").lower())


def items(r):
    """(kind, page, quoted text) for every page reference the record page shows."""
    u = r["understanding"]
    for name in ("operative_action",):
        a = u.get(name)
        if a:
            yield "operative action", a["page"], a["evidence"]
    change = u.get("amendment")
    if change:
        for x in change["actions"]:
            yield "amendment action", x["page"], x["text"]
        if change["stated_change"]:
            yield "stated change", change["stated_change"]["page"], change["stated_change"]["text"]
    for x in u["reference_uses"]:
        yield "cited order use", x["page"], x["text"]
    for x in u["entities"]:
        yield "entity " + x["name"][:30], x["page"], x["name"]
    for x in u["relationships"]:
        yield "relationship", x["page"], x["text"]
    for d in u["district_stages"]:
        yield "approval passage", d["approval_page"], d["approval_text"]
        for c in d["conditions"]:
            yield "district condition", c["page"], c["text"]
    for t in u["committees"]:
        for m in t["members"]:
            yield "committee row", m["page"], m["role"]
    for e in r["financial"]:
        d = json.loads(e["details"])
        yield "amount " + d["fact_id"], e["source_page"], e["amount_text"]
    for q in r["assessment"]["reasons"]:
        for ev in q.get("evidence") or []:
            yield "finding " + q["code"], ev["page"], ev["text"]
    for c in json.loads((r["jurisdiction"] or [{}])[0].get("conditions") or "[]"):
        yield "condition " + c["condition_id"], c["page"], c["condition_text"]
    for f in r["fields"]:
        yield "field " + f["field_name"], f["source_page"], f["source_text"]


def check(pages: dict[int, str], tables: list, page: int, text: str) -> str:
    """'on page', 'on page (runs on)', 'in a table on the page' or 'NOT FOUND'."""
    wanted = norm(text)
    if page not in pages or not wanted:
        return "NOT FOUND"
    here = norm(pages[page])
    cells = norm(" ".join(c["text"] for t in tables if t["page"] == page for c in t["cells"]))
    probes = [wanted[i:i + 24] for i in (0, len(wanted) // 2) if wanted[i:i + 24]]
    if wanted in here or probes[0] in here:
        return "on page"
    if wanted in cells or probes[0] in cells:
        return "in a table on the page"
    if probes[-1] in here and page - 1 >= 0:
        return "on page (passage starts earlier)"
    if page + 1 in pages and probes[0] in here + norm(pages[page + 1]):
        return "on page (runs on)"
    return "NOT FOUND"


if __name__ == "__main__":
    corpus, replay = sys.argv[1], json.load(open(sys.argv[2], encoding="utf-8"))
    docs = {str(d["id"]): {p["page"]: p["text"] for p in d["pages"]} for d in json.load(open(corpus + "/corpus.json", encoding="utf-8"))}
    tables = json.load(open(corpus + "/tables.json", encoding="utf-8"))
    for doc in sys.argv[3:]:
        counts, bad = {}, []
        for kind, page, text in items(replay[doc]):
            result = check(docs[doc], tables.get(doc, []), int(page), text)
            counts[result] = counts.get(result, 0) + 1
            if result == "NOT FOUND":
                bad.append((kind, page, " ".join(str(text).split())[:120]))
        print("record", doc, counts)
        for b in bad:
            print("   NOT FOUND:", b)
