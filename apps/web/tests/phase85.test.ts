// Phase 8.5: restore a machine — which backup, what may start, the run window.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { dictionary } from "../src/i18nDirect.ts";
import { cancelKind } from "../src/runs/cancelModel.ts";
import { isEjectRun, runPercent, runSteps, stepStates, type RunLike } from "../src/runs/runModel.ts";
import type { Restoration, RestoreCopy, RestorePreview } from "../src/types.ts";
import { activitySummary, filterActivity } from "../src/views/activity/activityModel.ts";
import { runKind } from "../src/views/disks/diskModel.ts";
import { canReplace, canStart, copiesFor, defaultCopy, isSelectable, issueDetail, machinesOf } from "../src/views/restore/restoreModel.ts";

const LANGS = ["en", "fr"] as const;
const copy = (name: string, overrides: Partial<RestoreCopy> = {}): RestoreCopy => ({
  copy: name,
  guest: "vm/100",
  name: "web",
  at: "2026-12-24T10:00:00Z",
  size_bytes: 1024 ** 3,
  foreign: false,
  verified: "ok",
  verified_at: null,
  restorable: true,
  disk_id: 1,
  disk_name: "Rotation A",
  connected: true,
  mounted: true,
  exists: true,
  ...overrides,
});
const preview = (overrides: Partial<RestorePreview> = {}): RestorePreview => ({
  copy: "a",
  guest: "vm/100",
  name: "web",
  at: "2026-12-24T10:00:00Z",
  size_bytes: 1,
  foreign: false,
  verified: "ok",
  needs_mount: false,
  replace: false,
  vmid: "104",
  next_vmid: "104",
  original: { vmid: "100", name: "web", running: false, same_type: true, here: true },
  unique: true,
  storage: null,
  original_storages: ["local-lvm"],
  original_available: true,
  storages: [],
  targets: [],
  not_restored: [],
  current_name: null,
  snapshots: [],
  missing: [],
  reasons: [],
  warnings: [],
  ...overrides,
});
const restoration = (overrides: Partial<Restoration> = {}): Restoration => ({
  copy_name: "vzdump-qemu-100-2026_12_24-10_00_00.vma.zst",
  guest: "vm/100",
  target: "vm/104",
  name: "web",
  replace: false,
  unique: true,
  status: "running",
  percent: 40,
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
  disk_id: 1,
  kind: "restore",
  status: "running",
  started_at: "2026-12-24T10:00:00",
  finished_at: null,
  current_step: "restore",
  progress_percent: 40,
  source_datastore: null,
  target_path: "/mnt/pbo/x",
  restoration: restoration(),
  ...overrides,
});

test("machines and backups: deleted machines are kept, damaged and unplugged backups cannot be chosen", () => {
  const copies = [
    copy("gone", { guest: "ct/101", name: "dns", exists: false }),
    copy("bad", { verified: "damaged" }),
    copy("far", { connected: false, disk_id: 2 }),
    copy("new", { verified: null }),
    copy("old"),
  ];
  assert.deepEqual(machinesOf(copies).map((item) => [item.guest, item.exists]), [["vm/100", true], ["ct/101", false]]);
  const own = copiesFor(copies, "vm/100", 2);
  assert.deepEqual(own.map((item) => item.copy), ["far", "bad", "new", "old"], "the disk asked first");
  assert.deepEqual(own.filter(isSelectable).map((item) => item.copy), ["new", "old"]);
  assert.equal(defaultCopy(own)?.copy, "old", "a verified one first");
  assert.equal(defaultCopy(own, "new")?.copy, "new");
  assert.equal(defaultCopy(own, "bad")?.copy, "old", "never a damaged one, even asked");
  assert.equal(defaultCopy([copies[1]]), null);
});

test("what may start: no refusal, disk mounted, exact name and snapshots for a replacement", () => {
  assert.ok(canStart(preview(), "", false));
  assert.ok(!canStart(null, "", false) && !canStart(preview({ needs_mount: true }), "", false));
  assert.ok(!canStart(preview({ reasons: [{ code: "space_short", message: "x" }] }), "", false));
  const replace = preview({ replace: true, current_name: "web", vmid: "100" });
  assert.ok(!canStart(replace, "", false) && !canStart(replace, "Web", false) && canStart(replace, "web", false));
  const snapshots = { ...replace, snapshots: ["before"] };
  assert.ok(!canStart(snapshots, "web", false) && canStart(snapshots, "web", true));
  assert.ok(canReplace(preview()));
  assert.ok(!canReplace(preview({ foreign: true })) && !canReplace(preview({ original: null })));
  assert.ok(!canReplace(preview({ original: { vmid: "100", name: "x", running: false, same_type: false, here: true } })));
  assert.equal(issueDetail({ code: "pve_permission_missing", message: "", privileges: "VM.Allocate" }, "en"), "VM.Allocate");
});

test("every refusal, warning and outcome of the API has its text, in both languages", () => {
  const services = join(import.meta.dirname, "..", "..", "api", "app", "services");
  const plan = readFileSync(join(services, "restore_plan.py"), "utf8");
  const service = readFileSync(join(services, "guest_restores.py"), "utf8") + readFileSync(join(services, "direct_restore.py"), "utf8");
  const reasons = [...plan.matchAll(/\breason\(\s*"(\w+)"/g)].map((match) => match[1]);
  const outcomes = ["removed", "left", "unsure", "intact", "locked", "lost"];
  for (const code of outcomes) assert.ok(service.includes(`"${code}"`), code);
  assert.ok(reasons.length > 15);
  const failures = [...service.matchAll(/CopyFailure\(\s*"(restore_\w+)"/g)].map((match) => match[1]);
  assert.ok(failures.length > 3);
  for (const lang of LANGS) {
    const text = dictionary(lang, "direct").restore;
    for (const code of reasons.filter((code) => code !== "pbs_unreachable")) assert.ok(code in text.reasons || code in text.warnings, `${lang} ${code}`);
    for (const code of outcomes) assert.ok(code in text.outcome, `${lang} ${code}`);
    for (const code of failures) assert.ok(code in text.failure, `${lang} ${code}`);
  }
});

test("a restore is a run of its own: steps, percentage, cancel, history, activity", () => {
  const states = (value: RunLike) => runSteps(value).map((key, index) => `${key}:${stepStates(value, [])[index]}`);
  assert.deepEqual(runSteps(run()), ["detect", "mount", "verify", "restore", "eject"]);
  assert.equal(states(run())[3], "restore:active");
  assert.equal(states(run({ current_step: "vzdump" }))[3], "restore:active", "the lines of the Proxmox task");
  assert.equal(states(run({ status: "failed", current_step: "restore_failed" }))[3], "restore:failed");
  assert.equal(states(run({ status: "failed", current_step: "restore_copy_damaged" }))[2], "verify:failed");
  assert.ok(!isEjectRun(run()));
  const early = runPercent(run({ progress_percent: 10 }))!;
  const late = runPercent(run({ progress_percent: 90 }))!;
  assert.ok(early < late && late < 100);
  assert.equal(cancelKind(run()), "restore");
  assert.equal(cancelKind({ verify_only: true } as never), "verify");
  assert.equal(runKind(run() as never), "restore");
  const item = (status: string, detail: string | null = null) => ({ id: "r", type: "restore", status, detail, at: "2026-12-24T10:00:00" }) as never;
  for (const lang of LANGS) {
    const t = dictionary(lang, "direct");
    assert.ok(activitySummary(item("success"), t.activityV2.summary as never, {}, lang).length > 0);
  }
  assert.equal(filterActivity([item("success")], { type: "runs", state: "", diskId: null, days: 30, query: "" } as never, new Date("2026-12-25T00:00:00Z")).length, 1);
});

// --- Rendered -------------------------------------------------------------------------
let ui: Record<string, any>;
before(async () => {
  const outfile = join(import.meta.dirname, ".build", "phase85.mjs");
  await build({
    stdin: {
      contents: [
        'export { RestoreReport } from "./src/views/restore/RestoreReport";',
        'export { diskMenuKeys } from "./src/views/disks/diskMenu";',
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
const report = (item: Restoration, running = false, lang: "en" | "fr" = "en") =>
  renderToStaticMarkup(createElement(ui.RestoreReport, { item, diskId: 1, running, onAgain: () => undefined, language: lang, t: dictionary(lang, "direct") }));

test("run window: « not started » and the link at the end, what is left after a failure", () => {
  const done = report(restoration({ status: "done", url: "https://pve:8006/#v1:0:=qemu%2F104" }));
  assert.match(done, /It is not started/);
  assert.match(done, /href="https:\/\/pve:8006\/#v1:0:=qemu%2F104"/);
  assert.ok(!done.includes("data-restore-again"));
  const left = report(restoration({ status: "failed", outcome: "left", commands: ["qm unlock 104", "qm destroy 104"] }), false, "fr");
  assert.match(left, /<code[^>]*>qm destroy 104<\/code>/);
  assert.ok(left.includes("data-restore-again"));
  const lost = report(restoration({ status: "failed", replace: true, target: "vm/100", outcome: "lost" }));
  assert.match(lost, /no longer usable/);
  assert.match(lost, /Restore again/);
  assert.match(report(restoration({ status: "failed", clean_pending: true })), /cannot say yet/);
  assert.ok(!report(restoration(), true).includes("data-restore-again"));
});

test("the run window, in the shell, can open the restore window again", () => {
  const app = readFileSync(join(import.meta.dirname, "..", "src", "App.tsx"), "utf8");
  assert.ok(app.indexOf("<CommandsProvider") < app.indexOf("<AppShellV2"), "commands around the shell");
});

test("a disk only offers the action in direct mode: in PBS mode the backups come from PBS", () => {
  const disk = { id: 1, serial_number: "A", connected: true, trusted: true, direct_disk: { state: "mounted", encrypted: true, recovery_set: true, storage_id: "pbo-x", storage_enabled: true, operation: null } };
  const keys = (mode: string) => ui.diskMenuKeys(disk, [], mode).map((item: { key: string }) => item.key);
  assert.ok(keys("direct").includes("restore") && !keys("pbs").includes("restore"));
});
