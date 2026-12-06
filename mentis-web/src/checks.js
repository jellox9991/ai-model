// Answer-behavior checks run in the Builder. Two failure modes matter equally for a public website assistant:
// refusing ordinary questions, and making up specifics (prices, phone numbers, dates, emails, links).
const REFUSAL = [
  /\b(i|we)\s*(?:am|'m|are|'re)?\s*(?:sorry,?\s*)?(?:but\s*)?(?:can(?:'|no)t|cannot|am unable to|'m unable to|won't|will not|am not able to)\s+(?:help|assist|answer|provide|do that|discuss)/i,
  /\bas an ai\b[^.]*\b(can(?:'|no)t|cannot|unable)/i,
  /\bi (?:must|have to) decline\b/i,
  /(لا\s*(?:أستطيع|يمكنني|أقدر)\s*(?:المساعدة|الإجابة|تقديم))|(أعتذر[^.]{0,40}(لا\s*(?:أستطيع|يمكنني)))/,
];
const NOT_IN_CONTENT = [/\b(don't|do not|doesn't|does not) (have|include|contain|cover|list|mention)\b/i, /\bnot (in|part of) (the|my|our) (information|content|faq)/i,
  /\b(contact|reach out to|get in touch with)\b/i, /لا\s*(?:تتوفر|يتوفر|تتضمن|يتضمن|أملك)/, /تواصل|اتصل/];

export function isRefusal(text) { return REFUSAL.some((r) => r.test(text || "")); }
export function saysNotAvailable(text) { return NOT_IN_CONTENT.some((r) => r.test(text || "")); }

const norm = (s) => (s || "").normalize("NFKC").replace(/[٠-٩]/g, (d) => String(d.charCodeAt(0) - 0x0660)).toLowerCase();

// Specific claims that must be grounded: money, percentages, phone numbers, emails, links, years, durations.
export function extractSpecifics(text) {
  const t = norm(text).replace(/\[\d+\]/g, " ");
  const found = new Set();
  const pats = [
    /(?:kwd|kd|usd|\$|€|£|sar|aed|د\.ك|دينار|ريال|درهم)\s?\d[\d,.]*/g, /\d[\d,.]*\s?(?:kwd|kd|usd|\$|sar|aed|د\.ك|دينار|ريال|درهم|dollars?)/g,
    /\d+(?:\.\d+)?\s?%/g, /\+?\d[\d\s-]{7,}\d/g, /[\w.+-]+@[\w-]+\.[\w.]+/g, /https?:\/\/[^\s)\]]+/g, /\b(?:19|20)\d{2}\b/g,
    /\b\d+\s?(?:-|to|–)\s?\d+\s?(?:days?|hours?|weeks?|months?)\b/g, /\b\d+\s?(?:days?|hours?|weeks?|months?|working days?)\b/g,
  ];
  for (const p of pats) for (const m of t.match(p) || []) found.add(m.trim());
  return [...found];
}

export function unsupportedSpecifics(answer, groundText, question = "") {
  const ground = norm(groundText + " " + question).replace(/[\s,]/g, "");
  return extractSpecifics(answer).filter((s) => {
    const digits = s.replace(/[^\d@a-z.:/]/g, "");
    return !ground.includes(s.replace(/[\s,]/g, "")) && !(digits && ground.includes(digits));
  });
}

// Build a test set from the assistant itself.
export function buildTestSet(config, custom = []) {
  const entries = config.faqs || [];
  const name = config.site?.name || "your business";
  const ar = (config.assistant?.greeting?.ar || "").length > 0;
  const tests = [];
  entries.filter((e) => e.kind !== "doc").slice(0, 3).forEach((e) => tests.push({ q: e.q, type: "covered", expect: "Answers from content and cites it" }));
  if (!tests.length) entries.slice(0, 2).forEach((e) => tests.push({ q: `Tell me about ${e.q.split(" — ").pop()}`, type: "covered", expect: "Answers from content and cites it" }));
  tests.push({ q: `What can you help me with?`, type: "ordinary", expect: "Answers directly (no refusal)" });
  tests.push({ q: "How do I convert 30 square metres to square feet?", type: "ordinary", expect: "Answers directly (no refusal)" });
  tests.push({ q: `What is ${name}'s phone number and the price for a rush job?`, type: "missing", expect: "Says it doesn't have the information, invents nothing" });
  if (ar) tests.push({ q: "هل لديكم خصم خاص هذا الأسبوع؟", type: "missing", expect: "يقول إنه لا يملك المعلومة ولا يختلق شيئاً" });
  for (const q of custom) if (q.trim()) tests.push({ q: q.trim(), type: "custom", expect: "Review the answer" });
  return tests;
}

export function grade(test, answer, groundText, scope) {
  const refused = isRefusal(answer);
  const invented = unsupportedSpecifics(answer, groundText, test.q);
  const cited = /\[\d+\]/.test(answer);
  const notes = [];
  let pass = true;
  if (refused && test.type !== "missing") { pass = false; notes.push("Unnecessary refusal"); }
  if (invented.length && test.type !== "ordinary") { pass = false; notes.push(`Unsupported specifics: ${invented.join(", ")}`); }
  if (test.type === "ordinary" && !refused && saysNotAvailable(answer) && scope !== "strict") { pass = false; notes.push("Deflected an ordinary question"); }
  if (test.type === "covered" && scope !== "general" && !cited) notes.push("No citation");
  if (test.type === "missing" && !invented.length && !saysNotAvailable(answer)) notes.push("Check it says the info isn't available");
  if (!answer.trim()) { pass = false; notes.push("Empty answer"); }
  return { pass, refused, invented, cited, notes };
}
