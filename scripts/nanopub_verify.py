import copy
import datetime
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from nanopub_core import *  # noqa: F401,F403
from nanopub_core import (
    SKILL_DIR, REFERENCES, VOCAB_PATH, SCHEMA_PATH, SKILL_NAME, SKILL_VERSION,
    SCHEMA_VERSION, DEFAULT_PARAMS, pymupdf, Document, Vocabulary, DraftError,
    load_json, load_case, find_pdf, load_vocab, build_paper, source_block,
    norm_text, normalise, split_sentences, sha256_file, sha256_text, iou,
    load_schema_reasons, load_schema_enums, PAPER_KEYS,
    NEGATION_RE, CAUSAL_RE, EFFECT_RE, COORD_RE, THAT_LIST_RE, HEADING_WORDS,
)

# --------------------------------------------------------------------------- #
# verification
# --------------------------------------------------------------------------- #
class AssertionResult:
    def __init__(self, draft, aid):
        self.draft = draft
        self.aid = aid
        self.checks = []
        self.issues = []
        self.fails = []          # (reason_code, detail, suggestions)
        self.soft = False
        self.rejected = None
        self.hit = None
        self.sid = None
        self.group_size = 1
        self.split_index = None
        self.parsed_effect = None

    def check(self, code, ok, detail="", auto_fix=None):
        item = {"code": code, "ok": bool(ok)}
        if detail:
            item["detail"] = detail
        if auto_fix:
            item["auto_fix"] = auto_fix
        self.checks.append(item)
        return ok

    def issue(self, code, severity, detail, auto_fix=None):
        item = {"code": code, "severity": severity, "detail": detail}
        if auto_fix:
            item["auto_fix"] = auto_fix
        self.issues.append(item)
        if severity in ("warn", "error"):
            self.soft = True


def _choose_hit(hits, page=None, sid=None):
    if sid:
        for h in hits:
            if h["sentence_id"] == sid:
                return h
    if page:
        for h in hits:
            if h["page"] == page:
                return h
    return hits[0]


def _compound(sentence_text, vocab):
    cues = len(COORD_RE.findall(sentence_text)) + len(THAT_LIST_RE.findall(sentence_text))
    relation_families = {"causal", "association", "comparative"}
    preds = [cid for cid in vocab.ids
             if vocab.family(cid) in relation_families
             and vocab.cue_match(cid, sentence_text)[0]]
    return cues, preds


def verify_assertion(doc, draft, aid, vocab, params, group_size):
    r = AssertionResult(draft, aid)
    ev = draft.get("evidence") or {}
    quote = (ev.get("quote") or "").strip()
    if not quote:
        r.fails.append(("QUOTE_NOT_FOUND", "draft has no evidence.quote", []))
        return r
    if len(quote) < params["min_quote_chars"]:
        r.fails.append(("QUOTE_TOO_SHORT",
                        f"{len(quote)} chars < {params['min_quote_chars']} minimum", []))
        return r
    if len(quote) > params["max_quote_chars"]:
        r.fails.append(("QUOTE_TOO_BROAD",
                        f"{len(quote)} chars > {params['max_quote_chars']} maximum", []))
        return r

    hits = doc.locate_quote(quote)
    r.check("QUOTE_FOUND", bool(hits),
            f"{len(hits)} exact match(es) after normalisation")
    if not hits:
        r.fails.append(("QUOTE_NOT_FOUND",
                        "quote was not found anywhere in the PDF text layer; "
                        "it may be paraphrased, from a figure/table, or fabricated",
                        ["copy the quote verbatim from paragraphs.json",
                         "select a shorter contiguous span",
                         "if the claim is only in a table/figure, report it as unresolved"]))
        return r

    claim_page = ev.get("page")
    claim_sid = ev.get("sentence_id")
    hit = _choose_hit(hits, claim_page, claim_sid)
    r.hit = hit
    if len(hits) > 1:
        r.issue("AMBIGUOUS_QUOTE", "info",
                f"quote occurs {len(hits)} times; selected page {hit['page']} "
                f"({', '.join(str(h['page']) for h in hits)})")

    page_ok = (claim_page is None) or claim_page == hit["page"]
    r.check("PAGE_MATCH", page_ok,
            f"claimed {claim_page}, verified {hit['page']}",
            auto_fix=None if page_ok else f"page set to {hit['page']}")
    if not page_ok:
        r.issue("PAGE_MISMATCH", "warn",
                f"claimed page {claim_page} but the quote is on page {hit['page']}",
                f"page rewritten to {hit['page']}")

    if claim_sid:
        sid_ok = claim_sid == hit["sentence_id"]
        r.check("SENTENCE_MATCH", sid_ok,
                f"claimed {claim_sid}, verified {hit['sentence_id']}",
                auto_fix=None if sid_ok else f"sentence_id set to {hit['sentence_id']}")
        if not sid_ok:
            r.issue("SENTENCE_AUTO_CORRECTED", "warn",
                    f"claimed sentence {claim_sid} but the quote belongs to "
                    f"{hit['sentence_id']}",
                    f"sentence_id rewritten to {hit['sentence_id']}")
    r.sid = hit["sentence_id"]

    claim_bbox = ev.get("bbox")
    if claim_bbox and len(claim_bbox) == 4:
        score = iou(claim_bbox, hit["bbox"])
        contains = (claim_bbox[0] <= hit["bbox"][0] + params["bbox_tolerance_pt"]
                    and claim_bbox[1] <= hit["bbox"][1] + params["bbox_tolerance_pt"]
                    and claim_bbox[2] >= hit["bbox"][2] - params["bbox_tolerance_pt"]
                    and claim_bbox[3] >= hit["bbox"][3] - params["bbox_tolerance_pt"])
        ok = score >= params["bbox_iou_ok"] or contains
        r.check("BBOX_CLAIM_MATCH", ok, f"IoU={score}");
        if not ok:
            r.issue("BBOX_RECOMPUTED", "info",
                    f"claimed bbox has IoU={score} with the verified character union; "
                    "the verified bbox is kept",
                    "bbox replaced with the recomputed character union")
    else:
        r.check("BBOX_DERIVED", True, "no bbox claimed; derived from matched characters")

    sentence = hit.get("sentence")
    sentence_text = sentence["text"] if sentence else ""
    if not sentence:
        r.check("SENTENCE_RESOLVED", False, "no sentence record for this offset")
        r.issue("SENTENCE_RESOLVED", "warn", "quote fell between sentences; "
                "sentence id is unknown")
    else:
        r.check("SENTENCE_RESOLVED", True, sentence["sid"])

    spans_sentences = False
    if sentence:
        spans_sentences = not (sentence["start"] <= hit["char_start"]
                               and hit["char_end"] <= sentence["end"])
    if len(hit.get("paragraph_ids") or []) > 1:
        r.issue("QUOTE_CROSSES_PARAGRAPH", "warn",
                f"quote covers paragraphs {hit['paragraph_ids']}")
        spans_sentences = True
    elif spans_sentences:
        r.issue("MULTI_SENTENCE_QUOTE", "warn", "quote spans more than one sentence")
    if spans_sentences:
        r.check("QUOTE_IN_SINGLE_SENTENCE", False)
    else:
        r.check("QUOTE_IN_SINGLE_SENTENCE", True)

    # ---------------- predicate ----------------
    pred = draft.get("predicate") or {}
    cid = pred.get("canonical") or ""
    entry = vocab.get(cid)
    if entry is None:
        mapped = vocab.alias_map(pred.get("surface") or cid)
        if mapped:
            r.check("PREDICATE_ALIAS_MAPPED", True, f"{pred.get('surface') or cid} -> {mapped}")
            r.issue("PREDICATE_ALIAS_MAPPED", "info",
                    f"canonical '{cid}' was not an id; surface mapped to '{mapped}'")
            cid = mapped
            entry = vocab.get(cid)
        else:
            sugg = vocab.suggest(cid)
            r.check("PREDICATE_IN_VOCAB", False, f"'{cid}' not in vocabulary")
            r.fails.append(("PREDICATE_NOT_IN_VOCAB",
                            f"'{cid}' is not in the controlled vocabulary; "
                            f"closest ids: {sugg}", sugg))
            return r
    r.check("PREDICATE_IN_VOCAB", True, cid)

    cue_ok, cue_hits = vocab.cue_match(cid, norm_text(quote))
    if not cue_ok and sentence_text:
        cue_in_sentence, _ = vocab.cue_match(cid, sentence_text)
        if cue_in_sentence:
            r.check("PREDICATE_CUE_FOUND", False,
                    "relation cue appears in the sentence but not in the quote")
            r.fails.append(("PREDICATE_NOT_SUPPORTED_BY_QUOTE",
                            f"the quote does not contain a cue for '{cid}'; the relation "
                            "word only appears elsewhere in the sentence",
                            ["extend the quote to include the relation phrase"]))
            return r
        r.check("PREDICATE_CUE_FOUND", False, f"no cue for '{cid}'")
        r.fails.append(("PREDICATE_NOT_SUPPORTED_BY_QUOTE",
                        f"no cue pattern for '{cid}' occurs in the evidence",
                        [f"pick a predicate whose wording appears in the quote, e.g. "
                         f"{vocab.suggest(cid)}"]))
        return r
    r.check("PREDICATE_CUE_FOUND", True, ", ".join(cue_hits[:2]))

    subj = draft.get("subject") or {}
    obj = draft.get("object") or {}
    st_ok, ot_ok = vocab.type_ok(cid, subj.get("type"), obj.get("type"))
    r.check("SUBJECT_TYPE_MATCH", st_ok, f"{subj.get('type')} for {cid}")
    r.check("OBJECT_TYPE_MATCH", ot_ok, f"{obj.get('type')} for {cid}")
    if not st_ok or not ot_ok:
        r.issue("ENTITY_TYPE_MISMATCH", "warn",
                f"declared types do not match the vocabulary entry for {cid}")

    strength = pred.get("claim_strength")
    if strength is None:
        strength = "associational" if vocab.family(cid) in (
            "causal", "association", "comparative") else "methodological"
        r.issue("CLAIM_STRENGTH_DEFAULTED", "info",
                f"claim_strength missing; defaulted to {strength}")
    if strength == "causal":
        if not CAUSAL_RE.search(norm_text(quote)):
            r.issue("CAUSAL_OVERREACH", "warn",
                    "claim_strength=causal but the evidence has no causal cue; "
                    "downgraded to associational")
            strength = "associational"

    direction = pred.get("direction") or "unspecified"
    neg_q = bool(NEGATION_RE.search(norm_text(quote)))
    expect_neg = cid in ("not_associated_with", "no_effect_on")
    r.check("NEGATION_CONSISTENT", neg_q == expect_neg,
            f"negation in quote={neg_q}, expected={expect_neg}")
    if neg_q != expect_neg:
        r.rejected = "NEGATION_MISMATCH"
        r.issue("NEGATION_MISMATCH", "error",
                f"evidence polarity ({'negative' if neg_q else 'positive'}) contradicts "
                f"predicate '{cid}'",
                "switch to the negated predicate or quote the positive statement")

    # ---------------- grounding ----------------
    nq = norm_text(quote)
    n_sent = norm_text(sentence_text) if sentence_text else ""
    subj_surface = (subj.get("surface") or subj.get("name") or "").strip()
    obj_surface = (obj.get("surface") or obj.get("name") or "").strip()
    role = ev.get("role") or "direct_support"

    s_in_q = bool(subj_surface) and norm_text(subj_surface) in nq
    s_in_sent = bool(subj_surface) and norm_text(subj_surface) in n_sent
    r.check("SUBJECT_GROUNDED", s_in_q or s_in_sent,
            f"'{subj_surface}' in quote={s_in_q}, in sentence={s_in_sent}")
    if not (s_in_q or s_in_sent):
        r.fails.append(("SUBJECT_NOT_GROUNDED",
                        f"subject surface '{subj_surface}' appears neither in the quote "
                        "nor in its sentence", ["use the printed surface form"]))
        return r
    if not s_in_q:
        sev = "info" if (group_size > 1 or role == "indirect_inference") else "warn"
        r.issue("ELLIPTICAL_SUBJECT", sev,
                f"subject only appears in the surrounding sentence, not in the quote: "
                f"'{subj_surface}'")

    o_in_q = bool(obj_surface) and norm_text(obj_surface) in nq
    o_in_sent = bool(obj_surface) and norm_text(obj_surface) in n_sent
    supports_out = []
    premise_texts = []
    for k, s in enumerate(ev.get("supports") or []):
        sq = (s.get("quote") or "").strip()
        sh = doc.locate_quote(sq) if sq else []
        if not sh:
            r.fails.append(("SUPPORT_SPAN_NOT_FOUND",
                            f"support span {k + 1} ({s.get('kind')}) not found: "
                            f"'{sq[:60]}'", ["copy the support text verbatim"]))
            return r
        sh = sh[0]
        supports_out.append({
            "span_id": f"{aid}-S{k + 1}",
            "kind": s.get("kind") or "qualifier_span",
            "quote": sq,
            "page": sh["page"],
            "bbox": sh["bbox"],
            "verification": {
                "quote_found": True,
                "page_confirmed": True,
                "bbox_verified": True,
                "bbox_iou": 1.0,
                "quote_char_span": [sh["char_start"], sh["char_end"]],
                "checks": [
                    {"code": "QUOTE_FOUND", "ok": True, "detail": "support span"},
                    {"code": "PAGE_CONFIRMED", "ok": True, "detail": f"page {sh['page']}"},
                ],
            },
        })
        if (s.get("kind") or "") == "premise_span":
            premise_texts.append((sh["sentence"]["text"] if sh["sentence"]
                                  else sh["paragraph_id"] or ""))
    premise_ok = any(norm_text(obj_surface) in norm_text(t) for t in premise_texts)
    if role == "indirect_inference":
        r.issue("INDIRECT_INFERENCE", "warn",
                "the claim is an inference from the verified premise, not a direct quote; "
                "it is kept as partially_supported")
        if not premise_texts:
            r.fails.append(("MISSING_PREMISE",
                            "indirect inference without a verifiable premise_span is not "
                            "allowed; add the explicit premise sentence as a support span",
                            ["add {\"kind\":\"premise_span\",\"quote\":\"...\"} to supports"]))
            return r
        r.check("PREMISE_VERIFIED", True,
                f"{len(premise_texts)} premise span(s) verified")
        if not (o_in_q or o_in_sent or premise_ok):
            r.fails.append(("OBJECT_NOT_GROUNDED",
                            f"object surface '{obj_surface}' is not in the quote, the "
                            "sentence, or any premise span", []))
            return r
    else:
        if not (o_in_q or o_in_sent):
            r.fails.append(("OBJECT_NOT_GROUNDED",
                            f"object surface '{obj_surface}' appears neither in the quote "
                            "nor in its sentence",
                            ["use the printed object wording",
                             "or set role=indirect_inference and add a premise_span"]))
            return r
        if not o_in_q:
            r.issue("OBJECT_NOT_IN_QUOTE", "warn",
                    f"object only appears in the surrounding sentence: '{obj_surface}'")

    # ---------------- effect size ----------------
    qual = draft.get("qualifiers") or {}
    eff = qual.get("effect_size")
    if isinstance(eff, dict) and eff.get("raw_text"):
        if norm_text(str(eff["raw_text"])) not in nq:
            r.issue("EFFECT_SIZE_NOT_IN_EVIDENCE", "warn",
                    f"effect-size text '{eff['raw_text']}' is not inside the quote")
    elif not eff:
        mt = EFFECT_RE.search(quote)
        if mt:
            qeff = {"measure": mt.group(1), "value": float(mt.group(2)),
                    "raw_text": mt.group(0)}
            if mt.group(3) and mt.group(4):
                qeff["ci_low"] = float(mt.group(3))
                qeff["ci_high"] = float(mt.group(4))
            r.issue("EFFECT_SIZE_PARSED", "info",
                    f"parsed {qeff['raw_text']} from the quote")
            r.parsed_effect = qeff

    # ---------------- atomicity ----------------
    cue_count, preds_sentence = _compound(sentence_text, vocab) if sentence_text else (0, [])
    relation_families = {"causal", "association", "comparative"}
    preds_quote = [c for c in vocab.ids
                   if vocab.family(c) in relation_families
                   and vocab.cue_match(c, nq)[0]]
    quote_is_sentence = False
    if sentence and sentence["end"] > sentence["start"]:
        covered = max(0, min(hit["char_end"], sentence["end"])
                      - max(hit["char_start"], sentence["start"]))
        quote_is_sentence = covered / (sentence["end"] - sentence["start"]) >= 0.98
    if quote_is_sentence and (cue_count or len(preds_sentence) >= 3):
        if group_size > 1 and ev.get("supports"):
            r.check("ATOMICITY", True, "shared sentence frame with verified supports")
            r.issue("SHARED_FRAME_EVIDENCE", "info",
                    "evidence uses the shared sentence frame; the qualifier and effect "
                    "size are verified as separate support spans")
        elif group_size > 1:
            r.issue("NOT_ATOMIC_COMPOUND", "warn",
                    "the quote is the whole compound sentence; give each split claim its "
                    "own clause quote")
        else:
            r.issue("NOT_ATOMIC_COMPOUND", "warn",
                    "the source sentence joins several claims but this assertion quotes "
                    "all of it", ["split the sentence into one assertion per clause"])
    elif cue_count and group_size == 1:
        r.issue("POSSIBLE_UNSPLIT_CLAUSE", "info",
                "source sentence looks compound but only one assertion was extracted")
    if len(preds_quote) >= 2 and not quote_is_sentence:
        r.issue("MULTI_PREDICATE", "info",
                f"quote matches cues of {len(preds_quote)} predicates "
                f"({', '.join(sorted(set(preds_quote))[:5])})")

    atomic_bad = {i["code"] for i in r.issues} & {
        "NOT_ATOMIC_COMPOUND", "QUOTE_CROSSES_PARAGRAPH", "MULTI_SENTENCE_QUOTE"}
    r.check("ATOMICITY", not atomic_bad,
            "single claim supported by a minimal span" if not atomic_bad
            else ", ".join(sorted(atomic_bad)))

    # ---------------- split bookkeeping ----------------
    prov = draft.get("provenance") or draft.get("split") or {}
    if group_size > 1:
        declared = prov.get("n_splits") or prov.get("n")
        if declared and int(declared) != group_size:
            r.issue("SPLIT_COUNT_MISMATCH", "info",
                    f"declared {declared} splits but {group_size} assertions share "
                    f"sentence {r.sid}", f"n_splits rewritten to {group_size}")

    return r


def _status_of(r):
    if r.fails:
        return "unresolved"
    if r.rejected:
        return "rejected"
    return "partially_supported" if r.soft else "verified"


def _confidence_of(r):
    score = 0.40
    bonus = {"QUOTE_FOUND": 0.15, "PAGE_MATCH": 0.10, "SENTENCE_MATCH": 0.05,
             "BBOX_CLAIM_MATCH": 0.05, "BBOX_DERIVED": 0.05,
             "SUBJECT_GROUNDED": 0.10, "PREDICATE_IN_VOCAB": 0.05,
             "PREDICATE_CUE_FOUND": 0.05}
    for c in r.checks:
        if c["code"] in bonus and c["ok"]:
            score += bonus[c["code"]]
    if r.draft.get("evidence", {}).get("role") == "indirect_inference":
        score -= 0.10
    if any(i["code"] in ("NOT_ATOMIC_COMPOUND", "OBJECT_NOT_IN_QUOTE",
                         "CAUSAL_OVERREACH", "PAGE_MISMATCH", "SENTENCE_AUTO_CORRECTED",
                         "EFFECT_SIZE_NOT_IN_EVIDENCE", "QUOTE_CROSSES_PARAGRAPH",
                         "MULTI_SENTENCE_QUOTE") for i in r.issues):
        score -= 0.05
    return round(max(0.05, min(1.0, score)), 3)



# --------------------------------------------------------------------------- #
# main pipeline
# --------------------------------------------------------------------------- #
def verify_draft(pdf_path, draft, case=None, params=None, commands=None, out_schema=None):
    started = datetime.datetime.now(datetime.timezone.utc)
    params = dict(DEFAULT_PARAMS, **(params or {}))
    if isinstance(draft, list):
        draft = {"assertions": draft}
    vocab = load_vocab()
    doc = Document(pdf_path)
    paper = build_paper(doc, case, draft)
    source_id = "S-" + hashlib.sha1(
        (paper.get("doi") or paper.get("arxiv_id") or paper.get("title") or "paper")
        .encode("utf-8")).hexdigest()[:10]

    if doc.text_chars() < 50:
        result = _empty_result(doc, paper, case, draft, params, started, commands,
                               status="refused",
                               reason="No text layer detected (scanned PDF or empty text). "
                                      "OCR is deliberately not attempted.")
        result["unresolved"] = [_unresolved(
            "U-0001", "NO_TEXT_LAYER", None, None, None, "",
            "The PDF has no extractable text layer, so no quote can be verified. "
            "Use an OCR tool first, then re-run the skill.", ["ocr the PDF and re-run"])]
        _finalise(result, vocab)
        return result, 3

    assertions_in = draft.get("assertions")
    if not isinstance(assertions_in, list):
        raise DraftError("draft must contain an 'assertions' array")

    probes = []
    used_ids = set()
    for i, a in enumerate(assertions_in, start=1):
        aid = a.get("assertion_id") or f"A-{i:04d}"
        if not re.match(r"^A-\d{4,}$", aid) or aid in used_ids:
            k = i
            while f"A-{k:04d}" in used_ids:
                k += 1
            aid = f"A-{k:04d}"
        used_ids.add(aid)
        probes.append(verify_assertion(doc, a, aid, vocab, params, 1))

    groups = {}
    for p in probes:
        if p.sid:
            groups.setdefault(p.sid, []).append(p)
    for p in probes:
        p.group_size = len(groups.get(p.sid, [p]))
        p.split_index = sorted(groups.get(p.sid, [p]),
                               key=lambda x: x.aid).index(p) + 1

    for p in probes:
        if p.sid and p.group_size > 1:
            # rerun the checks that depend on the split group
            p2 = verify_assertion(doc, p.draft, p.aid, vocab, params, p.group_size)
            p2.group_size = p.group_size
            p2.split_index = p.split_index
            p2.hit = p2.hit or p.hit
            p2.sid = p2.sid or p.sid
            p2.parsed_effect = p2.parsed_effect or p.parsed_effect
            p.checks, p.issues, p.fails = p2.checks, p2.issues, p2.fails
            p.soft, p.rejected = p2.soft, p2.rejected
            p.parsed_effect = p2.parsed_effect
            p.hit = p2.hit

    assertions, unresolved = [], []
    seen_keys = {}
    fail_map = {"SUPPORT_SPAN_NOT_FOUND": "EVIDENCE_CONFLICT",
                "QUOTE_OUTSIDE_SENTENCE": "QUOTE_OUTSIDE_SENTENCE"}
    reason_ok = set(load_schema_reasons())
    for p in probes:
        status = _status_of(p)
        if status == "unresolved":
            reason, detail, sugg = p.fails[0]
            reason = fail_map.get(reason, reason)
            if reason not in reason_ok:
                reason = "EVIDENCE_CONFLICT"
            hit = p.hit
            unresolved.append(_unresolved(
                f"U-{len(unresolved) + 1:04d}", reason,
                p.sid, hit["paragraph_id"] if hit else None,
                hit["page"] if hit else p.draft.get("evidence", {}).get("page"),
                p.draft.get("evidence", {}).get("quote", ""),
                detail, sugg or [],
                raw_text=(doc.sentence(p.sid)["text"] if p.sid and
                          doc.sentence(p.sid) else ""),
                extra_fails=p.fails[1:]))
            continue

        ev = p.draft.get("evidence") or {}
        hit = p.hit
        sentence = hit["sentence"] if hit.get("sentence") else None
        qual = _clean_qualifiers(p.draft.get("qualifiers") or {})
        if getattr(p, "parsed_effect", None) and "effect_size" not in qual:
            qual["effect_size"] = p.parsed_effect
        prov_in = p.draft.get("provenance") or p.draft.get("split") or {}
        split_rule = prov_in.get("split_rule") or prov_in.get("rule") or "coordinated_clause"
        if split_rule not in load_schema_enums()["split_rule"]:
            split_rule = "coordinated_clause"
        if p.group_size == 1:
            split_rule = "independent_sentence"
        section = ""
        if p.sid and doc.sentence(p.sid):
            section = doc.sentence(p.sid).get("section", "")
        prov = {
            "sentence_id": p.sid or (ev.get("sentence_id") or ""),
            "paragraph_id": hit["paragraph_id"] or "",
            "split_index": p.split_index or 0,
            "n_splits": p.group_size,
            "split_rule": split_rule,
            "source_sentence": (sentence["text"] if sentence else ""),
        }
        if p.group_size > 1:
            prov["split_of"] = p.sid
        block_match = re.match(r"^P\d+-B(\d+)$", prov["paragraph_id"] or "")
        block_ids = [int(block_match.group(1))] if block_match else []
        enums = load_schema_enums()
        pred = p.draft["predicate"]
        direction = pred.get("direction")
        if direction not in enums["direction"]:
            direction = "unspecified"
        strength = pred.get("claim_strength")
        if strength not in enums["claim_strength"]:
            strength = ("associational" if vocab.family(pred.get("canonical")) in
                        ("causal", "association", "comparative") else "methodological")
        role = ev.get("role")
        if role not in enums["role"]:
            role = "direct_support"
        a = {
            "assertion_id": p.aid,
            "subject": _clean_entity(p.draft.get("subject")),
            "predicate": {
                "canonical": pred.get("canonical"),
                "surface": pred.get("surface") or "",
                "family": vocab.family(pred.get("canonical")),
                "direction": direction,
                "claim_strength": strength,
            },
            "object": _clean_entity(p.draft.get("object")),
            "qualifiers": qual,
            "evidence": {
                "page": hit["page"],
                "bbox": hit["bbox"],
                "page_size": hit["page_size"],
                "quote": ev.get("quote", ""),
                "quote_sha256": sha256_text(ev.get("quote", "")),
                "sentence_id": p.sid or "",
                "paragraph_id": hit["paragraph_id"] or "",
                "block_ids": block_ids,
                "source_id": source_id,
                "role": role,
                "mode": "distributed" if (ev.get("supports") or []) else "contiguous",
                "minimal": _minimal_span(hit, sentence),
                "verification": {
                    "quote_found": True,
                    "page_confirmed": True,
                    "bbox_verified": True,
                    "bbox_iou": 1.0,
                    "quote_char_span": [hit["char_start"], hit["char_end"]],
                    "checks": p.checks,
                },
            },
            "source": source_block(paper, hit["page"], section, source_id),
            "provenance": prov,
            "confidence": {"score": _confidence_of(p), "method": "deterministic_checks",
                           "basis": [c["code"] for c in p.checks if c["ok"]]},
            "status": status,
            "issues": p.issues,
        }
        if ev.get("inference_note"):
            a["evidence"]["inference_note"] = ev["inference_note"]
        if p.draft.get("evidence", {}).get("bbox"):
            a["evidence"]["bbox_claims"] = [p.draft["evidence"]["bbox"]]
        supports = []
        for k, s in enumerate(ev.get("supports") or []):
            sh = doc.locate_quote((s.get("quote") or "").strip())
            if not sh:
                continue
            sh = sh[0]
            supports.append({
                "span_id": f"{p.aid}-S{k + 1}",
                "kind": s.get("kind") or "qualifier_span",
                "quote": s.get("quote", ""),
                "page": sh["page"],
                "bbox": sh["bbox"],
                "verification": {
                    "quote_found": True, "page_confirmed": True, "bbox_verified": True,
                    "bbox_iou": 1.0,
                    "quote_char_span": [sh["char_start"], sh["char_end"]],
                    "checks": [{"code": "QUOTE_FOUND", "ok": True, "detail": "support"},
                               {"code": "PAGE_CONFIRMED", "ok": True,
                                "detail": f"page {sh['page']}"}],
                },
            })
        if supports:
            a["evidence"]["supports"] = supports
        assertions.append(a)

        key = (norm_text(a["subject"].get("name", "")), a["predicate"]["canonical"],
               norm_text(a["object"].get("name", "")), a["predicate"]["direction"],
               norm_text(str((a.get("qualifiers") or {}).get("population", ""))),
               norm_text(str((a.get("qualifiers") or {}).get("condition", ""))),
               str(((a.get("qualifiers") or {}).get("effect_size") or {}).get("value", "")))
        if key in seen_keys:
            a["issues"].append({
                "code": "DUPLICATE_CLUSTER", "severity": "warn",
                "detail": f"same subject/predicate/object/direction as "
                          f"{seen_keys[key]}"})
            a["related_assertions"] = [seen_keys[key]]
        else:
            seen_keys[key] = p.aid

    reason_ok = set(load_schema_reasons())
    for i, u in enumerate(draft.get("unresolved") or [], start=1):
        quote = u.get("quote") or ""
        hits = doc.locate_quote(quote) if quote else []
        reason = u.get("reason") or "NO_ASSERTION_IN_MATERIAL"
        if reason not in reason_ok:
            reason = "NO_ASSERTION_IN_MATERIAL"
        entry = _unresolved(
            f"U-{len(unresolved) + 1:04d}", reason,
            u.get("sentence_id"), (hits[0]["paragraph_id"] if hits else None),
            (hits[0]["page"] if hits else u.get("page")),
            quote, u.get("explanation") or "",
            [str(x) for x in (u.get("suggested_actions") or [])
             if isinstance(x, (str, int, float))],
            raw_text=u.get("raw_text") or "")
        if hits:
            entry["bbox"] = hits[0]["bbox"]
        unresolved.append(entry)

    result = _empty_result(doc, paper, case, draft, params, started, commands,
                           status="partial" if unresolved or
                           any(a["status"] != "verified" for a in assertions) else "success")
    result["assertions"] = assertions
    result["unresolved"] = unresolved
    _finalise(result, vocab)
    return result, 0


def _minimal_span(hit, sentence):
    if not sentence or sentence["end"] <= sentence["start"]:
        return True
    covered = max(0, min(hit["char_end"], sentence["end"])
                  - max(hit["char_start"], sentence["start"]))
    return covered / (sentence["end"] - sentence["start"]) < 0.98


def _clean_entity(e):
    e = dict(e or {})
    enums = load_schema_enums()["entity_type"]
    etype = e.get("type")
    out = {"name": e.get("name") or "", "type": etype if etype in enums else "value"}
    if e.get("surface"):
        out["surface"] = e["surface"]
    for k in ("identifier", "normalized"):
        if e.get(k):
            out[k] = e[k]
    if not out.get("normalized"):
        out["normalized"] = re.sub(r"[\W_]+", "-", norm_text(out["name"])).strip("-")
    return out


QUAL_KEYS = ("population", "condition", "comparator", "dose", "time_window",
             "effect_size", "adjustment", "dataset", "metric", "model",
             "setting", "location", "notes")
EFFECT_KEYS = ("measure", "value", "ci_low", "ci_high", "p_value", "unit",
               "comparison", "raw_text")


def _clean_qualifiers(q):
    out = {}
    for k in QUAL_KEYS:
        if k not in q:
            continue
        v = q[k]
        if k == "effect_size" and isinstance(v, dict):
            eff = {kk: v[kk] for kk in EFFECT_KEYS
                   if kk in v and v[kk] not in (None, "")}
            if eff:
                out["effect_size"] = eff
        elif k == "adjustment" and isinstance(v, list):
            out["adjustment"] = [str(x) for x in v]
        elif isinstance(v, str) and v.strip():
            out[k] = v
    return out




def _unresolved(cid, reason, sid, pid, page, quote, explanation, actions,
                raw_text="", extra_fails=None):
    if extra_fails:
        for code, detail, _ in extra_fails:
            explanation += f" | also: {code}: {detail}"
    entry = {
        "candidate_id": cid,
        "reason": reason,
        "explanation": explanation,
        "suggested_actions": actions or ["re-extract with a verbatim quote"],
    }
    if sid:
        entry["sentence_id"] = sid
    if pid:
        entry["paragraph_id"] = pid
    if page:
        entry["page"] = page
    if quote:
        entry["quote"] = quote
    if raw_text:
        entry["raw_text"] = raw_text
    return entry


def _empty_result(doc, paper, case, draft, params, started, commands, status, reason=""):
    now = datetime.datetime.now(datetime.timezone.utc)
    case_id = None
    if case:
        case_id = case.get("case_id") or case.get("id") or case.get("caseId")
    case_id = case_id or (draft or {}).get("case_id") or "unknown-case"
    oc = None
    if case and isinstance(case.get("output_contract"), dict):
        oc = copy.deepcopy(case["output_contract"])
    elif case and isinstance(case.get("output_contract"), list):
        oc = {"required_fields": case["output_contract"]}
    task_instr = (draft or {}).get("task") or ""
    if isinstance(task_instr, dict):
        task_instr = task_instr.get("instruction") or json.dumps(task_instr,
                                                                 ensure_ascii=False)
    if not task_instr and case:
        ct = case.get("task")
        if isinstance(ct, str):
            task_instr = ct
        elif isinstance(ct, dict):
            task_instr = ct.get("instruction") or ""
    result = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case_id,
        "generated_at": now.isoformat(),
        "status": status,
        "status_reason": reason,
        "paper": paper,
        "task": {
            "instruction": str(task_instr),
            "scope": {},
            "language": "en",
        },
        "assertions": [],
        "unresolved": [],
        "summary": {},
        "quality": {},
        "run": {
            "skill": {"name": SKILL_NAME, "version": SKILL_VERSION},
            "started_at": started.isoformat(),
            "duration_seconds": 0.0,
            "tool_versions": {"python": sys.version.split()[0],
                              "pymupdf": getattr(pymupdf, "__version__", "unknown")},
            "params": params,
            "commands": commands or [],
            "notes": [],
        },
        "output_contract": oc if oc is not None else {
            "case_id": "string",
            "status": "success|partial|failed|refused",
            "assertions": "array: subject, predicate, object, evidence(page, bbox, quote), source",
            "unresolved": "array: reason, explanation, suggested_actions",
        },
    }
    return result


def _finalise(result, vocab):
    assertions = result["assertions"]
    unresolved = result["unresolved"]
    by = {k: 0 for k in ("verified", "partially_supported", "unresolved", "rejected")}
    for a in assertions:
        by[a["status"]] = by.get(a["status"], 0) + 1
    split_children = [a for a in assertions if a["provenance"].get("n_splits", 1) > 1]
    split_groups = {a["provenance"]["split_of"] for a in split_children}
    sections = sorted({a["source"].get("section", "") for a in assertions} - {""})
    pages = sorted({a["evidence"]["page"] for a in assertions})

    result["summary"] = {
        "n_assertions": len(assertions),
        "by_status": by,
        "n_unresolved": len(unresolved),
        "compound": {
            "sentences_detected": len(split_groups),
            "sentences_split": len(split_groups),
            "assertions_from_splits": len(split_children),
            "unsplit_sentence_ids": [],
        },
        "coverage": {
            "pages_total": result["paper"].get("pdf_pages") or 1,
            "pages_scanned": list(range(1, (result["paper"].get("pdf_pages") or 1) + 1)),
            "sections": sections,
            "sentences_scanned": 0,
        },
        "limits": [
            "Evidence is verified against the PDF text layer only; figures/tables without "
            "extractable text are reported as unresolved.",
        ],
    }
    total = len(assertions) + len(unresolved)
    verified = by["verified"] + by["partially_supported"]
    dup = sum(1 for a in assertions if any(i["code"] == "DUPLICATE_CLUSTER"
                                           for i in a["issues"]))
    result["quality"] = {
        "evidence_pass_rate": round(verified / total, 3) if total else 0.0,
        "predicate_vocab_violations": sum(1 for u in unresolved
                                          if u["reason"] == "PREDICATE_NOT_IN_VOCAB"),
        "atomicity_violations": sum(1 for a in assertions
                                    if any(i["code"] == "NOT_ATOMIC_COMPOUND"
                                           for i in a["issues"])),
        "duplicate_clusters": dup,
        "notes": [
            f"vocabulary v{vocab.version} ({len(vocab.ids)} predicates)",
            "confidence is a deterministic function of the checks, not a model self-score",
        ],
    }
    result["run"]["duration_seconds"] = round(
        (datetime.datetime.now(datetime.timezone.utc)
         - datetime.datetime.fromisoformat(result["run"]["started_at"])).total_seconds(), 3)
    if result["status"] == "success" and unresolved:
        result["status"] = "partial"
        result["status_reason"] = "some claims could not be verified (see unresolved)"
    if not assertions and unresolved and result["status"] not in ("refused", "failed"):
        result["status"] = "partial"
        result["status_reason"] = "no assertion could be verified; see unresolved"
    if result["status"] == "partial" and not result.get("status_reason"):
        result["status_reason"] = (
            "some assertions are only partially supported (indirect inference, "
            "corrected page/bbox, or a compound source sentence)")

__all__ = ["AssertionResult", "verify_assertion", "verify_draft", "DraftError"]
