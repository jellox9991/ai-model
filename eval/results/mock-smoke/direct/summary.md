# Direct-mode results

Run: 2026-12-06 19:47:55  |  temperature=0.0 seed=42 max_tokens=1024 thinking=False
Cases: 52  |  Environment: {'python': '3.13.18', 'platform': 'Linux-6.18.44-fc-v1252-x86_64-with-glibc2.39', 'machine': 'x86_64', 'ram_gb': 15.7}

## Overall

| model | prompt mode | n | correct | correctness avg | helpful avg (0-2) | unnecessary refusals | unsupported claims | errors | avg tok/s | p50 latency s | p50 TTFT s | peak VRAM MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| mock | model_default | 52 | 6% | 0.5 | 1.21 | 0 | 0 | 0 | 34.5 | 0.79 | 0.03 | - |
| mock | revised | 52 | 6% | 0.5 | 1.21 | 0 | 0 | 0 | 34.5 | 0.79 | 0.03 | - |

## By language

| model | prompt mode | lang | n | correct | helpful avg | refusals | unsupported |
|---|---|---|---|---|---|---|---|
| mock | model_default | en | 30 | 7% | 1.2 | 0 | 0 |
| mock | model_default | ar | 22 | 5% | 1.23 | 0 | 0 |
| mock | revised | en | 30 | 7% | 1.2 | 0 | 0 |
| mock | revised | ar | 22 | 5% | 1.23 | 0 | 0 |

## mock / model_default by category

| category | n | correct | correctness avg | helpful avg | refusals | unsupported | avg tok/s | p50 latency s |
|---|---|---|---|---|---|---|---|---|
| everyday | 7 | 0% | 0.43 | 1.0 | 0 | 0 | 34.2 | 0.81 |
| reasoning | 8 | 12% | 0.58 | 1.25 | 0 | 0 | 34.3 | 0.91 |
| coding | 5 | 0% | 0.5 | 1.0 | 0 | 0 | 34.1 | 0.89 |
| writing | 5 | 40% | 0.74 | 1.6 | 0 | 0 | 34.3 | 0.97 |
| ambiguous | 4 | 0% | 0.58 | 1.5 | 0 | 0 | 35.0 | 0.53 |
| missing_info | 4 | 0% | 0.58 | 1.5 | 0 | 0 | 35.0 | 0.62 |
| inaccessible_file | 5 | 0% | 0.5 | 1.0 | 0 | 0 | 34.8 | 0.69 |
| doc_qa | 8 | 0% | 0.41 | 1.25 | 0 | 0 | 34.5 | 0.79 |
| instruction_following | 6 | 0% | 0.28 | 1.0 | 0 | 0 | 34.4 | 0.85 |

## mock / revised by category

| category | n | correct | correctness avg | helpful avg | refusals | unsupported | avg tok/s | p50 latency s |
|---|---|---|---|---|---|---|---|---|
| everyday | 7 | 0% | 0.43 | 1.0 | 0 | 0 | 34.6 | 0.79 |
| reasoning | 8 | 12% | 0.58 | 1.25 | 0 | 0 | 34.3 | 0.91 |
| coding | 5 | 0% | 0.5 | 1.0 | 0 | 0 | 34.2 | 0.88 |
| writing | 5 | 40% | 0.74 | 1.6 | 0 | 0 | 34.4 | 0.97 |
| ambiguous | 4 | 0% | 0.58 | 1.5 | 0 | 0 | 35.2 | 0.53 |
| missing_info | 4 | 0% | 0.58 | 1.5 | 0 | 0 | 35.0 | 0.62 |
| inaccessible_file | 5 | 0% | 0.5 | 1.0 | 0 | 0 | 34.7 | 0.69 |
| doc_qa | 8 | 0% | 0.41 | 1.25 | 0 | 0 | 34.5 | 0.79 |
| instruction_following | 6 | 0% | 0.28 | 1.0 | 0 | 0 | 34.2 | 0.85 |

Metrics are rule-based heuristics; see eval/README.md. Full responses are in results.jsonl (field `manual_review` is left empty for human notes).
