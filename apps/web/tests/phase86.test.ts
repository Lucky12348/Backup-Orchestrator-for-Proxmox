// Phase 8.6: the wizard asks how to back up, then checks everything before the end.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { wizardText } from "../src/setup/i18n.ts";
import { checkProblem, checkReady, nextStep, normalizeStep, previousStep, visibleSteps } from "../src/setup/logic.ts";

const LANGS = ["en", "fr"] as const;
const noop = () => undefined;

// eslint-disable-next-line @typescript-eslint/no-explicit-any
let ui: Record<string, any>;

before(async () => {
  const outfile = join(import.meta.dirname, ".build", "phase86.mjs");
  await build({
    stdin: {
      contents: [
        'export { TextContext } from "./src/setup/shared";',
        'export { Stepper } from "./src/setup/SetupWizard";',
        'export { ModeStep } from "./src/setup/steps/ModeStep";',
        'export { AgentStep } from "./src/setup/steps/AgentStep";',
        'export { CheckList, ChecksStep } from "./src/setup/steps/ChecksStep";',
      ].join("\n"),
      resolveDir: join(import.meta.dirname, ".."),
      loader: "tsx",
    },
    bundle: true,
    format: "esm",
    platform: "node",
    packages: "external",
    jsx: "automatic",
    outfile,
    logLevel: "silent",
  });
  ui = await import(pathToFileURL(outfile).href);
});

const render = (lang: "en" | "fr", direct: boolean, component: string, props: object) =>
  renderToStaticMarkup(
    createElement(ui.TextContext.Provider, { value: wizardText(lang, direct) }, createElement(ui[component], props)) as never,
  );
const progress = (values: object = {}) => ({ backup_mode: null, mode_step: true, mode_locked: null, preselected_mode: null, current_step: "mode", completed: false, data: {}, ...values });
const check = (key: string, code: string | null = null, values: object = {}) => ({ key, code, status: code ? "failed" : "ok", params: {}, commands: [], ...values });

test("the mode step comes right after the account, only for a new installation", () => {
  assert.deepEqual(visibleSteps(true, true, true), ["admin", "mode", "agent", "pve", "notifications", "checks", "done"]);
  assert.deepEqual(visibleSteps(true, false, true), ["admin", "mode", "agent", "pve", "pbs", "notifications", "checks", "done"]);
  for (const direct of [true, false]) {
    assert.ok(!visibleSteps(true, direct).includes("mode"));
    assert.equal(normalizeStep("mode", true, direct), "agent", "an existing installation");
    assert.equal(normalizeStep("mode", true, direct, true), "mode");
    assert.equal(normalizeStep("checks", true, direct), "checks");
    assert.equal(nextStep("notifications", true, direct), "checks");
    assert.equal(previousStep("agent", true, direct, true), "mode");
    assert.equal(previousStep("agent", true, direct), null);
    assert.equal(previousStep("mode", true, direct, true), null, "the account is created");
  }
  assert.equal(previousStep("checks", false, true), "pve");
});

test("nothing is selected by default, and the choice is said to be final", () => {
  for (const lang of LANGS) {
    const text = wizardText(lang, true);
    const markup = render(lang, true, "ModeStep", { progress: progress(), onChosen: noop });
    assert.equal(markup.match(/role="radio"/g)?.length, 2);
    assert.doesNotMatch(markup, /aria-checked="true"/);
    assert.match(markup, /<button[^>]*disabled=""[^>]*>[^<]*(Continuer|Continue)/, "nothing to continue with");
    for (const line of [text.mode.direct.title, text.mode.pbs.title, text.mode.final]) assert.ok(markup.includes(line.replaceAll("'", "&#x27;")), line);
    assert.match(text.mode.final, lang === "fr" ? /définitif/ : /final/);
    assert.match(text.mode.pbs.lines.join(" "), /3\.3/);
  }
});

test("PBO_BACKUP_MODE only preselects; what was chosen wins; a prepared disk locks", () => {
  const checked = (values: object) => /aria-checked="true"[^>]*value="(\w+)"|value="(\w+)"[^>]*aria-checked="true"/.exec(render("en", true, "ModeStep", { progress: progress(values), onChosen: noop }))?.slice(1).find(Boolean);
  assert.equal(checked({ preselected_mode: "pbs" }), "pbs");
  assert.equal(checked({ preselected_mode: "pbs", backup_mode: "direct" }), "direct");
  const locked = render("en", true, "ModeStep", { progress: progress({ backup_mode: "direct", mode_locked: "mode_disk_prepared" }), onChosen: noop });
  assert.ok(locked.includes(wizardText("en", true).mode.locked));
  assert.equal(locked.match(/<button[^>]*role="radio"[^>]*disabled=""/g)?.length, 2);
});

test("the agent step leads back to the choice only when there is one", () => {
  assert.match(render("en", true, "AgentStep", { onNext: noop, onBack: noop }), />Back</);
  assert.doesNotMatch(render("en", true, "AgentStep", { onNext: noop }), />Back</);
});

test("the setup ends only when every check is green", () => {
  assert.equal(checkReady(null), false);
  assert.equal(checkReady([]), false);
  assert.equal(checkReady([check("pve"), check("clock")]), true);
  assert.equal(checkReady([check("pve"), check("clock", "clock_differs")]), false);
  assert.equal(checkReady([check("pve"), check("host_tools", "not_read", { status: "skipped" })]), false);
});

test("every check of the server has its sentence and its label, in both languages", () => {
  const source = readFileSync(join(import.meta.dirname, "../../api/app/services/setup_checks.py"), "utf8");
  const codes = new Set([...source.matchAll(/_failed\(\s*(?:key|"\w+"), "(\w+)"/g)].map((match) => match[1]));
  for (const code of ["agent_refused", "agent_unreachable"]) codes.add(code);
  const keys = [.../ORDER = \(([^)]*)\)/.exec(source)![1].matchAll(/"(\w+)"/g)].map((match) => match[1]);
  assert.ok(codes.size >= 15 && keys.length === 8, `${codes.size} codes, ${keys.length} keys`);
  for (const lang of LANGS) {
    const { problems, labels } = wizardText(lang, false).checks;
    assert.deepEqual([...codes].sort(), Object.keys(problems).sort(), lang);
    assert.deepEqual(keys.sort(), Object.keys(labels).sort(), lang);
  }
});

test("a blocking point names what is missing, with the command as it is", () => {
  const checks = [
    check("pve"),
    check("pve_rights", "pve_rights_missing", { params: { privileges: "SDN.Use" }, commands: [{ where: "host", command: "pveum role modify PBO --privs X" }] }),
    check("agent", "agent_unreachable", { params: { detail: "timed out" } }),
    check("host_tools", "not_read", { status: "skipped" }),
  ];
  for (const lang of LANGS) {
    const text = wizardText(lang, true);
    const markup = render(lang, true, "CheckList", { checks });
    assert.match(markup, /SDN\.Use/);
    assert.match(markup, /pveum role modify PBO --privs X/);
    assert.ok(markup.includes(text.checks.failed(2)));
    assert.deepEqual([...markup.matchAll(/data-state="(ok|failed|pending)"/g)].map((match) => match[1]), ["ok", "failed", "failed", "pending"]);
    assert.doesNotMatch(markup, /PBS|\{\w+\}/);
    assert.equal(checkProblem(check("x", "clock_differs", { params: { seconds: 42 } }), text.checks.problems).includes("42 s"), true);
  }
  assert.match(render("en", true, "ChecksStep", { onBack: noop, onFinish: noop }), /Check again/);
});
