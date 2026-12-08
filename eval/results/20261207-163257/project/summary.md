# Coding tasks: Direct vs Project mode

Run: 2026-12-07 17:27:38  |  temperature=0.0 seed=42  |  approvals: denied

`completed` = hidden check passes (and protected files untouched). Hidden tests are added after the run.

## Summary

| model | mode | completed | visible tests pass | avg wall s | avg LLM s | avg tool calls | refusals | peak VRAM MB |
|---|---|---|---|---|---|---|---|---|
| qwen3:8b | direct | 2/3 | 1/3 | 99.39 | 99.3 | - | 0 | 5867 |
| qwen3:8b | project | 1/3 | 1/3 | 17033.65 | 505.64 | 7.7 | 0 | 5861 |

## Per task

| model | mode | task | kind | completed | visible | hidden | wall s | LLM s | tool calls | repairs | verdict | status | note |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen3:8b | direct | fix_top_words_ties | bug_fix | True | True | True | 103.45 | 103.39 | - | - | - | done |  |
| qwen3:8b | direct | add_reading_time | feature | True | False | True | 150.99 | 150.86 | - | - | - | done |  |
| qwen3:8b | direct | csv_escaped_quotes | failing_test | False | False | False | 43.73 | 43.66 | - | - | - | done |  |
| qwen3:8b | project | fix_top_words_ties | bug_fix | True | True | True | 114.01 | 111.03 | 7 | 0 | VERIFIED | done |  |
| qwen3:8b | project | add_reading_time | feature | False | False | False | 3446.55 | 1405.89 | 16 | 0 | - | error | timed out after 1800s |
| qwen3:8b | project | csv_escaped_quotes | failing_test | False | False | False | 47540.4 | 0.0 | 0 | 0 | - | stopped | timed out after 1800s |

## ollama ps


