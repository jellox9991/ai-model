// Shared chat component used by the widget and by the owner's preview.
import { PRODUCT } from "./brand.js";
import { FaqIndex, detectLang } from "./retrieval.js";
import { safeUrl } from "./faq-parse.js";
import { buildSystemPrompt, scopeOf } from "./prompts.js";
import { ThinkView } from "./think-view.js";
import { WebLLMEngine, MockEngine, detectSupport, pickModelId, modelInfo, UNSUPPORTED_TEXT, DEFAULT_MODEL } from "./engine.js";

const T = {
  en: {
    placeholder: "Ask a question…", send: "Send", stop: "Stop", activity: "Activity", load: "Load AI model",
    loadNote: (mb) => `Runs on your device. The first answer downloads the model once (needs about ${mb} MB of GPU memory); later visits use the browser cache.`,
    unsupported: "On-device AI isn't available here", fallback: "If this assistant has website content, I'll still show the closest matching answers without AI.",
    sources: "Sources", related: "Related", noMatch: "I couldn't find this in the site's content, and the AI model can't run on this device.", faqOnly: "Closest answers from the site's content (no AI on this device):",
    stopped: "(stopped)", device: "Device", download: "Model download", loading: "Model loading", ready: "Ready", streaming: "Response",
    sourcesUsed: "Sources used", waiting: "waiting", checking: "checking…", none: "none", error: "Error",
    demo: "Sample assistant — demo content, not real business information.",
  },
  ar: {
    placeholder: "اكتب سؤالك…", send: "إرسال", stop: "إيقاف", activity: "النشاط", load: "تحميل نموذج الذكاء",
    loadNote: (mb) => `يعمل على جهازك. أول إجابة تُنزّل النموذج مرة واحدة (يحتاج نحو ${mb} ميغابايت من ذاكرة الرسوميات)، والزيارات اللاحقة تستخدم ذاكرة المتصفح.`,
    unsupported: "الذكاء على الجهاز غير متاح هنا", fallback: "إن كان لهذا المساعد محتوى من الموقع، سأعرض أقرب الإجابات بدون ذكاء اصطناعي.",
    sources: "المصادر", related: "أسئلة ذات صلة", noMatch: "لم أجد هذا في محتوى الموقع، ولا يمكن تشغيل نموذج الذكاء على هذا الجهاز.", faqOnly: "أقرب الإجابات من الأسئلة الشائعة (بدون ذكاء على هذا الجهاز):",
    stopped: "(أُوقف)", device: "الجهاز", download: "تنزيل النموذج", loading: "تهيئة النموذج", ready: "جاهز", streaming: "الإجابة",
    sourcesUsed: "المصادر المستخدمة", waiting: "بانتظار", checking: "جارٍ الفحص…", none: "لا يوجد", error: "خطأ",
    demo: "مساعد تجريبي — محتوى نموذجي وليس معلومات حقيقية لأي نشاط تجاري.",
  },
};

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const h = (tag, attrs = {}, html = "") => { const e = document.createElement(tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); e.innerHTML = html; return e; };
const now = () => new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });

export { buildSystemPrompt };

export function renderAnswer(text, hits) {
  let html = esc(text.trim());
  html = html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  html = html.split("\n").map((l) => /^\s*[-•*]\s+/.test(l) ? `<li>${l.replace(/^\s*[-•*]\s+/, "")}</li>` : l).join("\n")
    .replace(/(<li>[\s\S]*?<\/li>)(?!\n<li>)/g, "$1").replace(/((?:<li>.*<\/li>\n?)+)/g, "<ul>$1</ul>");
  html = html.replace(/\n(?!<\/?(ul|li))/g, "<br>");
  html = html.replace(/\[(\d+)\]/g, (m, n) => {
    const hit = hits[+n - 1];
    if (!hit) return m;
    const url = hit.faq.url ? safeUrl(hit.faq.url) : null;
    return url ? `<a class="cite" href="${esc(url)}" target="_blank" rel="noopener noreferrer" title="${esc(hit.faq.q)}">[${n}]</a>` : `<span class="cite" title="${esc(hit.faq.q)}">[${n}]</span>`;
  });
  return html;
}

export class MentisChat {
  constructor(root, config, { mock = false, panelOpen = true, lang = null, onEvent = null, research = () => false, watch = () => false } = {}) {
    this.root = root; this.config = config; this.mock = mock; this.onEvent = onEvent; this.research = research; this.watch = watch;
    this.lang = lang || config.site?.default_lang || (navigator.language?.startsWith("ar") ? "ar" : "en");
    this.index = new FaqIndex(config.faqs || []);
    this.engine = mock ? new MockEngine() : new WebLLMEngine();
    this.history = []; this.busy = false; this.loaded = false; this.support = null;
    this.render(panelOpen);
    this.deviceReady = this.checkDevice();
  }

  t(k, ...a) { const v = T[this.lang][k]; return typeof v === "function" ? v(...a) : v; }

  render(panelOpen) {
    const c = this.config, name = esc(c.assistant?.name || PRODUCT);
    this.root.innerHTML = "";
    this.root.classList.add("mentis");
    this.root.dir = this.lang === "ar" ? "rtl" : "ltr";
    this.root.lang = this.lang;
    this.root.innerHTML = `
      <header class="m-head"><div class="m-title"><span class="m-logo" aria-hidden="true"></span><div><strong>${name}</strong><small>${esc(c.site?.name || "")}</small></div></div>
        <div class="m-actions"><button class="m-lang" type="button" aria-label="Language">${this.lang === "ar" ? "EN" : "ع"}</button>
        <button class="m-toggle" type="button" aria-expanded="${panelOpen}">${this.t("activity")}</button></div></header>
      ${c.demo ? `<div class="m-demo">${this.t("demo")}</div>` : ""}
      <div class="m-body"><div class="m-chat"><div class="m-log" role="log" aria-live="polite"></div>
        <form class="m-form"><textarea rows="1" placeholder="${this.t("placeholder")}" aria-label="${this.t("placeholder")}"></textarea>
        <button class="m-send" type="submit">${this.t("send")}</button><button class="m-stop" type="button" hidden>${this.t("stop")}</button></form></div>
        <aside class="m-panel" ${panelOpen ? "" : "hidden"} aria-label="${this.t("activity")}">
          <ol class="m-steps">
            <li data-step="device"><span class="dot"></span><b>${this.t("device")}</b><em>${this.t("checking")}</em></li>
            <li data-step="download"><span class="dot"></span><b>${this.t("download")}</b><em>${this.t("waiting")}</em><progress max="1" value="0"></progress></li>
            <li data-step="loading"><span class="dot"></span><b>${this.t("loading")}</b><em>${this.t("waiting")}</em></li>
            <li data-step="streaming"><span class="dot"></span><b>${this.t("streaming")}</b><em>${this.t("waiting")}</em></li>
          </ol>
          <h4>${this.t("sourcesUsed")}</h4><ul class="m-sources"><li class="muted">${this.t("none")}</li></ul>
          <h4>Log</h4><ul class="m-events"></ul>
        </aside></div>`;
    const $ = (s) => this.root.querySelector(s);
    this.el = { log: $(".m-log"), form: $(".m-form"), input: $("textarea"), send: $(".m-send"), stop: $(".m-stop"), panel: $(".m-panel"), sources: $(".m-sources"), events: $(".m-events") };
    $(".m-toggle").onclick = (e) => { this.el.panel.hidden = !this.el.panel.hidden; e.target.setAttribute("aria-expanded", !this.el.panel.hidden); };
    $(".m-lang").onclick = () => { if (this.busy || this.loading) return; this.lang = this.lang === "ar" ? "en" : "ar"; const msgs = this.el.log.innerHTML; this.render(!this.el.panel.hidden); this.el.log.innerHTML = msgs; this.greetCard = this.el.log.querySelector(".m-greet"); this.el.log.querySelector(".m-loadbox")?.remove(); this.el.log.querySelector(".m-unsupported")?.remove(); this.applySupport(); };
    this.el.form.onsubmit = (e) => { e.preventDefault(); this.ask(this.el.input.value); };
    this.el.input.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); this.ask(this.el.input.value); } };
    this.el.input.oninput = () => { this.el.input.dir = detectLang(this.el.input.value) === "ar" ? "rtl" : "auto"; };
    this.el.stop.onclick = () => { this.engine.stop(); this.event("Stop requested"); };
    if (!this.el.log.children.length) this.greet();
  }

  greet() {
    const g = this.config.assistant?.greeting?.[this.lang] || (this.lang === "ar" ? "مرحباً! اسألني عن خدماتنا." : "Hi! Ask me about our services.");
    const card = this.addMsg("bot", esc(g));
    card.classList.add("m-greet");
    this.greetCard = card;
  }

  event(text, cls = "") {
    const li = h("li", { class: cls }, `<time>${now()}</time> ${esc(text)}`);
    this.el.events.prepend(li);
    while (this.el.events.children.length > 60) this.el.events.lastChild.remove();
    this.onEvent?.(text);
  }

  step(name, state, text, progress) {
    const li = this.root.querySelector(`[data-step="${name}"]`);
    if (!li) return;
    li.dataset.state = state;
    if (text != null) li.querySelector("em").textContent = text;
    if (progress != null) li.querySelector("progress").value = progress;
  }

  async checkDevice() {
    if (this.mock) { this.support = { ok: true, f16: true, adapter: "mock adapter" }; }
    else this.support = await detectSupport();
    this.event(this.support.ok ? `WebGPU OK${this.support.adapter ? ` (${this.support.adapter})` : ""}, shader-f16: ${this.support.f16 ? "yes" : "no"}` : `WebGPU unavailable: ${this.support.reason}`, this.support.ok ? "" : "warn");
    this.applySupport();
  }

  applySupport() {
    const s = this.support;
    if (!s) return;
    this.modelId = pickModelId(this.config.assistant?.model || DEFAULT_MODEL, s);
    const mb = modelInfo(this.modelId)?.vramMB || "1500";
    if (s.ok) {
      this.step("device", "done", s.adapter || "WebGPU");
      if (this.loaded) { this.step("download", "done", "100%", 1); this.step("loading", "done", this.t("ready")); }
      else if (this.greetCard && !this.greetCard.querySelector(".m-loadbtn")) {
        const box = h("div", { class: "m-loadbox" }, `<button type="button" class="m-loadbtn">${this.t("load")}</button><small>${esc(this.t("loadNote", mb))} <code>${esc(this.modelId)}</code></small>`);
        box.querySelector("button").onclick = () => this.loadModel();
        this.greetCard.append(box);
      }
    } else {
      this.step("device", "error", this.t("unsupported"));
      this.step("download", "skip", "—"); this.step("loading", "skip", "—");
      if (!this.root.querySelector(".m-unsupported")) {
        const n = h("div", { class: "m-unsupported", role: "note" }, `<strong>${this.t("unsupported")}</strong><p>${esc(UNSUPPORTED_TEXT[s.reason] || s.reason)}</p><p>${this.t("fallback")}</p>`);
        this.el.log.prepend(n);
      }
    }
  }

  async loadModel() {
    if (this.loaded) return true;
    if (this.loading) return this.loading;
    this.root.querySelector(".m-loadbox")?.remove();
    this.loading = (async () => {
      const t0 = performance.now();
      this.step("download", "active", "0%", 0);
      this.event(`Loading ${this.modelId}`);
      let lastPct = -1, phase = "download";
      try {
        await this.engine.load(this.modelId, ({ progress, text }) => {
          const pct = Math.round((progress || 0) * 100);
          const isFetch = /fetch|download|cache/i.test(text || "");
          if (isFetch && phase === "download") this.step("download", "active", `${pct}%`, progress);
          else { if (phase === "download") { phase = "loading"; this.step("download", "done", "100%", 1); } this.step("loading", "active", (text || "").replace(/\s*\(mock\)/, "").slice(0, 70)); }
          if (pct !== lastPct && pct % 10 === 0) { this.event(text || `${pct}%`); lastPct = pct; }
        });
        this.loaded = true;
        this.step("download", "done", "100%", 1);
        this.step("loading", "done", `${this.t("ready")} · ${((performance.now() - t0) / 1000).toFixed(1)} s`);
        this.event(`Model ready in ${((performance.now() - t0) / 1000).toFixed(1)} s`);
        return true;
      } catch (e) {
        this.step(phase, "error", `${this.t("error")}: ${String(e.message || e).slice(0, 80)}`);
        this.event(`Model failed to load: ${e.message || e}`, "warn");
        this.addMsg("bot", `<p class="m-err">${esc(this.t("error"))}: ${esc(e.message || e)}</p><p>${this.t("fallback")}</p>`);
        this.applySupport();
        return false;
      } finally { this.loading = null; }
    })();
    return this.loading;
  }

  addMsg(who, html) {
    const m = h("div", { class: `m-msg m-${who}` }, `<div class="m-bubble">${html}</div>`);
    this.el.log.append(m);
    this.el.log.scrollTop = this.el.log.scrollHeight;
    return m;
  }

  showSources(hits) {
    this.el.sources.innerHTML = hits.length ? "" : `<li class="muted">${this.t("none")}</li>`;
    for (const x of hits) {
      const url = x.faq.url ? safeUrl(x.faq.url) : null;
      this.el.sources.append(h("li", {}, `${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(x.faq.q)}</a>` : esc(x.faq.q)} <small>score ${x.score.toFixed(2)}</small>`));
    }
  }

  sourceList(hits, cited) {
    const used = cited.size ? hits.filter((_, i) => cited.has(i + 1)) : hits.slice(0, 2);
    if (!used.length) return "";
    const items = used.map((x) => { const url = x.faq.url ? safeUrl(x.faq.url) : null; return `<li>${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(x.faq.q)}</a>` : esc(x.faq.q)}</li>`; }).join("");
    return `<div class="m-src"><span>${cited.size ? this.t("sources") : this.t("related")}</span><ul>${items}</ul></div>`;
  }

  async ask(text) {
    text = (text || "").trim();
    if (!text || this.busy) return;
    this.busy = true;
    this.el.input.value = "";
    const qlang = detectLang(text);
    const u = this.addMsg("user", esc(text));
    u.dir = qlang === "ar" ? "rtl" : "ltr";
    const hits = this.index.search(text, { k: 4, lang: qlang });
    this.showSources(hits);
    this.event(`Retrieved ${hits.length} FAQ entr${hits.length === 1 ? "y" : "ies"}${hits.length ? `: ${hits.map((x) => `"${x.faq.q.slice(0, 40)}"`).join(", ")}` : ""}`);
    try {
      await this.deviceReady;
      if (!this.support?.ok) return this.answerWithoutAI(hits, qlang);
      if (!(await this.loadModel())) return this.answerWithoutAI(hits, qlang);
      await this.generate(text, hits, qlang);
    } finally { this.busy = false; this.el.send.hidden = false; this.el.stop.hidden = true; }
  }

  // Headless single-turn answer used by the Builder's test run (no chat history, nothing rendered).
  async answerFor(question) {
    await this.deviceReady;
    const qlang = detectLang(question);
    const hits = this.index.search(question, { k: 4, lang: qlang });
    if (!this.support?.ok || !(await this.loadModel())) return { text: "", hits, noModel: true };
    const messages = [{ role: "system", content: buildSystemPrompt(this.config, hits) }, { role: "user", content: question }];
    let text = "";
    for await (const ev of this.engine.stream(messages, { maxTokens: 400 })) if (ev.type === "token") text += ev.text;
    return { text, hits };
  }

  answerWithoutAI(hits, qlang) {
    const L = T[qlang];
    if (!hits.length) { this.addMsg("bot", esc(L.noMatch)); return; }
    const html = `<p>${L.faqOnly}</p>` + hits.slice(0, 3).map((x) => {
      const url = x.faq.url ? safeUrl(x.faq.url) : null;
      return `<details open><summary>${esc(x.faq.q)}</summary><p>${esc(x.faq.a).replace(/\n/g, "<br>")}</p>${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${L.sources} ↗</a>` : ""}</details>`;
    }).join("");
    const m = this.addMsg("bot", html);
    m.dir = qlang === "ar" ? "rtl" : "ltr";
    this.event("Answered from FAQ text only (no model)");
  }

  async generate(text, hits, qlang) {
    const messages = [{ role: "system", content: buildSystemPrompt(this.config, hits) }, ...this.history.slice(scopeOf(this.config) === "general" ? -10 : -4), { role: "user", content: text }];
    const bot = this.addMsg("bot", `<span class="m-typing" aria-label="typing"><i></i><i></i><i></i></span>`);
    bot.dir = qlang === "ar" ? "rtl" : "ltr";
    const bubble = bot.querySelector(".m-bubble");
    this.el.send.hidden = true; this.el.stop.hidden = false;
    const research = this.research();
    const t0 = performance.now(); let first = null, out = "", ntok = 0, usage = null, error = null;
    let draft = "";
    // "Watch it think": tokens appear one by one, tinted by how sure the model was, with live speed and the
    // top alternatives it considered for each token. Off unless the page turns it on.
    const think = this.watch() ? new ThinkView(bot, this.lang) : null;
    this.step("streaming", "active", "…");
    this.event("Generating answer");
    try {
      const streamPass = async (input, maxTokens, label = "") => {
        if (think) think.start(label);
        for await (const ev of this.engine.stream(input, { maxTokens, logprobs: !!think })) {
          if (ev.type === "usage") { usage = ev.usage; think?.usage(ev.usage); continue; }
          if (first === null) { first = performance.now(); this.event(`First token after ${((first - t0) / 1000).toFixed(2)} s`); }
          out += ev.text; ntok++;
          if (think) think.token(ev, bubble); else bubble.innerHTML = renderAnswer(out, hits);
          this.step("streaming", "active", `${ntok} chunks`);
          this.el.log.scrollTop = this.el.log.scrollHeight;
        }
      };
      await streamPass(messages, scopeOf(this.config) === "general" ? 900 : 450);
      if (research && out.trim() && !this.engine.stopped) {
        draft = out;
        out = "";
        usage = null;
        ntok = 0;
        this.event("Reviewing the draft for unsupported steps and counterexamples");
        this.step("streaming", "active", "Reviewing draft…");
        await streamPass([...messages, { role: "assistant", content: draft }, {
          role: "user",
          content: "Review your draft for incorrect assumptions, arithmetic, unsupported claims, and missing proof steps. Give a corrected standalone answer in the original user's language. Include the decisive check or remaining uncertainty. Do not claim external verification or invent sources.",
        }], 900, "review");
      }
    } catch (e) {
      this.event(`Generation error: ${e.message || e}`, "warn");
      error = `${this.t("error")}: ${e.message || e}`;
    }
    const total = (performance.now() - t0) / 1000;
    const stopped = this.engine.stopped || false;
    if (draft && (stopped || error || !out.trim())) out = draft;
    const toks = usage?.completion_tokens || ntok;
    this.step("streaming", "done", `${total.toFixed(1)} s`);
    this.event(`${stopped ? "Stopped" : "Finished"} in ${total.toFixed(1)} s · ${toks} tokens in the last pass`);
    const cited = new Set([...out.matchAll(/\[(\d+)\]/g)].map((m) => +m[1]).filter((n) => n >= 1 && n <= hits.length));
    bubble.innerHTML = renderAnswer(out || this.t("stopped"), hits) + this.sourceList(hits, cited);
    think?.finish(total);
    if (error) {
      this.step("streaming", "error", this.t("error"));
      bubble.append(h("p", { class: "m-err" }, esc(error)));
    } else if (out && !stopped) {
      this.history.push({ role: "user", content: text }, { role: "assistant", content: out });
    }
  }
}
