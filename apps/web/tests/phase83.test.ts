// Phase 8.3: BACKUP_MODE=direct — states, actions, live steps, coded errors,
// recovery key, and what the PBS mode shows and this one does not.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { translations } from "../src/i18n.ts";
import { dictionary } from "../src/i18nDirect.ts";
import { ApiError, noticeFromError } from "../src/notices.ts";
import { nextStep, normalizeStep, previousStep, visibleSteps } from "../src/setup/logic.ts";
import type { DirectDiskInfo, DirectOperation } from "../src/types.ts";
import { integrations } from "../src/views/dashboard/dashboardModel.ts";
import {
  directActions,
  directMessage,
  directView,
  followedOperation,
  issueOf,
  newRecoveryKey,
  operationSteps,
  RECOVERY_KEY_FORMAT,
  recoveryFile,
  recoveryFileName,
} from "../src/views/disks/directModel.ts";
import { diskActions } from "../src/views/disks/diskModel.ts";

const REPO = join(import.meta.dirname, "..", "..", "..");
const LANGS = ["en", "fr"] as const;

function info(overrides: Partial<DirectDiskInfo> = {}): DirectDiskInfo {
  return {
    state: "mounted",
    encrypted: true,
    recovery_set: true,
    volume_missing: false,
    resumable: false,
    storage_id: "pbo-wxd2da1l1e7c",
    storage_enabled: true,
    storage_error: null,
    operation: null,
    ...overrides,
  };
}
const operation = (overrides: Partial<DirectOperation> = {}): DirectOperation => ({ kind: "prepare", status: "running", step: "check", started_at: "2026-12-24T10:00:00Z", ...overrides });
const disk = (direct: DirectDiskInfo | null, overrides = {}) => ({ connected: true, trusted: true, reject_reason: null, direct_disk: direct, ...overrides });

// --- Model ------------------------------------------------------------------------
test("states: to prepare, ready, locked, mounted; the operation in progress wins; ejected and unplugged stay the common ones", () => {
  assert.equal(directView(disk(null), "approved"), "unprepared");
  for (const state of ["ready", "locked", "mounted"] as const) assert.equal(directView(disk(info({ state })), "approved"), state);
  assert.equal(directView(disk(info({ operation: operation() })), "new"), "busy");
  assert.equal(directView(disk(info({ operation: operation({ kind: "clean" }) })), "approved"), "mounted", "PBO's own cleaning is not shown");
  for (const status of ["ejected", "unplugged", "pulled", "rejected", "ignored"]) assert.equal(directView(disk(info({ state: "locked" })), status), null);
});

test("actions: prepare a new disk, mount a prepared one, a recovery key only when encrypted; a backup once it is prepared", () => {
  assert.deepEqual(directActions(disk(null), "new"), ["prepare"]);
  assert.deepEqual(directActions(disk(info({ state: "unprepared" })), "approved"), ["prepare"]);
  assert.deepEqual(directActions(disk(info({ state: "locked" })), "approved"), ["mount", "prepareAgain", "recoveryKey"]);
  assert.deepEqual(directActions(disk(info({ state: "ready", encrypted: false })), "approved"), ["mount", "prepareAgain"]);
  assert.deepEqual(directActions(disk(info()), "approved"), ["recoveryKey"], "a mounted disk is ejected first");
  for (const status of ["ejected", "unplugged", "rejected", "running"]) assert.deepEqual(directActions(disk(info()), status), []);
  const common = { id: 1, serial_number: "S", display_name: "D", capacity_gb: 1, connected: true, trusted: true };
  assert.deepEqual(diskActions(common, "approved", "direct"), ["eject", "rescan"]);
  assert.deepEqual(diskActions({ ...common, direct_disk: info({ state: "unprepared" }) }, "approved", "direct"), ["eject", "rescan"]);
  // The run mounts a locked disk by itself.
  for (const state of ["ready", "locked", "mounted"] as const) assert.deepEqual(diskActions({ ...common, direct_disk: info({ state }) }, "approved", "direct"), ["backup", "eject", "rescan"]);
  assert.deepEqual(diskActions(common, "approved"), ["backup", "eject", "rescan"], "PBS mode: unchanged");
});

test("live steps: they never go back when the mount follows the preparation, and none is about encryption on a plain disk", () => {
  const states = (op: DirectOperation, encrypted: boolean, reached = 0) => operationSteps(op, encrypted, reached).steps.map((step) => `${step.key}:${step.state}`);
  assert.deepEqual(states(operation({ step: "encrypt" }), true).slice(0, 5), ["check:done", "wipe:done", "partition:done", "encrypt:active", "recovery_key:upcoming"]);
  const { index } = operationSteps(operation({ step: "format" }), true, 0);
  assert.ok(states(operation({ step: "check" }), true, index).includes("format:active"));
  assert.ok(!states(operation({ step: "format" }), false).some((step) => /encrypt|recovery_key|unlock/.test(step)));
  assert.ok(states(operation({ status: "failed", step: "format" }), true).includes("format:failed"));
  assert.ok(states(operation({ status: "done", step: "storage" }), true).every((step) => step.endsWith(":done")));
});

test("the dialog follows the operation it asked for, not an older one", () => {
  const asked = operation({ started_at: "2026-12-24T10:00:00Z" });
  const older = operation({ started_at: "2026-12-24T09:00:00Z", status: "failed" });
  assert.equal(followedOperation(older, asked), asked);
  const live = operation({ step: "format" });
  assert.equal(followedOperation(live, asked), live);
  assert.equal(followedOperation(live, null), null);
});

test("recovery key: the server's format, 200 random bits, never twice the same", () => {
  const server = readFileSync(join(REPO, "apps/api/app/services/direct_disks.py"), "utf8");
  assert.ok(server.includes('re.compile(r"[0-9A-HJKMNP-TV-Z]{5}(?:-[0-9A-HJKMNP-TV-Z]{5}){7}")'), "same format on both sides");
  const keys = Array.from({ length: 200 }, () => newRecoveryKey());
  assert.ok(keys.every((key) => RECOVERY_KEY_FORMAT.test(key)));
  assert.equal(new Set(keys).size, 200);
  assert.equal(new Set(keys.join("").replaceAll("-", "")).size, 32, "every character is used");
  assert.throws(() => newRecoveryKey(() => { throw new Error("no randomness"); }));
});

test("recovery file: the key and how to open the disk without PBO, in both languages", () => {
  const key = newRecoveryKey();
  for (const lang of LANGS) {
    const file = recoveryFile(translations[lang].direct.recovery.file, { name: "Rotation {key} A", serial: "WX-1", key, date: "24/12/2026" });
    assert.ok(file.includes(key) && file.includes("Rotation {key} A") && file.includes("WX-1") && file.includes("24/12/2026"));
    assert.ok(file.includes("cryptsetup open") && file.includes("mount -o ro"));
  }
  assert.equal(recoveryFileName("WX/D 1../é"), "pbo-recovery-key-WX_D_1.._.txt");
});

test("errors: values are readable, an unknown code keeps the server's text", () => {
  const fr = translations.fr.direct.errors;
  assert.equal(
    directMessage({ code: "disk_in_use", message: "", params: { users: [{ pid: 42, name: "bash" }, { name: "smbd" }] } }, fr, "fr"),
    "Le disque est utilisé par bash (42), smbd. Rien n’a été démonté : arrêtez ce programme, puis réessayez.",
  );
  assert.match(directMessage({ code: "passed_to_guest", message: "", params: { guests: [{ type: "qemu", vmid: 100 }, { type: "lxc", vmid: 101 }] } }, fr, "fr"), /VM 100, CT 101/);
  assert.match(directMessage({ code: "disk_too_small", message: "", params: { size_gb: 14.9, min_size_gb: 32 } }, fr, "fr"), /14,9 Gio, minimum 32 Gio/);
  assert.equal(directMessage({ code: "brand_new", message: "Server text." }, fr, "fr"), "Server text.");
  const error = new ApiError("x", 409, "disk_in_use", { code: "disk_in_use", message: "x", params: { users: [] } });
  assert.deepEqual(issueOf(error), { code: "disk_in_use", message: "x", params: { users: [] } });
  assert.deepEqual(noticeFromError(error).params, { users: [] }, "the toast of a refused eject names the program");
  assert.equal(issueOf(new Error("boom")), null);
});

test("every code and step of the host agent and of the API is translated", () => {
  const agent = readFileSync(join(REPO, "apps/agent/src/agent/direct_disk.py"), "utf8");
  const api = ["direct_disks", "direct_storage", "direct_verify", "direct_retention"].map((name) => readFileSync(join(REPO, `apps/api/app/services/${name}.py`), "utf8")).join("\n");
  const codes = new Set([...`${agent}\n${api}`.matchAll(/(?:DirectDiskError|DirectFailure|StorageError|_must|refuse|add)\(\s*"([a-z_0-9]+)"/g)].map((match) => match[1]));
  const steps = new Set([...agent.matchAll(/step\("(\w+)"\)/g), ...api.matchAll(/_step\(db, disk, "(\w+)"\)/g)].map((match) => match[1]));
  assert.ok(codes.size > 45 && steps.size > 10, `${codes.size} codes, ${steps.size} steps`);
  for (const lang of LANGS) {
    const text = translations[lang].direct;
    assert.deepEqual([...codes].filter((code) => !(code in text.errors)), [], lang);
    assert.deepEqual([...steps].filter((step) => !(step in text.step)), [], lang);
  }
});

test("wizard: no PBS step in direct mode, a stored one resumes after it; PBS mode unchanged", () => {
  assert.deepEqual(visibleSteps(true, true), ["admin", "agent", "pve", "notifications", "checks", "done"]);
  assert.equal(nextStep("pve", true, true), "notifications");
  assert.equal(nextStep("pve", false, true), "checks");
  assert.equal(previousStep("notifications", true, true), "pve");
  assert.equal(normalizeStep("pbs", true, true), "notifications");
  assert.equal(nextStep("pve"), "pbs");
  assert.equal(normalizeStep("pbs"), "pbs");
});

test("dashboard: PBS is not an integration of the direct mode", () => {
  assert.deepEqual(integrations({ pve: true, agent: true }), { items: [{ key: "pve", ok: true }, { key: "agent", ok: true }], allOk: true });
  assert.equal(integrations({ pve: true, pbs: false, agent: true }).items.length, 3);
});

// --- Components ---------------------------------------------------------------------
// eslint-disable-next-line @typescript-eslint/no-explicit-any
let ui: Record<string, any>;

before(async () => {
  const web = join(import.meta.dirname, "..");
  const outfile = join(import.meta.dirname, ".build", "phase83.mjs");
  await build({
    stdin: {
      contents: [
        'export { InspectionStep, RecoveryKeyStep, OperationProgress } from "./src/views/disks/DirectDialogs";',
        'export { DiskCard, DiskDetail } from "./src/views/disks/DisksView";',
        'export { DiskSheetView } from "./src/views/disks/DiskSheetView";',
        'export { diskMenuKeys } from "./src/views/disks/diskMenu";',
        'export { BackupModeProvider } from "./src/backupMode";',
        'export { ToastProvider } from "./src/ui/toast";',
        'export { ConfirmProvider } from "./src/ui/confirm";',
        'export { MemoryRouter, Routes, Route } from "react-router-dom";',
        'export { RunView } from "./src/runs/LiveRunModal";',
        'export { RunMonitorProvider } from "./src/runs/RunMonitor";',
        'export { Dialog } from "./src/components/ui/dialog";',
      ].join("\n"),
      resolveDir: web,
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

const fr = translations.fr;
const fullDisk = {
  id: 7,
  serial_number: "WXD2DA1L1E7C",
  display_name: "Rotation A",
  model_name: "WD Elements",
  capacity_gb: 465,
  connected: true,
  trusted: true,
  status: "known",
  reject_reason: null,
  operator_decision: null,
  handoff_status: null,
  prepared_as_pbs_datastore: false,
  pbs_datastore_name: null,
  direct_disk: info(),
};

function render(child: unknown, mode: "pbs" | "direct" = "direct", path = "/") {
  return renderToStaticMarkup(
    createElement(
      ui.MemoryRouter,
      { initialEntries: [path] },
      createElement(ui.ToastProvider, { closeLabel: "x", viewLabel: "v" }, createElement(ui.ConfirmProvider, { cancelLabel: "x" }, createElement(ui.BackupModeProvider, { value: mode }, child as never))),
    ) as never,
  );
}

const detail = (direct: DirectDiskInfo | null, status = "approved", overrides = {}, mode: "pbs" | "direct" = "direct") =>
  render(
    createElement(ui.DiskDetail, {
      row: { disk: { ...fullDisk, direct_disk: direct, ...overrides }, status },
      runs: [],
      language: "fr",
      t: dictionary("fr", mode),
      onBackup: () => undefined,
      onEject: () => undefined,
      starting: false,
      ejecting: false,
      onRescan: () => undefined,
      rescanning: false,
      onChanged: () => undefined,
    }),
    mode,
  );

test("disk panel: Mount on a locked disk, Eject on a mounted one, the backup button once prepared, nothing about PBS", () => {
  const locked = detail(info({ state: "locked" }));
  assert.ok(locked.includes('data-action="mount"') && locked.includes("Déverrouiller et monter") && locked.includes("Éjecter"));
  const mounted = detail(info());
  assert.ok(!mounted.includes('data-action="mount"') && mounted.includes("Éjecter") && mounted.includes("pbo-wxd2da1l1e7c"));
  for (const markup of [locked, mounted, detail(null), detail(null, "new", { trusted: false })]) {
    assert.ok(!/PBS|datastore|prochaine version/i.test(markup), markup);
  }
  for (const markup of [locked, mounted]) assert.ok(markup.includes("Lancer une sauvegarde"));
  for (const markup of [detail(null), detail(null, "new", { trusted: false })]) assert.ok(!markup.includes("Lancer une sauvegarde"));
  assert.ok(detail(info({ state: "ready", encrypted: false })).includes(">Monter<"));
});

test("disk panel: a new disk is prepared, ignored or rejected; never « formatted at its first backup »", () => {
  const markup = detail(null, "new", { trusted: false });
  assert.ok(markup.includes("Préparer le disque…") && markup.includes("Ignorer ce disque") && markup.includes("Toujours rejeter"));
  assert.ok(!markup.includes("première sauvegarde"));
  const pbs = detail(null, "new", { trusted: false }, "pbs");
  assert.ok(pbs.includes("Formater et approuver") && !pbs.includes("Préparer le disque"), "PBS mode: unchanged");
});

test("disk panel: progress, failure with its reason, missing recovery key, storage problem", () => {
  const busy = detail(info({ operation: operation({ step: "format" }) }));
  assert.ok(busy.includes('role="status"') && busy.includes("Formatage (ext4)"));
  assert.ok(/<button[^>]*disabled=""[^>]*>[^<]*<svg.*?<\/svg>Éjecter/s.test(busy), "no eject while an operation runs");
  const failed = detail(info({ operation: operation({ kind: "eject", status: "failed", code: "disk_in_use", params: { users: [{ name: "bash", pid: 9 }] } }) }));
  assert.ok(failed.includes("bash (9)") && failed.includes('role="alert"'));
  const resumable = detail(info({ state: "unprepared", resumable: true, operation: operation({ status: "failed", code: "interrupted" }) }));
  assert.ok(resumable.includes("Reprendre la préparation…"));
  assert.ok(detail(info({ recovery_set: false })).includes("data-recovery-missing"));
  assert.ok(!detail(info({ recovery_set: false, encrypted: false })).includes("data-recovery-missing"));
  assert.ok(detail(info({ storage_enabled: false, storage_error: "storage_conflict" })).includes("pbo-wxd2da1l1e7c existe mais"));
});

test("disk card: the direct state replaces « Approved »", () => {
  const card = (direct: DirectDiskInfo | null) =>
    render(createElement(ui.DiskCard, { row: { disk: { ...fullDisk, direct_disk: direct }, status: "approved" }, selected: false, onSelect: () => undefined, language: "fr", t: fr }));
  assert.ok(card(null).includes("À préparer"));
  assert.ok(card(info({ state: "ready" })).includes("Prêt"));
  assert.ok(card(info({ state: "locked" })).includes("Verrouillé"));
  assert.ok(card(info({ operation: operation() })).includes("Préparation…"));
  assert.ok(card(info()).includes("Monté") && !card(info()).includes("Approuvé"));
});

test("disk sheet: the contents, a backup, the retention and the verification, without a word about PBS", () => {
  const sheet = (mode: "pbs" | "direct") =>
    render(
      createElement(ui.Routes, null, createElement(ui.Route, { path: "/disks/:id", element: createElement(ui.DiskSheetView, { disks: [fullDisk], runs: [], alerts: [], language: "fr", t: dictionary("fr", mode), onChanged: () => undefined }) })),
      mode,
      "/disks/7",
    );
  const direct = sheet("direct");
  assert.ok(direct.includes('id="contents-title"') && direct.includes("data-sheet-backup") && !/PBS|datastore|Vérifier la copie/.test(direct));
  assert.ok(direct.includes("Vérifier le disque") && direct.includes('id="retention-title"'));
  const pbs = sheet("pbs");
  assert.ok(pbs.includes('id="contents-title"') && pbs.includes("Vérifier la copie") && !pbs.includes("data-direct="));
});

test("disk menu: the direct actions, the same as the buttons", () => {
  const keys = (direct: DirectDiskInfo | null, mode = "direct") => ui.diskMenuKeys({ ...fullDisk, direct_disk: direct }, [], mode).map((item: { key: string }) => item.key);
  assert.deepEqual(keys(info({ state: "locked" })), ["backup", "verify", "restore", "mount", "prepareAgain", "recoveryKey", "eject", "open", "rename", "copySerial", "hide"]);
  assert.ok(!keys(null).includes("backup"), "not prepared yet");
  assert.deepEqual(keys(info(), "pbs").slice(0, 2), ["backup", "verify"]);
  const busy = ui.diskMenuKeys({ ...fullDisk, direct_disk: info({ operation: operation() }) }, [], "direct");
  assert.ok(busy.filter((item: { key: string }) => ["backup", "verify", "eject", "recoveryKey", "hide"].includes(item.key)).every((item: { disabled: boolean }) => item.disabled));
});

const noop = () => undefined;
const inspection = (overrides = {}) => ({
  present: true,
  device: "/dev/sdb",
  size_bytes: 500e9,
  refusals: [],
  content: { empty: false, pbs_datastore: true, content_id: "a".repeat(64), items: [{ kind: "pbs_datastore", part: 1, type: "ext4", label: "rotation", size_bytes: 500e9 }] },
  cryptsetup: true,
  resume: null,
  ...overrides,
});
const inspect = (overrides = {}, props = {}) =>
  render(createElement(ui.InspectionStep, { disk: fullDisk, inspection: inspection(overrides), error: null, encrypt: true, onEncrypt: noop, typed: "", onTyped: noop, onAgain: noop, onNext: noop, onClose: noop, busy: false, language: "fr", t: fr, ...props }));
const submitDisabled = (markup: string) => /<button type="submit"[^>]*disabled=""/.test(markup);

test("prepare: what is found is named, a former PBS datastore too; the disk name must be typed", () => {
  const markup = inspect();
  assert.ok(markup.includes("Ancien datastore PBS") && markup.includes("seront perdues") && markup.includes("rotation"));
  assert.ok(markup.includes('aria-label="Nom du disque"') && submitDisabled(markup));
  assert.ok(submitDisabled(inspect({}, { typed: "rotation a" })), "the exact name");
  assert.ok(!submitDisabled(inspect({}, { typed: "Rotation A" })));
  assert.ok(/<input type="checkbox"[^>]*checked=""/.test(markup), "encryption is on");
});

test("prepare: an empty disk needs no name; a resumed one erases nothing and keeps its encryption", () => {
  const empty = inspect({ content: { empty: true, items: [], pbs_datastore: false, content_id: "b".repeat(64) } });
  assert.ok(empty.includes("Ce disque est vide.") && !empty.includes('aria-label="Nom du disque"') && !submitDisabled(empty));
  const resumed = inspect({ resume: { encrypted: true } });
  assert.ok(resumed.includes("data-resume") && !resumed.includes('aria-label="Nom du disque"') && !submitDisabled(resumed));
  assert.ok(/<input type="checkbox"[^>]*disabled=""/.test(resumed));
});

test("prepare: a refusal leaves no way to go on; a missing cryptsetup gives the command", () => {
  const refused = inspect({ refusals: [{ code: "system_disk", message: "" }, { code: "not_usb", message: "" }] }, { typed: "Rotation A" });
  assert.ok(refused.includes("contient le système") && refused.includes("pas connecté en USB") && !refused.includes('type="submit"'));
  const missing = inspect({ cryptsetup: false }, { typed: "Rotation A" });
  assert.ok(missing.includes("apt install cryptsetup") && submitDisabled(missing));
  assert.ok(!submitDisabled(inspect({ cryptsetup: false }, { typed: "Rotation A", encrypt: false })), "possible without encryption");
});

test("recovery key: shown with copy and download, nothing starts before it is kept", () => {
  const key = newRecoveryKey();
  const step = (kept: boolean) =>
    render(createElement(ui.RecoveryKeyStep, { disk: fullDisk, recoveryKey: key, kept, onKept: noop, intro: fr.direct.recovery.intro, submitLabel: "Go", onSubmit: noop, secondaryLabel: "Retour", onSecondary: noop, busy: false, language: "fr", t: fr }));
  const markup = step(false);
  assert.ok(markup.replaceAll("<wbr/>", "").includes(key), "the text selected is the whole key");
  assert.ok(markup.includes("Copier") && markup.includes("Télécharger") && submitDisabled(markup));
  assert.ok(!submitDisabled(step(true)));
});

test("progress: one line per step with its state for a screen reader; a failure explains and offers to try again", () => {
  const progress = (op: DirectOperation) => render(createElement(ui.OperationProgress, { operation: op, encrypted: true, doneText: fr.direct.prepare.done, hint: "h", onRetry: noop, onClose: noop, language: "fr", t: fr }));
  const running = progress(operation({ step: "encrypt" }));
  assert.ok(running.includes('data-step="encrypt" data-state="active" aria-current="step"') && running.includes('aria-label="en cours"') && running.includes('aria-live="polite"'));
  const failed = progress(operation({ status: "failed", step: "format", code: "disk_changed" }));
  assert.ok(failed.includes("débranché ou remplacé") && failed.includes("Réessayer") && failed.includes("PBO reprend à cet endroit"));
  assert.ok(progress(operation({ status: "done", step: "storage" })).includes("prêt et monté"));
  assert.ok(!failed.includes("data-technical"), "nothing to unfold");
});

test("a mount that fails because of another unit names it; what systemd said is there, folded", () => {
  const params = { units: ["mnt.mount", "cloud-init.service"], detail: "mnt.mount: ActiveState=failed Result=exit-code\n<b>x</b>" };
  const op = operation({ kind: "mount", status: "failed", step: "mount", code: "mount_dependency_failed", message: "m", params });
  const dialog = render(createElement(ui.OperationProgress, { operation: op, encrypted: true, doneText: "", onRetry: noop, onClose: noop, language: "fr", t: fr }));
  for (const markup of [dialog, detail(info({ state: "locked", operation: op }))]) {
    assert.ok(markup.includes("il dépend de mnt.mount, cloud-init.service, qui est en échec"));
    assert.match(markup, /<details[^>]*data-technical[^>]*><summary[^>]*>Détail technique<\/summary><pre[^>]*>mnt\.mount: ActiveState=failed/);
    assert.ok(markup.includes("&lt;b&gt;x") && !/<details[^>]* open/.test(markup));
  }
});

// --- Run modal (both modes) -----------------------------------------------------------
test("run modal: the step shown on the left never has a green check when it failed", () => {
  const icon = (overrides: object) => {
    const run = { id: 1, disk_id: 1, status: "failed", current_step: "eject_not_finished", started_at: "2026-12-24T10:00:00Z", finished_at: "2026-12-24T10:01:00Z", ...overrides };
    const view = createElement(ui.RunMonitorProvider, { diskNames: { 1: "Rotation A" }, groupNames: {} }, createElement(ui.RunView, { run, t: fr, language: "fr" }));
    const markup = render(createElement(ui.Dialog, { open: true }, view));
    return /data-activity-panel="(\w*)".*?data-status-icon="(\w+)"/s.exec(markup)?.slice(1).join(":");
  };
  assert.equal(icon({}), "eject:failed");
  assert.equal(icon({ source_datastore: "main", current_step: "mount_datastore" }), "mount:failed", "a backup, PBS mode");
  assert.equal(icon({ verify_only: true, source_datastore: "main", current_step: "verify_failed" }), "verify:failed");
  assert.equal(icon({ status: "success", current_step: "ejected" }), "eject:success");
  assert.equal(icon({ status: "running", current_step: "eject", finished_at: null }), "eject:running");
});
