import * as esbuild from "esbuild";
import { cpSync, rmSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { compileKnowledge } from "./src/knowledge.js";
import { PRODUCT } from "./src/brand.js";

rmSync("dist", { recursive: true, force: true });
mkdirSync("dist", { recursive: true });
cpSync("public", "dist", { recursive: true });

// App shell (icon rail + labeled sidebar + mobile bar): one source, stamped into each page at <!--#shell page="x"-->.
// The product name comes from src/brand.js: pages write {{PRODUCT}}.
const shell = readFileSync("src/shell.html", "utf8");
for (const f of ["", "test-embed/", "sample-site/"].flatMap((d) => readdirSync(`dist/${d}`).filter((f) => f.endsWith(".html")).map((f) => d + f))) {
  const html = readFileSync(`dist/${f}`, "utf8");
  const out = html.replace(/<!--#shell page="([a-z]+)"-->/, (_, page) =>
    shell.replace(new RegExp(`data-page="${page}"`, "g"), `data-page="${page}" aria-current="page"`)).replaceAll("{{PRODUCT}}", PRODUCT);
  if (out !== html) writeFileSync(`dist/${f}`, out);
}

// Sample assistants keep editable source in "knowledge"; compile it into retrievable entries for the widget.
const samples = [];
for (const f of readdirSync("dist/configs").filter((f) => f.endsWith(".json"))) {
  const c = JSON.parse(readFileSync(`dist/configs/${f}`, "utf8"));
  if (c.knowledge) {
    const { entries, warnings } = compileKnowledge(c.knowledge);
    if (warnings.length) throw new Error(`${f}: ${warnings.join("; ")}`);
    c.faqs = entries;
    writeFileSync(`dist/configs/${f}`, JSON.stringify(c, null, 2) + "\n");
  }
  samples.push({ slug: c.slug, name: c.assistant.name, site: c.site.name, count: c.faqs.length });
}
writeFileSync("dist/configs/index.json", JSON.stringify(samples, null, 2) + "\n");

await esbuild.build({
  entryPoints: { widget: "src/widget.js", builder: "src/builder.js", chat: "src/chat.js", studio: "src/studio.js", scorecard: "src/scorecard.js", home: "src/home.js", shell: "src/shell.js", worker: "src/worker.js" },
  outdir: "dist/js", bundle: true, format: "esm", splitting: true, minify: true, sourcemap: false,
  target: ["chrome113", "edge113", "safari17", "firefox120"], logLevel: "info",
});
cpSync("node_modules/@mlc-ai/web-llm/LICENSE", "dist/js/WEB-LLM-LICENSE.txt");
