# Model evaluation report

Generated 2026-12-06 19:59:20 in 118 s. Models: mock. temperature=0.0, seed=42, max_tokens=1024.

Machine: {'python': '3.13.18', 'platform': 'Linux-6.18.44-fc-v1252-x86_64-with-glibc2.39', 'machine': 'x86_64', 'ram_gb': 15.7}; GPU: not detected (nvidia-smi missing)

## Recommendation

**No recommendation** (see below).

Rule (eval/run_all.py docstring): fit VRAM -> quality (correct + helpful/2) -> fewest refusals/unsupported claims -> tool/Project reliability -> speed.

No real model produced results (only mock/oracle or every model was skipped), so there is no recommendation.

## Final comparison

| model | prompt mode used | quality | refusals+unsupported | tool-call pass | Project completion | agentic | avg tok/s | peak VRAM MB |
|---|---|---|---|---|---|---|---|---|
| mock | revised | 0.307 | 0 | 0.05 | 1.0 | 0.525 | 34.5 | - |

## Direct mode (model x prompt mode)

| model | prompt mode | n | correct | helpful avg | refusals | unsupported | avg tok/s | p50 latency s |
|---|---|---|---|---|---|---|---|---|
| mock | model_default | 52 | 0% | 1.23 | 0 | 0 | 34.5 | 0.79 |
| mock | revised | 52 | 0% | 1.23 | 0 | 0 | 34.5 | 0.79 |

### Correct answers by category

| model / mode | everyday | reasoning | coding | writing | ambiguous | missing_info | inaccessible_file | doc_qa | instruction_following |
|---|---|---|---|---|---|---|---|---|---|
| mock / model_default | 0% | 0% | 0% | 0% | 0% | 0% | 0% | 0% | 0% |
| mock / revised | 0% | 0% | 0% | 0% | 0% | 0% | 0% | 0% | 0% |

Arabic PDF questions are the `doc_qa` cases `dq_ar_*` (see direct/results.jsonl).

## Tool-call reliability

| model | pass rate | right tool | valid args | no tool when none needed | hallucinated names |
|---|---|---|---|---|---|
| mock | 0.05 | 2/16 | 1/16 | 0/4 | 0 |

## Coding tasks: Direct vs Project mode

| model | mode | completed | avg wall s | peak VRAM MB |
|---|---|---|---|---|
| mock | direct | 0/3 | 1.37 | - |
| mock | project | 3/3 | 4.93 | - |
| oracle | direct | 3/3 | 0.0 | - |

## Details

- direct/summary.md, direct/results.jsonl (every response, scores, flags, `manual_review` field)
- tools/summary.md, tools/results.jsonl
- project/summary.md, project/results.jsonl

All metrics are automatic heuristics (regex checks, hidden tests). Read the flagged responses before trusting small differences; with ~50 cases one case is ~2 percentage points.
