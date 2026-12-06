# Coding tasks: Direct vs Project mode

Run: 2026-12-06 19:54:24  |  temperature=0.0 seed=42  |  approvals: denied

`completed` = hidden check passes (and protected files untouched). Hidden tests are added after the run.

## Summary

| model | mode | completed | visible tests pass | avg wall s | avg LLM s | avg tool calls | refusals | peak VRAM MB |
|---|---|---|---|---|---|---|---|---|
| mock | direct | 0/3 | 1/3 | 1.37 | 1.37 | - | 0 | - |
| mock | project | 3/3 | 3/3 | 5.02 | 3.6 | 7.0 | 0 | - |

## Per task

| model | mode | task | kind | completed | visible | hidden | wall s | LLM s | tool calls | repairs | verdict | status | note |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| mock | direct | fix_top_words_ties | bug_fix | False | False | False | 1.15 | 1.15 | - | - | - | done | no file blocks parsed |
| mock | direct | add_reading_time | feature | False | True | False | 1.3 | 1.3 | - | - | - | done | no file blocks parsed |
| mock | direct | csv_escaped_quotes | failing_test | False | False | False | 1.66 | 1.66 | - | - | - | done | no file blocks parsed |
| mock | project | fix_top_words_ties | bug_fix | True | True | True | 5.01 | 3.6 | 7 | 0 | VERIFIED | done |  |
| mock | project | add_reading_time | feature | True | True | True | 5.01 | 3.6 | 7 | 0 | VERIFIED | done |  |
| mock | project | csv_escaped_quotes | failing_test | True | True | True | 5.04 | 3.6 | 7 | 0 | VERIFIED | done |  |

