"""Render evidence previews: page crops with the verified bboxes drawn.

The rectangles come from result.json (already recomputed from the PDF character
layer by verify_assertions.py), so a reviewer can see exactly which characters
each assertion points at.

Usage:
    python render_preview.py --pdf paper.pdf --result result.json --out previews/
"""
import argparse
import json
import os
import sys

try:
    import pymupdf
except ImportError:                                       # pragma: no cover
    import fitz as pymupdf

PAD_X, PAD_Y = 42, 26


def draw_crop(pdf, page_no, boxes, out_path, zoom=2.2):
    doc = pymupdf.open(pdf)
    page = doc[page_no - 1]
    colors = [(0.85, 0.10, 0.10), (0.10, 0.35, 0.85), (0.10, 0.60, 0.20)]
    for k, (bbox, color) in enumerate(zip(boxes, colors * 8)):
        page.draw_rect(pymupdf.Rect(*bbox), color=color, width=1.2)
    x0 = max(0, min(b[0] for b in boxes) - PAD_X)
    y0 = max(0, min(b[1] for b in boxes) - PAD_Y)
    x1 = min(page.rect.width, max(b[2] for b in boxes) + PAD_X)
    y1 = min(page.rect.height, max(b[3] for b in boxes) + PAD_Y)
    pix = page.get_pixmap(clip=pymupdf.Rect(x0, y0, x1, y1),
                          matrix=pymupdf.Matrix(zoom, zoom))
    pix.save(out_path)
    doc.close()
    return {"file": os.path.basename(out_path), "page": page_no,
            "width": pix.width, "height": pix.height}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--result", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--max", type=int, default=20)
    ap.add_argument("--zoom", type=float, default=2.2)
    args = ap.parse_args(argv)

    with open(args.result, encoding="utf-8") as fh:
        result = json.load(fh)
    os.makedirs(args.out, exist_ok=True)
    index = {"case_id": result.get("case_id"), "items": []}
    n = 0
    for a in result.get("assertions", []):
        if n >= args.max:
            break
        ev = a.get("evidence") or {}
        boxes = [ev.get("bbox")] + [s.get("bbox") for s in ev.get("supports") or []]
        boxes = [b for b in boxes if b and len(b) == 4]
        if not boxes:
            continue
        path = os.path.join(args.out, f"{a['assertion_id']}.png")
        info = draw_crop(args.pdf, ev["page"], boxes, path, args.zoom)
        info.update({"id": a["assertion_id"], "kind": "assertion",
                     "status": a.get("status"), "quote": ev.get("quote", "")[:200],
                     "bbox": ev.get("bbox"), "supports": len(ev.get("supports") or [])})
        index["items"].append(info)
        n += 1
    for u in result.get("unresolved", []):
        if n >= args.max or not u.get("bbox") or not u.get("page"):
            continue
        path = os.path.join(args.out, f"{u['candidate_id']}.png")
        info = draw_crop(args.pdf, u["page"], [u["bbox"]], path, args.zoom)
        info.update({"id": u["candidate_id"], "kind": "unresolved",
                     "status": u.get("reason"), "quote": (u.get("quote") or "")[:200],
                     "bbox": u["bbox"], "supports": 0})
        index["items"].append(info)
        n += 1
    with open(os.path.join(args.out, "index.json"), "w", encoding="utf-8",
              newline="\n") as fh:
        json.dump(index, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(json.dumps({"out": args.out, "n_previews": len(index["items"]),
                      "index": os.path.join(args.out, "index.json")},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
