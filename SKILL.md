---
name: nanopub-assertion-extractor
description: Extract atomic, independently checkable assertions from scientific PDFs and bind each one to a quote and bbox that are re-verified against the PDF text layer. Use when a task asks for nanopublication-style claim extraction, splitting paper conclusions into machine-readable assertions, attaching page/evidence provenance, checking that quotes really exist in the source PDF, or exporting structured claim/evidence JSON. Also use for 阅读14/Nanopublication tasks. Do not use for OCR-only scans, free translation, or summaries that need no evidence spans.
---

# Nanopublication Assertion Extractor

Turn conclusion paragraphs of a scientific PDF into **one assertion per checkable
claim**, each with a controlled predicate, a verbatim quote, a page number, and a
bbox recomputed from the PDF characters. The model proposes; this skill's
verifier decides. Anything that cannot be grounded becomes `unresolved` instead
of being guessed.

## When to use

- The task asks to split a paper's conclusions into atomic assertions /
  nanopublications / knowledge units.
- The task requires evidence binding: page + exact quote + bbox, so a reader can
  return to the source and check every claim.
- The task compares a baseline agent with a skill-loaded agent on claim quality,
  evidence alignment, or structured export.
- The input is a real PDF (text layer) plus a task description, and the output
  must be machine-readable JSON.

Do **not** use it to write a summary, to translate a paper, to answer a question
without evidence, or to process a scanned PDF (the skill refuses rather than
guesses; see Exception handling).

## Runtime contract (platform)

| Item | Value |
|---|---|
| Input | `/input/case.json` (case id, `output_contract`, material paths) and `/input/task.md` |
| Material | a real PDF; parse the actual file, never assume its content |
| Work dir | `/app/work` (drafts, paragraph index, logs) |
| Output | `/app/output/result.json` — must contain the original `output_contract` fields + top-level `case_id` |
| Skill root | `/skills/weekly-skill` (all commands below use it; scripts also work from any path) |
| Budget | 64 model requests, 900 s, 16384 tokens per response (reasoning included) |

The result file is **self-contained**: assertions, unresolved items, sources,
summary, quality and run metadata all live in `result.json`. Auxiliary files are
convenience only; never require the evaluator to read them.

## Workflow

### Step 0 — resolve the case and the PDF

```bash
python /skills/weekly-skill/scripts/extract_paragraphs.py --case /input/case.json --out /app/work/paragraphs.json
```

The script finds the PDF from `case.json` (`pdf`, `pdf_path`, `files[]`, …) or
under `/input`. If it reports `refused` / exit code 3, stop: the PDF has no text
layer (see Exception handling). If it reports `failed`, report the reason
honestly in `result.json` (status `failed`).

### Step 1 — choose paragraphs cheaply (digest, not full text)

```bash
python /skills/weekly-skill/scripts/extract_paragraphs.py --case /input/case.json --digest
```

This prints a compact JSON list: paragraph id, page, section, size and a 140-char
preview. Pick the paragraphs that carry claims (Abstract / Results / Discussion /
Conclusion), normally 8–25 paragraphs. Then read only those verbatim:

```bash
python /skills/weekly-skill/scripts/extract_paragraphs.py --case /input/case.json --show P01-B010 P14-B000
```

The `--show` output contains `sentence_id` values and the exact printed text.
**Quotes must be copied character-for-character from this output** (no ellipses,
no paraphrasing, no markdown, no case "fixes").

### Step 2 — draft assertions

Write `/app/work/assertions.draft.json` following
`references/draft-format.md`. Rules that the verifier enforces:

1. **Atomicity** — one subject, one predicate, one object per assertion. Split
   coordinated clauses (`..., and ...`, `..., but ...`, parallel `that...that...`)
   into sibling assertions with `split: {index, n, rule}`.
2. **Controlled predicate** — `predicate.canonical` must be an id from
   `references/controlled-vocabulary.json` (50 predicates). Put the printed
   wording in `predicate.surface`. Never invent an id.
3. **Direction and strength are separate fields** — `direction` ∈
   {positive, negative, none, unspecified}; `claim_strength` ∈
   {causal, associational, descriptive, methodological, normative}.
   Observational "was associated with" is `associational`, not `causal`.
4. **Qualifiers** — population, condition ("crude models", "fully adjusted"),
   comparator, adjustment list, effect size (`measure`, `value`, `ci_low`,
   `ci_high`, `raw_text`) exactly as printed.
5. **Evidence** — `quote` (verbatim, 20–600 chars, contiguous), optional
   `page`/`bbox` (if you claim them they are checked, but the verified bbox always
   comes from the PDF), `role` = `direct_support` or `indirect_inference`.
6. **Indirect inference** — allowed only with a `premise_span` whose quote is
   also in the PDF. No premise → do not assert; put it in `unresolved`.
7. **Unresolved** — when a claim is elliptical ("beneficial"), conditional in an
   ambiguous way, or only in a table/figure, write an `unresolved` entry with a
   reason code and a concrete explanation instead of inventing content.

Batch 8–15 assertions per model response; 2–4 drafting calls are enough for a
typical paper. Prefer fewer, fully grounded assertions over many shaky ones.

### Step 3 — verify (this is the anti-hallucination gate)

```bash
python /skills/weekly-skill/scripts/verify_assertions.py \
  --case /input/case.json \
  --draft /app/work/assertions.draft.json \
  --out /app/output/result.json
```

Exit codes: `0` ok (success/partial), `2` invalid draft or schema failure,
`3` refused (no text layer), `4` PDF unreadable, `6` `--strict` and something is
unresolved/rejected. Read the printed summary; the verifier has already:

- located every quote character-by-character (ligatures, hyphenation, smart
  quotes, line-wrapped number ranges normalised);
- recomputed every bbox and compared it with any claimed bbox (claimed boxes are
  kept as `evidence.bbox_claims` for audit);
- checked the predicate id, cue wording, entity types, negation polarity, effect
  size presence, sentence/paragraph membership, and compound-sentence atomicity;
- moved ungroundable claims to `unresolved` with a reason code.

### Step 4 — repair at most one round

If `unresolved` contains quote typos or sentence-boundary issues, fix those
quotes/sentences and re-run Step 3 (keep within budget). Do not "repair" by
loosening the assertion; do not delete an honest `unresolved` entry just to make
the output look complete.

### Step 5 — optional evidence previews

```bash
python /skills/weekly-skill/scripts/render_preview.py \
  --pdf "$(python -c 'import json;print(json.load(open("/app/work/paragraphs.json"))["paper"]["pdf_path"])')" \
  --result /app/output/result.json --out /app/output/previews
```

Previews draw the verified bboxes on page crops; they help a human reviewer but
are not required by the contract.

### Step 6 — final checks

- `/app/output/result.json` exists, `case_id` matches the case, and every
  assertion has `subject`, `predicate.canonical`, `object`, `evidence.quote`,
  `evidence.page`, `evidence.bbox`, `source` metadata and a `status`.
- `status` is `success`, `partial`, `failed`, or `refused`, and matches reality
  (`partial` when anything is unresolved or partially supported).
- No fabricated numbers, page numbers, quotes, or metadata. Unreadable items are
  reported, not filled in.

## Output contract (short form)

See `references/output-schema.md` for the full field dictionary and
`references/nanopub-result.schema.json` for the JSON Schema.

| Block | Key fields |
|---|---|
| `case_id` | platform case id |
| `paper` | title, authors[], year, venue, doi/arxiv, pdf_sha256, pdf_pages |
| `assertions[]` | assertion_id, subject{name,surface,type}, predicate{canonical,direction,claim_strength}, object{…}, qualifiers, evidence{page,bbox,quote,role,mode,supports,verification}, source, provenance{split_of,n_splits}, confidence, status, issues |
| `unresolved[]` | reason code, explanation, suggested_actions, page/bbox/quote when locatable |
| `summary` | counts, by_status, compound-sentence stats, coverage |
| `quality` | evidence_pass_rate, predicate_vocab_violations, atomicity_violations |
| `run` | skill version, timings, params, commands |
| `output_contract` | verbatim copy of the case's contract |

Statuses: `verified` (all hard checks pass), `partially_supported` (indirect
inference or a corrected field or a compound-source caveat), `rejected`
(polarity contradicts the predicate), `unresolved` (quote/grounding failed; kept
out of `assertions`, listed in `unresolved`). Document-level status:
`success` / `partial` / `failed` / `refused`.

## Exception handling

| Situation | Behaviour |
|---|---|
| Scanned PDF / no text layer | `status=refused`, exit 3, unresolved reason `NO_TEXT_LAYER`; no OCR guessing |
| Encrypted / corrupted PDF | exit 4, reason reported; no invented content |
| Quote not found | assertion → `unresolved` with `QUOTE_NOT_FOUND`, quote kept for audit |
| Claimed page wrong | auto-corrected, `PAGE_MISMATCH` warn, assertion `partially_supported` |
| Claimed bbox wrong | recomputed from characters, `BBOX_RECOMPUTED` info; status unchanged |
| Predicate not in vocabulary | `unresolved` with `PREDICATE_NOT_IN_VOCAB` + closest ids |
| Indirect claim without premise | `unresolved` with `MISSING_PREMISE` |
| Elliptical object ("beneficial") | `unresolved` with `OBJECT_NOT_GROUNDED` |
| Evidence only in a table/figure | `unresolved` (`EVIDENCE_IN_TABLE_ONLY`); no OCR |
| Claim spans two sentences/paragraphs | downgraded with `MULTI_SENTENCE_QUOTE` / `QUOTE_CROSSES_PARAGRAPH` |
| Compound sentence kept as one assertion | `NOT_ATOMIC_COMPOUND`, `partially_supported` |
| Predicate polarity contradicts negation | `rejected`, `NEGATION_MISMATCH` |

## Files

```
SKILL.md
scripts/nanopub_core.py         # PDF character index, paragraphs/sentences, vocabulary, metadata
scripts/nanopub_verify.py       # evidence verification, status/confidence, result assembly
scripts/nanopub_lib.py          # facade re-exporting the two modules
scripts/extract_paragraphs.py   # paragraph/sentence digest and --show
scripts/verify_assertions.py    # draft -> verified result.json
scripts/render_preview.py       # optional bbox previews
scripts/validate_schema.py      # dependency-free JSON Schema subset validator
scripts/selfcheck.py            # 39 end-to-end + tamper checks
references/draft-format.md      # what the model writes
references/output-schema.md     # field dictionary + example
references/evidence-rules.md    # normalisation, checks, thresholds, reason codes
references/predicate-mapping.md # 50 predicates + candidate ontology mapping
references/controlled-vocabulary.json
references/nanopub-result.schema.json
references/20-assertion-samples.json
examples/                       # two self-selected papers: case files + drafts
使用与方法说明.md                # Chinese usage guide
```

## Limits

- Text-layer PDFs only; figures/tables without extractable text are unresolved.
- English is the tested language; other Latin-script languages may work but are
  untested.
- The verified bbox is a rectangle union of matched characters; multi-line
  quotes produce a box spanning the lines (use the support spans for precision).
- The skill is a verifier, not an oracle: a `verified` assertion means "the quote
  exists and supports the stated relation", not "the paper's science is true".
