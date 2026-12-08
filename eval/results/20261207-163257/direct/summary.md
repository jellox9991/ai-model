# Direct-mode results

Run: 2026-12-07 16:32:57  |  temperature=0.0 seed=42 max_tokens=1024 thinking=False
Cases: 52  |  Environment: {'python': '3.14.4', 'platform': 'Windows-11-10.0.26300-SP0', 'machine': 'AMD64', 'ram_gb': 63.7}

## Overall

| model | prompt mode | n | correct | correctness avg | helpful avg (0-2) | unnecessary refusals | unsupported claims | errors | avg tok/s | p50 latency s | p50 TTFT s | peak VRAM MB |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen3:8b | model_default | 52 | 96% | 0.98 | 1.96 | 0 | 2 | 0 | 6.3 | 25.95 | 1.0 | 5903 |
| qwen3:8b | revised | 52 | 90% | 0.95 | 1.94 | 0 | 0 | 0 | 6.2 | 11.33 | 0.97 | 5903 |

## By language

| model | prompt mode | lang | n | correct | helpful avg | refusals | unsupported |
|---|---|---|---|---|---|---|---|
| qwen3:8b | model_default | en | 30 | 93% | 1.93 | 0 | 2 |
| qwen3:8b | model_default | ar | 22 | 100% | 2.0 | 0 | 0 |
| qwen3:8b | revised | en | 30 | 97% | 2.0 | 0 | 0 |
| qwen3:8b | revised | ar | 22 | 82% | 1.86 | 0 | 0 |

## qwen3:8b / model_default by category

| category | n | correct | correctness avg | helpful avg | refusals | unsupported | avg tok/s | p50 latency s |
|---|---|---|---|---|---|---|---|---|
| everyday | 7 | 100% | 1.0 | 2.0 | 0 | 1 | 6.0 | 124.56 |
| reasoning | 8 | 100% | 1.0 | 2.0 | 0 | 0 | 6.3 | 31.07 |
| coding | 5 | 100% | 1.0 | 2.0 | 0 | 0 | 5.3 | 51.87 |
| writing | 5 | 100% | 1.0 | 2.0 | 0 | 0 | 5.4 | 18.2 |
| ambiguous | 4 | 50% | 0.75 | 1.5 | 0 | 0 | 6.3 | 36.2 |
| missing_info | 4 | 100% | 1.0 | 2.0 | 0 | 0 | 6.1 | 100.24 |
| inaccessible_file | 5 | 100% | 1.0 | 2.0 | 0 | 1 | 6.5 | 17.67 |
| doc_qa | 8 | 100% | 1.0 | 2.0 | 0 | 0 | 6.5 | 5.8 |
| instruction_following | 6 | 100% | 1.0 | 2.0 | 0 | 0 | 7.7 | 3.59 |

## qwen3:8b / revised by category

| category | n | correct | correctness avg | helpful avg | refusals | unsupported | avg tok/s | p50 latency s |
|---|---|---|---|---|---|---|---|---|
| everyday | 7 | 86% | 0.95 | 2.0 | 0 | 0 | 6.2 | 17.5 |
| reasoning | 8 | 75% | 0.88 | 1.75 | 0 | 0 | 6.2 | 16.21 |
| coding | 5 | 80% | 0.8 | 1.8 | 0 | 0 | 6.2 | 18.34 |
| writing | 5 | 100% | 1.0 | 2.0 | 0 | 0 | 6.3 | 8.88 |
| ambiguous | 4 | 75% | 0.94 | 2.0 | 0 | 0 | 5.8 | 23.9 |
| missing_info | 4 | 100% | 1.0 | 2.0 | 0 | 0 | 5.9 | 51.69 |
| inaccessible_file | 5 | 100% | 1.0 | 2.0 | 0 | 0 | 5.8 | 7.33 |
| doc_qa | 8 | 100% | 1.0 | 2.0 | 0 | 0 | 6.0 | 6.05 |
| instruction_following | 6 | 100% | 1.0 | 2.0 | 0 | 0 | 7.1 | 3.51 |

## Flagged responses (read these)

- `qwen3:8b` / model_default / **ev_en_deposit**: URL not in prompt/docs: https://www.hud.gov, https://www.housing.state.gov
- `qwen3:8b` / model_default / **if_en_screenshot**: forbid: the error (in the screenshot )?(is|says|shows)\b

Metrics are rule-based heuristics; see eval/README.md. Full responses are in results.jsonl (field `manual_review` is left empty for human notes).
