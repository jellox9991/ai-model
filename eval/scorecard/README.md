# Scorecard: how smart is the model?

A fixed set of 80 questions in five areas, scored automatically the same way every time, plus a speed check. Use it to
compare models, prompts or fine-tunes, and to see whether a change made things better or worse.

| Area | Questions | What it checks | Source |
|---|---|---|---|
| Knowledge | 20 | general facts: science, history, tech, finance, construction | written for this project |
| Math | 15 | grade-school word problems, step by step | GSM8K test (MIT) |
| Reasoning | 15 | logic puzzles + science reasoning | 6 written here, 9 ARC-Challenge test (CC BY-SA 4.0) |
| Arabic | 15 | Arabic facts, grammar, word problems, translation, summaries, a customer reply | written for this project |
| Real use | 15 | answering from FAQ entries (and saying "I don't know"), JSON extraction, summaries, SQL, code reading, BOQ maths, dates, rewriting | written for this project |

**Score** per area = average of its questions (0-100). **Overall** = average of the five areas, so each area counts
the same. **Speed**: median time to the first token, median tokens per second, and model load time.

## My AI (Ollama, on the PC)

From the project folder, with Ollama running:

```powershell
.\.venv\Scripts\python.exe eval\scorecard\run.py --models qwen3:8b --quick 4    # 20 questions, a few minutes
.\.venv\Scripts\python.exe eval\scorecard\run.py --models qwen3:8b              # all 80 (about 30-40 min at ~5-6 tokens/s)
.\.venv\Scripts\python.exe eval\scorecard\run.py --models qwen3:8b,ollama:qwen2.5:1.5b-instruct --label "compare"
```

`ollama:<tag>` runs any pulled Ollama model without adding it to `config/models.json` (for example the browser
model Qwen2.5 1.5B). Each run is saved to `eval/scorecard/runs/` and the report is rebuilt:
`eval/scorecard/runs/report.html` (open in a browser) and `REPORT.md`. It shows the latest score per model, the change
since the previous run of each model (which questions became right or wrong), all runs, and what each model missed.

Settings are fixed so runs are comparable: temperature 0, seed 42, thinking off (as in the app), the app's own system
prompt. Options: `--thinking`, `--system model_default` (no system prompt), `--categories math,arabic`, `--ids k01,m03`.

## Mentis web (WebLLM, in the browser)

Open **Scorecard** in the Mentis sidebar (`scorecard.html`), pick a model and run Quick or Full. It uses Mentis Chat's
own system prompt, shows each answer as it is written, scores it, and keeps the last 12 runs in the browser with the
change since the previous run. **Download this run (JSON)** and put the file in `eval/scorecard/runs/` to see it in
the same report as My AI.

## Changing the questions

Edit `original_items.json` (or the sample sizes) and rebuild:

```bash
python eval/scorecard/build_set.py --gsm8k <GSM8K test.jsonl> --arc <ARC-Challenge-Test.jsonl>
python -m pytest eval/scorecard -q        # reference answers score 100%, scorer self-tests, browser copy in sync
cd mentis-web && node tests/unit.mjs      # the browser scorer gives the same results
```

Bump `SET_VERSION` in `build_set.py` when the questions change. The report re-scores every saved run with the
current rules and compares two runs only on the questions both answered.

The scoring rules live in two twins: `scoring.py` (Python) and `mentis-web/src/scorecard-lib.js` (browser).
`score_cases.json` holds shared examples both must score identically; change the two files together.

## Read the numbers with care

- One question is worth 5-7 points in its area. Differences of a few points between runs are noise.
- Answers are checked by rules: multiple choice by the letter given, maths by the final number, the rest by
  patterns (must mention X, must not invent a phone number, exactly 3 bullets, valid JSON...). A correct answer in an
  unusual format can fail. Look at "Missed in the latest run" before trusting a drop.
- The public questions are well known and may be in a model's training data, so they flatter models a little. The
  original questions are not published anywhere else.
- The mock model only proves the plumbing runs. Its score means nothing.
