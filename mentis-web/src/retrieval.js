// FAQ retrieval: Arabic-aware normalization + BM25. Runs entirely in the browser.
const AR_DIACRITICS = /[ؐ-ًؚ-ٰٟۖ-ۭـ]/g;
const TOKEN = /[\p{L}\p{N}]+/gu;
const STOP = new Set(("a an the of to in on for and or is are was be do does did what how why when where which who " +
  "can could i you we it my your our this that with from by at as about me please " +
  "في من على الى إلى عن ما ماذا هل كيف لماذا متى اين أين هو هي هذا هذه ذلك التي الذي او أو و ثم مع لكم لنا انا أنا انت").split(" "));

export function normalize(text) {
  return (text || "").normalize("NFKC").toLowerCase()
    .replace(AR_DIACRITICS, "")
    .replace(/[إأآٱ]/g, "ا").replace(/ى/g, "ي").replace(/ة/g, "ه").replace(/ؤ/g, "و").replace(/ئ/g, "ي")
    // Arabic-Indic digits -> ASCII so "٣٠٠" matches "300"
    .replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660));
}

export function tokenize(text) {
  const out = [];
  for (let t of normalize(text).match(TOKEN) || []) {
    if (STOP.has(t) || t.length < 2) continue;
    if (/^[؀-ۿ]/.test(t)) t = t.replace(/^(وال|بال|كال|فال|لل|ال)(?=..)/, "");
    else if (t.length > 4 && t.endsWith("s") && !t.endsWith("ss")) t = t.slice(0, -1); // crude English plural
    out.push(t);
  }
  return out;
}

export function detectLang(text) {
  const ar = (text.match(/[؀-ۿ]/g) || []).length;
  const lat = (text.match(/[A-Za-z]/g) || []).length;
  return ar > lat ? "ar" : "en";
}

export class FaqIndex {
  constructor(faqs) {
    this.faqs = faqs;
    this.questions = faqs.map((f) => new Set(tokenize(f.q)));
    this.docs = faqs.map((f) => tokenize(`${f.q} ${f.q} ${f.a}`)); // question counted twice
    this.N = this.docs.length;
    this.avgdl = this.docs.reduce((s, d) => s + d.length, 0) / (this.N || 1) || 1;
    this.df = new Map();
    for (const d of this.docs) for (const t of new Set(d)) this.df.set(t, (this.df.get(t) || 0) + 1);
  }

  search(query, { k = 4, lang = null, minScore = 0.5 } = {}) {
    const q = new Set(tokenize(query));
    if (!q.size || !this.N) return [];
    const k1 = 1.5, b = 0.75;
    const scored = this.docs.map((d, i) => {
      const tf = new Map();
      for (const t of d) tf.set(t, (tf.get(t) || 0) + 1);
      let s = 0;
      for (const term of q) {
        const f = tf.get(term);
        if (!f) continue;
        const df = this.df.get(term);
        const idf = Math.log(1 + (this.N - df + 0.5) / (df + 0.5));
        s += idf * (f * (k1 + 1)) / (f + k1 * (1 - b + (b * d.length) / this.avgdl));
        if (this.questions[i].has(term)) s += 3 * idf; // favor matching FAQ titles over incidental mentions
      }
      const f = this.faqs[i];
      if (s > 0 && lang && f.lang && f.lang === lang) s *= 1.15; // prefer entries in the visitor's language
      return { faq: f, score: s };
    });
    return scored.filter((x) => x.score >= minScore).sort((a, b) => b.score - a.score).slice(0, k);
  }
}
