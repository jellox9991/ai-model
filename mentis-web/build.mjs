import * as esbuild from "esbuild";
import { cpSync, rmSync, mkdirSync } from "node:fs";

rmSync("dist", { recursive: true, force: true });
mkdirSync("dist", { recursive: true });
cpSync("public", "dist", { recursive: true });
await esbuild.build({
  entryPoints: { widget: "src/widget.js", admin: "src/admin.js", worker: "src/worker.js" },
  outdir: "dist/js", bundle: true, format: "esm", splitting: true, minify: true, sourcemap: false,
  target: ["chrome113", "edge113", "safari17", "firefox120"], logLevel: "info",
});
cpSync("node_modules/@mlc-ai/web-llm/LICENSE", "dist/js/WEB-LLM-LICENSE.txt");
