// Unit tests for retrieval, knowledge compilation, publish links and answer checks. Run: node tests/unit.mjs
import assert from "node:assert/strict";
import { FaqIndex, normalize } from "../src/retrieval.js";
import { compileKnowledge, knowledgeText } from "../src/knowledge.js";
import { encodeConfig, decodeConfig } from "../src/share.js";
import { isRefusal, unsupportedSpecifics, grade, buildTestSet } from "../src/checks.js";
import { buildSystemPrompt } from "../src/prompts.js";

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
console.log(`\n${n} passed`);
