// "Watch it think": shows the model writing token by token in Mentis Chat.
// While it streams: each new token fades in, tinted by how likely the model thought it was, with live
// speed stats and the top alternatives it weighed for the latest token. When it finishes, the answer is
// rendered normally and a "Token view" keeps every token; tapping one shows the alternatives for that step.

const L = {
  en: { first: "First token", speed: "Speed", tokens: "Tokens", sure: "Avg. certainty", tps: "tokens/s",
    cands: "Top choices for the next token", pick: "Tap a token to see what else the model considered.",
    view: "Token view", legend: "Tint shows certainty:", high: "sure", mid: "unsure", low: "guess",
    review: "Reviewing draft", noLp: "Probabilities aren't available for this model." },
  ar: { first: "أول رمز", speed: "السرعة", tokens: "الرموز", sure: "متوسط الثقة", tps: "رمز/ث",
    cands: "أعلى الخيارات للرمز التالي", pick: "اضغط على رمز لترى البدائل التي فكّر فيها النموذج.",
    view: "عرض الرموز", legend: "اللون يوضح الثقة:", high: "متأكد", mid: "متردد", low: "تخمين",
    review: "مراجعة المسودة", noLp: "الاحتمالات غير متاحة لهذا النموذج." },
};

const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pct = (p) => `${p >= 0.995 ? 100 : p < 0.01 ? "<1" : Math.round(p * 100)}%`;
export const band = (p) => (p == null ? "" : p >= 0.8 ? "hi" : p >= 0.4 ? "mid" : "lo");
// Make whitespace visible in a candidate chip: " the" reads as "·the", a newline as "↵".
export const showToken = (t) => esc(t).replace(/ /g, '<i class="sp">·</i>').replace(/\n/g, '<i class="sp">↵</i>').replace(/\t/g, '<i class="sp">⇥</i>') || '<i class="sp">∅</i>';

export class ThinkView {
  constructor(msg, lang = "en") {
    this.t = L[lang] || L.en;
    this.msg = msg;
    msg.classList.add("m-watch");
    this.el = document.createElement("div");
    this.el.className = "m-think";
    this.el.innerHTML = `
      <div class="m-tstats" aria-live="off">
        <span><small>${this.t.first}</small><b data-k="first">…</b></span>
        <span><small>${this.t.speed}</small><b data-k="speed">…</b></span>
        <span><small>${this.t.tokens}</small><b data-k="tokens">0</b></span>
        <span><small>${this.t.sure}</small><b data-k="sure">…</b></span>
      </div>
      <div class="m-cands"><p class="m-cands-h">${this.t.cands}</p><ol></ol></div>`;
    msg.append(this.el);
    this.$ = (s) => this.el.querySelector(s);
  }

  start(label) {
    this.steps = []; this.chunks = []; this.t0 = performance.now(); this.firstAt = null; this.final = null; this.bubble = null;
    if (label === "review") this.$(".m-cands-h").textContent = `${this.t.review} · ${this.t.cands}`;
    this.set("first", "…"); this.set("speed", "…"); this.set("tokens", "0"); this.set("sure", "…");
  }

  set(k, v) { this.$(`[data-k="${k}"]`).textContent = v; }

  // One streamed chunk: its text plus the sampled tokens (usually one) with their probabilities.
  token(ev, bubble) {
    const now = performance.now();
    if (this.firstAt === null) {
      this.firstAt = now;
      this.set("first", `${((now - this.t0) / 1000).toFixed(2)} s`);
      bubble.innerHTML = ""; bubble.classList.add("m-live");
      this.bubble = bubble;
    }
    const lp = ev.lp || [];
    const p = lp.length ? Math.min(...lp.map((x) => x.p)) : null;
    this.chunks.push({ text: ev.text, lp, p });
    this.steps.push(...(lp.length ? lp : [{ token: ev.text, p: null, top: [] }]));
    bubble.querySelector(".tk.new")?.classList.remove("new");
    const span = document.createElement("span");
    span.className = `tk new ${band(p)}`;
    span.textContent = ev.text;
    bubble.append(span);
    if (lp.length) this.showCands(lp[lp.length - 1]);
    const n = this.steps.length;
    this.set("tokens", String(n));
    if (n > 1) this.set("speed", `${((n - 1) / ((now - this.firstAt) / 1000)).toFixed(1)} ${this.t.tps}`);
    this.updateSure();
  }

  updateSure() {
    const ps = this.steps.map((s) => s.p).filter((p) => p != null);
    this.set("sure", ps.length ? pct(ps.reduce((a, b) => a + b, 0) / ps.length) : "—");
  }

  usage(u) { this.final = u; }

  showCands(step) {
    const ol = this.$(".m-cands ol");
    if (!step?.top?.length) { ol.innerHTML = `<li class="muted">${this.t.noLp}</li>`; return; }
    ol.innerHTML = step.top.map((c) => `<li class="${c.token === step.token ? "pick" : ""}"><code>${showToken(c.token)}</code><span class="bar"><i style="width:${Math.max(2, c.p * 100).toFixed(1)}%"></i></span><em>${pct(c.p)}</em></li>`).join("");
  }

  // Called after the answer is rendered normally: keep the stats and add the inspectable token view.
  finish() {
    this.bubble?.classList.remove("m-live");
    const n = this.final?.completion_tokens || this.steps?.length || 0;
    this.set("tokens", String(n));
    const tps = this.final?.extra?.decode_tokens_per_s;
    if (tps) this.set("speed", `${tps.toFixed(1)} ${this.t.tps}`);
    if (this.firstAt === null) { this.el.remove(); this.msg.classList.remove("m-watch"); return; }
    const hasLp = this.steps.some((s) => s.p != null);
    const toks = this.chunks.map((c, i) => `<button type="button" class="tk ${band(c.p)}" data-i="${i}"${c.p != null ? ` title="${pct(c.p)}"` : ""}>${esc(c.text)}</button>`).join("");
    const det = document.createElement("details");
    det.className = "m-tview";
    det.innerHTML = `<summary>${this.t.view}</summary>${hasLp ? `<p class="m-legend">${this.t.legend} <span class="tk hi">${this.t.high}</span> <span class="tk mid">${this.t.mid}</span> <span class="tk lo">${this.t.low}</span></p>` : ""}<div class="m-tokens">${toks}</div>`;
    const cands = this.$(".m-cands");
    this.$(".m-cands-h").textContent = this.t.cands;
    cands.querySelector("ol").innerHTML = `<li class="muted">${hasLp ? this.t.pick : this.t.noLp}</li>`;
    det.append(cands);
    det.querySelector(".m-tokens").onclick = (e) => {
      const b = e.target.closest(".tk[data-i]");
      if (!b) return;
      det.querySelector(".tk.sel")?.classList.remove("sel");
      b.classList.add("sel");
      const c = this.chunks[+b.dataset.i];
      this.showCands(c.lp[0]);
    };
    this.el.append(det);
  }
}
