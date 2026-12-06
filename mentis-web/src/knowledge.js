// Knowledge = FAQ entries + website pages / documents, compiled into retrievable entries {q, a, url, lang, kind}.
import { parseFaqs, safeUrl } from "./faq-parse.js";
import { detectLang } from "./retrieval.js";

const MAX = 900;

export function chunkDocument(doc) {
  const title = (doc.title || "Document").trim();
  const text = (doc.text || "").replace(/\r/g, "").trim();
  if (!text) return [];
  // split on markdown headings; otherwise on blank lines
  const sections = [];
  let cur = { head: "", body: [] };
  for (const line of text.split("\n")) {
    const m = line.match(/^#{1,4}\s+(.*)/);
    if (m) { if (cur.body.join("").trim()) sections.push(cur); cur = { head: m[1].trim(), body: [] }; }
    else cur.body.push(line);
  }
  if (cur.body.join("").trim()) sections.push(cur);
  const out = [];
  for (const s of sections) {
    let buf = "";
    const flush = () => { if (buf.trim()) out.push({ head: s.head, text: buf.trim() }); buf = ""; };
    for (const para of s.body.join("\n").split(/\n\s*\n/)) {
      if (buf && (buf.length + para.length) > MAX) flush();
      buf += (buf ? "\n\n" : "") + para.trim();
      while (buf.length > MAX * 1.5) { out.push({ head: s.head, text: buf.slice(0, MAX) }); buf = buf.slice(MAX); }
    }
    flush();
  }
  const url = doc.url && safeUrl(doc.url) ? doc.url.trim() : null;
  return out.map((c, i) => ({ id: `${slugish(title)}-${i + 1}`, q: c.head ? `${title} — ${c.head}` : title, a: c.text, url, lang: detectLang(c.text), kind: "doc" }));
}

export function compileKnowledge({ faq_text = "", documents = [] } = {}) {
  const { faqs, warnings } = parseFaqs(faq_text);
  const entries = faqs.map((f) => ({ ...f, kind: "faq" }));
  for (const d of documents) {
    const chunks = chunkDocument(d);
    if (!chunks.length && (d.title || d.text)) warnings.push(`"${d.title || "Untitled"}" has no text.`);
    if (d.url && !safeUrl(d.url)) warnings.push(`"${d.title}": link ignored (only http/https or relative links).`);
    entries.push(...chunks);
  }
  return { entries, warnings };
}

export function knowledgeText(entries) { return entries.map((e) => `${e.q}\n${e.a}`).join("\n"); }

const slugish = (s) => s.toLowerCase().replace(/[^a-z0-9؀-ۿ]+/g, "-").replace(/^-|-$/g, "").slice(0, 30) || "doc";
