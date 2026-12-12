"""Runs table reconstruction over the corpus PDFs and writes tables.json beside
corpus.json (the corpus and its PDFs are not modified).

  python layout.py <corpus_dir> [doc_id ...]"""
import json, sys, time
from pathlib import Path

from goengine.extraction import tables as T


def main(src, only):
    src = Path(src)
    docs = json.loads((src / "corpus.json").read_text(encoding="utf-8"))
    out, stats = {}, []
    for d in docs:
        if only and str(d["id"]) not in only:
            continue
        t = time.perf_counter()
        found = T.read_pdf(src / "pdfs" / d["stored_path"])
        secs = round(time.perf_counter() - t, 1)
        out[str(d["id"])] = found
        stats.append({"doc": d["id"], "pages": len(d["pages"]), "tables": len(found), "seconds": secs,
                      "cells": sum(len(x["cells"]) for x in found),
                      "uncertain_cells": sum(c["uncertain"] for x in found for c in x["cells"])})
        print(stats[-1], flush=True)
    name = "tables" + ("_" + "_".join(only) if only else "")
    (src / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    import resource

    own = resource.getrusage(resource.RUSAGE_SELF)
    (src / f"{name}_stats.json").write_text(json.dumps({"documents": stats, "peak_python_rss_mb": round(own.ru_maxrss / 1024, 1),
                                                        "wall_s": round(sum(s["seconds"] for s in stats), 1)}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
