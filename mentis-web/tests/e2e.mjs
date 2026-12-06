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

const browser = await chromium.launch();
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
  check((await home.locator(".sample h3").count()) === 3, "homepage shows three samples (store, portfolio, Base Design)");
  await home.waitForTimeout(1200);
  await home.screenshot({ path: `${SHOTS}/home.png` });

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
