// End-to-end checks with Playwright against the built site (dist/). Run: npm run build && npm test
// Two origins: the site on localhost:8080 and a "third-party" page on 127.0.0.1:8081 that embeds the widget.
import { spawn } from "node:child_process";
import { createRequire } from "node:module";
import { mkdirSync, readFileSync } from "node:fs";
const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const SHOTS = process.env.SHOTS || "../docs/screenshots/mentis";
mkdirSync(SHOTS, { recursive: true });
const servers = [8080, 8081].map((p) => spawn("python3", ["-m", "http.server", "-b", p === 8080 ? "localhost" : "127.0.0.1", "-d", "dist", String(p)], { stdio: "ignore" }));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
await sleep(800);
const SITE = "http://localhost:8080/";
let failures = 0;
const check = (cond, msg) => { console.log(`${cond ? "PASS" : "FAIL"}  ${msg}`); if (!cond) failures++; };

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1280, height: 860 }, deviceScaleFactor: 2 });
const errors = [];
ctx.on("weberror", (e) => errors.push(e.error().message));
ctx.on("console", (m) => { if (m.type() === "error" && !/favicon/.test(m.text())) errors.push(m.text()); });

try {
  // 1. Real mode in this browser: report what WebGPU detection says, then check the no-AI fallback.
  const page = await ctx.newPage();
  await page.goto(SITE + "widget.html?config=base-design");
  await page.waitForFunction(() => window.mentis && window.mentis.support);
  const support = await page.evaluate(() => window.mentis.support);
  console.log("INFO  WebGPU detection in headless Chromium:", JSON.stringify(support));
  if (!support.ok) {
    await page.waitForSelector(".m-unsupported");
    check(/WebGPU/.test(await page.textContent(".m-unsupported")), "unsupported device explained to visitor");
    await page.fill("textarea", "Which drawings do you need to start?");
    await page.press("textarea", "Enter");
    await page.waitForSelector(".m-bot details");
    const t = await page.textContent(".m-msg:last-child");
    check(/architectural drawings/.test(t), "fallback shows the matching FAQ answer without AI");
    check(await page.$eval(".m-msg:last-child a", (a) => a.href.includes("sample-site/index.html#inputs")), "fallback links to the source page");
    await page.screenshot({ path: `${SHOTS}/unsupported-fallback.png` });
  }

  // 2. Mock engine: full pipeline (download progress, loading, sources, streaming, citation links, stop).
  const m = await ctx.newPage();
  await m.goto(SITE + "widget.html?config=base-design&mock=1&lang=en");
  await m.waitForSelector(".m-loadbtn");
  await m.click(".m-loadbtn");
  await m.waitForFunction(() => window.mentis.loaded);
  check((await m.textContent('[data-step="download"] em')) === "100%", "panel: model download reaches 100%");
  check(/Ready/.test(await m.textContent('[data-step="loading"] em')), "panel: model loading shows Ready");
  await m.fill("textarea", "Do you calculate rebar quantities?");
  await m.click(".m-send");
  await m.waitForFunction(() => /tok\/s/.test(document.querySelector('[data-step="streaming"] em').textContent));
  const ans = await m.textContent(".m-msg:last-child");
  check(/\[mock\]/.test(ans) && /bar diameter/.test(ans), "answer streamed from the top FAQ entry");
  check(await m.$eval(".m-msg:last-child a.cite", (a) => a.href.endsWith("#rebar")), "citation [1] links to the source page");
  check(/reinforcement steel/i.test(await m.textContent(".m-sources")), "panel: sources used lists the rebar FAQ");
  await m.screenshot({ path: `${SHOTS}/widget-mock-answer.png` });
  // Arabic
  await m.fill("textarea", "كم يستغرق حصر كميات الفيلا؟");
  await m.click(".m-send");
  await m.waitForFunction(() => document.querySelectorAll(".m-bot").length >= 3 && !window.mentis.busy);
  const ar = await m.textContent(".m-msg:last-child");
  check(/أيام عمل/.test(ar), "Arabic question answered from the Arabic FAQ");
  check((await m.getAttribute(".m-msg:last-child", "dir")) === "rtl", "Arabic answer rendered right-to-left");
  await m.screenshot({ path: `${SHOTS}/widget-mock-arabic.png` });
  // Stop
  await m.fill("textarea", "What is included in a standard villa takeoff?");
  await m.click(".m-send");
  await m.waitForSelector(".m-stop:not([hidden])");
  await sleep(150);
  await m.click(".m-stop");
  await m.waitForFunction(() => !window.mentis.busy);
  const stopped = await m.textContent(".m-msg:last-child .m-bubble");
  check(!/false ceilings/.test(stopped), "Stop interrupts streaming before the answer finishes");
  check(/Stop requested/.test(await m.textContent(".m-events")), "panel log records the stop");

  // 3. Dashboard: add an FAQ, preview it, check embed snippets and the downloaded config.
  const a = await ctx.newPage();
  await a.goto(SITE + "admin.html?mock=1");
  await a.waitForFunction(() => window.mentis);
  await a.fill("#slug", "acme-test");
  const faqs = await a.inputValue("#faqs");
  await a.fill("#faqs", faqs + "\n\nQ: Do you work on weekends?\nA: Our office is open Saturday to Thursday.\nURL: https://example.com/hours\n\nthis block has no question");
  await a.click("#previewBtn");
  check(/19 FAQs parsed/.test(await a.textContent("#faqCount")), "dashboard parses pasted FAQs (19)");
  check(/Block 20 skipped/.test(await a.textContent("#warnings")), "dashboard warns about a malformed block");
  check((await a.inputValue("#embedScript")).includes('data-config="acme-test"'), "embed snippet uses the config name");
  await a.click("#preview .m-loadbtn");
  await a.waitForFunction(() => window.mentis.loaded);
  await a.fill("#preview textarea", "are you open on weekends?");
  await a.click("#preview .m-send");
  await a.waitForFunction(() => !window.mentis.busy && document.querySelectorAll("#preview .m-bot").length >= 2);
  check(/Saturday to Thursday/.test(await a.textContent("#preview .m-msg:last-child")), "preview answers from the newly pasted FAQ");
  const [dl] = await Promise.all([a.waitForEvent("download"), a.click("#download")]);
  const saved = JSON.parse(readFileSync(await dl.path(), "utf8"));
  check(dl.suggestedFilename() === "acme-test.json" && saved.faqs.length === 19, "downloaded config JSON has all FAQs");
  await a.screenshot({ path: `${SHOTS}/dashboard.png`, fullPage: false });

  // 4. Widget embedded on a separate page from another origin.
  const e = await ctx.newPage();
  await e.goto("http://127.0.0.1:8081/test-embed/?widget=http://localhost:8080/embed.js");
  await e.waitForSelector('button[aria-label="Open chat assistant"]');
  await e.click('button[aria-label="Open chat assistant"]');
  const frameEl = await e.waitForSelector("iframe[title='Website assistant']");
  check((await frameEl.getAttribute("src")).startsWith("http://localhost:8080/widget.html?config=base-design"), "embed loads the widget from the site origin (cross-origin iframe)");
  const f = await frameEl.contentFrame();
  await f.waitForFunction(() => window.mentis && window.mentis.support);
  await f.fill("textarea", "What format is the BOQ delivered in?");
  await f.press("textarea", "Enter");
  await f.waitForFunction(() => !window.mentis.busy && document.querySelectorAll(".m-bot").length >= 2);
  check(/Excel/.test(await f.textContent(".m-msg:last-child")), "embedded widget answers on the third-party page");
  await e.screenshot({ path: `${SHOTS}/embed-test-page.png` });

  // 5. Config allow-list: a widget URL cannot load arbitrary content.
  const bad = await ctx.newPage();
  await bad.goto(SITE + "widget.html?config=../../evil");
  await bad.waitForSelector(".m-err");
  check(/Invalid config name/.test(await bad.textContent(".m-err")), "widget rejects config names outside configs/");

  // 6. Landing page renders the demo.
  const l = await ctx.newPage();
  await l.goto(SITE);
  check((await l.textContent("#snippet")).includes("embed.js"), "landing page shows the embed snippet");
  await l.waitForTimeout(800);
  await l.screenshot({ path: `${SHOTS}/landing.png` });

  const unexpected = errors.filter((x) => !/Invalid config name/.test(x));
  check(unexpected.length === 0, `no unexpected page errors${unexpected.length ? ": " + unexpected.join(" | ") : ""}`);
} catch (err) {
  console.log("FAIL  exception:", err.message); failures++;
} finally {
  await browser.close();
  servers.forEach((s) => s.kill());
}
console.log(failures ? `\n${failures} check(s) failed` : "\nAll checks passed");
process.exit(failures ? 1 : 0);
