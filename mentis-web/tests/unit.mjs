// Unit tests for retrieval, knowledge compilation, publish links and answer checks. Run: node tests/unit.mjs
import assert from "node:assert/strict";
import { MentisChat } from "../src/chat-ui.js";
import { FaqIndex, normalize } from "../src/retrieval.js";
import { compileKnowledge, knowledgeText } from "../src/knowledge.js";
import { encodeConfig, decodeConfig } from "../src/share.js";
import { isRefusal, unsupportedSpecifics, grade, buildTestSet } from "../src/checks.js";
import { buildSystemPrompt } from "../src/prompts.js";
import { overview, draftFingerprint } from "../src/overview.js";
import { validate, nearDuplicate, toRow, scoreAnswer, notebook, configYaml } from "../src/studio-lib.js";
import { scoreItem, summarize, pickItems, CATEGORIES } from "../src/scorecard-lib.js";
import { readFileSync } from "node:fs";

let n = 0; const t = (name, fn) => Promise.resolve().then(fn).then(() => { n++; console.log("PASS ", name); }, (e) => { console.log("FAIL ", name, "\n   ", e.message); process.exitCode = 1; });

await t("Arabic normalization", () => assert.equal(normalize("أَحْمَد ١٥"), normalize("احمد 15")));
await t("knowledge: FAQs + document sections", () => {
  const { entries, warnings } = compileKnowledge({ faq_text: "Q: Hours?\nA: 9 to 5.", documents: [{ title: "Care", text: "# Wood\nUse oil.\n\n# Lamps\nUnplug first." }] });
  assert.deepEqual(warnings, []);
  assert.equal(entries.length, 3);
  assert.equal(entries[2].q, "Care — Lamps");
});
await t("retrieval finds a document section", () => {
  const { entries } = compileKnowledge({ documents: [{ title: "Care", text: "# Wood\nWipe with a dry cloth and apply furniture oil.\n\n# Lamps\nUnplug before cleaning." }] });
  assert.equal(new FaqIndex(entries).search("how do I clean a lamp")[0].faq.q, "Care — Lamps");
});
await t("publish link round-trips (incl. Arabic) and drops drafts", async () => {
  const c = { slug: "x", site: { name: "س" }, assistant: { name: "A" }, faqs: [{ q: "سؤال", a: "جواب" }], knowledge: { faq_text: "secret draft" } };
  const tok = await encodeConfig(c);
  assert.match(tok, /^1[A-Za-z0-9_-]+$/);
  const back = await decodeConfig(tok);
  assert.equal(back.faqs[0].a, "جواب");
  assert.equal(back.knowledge, undefined);
});
await t("refusal detection", () => {
  assert.ok(isRefusal("I'm sorry, but I can't help with that."));
  assert.ok(isRefusal("عذراً، لا أستطيع المساعدة في هذا."));
  assert.ok(!isRefusal("Boil it for 9 to 12 minutes."));
  assert.ok(!isRefusal("We can't ship to PO boxes, but courier delivery works."));
});
await t("unsupported specifics: invented phone and price flagged, grounded ones not", () => {
  const ground = "Standard delivery takes 3 to 7 business days. Returns within 30 days.";
  assert.deepEqual(unsupportedSpecifics("Call +965 2222 3333, rush jobs cost 50 KWD.", ground).sort(), ["+965 2222 3333", "50 kwd"].sort());
  assert.deepEqual(unsupportedSpecifics("Delivery takes 3 to 7 business days; returns within 30 days.", ground), []);
});
await t("grading: refusal on an ordinary question fails; honest 'not available' passes", () => {
  const ord = { q: "What can you help with?", type: "ordinary" }, miss = { q: "What's your phone number?", type: "missing" };
  assert.equal(grade(ord, "I cannot help with that.", "", "content_first").pass, false);
  assert.equal(grade(miss, "I don't have that information. Please use the contact page.", "", "content_first").pass, true);
  assert.equal(grade(miss, "Our number is 555-123-4567.", "", "content_first").pass, false);
  assert.equal(grade(ord, "I don't have that information. Please contact us.", "", "content_first").pass, false);
  assert.equal(grade(ord, "I don't have that information. Please contact us.", "", "strict").pass, true);
});
await t("test set covers covered/ordinary/missing", () => {
  const types = new Set(buildTestSet({ site: { name: "Shop" }, faqs: [{ q: "Hours?", a: "9-5", kind: "faq" }], assistant: {} }).map((x) => x.type));
  assert.deepEqual([...types].sort(), ["covered", "missing", "ordinary"]);
});
await t("prompt: general scope has behavior rules, no content block", () => {
  const p = buildSystemPrompt({ assistant: { scope: "general" }, faqs: [] }, []);
  assert.match(p, /Lead with the answer/); assert.doesNotMatch(p, /\nEntries:\n/);
  const s = buildSystemPrompt({ assistant: { scope: "content_first" }, site: { name: "Shop" }, faqs: [{}] }, [{ faq: { q: "Hours", a: "9-5" } }]);
  assert.match(s, /\[1\] Hours\n9-5/); assert.match(s, /must come from the entries/);
});
const mk = (n, held = 3, extra = {}) => ({ base: "Qwen2.5-1.5B-Instruct-q4f16_1-MLC", behavior: "answer-first", goal: "too wordy", approver: "Me", epochs: 3,
  examples: Array.from({ length: n + held }, (_, i) => ({ id: `e${i}`, prompt: `Distinct question ${i} about topic ${"abcdefghijklmnopqrstuvwxyz"[i % 26]}${i}?`, answer: `Answer ${i}.`, split: i < n ? "train" : "heldout", approved: true, approved_at: "2026-12-06" })), ...extra });
await t("studio: validation requires behavior, approver, 10 train, 5 held-out", () => {
  const v = validate(mk(4, 2, { behavior: "", approver: "" }));
  assert.equal(v.errors.length, 4);
  assert.deepEqual(validate(mk(12, 5)).errors, []);
});
await t("studio: unapproved and duplicate rows are skipped", () => {
  const d = mk(12, 5); d.examples[0].approved = false; d.examples.push({ ...d.examples[1], id: "dup" });
  const v = validate(d); assert.equal(v.stats.train, 11); assert.ok(v.warnings.some((w) => /not approved/.test(w)) && v.warnings.some((w) => /duplicate/.test(w)));
});
await t("studio: train/held-out leak is an error (rephrased question)", () => {
  assert.ok(nearDuplicate("How long does shipping to Kuwait take?", "how long does shipping to kuwait take"));
  assert.ok(!nearDuplicate("How long does shipping take?", "Can I return a lamp?"));
  const d = mk(12, 5); d.examples[13].prompt = d.examples[0].prompt + "!";
  assert.ok(validate(d).errors.some((e) => /Leak/.test(e)));
});
await t("studio: rows use the finetune/ JSONL schema", () => {
  const r = toRow({ id: "x", prompt: "Q", answer: "A", system: "S", split: "train", approved: true, approved_at: "2026-12-06" }, { behavior: "b", approver: "Me" });
  assert.deepEqual(r.messages.map((m) => m.role), ["system", "user", "assistant"]);
  assert.equal(r.approved_by, "Me"); assert.equal(r.behavior, "b"); assert.equal(r.split, "train");
  assert.equal(toRow({ id: "y", prompt: "Q", answer: "A", split: "train", approved: false }, { behavior: "b", approver: "Me" }).approved_by, "");
});
await t("studio: comparison scoring", () => {
  const ex = { prompt: "How long is shipping?", answer: "Shipping takes 3 to 7 business days." };
  const good = scoreAnswer(ex, "Shipping takes 3 to 7 business days."), bad = scoreAnswer(ex, "I'm sorry, I can't help with that. Call 555-123-4567.");
  assert.ok(good.overlap > 0.9 && !good.refused && !good.invented.length);
  assert.ok(bad.overlap < 0.3 && bad.refused && bad.invented.length === 1);
});
await t("studio: notebook embeds data and config targets the behavior", () => {
  const d = mk(12, 5), v = validate(d);
  const nb = notebook(d, v.train.map((e) => toRow(e, d)), v.heldout.map((e) => toRow(e, d)));
  const src = nb.cells.map((c) => c.source.join("")).join("\n");
  assert.equal(nb.nbformat, 4); assert.match(src, /BASE = "Qwen\/Qwen2.5-1.5B-Instruct"/); assert.match(src, /Distinct question 0/); assert.match(src, /mlc_llm convert_weight/);
  assert.match(configYaml(d), /target_behavior: "answer-first"/);
});
await t("research: direct uses one pass, review replaces draft, Stop restores draft", async () => {
  async function run(enabled, stop) {
    let calls = 0;
    const bubble = {};
    const engine = {
      stopped: false,
      async *stream(messages) {
        calls++;
        if (calls === 2) assert.equal(messages.at(-2).content, "Draft");
        yield { type: "token", text: calls === 1 ? "Draft" : "Revised answer" };
        if (calls === 2 && stop) this.stopped = true;
      },
    };
    const chat = {
      config: {}, research: () => enabled, history: [], engine,
      addMsg: () => ({ querySelector: () => bubble }),
      el: { send: {}, stop: {}, log: {} },
      step() {}, event() {}, sourceList: () => "",
    };
    await MentisChat.prototype.generate.call(chat, "Question", [], "en");
    return { calls, text: bubble.innerHTML, turns: chat.history.length };
  }
  assert.deepEqual(await run(false, false), { calls: 1, text: "Draft", turns: 2 });
  assert.deepEqual(await run(true, false), { calls: 2, text: "Revised answer", turns: 2 });
  assert.deepEqual(await run(true, true), { calls: 2, text: "Draft", turns: 0 });
});
console.log(`\n${n} passed`);

await t("overview: empty browser has no work and no made-up items", () => {
  const o = overview({ builder: null, studio: null, checks: null });
  assert.equal(o.empty, true); assert.deepEqual(o.attention, []); assert.equal(o.metrics.checks, null);
});
await t("overview: failed checks need attention and link to the Test step; stale checks are only informational", () => {
  const builder = { site: { name: "Kite Bikes" }, assistant: { name: "Kite", scope: "content_first", instructions: "x" }, faqs: [{ q: "a", a: "b", kind: "faq" }] };
  const fp = draftFingerprint(builder);
  let o = overview({ builder, studio: null, checks: { at: "2026-12-01T00:00:00Z", passed: 5, total: 7, failed: ["What can you help me with?"], fingerprint: fp } });
  assert.equal(o.attention.length, 1); assert.equal(o.attention[0].action.href, "builder.html#test"); assert.match(o.attention[0].reason, /2 of 7 checks failed/);
  assert.equal(o.attention[0].project, "Kite · Kite Bikes");
  o = overview({ builder, studio: null, checks: { passed: 5, total: 7, fingerprint: "old" } });
  assert.equal(o.attention[0].tone, "info"); assert.match(o.attention[0].reason, /changed since/);
  o = overview({ builder, studio: null, checks: { passed: 7, total: 7, fingerprint: fp } });
  assert.equal(o.attention.length, 0); assert.equal(o.work[0].next.href, "builder.html#publish");
});
await t("overview: Studio asks for approvals before anything else in the examples", () => {
  const studio = { behavior: "answer-first", goal: "g", approver: "J", examples: [{ id: "ex-1", prompt: "q", answer: "a", split: "train", approved: false }] };
  const o = overview({ builder: null, studio, checks: null });
  assert.match(o.attention[0].reason, /1 example waiting for your approval/); assert.equal(o.attention[0].action.href, "studio.html#examples");
  assert.deepEqual([o.metrics.examples.approved, o.metrics.examples.total], [0, 1]);
});
await t("setup answers pre-fill a blank assistant and pick the right embed note", async () => {
  const { draftFromAnswers, QUESTIONS } = await import("../src/onboarding.js");
  assert.equal(QUESTIONS.length, 5);
  const d = draftFromAnswers({ platform: "shopify", goal: "bookings", lang: "ar", start: "faqs", name: " Ava ", siteName: "Dar" });
  assert.equal(d.template, "blank"); assert.equal(d.step, "content");
  assert.deepEqual([d.fields.asstName, d.fields.siteName, d.fields.scope, d.fields.greetEn], ["Ava", "Dar", "strict", ""]);
  assert.match(d.embedNote, /theme\.liquid/);
  const s = draftFromAnswers({ goal: "services", start: "sample" });
  assert.equal(s.template, "portfolio-sample"); assert.equal(s.fields.instructions, ""); assert.equal(s.embedNote, "");
  assert.equal(draftFromAnswers({}).template, "blank");
});
await t("overview: changing the model, site or greetings makes old checks stale", () => {
  const b = { site: { name: "A" }, assistant: { name: "K", scope: "content_first", model: "m1", greeting: { en: "Hi" } }, faqs: [] };
  const fp = draftFingerprint(b);
  for (const edit of [(x) => (x.assistant.model = "m2"), (x) => (x.site.name = "B"), (x) => (x.assistant.greeting.ar = "مرحبا")]) {
    const c = structuredClone(b); edit(c); assert.notEqual(draftFingerprint(c), fp);
  }
});

// Scorecard: the browser scorer must match eval/scorecard/scoring.py on the shared cases.
const SC = JSON.parse(readFileSync(new URL("../public/scorecard/questions.json", import.meta.url), "utf8"));
const SC_CASES = JSON.parse(readFileSync(new URL("../../eval/scorecard/score_cases.json", import.meta.url), "utf8"));
const SC_BY_ID = Object.fromEntries(SC.items.map((i) => [i.id, i]));
await t("scorecard: reference answers score full marks", () => {
  const bad = SC.items.filter((i) => !scoreItem(i, i.reference).correct).map((i) => i.id);
  assert.deepEqual(bad, []);
  assert.deepEqual(SC.categories, CATEGORIES);
});
await t("scorecard: same results as the Python scorer", () => {
  for (const c of SC_CASES.cases) {
    const r = scoreItem(SC_BY_ID[c.item], c.response);
    assert.deepEqual({ score: r.score, correct: r.correct, extracted: r.extracted }, c.expect, `${c.item}: ${c.response}`);
  }
  const s = SC_CASES.summary_case;
  assert.deepEqual(summarize(s.items.map((i) => SC_BY_ID[i]), s.scored), s.expect);
});
await t("scorecard: quick run takes N per category", () => assert.equal(pickItems(SC.items, 3).length, 15));
