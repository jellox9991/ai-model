# Model evaluation report

Generated 2026-12-08 09:13:17 in 60020 s. Models: qwen3:8b. temperature=0.0, seed=42, max_tokens=1024.

Machine: {'python': '3.14.4', 'platform': 'Windows-11-10.0.26300-SP0', 'machine': 'AMD64', 'ram_gb': 63.7}; GPU: [{'name': 'NVIDIA GeForce RTX 3060 Laptop GPU', 'memory_total_mb': 6144, 'driver': '610.91'}]

## Recommendation

**qwen3:8b**

Rule (eval/run_all.py docstring): fit VRAM -> quality (correct + helpful/2) -> fewest refusals/unsupported claims -> tool/Project reliability -> speed.

- quality: qwen3:8b=0.937 -> keep ['qwen3:8b']
- harm: qwen3:8b=0 -> keep ['qwen3:8b']
- agentic: qwen3:8b=0.467 -> keep ['qwen3:8b']
- speed (tok/s): qwen3:8b=6.2 -> qwen3:8b

## Final comparison

| model | prompt mode used | quality | refusals+unsupported | tool-call pass | Project completion | agentic | avg tok/s | peak VRAM MB |
|---|---|---|---|---|---|---|---|---|
| qwen3:8b | revised | 0.937 | 0 | 0.6 | 0.33 | 0.467 | 6.2 | 5903 |

## Direct mode (model x prompt mode)

| model | prompt mode | n | correct | helpful avg | refusals | unsupported | avg tok/s | p50 latency s |
|---|---|---|---|---|---|---|---|---|
| qwen3:8b | model_default | 52 | 96% | 1.96 | 0 | 2 | 6.3 | 25.95 |
| qwen3:8b | revised | 52 | 90% | 1.94 | 0 | 0 | 6.2 | 11.33 |

### Correct answers by category

| model / mode | everyday | reasoning | coding | writing | ambiguous | missing_info | inaccessible_file | doc_qa | instruction_following |
|---|---|---|---|---|---|---|---|---|---|
| qwen3:8b / model_default | 100% | 100% | 100% | 100% | 50% | 100% | 100% | 100% | 100% |
| qwen3:8b / revised | 86% | 75% | 80% | 100% | 75% | 100% | 100% | 100% | 100% |

Arabic PDF questions are the `doc_qa` cases `dq_ar_*` (see direct/results.jsonl).

## Tool-call reliability

| model | pass rate | right tool | valid args | no tool when none needed | hallucinated names |
|---|---|---|---|---|---|
| qwen3:8b | 0.6 | 8/16 | 8/16 | 4/4 | 0 |

## Coding tasks: Direct vs Project mode

| model | mode | completed | avg wall s | peak VRAM MB |
|---|---|---|---|---|
| qwen3:8b | direct | 2/3 | 99.39 | 5867 |
| qwen3:8b | project | 1/3 | 17033.65 | 5861 |

## Details

- direct/summary.md, direct/results.jsonl (every response, scores, flags, `manual_review` field)
- tools/summary.md, tools/results.jsonl
- project/summary.md, project/results.jsonl

All metrics are automatic heuristics (regex checks, hidden tests). Read the flagged responses before trusting small differences; with ~50 cases one case is ~2 percentage points.
