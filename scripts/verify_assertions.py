"""Verify a draft assertion file against the source PDF and emit result.json.

Every quote is re-located character-by-character in the PDF; the bbox is
recomputed; predicate ids are checked against the controlled vocabulary; claims
that cannot be grounded are downgraded to `unresolved` instead of guessed.

Exit codes:
  0  result written (success or partial)
  2  invalid draft / output failed schema validation
  3  refused (no text layer)
  4  PDF unreadable
  6  --strict and at least one assertion is unresolved/rejected
"""
import argparse
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nanopub_lib as nb                                     # noqa: E402
from validate_schema import SchemaError, validate_doc        # noqa: E402


def summary_of(result):
    return {
        "case_id": result.get("case_id"),
        "status": result.get("status"),
        "status_reason": result.get("status_reason", "")[:160],
        "n_assertions": result.get("summary", {}).get("n_assertions"),
        "by_status": result.get("summary", {}).get("by_status"),
        "n_unresolved": result.get("summary", {}).get("n_unresolved"),
        "quality": result.get("quality"),
        "paper": {
            "title": result.get("paper", {}).get("title"),
            "year": result.get("paper", {}).get("year"),
            "doi": result.get("paper", {}).get("doi"),
            "pdf_sha256": (result.get("paper", {}).get("pdf_sha256") or "")[:16],
        },
        "out": None,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--pdf")
    ap.add_argument("--case")
    ap.add_argument("--draft", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--strict", action="store_true",
                    help="exit 6 if any assertion is unresolved or rejected")
    ap.add_argument("--min-quote", type=int, default=nb.DEFAULT_PARAMS["min_quote_chars"])
    ap.add_argument("--max-quote", type=int, default=nb.DEFAULT_PARAMS["max_quote_chars"])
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
        draft = nb.load_json(args.draft)
    except Exception as exc:
        print(json.dumps({"status": "failed",
                          "reason": f"draft is not valid JSON: {exc}"}), file=sys.stderr)
        return 2

    params = {"min_quote_chars": args.min_quote, "max_quote_chars": args.max_quote,
              "strict": args.strict}
    commands = ["python verify_assertions.py " + " ".join(sys.argv[1:])]
    try:
        result, code = nb.verify_draft(pdf, draft, case=case, params=params,
                                       commands=commands)
    except nb.DraftError as exc:
        print(json.dumps({"status": "failed", "reason": str(exc)}), file=sys.stderr)
        return 2
    except Exception as exc:                                  # unreadable PDF etc.
        print(json.dumps({"status": "failed", "reason": str(exc),
                          "trace": traceback.format_exc().splitlines()[-3:]}),
              file=sys.stderr)
        return 4

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    schema_errors = []
    try:
        validate_doc(result, nb.SCHEMA_PATH)
    except SchemaError as exc:
        schema_errors.append(str(exc))

    if schema_errors:
        result["status"] = "failed"
        result["status_reason"] = "output failed schema validation: " + \
            "; ".join(schema_errors[:3])
        result["run"].setdefault("notes", []).extend(schema_errors[:5])

    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
        fh.write("\n")

    if not args.quiet:
        s = summary_of(result)
        s["out"] = args.out
        if schema_errors:
            s["schema_errors"] = schema_errors
        print(json.dumps(s, ensure_ascii=False, indent=2))

    if schema_errors:
        return 2
    if result["status"] == "refused":
        return 3
    if args.strict and (result["summary"]["n_unresolved"] or
                        result["summary"]["by_status"].get("rejected")):
        return 6
    return 0


if __name__ == "__main__":
    sys.exit(main())
