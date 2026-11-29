# bohrium-nanopub-skill

Nanopublication assertion extractor — a DeepSeek Harness skill for the Bohrium
"阅读14｜Nanopublication" challenge.

It turns the conclusion paragraphs of a scientific PDF into **atomic,
independently checkable assertions**, and binds every assertion to a quote, page
and bbox that are **re-verified against the PDF character layer**. The model only
proposes; a deterministic verifier decides. Ungrounded claims become
`unresolved` instead of being guessed.

## What it does

- `extract_paragraphs.py` builds a page → paragraph → sentence index with ids,
  text and bboxes, plus a compact digest to keep model context small.
- The DSH agent drafts assertions (subject / controlled predicate / object /
  qualifiers / quote) following `references/draft-format.md`.
- `verify_assertions.py` re-locates every quote character-by-character
  (ligatures, hyphenation, smart quotes and line-wrapped ranges normalised),
  recomputes the bbox, checks the predicate id and cue wording, entity grounding,
  negation polarity, effect sizes, sentence/paragraph membership and
  compound-sentence atomicity, then writes a self-contained `result.json`.
- Anything that cannot be grounded is downgraded with a reason code
  (`QUOTE_NOT_FOUND`, `PREDICATE_NOT_IN_VOCAB`, `MISSING_PREMISE`,
  `OBJECT_NOT_GROUNDED`, `NOT_ATOMIC_COMPOUND`, …).
- Optional `render_preview.py` draws the verified bboxes on page crops.

## Contract highlights

- 50 controlled predicates in 7 families; direction and causal claim strength are
  separate fields.
- Indirect inference requires a verifiable `premise_span` and is always
  `partially_supported`.
- Scanned PDFs are refused (`NO_TEXT_LAYER`) rather than OCR-guessed.
- Confidence is a deterministic function of the verification checks.
- Output validates against `references/nanopub-result.schema.json`.

## Quick start

```bash
python scripts/extract_paragraphs.py --case /input/case.json --digest
python scripts/extract_paragraphs.py --case /input/case.json --show P01-B010
python scripts/verify_assertions.py --case /input/case.json \
  --draft /app/work/assertions.draft.json --out /app/output/result.json
```

Local self-check (39 checks, needs the two open-access PDFs listed in
`examples/README.md`):

```bash
python scripts/selfcheck.py --papers ../../papers --out ../../selfcheck-out
```

## Status

Self-check: **39/39** checks pass on two independently selected papers
(PLOS ONE 2017 HUSK, arXiv:1512.03385 ResNet), including deliberately corrupted
quotes/pages/bboxes/predicates, a non-atomic compound assertion, a missing
premise, and a scanned PDF.

The platform's three fixed cases are supplied by the evaluator; they are not
included in this repository and no case answers are pre-generated.

## Layout

```
SKILL.md                     skill contract, workflow, exception handling
scripts/                     extraction, verification, previews, self-check
references/                  field dictionary, evidence rules, vocabulary,
                             schema, 20 verified assertion samples
examples/                    two fixture cases and drafts (development only)
使用与方法说明.md             Chinese usage guide
GITHUB_URL.txt               repository link
```

## Reference papers

- Kopperstad et al., *Physical activity is independently associated with reduced
  mortality: 15-years follow-up of the Hordaland Health Study (HUSK)*, PLOS ONE
  2017, DOI 10.1371/journal.pone.0172932.
- He et al., *Deep Residual Learning for Image Recognition*, CVPR 2016,
  arXiv:1512.03385.

The PDFs are not redistributed here; download URLs are in `examples/README.md`.
