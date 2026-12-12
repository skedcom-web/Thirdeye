"""OCR configuration comparison on page 1 of every document (same pages).
Field-level impact: does the GO header and the department line read cleanly?"""
import json, re, sys, time
from pathlib import Path
import pymupdf
from goengine.extraction import ocr as O

CONFIGS = [("eng+tam", 300), ("eng", 300), ("eng+tam", 400), ("eng+tam", 200)]


def main(root):
    base = Path(root)
    docs = json.loads((base / "corpus.json").read_text(encoding="utf-8"))
    out = []
    for d in docs:
        path = base / "pdfs" / d["stored_path"]
        for lang, dpi in CONFIGS:
            t = time.perf_counter()
            img = O._render_page(path, 1, dpi)
            text, conf = O.ocr_page(img, languages=lang)
            dept = [l.strip() for l in text.splitlines() if "DEPARTMENT" in l.upper()][:1]
            head = [l.strip() for l in text.splitlines() if re.search(r"No\.?\s*\d", l) and re.search(r"[G6]\s*\.?\s*[O0]", l)][:1]
            out.append({"doc": d["id"], "lang": lang, "dpi": dpi, "conf": round(conf, 3), "s": round(time.perf_counter() - t, 2),
                        "dept": dept[0] if dept else None, "header": head[0] if head else None, "chars": len(text)})
    (base / "ocr_compare.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("done", len(out))


if __name__ == "__main__":
    main(sys.argv[1])
