// Parse FAQ text pasted by a site owner.
// Blocks separated by blank lines. Each block: "Q:" / "A:" lines (Arabic "س:" / "ج:" also accepted),
// optional "URL:" (or "Source:" / "المصدر:") line. A JSON array of {q,a,url} is also accepted.
import { detectLang } from "./retrieval.js";

const Q = /^\s*(q|question|س|سؤال)\s*[:：]\s*/i;
const A = /^\s*(a|answer|ج|جواب|الجواب)\s*[:：]\s*/i;
const U = /^\s*(url|source|link|المصدر|الرابط)\s*[:：]\s*/i;

export function safeUrl(u, base) {
  if (!u) return null;
  try {
    const url = new URL(u.trim(), base || (typeof location !== "undefined" ? location.href : "https://example.invalid/"));
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch { return null; }
}

export function parseFaqs(text) {
  const warnings = [];
  const trimmed = (text || "").trim();
  if (!trimmed) return { faqs: [], warnings };
  if (trimmed.startsWith("[")) {
    try {
      const arr = JSON.parse(trimmed);
      return finish(arr.map((x) => ({ q: String(x.q || x.question || ""), a: String(x.a || x.answer || ""), url: x.url || null })), warnings);
    } catch (e) { warnings.push(`JSON could not be parsed: ${e.message}. Treating it as text.`); }
  }
  const out = [];
  trimmed.split(/\n\s*\n/).forEach((block, bi) => {
    let q = "", a = "", url = null, mode = null;
    for (const line of block.split("\n")) {
      if (Q.test(line)) { q = line.replace(Q, ""); mode = "q"; }
      else if (A.test(line)) { a = line.replace(A, ""); mode = "a"; }
      else if (U.test(line)) { url = line.replace(U, "").trim(); mode = null; }
      else if (mode === "q") q += " " + line.trim();
      else if (mode === "a") a += "\n" + line.trim();
      else if (line.trim()) { mode = "a"; a += (a ? "\n" : "") + line.trim(); }
    }
    if (!q.trim() || !a.trim()) { warnings.push(`Block ${bi + 1} skipped: it needs both a "Q:" and an "A:" line.`); return; }
    out.push({ q: q.trim(), a: a.trim(), url });
  });
  return finish(out, warnings);
}

function finish(items, warnings) {
  const faqs = [];
  items.forEach((f, i) => {
    if (!f.q || !f.a) return;
    let url = null;
    if (f.url) {
      url = safeUrl(f.url);
      if (!url) warnings.push(`FAQ ${i + 1}: link "${f.url}" ignored (only http/https links are allowed).`);
    }
    faqs.push({ id: `faq-${i + 1}`, q: f.q, a: f.a, url: f.url && url ? f.url.trim() : null, lang: detectLang(f.q + " " + f.a) });
  });
  return { faqs, warnings };
}

export function faqsToText(faqs) {
  return faqs.map((f) => `Q: ${f.q}\nA: ${f.a}${f.url ? `\nURL: ${f.url}` : ""}`).join("\n\n");
}
