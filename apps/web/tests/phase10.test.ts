// Phase 10: updates of PBO from the interface.
import assert from "node:assert/strict";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { translations } from "../src/i18n.ts";
import { dictionary } from "../src/i18nDirect.ts";
import { timeline } from "../src/styles/matrix/model.ts";
import { longestPiece, unbroken } from "../src/styles/phrase/phraseModel.ts";
import { activityState, activitySummary, type ActivityLike } from "../src/views/activity/activityModel.ts";
import { sectionErrors } from "../src/views/settings/settingsModel.ts";
import { canIgnore, isGoingBack, mustReload, pollDelay, updateScreen, updateSteps, type AppUpdate, type UpdatesOverview } from "../src/views/updates/updateModel.ts";

const LANGS = ["en", "fr"] as const;
const update = (overrides: Partial<AppUpdate> = {}): AppUpdate => ({
  id: 1,
  trigger: "manual",
  status: "running",
  from_version: "v1.0.0",
  to_version: "v1.1.0",
  requested_by: "admin",
  code: null,
  message: null,
  notes: "- faster\n<img src=x onerror=alert(1)>",
  created_at: "2026-12-26T10:00:00Z",
  finished_at: null,
  seen: false,
  ...overrides,
});
const overview = (overrides: Partial<UpdatesOverview> = {}): UpdatesOverview => ({
  installed: "v1.0.0",
  available: { version: "v1.1.0", url: "https://github.com/x/y/releases/tag/v1.1.0", published_at: "2026-12-20T10:00:00Z", prerelease: false, notes: "- faster\n<b>bold</b>", notes_truncated: true },
  update_available: true,
  major: false,
  ignored: false,
  can_request: true,
  command: "update",
  diagnostic_command: "journalctl -u pbo-update.service",
  operations: [],
  current: null,
  step: null,
  last: null,
  auto: { enabled: false, last: null },
  ...overrides,
});

let ui: Record<string, any>;
before(async () => {
  const outfile = join(import.meta.dirname, ".build", "updates.mjs");
  await build({
    stdin: {
      contents: `
        export { UpdateProgress, UpdateResult } from "./src/views/updates/UpdateScreen";
        export { UpdateField, operationsText } from "./src/views/updates/UpdateField";
        export { ToastProvider } from "./src/ui/toast";
        export { ConfirmProvider } from "./src/ui/confirm";
        export { MemoryRouter } from "react-router-dom";`,
      resolveDir: join(import.meta.dirname, ".."),
      loader: "tsx",
    },
    bundle: true,
    format: "esm",
    platform: "node",
    jsx: "automatic",
    packages: "external",
    loader: { ".css": "empty", ".woff2": "empty" },
    outfile,
  });
  ui = await import(pathToFileURL(outfile).href);
});
const html = (element: any) =>
  renderToStaticMarkup(createElement(ui.MemoryRouter, null, createElement(ui.ToastProvider, { closeLabel: "x", viewLabel: "y" }, createElement(ui.ConfirmProvider, { defaultCancelLabel: "no" }, element))));

test("the steps: what PBO cannot read while it is stopped is not made up", () => {
  assert.deepEqual(updateSteps(null, true), ["running", "pending", "pending", "pending"]);
  assert.deepEqual(updateSteps("download", true), ["done", "running", "pending", "pending"]);
  assert.deepEqual(updateSteps("close", true), ["done", "done", "running", "pending"]);
  // Stopped since the download was read: the installation, never "restart" nor "done".
  assert.deepEqual(updateSteps("download", false), ["done", "done", "running", "pending"]);
  assert.deepEqual(updateSteps("start", true), ["done", "done", "done", "running"]);
  assert.ok(isGoingBack("undo") && isGoingBack("restart") && !isGoingBack("start"));
});

test("the screen: from the request to a result that was closed", () => {
  assert.equal(updateScreen(null), null);
  assert.equal(updateScreen(overview({ current: update({ status: "waiting" }) })), null); // the pages stay usable
  assert.equal(updateScreen(overview({ current: update({ status: "requested" }) }))?.kind, "progress");
  for (const status of ["success", "failed", "rolled_back"] as const) {
    assert.equal(updateScreen(overview({ last: update({ status }) }))?.kind, "result");
    assert.equal(updateScreen(overview({ last: update({ status, seen: true }) })), null);
  }
  assert.equal(updateScreen(overview({ last: update({ status: "cancelled" }) })), null);
  // The result of the one before never hides the one under way.
  assert.equal(updateScreen(overview({ current: update(), last: update({ status: "failed" }) }))?.kind, "progress");
});

test("the page loads again when another version answers, only then", () => {
  assert.ok(!mustReload(null, overview()));
  assert.ok(!mustReload(overview(), overview({ last: update({ status: "rolled_back" }) })));
  assert.ok(mustReload(overview(), overview({ installed: "v1.1.0" })));
  assert.deepEqual([overview(), overview({ current: update({ status: "waiting" }) }), overview({ current: update() })].map(pollDelay), [null, 10_000, 2000]);
});

test("inbox: only the line of the version still offered can be ignored", () => {
  const line = { event: "app_update_available", title: "PBO v1.1.0 is available" };
  assert.ok(canIgnore(line, overview()));
  assert.ok(!canIgnore({ ...line, title: "PBO v1.0.5 is available" }, overview()));
  assert.ok(!canIgnore({ ...line, event: "app_updated" }, overview()));
  assert.ok(!canIgnore(line, overview({ ignored: true })));
  assert.ok(!canIgnore(line, null));
});

test("both languages have the same texts, for both modes", () => {
  const shape = (value: unknown): unknown => (typeof value === "object" && value ? Object.fromEntries(Object.entries(value).map(([key, item]) => [key, shape(item)])) : [...String(value).matchAll(/\{\w+\}/g)].map(String).sort());
  assert.deepEqual(shape(translations.en.updates), shape(translations.fr.updates));
  for (const lang of LANGS) {
    assert.doesNotMatch(JSON.stringify(translations[lang].updates), /PBS|datastore/);
    assert.ok(dictionary(lang, "direct").readiness.update_in_progress && translations[lang].apiErrors.update_in_progress);
  }
});

test("progress screen: steps, stopped, silent", () => {
  for (const lang of LANGS) {
    const t = translations[lang];
    const render = (props: object) => html(createElement(ui.UpdateProgress, { overview: overview({ current: update(), step: "download" }), update: update(), online: true, silent: false, t, bare: true, ...props }));
    const running = render({});
    assert.equal((running.match(/data-update-step=/g) ?? []).length, 4);
    assert.match(running, /data-update-step="download" data-state="running"/);
    assert.ok(running.includes(t.updates.keepOpen) && !running.includes("journalctl"));
    const stopped = render({ online: false });
    assert.match(stopped, /data-update-step="install" data-state="running"/);
    assert.ok(stopped.includes(t.updates.stopped));
    assert.ok(render({ online: false, silent: true }).includes("journalctl -u pbo-update.service"));
    const back = render({ overview: overview({ current: update(), step: "undo" }) });
    assert.ok(back.includes("v1.0.0") && !back.includes("data-update-step"));
  }
});

test("result screen: the news, or the reason; notes are plain text", () => {
  for (const lang of LANGS) {
    const t = translations[lang];
    const render = (value: AppUpdate) => html(createElement(ui.UpdateResult, { overview: overview(), update: value, onClose: () => undefined, t, bare: true }));
    const ok = render(update({ status: "success" }));
    assert.ok(ok.includes("- faster") && ok.includes("&lt;img src=x") && !ok.includes("<img"));
    const back = render(update({ status: "rolled_back", code: "not_healthy" }));
    assert.ok(back.includes(t.updates.reasons.not_healthy) && back.includes(t.updates.showJournal) && !back.includes("- faster"));
    assert.ok(render(update({ status: "failed", code: "new_code", message: "what root wrote" })).includes("what root wrote"));
  }
});

test("Settings, About: the button, the command, the wait", () => {
  const t = translations.fr;
  const render = (value: UpdatesOverview) => html(createElement(ui.UpdateField, { overview: value, language: "fr", t }));
  const offered = render(overview());
  assert.ok(offered.includes("data-update-start") && offered.includes("&lt;b&gt;bold") && offered.includes(t.updates.notesMore));
  const byHand = render(overview({ can_request: false }));
  assert.ok(!byHand.includes("data-update-start") && byHand.includes(">update</code>"));
  const operations = [{ kind: "backup", run_id: 5, disk_id: 1, disk: "Rotation A" }, { kind: "clean", run_id: null, disk_id: 2, disk: null }];
  const waiting = render(overview({ current: update({ status: "waiting" }), operations }));
  assert.ok(waiting.includes("sauvegarde (Rotation A), opération") && waiting.includes(t.updates.cancel) && !waiting.includes("data-update-start"));
  const nothing = render(overview({ update_available: false }));
  assert.ok(!nothing.includes("data-update-start") && !nothing.includes("data-release-notes"));
  const skipped = render(overview({ auto: { enabled: true, last: { at: "2026-12-26T03:00:00Z", version: "v2.0.0", result: "auto_major" } } }));
  assert.ok(skipped.includes(t.updates.autoReasons.auto_major));
});

test("activity: an update says where it went and why", () => {
  const item = (overrides: object) => ({ id: "u", type: "update", status: "success", at: "2026-12-26T10:00:00Z", duration_seconds: 60, disk_id: null, disk_label: null, run_id: null, planned: false, auto_eject: false, step: null, progress_percent: null, transferred_bytes: null, no_new_data: false, message: null, from_version: "v1.0.0", to_version: "v1.1.0", ...overrides }) as ActivityLike;
  const t = translations.fr;
  const say = (value: ActivityLike) => activitySummary(value, t.activityV2.summary, "fr", t.updates.reasons);
  assert.equal(say(item({})), "PBO mis à jour : v1.0.0 → v1.1.0");
  const back = item({ status: "rolled_back", step: "not_healthy" });
  assert.equal(activityState(back), "failed");
  assert.ok(say(back).includes("retour à v1.0.0") && say(back).includes(t.updates.reasons.not_healthy));
  assert.equal(say(item({ status: "cancelled" })), "Mise à jour vers v1.1.0 annulée");
});

test("settings: the time of the automatic update", () => {
  assert.deepEqual(sectionErrors("updates", { AUTO_UPDATE_TIME: "04:00" }), {});
  for (const AUTO_UPDATE_TIME of ["", "24:00", "4:00"]) assert.deepEqual(sectionErrors("updates", { AUTO_UPDATE_TIME }), { AUTO_UPDATE_TIME: "time" });
});

test("phrase: a name is not cut at its hyphen, unless it is too long for a phone", () => {
  assert.equal(unbroken("dev-debian n’a pas de copie"), "dev-\u2060debian n’a pas de copie");
  assert.equal(longestPiece("dev-debian va bien"), 10);
  const long = "machine-with-a-very-long-name";
  assert.equal(unbroken(long), long);
  assert.equal(longestPiece(long), 7);
  assert.equal(unbroken("a - b"), "a - b");
});

test("matrix: a missed backup is not drawn as a failed one", () => {
  const now = new Date("2026-12-26T12:00:00Z");
  const { marks } = timeline(["failed", "missed", "success"].map((status, index) => ({ id: status, status, starts_at: `2026-12-${20 + index}T10:00:00Z` })), now);
  assert.deepEqual(marks.map((mark) => mark.kind), ["failed", "missed", "past"]);
});
