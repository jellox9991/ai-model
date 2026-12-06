# Mentis Website AI

Mentis is a FAQ assistant you embed in a website. The language model runs **in the visitor's browser** through WebGPU, using [WebLLM](https://github.com/mlc-ai/web-llm) 0.2.89. That means no AI server, no API key and no Claude or other hosted-AI calls. It is a static site deployed to GitHub Pages.

## Pages

| Path | What it is |
|---|---|
| `/` | Landing page with a live demo |
| `/admin.html` | Owner dashboard: paste FAQs, set instructions and greetings, pick a model, preview answers, download the config, copy embed snippets |
| `/widget.html?config=<name>` | The chat. It loads only `configs/<name>.json`, and names are limited to `[a-z0-9-]` |
| `/embed.js` | One-line embed. Adds a floating button that opens the widget in an iframe |
| `/test-embed/` | A separate demo page that embeds the widget with the script tag |
| `/sample-site/` | Demo source pages that the FAQ answers link to |

## Model

- **Default:** `Qwen2.5-1.5B-Instruct-q4f16_1-MLC` (Apache-2.0). WebLLM lists it at about 1.6 GB of GPU memory.
- **No `shader-f16` support:** devices without it automatically get the `q4f32_1` build.
- **Other options in the dashboard:** Qwen2.5 0.5B (lighter) and Qwen2.5 3B. The 3B model uses the Qwen Research License, which is non-commercial.
- **Where the files come from:** WebLLM's default hosts, the model weights from `huggingface.co/mlc-ai` and the WebGPU kernels from `raw.githubusercontent.com/mlc-ai/binary-mlc-llm-libs`.
- **Caching:** after the first download the browser caches the files. In an iframe on another site, browsers partition that cache per embedding site, so each site you embed on downloads the model once.

## How an answer is made

1. **Retrieval in the browser:** BM25 search with Arabic normalization (diacritics, alef forms, ta marbuta, the al- prefix, Arabic-Indic digits) picks the top 4 FAQ entries.
2. **Prompt:** the system prompt holds the owner's instructions plus rules: answer only from the entries, reply in the visitor's language, cite as [n], and never invent prices or dates.
3. **Generation:** WebLLM runs in a Web Worker and streams the answer. Each [n] becomes a link to that entry's source page.
4. **Activity panel:** shows the device check, model download %, loading, the sources used with their scores, and tokens and tok/s, with a timestamped log.
5. **No WebGPU:** the visitor gets an explanation plus the closest FAQ answers as plain text, without AI.

## Publish a site's FAQs

1. Open `/admin.html`, edit, and click **Preview answers**.
2. Click **Download config JSON** and commit it as `mentis-web/public/configs/<name>.json`.
3. The workflow `.github/workflows/mentis-pages.yml` rebuilds and deploys.
4. Embed it:

```html
<script src="https://jellox9991.github.io/ai-model/embed.js" data-config="base-design" async></script>
```

Embed options are `data-lang="en|ar"`, `data-position="left"`, `data-open="true"` and `data-panel="false"`. For an inline iframe instead:

```html
<iframe src="https://jellox9991.github.io/ai-model/widget.html?config=base-design" title="Mentis" style="width:400px;height:640px;border:0" loading="lazy"></iframe>
```

## Develop

```bash
npm ci && npm run build && npm run serve   # http://localhost:8080
npm test                                   # Playwright checks (needs the playwright package + Chromium)
```

To exercise the full UI without a GPU, add `?mock=1` to `widget.html` or `admin.html`. A deterministic stand-in then fakes the download and streams the top FAQ answer, prefixed `[mock]`. The automated tests use this mode. It never runs unless the URL asks for it.

## Notes

- The Base Design FAQs are **sample content** for the demo, not official company information. Replace them with real FAQs.
- GitHub Pages serves static files only and is not meant for running a commercial SaaS. Move to other hosting if Mentis becomes a paid product.
