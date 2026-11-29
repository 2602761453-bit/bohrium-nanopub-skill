"""Extract a page/paragraph/sentence index from a PDF for assertion drafting.

Outputs (all deterministic, no network):
  --out paragraphs.json   full index: text, page, bbox, sentence ids
  --digest                compact JSON on stdout for the model to choose paragraphs
  --show P01-B006         print selected paragraph(s) verbatim with sentence ids

The digest is deliberately small so it fits the 16k-token response budget; the
model then requests only the paragraphs it needs.
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nanopub_lib as nb                                     # noqa: E402


def build_index(pdf_path, case=None):
    doc = nb.Document(pdf_path)
    paragraphs = []
    for page in doc.pages:
        for p in page.paragraphs:
            paragraphs.append({
                "paragraph_id": p.pid,
                "page": p.page,
                "section": p.section,
                "bbox": p.bbox,
                "size": p.size,
                "bold": p.bold,
                "text": p.text,
                "read_text": p.read_text,
                "sentences": [
                    {"sentence_id": s["sid"], "bbox": s["bbox"], "text": s["text"]}
                    for s in p.sentences
                ],
            })
    paper = nb.build_paper(doc, case, None)
    case_id = None
    if case:
        case_id = case.get("case_id") or case.get("id")
    return {
        "schema_version": "paragraphs/1.0",
        "case_id": case_id or "unknown-case",
        "paper": paper,
        "pages": [{"page": p.number, "width": round(p.rect.width, 2),
                   "height": round(p.rect.height, 2)} for p in doc.pages],
        "stats": {
            "pages": len(doc.pages),
            "paragraphs": len(paragraphs),
            "sentences": sum(len(p["sentences"]) for p in paragraphs),
            "text_chars": doc.text_chars(max_pages=len(doc.pages)),
            "text_layer": doc.text_chars() >= 50,
        },
        "paragraphs": paragraphs,
        "meta": {"extractor": f"{nb.SKILL_NAME} {nb.SKILL_VERSION}",
                 "python": sys.version.split()[0],
                 "pymupdf": getattr(nb.pymupdf, "__version__", "unknown")},
    }


SKIP_SECTIONS = ("references", "acknowledg", "author contributions", "supporting information",
                 "funding", "competing interests", "data availability", "abbreviations",
                 "conflict of interest", "supplementary")


def digest(index, sections=None, max_chars=90, limit=400):
    """Compact listing for the model: claim-bearing paragraphs only."""
    rows = []
    for p in index["paragraphs"]:
        sec = (p["section"] or "").lower()
        if any(s in sec for s in SKIP_SECTIONS):
            continue
        if sections and not any(s.lower() in sec for s in sections):
            continue
        text = " ".join((p.get("read_text") or p["text"]).split())
        if len(text) < 40:
            continue
        rows.append({
            "id": p["paragraph_id"],
            "p": p["page"],
            "sec": p["section"][:32],
            "n": len(text),
            "sent": len(p["sentences"]),
            "preview": text[:max_chars],
        })
        if len(rows) >= limit:
            break
    return {
        "case_id": index["case_id"],
        "paper": index["paper"],
        "stats": index["stats"],
        "sections": sorted({p["section"] for p in index["paragraphs"]
                            if p["section"]}),
        "paragraphs": rows,
    }


def show(index, ids):
    out = []
    for pid in ids:
        for p in index["paragraphs"]:
            if p["paragraph_id"] == pid:
                out.append({
                    "paragraph_id": p["paragraph_id"],
                    "page": p["page"],
                    "section": p["section"],
                    "read_text": p.get("read_text") or p["text"],
                    "text_normalised": p["text"],
                    "sentences": p["sentences"],
                })
                break
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf")
    ap.add_argument("--case")
    ap.add_argument("--out")
    ap.add_argument("--digest", action="store_true")
    ap.add_argument("--show", nargs="*")
    ap.add_argument("--sections", nargs="*")
    ap.add_argument("--max-chars", type=int, default=90)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    case, case_path = nb.load_case(args.case)
    pdf = nb.find_pdf(case, case_path, args.pdf)
    if not pdf:
        print(json.dumps({"status": "failed",
                          "reason": "no PDF found; pass --pdf or provide case.json"}),
              file=sys.stderr)
        return 2
    try:
        index = build_index(pdf, case)
    except Exception as exc:                                  # unreadable/encrypted
        print(json.dumps({"status": "failed", "reason": str(exc)}), file=sys.stderr)
        return 4

    if args.show:
        print(json.dumps(show(index, args.show), ensure_ascii=False, indent=2))
        return 0
    if args.digest:
        print(json.dumps(digest(index, args.sections, args.max_chars),
                         ensure_ascii=False, indent=2))
        return 0 if index["stats"]["text_layer"] else 3

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(index, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    if not args.quiet:
        print(json.dumps({
            "status": "ok" if index["stats"]["text_layer"] else "refused",
            "pdf": os.path.basename(pdf),
            "case_id": index["case_id"],
            "stats": index["stats"],
            "out": args.out,
        }, ensure_ascii=False, indent=2))
    return 0 if index["stats"]["text_layer"] else 3


if __name__ == "__main__":
    sys.exit(main())
