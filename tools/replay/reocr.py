"""Re-runs the CURRENT OCR code on every page that has no usable text layer and
writes a new corpus.json (the original corpus is not modified)."""
import json, sys, time
from pathlib import Path
import pymupdf
from goengine.extraction import ocr as O, text as T


def main(src, dst):
    src, dst = Path(src), Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    docs = json.loads((src / "corpus.json").read_text(encoding="utf-8"))
    stats = []
    for d in docs:
        path = src / "pdfs" / d["stored_path"]
        out = T.extract_file(path)
        weak = [p.page_number for p in out.pages
                if p.char_count < T.MIN_CHARS_PER_PAGE_FOR_TEXT or (hasattr(O, "_text_layer_unusable") and O._text_layer_unusable(p.text))]
        t = time.perf_counter()
        res = O.ocr_pdf(path, weak) if weak else None
        secs = time.perf_counter() - t
        texts = {p.page_number: p.text for p in out.pages}
        repairs = 0
        if res:
            for p in res.pages:
                if p.char_count > len(texts[p.page_number]) and p.mean_confidence >= 0.35:
                    texts[p.page_number] = p.text
            repairs = sum(1 for line in res.log if "re-read with eng" in line)
        d["pages"] = [{"page": k, "text": v} for k, v in sorted(texts.items())]
        stats.append({"doc": d["id"], "pages": len(texts), "ocr_pages": len(weak), "seconds": round(secs, 1), "heading_repairs": repairs})
    (dst / "corpus.json").write_text(json.dumps(docs, ensure_ascii=False), encoding="utf-8")
    (dst / "ocr_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    import resource

    child = resource.getrusage(resource.RUSAGE_CHILDREN)
    own = resource.getrusage(resource.RUSAGE_SELF)
    (dst / "ocr_resources.json").write_text(json.dumps({
        "peak_tesseract_rss_mb": round(child.ru_maxrss / 1024, 1), "peak_python_rss_mb": round(own.ru_maxrss / 1024, 1),
        "cpu_s": round(child.ru_utime + child.ru_stime + own.ru_utime + own.ru_stime, 1),
        "wall_s": round(sum(s["seconds"] for s in stats), 1)}), encoding="utf-8")
    print("pages", sum(s["pages"] for s in stats), "ocr", sum(s["ocr_pages"] for s in stats),
          "s", round(sum(s["seconds"] for s in stats), 1), "repairs", sum(s["heading_repairs"] for s in stats))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
