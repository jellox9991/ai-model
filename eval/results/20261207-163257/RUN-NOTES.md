# Run notes (added by hand after the run)

Machine: RTX 3060 Laptop, 6 GB VRAM, shared with Revit/AutoCAD/Brave during the run.
`ollama ps`: qwen3:8b at num_ctx 16384 = 7.8 GB, split 46% CPU / 54% GPU, so speed is CPU-bound.

## Project-mode coding results 2 and 3 are not valid measurements

The laptop went into Modern Standby / sleep during the Project stage
(Windows System log, Kernel-Power events 506/507/42/107):
standby 18:00, sleep 20:00:53 to 20:01:02, standby again until 2026-12-08 09:12:46.

- `add_reading_time` (project): 3446 s wall but 1406 s of LLM time; the clock kept running through standby.
- `csv_escaped_quotes` (project): 47540 s wall, 0 LLM calls, 0 tool calls. The task never really ran.
  The 1800 s timeout fired on wake.

So "Project 1/3" means 1 pass out of 1 valid run (`fix_top_words_ties`, VERIFIED, 114 s).
The other two need a re-run with the machine kept awake:
`.\.venv\Scripts\python.exe eval\run_project.py --models qwen3:8b --modes project --ids add_reading_time,csv_escaped_quotes`

## Language split (computed from direct/results.jsonl)

| prompt mode | English correct | Arabic correct |
|---|---|---|
| model_default | 28/30 (93%) | 22/22 (100%) |
| revised | 29/30 (97%) | 18/22 (82%) |

Time to first token: median 0.98 s, p90 7.5 s, max 38 s (all 104 Direct answers).
