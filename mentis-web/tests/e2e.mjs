// End-to-end checks with Playwright against dist/. Run: npm run build && npm test
// The site is served on localhost:8080; a "third-party" page is served from 127.0.0.1:8081 (a different origin).
// ?mock=1 swaps the model for a deterministic stand-in so the whole flow runs without a GPU.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { mkdirSync, readFileSync } from "node:fs";
const require = createRequire(import.meta.url);
const { chromium, devices } = require("playwright");

const SHOTS = process.env.SHOTS || "../docs/screenshots/mentis";
mkdirSync(SHOTS, { recursive: true });
const servers = [["localhost", 8080], ["127.0.0.1", 8081]].map(([h, p]) => spawn("python3", ["-m", "http.server", "-b", h, "-d", "dist", String(p)], { stdio: "ignore" }));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
await sleep(800);
const SITE = "http://localhost:8080/";
let failures = 0;
const check = (cond, msg) => { console.log(`${cond ? "PASS" : "FAIL"}  ${msg}`); if (!cond) failures++; };
const idle = (p, sel = "") => p.waitForFunction(() => window.mentis && !window.mentis.busy && window.mentis.el.log.querySelectorAll(".m-bot").length >= 2, null, { timeout: 20000 });

const browser = await chromium.launch(process.env.CHROME_PATH ? { executablePath: process.env.CHROME_PATH } : {});
const ctx = await browser.newContext({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: 2, acceptDownloads: true });
const errors = [];
ctx.on("weberror", (e) => errors.push(e.error().message));
ctx.on("console", (m) => { if (m.type() === "error" && !/favicon/.test(m.text())) errors.push(m.text()); });

try {
  // 1. Homepage
  const home = await ctx.newPage();
  await home.goto(SITE);
  check((await home.textContent("h1")).replace(/\s+/g, " ").includes("Build your own AI. Put it on your website."), "homepage headline");
  check((await home.locator(".tool h2").allTextContents()).join("|") === "Mentis Chat|Mentis Builder|Model Studio", "homepage shows the three tools");
  check((await home.locator(".tool .pill").allTextContents()).every((x) => x === "Available"), "homepage: all three tools available");
  check((await home.locator(".sample h3").count()) === 3, "homepage shows three samples (store, portfolio, Base Design)");
  // 1b. First-run setup dialog: opens on a first visit, can be put off, and pre-fills the first assistant
  await home.waitForSelector("dialog.onboard[open]");
  check((await home.locator(".ob-progress i").count()) === 5 && /Where does your website live/.test(await home.textContent("#obTitle")), "setup: opens on first visit with a 5-step progress bar");
  await home.waitForTimeout(400);
  await home.screenshot({ path: `${SHOTS}/onboarding.png` });
  await home.click('[data-act="later"]');
  check(!(await home.locator("dialog.onboard").count()), "setup: Not now closes it");
  await home.waitForTimeout(1200);
  await home.screenshot({ path: `${SHOTS}/home.png` });
  await home.reload();
  check(!(await home.locator("dialog.onboard[open]").count()), "setup: does not reopen after Not now");
  await home.click("#startSetup");
  await home.fill("#obSearch", "shop");
  check((await home.locator(".ob-list li:not([hidden]) .ob-opt").allTextContents()).join("|").includes("Shopify") && (await home.locator(".ob-list li:not([hidden]) .ob-opt").count()) === 1, "setup: search filters the platform list");
  await home.click('.ob-opt[data-id="shopify"]');
  await home.click('[data-act="back"]');
  check((await home.getAttribute('.ob-opt[data-id="shopify"]', "aria-selected")) === "true", "setup: Back keeps the earlier answer");
  await home.click('.ob-opt[data-id="shopify"]');
  await home.click('.ob-opt[data-id="bookings"]');
  await home.click('[data-act="skip"]');
  await home.click('.ob-opt[data-id="faqs"]');
  await home.fill("#obName", "Ava");
  await home.fill("#obSite", "Dar Bookings");
  await home.click(".ob-go");
  await home.waitForURL(/builder\.html#content$/);
  await home.waitForSelector('section[data-step="content"]:not([hidden])');
  check((await home.inputValue("#asstName")) === "Ava" && (await home.inputValue("#scope")) === "strict" && (await home.inputValue("#siteName")) === "Dar Bookings", "setup: answers pre-fill the new assistant and open the Content step");
  await home.click('[data-go="publish"]');
  check(/theme\.liquid/.test(await home.textContent("#platformNote")), "setup: Publish shows where to paste the snippet on the chosen platform");

  // 2. Mentis Chat (general, no website content)
  const c = await ctx.newPage();
  await c.goto(SITE + "chat.html?mock=1");
  await c.waitForSelector("#chat .m-loadbtn");
  await c.click("#chat .m-loadbtn");
  await c.waitForFunction(() => window.mentis.loaded);
  await c.click(".try button >> nth=0");
  await idle(c);
  check(/Direct answer to: Explain compound interest/.test(await c.textContent("#chat .m-msg:last-child")), "chat: general question answered (mock)");
  check((await c.$$("#chat .m-src")).length === 0, "chat: no website sources in general mode");
  await c.screenshot({ path: `${SHOTS}/chat.png` });
  // 2b. Watch it think: tokens tinted by certainty, live stats, top next-token choices, inspectable afterwards
  check(!(await c.isChecked("#watch")), "watch: off by default");
  await c.check("#watch");
  await c.fill("#chat textarea", "How long should I boil an egg?");
  await c.press("#chat textarea", "Enter");
  await c.waitForSelector("#chat .m-bubble.m-live .tk");
  await c.waitForFunction(() => document.querySelectorAll("#chat .m-live .tk").length >= 5);
  check((await c.locator("#chat .m-cands li code").count()) === 5, "watch: shows the top 5 candidates while generating");
  check(/tokens\/s/.test(await c.textContent('#chat .m-think [data-k="speed"]')) && /\d s/.test(await c.textContent('#chat .m-think [data-k="first"]')), "watch: live speed and time to first token");
  await c.screenshot({ path: `${SHOTS}/chat-watch-live.png` });
  await c.waitForFunction(() => !window.mentis.busy);
  check(/Direct answer to: How long should I boil an egg/.test(await c.textContent("#chat .m-msg:last-child .m-bubble")) && !(await c.locator("#chat .m-live").count()), "watch: final answer renders normally");
  await c.click("#chat .m-tview summary");
  await c.click("#chat .m-tview .m-tokens .tk >> nth=2");
  check((await c.locator("#chat .m-tview .m-cands li code").count()) === 5 && (await c.locator("#chat .m-tview .m-cands li.pick").count()) === 1, "watch: tapping a token shows what else the model considered");
  check(/\d+%/.test(await c.textContent('#chat .m-think [data-k="sure"]')), "watch: average certainty shown");
  await c.locator("#chat .m-msg:last-child").screenshot({ path: `${SHOTS}/chat-watch-tokens.png` });
  await c.reload();
  check(await c.isChecked("#watch"), "watch: setting is remembered");
  await c.uncheck("#watch");

  // 3. Builder: blank assistant → content → test → publish
  const b = await ctx.newPage();
  await b.goto(SITE + "builder.html?mock=1");
  await b.evaluate(() => localStorage.removeItem("mentis.builder.v2"));
  await b.goto(SITE + "builder.html?mock=1&fresh=1");
  await b.waitForSelector('[data-template="store-sample"]');
  check((await b.locator(".tile").count()) === 4, "builder: blank + three sample templates");
  await b.click('[data-template="blank"]');
  await b.waitForSelector('section[data-step="assistant"]:not([hidden])');
  await b.fill("#asstName", "Kite");
  await b.fill("#siteName", "Kite Bikes");
  await b.fill("#contact", "the shop counter");
  await b.fill("#instructions", "You help customers of Kite Bikes, a bicycle repair shop.");
  await b.click("#next");
  await b.fill("#faqs", "Q: How long does a tune-up take?\nA: A standard tune-up takes 2 days.\nURL: https://example.com/tune-up\n\nQ: Do you repair e-bikes?\nA: Yes, we repair e-bike drivetrains and brakes, not batteries.");
  await b.click("#addDoc");
  await b.fill("#docs .d-title", "Opening hours");
  await b.fill("#docs .d-text", "# Weekdays\nOpen 10:00 to 19:00.\n\n# Weekends\nSaturday only, 10:00 to 14:00.");
  await b.dispatchEvent("#faqs", "input");
  check(/2 FAQs · 2 page sections/.test(await b.textContent("#entryCount")), "builder: FAQs and page sections compiled");
  await b.screenshot({ path: `${SHOTS}/builder-content.png` });
  await b.click("#next");
  await b.fill("#customQs", "Do you fix punctures?");
  await b.click("#runTests");
  await b.waitForFunction(() => /passed\./.test(document.getElementById("testStatus").textContent), null, { timeout: 30000 });
  const rows = await b.locator("#testResults tbody tr").count();
  const status = await b.textContent("#testStatus");
  check(rows >= 6, `builder: test run produced ${rows} rows (${status.trim()})`);
  check((await b.locator("#testResults td", { hasText: "missing" }).count()) >= 1 && (await b.locator("#testResults td", { hasText: "ordinary" }).count()) >= 2, "builder: tests include ordinary and missing-info questions");
  await b.screenshot({ path: `${SHOTS}/builder-test.png` });
  await b.click("#next");
  const script = await b.inputValue("#embedScript");
  const token = script.match(/data-assistant="(1[A-Za-z0-9_-]+)"/)?.[1];
  check(!!token, "builder: publish produces a data-assistant embed");
  const [dl] = await Promise.all([b.waitForEvent("download"), b.click("#download")]);
  const saved = JSON.parse(readFileSync(await dl.path(), "utf8"));
  check(dl.suggestedFilename() === "kite-bikes.json" && saved.faqs.length === 4, "builder: config JSON download");
  await b.screenshot({ path: `${SHOTS}/builder-publish.png` });
  // preview in the builder answers from the new content
  await b.fill("#preview textarea", "how long is a tune-up?");
  await b.click("#preview .m-send");
  await b.waitForFunction(() => !window.mentis.busy && /tune-up takes 2 days/.test(document.querySelector("#preview .m-msg:last-child").textContent), null, { timeout: 20000 });
  check(true, "builder preview answers from the pasted FAQ");

  // 3b. Model Studio: goal → examples (from the Builder + new ones) → train kit → compare → export
  const st = await ctx.newPage();
  await st.goto(SITE + "studio.html?mock=1");
  await st.evaluate(() => localStorage.removeItem("mentis.studio.v1"));
  await st.reload();
  await st.fill("#behavior", "answer-first-bikes");
  await st.fill("#goal", "Base model opens with a long preamble before answering shop questions.");
  await st.fill("#approver", "Test Owner");
  await st.click('[data-go="examples"]');
  st.once("dialog", (d) => d.accept());
  await st.click("#fromBuilder");
  await st.waitForFunction(() => window.studio.ds.examples.length === 2);
  check(true, "studio: imported the Builder assistant's 2 FAQs as examples");
  const topics = ["chain cleaning", "tyre pressure", "brake pads", "gear tuning", "saddle height", "wheel truing", "light batteries", "frame sizes", "lock types", "helmet fit", "rain gear", "kids bikes", "spoke repair", "pedal swap", "bell fitting"];
  for (const tp of topics) {
    await st.click("#addEx");
    const last = st.locator("#examples .ex").last();
    await last.locator(".ex-q").fill(`What should I know about ${tp} for my bike?`);
    await last.locator(".ex-a").fill(`For ${tp}: here is the short, direct answer.`);
  }
  check(/not approved/.test(await st.textContent("#problems")) && /At least 10 approved training/.test(await st.textContent("#problems")), "studio: validation lists what's missing before approval");
  st.once("dialog", (d) => d.accept());
  await st.click("#approveAll");
  const stats = await st.evaluate(() => { const v = window.studio.ds.examples; return { n: v.length, held: v.filter((e) => e.split === "heldout").length, ok: v.filter((e) => e.approved).length }; });
  check(stats.n === 17 && stats.ok === 17 && stats.held >= 3, `studio: 17 examples approved (${stats.held} held-out)`);
  // edit after approval needs re-approval
  await st.locator("#examples .ex").first().locator(".ex-a").fill("Edited answer.");
  check(!(await st.evaluate(() => window.studio.ds.examples[0].approved)), "studio: editing an approved answer clears its approval");
  await st.locator("#examples .ex").first().locator(".ex-ok").check();
  // make sure there are at least 5 held-out
  const ex = st.locator("#examples .ex");
  for (let i = 0, held = stats.held; held < 5; i++) { const sel = ex.nth(i).locator(".ex-split"); if ((await sel.inputValue()) === "train") { await sel.selectOption("heldout"); held++; } }
  await st.click('[data-go="train"]');
  check(/Ready: \d+ training and \d+ held-out/.test(await st.textContent("#trainBlock")), "studio: training kit ready");
  const [nbDl] = await Promise.all([st.waitForEvent("download"), st.click("#dlNotebook")]);
  const nb = JSON.parse(readFileSync(await nbDl.path(), "utf8"));
  check(nbDl.suggestedFilename() === "mentis-answer-first-bikes.ipynb" && nb.cells.length >= 8 && /e-bike drivetrains/.test(JSON.stringify(nb)) && /Edited answer/.test(JSON.stringify(nb)), "studio: Colab notebook download embeds the approved examples");
  await st.screenshot({ path: `${SHOTS}/studio-train.png` });
  await st.click('[data-go="compare"]');
  await st.click("#runCmp");
  await st.waitForFunction(() => document.getElementById("cmpStatus").textContent === "Done.", null, { timeout: 30000 });
  check((await st.locator("#cmpTable tbody tr").count()) >= 5 && /Overlap with your reference/.test(await st.textContent("#cmpSummary")), "studio: in-browser comparison (mock models) scores every held-out question");
  const held = await st.evaluate(() => window.studio.comparison.scored.slice(0, 2).map((r) => ({ id: r.id, question: r.question, reference: r.reference })));
  const fake = { behavior: "answer-first-bikes", base_model: "Qwen/Qwen2.5-1.5B-Instruct", results: held.map((h) => ({ ...h, base: "Great question! Let me explain in detail... I can't help with that.", tuned: h.reference })) };
  await st.setInputFiles("#cmpFile", { name: "comparison.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(fake)) });
  await st.waitForFunction(() => window.studio.comparison?.source === "colab");
  const sum = await st.evaluate(() => window.studio.comparison.summary);
  check(sum.tuned.overlap > sum.original.overlap && sum.original.refusals === 2 && sum.tuned.refusals === 0, "studio: comparison.json from Colab is scored (refusals and overlap)");
  await st.screenshot({ path: `${SHOTS}/studio-compare.png`, fullPage: true });
  await st.click('[data-go="export"]');
  check(/ADAPTER \.\/adapter\.gguf/.test(await st.textContent("#modelfile")) && /FROM qwen2\.5:1\.5b-instruct/.test(await st.textContent("#modelfile")), "studio: Ollama Modelfile for the adapter");
  const [rep] = await Promise.all([st.waitForEvent("download"), st.click("#dlReport")]);
  check(/\| Unnecessary refusals \| 2 \| 0 \|/.test(readFileSync(await rep.path(), "utf8")), "studio: comparison report export");
  await st.screenshot({ path: `${SHOTS}/studio-export.png` });

  // 3c. Overview: what to do next, from the work above (Builder checks: some failed; Studio: ready to train)
  const ov = await ctx.newPage();
  await ov.goto(SITE);
  await ov.waitForSelector("#overview:not([hidden])");
  check((await ov.textContent("h1")).trim() === "Overview", "overview: returning visitor sees the overview");
  const attnRows = ov.locator("#attnList .attn-row");
  const kite = attnRows.filter({ hasText: "Kite" });
  check((await kite.count()) === 1 && /checks failed/.test(await kite.textContent()), "overview: failed Builder checks need attention, with project and reason");
  check((await attnRows.filter({ hasText: "Ready to train" }).count()) === 1, "overview: Studio project ready to train is listed");
  check(/of 17 approved/.test(await ov.textContent("#mExamples")) && /of \d+ passed/.test(await ov.textContent("#mChecks")), "overview: summary keeps approved examples and passed checks separate");
  check((await ov.locator("#workBody tr").count()) === 2, "overview: your work lists the assistant and the Studio project");
  check((await ov.textContent("[data-attn-count]")).trim() === "1", "sidebar: attention count matches blocking items");
  await ov.screenshot({ path: `${SHOTS}/overview.png`, fullPage: true });
  await kite.locator("a.btn").click();
  await ov.waitForURL(/builder\.html#test$/);
  await ov.waitForSelector('section[data-step="test"]:not([hidden])');
  check((await ov.inputValue("#asstName")) === "Kite", "overview: the attention action opens that assistant's Test step");
  await ov.click('[data-go="assistant"]');
  await ov.click('.sidebar .side-work a:has-text("Kite")');
  await ov.waitForSelector('section[data-step="test"]:not([hidden])');
  check(true, "sidebar: a work link to another step of the same page switches the step");
  const savedWork = await ov.evaluate(() => JSON.stringify(Object.fromEntries(Object.keys(localStorage).filter((k) => k.startsWith("mentis.")).map((k) => [k, localStorage.getItem(k)]))));

  // 4. The published embed on a separate site (different origin)
  const e = await ctx.newPage();
  await e.goto(`http://127.0.0.1:8081/test-embed/?widget=http://localhost:8080/embed.js&assistant=${token}`);
  await e.click('button[aria-label="Open chat assistant"]');
  const frameEl = await e.waitForSelector("iframe[title='Website assistant']");
  check((await frameEl.getAttribute("src")).startsWith("http://localhost:8080/widget.html?embed=1#a=1"), "embed: widget loads from the Mentis origin with the assistant in the URL fragment");
  const f = await frameEl.contentFrame();
  await f.waitForFunction(() => window.mentis && window.mentis.support);
  check(/Kite/.test(await f.textContent(".m-head")), "embed: shows the new assistant's name");
  await f.fill("textarea", "Are you open on Saturday?");
  await f.press("textarea", "Enter");
  await f.waitForFunction(() => !window.mentis.busy && document.querySelectorAll(".m-bot").length >= 2);
  const embedAns = await f.textContent(".m-msg:last-child");
  check(/10:00 to 14:00/.test(embedAns), `embed: answers from the published content (${support(await f.evaluate(() => window.mentis.support))})`);
  await e.screenshot({ path: `${SHOTS}/embed-published.png` });

  // 5. Existing routes still work
  const w = await ctx.newPage();
  await w.goto(SITE + "widget.html?config=base-design&mock=1&lang=en");
  await w.click(".m-loadbtn");
  await w.waitForFunction(() => window.mentis.loaded);
  check((await w.textContent('[data-step="download"] em')) === "100%" && /Ready/.test(await w.textContent('[data-step="loading"] em')), "widget: live panel shows download and loading");
  await w.fill("textarea", "Do you calculate rebar quantities?");
  await w.click(".m-send");
  await idle(w);
  check(await w.$eval(".m-msg:last-child a.cite", (a) => a.href.endsWith("#rebar")), "widget (?config=base-design): cites and links the source page");
  await w.fill("textarea", "كم يستغرق حصر كميات الفيلا؟");
  await w.click(".m-send");
  await w.waitForFunction(() => document.querySelectorAll(".m-bot").length >= 3 && !window.mentis.busy);
  check(/أيام عمل/.test(await w.textContent(".m-msg:last-child")) && (await w.getAttribute(".m-msg:last-child", "dir")) === "rtl", "widget: Arabic answer, right-to-left");
  await w.fill("textarea", "What is included in a standard villa takeoff?");
  await w.click(".m-send");
  await w.waitForSelector(".m-stop:not([hidden])");
  await sleep(150);
  await w.click(".m-stop");
  await w.waitForFunction(() => !window.mentis.busy);
  check(!/false ceilings/.test(await w.textContent(".m-msg:last-child .m-bubble")), "widget: Stop interrupts streaming");
  const r = await ctx.newPage();
  await r.goto(SITE + "admin.html");
  await r.waitForURL(/builder\.html/);
  check(true, "admin.html redirects to the Builder");
  const real = await ctx.newPage();
  await real.goto(SITE + "widget.html?config=store-sample");
  await real.waitForFunction(() => window.mentis && window.mentis.support);
  if (!(await real.evaluate(() => window.mentis.support.ok))) {
    await real.fill("textarea", "what is your return policy?");
    await real.press("textarea", "Enter");
    await real.waitForSelector(".m-bot details");
    check(/30 days/.test(await real.textContent(".m-msg:last-child")) && /WebGPU/.test(await real.textContent(".m-unsupported")), "no WebGPU: explains requirement and shows closest content answer");
  }
  const bad = await ctx.newPage();
  await bad.goto(SITE + "widget.html?config=../../evil");
  await bad.waitForSelector(".m-err");
  check(/Invalid config name/.test(await bad.textContent(".m-err")), "widget rejects config names outside configs/");

  // 6. Mobile layout
  const mctx = await browser.newContext({ ...devices["iPhone 13"] });
  const mh = await mctx.newPage();
  await mh.goto(SITE);
  await mh.waitForTimeout(800);
  check(await mh.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "mobile: homepage has no horizontal scroll");
  await mh.screenshot({ path: `${SHOTS}/mobile-home.png` });
  const mo = await mctx.newPage();
  await mo.goto(SITE);
  await mo.evaluate((d) => { for (const [k, v] of Object.entries(JSON.parse(d))) localStorage.setItem(k, v); }, savedWork);
  await mo.reload();
  await mo.waitForSelector("#overview:not([hidden])");
  const [ya, ym] = await mo.evaluate(() => [document.getElementById("attn").getBoundingClientRect().top, document.querySelector(".metrics").getBoundingClientRect().top]);
  check(ya < ym && await mo.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "mobile: Needs your attention comes first, no horizontal scroll");
  await mo.screenshot({ path: `${SHOTS}/mobile-overview.png` });
  const mb = await mctx.newPage();
  await mb.goto(SITE + "builder.html?mock=1&template=portfolio-sample");
  await mb.waitForSelector('section[data-step="assistant"]:not([hidden])');
  check(await mb.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), "mobile: builder has no horizontal scroll");
  await mb.screenshot({ path: `${SHOTS}/mobile-builder.png` });
  await mctx.close();

  const unexpected = errors.filter((x) => !/Invalid config name/.test(x));
  check(unexpected.length === 0, `no unexpected page errors${unexpected.length ? ": " + unexpected.join(" | ") : ""}`);
} catch (err) {
  console.log("FAIL  exception:", err.message); failures++;
} finally {
  await browser.close();
  servers.forEach((s) => s.kill());
}
function support(s) { return s.ok ? "model" : "no WebGPU here, so content-only fallback"; }
console.log(failures ? `\n${failures} check(s) failed` : "\nAll checks passed");
process.exit(failures ? 1 : 0);
