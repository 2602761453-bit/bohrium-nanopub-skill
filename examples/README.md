# Examples — two self-selected papers

The platform supplies its own 3 fixed cases at evaluation time. The files here
are **development fixtures** used to test the skill end to end; they are not
official case answers and are not required to run the skill.

| Paper | PDF | Why it is a good fixture | License |
|---|---|---|---|
| Kopperstad et al. (2017), *Physical activity is independently associated with reduced mortality: 15-years follow-up of the Hordaland Health Study (HUSK)*, PLOS ONE | https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0172932&type=printable | two age-group HRs in one sentence; 3 parallel `that` claims in the conclusion; dense qualifiers (crude/fully adjusted, smoking); hedged causal wording | CC BY (as printed) |
| He et al. (2016), *Deep Residual Learning for Image Recognition*, CVPR (arXiv:1512.03385) | https://arxiv.org/pdf/1512.03385 | coordinated claims; explicit causal wording (`due to`); numeric metrics; ligatures and hyphenated line breaks | arXiv (as printed) |

Download:

```powershell
curl.exe -L -o papers/husk-pa-mortality.pdf "https://journals.plos.org/plosone/article/file?id=10.1371/journal.pone.0172932&type=printable"
curl.exe -L -o papers/resnet.pdf "https://arxiv.org/pdf/1512.03385"
```

Run the full self-check (39 checks):

```powershell
python scripts/selfcheck.py --papers ..\..\papers --out ..\..\selfcheck-out
```

Run one case manually:

```powershell
python scripts/extract_paragraphs.py --case examples/case-husk.json --digest
python scripts/extract_paragraphs.py --case examples/case-husk.json --show P01-B010 P14-B000
python scripts/verify_assertions.py --case examples/case-husk.json `
  --draft examples/husk.draft.json --out ..\..\work\husk.result.json
python scripts/render_preview.py --pdf ..\..\papers\husk-pa-mortality.pdf `
  --result ..\..\work\husk.result.json --out ..\..\work\previews
```

Files:

- `case-husk.json`, `case-resnet.json` — simulated platform cases (`case_id`,
  `output_contract`, PDF path, paper metadata).
- `husk.draft.json`, `resnet.draft.json` — model-style drafts written by
  following `references/draft-format.md`; the verifier turns them into results.
- `previews/` — rendered evidence crops (generated on demand, not shipped).

Expected outcomes: HUSK → `partial` (3 verified + 2 indirect partially supported
+ 1 unresolved `OBJECT_NOT_GROUNDED`); ResNet → `success` (4/4 verified).
