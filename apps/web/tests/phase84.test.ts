// Phase 8.4: BACKUP_MODE=direct — a backup copied by vzdump: launch dialog,
// steps, machines, end of the run, contents of the disk, and no text about PBS.
import assert from "node:assert/strict";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { translations } from "../src/i18n.ts";
import { dictionary, DIRECT_TEXTS, languageOf } from "../src/i18nDirect.ts";
import {
  currentMachine,
  isDirectRun,
  isEjectRun,
  journalText,
  machinesSummary,
  resourceRows,
  runPercent,
  runStats,
  runSteps,
  stepStates,
  type JournalEntry,
  type RunLike,
} from "../src/runs/runModel.ts";
import type { MachineCopy } from "../src/types.ts";
import { activitySummary } from "../src/views/activity/activityModel.ts";

const LANGS = ["en", "fr"] as const;
/** What a user of this mode must never read. */
const PBS_WORDS = /PBS|datastore|synchroni[sz]|snapshot|backup server/i;

function texts(value: unknown, path = ""): [string, string][] {
  if (typeof value === "string") return [[path, value]];
  return Object.entries(value as object).flatMap(([key, child]) => texts(child, path ? `${path}.${key}` : key));
}

const machine = (group: string, overrides: Partial<MachineCopy> = {}): MachineCopy => ({
  group,
  name: { "vm/100": "web", "ct/101": "dns", "vm/102": "files" }[group] ?? null,
  status: "waiting",
  started_at: null,
  finished_at: null,
  size_bytes: null,
  written_bytes: null,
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
const GIB = 1024 ** 3;
const done = (group: string, size: number, overrides: Partial<MachineCopy> = {}) =>
  machine(group, { status: "done", size_bytes: size, started_at: "2026-12-24T10:00:00", finished_at: "2026-12-24T10:02:00", percent: 100, ...overrides });
const run = (overrides: Partial<RunLike> = {}): RunLike => ({
  id: 5,
  disk_id: 7,
  status: "running",
  started_at: "2026-12-24T10:00:00",
  finished_at: null,
  current_step: "vzdump",
  progress_percent: 40,
  source_datastore: "pve",
  target_path: "/mnt/pbo/wxd2da1l1e7c",
  machines: [done("vm/100", 2 * GIB), machine("ct/101", { status: "running", started_at: "2026-12-24T10:02:00", written_bytes: GIB }), machine("vm/102")],
  ...overrides,
});
const entry = (step: string, overrides: Partial<JournalEntry> = {}): JournalEntry => ({ at: null, step, source: "pbo", level: "info", code: null, params: {}, text: "x", count: 1, ...overrides });
const states = (value: RunLike, entries: JournalEntry[] = []) => runSteps(value).map((key, index) => `${key}:${stepStates(value, entries)[index]}`);

// --- Texts --------------------------------------------------------------------------
test("the texts of the mode replace existing ones, in both languages, with the same values", () => {
  for (const lang of LANGS) {
    const base = new Map(texts(translations[lang]));
    const values = (text: string) => [...text.matchAll(/\{\w+\}/g)].map((match) => match[0]).sort();
    for (const [path, text] of texts(DIRECT_TEXTS[lang])) {
      assert.ok(base.has(path), `${lang}.${path} does not exist`);
      assert.deepEqual(values(text).filter((value) => !values(base.get(path)!).includes(value)), [], path);
      assert.ok(!PBS_WORDS.test(text), `${lang}.${path}`);
    }
    assert.equal(languageOf(dictionary(lang, "direct")), lang);
    assert.equal(languageOf(dictionary(lang, "pbs")), lang);
    assert.equal(dictionary(lang, "pbs"), translations[lang], "PBS mode: the same object, unchanged");
  }
  assert.deepEqual(texts(DIRECT_TEXTS.en).map(([path]) => path).sort(), texts(DIRECT_TEXTS.fr).map(([path]) => path).sort());
});

test("no text of the direct mode names PBS, a datastore nor a synchronization", () => {
  // Codes and steps that only a PBS run gives.
  const never = /^(runModal\.stepSub\.(passthrough|release|repair)|launch\.(estimate\w*|nothingNew|guestAgent\w+|warning\.(verify_required_first|pbs_\w+))|readiness\.(source_|pbs_|verify_failed|verify_api|verify_needs)\w*|direct\.prepare\.(pbsDatastore|contentKind\.pbs_datastore)|runLog\.restore_(verified_by_pbs|verifying|pbs_\w+))$/;
  const codes = /^runLog\.(copy_|restore_|direct_|run_|read_back_|retention_|verify_requested|cleanup_failed|contents_|disk_pulled_(during_copy|after_copy|during_verify)|space_|smart_|usb2_|spin_down|auto_eject(ed|_failed)|cancel_)/;
  for (const lang of LANGS) {
    const shown = texts(dictionary(lang, "direct")).filter(
      ([path]) => (/^(runModal|launch|readiness|direct|restore)\./.test(path) && !never.test(path)) || (codes.test(path) && !never.test(path)),
    );
    assert.ok(shown.length > 300);
    assert.deepEqual(shown.filter(([path, text]) => (path.startsWith("restore.") ? /PBS|datastore|synchroni[sz]|backup server/i : PBS_WORDS).test(text)), [], lang);
    assert.ok(!texts(translations[lang]).some(([, text]) => /prochaine version de PBO|later version of PBO/.test(text)), "backups are there");
  }
});

// --- Steps, machines, percentage ------------------------------------------------------
test("steps of a direct run: no passthrough, the retention last; the PBS mode keeps its own", () => {
  assert.ok(isDirectRun(run()) && isDirectRun(run({ machines: null })) && !isDirectRun(run({ machines: null, target_path: "/mnt/datastore/x" })));
  assert.deepEqual(states(run()), ["detect:done", "mount:done", "sync:active", "contents:upcoming", "verify:upcoming", "cleanup:upcoming", "eject:upcoming"]);
  assert.deepEqual(states(run({ current_step: "direct_mount" })), ["detect:done", "mount:active", "sync:upcoming", "contents:upcoming", "verify:upcoming", "cleanup:upcoming", "eject:upcoming"]);
  assert.deepEqual(states(run({ current_step: "contents" })).slice(2, 4), ["sync:done", "contents:active"]);
  assert.deepEqual(states(run({ status: "failed", current_step: "direct_mount_failed", machines: [] })), ["detect:done", "mount:failed", "sync:not_run", "contents:not_run", "verify:not_run", "cleanup:not_run", "eject:not_run"]);
  assert.deepEqual(states(run({ status: "failed", current_step: "copy_partial" })).slice(1, 4), ["mount:done", "sync:failed", "contents:not_run"]);
  assert.deepEqual(states(run({ status: "success", current_step: "success" }), [entry("contents")]), ["detect:done", "mount:done", "sync:done", "contents:done", "verify:done", "cleanup:skipped", "eject:upcoming"]);
  assert.equal(states(run({ status: "success", current_step: "ejected" }), [entry("contents"), entry("ejected")]).at(-1), "eject:done");
  assert.equal(runSteps(run({ machines: null, target_path: "/mnt/datastore/x" })).length, 7);
});

test("a cancelled run that leaves the disk mounted did not reach the eject", () => {
  const cancelled = run({ status: "failed", current_step: "cancelled" });
  assert.deepEqual(states(cancelled, [entry("copy"), entry("release")]).slice(2), ["sync:failed", "contents:not_run", "verify:not_run", "cleanup:not_run", "eject:not_run"]);
});

test("an eject keeps one step in this mode; a backup is never taken for an eject", () => {
  const eject = run({ machines: null, source_datastore: null, current_step: "eject" });
  assert.ok(isEjectRun(eject, [entry("eject")]));
  assert.ok(!isEjectRun(run({ source_datastore: null, current_step: "eject" }), [entry("eject")]));
});

test("one row per machine; a container has no percentage; no time left is announced", () => {
  const rows = resourceRows(run(), []).rows;
  assert.deepEqual(rows.map((row) => `${row.group}:${row.state}:${row.bytes}`), [`vm/100:done:${2 * GIB}`, `ct/101:running:${GIB}`, "vm/102:pending:null"]);
  assert.equal(rows[1].machine?.percent, null);
  assert.deepEqual([currentMachine(run())?.n, currentMachine(run())?.total], [2, 3]);
  assert.equal(runStats(run(), Date.parse("2026-12-24T10:10:00Z")).remainingSeconds, null);
  const percent = runPercent(run());
  assert.ok(percent > 10 && percent < 90);
  const stopped = resourceRows(run({ status: "failed", machines: [machine("vm/100", { status: "cancelled" }), machine("ct/101", { status: "skipped" }), machine("vm/102", { status: "interrupted" })] }), []);
  assert.deepEqual(stopped.rows.map((row) => row.state), ["skipped", "skipped", "failed"]);
});

test("the end says the size, the duration and what was left out", () => {
  const excluded = [{ volume: "mp0", path: "/srv", reason: "bind_mount" as const }];
  const over = run({ status: "success", machines: [done("vm/100", 2 * GIB), done("ct/101", GIB, { excluded })] });
  assert.equal(machinesSummary(over, translations.fr.direct.run, 840, "fr"), "3 Gio · 14 min · 1 volume non sauvegardé");
  assert.equal(machinesSummary(over, translations.en.direct.run, 840, "en"), "3 GiB · 14 min · 1 volume not saved");
  assert.equal(machinesSummary(run({ machines: [] }), translations.en.direct.run, 1, "en"), null);
});

test("exported journal: the lines of vzdump are marked", () => {
  const text = journalText([entry("vzdump", { source: "proxmox", text: "Starting Backup of VM 100 (qemu)" }), entry("copy", { code: "copy_done", params: { guest: "vm/100", size_bytes: String(GIB), seconds: "12" } })], translations.fr.runLog);
  assert.match(text, /\[Proxmox\] Starting Backup/);
  assert.match(text, /\[PBO\] vm\/100 copiée : 1 (Gio|GiB) en 12 s\./);
});

test("activity: a failure says why in the language of the user", () => {
  const item = { type: "backup", status: "failed", step: "copy_disk_full", message: "The disk is full", progress_percent: null, transferred_bytes: null } as never;
  assert.equal(activitySummary(item, dictionary("fr", "direct").activityV2.summary as never, "fr", translations.fr.direct.failure), "Échec de la sauvegarde : le disque est plein");
});

// --- Components -----------------------------------------------------------------------
// eslint-disable-next-line @typescript-eslint/no-explicit-any
let ui: Record<string, any>;

before(async () => {
  const outfile = join(import.meta.dirname, ".build", "phase84.mjs");
  await build({
    stdin: {
      contents: [
        'export { LaunchBackupDialog } from "./src/views/disks/LaunchBackupDialog";',
        'export { ContentsCard } from "./src/views/disks/DiskSheetView";',
        'export { RunView } from "./src/runs/LiveRunModal";',
        'export { RunMonitorProvider } from "./src/runs/RunMonitor";',
        'export { PortalContainerProvider } from "./src/ui/portal";',
        'export { BackupModeProvider } from "./src/backupMode";',
        'export { ToastProvider } from "./src/ui/toast";',
        'export { ConfirmProvider } from "./src/ui/confirm";',
        'export { MemoryRouter } from "react-router-dom";',
        'export { Dialog } from "./src/components/ui/dialog";',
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

function render(child: unknown, mode: "pbs" | "direct" = "direct") {
  return renderToStaticMarkup(
    createElement(
      ui.MemoryRouter,
      null,
      createElement(ui.ToastProvider, { closeLabel: "x", viewLabel: "v" }, createElement(ui.ConfirmProvider, { cancelLabel: "x" }, createElement(ui.BackupModeProvider, { value: mode }, child as never))),
    ) as never,
  );
}
const visible = (markup: string) => markup.replace(/<[^>]+>/g, " ").replace(/&#x27;/g, "'").replace(/\s+/g, " ");

const disk = {
  id: 7,
  serial_number: "WXD2DA1L1E7C",
  display_name: "Rotation A",
  model_name: "WD Elements",
  capacity_gb: 465,
  connected: true,
  trusted: true,
  prepared_as_pbs_datastore: false,
  pbs_datastore_name: null,
  direct_disk: { state: "mounted", encrypted: true, recovery_set: true, storage_id: "pbo-x", storage_enabled: true, operation: null },
};
const estimate = (overrides = {}) => ({
  needed_bytes: 30 * GIB,
  free_bytes: 400 * GIB,
  new_snapshots: 2,
  new_groups: 1,
  known: false,
  contents_known: true,
  sufficient: true,
  machines: [
    { group: "vm/100", name: "web", bytes: 20 * GIB, maximum: true, excluded: [{ volume: "scsi1", path: "local:vm-100-disk-1", reason: "no_backup" }] },
    { group: "ct/101", name: "dns", bytes: 10 * GIB, maximum: false, excluded: [{ volume: "mp0", path: "/srv/data", reason: "bind_mount" }, { volume: "dev0", path: "/dev/ttyUSB0", reason: "device" }] },
  ],
  ...overrides,
});
const launch = (readiness = {}, lang: "en" | "fr" = "fr", mode: "pbs" | "direct" = "direct") =>
  render(
    createElement(ui.LaunchBackupDialog, {
      disk,
      onClose: () => undefined,
      onStart: () => undefined,
      language: lang,
      t: dictionary(lang, mode),
      initialReadiness: { disk_id: 7, ready: true, pbs_mode: null, reasons: [], warnings: [], estimate: estimate(), ...readiness },
    }),
    mode,
  );

test("launch: the estimate is a maximum, what is left out is named, the verification says what it proves", () => {
  for (const lang of LANGS) {
    const markup = launch({}, lang);
    assert.ok(!PBS_WORDS.test(visible(markup)), visible(markup));
    assert.ok(markup.includes('data-estimate="upper"') && markup.includes('data-excluded="3"'));
    assert.equal((markup.match(/type="checkbox"/g) ?? []).length, 2, "eject at the end, verification");
  }
  const text = visible(launch());
  assert.match(text, /Au plus 30 Gio à copier \(2 machine\(s\)\) · 400 Gio libres/);
  assert.match(text, /web \(vm\/100\) scsi1 : son option « Sauvegarde » est désactivée/);
  assert.match(text, /mp0 : un dossier de l’hôte \(\/srv\/data\)/);
  assert.match(text, /dev0 : un périphérique de l’hôte \(\/dev\/ttyUSB0\)/);
  assert.match(text, /prouve que l’archive est complète et lisible\. Les vérifications suivantes prouvent en plus qu’elle n’a pas changé depuis/);
});

test("launch: an allocated size only warns, real copies refuse, the button follows", () => {
  const start = (markup: string) => /<button type="button"( disabled="")?[^>]*>(?:(?!<button).)*Lancer la sauvegarde/s.exec(markup)?.[1];
  const short = launch({ warnings: [{ code: "space_may_be_short", message: "", needed_gib: 500.5, free_gib: 400 }] });
  assert.match(visible(short), /500,5 Gio au plus, 400 Gio libres/);
  assert.equal(start(short), undefined);
  const refused = launch({ ready: false, reasons: [{ code: "insufficient_space", message: "", needed_gib: 500, free_gib: 400 }], estimate: estimate({ known: true, sufficient: false }) });
  assert.match(visible(refused), /PBO ne supprime rien pour faire de la place/);
  assert.equal(start(refused), ' disabled=""');
});

test("launch: the PBS mode keeps its options", () => {
  const markup = launch({ pbs_mode: "api", estimate: { needed_bytes: GIB, free_bytes: 9 * GIB, new_snapshots: 1, new_groups: 1, known: true, contents_known: true, sufficient: true } }, "fr", "pbs");
  assert.equal((markup.match(/type="checkbox"/g) ?? []).length, 2);
  assert.ok(visible(markup).includes("nouveau(x) snapshot(s)"));
});

const modal = (value: RunLike, lang: "en" | "fr" = "fr") =>
  visible(render(createElement(ui.RunMonitorProvider, { diskNames: { 7: "Rotation A" }, groupNames: {} }, createElement(ui.RunView, { run: value, t: dictionary(lang, "direct"), language: lang }))));

test("run modal: machine 2 of 3, its name, what is written; a container without a percentage of its own", () => {
  const text = modal(run({ current_speed: "120 MiB/s" }));
  assert.match(text, /Machine 2 sur 3 : dns/);
  assert.match(text, /dns 1 Gio écrits · /);
  assert.match(text, /web 2 Gio · 2 min/);
  assert.match(text, /Étape 3 sur 7 · Copie · copie des VM et CT/);
  assert.ok(!PBS_WORDS.test(text), text);
  const vm = modal(run({ machines: [machine("vm/100", { status: "running", started_at: "2026-12-24T10:00:00", percent: 42.6, written_bytes: GIB, speed: "120 MiB/s" })] }));
  assert.match(vm, /web 42 % · 1 Gio écrits · 120 Mio\/s/);
});

test("run modal: a partial failure names the machine and why; what was left out is listed at the end", () => {
  const excluded = [{ volume: "mp0", path: "/srv", reason: "bind_mount" as const }];
  const partial = run({ status: "failed", current_step: "copy_partial", finished_at: "2026-12-24T10:14:00", machines: [done("vm/100", 2 * GIB, { excluded }), machine("ct/101", { status: "failed", code: "guest_locked", reason: "VM is locked" }), done("vm/102", GIB)] });
  const text = modal(partial);
  assert.match(text, /Sauvegarde terminée avec des échecs/);
  assert.match(text, /2 machines copiées sur 3 3 Gio · 14 min · 1 volume non sauvegardé/);
  assert.match(text, /dns une autre tâche la verrouille dans Proxmox échec/);
  assert.match(text, /Proxmox ne sauvegarde pas : vm\/100 mp0 : un dossier de l’hôte \(\/srv\)/);
  assert.ok(!text.includes("Réparer"));
  for (const lang of LANGS)
    for (const value of [partial, run({ status: "success", current_step: "success" }), run({ status: "failed", current_step: "cancelled" }), run({ status: "failed", current_step: "disk_pulled" }), run({ machines: null, target_path: null, current_step: "starting" })])
      assert.ok(!PBS_WORDS.test(modal(value, lang)), modal(value, lang));
});

test("contents of the disk: a file PBO did not create is marked", () => {
  const item = { group: "vm/100", type: "vm", id: "100", name: "web", versions: 3, oldest: "2026-12-01T10:00:00Z", newest: "2026-12-24T10:00:00Z", size_bytes: GIB, foreign: 1 };
  const markup = render(createElement(ui.ContentsCard, { disk, t: dictionary("fr", "direct"), language: "fr", initial: { disk_id: 7, cached_at: "2026-12-24T10:00:00Z", items: [item, { ...item, group: "ct/101", id: "101", foreign: 0 }], total_versions: 6 } }));
  assert.equal((markup.match(/data-foreign=/g) ?? []).length, 1);
  assert.match(visible(markup), /1 non créée\(s\) par PBO/);
  assert.ok(visible(markup).includes("Relire"), "mounted: it can be read again");
});
