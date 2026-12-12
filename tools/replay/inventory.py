"""Corpus inventory: per-document and per-page PDF characteristics.

Run inside the app image with no network:
  python tools/replay/inventory.py <corpus_dir>
Writes <corpus_dir>/inventory.json. Read-only on the PDFs."""
import hashlib, io, json, sys
from pathlib import Path

import pymupdf
import pytesseract
from PIL import Image


def skew_degrees(img: Image.Image) -> float:
    """Projection-profile skew estimate in [-3, 3] degrees (0.5 steps)."""
    g = img.convert("L")
    g = g.resize((500, max(1, int(g.height * 500 / g.width))))
    bw = g.point(lambda p: 255 if p < 140 else 0)
    best, angle = -1.0, 0.0
    for tenth in range(-30, 31, 5):
        a = tenth / 10
        rot = bw.rotate(a, fillcolor=0)
        col = rot.resize((1, rot.height), Image.BOX)
        vals = list(col.getdata())
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        if var > best:
            best, angle = var, a
    return angle


def main(root: str) -> None:
    base = Path(root)
    docs = json.loads((base / "corpus.json").read_text(encoding="utf-8"))
    out = []
    for d in docs:
        path = base / "pdfs" / d["stored_path"]
        data = path.read_bytes()
        assert hashlib.sha256(data).hexdigest() == d["sha256"], d["file_name"]
        pdf = pymupdf.open(path)
        pages, seen = [], {}
        for i, page in enumerate(pdf, start=1):
            text = page.get_text()
            infos = page.get_image_info()
            dpi = None
            if infos:
                big = max(infos, key=lambda x: x["width"] * x["height"])
                w_in = (big["bbox"][2] - big["bbox"][0]) / 72
                dpi = round(big["width"] / w_in) if w_in else None
            pix = page.get_pixmap(dpi=60)
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            g = img.convert("L")
            ink = sum(1 for p in g.getdata() if p < 140) / (g.width * g.height)
            digest = hashlib.md5(pix.samples).hexdigest()
            dup_of = seen.get(digest)
            seen.setdefault(digest, i)
            try:
                osd = pytesseract.image_to_osd(
                    Image.open(io.BytesIO(page.get_pixmap(dpi=150).tobytes("png"))), output_type=pytesseract.Output.DICT)
                rotate, osd_conf = osd.get("rotate"), osd.get("orientation_conf")
            except pytesseract.TesseractError:
                rotate, osd_conf = None, None
            pages.append({"page": i, "text_layer_chars": len(text.strip()), "images": len(infos), "image_dpi": dpi,
                          "pdf_rotation": page.rotation, "osd_rotate": rotate, "osd_conf": osd_conf,
                          "skew_deg": skew_degrees(img), "ink_ratio": round(ink, 4), "blank": ink < 0.002,
                          "duplicate_of_page": dup_of})
        out.append({"id": d["id"], "record_id": d["record_id"], "sha256": d["sha256"], "file_name": d["file_name"],
                    "source_url": d["source_url"], "byte_size": d["byte_size"], "page_count": len(pdf),
                    "producer": (pdf.metadata or {}).get("producer", "").strip(), "pages": pages})
    (base / "inventory.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("inventoried", len(out), "documents,", sum(x["page_count"] for x in out), "pages")


if __name__ == "__main__":
    main(sys.argv[1])
