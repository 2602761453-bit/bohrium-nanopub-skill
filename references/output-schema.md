# Output schema and field dictionary

`result.json` conforms to `nanopub-result.schema.json` (`nanopub-result/1.0`,
JSON Schema draft 2020-12). It is self-contained: nothing external is needed to
audit a claim.

## Top level

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | const `nanopub-result/1.0` | contract version |
| `case_id` | string | platform case id (top-level, always present) |
| `generated_at` | date-time | UTC timestamp |
| `status` | `success / partial / failed / refused` | document-level outcome |
| `status_reason` | string | why the status is what it is |
| `paper` | object | title, authors[], year, venue, doi, arxiv_id, url, pdf_path, pdf_sha256, pdf_pages, language, license |
| `task` | object | instruction, scope, language |
| `assertions[]` | array | verified / partially supported / rejected assertions |
| `unresolved[]` | array | claims kept out of `assertions` because they could not be grounded |
| `summary` | object | counts, `by_status`, compound-sentence stats, coverage, limits |
| `quality` | object | `evidence_pass_rate`, `predicate_vocab_violations`, `atomicity_violations`, `duplicate_clusters`, notes |
| `run` | object | skill name/version, started_at, duration, tool versions, params, commands, notes |
| `output_contract` | object | **verbatim copy** of the case's `output_contract` (list contracts become `{"required_fields": [...]}`) |

## Assertion

| Field | Meaning |
|---|---|
| `assertion_id` | stable `A-0001` id |
| `subject` | `{name, surface, type, identifier?, normalized?}` |
| `predicate` | `{canonical, surface, family, direction, claim_strength}` |
| `object` | same shape as subject |
| `qualifiers` | population, condition, comparator, dose, time_window, adjustment[], effect_size, dataset, metric, model, setting, location, notes |
| `evidence.page` | 1-based page verified from the quote |
| `evidence.bbox` | `[x0,y0,x1,y1]` PDF points, origin top-left, **recomputed from matched characters** |
| `evidence.bbox_claims` | model-claimed boxes, kept for audit (may be absent) |
| `evidence.page_size` | page width/height in points |
| `evidence.quote` | verbatim quote; `quote_sha256` is stored next to it |
| `evidence.role` | `direct_support` / `indirect_inference` |
| `evidence.mode` | `contiguous` / `distributed` (shared frame + support spans) |
| `evidence.supports[]` | `{span_id, kind, quote, page, bbox, verification}` — each independently located |
| `evidence.minimal` | true when the quote covers <98% of its sentence |
| `evidence.verification` | booleans + `bbox_iou` + `quote_char_span` + `checks[]` (each check has `code`, `ok`, optional `detail`, `auto_fix`) |
| `source` | `{source_id, paper_title, authors[], year, venue, doi, arxiv_id, url, pdf_sha256, section, page}` |
| `provenance` | `{sentence_id, paragraph_id, split_of, split_index, n_splits, split_rule, source_sentence}` |
| `confidence` | `{score, method: "deterministic_checks", basis[]}` |
| `status` | `verified / partially_supported / rejected` |
| `issues` | `[{code, severity: info/warn/error, detail, auto_fix?}]` |
| `related_assertions[]` | duplicate-cluster siblings |

## Unresolved entry

| Field | Meaning |
|---|---|
| `candidate_id` | `U-0001` |
| `reason` | one of 28 reason codes (see `evidence-rules.md`) |
| `explanation` | concrete description of what failed |
| `suggested_actions[]` | what would make the claim assertable |
| `sentence_id`, `paragraph_id`, `page`, `quote`, `bbox` | present when the source text could be located |
| `raw_text` | the source sentence, for audit |

## Status semantics

| Status | Meaning |
|---|---|
| `verified` | quote exists, bbox recomputed, predicate/entities grounded, polarity consistent, atomic span |
| `partially_supported` | grounded but indirect inference, corrected page/sentence, or a compound-source caveat |
| `rejected` | the evidence contradicts the assertion's polarity (e.g. "did not reduce" vs `decreases`) |
| `unresolved` (document-level list) | could not be grounded; not asserted |
| document `partial` | at least one assertion is not `verified`, or `unresolved` is non-empty |
| document `refused` | no text layer / OCR would be required |
| document `failed` | no usable output (invalid draft, unreadable PDF) |

## Confidence

Deterministic sum: base 0.40 + quote 0.15 + page 0.10 + sentence 0.05 +
bbox 0.05 + subject 0.10 + predicate id 0.05 + cue 0.05; −0.10 for indirect
inference; −0.05 for corrected fields / non-minimal evidence. No model
self-scoring is used.

## Example (abridged real output)

```json
{
  "schema_version": "nanopub-result/1.0",
  "case_id": "selftest-resnet-2016",
  "status": "success",
  "paper": {"title": "Deep Residual Learning for Image Recognition", "...": "..."},
  "assertions": [{
    "assertion_id": "A-0001",
    "subject": {"name": "residual networks", "surface": "residual networks", "type": "model"},
    "predicate": {"canonical": "improves", "surface": "are easier to optimize",
                  "family": "causal", "direction": "positive",
                  "claim_strength": "associational"},
    "object": {"name": "optimization ease", "surface": "easier to optimize",
               "type": "metric"},
    "evidence": {
      "page": 1,
      "bbox": [50.11, 317.78, 286.37, 339.69],
      "quote": "these residual networks are easier to optimize",
      "quote_sha256": "…",
      "sentence_id": "P01-B003-S04",
      "role": "direct_support",
      "mode": "contiguous",
      "minimal": true,
      "verification": {"quote_found": true, "page_confirmed": true,
                       "bbox_verified": true, "bbox_iou": 1.0, "checks": ["…"]}
    },
    "source": {"source_id": "S-…", "paper_title": "Deep Residual Learning for Image Recognition",
               "authors": ["Kaiming He", "Xiangyu Zhang", "Shaoqing Ren", "Jian Sun"],
               "year": 2016, "pdf_sha256": "…", "page": 1, "section": "Abstract"},
    "provenance": {"sentence_id": "P01-B003-S04", "paragraph_id": "P01-B003",
                   "split_of": "P01-B003-S04", "split_index": 1, "n_splits": 2,
                   "split_rule": "coordinated_clause"},
    "confidence": {"score": 0.95, "method": "deterministic_checks", "basis": ["QUOTE_FOUND", "…"]},
    "status": "verified",
    "issues": []
  }],
  "unresolved": [],
  "summary": {"n_assertions": 4, "by_status": {"verified": 4, "...": 0},
              "n_unresolved": 0, "compound": {"sentences_split": 1}},
  "quality": {"evidence_pass_rate": 1.0, "predicate_vocab_violations": 0,
              "atomicity_violations": 0, "duplicate_clusters": 0},
  "run": {"skill": {"name": "nanopub-assertion-extractor", "version": "1.0.0"}},
  "output_contract": {"case_id": "string", "status": "success|partial|failed|refused"}
}
```

Validate any output with:

```bash
python scripts/validate_schema.py references/nanopub-result.schema.json /app/output/result.json
```
