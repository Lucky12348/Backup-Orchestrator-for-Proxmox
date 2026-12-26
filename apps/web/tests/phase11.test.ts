// Phase 11: dates and percentages as each language writes them, in every style.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";

import { translations } from "../src/i18n.ts";
import { formatPercent, wholePercent } from "../src/units.ts";
import { dayInSentence } from "../src/views/format.ts";

const SRC = join(import.meta.dirname, "..", "src");
const sources = readdirSync(SRC, { recursive: true, encoding: "utf8" })
  .filter((name) => /\.tsx?$/.test(name))
  .map((name) => ({ name, text: readFileSync(join(SRC, name), "utf8") }));

test("English days and months keep their capital inside a sentence, French ones have none", () => {
  assert.equal(dayInSentence("2026-12-27T12:00:00Z", "en"), "Sunday 27 Dec");
  assert.equal(dayInSentence("2026-12-27T12:00:00Z", "fr"), "dimanche 27 déc.");
  for (const { name, text } of sources) assert.ok(!/format(Day|When|ReadAt)\([^\n]*?\)\.toL\w*LowerCase/.test(text), `${name}: use dayInSentence`);
});

test("no space before % in English, one in French", () => {
  assert.equal(formatPercent(37, "en"), "37%");
  assert.equal(formatPercent(0.4, "en"), "< 1%");
  assert.equal(wholePercent(37, "en"), "37%");
  assert.match(formatPercent(37, "fr"), /^37\s%$/);
  assert.equal(wholePercent(37, "fr"), "37 %");
});

test("no English text and no component writes the space itself", () => {
  const strings = (value: unknown): string[] => (typeof value === "string" ? [value] : value && typeof value === "object" ? Object.values(value).flatMap(strings) : []);
  assert.deepEqual(strings(translations.en).filter((text) => /[\d}]\s%/.test(text)), []);
  assert.ok(strings(translations.fr).every((text) => !/[\d}]%/.test(text)));
  for (const { name, text } of sources.filter((file) => file.name.endsWith(".tsx"))) assert.ok(!/\} %[<`]/.test(text), `${name}: use formatPercent or wholePercent`);
});
