// Unit tests for retrieval, knowledge compilation, publish links and answer checks. Run: node tests/unit.mjs
import assert from "node:assert/strict";
import { MentisChat } from "../src/chat-ui.js";
import { FaqIndex, normalize } from "../src/retrieval.js";
import { compileKnowledge, knowledgeText } from "../src/knowledge.js";
import { encodeConfig, decodeConfig } from "../src/share.js";
import { isRefusal, unsupportedSpecifics, grade, buildTestSet } from "../src/checks.js";
import { buildSystemPrompt } from "../src/prompts.js";
import { validate, nearDuplicate, toRow, scoreAnswer, notebook, configYaml } from "../src/studio-lib.js";
import { zipFiles, trainingKit } from "../src/studio-lib.js";
import { crc32 } from "node:zlib";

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

await t("studio: training kit zip has the finetune/ layout and valid CRCs", () => {
  const ds = { behavior: "answer-first-test", base: "Qwen2.5-1.5B-Instruct-q4f16_1-MLC", epochs: 2 };
  const files = trainingKit(ds, [{ id: "a", messages: [{ role: "user", content: "سؤال" }] }], []);
  const z = Buffer.from(zipFiles(files));
  const end = z.length - 22;
  assert.equal(z.readUInt32LE(end), 0x06054b50);
  assert.equal(z.readUInt16LE(end + 10), 3);
  let at = z.readUInt32LE(end + 16);
  const names = [];
  for (let i = 0; i < 3; i++) {
    assert.equal(z.readUInt32LE(at), 0x02014b50);
    const len = z.readUInt16LE(at + 28), off = z.readUInt32LE(at + 42), size = z.readUInt32LE(at + 20);
    names.push(z.subarray(at + 46, at + 46 + len).toString("utf8"));
    const data = z.subarray(off + 30 + z.readUInt16LE(off + 26), off + 30 + z.readUInt16LE(off + 26) + size);
    assert.equal(z.readUInt32LE(at + 16), crc32(data));
    at += 46 + len;
  }
  assert.deepEqual(names, ["finetune/data/approved/answer-first-test.jsonl", "finetune/data/heldout/answer-first-test.jsonl", "finetune/config.yaml"]);
});

console.log(`\n${n} passed`);
