// Phase 8.5.1: restore in PBS mode — same window, backups of the main PBS
// datastore, copies of the external disks only shown, no disk in the run.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { dictionary } from "../src/i18nDirect.ts";
import { initialMonitorState, monitorReducer, readPercent, runPercent, runSteps, stepStates, type RunLike } from "../src/runs/runModel.ts";
import type { Restoration, RestoreCopy } from "../src/types.ts";
import { copiesFor, copyKey, defaultCopy, isSelectable, issueDetail, storageValues } from "../src/views/restore/restoreModel.ts";

const LANGS = ["en", "fr"] as const;
const copy = (overrides: Partial<RestoreCopy> = {}): RestoreCopy => ({
  copy: "vm/100/2026-12-24T10:00:00Z",
  guest: "vm/100",
  name: "web",
  at: "2026-12-24T10:00:00Z",
  size_bytes: 1024 ** 3,
  foreign: false,
  verified: null,
  verified_at: null,
  restorable: true,
  datastore: "main",
  disk_id: null,
  disk_name: null,
  connected: true,
  mounted: false,
  exists: true,
  ...overrides,
});
const onDisk = copy({ restorable: false, datastore: "rotation-a", disk_id: 1, disk_name: "Rotation A", size_bytes: null });
const restoration = (overrides: Partial<Restoration> = {}): Restoration => ({
  copy_name: "vm/100/2026-12-24T10:00:00Z",
  guest: "vm/100",
  target: "vm/104",
  name: "web",
  replace: false,
  unique: true,
  status: "running",
  percent: null,
  speed: null,
  written_bytes: null,
  size_bytes: null,
  outcome: null,
  commands: [],
  clean_pending: false,
  code: null,
  reason: null,
  url: null,
  ...overrides,
});
const run = (overrides: Partial<RunLike> = {}): RunLike => ({
  id: 9,
  disk_id: null,
  disk_name: null,
  kind: "restore",
  status: "running",
  started_at: "2026-12-24T10:00:00",
  finished_at: null,
  current_step: "restore",
  progress_percent: 40,
  source_datastore: "main",
  target_path: "pve",
  restoration: restoration(),
  ...overrides,
});

test("a copy on an external disk is listed with its disk, and is never chosen", () => {
  const own = copiesFor([onDisk, copy()], "vm/100");
  assert.equal(own.length, 2);
  assert.notEqual(copyKey(onDisk), copyKey(copy()), "same version, two places");
  assert.ok(!isSelectable(onDisk) && isSelectable(copy()));
  assert.equal(defaultCopy(own)?.disk_id, null);
  assert.equal(defaultCopy([onDisk], onDisk.copy), null);
});

test("steps: no disk to mount nor to eject; PBS verifies only before a replacement", () => {
  const states = (value: RunLike) => runSteps(value).map((key, index) => `${key}:${stepStates(value, [])[index]}`);
  assert.deepEqual(states(run()), ["detect:done", "verify:skipped", "restore:active"]);
  const replace = { restoration: restoration({ replace: true }) };
  assert.deepEqual(states(run({ ...replace, current_step: "verify" })), ["detect:done", "verify:active", "restore:upcoming"]);
  assert.deepEqual(states(run({ ...replace, status: "failed", current_step: "restore_copy_damaged" })), ["detect:done", "verify:failed", "restore:not_run"]);
  assert.deepEqual(states(run({ status: "success", current_step: "success" })), ["detect:done", "verify:skipped", "restore:done"]);
  assert.equal(readPercent(run({ ...replace, current_step: "verify", progress_percent: 30 })), 30);
  assert.ok(runPercent(run({ progress_percent: 10 })) < runPercent(run({ progress_percent: 90 })));
});

test("the events of a run without a disk are followed too", () => {
  const state = monitorReducer(initialMonitorState, { type: "event", eventType: "run.progress", data: { run_id: 9, disk_id: null, status: "running", current_step: "restore" } });
  assert.equal(state.runs[9].disk_id, null);
});

test("the storage to add in Proxmox: every value, the namespace left empty", () => {
  const issue = { code: "pbs_storage_missing", message: "", server: "pbs.lan", port: 8007, datastore: "main", fingerprint: "aa:bb" };
  assert.deepEqual(storageValues(issue).map((item) => [item.key, item.value]), [["server", "pbs.lan"], ["port", "8007"], ["datastore", "main"], ["namespace", null], ["fingerprint", "aa:bb"]]);
  assert.deepEqual(storageValues({ code: "vmid_used", message: "" }), []);
  assert.equal(issueDetail({ code: "copy_encrypted", message: "", storage: "pbs" }, "en"), "pbs");
});

test("every refusal and failure of the PBS mode has its text, in both languages", () => {
  const service = readFileSync(join(import.meta.dirname, "..", "..", "api", "app", "services", "pbs_restore.py"), "utf8");
  const codes = [...service.matchAll(/\breason\(\s*"(\w+)"/g)].map((match) => match[1]);
  assert.ok(codes.length >= 4, codes.join());
  for (const lang of LANGS) {
    const t = dictionary(lang, "pbs");
    const reasons = { ...t.restore.reasons, ...t.restorePbs.reasons };
    for (const code of [...codes, "pbs_unreachable"]) assert.ok(code in reasons, `${lang} ${code}`);
    for (const code of [...service.matchAll(/CopyFailure\(\s*"(restore_\w+)"/g)].map((match) => match[1])) assert.ok(code in t.restore.failure, code);
    assert.ok(!/\b(disk|disque)\b/i.test(t.restorePbs.reasons.copy_missing));
  }
});

// --- Rendered -------------------------------------------------------------------------
let ui: Record<string, any>;
before(async () => {
  const outfile = join(import.meta.dirname, ".build", "phase851.mjs");
  await build({
    stdin: {
      contents: [
        'export { RestoreReport } from "./src/views/restore/RestoreReport";',
        'export { ByHand } from "./src/views/restore/RestoreDialog";',
        'export { cancelText } from "./src/runs/CancelRun";',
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

test("a copy on an external disk: the exact steps, with its datastore and its version", () => {
  for (const lang of LANGS) {
    const html = renderToStaticMarkup(createElement(ui.ByHand, { copy: onDisk, t: dictionary(lang, "pbs") }));
    assert.equal(html.match(/<li/g)?.length, 5);
    for (const part of ["Rotation A", "proxmox-backup-manager datastore mount rotation-a", "proxmox-backup-manager datastore unmount rotation-a", onDisk.copy]) assert.ok(html.includes(part), `${lang} ${part}`);
    assert.ok(!/\{\w+\}/.test(html), "no value left out");
  }
});

test("run window: what is left is said while PBO tries again; cancelling does not speak of a disk", () => {
  const report = (item: Restoration, lang: "en" | "fr" = "en") =>
    renderToStaticMarkup(createElement(ui.RestoreReport, { item, diskId: null, running: false, onAgain: () => undefined, language: lang, t: dictionary(lang, "pbs") }));
  assert.match(report(restoration({ status: "failed", outcome: "left", clean_pending: true })), /tries again by itself/);
  assert.match(report(restoration({ status: "failed", clean_pending: true })), /cannot say yet/);
  assert.match(report(restoration({ status: "failed", code: "copy_missing" }), "fr"), /datastore PBS/);
  assert.match(ui.cancelText(run(), dictionary("en", "pbs")), /stays in PBS/);
  assert.match(ui.cancelText(run({ disk_id: 1 }), dictionary("en", "direct")), /stays on the disk/);
});
