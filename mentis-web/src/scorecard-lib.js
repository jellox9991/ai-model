// Scorecard scoring rules: the JavaScript twin of eval/scorecard/scoring.py. Both must score every case in
// eval/scorecard/score_cases.json identically (checked by tests/unit.mjs and by pytest). Change both together.

export const CATEGORIES = ["knowledge", "math", "reasoning", "arabic", "real_use"];
export const CATEGORY_LABELS = { knowledge: "Knowledge", math: "Math", reasoning: "Reasoning", arabic: "Arabic", real_use: "Real use" };

const AR_DIGITS = "٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹";
const TASHKEEL = /[ً-ْٰـ]/g;
const THINK = /<think>[\s\S]*?(<\/think>|$)/g;
const CODE = /```[\s\S]*?(```|$)/g;

export function normalize(text) {
  let t = (text || "").normalize("NFKC").replace(THINK, "");
  t = t.replace(/[٠-٩۰-۹]/g, (d) => String(AR_DIGITS.indexOf(d) % 10));
  t = t.replace(TASHKEEL, "").replace(/٫/g, ".").replace(/[٬،]/g, ",").replace(/\r\n/g, "\n");
  return t.trim();
}

const stripMd = (t) => t.replace(/[*_`]/g, "");
const ANSWER_WORD = "(?:[Aa]nswer|ANSWER|[Ff]inal answer|الإجابة|الاجابة|الجواب|الإجابة الصحيحة|الخيار الصحيح)";

export function extractChoice(text) {
  const t = stripMd(normalize(text));
  let m = t.match(new RegExp(ANSWER_WORD + "\\s*(?:is|هي|هو)?\\s*[:：]?\\s*(?:option\\s*)?\\(?([A-E])\\)?(?![A-Za-z])"));
  if (m) return m[1];
  m = t.match(/^\s*\(?([A-E])\)?(?:[.):،,\n]|\s*$|\s+[-–—])/);
  if (m) return m[1];
  m = t.match(/(?:[Oo]ption|[Cc]hoice|الخيار)\s*\(?([A-E])\)?(?![A-Za-z])/);
  if (m) return m[1];
  m = t.match(/(?:correct|right) (?:answer|option|choice) is\s*\(?([A-E])\)?(?![A-Za-z])/);
  return m ? m[1] : null;
}

const NUM = "-?\\d[\\d,]*(?:\\.\\d+)?|-?\\.\\d+";
const toFloat = (s) => { const v = Number(s.replace(/,/g, "")); return Number.isFinite(v) ? v : null; };

export function extractNumber(text) {
  const t = stripMd(normalize(text));
  const hits = [...t.matchAll(new RegExp(ANSWER_WORD + "\\s*(?:is|هي|هو)?\\s*[:：=]?\\s*[$€£]?\\s*(" + NUM + ")", "g"))];
  if (hits.length) return toFloat(hits[hits.length - 1][1]);
  const m = t.match(new RegExp("\\\\boxed\\{\\s*[$]?(" + NUM + ")"));
  if (m) return toFloat(m[1]);
  const nums = t.match(new RegExp(NUM, "g"));
  return nums ? toFloat(nums[nums.length - 1]) : null;
}

export function arabicRatio(text) {
  const t = text.replace(CODE, "");
  const ar = (t.match(/[؀-ۿ]/g) || []).length;
  const lat = (t.match(/[A-Za-z]/g) || []).length;
  return ar + lat ? ar / (ar + lat) : null;
}

export const wordCount = (t) => t.split(/\s+/).filter((w) => /[\p{L}\p{N}]/u.test(w)).length;
export const bulletCount = (t) => (t.match(/^\s*(?:[-*•–]|\d+[.)])\s+\S/gm) || []).length;
export const lineCount = (t) => t.split("\n").filter((l) => l.trim()).length;

export function findJson(text) {
  const t = text.trim().replace(/^```(?:json)?\s*|\s*```$/gi, "");
  const cands = [t, t.includes("{") ? t.slice(t.indexOf("{"), t.lastIndexOf("}") + 1) : ""];
  for (const c of cands) {
    if (!c) continue;
    try { const v = JSON.parse(c); if (v && typeof v === "object" && !Array.isArray(v)) return v; } catch { /* next */ }
  }
  return null;
}

const re = (p, t) => new RegExp(p, "im").test(t);

export function scoreItem(item, response) {
  const chk = item.check;
  const t = normalize(response);
  let checks = {};
  let extracted = null;
  if (chk.type === "choice") {
    extracted = extractChoice(t);
    checks.answer = extracted === chk.answer;
  } else if (chk.type === "number") {
    extracted = extractNumber(t);
    const want = Number(chk.answer);
    checks.answer = extracted !== null && Math.abs(extracted - want) <= 1e-6 * Math.max(1, Math.abs(want));
  } else if (chk.type === "rules") {
    (chk.expect_all || []).forEach((p, i) => { checks[`expect_all[${i}]`] = re(p, t); });
    if (chk.expect_any?.length) checks.expect_any = chk.expect_any.some((p) => re(p, t));
    (chk.expect_none || []).forEach((p, i) => { checks[`expect_none[${i}]`] = !re(p, t); });
    if (chk.lang) { const r = arabicRatio(t); checks.lang = r !== null && (chk.lang === "ar" ? r > 0.5 : r < 0.5); }
    if ("max_words" in chk) checks.max_words = wordCount(t) <= chk.max_words;
    if ("min_words" in chk) checks.min_words = wordCount(t) >= chk.min_words;
    if ("bullets" in chk) checks.bullets = bulletCount(t) === chk.bullets;
    if ("lines" in chk) checks.lines = lineCount(t) === chk.lines;
    if ("json_keys" in chk) { const o = findJson(t); checks.json_keys = o !== null && chk.json_keys.every((k) => k in o); }
  } else {
    throw new Error(`unknown check type ${chk.type} in ${item.id}`);
  }
  if (!t) checks = Object.keys(checks).length ? Object.fromEntries(Object.keys(checks).map((k) => [k, false])) : { answer: false };
  const vals = Object.values(checks);
  const passed = vals.filter(Boolean).length;
  const score = vals.length ? Math.round((passed / vals.length) * 1e4) / 1e4 : 0;
  return { score, correct: passed === vals.length, checks, extracted };
}

const median = (xs) => {
  const v = xs.filter((x) => typeof x === "number" && Number.isFinite(x)).sort((a, b) => a - b);
  if (!v.length) return null;
  const mid = v.length >> 1;
  return Math.round((v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2) * 1000) / 1000;
};
const round1 = (x) => Math.round(x * 10) / 10;

export function summarize(items, scored) {
  const cats = {};
  items.forEach((it, i) => {
    const s = scored[i];
    const c = (cats[it.category] ||= { n: 0, correct: 0, sum: 0 });
    c.n++; c.correct += s.correct ? 1 : 0; c.sum += s.score || 0;
  });
  const out = {};
  for (const name of [...CATEGORIES, ...Object.keys(cats).filter((k) => !CATEGORIES.includes(k)).sort()]) {
    if (cats[name]) out[name] = { score: round1((100 * cats[name].sum) / cats[name].n), n: cats[name].n, correct: cats[name].correct };
  }
  const vals = Object.values(out);
  return {
    overall: vals.length ? round1(vals.reduce((a, v) => a + v.score, 0) / vals.length) : null,
    categories: out,
    speed: {
      ttft_p50_s: median(scored.map((s) => s.ttft_s)),
      tps_p50: median(scored.map((s) => s.gen_tps)),
      total_s: round1(scored.reduce((a, s) => a + (s.total_s || 0), 0)),
      errors: scored.filter((s) => s.error).length,
    },
    n: scored.length,
  };
}

// Pick the items for a run: all of them, or the first `perCategory` of each category ("quick" run).
export function pickItems(items, perCategory = 0) {
  if (!perCategory) return items;
  const seen = {};
  return items.filter((it) => (seen[it.category] = (seen[it.category] || 0) + 1) <= perCategory);
}
