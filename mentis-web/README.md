# Mentis

**Build your own AI. Put it on your website.**

Mentis is an AI platform that runs open-weight models in the browser through WebGPU, using [WebLLM](https://github.com/mlc-ai/web-llm) 0.2.89. Anyone can chat with a model, build their own assistant and embed it on a website, with no API key, no AI server and no Claude or other hosted-AI calls. It's a static site, deployed to GitHub Pages.

Its promise is **direct answers, and useful help when the question is incomplete.**

## One workspace, three tools

| Tool | Status | Page |
|---|---|---|
| **Mentis Chat**: general questions in English or Arabic | Available | `chat.html` |
| **Mentis Builder**: model, name, instructions, pages and FAQs, test, publish | Available | `builder.html` (`admin.html` redirects here) |
| **Model Studio**: fine-tune, compare with the original, export the adapter | Available | `studio.html` |

The first-release flow is: open Mentis → chat → create an assistant → test it → copy the embed.

## Answer behavior

Every assistant's system prompt (`src/prompts.js`) carries the same rules:
- Lead with the answer.
- Don't refuse ordinary questions.
- When a request is ambiguous, state the assumption and answer.
- When details are missing, give the useful part, then ask one focused question.
- Say plainly when unsure.
- Never invent facts, numbers, contact details, sources or actions.
- Reply in the user's language.

Website assistants also have an **answer scope**:
- `general`: no website content.
- `content_first` (the default for new assistants): uses the site content first and general knowledge for general questions. Business specifics such as prices, contacts, dates and policies must come from the content.
- `strict`: answers only from the content.

The Builder's **Test** step (`src/checks.js`) checks both failure modes on the same run:
- **Unnecessary refusals:** a refusal, or a brush-off like "I don't have that information", on a question the assistant should answer, such as unit conversions or "what can you help with".
- **Made-up specifics:** prices, percentages, phone numbers, emails, links, years or durations in the answer that aren't in the content.

The test set is built from the assistant itself: three of its own FAQ questions, two ordinary questions, and one or two questions whose answers aren't in the content. You can add your own questions.

## Model Studio

WebLLM runs models but can't train them, and GitHub Pages has no GPU server. So Studio handles everything around training in the browser, and the training itself runs on a GPU you control.

1. **Goal:** pick a base model and name one behavior to improve, with the gap you measured. Studio steers prompt-level fixes to the Builder.
   - Browser-sized bases: Qwen2.5 1.5B or 0.5B (Apache-2.0).
   - Qwen3 8B is offered for the local app and Ollama.
2. **Examples:** write question/answer pairs, or draft answers with the base model and edit them.
   - You can import JSONL or your Builder assistant's FAQs.
   - Mark about 1 in 5 as held-out, then approve them. Editing an approved answer clears its approval.
   - Validation uses the same rules as `finetune/validate_data.py`: approval, duplicates, train/held-out leaks (3-gram Jaccard ≥ 0.6 or containment), and at least 10 train and 5 held-out rows.
3. **Train:**
   - **Colab notebook (free T4):** your examples are embedded in it. It trains a LoRA adapter with the loss on answers only, compares base vs adapter on the held-out questions, and downloads `adapter.zip` and `comparison.json`. An optional last cell merges the adapter, converts it to WebLLM format and uploads it to your Hugging Face repo.
   - **Training kit for your own GPU:** `train.jsonl`, `heldout.jsonl` and `config.yaml` for `finetune/train_qlora.py`.
4. **Compare:** upload the notebook's `comparison.json`, or run both models in the browser on the held-out set. A fine-tuned model in WebLLM format reuses the base model's WebGPU library. Each answer is scored on:
   - word overlap with your reference answer
   - unnecessary refusals
   - made-up specifics
5. **Export:**
   - the Ollama Modelfile, plus the `convert_lora_to_gguf.py` step that Qwen adapters need
   - PEFT/merge notes for your own server
   - `train.jsonl` / `heldout.jsonl`, the project JSON and a Markdown comparison report

The exported data passes `finetune/validate_data.py`, and its config passes `train_qlora.py --dry-run`. The notebook's training and MLC conversion haven't been run on a GPU yet.

## Publishing

**Builder embed:** the assistant config is gzip-compressed into the widget URL fragment (`widget.html#a=…`).
- It works immediately, with no account and no server. The fragment is never sent to the web server.
- Anyone viewing the page source can read the content, like the rest of the site.

```html
<script src="https://jellox9991.github.io/ai-model/embed.js" data-assistant="1H4sI…" async></script>
```

**Hosted file:** commit the downloaded JSON to `public/configs/<name>.json` and embed with `data-config="<name>"`. The widget only accepts names made of `[a-z0-9-]`, so an embed can't load arbitrary content.

The samples (`store-sample`, `portfolio-sample`, `base-design`) are written as editable `knowledge` (FAQs plus documents), and `build.mjs` compiles them into retrievable entries. All three samples use made-up demo content.

## Model

- **Default:** `Qwen2.5-1.5B-Instruct-q4f16_1-MLC` (Apache-2.0). WebLLM lists it at about 1.6 GB of GPU memory, and devices without `shader-f16` get the `q4f32_1` build.
- **Other options:** Qwen2.5 0.5B, and Qwen2.5 3B, which uses the Qwen Research License (non-commercial).
- **First visit:** the browser downloads the weights from `huggingface.co/mlc-ai` and caches them. Inside an iframe the cache is partitioned per embedding site.
- **No WebGPU:** visitors get an explanation, and assistants with content show the closest matching entries without AI.

## Develop

```bash
npm ci && npm run build && npm run serve   # http://localhost:8080
node tests/unit.mjs                        # retrieval, knowledge, publish links, answer checks
npm test                                   # Playwright: full flow incl. a cross-origin embed and mobile
```

Adding `?mock=1` to `chat.html`, `builder.html` or `widget.html` swaps in a deterministic stand-in model, so the UI flow runs without a GPU. Its answers are prefixed with `[mock]`.

GitHub Pages serves static files only and isn't meant for commercial SaaS. Move Mentis to other hosting if it becomes a paid product.
