import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import { build } from "vite";

// The page of PBO loads nothing from another host: it must work without the
// Internet, and no outside server may run code in the operator's session.
const OUTSIDE = String.raw`(?:https?:)?\/\/[\w[]`;
const LOADS: Record<string, RegExp[]> = {
  html: [
    new RegExp(String.raw`<(?:script|link|img|iframe|source|video|audio|embed|object|base)\b[^>]*?\s(?:src|href|srcset|data)\s*=\s*["']?\s*${OUTSIDE}[^>]*>`, "gi"),
    new RegExp(String.raw`(?:\bfrom|\bimport)\s*\(?\s*["']${OUTSIDE}[^"']*`, "gi"),
  ],
  css: [new RegExp(String.raw`url\(\s*["']?${OUTSIDE}[^)]*\)`, "gi"), new RegExp(String.raw`@import\s*["']${OUTSIDE}[^"']*`, "gi")],
  // Links to follow and SVG namespaces are plain text: only what loads counts.
  js: [
    new RegExp(String.raw`(?:\bfrom|\bimport|\bimport\(|\bimportScripts\(|\bfetch\(|\bnew (?:Shared)?Worker\(|\bnew EventSource\(|\bnew WebSocket\()\s*["'\x60]${OUTSIDE}[^"'\x60]*`, "g"),
    new RegExp(String.raw`(?:\.src\s*=|\bsrc:)\s*["'\x60]${OUTSIDE}[^"'\x60]*`, "g"),
  ],
};

function outsideLoads(name: string, text: string): string[] {
  const rules = LOADS[name.split(".").pop() ?? ""] ?? [];
  return rules.flatMap((rule) => text.match(rule) ?? []).map((found) => `${name}: ${found}`);
}

test("the check sees every way to load from another host", () => {
  const seen: [string, string][] = [
    ["a.html", '<script src="https://cdn.example/x.js"></script>'],
    ["a.html", '<link rel="stylesheet" href="//cdn.example/x.css">'],
    ["a.html", '<script type="module">import "https://cdn.example/x.js"</script>'],
    ["a.css", "@font-face{src:url(https://cdn.example/x.woff2)}"],
    ["a.css", '@import"https://cdn.example/x.css";'],
    ["a.js", 'import("https://cdn.example/x.js")'],
    ["a.js", 'import{a}from"https://cdn.example/x.js"'],
    ["a.js", 's.src="https://cdn.example/x.js"'],
  ];
  for (const [name, text] of seen) assert.equal(outsideLoads(name, text).length, 1, text);
  assert.deepEqual(outsideLoads("a.html", '<script src="/assets/x.js"></script><link href="/x.css">'), []);
  assert.deepEqual(outsideLoads("a.js", 'e("a",{href:"https://github.com/x"});e("svg",{xmlns:"http://www.w3.org/2000/svg"})'), []);
});

test("the built page loads nothing from another host", async () => {
  // Built here, not read from `dist`, which may be old or missing.
  const result = await build({ root: fileURLToPath(new URL("..", import.meta.url)), logLevel: "silent", build: { write: false } });
  const files = (Array.isArray(result) ? result : [result]).flatMap((item) => ("output" in item ? item.output : []));
  const texts = files.map((file) => ({ name: file.fileName, text: file.type === "chunk" ? file.code : Buffer.from(file.source).toString("utf8") }));
  for (const type of Object.keys(LOADS)) assert.ok(texts.some(({ name }) => name.endsWith(`.${type}`)), `no ${type} file was checked`);
  assert.deepEqual(texts.flatMap(({ name, text }) => outsideLoads(name, text)), []);
});
