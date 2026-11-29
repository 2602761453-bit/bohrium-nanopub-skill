# Evidence rules and controlled predicate mapping

This reference documents exactly how quotes become evidence, which checks run,
and which predicates are allowed. The scripts implement these rules; nothing
here is optional.

## 1. Text normalisation (keeps a character-level map)

| Step | Operation | Why |
|---|---|---|
| 1 | Unicode NFKC per character | ligatures (`ﬁ` → `fi`), full-width forms |
| 2 | dash/quotes folding (`–`, `—`, `−` → `-`; curly quotes → ASCII) | printed variants |
| 3 | soft hyphen U+00AD dropped | invisible break character |
| 4 | line-end word hyphen joined (`net-\nworks` → `networks`) | typesetter hyphenation |
| 5 | numeric-range line break joined (`0.67-\n0.84` → `0.67-0.84`) | CI ranges |
| 6 | whitespace collapsed to one space, lower-cased, stripped | stable matching |

Every normalised character keeps a pointer to its original PDF character box, so
the bbox is rebuilt from the **matched characters**, never from the model's guess.

## 2. Verification pipeline

1. Locate the normalised quote in the page text (all pages).
2. Choose the hit: claimed `sentence_id` first, then claimed `page`, then the
   first occurrence (multiple hits are reported as `AMBIGUOUS_QUOTE` info).
3. Recompute the bbox as the union of matched character boxes; compare with any
   claimed bbox (IoU ≥ 0.85 or containment within 2 pt counts as agreeing).
4. Resolve sentence/paragraph ids and check the quote stays inside one sentence
   (multi-sentence / cross-paragraph quotes are downgraded).
5. Predicate: id in vocabulary; surface alias mapping only when unambiguous;
   cue regex must hit **inside the quote**; entity types checked.
6. Grounding: subject and object surfaces must appear in the quote or its
   sentence; indirect inference additionally requires a verified `premise_span`
   containing the object.
7. Negation polarity; effect-size presence; atomicity; split bookkeeping;
   duplicate clusters.
8. Status, confidence and `unresolved` entries are derived from those checks.

## 3. Thresholds

| Parameter | Default | Rationale |
|---|---|---|
| `min_quote_chars` | 20 | below this, evidence is a fragment |
| `max_quote_chars` | 600 | above this, the claim is not minimal |
| `bbox_iou_ok` | 0.85 | claimed boxes may come from another parser; mismatch is auto-corrected, not fatal |
| `bbox_tolerance_pt` | 2.0 | containment slack |
| quote-sentence coverage | ≥0.98 | marks a quote as the full sentence (shared-frame rule) |
| compound cue | coordinator + ≥3 relation predicates | avoids flagging ordinary lists |

## 4. Checks emitted in `evidence.verification.checks`

| Code | Fails when |
|---|---|
| `QUOTE_FOUND` | quote not in the PDF text layer |
| `PAGE_MATCH` | claimed page differs from verified page (auto-corrected) |
| `SENTENCE_MATCH` | claimed sentence id differs (auto-corrected) |
| `BBOX_CLAIM_MATCH` | claimed bbox disagrees with the character union (auto-corrected, non-fatal) |
| `BBOX_DERIVED` | no bbox claimed; derived from characters |
| `QUOTE_IN_SINGLE_SENTENCE` | quote spans sentences/paragraphs |
| `SENTENCE_RESOLVED` | quote falls outside sentence records |
| `PREDICATE_IN_VOCAB` | id not in the controlled vocabulary |
| `PREDICATE_CUE_FOUND` | relation wording absent from the quote |
| `SUBJECT_TYPE_MATCH` / `OBJECT_TYPE_MATCH` | entity type not allowed for the predicate |
| `SUBJECT_GROUNDED` / `OBJECT_GROUNDED` | entity surface absent |
| `PREMISE_VERIFIED` | indirect inference without a located premise |
| `NEGATION_CONSISTENT` | quote polarity contradicts the predicate |
| `ATOMICITY` | compound sentence kept as one assertion, or quote spans paragraphs |
| `EFFECT_SIZE_*` | printed effect size missing from / not found in evidence |

## 5. Unresolved reason codes (28)

`QUOTE_NOT_FOUND`, `QUOTE_TOO_SHORT`, `QUOTE_TOO_BROAD`, `PAGE_MISMATCH`,
`BBOX_MISMATCH`, `PREDICATE_NOT_IN_VOCAB`, `PREDICATE_NOT_SUPPORTED_BY_QUOTE`,
`SUBJECT_NOT_GROUNDED`, `OBJECT_NOT_GROUNDED`, `MULTI_PREDICATE`,
`NOT_ATOMIC_COMPOUND`, `CONDITIONAL_AMBIGUOUS`, `PRONOUN_SUBJECT`,
`ELLIPTICAL_CLAUSE`, `NEGATION_AMBIGUOUS`, `EVIDENCE_IN_TABLE_ONLY`,
`EVIDENCE_CROSS_PAGE`, `EVIDENCE_CONFLICT`, `EFFECT_SIZE_UNPARSEABLE`,
`CAUSAL_OVERREACH`, `SCANNED_NO_TEXT_LAYER`, `OCR_REQUIRED`,
`SOURCE_METADATA_MISSING`, `NO_ASSERTION_IN_MATERIAL`, `MISSING_PREMISE`,
`QUOTE_OUTSIDE_SENTENCE`, `AMBIGUOUS_QUOTE`, `NO_TEXT_LAYER`.

## 6. Controlled predicates (50)

The model may only use these ids; wording goes into `predicate.surface`.
Direction (`positive/negative/none/unspecified`) and claim strength
(`causal/associational/descriptive/methodological/normative`) are separate
fields.

| id | 中文 | family | subject types | object types |
|---|---|---|---|---|
| `causes` | 导致 | causal | exposure, intervention, condition, biological_process, model, method, dataset | outcome, disease, biological_process, value, metric |
| `increases` | 增加 | causal | exposure, intervention, condition, model, method | outcome, metric, value |
| `decreases` | 降低 | causal | exposure, intervention, condition, model, method | outcome, metric, value |
| `reduces_risk_of` | 降低…风险 | association | exposure, intervention | outcome, disease |
| `increases_risk_of` | 增加…风险 | association | exposure, intervention, condition | outcome, disease |
| `prevents` | 预防 | causal | intervention, exposure | outcome, disease |
| `leads_to` | 导致/造成 | causal | exposure, intervention, condition, method, model, dataset | outcome, metric, value, state |
| `improves` | 改善/提升 | causal | method, intervention, model, condition, exposure | metric, outcome, value, task |
| `degrades` | 削弱/恶化 | causal | method, intervention, model, condition | metric, outcome, value |
| `no_effect_on` | 对…无影响 | causal | intervention, exposure, method | outcome, metric, value |
| `mediates` | 中介 | causal | variable, biological_process | association, outcome |
| `moderates` | 调节/修饰 | causal | variable, population, condition | association, outcome |
| `accounts_for` | 解释了/占了 | association | variable, exposure | association, variance, outcome |
| `associated_with` | 与…相关 | association | exposure, intervention, variable, population | outcome, disease, metric, value, state |
| `correlates_with` | 与…呈相关 | association | variable, exposure, metric | variable, outcome, metric |
| `predicts` | 预测 | association | variable, exposure, model | outcome, value, metric |
| `not_associated_with` | 与…不相关 | association | exposure, intervention, variable | outcome, disease, metric |
| `protects_against` | 对…有保护作用 | association | exposure, intervention | outcome, disease |
| `outperforms` | 优于 | comparative | method, model, intervention | method, model, intervention, baseline |
| `underperforms` | 劣于 | comparative | method, model, intervention | method, model, intervention, baseline |
| `comparable_to` | 与…相当 | comparative | method, model, intervention | method, model, intervention, baseline |
| `exceeds` | 超过 | comparative | value, metric | value, threshold |
| `uses` | 使用 | methodological | method, model, study | dataset, method, model, chemical, material, tool |
| `applies` | 应用/采用 | methodological | method, study | method, model, dataset |
| `evaluates_on` | 在…上评估 | methodological | method, model | dataset, task, benchmark |
| `trains_on` | 在…上训练 | methodological | method, model | dataset, task |
| `measures` | 测量 | methodological | study, method, instrument | variable, outcome, metric |
| `computes` | 计算 | methodological | study, method | metric, value |
| `reports` | 报告 | methodological | study, publication, author | value, outcome, metric, finding |
| `proposes` | 提出 | methodological | publication, author, study, method | method, model, framework, hypothesis |
| `achieves` | 达到 | methodological | method, model | metric, value, result |
| `extends` | 扩展 | methodological | method, model, work | method, model, framework |
| `derives_from` | 来自/源自 | methodological | method, value, dataset, model | method, dataset, source, theory |
| `requires` | 需要 | methodological | method, model, task | resource, assumption, condition, value |
| `defines` | 定义 | document | publication, author, study, standard | concept, metric, term, category |
| `states` | 陈述 | document | publication, author | claim, finding, hypothesis |
| `recommends` | 建议 | document | publication, author, study, guideline | practice, intervention, policy |
| `assumes` | 假设 | document | study, method, model | assumption, condition |
| `part_of` | 属于 | structural | concept, disease, method, material | category, concept, group |
| `instance_of` | 是…的实例 | structural | model, dataset, method, material | category, class |
| `authored_by` | 作者为 | attribution | publication | author |
| `published_in` | 发表于 | attribution | publication | publication, venue |
| `funded_by` | 资助方为 | attribution | study, publication | institution, funder |
| `enables` | 使能/允许 | causal | method, intervention, model, material, condition, dataset | method, task, outcome, metric, value |
| `inhibits` | 抑制 | causal | chemical, intervention, exposure, biological_process, material | biological_process, outcome, metric, value |
| `upregulates` | 上调 | causal | chemical, intervention, exposure, biological_process | biological_process, metric, value |
| `downregulates` | 下调 | causal | chemical, intervention, exposure, biological_process | biological_process, metric, value |
| `activates` | 激活 | causal | chemical, intervention, exposure, biological_process | biological_process, outcome, value |
| `suppresses` | 压制/减轻 | causal | chemical, intervention, exposure, biological_process, model | biological_process, outcome, metric, value |
| `binds_to` | 与…结合 | association | chemical, material, model, biological_process | chemical, material, biological_process |

## 7. Disambiguation rules

1. `reduces_risk_of` beats `decreases` when the object is a disease/event risk.
2. `improves` beats `outperforms` when the same model's metric changes.
3. `causes` beats `leads_to` when `due to / because / caused` is printed.
4. Observational wording (`associated with`, `correlated with`) never becomes
   causal: if the draft says `claim_strength=causal` without a causal cue, the
   verifier downgrades it and records `CAUSAL_OVERREACH`.
5. `direction` is filled from the sentence (e.g. "associated with **lower**
   mortality" → `associated_with` + `direction=negative`).
6. When two predicates remain plausible and no cue decides, the claim becomes
   `unresolved` (`PREDICATE_NOT_SUPPORTED_BY_QUOTE`) rather than a guess.

## 8. Candidate mappings to external ontologies

The mapping below is **indicative** (Biolink-style + SemMedDB-style names) and
must be re-checked against the target ontology release before reuse. The skill
itself never depends on it.

| predicate | candidate Biolink predicate (indicative) | candidate SemMedDB predicate (indicative) |
|---|---|---|
| `causes` | causes | CAUSES |
| `increases` | increases amount or activity of | STIMULATES |
| `decreases` | decreases amount or activity of | INHIBITS |
| `reduces_risk_of` | prevents (risk wording) | PREVENTS |
| `increases_risk_of` | predisposes | PREDISPOSES |
| `prevents` | prevents | PREVENTS |
| `leads_to` | causes / precedes | CAUSES |
| `improves` | affects (positive) | AUGMENTS |
| `degrades` | affects (negative) | DISRUPTS |
| `no_effect_on` | — | — |
| `mediates` | — | MEDIATES (draft) |
| `moderates` | — | — |
| `accounts_for` | contributes_to (confounding) | — |
| `associated_with` | associated with | ASSOCIATED_WITH |
| `correlates_with` | correlated with | COEXISTS_WITH |
| `predicts` | predicts | PREDICTS |
| `not_associated_with` | — | ASSOCIATED_WITH (negated) |
| `protects_against` | protects against | PREVENTS |
| `outperforms` | — | — |
| `underperforms` | — | — |
| `comparable_to` | — | — |
| `exceeds` | — | — |
| `uses` | uses | USES |
| `applies` | uses | USES |
| `evaluates_on` | — | — |
| `trains_on` | — | — |
| `measures` | — | METHOD_OF |
| `computes` | — | — |
| `reports` | — | — |
| `proposes` | — | — |
| `achieves` | — | — |
| `extends` | — | — |
| `derives_from` | derives from | — |
| `requires` | — | — |
| `defines` | — | — |
| `states` | — | — |
| `recommends` | — | — |
| `assumes` | — | — |
| `part_of` | — | — |
| `instance_of` | — | — |
| `authored_by` | — | — |
| `published_in` | — | — |
| `funded_by` | — | — |
| `enables` | enables | ENABLES |
| `inhibits` | inhibits | INHIBITS |
| `upregulates` | upregulates | STIMULATES |
| `downregulates` | downregulates | INHIBITS |
| `activates` | activates | STIMULATES |
| `suppresses` | suppresses | INHIBITS |
| `binds_to` | — | INTERACTS_WITH |

## 9. Known limits

- Only the text layer; figure/table content is reported as unresolved.
- Multi-line quotes produce a bbox spanning the lines; per-span boxes are in
  `evidence.supports` when the draft provides them.
- Sentence segmentation is regex-based (abbreviation list); unusual punctuation
  can mis-split, which surfaces as `SENTENCE_AUTO_CORRECTED` or
  `QUOTE_OUTSIDE_SENTENCE`, never as silent acceptance.
- Confidence is a verifier score, not a scientific truth score.
