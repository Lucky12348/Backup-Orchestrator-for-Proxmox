// Phase 8.4.1: BACKUP_MODE=direct — how a partial failure ends, verification,
// damaged backups, retention preview.
import assert from "node:assert/strict";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { dictionary } from "../src/i18nDirect.ts";
import { copiedCount, currentMachine, resourceRows, runPercent, runSteps, stepStates, type JournalEntry, type RunLike } from "../src/runs/runModel.ts";
import type { MachineCopy } from "../src/types.ts";

const LANGS = ["en", "fr"] as const;
const PBS_WORDS = /PBS|datastore|synchroni[sz]|snapshot/i;
const GIB = 1024 ** 3;
const START = "2026-12-24T10:00:00";
const copy = (group: string, overrides: Partial<MachineCopy> = {}): MachineCopy => ({
  group,
  name: null,
  status: "done",
  started_at: START,
  finished_at: "2026-12-24T10:02:00",
  size_bytes: GIB,
  written_bytes: GIB,
  percent: null,
  speed: null,
  code: null,
  reason: null,
  verify_result: null,
  verify_code: null,
  verified_at: null,
  excluded: [],
  ...overrides,
});
const run = (overrides: Partial<RunLike> = {}): RunLike => ({
  id: 5,
  disk_id: 7,
  status: "failed",
  started_at: START,
  finished_at: "2026-12-24T11:00:00",
  current_step: "copy_partial",
  progress_percent: 66,
  source_datastore: "pve",
  target_path: "/mnt/pbo/x",
  verify_after_backup: true,
  auto_eject_after_success: true,
  machines: [copy("vm/100"), copy("vm/101"), copy("vm/102"), copy("vm/103"), copy("ct/104", { status: "failed", code: "guest_locked" }), copy("ct/105", { status: "failed", code: "copy_failed" })],
  ...overrides,
});
const entry = (step: string, overrides: Partial<JournalEntry> = {}): JournalEntry => ({ at: null, step, source: "pbo", level: "info", code: null, params: {}, text: "x", count: 1, ...overrides });
const states = (value: RunLike, entries: JournalEntry[] = []) => runSteps(value).map((key, index) => `${key}:${stepStates(value, entries)[index]}`);
const WHOLE = ["mount", "copy", "contents", "verify", "cleanup", "eject"].map((step) => entry(step));

test("a partial failure that went to its end: only the copy failed", () => {
  assert.deepEqual(states(run(), WHOLE), ["detect:done", "mount:done", "sync:failed", "contents:done", "verify:done", "cleanup:done", "eject:done"]);
  assert.deepEqual(states(run({ auto_eject_after_success: false }), WHOLE.slice(0, 5)).slice(5), ["cleanup:done", "eject:skipped"]);
  assert.deepEqual(states(run({ verify_after_backup: false }), WHOLE.filter((item) => item.step !== "verify"))[4], "verify:skipped");
  assert.equal(states(run(), [...WHOLE.slice(0, 5), entry("eject", { level: "err" })])[6], "eject:failed");
  const damaged = run({ current_step: "copy_damaged", machines: [copy("vm/100", { verify_result: "damaged" }), copy("vm/101", { verify_result: "ok" })] });
  assert.deepEqual(states(damaged, WHOLE).slice(2, 6), ["sync:done", "contents:done", "verify:failed", "cleanup:done"]);
});

test("machines copied out of those asked; one deleted in Proxmox is not missing", () => {
  assert.deepEqual(copiedCount(run()), { done: 4, total: 6 });
  assert.deepEqual(copiedCount(run({ machines: [copy("vm/100"), copy("vm/101", { status: "skipped", code: "guest_gone" })] })), { done: 1, total: 1 });
  assert.equal(copiedCount(run({ status: "running", current_step: "copy" })), null);
  assert.equal(copiedCount(run({ verify_only: true })), null);
});

test("reading back: the copy being read, its share of the percentage; the damaged one shows", () => {
  const reading = run({
    status: "running",
    current_step: "verify",
    machines: [
      copy("vm/100", { verify_result: "ok", verified_at: "2026-12-24T10:30:00" }),
      copy("vm/101", { verify_result: "damaged", verified_at: "2026-12-24T10:31:00" }),
      copy("vm/102", { percent: 50, written_bytes: GIB / 2 }),
      copy("vm/103"),
    ],
  });
  assert.deepEqual(resourceRows(reading, []).rows.map((row) => row.state), ["done", "failed", "running", "done"]);
  assert.deepEqual([currentMachine(reading)?.n, currentMachine(reading)?.reading], [3, true]);
  const further = run({ ...reading, machines: reading.machines!.map((machine) => ({ ...machine, percent: null, verified_at: "2026-12-24T10:31:00" })) });
  assert.ok(runPercent(further) > runPercent(reading) && runPercent(reading) > 50);
});

test("a verification run has three steps, waits for the copies it has not read, keeps two copies of a machine apart", () => {
  const old = { started_at: "2026-12-01T10:00:00", verified_at: "2026-12-02T10:00:00", verify_result: "ok" as const };
  const value = run({ status: "running", verify_only: true, current_step: "verify", progress_percent: 40, machines: [copy("vm/100", { ...old, verified_at: "2026-12-24T10:10:00" }), copy("vm/100", { ...old, started_at: "2026-12-08T10:00:00" })] });
  assert.deepEqual(states(value), ["detect:done", "mount:done", "verify:active"]);
  assert.deepEqual(resourceRows(value, []).rows.map((row) => row.state), ["done", "pending"]);
  assert.deepEqual(states(run({ verify_only: true, current_step: "copy_damaged", machines: null }), [entry("verify")]), ["detect:done", "mount:done", "verify:failed"]);
});

// --- Components -----------------------------------------------------------------------
// eslint-disable-next-line @typescript-eslint/no-explicit-any
let ui: Record<string, any>;

before(async () => {
  const outfile = join(import.meta.dirname, ".build", "phase841.mjs");
  await build({
    stdin: {
      contents: [
        'export { DiskSheetView, retentionPreviewText } from "./src/views/disks/DiskSheetView";',
        'export { DiskCopies } from "./src/views/resources/ResourcesView";',
        'export { RunView } from "./src/runs/LiveRunModal";',
        'export { RunMonitorProvider } from "./src/runs/RunMonitor";',
        'export { BackupModeProvider } from "./src/backupMode";',
        'export { ToastProvider } from "./src/ui/toast";',
        'export { ConfirmProvider } from "./src/ui/confirm";',
        'export { MemoryRouter, Route, Routes } from "react-router-dom";',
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
    // The dialog is a portal: rendered in place to read it on the server.
    plugins: [
      {
        name: "inline-dialog",
        setup(builder) {
          builder.onLoad({ filter: /components[\\/]ui[\\/]dialog\.tsx$/ }, () => ({
            contents: [
              'import type { ReactNode } from "react";',
              "const box = ({ children }: { children?: ReactNode }) => <div>{children}</div>;",
              "export { box as Dialog, box as DialogContent, box as DialogTitle, box as DialogDescription };",
            ].join("\n"),
            loader: "tsx",
          }));
        },
      },
    ],
  });
  ui = await import(pathToFileURL(outfile).href);
});

const render = (child: unknown) =>
  renderToStaticMarkup(
    createElement(
      ui.MemoryRouter,
      { initialEntries: ["/disks/7"] },
      createElement(ui.ToastProvider, { closeLabel: "x", viewLabel: "v" }, createElement(ui.ConfirmProvider, { cancelLabel: "x" }, createElement(ui.BackupModeProvider, { value: "direct" }, child as never))),
    ) as never,
  );
const visible = (markup: string) => markup.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");
const modal = (value: RunLike, lang: "en" | "fr" = "fr") =>
  render(createElement(ui.RunMonitorProvider, { diskNames: { 7: "Rotation A" }, groupNames: {} }, createElement(ui.RunView, { run: value, t: dictionary(lang, "direct"), language: lang })));

test("run modal: a finished run counts its machines, no percentage", () => {
  const markup = modal(run());
  assert.match(visible(markup), /4 machines copiées sur 6/);
  assert.ok(!markup.includes("data-percent"), "a percentage would mislead");
  assert.match(visible(modal(run(), "en")), /4 of 6 machines copied/);
  assert.match(visible(modal(run({ machines: [copy("vm/100"), copy("vm/101", { status: "failed" })] }))), /1 machine copiée sur 2/);
  assert.ok(modal(run({ status: "running", current_step: "copy" })).includes("data-percent"));
});

test("run modal: damaged copies, a disk that cannot read; never « Repair », nor PBS", () => {
  const damaged = run({ current_step: "copy_damaged", machines: [copy("vm/100", { verify_result: "damaged", verify_code: "archive_invalid" }), copy("vm/101", { verify_result: "read_error" }), copy("vm/102", { verify_result: "unverified" })] });
  const text = visible(modal(damaged));
  assert.match(text, /des copies sont abîmées/);
  assert.match(text, /vm\/100 abîmée .*vm\/101 erreur de lecture du disque .*vm\/102 1 Gio · non vérifiée/);
  for (const lang of LANGS)
    for (const value of [damaged, run({ verify_only: true, current_step: "copy_damaged" }), run({ verify_only: true, status: "success", current_step: "success" }), run({ verify_only: true, status: "running", current_step: "verify" })])
      assert.ok(!PBS_WORDS.test(visible(modal(value, lang))) && !/Réparer|Repair/.test(visible(modal(value, lang))), visible(modal(value, lang)));
});

const disk = {
  id: 7,
  serial_number: "WXD2DA1L1E7C",
  display_name: "Rotation A",
  model_name: "WD Elements",
  capacity_gb: 465,
  connected: true,
  trusted: true,
  approved: true,
  prepared_as_pbs_datastore: false,
  pbs_datastore_name: null,
  effective_retention: { keep_last: 4 },
  verify_recommended: true,
  unsafe_removal_at: START,
  direct_disk: { state: "mounted", encrypted: true, recovery_set: true, storage_id: "pbo-x", storage_enabled: true, operation: null },
};
const sheet = (overrides = {}, lang: "en" | "fr" = "fr") =>
  render(
    createElement(ui.Routes, null, createElement(ui.Route, { path: "/disks/:id", element: createElement(ui.DiskSheetView, { disks: [{ ...disk, ...overrides }], runs: [], alerts: [], language: lang, t: dictionary(lang, "direct"), onChanged: () => undefined }) })),
  );

test("disk sheet: verification after a removal; damaged backups can be deleted or made again, not repaired", () => {
  assert.ok(sheet().includes("data-verify-banner"));
  const damaged_snapshots = [{ copy_id: 3, group: "vm/100", time: `${START}Z`, file: "vzdump-qemu-100-2026_12_24-10_00_00.vma.zst", kind: "read_error" }];
  for (const lang of LANGS) {
    const markup = sheet({ damaged_snapshots }, lang);
    assert.ok(markup.includes('data-delete-copy="3"') && !markup.includes("data-repair=") && !PBS_WORDS.test(visible(markup)), visible(markup));
  }
  assert.match(visible(sheet({ damaged_snapshots })), /le disque n’a pas pu la lire Sauvegarder à nouveau vm\/100 Supprimer/);
  const locked = sheet({ damaged_snapshots, direct_disk: { ...disk.direct_disk, state: "locked" } });
  assert.match(locked, /<button[^>]*disabled=""[^>]*data-delete-copy="3"/);
});

test("retention: how many backups would go, and whose", () => {
  const t = dictionary("fr", "direct");
  assert.match(ui.retentionPreviewText({ deleted: 3, groups: [{ group: "vm/100", kept: 2, deleted: 2 }, { group: "ct/101", kept: 2, deleted: 1 }, { group: "vm/102", kept: 1, deleted: 0 }] }, t), /supprimera 3 sauvegarde\(s\) : vm\/100 \(2\), ct\/101 \(1\)\./);
  assert.match(ui.retentionPreviewText({ deleted: 0, groups: [] }, t), /ne supprimera rien/);
});

test("resources: a disk whose copies are all damaged says so", () => {
  const markup = render(createElement(ui.DiskCopies, { copies: [{ disk_id: 7, disk_name: "Rotation A", color: null, newest: null, versions: 1, cached_at: `${START}Z`, damaged: 1 }], language: "fr", now: new Date(), t: dictionary("fr", "direct") }));
  assert.match(visible(markup), /1 abîmée\(s\)/);
});
