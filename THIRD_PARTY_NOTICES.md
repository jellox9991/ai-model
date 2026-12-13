# Third-party notices

My AI includes or depends on the third-party components below. License texts for the vendored files are in
`app/static/vendor/licenses/`. Licenses were identified from the files' headers and the projects' metadata at the
time of writing; re-check before redistributing.

## Vendored JavaScript (shipped in `app/static/vendor/`)

| Component | Version | License | License file |
|---|---|---|---|
| marked | 15.0.12 | MIT | `app/static/vendor/licenses/marked-LICENSE.md` |
| DOMPurify | 3.5.1 | Apache-2.0 or MPL-2.0 (dual-licensed; used here under Apache-2.0) | `app/static/vendor/licenses/dompurify-LICENSE` |
| highlight.js (+ `hljs-light.css`, `hljs-dark.css` themes) | 11.12.0 | BSD-3-Clause | `app/static/vendor/licenses/highlightjs-LICENSE` |

## Python packages (installed into `.venv` by setup; not shipped in this repository)

App (`requirements.txt`):

| Package | License |
|---|---|
| fastapi | MIT |
| uvicorn | BSD-3-Clause |
| python-multipart | Apache-2.0 |
| httpx | BSD-3-Clause |
| pypdf | BSD-3-Clause |

Helper scripts (`scripts/requirements-scripts.txt`): psutil (BSD-3-Clause).

Development and evaluation (`requirements-dev.txt`): pytest (MIT), playwright (Apache-2.0), reportlab
(BSD-3-Clause), arabic-reshaper (MIT), python-bidi (LGPL-3.0, verify), psutil (BSD-3-Clause).

Optional: llama-cpp-python (MIT). Fine-tuning (`finetune/requirements-train.txt`, separate environment): PyTorch
(BSD-3-Clause), transformers / peft / accelerate / huggingface_hub / safetensors (Apache-2.0), bitsandbytes (MIT),
PyYAML (MIT), Unsloth (Apache-2.0, optional).

Transitive dependencies (starlette, pydantic, anyio, h11, httpcore, idna, certifi, click, ...) have their own
licenses; list them for an installed environment with `pip install pip-licenses && pip-licenses`.

## Runtime installed separately

- **Ollama** (MIT) - installed by the user from https://ollama.com; not bundled.
- **Python** (PSF License) - installed by the user; not bundled.

## Model weights

Not included in this repository. They are downloaded by Ollama at setup time and are governed by their own licenses:
see the "Models" section of `README.md` (Qwen3: Apache-2.0; Mistral NeMo: Apache-2.0; Llama 3.1: Llama 3.1
Community License) and each model card. If you redistribute weights or fine-tuned adapters, include the model's
license and NOTICE files as required.

The `mentis-web/` sub-project has its own dependencies and is not covered by this file.

## Benchmark questions (scorecard)

`eval/scorecard/questions.json` (and its copy `mentis-web/public/scorecard/questions.json`) contains small fixed
samples of two public benchmarks, next to questions written for this project:

| Source | Items | License |
|---|---|---|
| GSM8K test split, https://github.com/openai/grade-school-math | 15 | MIT, Copyright (c) 2021 OpenAI |
| ARC-Challenge test split (Clark et al. 2018), https://allenai.org/data/arc | 9 | CC BY-SA 4.0, Allen Institute for AI. Adapted (answer-format instruction added); the adapted items are shared under CC BY-SA 4.0. |
