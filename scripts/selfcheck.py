"""End-to-end self-check for the nanopub-assertion-extractor skill.

Runs the two reference papers through extract -> draft -> verify, then attacks
the pipeline with deliberately corrupted drafts (quote, page, bbox, predicate,
missing premise, atomicity) and a scanned PDF. Every failure mode must be caught
and downgraded, never silently accepted.

Usage:
    python selfcheck.py [--papers DIR] [--out DIR] [--verbose]

The two reference PDFs are not shipped with the skill (size limits); fetch them
from the URLs in examples/README.md or pass --papers.
Exit code 0 = all checks passed, 1 = at least one failed.
"""
import argparse
import copy
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nanopub_lib as nb                                     # noqa: E402
from validate_schema import SchemaError, validate_doc        # noqa: E402
from extract_paragraphs import build_index, digest           # noqa: E402

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXAMPLES = os.path.join(SKILL_DIR, "examples")
SCRIPTS = os.path.join(SKILL_DIR, "scripts")

RESULTS = []


def record(name, ok, detail=""):
    RESULTS.append({"test": name, "ok": bool(ok), "detail": detail})
    print(("PASS  " if ok else "FAIL  ") + name + ((" | " + detail) if detail else ""))


def load(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def run_verify(pdf, draft, case=None, params=None):
    return nb.verify_draft(pdf, draft, case=case, params=params or {},
                           commands=["selfcheck"])


def schema_ok(result):
    try:
        validate_doc(result, nb.SCHEMA_PATH)
        return True, ""
    except SchemaError as exc:
        return False, str(exc)


def by_id(result, aid):
    return next((a for a in result["assertions"] if a["assertion_id"] == aid), None)


def issue_codes(a):
    return {i["code"] for i in a.get("issues", [])}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--papers", default=os.path.join(SKILL_DIR, "..", "..", "papers"))
    ap.add_argument("--out", default=os.path.join(tempfile.gettempdir(),
                                                  "nanopub-selfcheck"))
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    os.makedirs(args.out, exist_ok=True)

    husk_pdf = os.path.join(args.papers, "husk-pa-mortality.pdf")
    res_pdf = os.path.join(args.papers, "resnet.pdf")
    for p in (husk_pdf, res_pdf):
        if not os.path.exists(p):
            print(f"SKIP: reference PDF missing: {p}")
            print("      download URLs are in examples/README.md")
            return 2

    case_husk = load(os.path.join(EXAMPLES, "case-husk.json"))
    case_res = load(os.path.join(EXAMPLES, "case-resnet.json"))
    draft_husk = load(os.path.join(EXAMPLES, "husk.draft.json"))
    draft_res = load(os.path.join(EXAMPLES, "resnet.draft.json"))

    # ------------------------------------------------ vocabulary consistency
    vocab = nb.load_vocab()
    enums = nb.load_schema_enums()
    used_types = set()
    for entry in vocab.entries.values():
        used_types |= set(entry.get("subject_types") or [])
        used_types |= set(entry.get("object_types") or [])
    bad_types = sorted(used_types - set(enums["entity_type"]))
    record("all vocabulary entity types are allowed by the schema",
           not bad_types, str(bad_types))
    bad_cues = []
    for cid, entry in vocab.entries.items():
        for pat in entry.get("cue_patterns") or []:
            try:
                re.compile(pat)
            except re.error as exc:
                bad_cues.append(f"{cid}: {exc}")
    record("all vocabulary cue regexes compile", not bad_cues, "; ".join(bad_cues[:3]))
    record("vocabulary has 50 controlled predicates", len(vocab.entries) == 50,
           str(len(vocab.entries)))

    # --------------------------------------------------- paragraph index/digest
    index = build_index(husk_pdf, case_husk)
    record("paragraph index has sentence ids and bboxes",
           index["stats"]["paragraphs"] > 100 and
           all(p["sentences"] for p in index["paragraphs"][:20]))
    dg = digest(index)
    record("digest is compact enough for the token budget",
           len(json.dumps(dg)) < 60000, f"{len(json.dumps(dg))} chars")

    # ---------------------------------------------------------------- A. HUSK
    result_h, code_h = run_verify(husk_pdf, draft_husk, case_husk)
    ok, err = schema_ok(result_h)
    record("HUSK output validates against schema", ok, err)
    record("HUSK status is partial (1 unresolved + indirect claims)",
           result_h["status"] == "partial", result_h["status"])
    st = result_h["summary"]["by_status"]
    record("HUSK has 3 verified assertions", st["verified"] >= 3, str(st))
    record("HUSK has 2 partially_supported indirect claims",
           st["partially_supported"] == 2, str(st))
    record("HUSK has 1 unresolved claim",
           result_h["summary"]["n_unresolved"] == 1,
           str([u["reason"] for u in result_h["unresolved"]]))
    u = result_h["unresolved"][0]
    record("HUSK unresolved reason is OBJECT_NOT_GROUNDED",
           u["reason"] == "OBJECT_NOT_GROUNDED", u["reason"])
    record("HUSK unresolved keeps page+bbox+quote",
           bool(u.get("page") and u.get("bbox") and u.get("quote")))
    a1 = by_id(result_h, "A-0001")
    record("HUSK A-0001 bbox equals verified character union",
           a1["evidence"]["bbox"] == [200.01, 589.38, 551.81, 612.88],
           str(a1["evidence"]["bbox"]))
    record("HUSK compound sentence split into 2 sibling assertions",
           a1["provenance"]["n_splits"] == 2 and
           by_id(result_h, "A-0002")["provenance"]["split_of"] ==
           a1["provenance"]["split_of"])
    record("HUSK qualifier support span independently verified",
           any(s["kind"] == "qualifier_span" for s in a1["evidence"]["supports"]))
    record("HUSK indirect claim cites a verified premise span",
           any(s["kind"] == "premise_span"
               for s in by_id(result_h, "A-0004")["evidence"]["supports"]))

    # -------------------------------------------------------------- B. ResNet
    result_r, code_r = run_verify(res_pdf, draft_res, case_res)
    ok, err = schema_ok(result_r)
    record("ResNet output validates against schema", ok, err)
    record("ResNet status is success", result_r["status"] == "success",
           result_r["status"])
    record("ResNet 4/4 assertions verified",
           result_r["summary"]["by_status"]["verified"] == 4,
           str(result_r["summary"]["by_status"]))
    r1 = by_id(result_r, "A-0001")
    r2 = by_id(result_r, "A-0002")
    record("ResNet compound sentence split into 2 assertions",
           r1["provenance"]["n_splits"] == 2 and r2["provenance"]["n_splits"] == 2)
    record("ResNet causal claim accepted with 'due to' evidence",
           by_id(result_r, "A-0004")["predicate"]["canonical"] == "causes" and
           by_id(result_r, "A-0004")["status"] == "verified")

    # ------------------------------------------------------- C. tampered quote
    d = copy.deepcopy(draft_husk)
    d["assertions"][2]["evidence"]["quote"] = d["assertions"][2]["evidence"][
        "quote"].replace("protective effect", "causal effect")
    res, _ = run_verify(husk_pdf, d, case_husk)
    reasons = [x["reason"] for x in res["unresolved"]]
    record("tampered quote -> QUOTE_NOT_FOUND unresolved", "QUOTE_NOT_FOUND" in reasons,
           str(reasons))
    record("tampered quote is not asserted", by_id(res, "A-0003") is None)
    record("tampered quote keeps the model claim for audit",
           any("causal effect" in (x.get("quote") or "") for x in res["unresolved"]))

    # -------------------------------------------------------- D. tampered page
    d = copy.deepcopy(draft_husk)
    d["assertions"][2]["evidence"]["page"] = 2
    res, _ = run_verify(husk_pdf, d, case_husk)
    a3 = by_id(res, "A-0003")
    record("wrong page auto-corrected to the verified page",
           a3 is not None and a3["evidence"]["page"] == 1,
           str(a3["evidence"]["page"] if a3 else None))
    record("wrong page flagged PAGE_MISMATCH and downgraded",
           a3 is not None and "PAGE_MISMATCH" in issue_codes(a3) and
           a3["status"] == "partially_supported", a3["status"] if a3 else "")

    # -------------------------------------------------------- E. tampered bbox
    d = copy.deepcopy(draft_husk)
    d["assertions"][2]["evidence"]["bbox"] = [10, 10, 60, 40]
    res, _ = run_verify(husk_pdf, d, case_husk)
    a3 = by_id(res, "A-0003")
    record("wrong bbox recomputed from characters, not trusted",
           a3 is not None and a3["evidence"]["bbox"] == [200.01, 659.39, 570.16, 682.89],
           str(a3["evidence"]["bbox"] if a3 else None))
    record("wrong bbox flagged BBOX_RECOMPUTED but keeps verified status",
           a3 is not None and "BBOX_RECOMPUTED" in issue_codes(a3) and
           a3["status"] == "verified", a3["status"] if a3 else "")
    record("model-claimed bbox kept for audit",
           a3 is not None and a3["evidence"].get("bbox_claims") == [[10, 10, 60, 40]])

    # --------------------------------------------------- F. invented predicate
    d = copy.deepcopy(draft_husk)
    d["assertions"][2]["predicate"] = {"canonical": "causes_mortality",
                                       "surface": "caused death"}
    res, _ = run_verify(husk_pdf, d, case_husk)
    rec = next((x for x in res["unresolved"]
                if x["reason"] == "PREDICATE_NOT_IN_VOCAB"), None)
    record("invented predicate -> PREDICATE_NOT_IN_VOCAB", rec is not None,
           str([x["reason"] for x in res["unresolved"]]))
    record("invented predicate gets vocabulary suggestions",
           rec is not None and "suggested_actions" in rec)
    record("invented predicate is not asserted", by_id(res, "A-0003") is None)

    # ------------------------------------------------- G. indirect no premise
    d = copy.deepcopy(draft_husk)
    for a in d["assertions"]:
        if a["assertion_id"] == "A-0004":
            a["evidence"]["supports"] = []
    res, _ = run_verify(husk_pdf, d, case_husk)
    rec = next((x for x in res["unresolved"] if x["reason"] == "MISSING_PREMISE"), None)
    record("indirect inference without premise -> MISSING_PREMISE", rec is not None,
           str([x["reason"] for x in res["unresolved"]]))

    # ------------------------------------------------- H. not-atomic assertion
    d = copy.deepcopy(draft_res)
    d["assertions"] = [{
        "assertion_id": "A-0099",
        "subject": {"name": "residual networks", "surface": "residual networks",
                    "type": "model"},
        "predicate": {"canonical": "improves", "surface": "easier to optimize",
                      "direction": "positive", "claim_strength": "associational"},
        "object": {"name": "optimization ease", "surface": "easier to optimize",
                   "type": "metric"},
        "evidence": {
            "quote": "We provide comprehensive empirical evidence showing that these "
                     "residual networks are easier to optimize, and can gain accuracy "
                     "from considerably increased depth",
            "role": "direct_support"},
    }]
    res, _ = run_verify(res_pdf, d, case_res)
    a = by_id(res, "A-0099")
    record("whole compound sentence in one assertion -> NOT_ATOMIC_COMPOUND",
           a is not None and "NOT_ATOMIC_COMPOUND" in issue_codes(a),
           str(sorted(issue_codes(a)) if a else res["unresolved"]))
    record("not-atomic assertion downgraded to partially_supported",
           a is not None and a["status"] == "partially_supported",
           a["status"] if a else "")

    # ---------------------------------------------------------- I. scanned PDF
    scanned = os.path.join(args.out, "scanned-husk.pdf")
    src = nb.pymupdf.open(husk_pdf)
    page = src[0]
    pix = page.get_pixmap(dpi=120)
    out = nb.pymupdf.open()
    np_ = out.new_page(width=page.rect.width, height=page.rect.height)
    np_.insert_image(np_.rect, pixmap=pix)
    out.save(scanned)
    out.close()
    src.close()
    res, code = run_verify(scanned, draft_res, case_res)
    record("scanned PDF -> refused with NO_TEXT_LAYER", res["status"] == "refused" and
           any(u["reason"] == "NO_TEXT_LAYER" for u in res["unresolved"]),
           res["status"])
    record("scanned PDF returns exit code 3", code == 3, str(code))

    # ------------------------------------------------------- J. strict exit 6
    d = copy.deepcopy(draft_husk)
    d["assertions"][2]["evidence"]["quote"] = "fabricated sentence not in the paper"
    bad = os.path.join(args.out, "tampered.draft.json")
    with open(bad, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False)
    cmd = [sys.executable, os.path.join(SCRIPTS, "verify_assertions.py"),
           "--pdf", husk_pdf, "--draft", bad, "--strict",
           "--out", os.path.join(args.out, "tampered.result.json"), "--quiet"]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    record("--strict exits 6 when an assertion is unresolved", proc.returncode == 6,
           f"exit={proc.returncode}")

    # ------------------------------------------------------ K. determinism
    r1, _ = run_verify(husk_pdf, draft_husk, case_husk)
    r2, _ = run_verify(husk_pdf, draft_husk, case_husk)

    def strip_time(r):
        r = copy.deepcopy(r)
        r.pop("generated_at", None)
        r["run"].pop("started_at", None)
        r["run"].pop("duration_seconds", None)
        return r
    record("two runs produce identical content (determinism)",
           strip_time(r1) == strip_time(r2))

    # ------------------------------------------------------ write report
    failed = [x for x in RESULTS if not x["ok"]]
    report = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "skill": {"name": nb.SKILL_NAME, "version": nb.SKILL_VERSION},
        "n_tests": len(RESULTS),
        "n_failed": len(failed),
        "results": RESULTS,
        "outputs": {},
    }
    for name, res in (("husk", result_h), ("resnet", result_r)):
        p = os.path.join(args.out, f"{name}.result.json")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=2)
        report["outputs"][name] = {"path": p, "status": res["status"],
                                   "n_assertions": res["summary"]["n_assertions"]}
    with open(os.path.join(args.out, "selfcheck-report.json"), "w",
              encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed; "
          f"report: {os.path.join(args.out, 'selfcheck-report.json')}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
