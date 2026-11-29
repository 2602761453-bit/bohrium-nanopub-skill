# Draft format (what the model writes)

The draft is the model's **proposal**. It is intentionally simpler than
`result.json`; the verifier fills pages, bboxes, sentence ids, split
bookkeeping, confidence and statuses.

Write it to `/app/work/assertions.draft.json`:

```json
{
  "case_id": "the-case-id-from-case.json",
  "task": "one line from task.md",
  "assertions": [
    {
      "assertion_id": "A-0001",
      "subject": {"name": "physical activity", "surface": "PA", "type": "exposure"},
      "predicate": {
        "canonical": "associated_with",
        "surface": "was associated with",
        "direction": "negative",
        "claim_strength": "associational"
      },
      "object": {"name": "all-cause mortality", "surface": "all-cause mortality",
                 "type": "outcome"},
      "qualifiers": {
        "population": "older age group (70-74 y)",
        "condition": "crude models",
        "effect_size": {"measure": "HR", "value": 0.75, "ci_low": 0.67,
                        "ci_high": 0.84, "raw_text": "HR 0.75 (95% CI 0.67-0.84)"}
      },
      "evidence": {
        "quote": "PA was associated with lower all-cause mortality in both older (HR 0.75 (95% CI 0.67-0.84)) and younger individuals (HR 0.82 (95% CI 0.72-0.92))",
        "role": "direct_support",
        "supports": [
          {"kind": "qualifier_span", "quote": "older (HR 0.75 (95% CI 0.67-0.84))"}
        ]
      },
      "split": {"index": 1, "n": 2, "rule": "parallel_list"}
    }
  ],
  "unresolved": [
    {
      "reason": "OBJECT_NOT_GROUNDED",
      "quote": "a moderate increase in physical activity can be beneficial",
      "explanation": "the clause names no outcome; completing it would be a guess",
      "suggested_actions": ["add the quantified outcome as a premise_span"]
    }
  ]
}
```

## Field rules

| Field | Required | Rule |
|---|---|---|
| `assertion_id` | no | `A-0001`…; duplicates are renumbered, never rejected |
| `subject.name` / `object.name` | yes | normalised entity name; `type` from the vocabulary's allowed entity types |
| `subject.surface` / `object.surface` | strongly recommended | the **printed** wording; grounding checks look for this string |
| `predicate.canonical` | yes | one of the 50 ids in `controlled-vocabulary.json`; alias surfaces are auto-mapped only when unambiguous |
| `predicate.direction` | yes | `positive / negative / none / unspecified` (not encoded in the id) |
| `predicate.claim_strength` | yes | `causal / associational / descriptive / methodological / normative` |
| `qualifiers` | when printed | `population`, `condition`, `comparator`, `adjustment[]`, `effect_size{measure,value,ci_low,ci_high,unit,raw_text}` |
| `evidence.quote` | yes | verbatim contiguous text, 20–600 chars; no ellipsis, no paraphrase, no markdown |
| `evidence.page` / `evidence.bbox` | optional | if given they are checked; wrong values are auto-corrected and flagged, never trusted |
| `evidence.role` | yes | `direct_support` or `indirect_inference` |
| `evidence.supports[]` | for indirect / distributed evidence | `kind`: `qualifier_span`, `effect_size`, `condition_span`, `subject_span`, `object_span`, `predicate_frame`, `premise_span`; every support quote is located independently |
| `evidence.inference_note` | for indirect | one sentence naming the explicit premise |
| `split` | for compound sentences | `index`, `n`, `rule` ∈ `coordinated_clause / contrast_clause / parallel_list / conditional_clause / independent_sentence` |
| `unresolved[].reason` | yes | one of the 28 reason codes in `evidence-rules.md` |

## Copying quotes

1. Read the paragraph with `extract_paragraphs.py --show` and copy the substring
   **exactly**.
2. A quote may start/end mid-sentence; it must be contiguous and must contain
   the relation wording plus both entities (or provide support spans).
3. Do not use `...`, `[sic]`, bracketed edits, or capitalisation fixes. The
   normaliser handles ligatures, hyphenation, smart quotes and line-wrapped
   ranges, but it cannot reconstruct rewritten text.
4. One quote can serve several split assertions only when the shared sentence
   frame is needed; then add the distinguishing `qualifier_span` / `effect_size`
   supports.

## Splitting a compound sentence

| Source pattern | Draft result |
|---|---|
| `A is associated with X, and B is associated with Y` | two assertions, `split_rule=coordinated_clause` |
| `...that P, that Q, and that R` | three assertions, `split_rule=parallel_list` |
| `X did not change, but Y increased` | two assertions, `split_rule=contrast_clause` |
| `In model M, ...` | keep as one assertion; the model goes into `qualifiers.condition` |
| `if/unless` with ambiguous nested scope | `unresolved / CONDITIONAL_AMBIGUOUS` |

## Self-check before writing the draft

- Does every quote appear verbatim in the paragraph you read?
- Does every assertion have exactly one predicate id?
- Did you keep the printed word "associated" as associational, not causal?
- Did you attach the printed effect size (HR/CI/%) when the sentence states one?
- For each `unresolved`, did you write the concrete reason instead of guessing?
