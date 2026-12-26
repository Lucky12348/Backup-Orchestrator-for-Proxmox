// Live run modal model. Pure functions only (node:test), no runtime import.
// Data: GET /external-backups/runs/{id}, GET /external-backups/runs/{id}/log,
// and the SSE events run.progress / run.log / run.finished.

import type { ExcludedVolume, MachineCopy, Restoration } from "../types.ts";

export type RunStatus = "pending" | "running" | "success" | "failed";

export interface RunLike {
  id: number;
  /** Null: a restore from the PBS datastore, no disk plays a part. */
  disk_id: number | null;
  disk_name?: string | null;
  status: RunStatus;
  started_at: string;
  finished_at?: string | null;
  current_step: string | null;
  progress_message?: string | null;
  progress_percent: number | null;
  total_groups?: number | null;
  completed_groups?: number | null;
  current_group?: string | null;
  downloaded_bytes?: number | null;
  current_speed?: string | null;
  elapsed_seconds?: number | null;
  failed_groups?: { group?: string; reason?: string }[] | null;
  auto_eject_after_success?: boolean;
  message?: string | null;
  source_datastore?: string | null;
  target_datastore?: string | null;
  cancellable?: boolean;
  cancel_requested?: boolean;
  /** Phase 5f: PBS verify after the sync; verify-only run (no copy). */
  verify_after_backup?: boolean | null;
  verify_only?: boolean | null;
  repair?: boolean | null;
  kind?: string | null;
  target_path?: string | null;
  /** Direct mode (Phase 8.4): one copy per machine. */
  machines?: MachineCopy[] | null;
  /** Phase 8.5: the machine put back in Proxmox. */
  restoration?: Restoration | null;
}

export interface JournalEntry {
  at: string | null;
  step: string | null;
  source: "pbo" | "pbs" | "proxmox";
  level: "info" | "ok" | "warn" | "err";
  code: string | null;
  params: Record<string, string>;
  text: string;
  count: number;
}

export const RUN_STEPS = ["detect", "passthrough", "mount", "sync", "cleanup", "verify", "eject"] as const;
/** B45: a verification is a run type of its own: no copy, ends by releasing the disk. */
export const VERIFY_STEPS = ["detect", "passthrough", "mount", "verify", "release"] as const;
/** B47: a repair deletes the damaged versions on the disk, copies them again, verifies them. */
export const REPAIR_STEPS = ["detect", "passthrough", "mount", "repair", "sync", "cleanup", "verify", "release"] as const;
/** Direct mode: the disk stays on the Proxmox host, no passthrough. The retention
 *  comes last: it only follows copies found good. */
export const DIRECT_STEPS = ["detect", "mount", "sync", "contents", "verify", "cleanup", "eject"] as const;
export const DIRECT_VERIFY_STEPS = ["detect", "mount", "verify"] as const;
/** Phase 8.5: one machine back in Proxmox, from a disk. */
export const RESTORE_STEPS = ["detect", "mount", "verify", "restore", "eject"] as const;
/** Phase 8.5.1: from the PBS datastore, no disk to mount nor to eject. */
export const PBS_RESTORE_STEPS = ["detect", "verify", "restore"] as const;
export type RunStepKey = (typeof RUN_STEPS)[number] | "release" | "repair" | "contents" | "restore";
/** not_run (B44): steps after the one that failed were not executed. */
export type StepState = "done" | "active" | "upcoming" | "failed" | "skipped" | "not_run";

const STEP_OF: Record<string, RunStepKey> = {
  starting: "detect",
  handoff_disk: "passthrough",
  inspect_disk: "passthrough",
  prepare_disk: "mount",
  prepare_dedicated_datastore: "mount",
  prepare_external_datastore: "mount",
  destructive_format: "mount",
  create_datastore: "mount",
  mount_datastore: "mount",
  run_export: "sync",
  sync_job: "sync",
  sync: "sync",
  export: "sync",
  // Phase 5f: retention (prune + GC) and contents, then the PBS verify.
  cleanup: "cleanup",
  verify: "verify",
  verify_failed: "verify",
  success: "verify",
  // B47: repair run (delete on the disk only, sync again, verify).
  repair: "repair",
  auto_eject: "eject",
  eject: "eject",
  eject_flush: "eject",
  ejected: "eject",
  eject_not_finished: "eject",
  // B45: end of a verification (unmount + detach, no spin-down).
  release: "eject",
  released: "eject",
  release_failed: "eject",
  // Phase 8.4: direct mode (services/direct_backup.py, engines/direct.py).
  direct_mount: "mount",
  direct_mount_failed: "mount",
  copy: "sync",
  vzdump: "sync",
  copy_partial: "sync",
  copy_failed: "sync",
  copy_disk_full: "sync",
  copy_disk_unavailable: "sync",
  copy_host_restarted: "sync",
  copy_storage_unavailable: "sync",
  copy_proxmox_unreachable: "sync",
  copy_agent_unreachable: "sync",
  copy_damaged: "verify",
  contents: "contents",
  // Phase 8.5: services/direct_restore.py.
  restore: "restore",
  restore_failed: "restore",
  restore_refused: "restore",
  restore_disk_unavailable: "restore",
  restore_proxmox_unreachable: "restore",
  restore_host_restarted: "restore",
  restore_machine_lost: "restore",
  restore_copy_damaged: "verify",
  restore_copy_unverified: "verify",
};

/** PBS mode: reading the contents belongs to the cleanup step. */
function keyOf(step: string | null | undefined, steps: readonly string[]): RunStepKey | undefined {
  const key = step ? STEP_OF[step] : undefined;
  if (key === "sync" && steps.includes("restore")) return "restore"; // the lines of the Proxmox task
  return key === "contents" && !steps.includes("contents") ? "cleanup" : key;
}

/** The run copies to (or ejects) a disk kept on the Proxmox host. */
export function isDirectRun(run: Pick<RunLike, "machines" | "target_path">): boolean {
  return Boolean(run.machines) || (run.target_path ?? "").startsWith("/mnt/pbo/");
}

export function runSteps(run: Pick<RunLike, "verify_only" | "repair" | "machines" | "target_path" | "kind" | "disk_id">): readonly RunStepKey[] {
  if (run.kind === "restore") return run.disk_id === null ? PBS_RESTORE_STEPS : RESTORE_STEPS;
  if (isDirectRun(run)) return run.verify_only ? DIRECT_VERIFY_STEPS : DIRECT_STEPS;
  return run.repair ? REPAIR_STEPS : run.verify_only ? VERIFY_STEPS : RUN_STEPS;
}

/** The step a run is in, whatever its list of steps. */
export function currentStep(run: Pick<RunLike, "current_step" | "verify_only" | "repair" | "machines" | "target_path" | "kind" | "disk_id">): RunStepKey | null {
  return keyOf(run.current_step, runSteps(run)) ?? null;
}

function shortStepIndex(steps: readonly string[], step: string | null | undefined): number {
  if (step === "repair") return steps.indexOf("repair");
  const key = keyOf(step, steps);
  if (!key) return -1;
  return steps.indexOf(key === "eject" ? "release" : key);
}

/** Verification and repair runs: their own step list, ending with Release. */
function verifyStepStates(run: RunLike, entries: JournalEntry[]): StepState[] {
  const steps = runSteps(run) as readonly string[];
  let reached = shortStepIndex(steps, run.current_step);
  for (const entry of entries) reached = Math.max(reached, shortStepIndex(steps, entry.step));
  reached = Math.max(0, reached);
  const release = steps.indexOf("release");
  // B47: the release runs even after a failure: shown as done or failed on its own.
  const released = entries.some((entry) => entry.step === "released");
  return steps.map((_, index) => {
    if (index === release && run.status === "failed" && released) return "done";
    if (run.status === "success") {
      if (index !== release) return "done";
      return entries.some((entry) => shortStepIndex(steps, entry.step) === release && entry.level === "err") ? "failed" : "done";
    }
    // After a failure the release lines are the furthest: the failed step is the one of the error.
    const last = run.status === "failed" && released ? failedStepIndex(steps, run, entries) : reached;
    if (index < last) return "done";
    if (index === last) return run.status === "failed" ? "failed" : "active";
    return run.status === "failed" ? "not_run" : "upcoming";
  });
}

function failedStepIndex(steps: readonly string[], run: RunLike, entries: JournalEntry[]): number {
  const failing = [...entries].reverse().find((entry) => entry.level === "err" && entry.step !== "release" && entry.step !== "released");
  const index = shortStepIndex(steps, failing?.step ?? run.current_step);
  return index >= 0 ? index : steps.indexOf("verify");
}

/** Index in the steps of a backup (-1: known, but not a step of this list). */
export function stepIndex(step: string | null | undefined, steps: readonly RunStepKey[] = RUN_STEPS): number | null {
  // Direct mode: "release" only says that the disk stays mounted, it is not an eject.
  if ((steps === DIRECT_STEPS || steps === RESTORE_STEPS || steps === PBS_RESTORE_STEPS) && step === "release") return null;
  const key = keyOf(step, steps);
  return key ? steps.indexOf(key) : null;
}

/** Furthest step reached, from the journal (the run's own step may be a failure code). */
function reachedIndex(run: RunLike, entries: JournalEntry[]): number {
  const steps = runSteps(run);
  let reached = stepIndex(run.current_step, steps) ?? -1;
  for (const entry of entries) reached = Math.max(reached, stepIndex(entry.step, steps) ?? -1);
  return reached;
}

/** An eject run (no source datastore, only eject steps). */
export function isEjectRun(run: RunLike, entries: JournalEntry[]): boolean {
  if (run.source_datastore || run.machines?.length || run.kind === "restore") return false;
  const list = runSteps(run);
  const steps = entries.map((entry) => stepIndex(entry.step, list)).filter((index): index is number => index !== null);
  const current = stepIndex(run.current_step, list);
  return [...steps, ...(current === null ? [] : [current])].every((index) => index === list.indexOf("eject")) && (steps.length > 0 || current !== null);
}

/** Steps this run does not do: no cleanup (agent mode), no verification
 *  (not asked), no copy (verify-only run). Old runs keep their verify step. */
export function skippedSteps(run: RunLike, entries: JournalEntry[]): Set<number> {
  const steps = runSteps(run);
  // PBS only verifies a backup before it replaces a machine.
  if (run.kind === "restore") return new Set(run.disk_id === null && run.restoration && !run.restoration.replace ? [steps.indexOf("verify")] : []);
  const index = (key: RunStepKey) => steps.indexOf(key);
  const own = (key: RunStepKey) => entries.filter((entry) => entry.step !== "success" && stepIndex(entry.step, steps) === index(key));
  const reached = reachedIndex(run, entries);
  const skip = new Set<number>();
  if (run.verify_only) {
    skip.add(index("sync"));
    skip.add(index("cleanup"));
  }
  const cleanup = own("cleanup");
  if (cleanup.length ? cleanup.every((entry) => entry.code === "cleanup_agent_mode") : reached > index("cleanup") || run.status === "success") {
    skip.add(index("cleanup"));
  }
  const verify = own("verify");
  if (verify.some((entry) => entry.code === "verify_agent_mode") || (run.verify_after_backup === false && !verify.length && !run.verify_only)) {
    skip.add(index("verify"));
  }
  return skip;
}

export function stepStates(run: RunLike, entries: JournalEntry[]): StepState[] {
  if (run.verify_only || run.repair) return verifyStepStates(run, entries);
  const states = rawStepStates(run, entries);
  const skip = skippedSteps(run, entries);
  return states.map((state, index) => (skip.has(index) && (state === "done" || state === "upcoming") ? "skipped" : state));
}

function rawStepStates(run: RunLike, entries: JournalEntry[]): StepState[] {
  const reached = Math.max(0, reachedIndex(run, entries));
  const steps = runSteps(run);
  const eject = steps.indexOf("eject");
  const ended = endedByOutcome(run, entries);
  if (ended) return ended;
  if (isEjectRun(run, entries)) {
    return steps.map((_, index) =>
      index < eject ? "skipped" : run.status === "failed" ? "failed" : run.status === "success" ? "done" : "active",
    );
  }
  return steps.map((_, index) => {
    if (run.status === "success") {
      if (index !== eject) return "done";
      if (reached < eject) return "upcoming"; // eject later, by hand
      // B24: the auto-eject is step 6 of the same run; a failed eject leaves
      // the backup a success but the step failed.
      return entries.some((entry) => stepIndex(entry.step, steps) === eject && entry.level === "err") ? "failed" : "done";
    }
    if (index < reached) return "done";
    if (index === reached) return run.status === "failed" ? "failed" : "active";
    return run.status === "failed" ? "not_run" : "upcoming";
  });
}

/** Direct mode: machines failed or are damaged, but the run went on to its end
 *  (contents, verification, retention, eject). Null: another kind of end. */
function endedByOutcome(run: RunLike, entries: JournalEntry[]): StepState[] | null {
  if (run.status !== "failed" || !isDirectRun(run) || !["copy_partial", "copy_disk_full", "copy_damaged"].includes(run.current_step ?? "")) return null;
  const steps = runSteps(run);
  const reached = reachedIndex(run, entries);
  const failed = new Set<RunStepKey | undefined>([keyOf(run.current_step, steps)]);
  if (run.machines?.some((machine) => machine.status === "failed")) failed.add("sync");
  if (entries.some((entry) => keyOf(entry.step, steps) === "eject" && entry.level === "err")) failed.add("eject");
  return steps.map((key, index) => (failed.has(key) ? "failed" : index <= reached ? "done" : key === "eject" && !run.auto_eject_after_success ? "skipped" : "not_run"));
}

export function isRunning(run: Pick<RunLike, "status"> | null | undefined): boolean {
  return run?.status === "pending" || run?.status === "running";
}

export interface RunStats {
  percent: number;
  transferredBytes: number | null;
  rate: string | null;
  remainingSeconds: number | null;
  elapsedSeconds: number;
}

export function runStats(run: RunLike, nowMs: number): RunStats {
  const percent = run.status === "success" ? 100 : Math.max(0, Math.min(100, run.progress_percent ?? 0));
  const started = Date.parse(run.started_at.endsWith("Z") || /[+-]\d\d:\d\d$/.test(run.started_at) ? run.started_at : `${run.started_at}Z`);
  const ended = run.finished_at ? Date.parse(/Z|[+-]\d\d:\d\d$/.test(run.finished_at) ? run.finished_at : `${run.finished_at}Z`) : nowMs;
  const elapsedSeconds = Number.isNaN(started) ? run.elapsed_seconds ?? 0 : Math.max(0, Math.round((ended - started) / 1000));
  // Direct mode: no time left announced, a container gives no percentage.
  const syncing = isRunning(run) && currentStep(run) === "sync" && !isDirectRun(run);
  const remainingSeconds =
    syncing && percent > 1 && percent < 100 ? Math.round((elapsedSeconds * (100 - percent)) / percent) : null;
  return {
    percent,
    transferredBytes: run.downloaded_bytes ?? null,
    rate: run.current_speed ?? null,
    remainingSeconds,
    elapsedSeconds,
  };
}

export type ResourceState = "done" | "running" | "pending" | "failed" | "skipped";

export interface ResourceRow {
  group: string; // "ct/101"
  kind: string; // "ct" | "vm" | "host"
  id: string; // "101"
  state: ResourceState;
  bytes: number | null;
  snapshots: number;
  noChanges: boolean;
  /** Direct mode: the copy of this machine, as the server follows it. */
  machine?: MachineCopy;
}

const MACHINE_STATE: Record<MachineCopy["status"], ResourceState> = {
  waiting: "pending",
  running: "running",
  done: "done",
  failed: "failed",
  interrupted: "failed",
  cancelled: "skipped",
  skipped: "skipped",
};

export function isDamaged(machine: Pick<MachineCopy, "verify_result">): boolean {
  return machine.verify_result === "damaged" || machine.verify_result === "read_error";
}

/** Seconds a machine took (or has been taking until `nowMs`). */
export function machineSeconds(machine: MachineCopy, nowMs: number): number | null {
  const start = stampMs(machine.started_at);
  if (start === null) return null;
  return Math.max(0, Math.round(((stampMs(machine.finished_at) ?? nowMs) - start) / 1000));
}

/** Everything Proxmox leaves out of the machines of a run. */
export function excludedVolumes(machines: readonly { group: string; excluded: ExcludedVolume[] }[] | null | undefined): { group: string; excluded: ExcludedVolume }[] {
  return (machines ?? []).flatMap((machine) => machine.excluded.map((excluded) => ({ group: machine.group, excluded })));
}

/** Being read back from the disk: only then does a finished copy have a percentage. */
function isRead(run: RunLike, machine: MachineCopy): boolean {
  return isRunning(run) && currentStep(run) === "verify" && machine.status === "done" && machine.percent !== null;
}

/** Read back by this very run (a verification run lists copies of earlier runs). */
function readByRun(run: RunLike, machine: MachineCopy): boolean {
  const at = stampMs(machine.verified_at);
  return at !== null && at >= (stampMs(run.started_at) ?? 0);
}

/** The machine being copied or read back, with its rank: "3 of 8". */
export function currentMachine(run: RunLike): { n: number; total: number; machine: MachineCopy; reading: boolean } | null {
  const machines = run.machines ?? [];
  const index = machines.findIndex((machine) => machine.status === "running" || isRead(run, machine));
  return index < 0 ? null : { n: index + 1, total: machines.length, machine: machines[index], reading: machines[index].status === "done" };
}

/** A finished run shows this instead of a percentage. A machine deleted in
 *  Proxmox meanwhile is not one that is missing. */
export function copiedCount(run: RunLike): { done: number; total: number } | null {
  const machines = (run.machines ?? []).filter((machine) => machine.code !== "guest_gone");
  return isRunning(run) || run.verify_only || !machines.length ? null : { done: machines.filter((machine) => machine.status === "done").length, total: machines.length };
}

/** "12,4 Gio · 14 min · 1 volume not saved" (after "3 of 3 machines copied"). */
export function machinesSummary(
  run: RunLike,
  texts: { excludedOne: string; excludedMany: string },
  seconds: number,
  lang: "fr" | "en",
): string | null {
  const machines = run.machines ?? [];
  if (!machines.length) return null;
  const done = machines.filter((machine) => machine.status === "done");
  const excluded = excludedVolumes(machines).length;
  return [
    done.length ? formatBytes(done.reduce((sum, machine) => sum + (machine.size_bytes ?? 0), 0), lang) : null,
    formatDuration(seconds, lang),
    excluded ? (excluded === 1 ? texts.excludedOne : texts.excludedMany.replace("{n}", String(excluded))) : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

const GROUP_RE = /^\[((vm|ct|host)\/([^\]\s]+))\]:\s*(.*)$/;
const DOWNLOADED_RE = /downloaded\s+(\d+(?:\.\d+)?)\s*(B|KiB|MiB|GiB|TiB)\b/i;
const UNIT: Record<string, number> = { b: 1, kib: 1024, mib: 1024 ** 2, gib: 1024 ** 3, tib: 1024 ** 4 };

/** VM/CT groups of the sync, from the PBS lines "[ct/101]: …" of the journal. */
export function resourceRows(run: RunLike, entries: JournalEntry[]): { rows: ResourceRow[]; pending: number } {
  if (run.machines?.length) {
    const machines = run.machines.map((machine): ResourceRow => {
      const [kind, id] = machine.group.split("/");
      const bytes = machine.status === "done" ? machine.size_bytes : machine.written_bytes;
      let state = MACHINE_STATE[machine.status] ?? "pending";
      if (isRead(run, machine)) state = "running";
      else if (run.verify_only && !readByRun(run, machine)) state = "pending";
      else if (isDamaged(machine)) state = "failed";
      return { group: machine.group, kind, id, state, bytes, snapshots: 0, noChanges: false, machine };
    });
    return { rows: machines, pending: 0 };
  }
  const order: string[] = [];
  const rows = new Map<string, ResourceRow>();
  for (const entry of entries) {
    if (entry.source !== "pbs") continue;
    const match = GROUP_RE.exec(entry.text);
    if (!match) continue;
    const [, group, kind, id, rest] = match;
    if (!rows.has(group)) {
      order.push(group);
      rows.set(group, { group, kind, id, state: "pending", bytes: null, snapshots: 0, noChanges: false });
    }
    const row = rows.get(group)!;
    if (/\bsync snapshot\b/i.test(rest)) row.snapshots += 1;
    if (/no data changes/i.test(rest)) row.noChanges = true;
    const downloaded = DOWNLOADED_RE.exec(rest);
    if (downloaded) row.bytes = (row.bytes ?? 0) + Math.round(Number(downloaded[1]) * UNIT[downloaded[2].toLowerCase()]);
  }
  const failed = new Set((run.failed_groups ?? []).map((item) => item.group).filter(Boolean) as string[]);
  const currentIndex = run.current_group ? order.indexOf(run.current_group) : order.length - 1;
  // Phase 5h.1: cleanup, verification and eject concern the whole disk: once
  // the copy is over, no VM/CT is "in progress" any more.
  const copying = currentStep(run) === "sync";
  order.forEach((group, index) => {
    const row = rows.get(group)!;
    if (failed.has(group)) row.state = "failed";
    else if (run.status === "success" || index < currentIndex) row.state = "done";
    else if (index === currentIndex) row.state = isRunning(run) ? (copying ? "running" : "done") : run.status === "failed" ? "failed" : "done";
  });
  const pending = Math.max(0, (run.total_groups ?? order.length) - order.length);
  return { rows: order.map((group) => rows.get(group)!), pending };
}

export type LogFilter = "all" | "warn" | "err";

export function filterEntries(entries: JournalEntry[], filter: LogFilter): JournalEntry[] {
  if (filter === "err") return entries.filter((entry) => entry.level === "err");
  if (filter === "warn") return entries.filter((entry) => entry.level === "warn" || entry.level === "err");
  return entries;
}

/** Translated PBO message ({param} placeholders), PBS lines verbatim. */
export function entryText(entry: JournalEntry, templates: Record<string, string>, lang: "fr" | "en" = "en"): string {
  const template = entry.code ? templates[entry.code] : undefined;
  if (!template) return entry.text;
  return template.replace(/\{(\w+)\}/g, (whole, key: string) => {
    const value = entry.params[key];
    if (value === undefined) return whole;
    // "…_bytes" parameters are raw byte counts: one unit convention (units.ts).
    return key.endsWith("_bytes") && /^\d+$/.test(value) ? formatBytes(Number(value), lang) : value;
  });
}

/** "2026-11-17T02:40:03+01:00" in `timeZone` (PBO's), whatever the stamp's own offset. */
export function zonedStamp(at: string | null, timeZone: string | null | undefined): string {
  if (!at) return "";
  const date = new Date(at);
  if (Number.isNaN(date.getTime()) || !timeZone) return at;
  try {
    const parts = Object.fromEntries(
      new Intl.DateTimeFormat("en-GB", {
        timeZone,
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hourCycle: "h23",
        timeZoneName: "longOffset",
      })
        .formatToParts(date)
        .map((part) => [part.type, part.value]),
    );
    const offset = String(parts.timeZoneName ?? "").replace("GMT", "") || "+00:00";
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}:${parts.second}${offset}`;
  } catch {
    return at;
  }
}

/** B37: versions copied are not the data transferred ("4 new versions copied, 0 B transferred"). */
export function copySummary(
  summary: { transferred_bytes: number | null; no_new_data: boolean; versions_copied?: number | null } | null | undefined,
  texts: { noNewData: string; copiedOne: string; copiedMany: string; copiedBytes: string; copiedNoBytes: string; transferred: string },
  lang: "fr" | "en",
): string | null {
  if (!summary) return null;
  const versions = summary.versions_copied;
  if (versions === undefined || versions === null) {
    if (summary.no_new_data) return texts.noNewData;
    return summary.transferred_bytes !== null ? texts.transferred.replace("{bytes}", formatBytes(summary.transferred_bytes, lang)) : null;
  }
  if (versions === 0) return texts.noNewData;
  const label = versions === 1 ? texts.copiedOne : texts.copiedMany.replace("{n}", String(versions));
  if (summary.no_new_data || !summary.transferred_bytes) return texts.copiedNoBytes.replace("{versions}", label);
  return texts.copiedBytes.replace("{versions}", label).replace("{bytes}", formatBytes(summary.transferred_bytes, lang));
}

export const LEVEL_LABEL = { info: "INFO", ok: "OK", warn: "WARN", err: "ERR" } as const;

/** "02:40:03" in the viewer's time zone (PBO "…Z" and PBS "…+01:00" stamps). */
export function clockTime(at: string | null): string {
  if (!at) return "";
  const date = new Date(at);
  if (Number.isNaN(date.getTime())) return "";
  return [date.getHours(), date.getMinutes(), date.getSeconds()].map((value) => String(value).padStart(2, "0")).join(":");
}

/** Text file offered by "Download the log". */
export function journalText(
  entries: JournalEntry[],
  templates: Record<string, string>,
  timeZone?: string | null,
  lang: "fr" | "en" = "en",
): string {
  return entries
    .map((entry) => {
      const parts = [
        zonedStamp(entry.at, timeZone),
        LEVEL_LABEL[entry.level].padEnd(4),
        { pbs: "[PBS]", proxmox: "[Proxmox]", pbo: "[PBO]" }[entry.source],
        entryText(entry, templates, lang),
      ];
      return parts.join(" ").trim() + (entry.count > 1 ? ` (×${entry.count})` : "");
    })
    .join("\n");
}

import { formatBytes } from "../units.ts";

export { formatBytes };

/** "64.208 MiB/s" (PBS) → "64,2 Mio/s" / "64.2 MiB/s". */
export function formatRate(rate: string | null | undefined, lang: "fr" | "en"): string | null {
  const match = rate ? /(\d+(?:\.\d+)?)\s*(B|KiB|MiB|GiB|TiB)\/s/i.exec(rate) : null;
  if (!match) return rate ?? null;
  const bytes = Math.round(Number(match[1]) * UNIT[match[2].toLowerCase()]);
  // B37: "0 B/s" says nothing (nothing transferred, or not measured yet).
  if (bytes === 0) return null;
  return `${formatBytes(bytes, lang)}/s`;
}

export function formatDuration(seconds: number | null, lang: "fr" | "en"): string | null {
  if (seconds === null) return null;
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  return `${hours} h ${String(minutes % 60).padStart(2, "0")}${lang === "fr" ? "" : " min"}`;
}

// --- SSE state ------------------------------------------------------------------------

export interface MonitorState {
  /** Run shown in the pill / modal (latest one started or followed). */
  activeRunId: number | null;
  open: boolean;
  runs: Record<number, Partial<RunLike> & { id: number }>;
  /** Open the next run that appears (set right before a long action starts). */
  openNext: boolean;
}

export const initialMonitorState: MonitorState = { activeRunId: null, open: false, runs: {}, openNext: false };

export type MonitorAction =
  | { type: "open"; runId: number }
  | { type: "minimize" }
  | { type: "close" }
  /** Read a run without opening the window; null = back to the one under way. */
  | { type: "follow"; runId: number | null }
  | { type: "expect" }
  | { type: "loaded"; run: RunLike }
  | { type: "event"; eventType: string; data: Record<string, unknown> };

export function monitorReducer(state: MonitorState, action: MonitorAction): MonitorState {
  switch (action.type) {
    case "open":
      return { ...state, activeRunId: action.runId, open: true, openNext: false };
    case "minimize":
      return { ...state, open: false };
    case "close": {
      const active = state.activeRunId === null ? null : state.runs[state.activeRunId];
      return { ...state, open: false, activeRunId: active && isRunning(active as RunLike) ? state.activeRunId : null };
    }
    case "follow": {
      const running = Object.values(state.runs).find((run) => isRunning(run as RunLike));
      return { ...state, activeRunId: action.runId ?? running?.id ?? null };
    }
    case "expect":
      return { ...state, openNext: true };
    case "loaded":
      return {
        ...state,
        runs: { ...state.runs, [action.run.id]: { ...state.runs[action.run.id], ...action.run } },
        activeRunId: state.activeRunId ?? (isRunning(action.run) ? action.run.id : null),
      };
    case "event": {
      const runId = Number(action.data.run_id);
      // Disk preparation runs live in another table (their ids collide).
      if (!Number.isInteger(runId) || (action.data.kind && action.data.kind !== "external_backup")) return state;
      const previous = state.runs[runId] ?? { id: runId };
      const patch: Partial<RunLike> = {};
      if (action.eventType === "run.progress") Object.assign(patch, pickRunFields(action.data));
      if (action.eventType === "run.finished") patch.status = action.data.status as RunStatus;
      const updated = { ...previous, ...patch, id: runId };
      const isNew = !(runId in state.runs);
      const followNew = isNew && isRunning(updated as RunLike) && (state.activeRunId === null || !isRunning(state.runs[state.activeRunId] as RunLike));
      const openIt = state.openNext && isNew && action.eventType === "run.progress";
      return {
        ...state,
        runs: { ...state.runs, [runId]: updated },
        activeRunId: openIt || followNew ? runId : state.activeRunId,
        open: openIt ? true : state.open,
        openNext: openIt ? false : state.openNext,
      };
    }
    default:
      return state;
  }
}

const RUN_FIELDS = [
  "status",
  "current_step",
  "progress_message",
  "progress_percent",
  "total_groups",
  "completed_groups",
  "current_group",
  "downloaded_bytes",
  "current_speed",
  "elapsed_seconds",
] as const;

function pickRunFields(data: Record<string, unknown>): Partial<RunLike> {
  const patch: Record<string, unknown> = {};
  for (const key of RUN_FIELDS) if (key in data) patch[key] = data[key];
  if ("disk_id" in data) patch.disk_id = data.disk_id;
  return patch as Partial<RunLike>;
}

// --- B35: one percentage for the whole run -----------------------------------------------

/** Rough share of each step in a run's duration (the copy dominates). */
export const STEP_WEIGHT: Record<RunStepKey, number> = {
  detect: 2,
  passthrough: 5,
  mount: 8,
  repair: 8,
  sync: 55,
  cleanup: 10,
  verify: 12,
  eject: 8,
  release: 6,
  contents: 2,
  restore: 55,
};
/** An active step without a measure of its own counts as a third done. */
const ACTIVE_SHARE = 0.3;

/** B35: progress over ALL the steps of the run (weighted), the copy's own
 *  percentage inside its step. Never 100 % before the run is over. */
export function overallPercent(run: RunLike, states: readonly StepState[], steps: readonly RunStepKey[]): number {
  if (run.status === "success") return 100;
  let total = 0;
  let done = 0;
  steps.forEach((key, index) => {
    const state = states[index];
    if (state === "skipped") return;
    const weight = STEP_WEIGHT[key] ?? 5;
    total += weight;
    if (state === "done") done += weight;
    else if (state === "active") {
      const measured = key === "sync" || key === "restore" ? (run.progress_percent ?? null) : key === "verify" ? readPercent(run) : null;
      done += weight * (measured !== null ? Math.max(0, Math.min(100, measured)) / 100 : ACTIVE_SHARE);
    }
  });
  if (!total) return 0;
  return Math.min(99, Math.max(0, (done / total) * 100));
}

/** How much of the copies was read back; null for a PBS verification of a disk. */
export function readPercent(run: RunLike): number | null {
  if (run.kind === "restore") return run.progress_percent ?? null;
  if (!isDirectRun(run)) return null;
  if (run.verify_only) return run.progress_percent ?? null;
  const copied = (run.machines ?? []).filter((machine) => machine.status === "done");
  const total = copied.reduce((sum, machine) => sum + (machine.size_bytes ?? 0), 0);
  const read = copied.reduce((sum, machine) => sum + (isRead(run, machine) ? (machine.written_bytes ?? 0) : readByRun(run, machine) ? (machine.size_bytes ?? 0) : 0), 0);
  return total ? (100 * read) / total : null;
}

// --- B36: the journal follows the end while the reader is there ---------------------------

/** At the bottom (a few pixels of slack): keep following the new lines. */
export function isAtBottom(scrollTop: number, clientHeight: number, scrollHeight: number, slack = 24): boolean {
  return scrollHeight - (scrollTop + clientHeight) <= slack;
}

/** What the left panel shows when no VM/CT is being copied (verification,
 *  repair, nothing to copy): the step in progress and its latest lines. */
export function currentActivity(steps: readonly RunStepKey[], states: readonly StepState[], entries: readonly JournalEntry[], limit = 6): { step: RunStepKey | null; lines: JournalEntry[] } {
  const activeIndex = states.findIndex((state) => state === "active" || state === "failed");
  const lastDone = states.reduce((last, state, index) => (state === "done" ? index : last), -1);
  const index = activeIndex >= 0 ? activeIndex : lastDone;
  const step = index >= 0 ? steps[index] : null;
  const ofStep = step ? entries.filter((entry) => entry.step && (keyOf(entry.step, steps) ?? null) === (step === "release" ? "eject" : step)) : [];
  const lines = (ofStep.length ? ofStep : entries).slice(-limit);
  return { step, lines };
}

/** Phase 5h.1: THE progress of a run, everywhere (modal, top-bar pill,
 *  dashboard, disk cards): weighted steps, from the journal when known. */
export function runPercent(run: RunLike, entries: readonly JournalEntry[] = []): number {
  return overallPercent(run, stepStates(run, [...entries]), runSteps(run));
}

// --- Step bar (Phase 5i) ----------------------------------------------------------------

function stampMs(at: string | null | undefined): number | null {
  if (!at) return null;
  const ms = Date.parse(/Z$|[+-]\d\d:?\d\d$/.test(at) ? at : `${at}Z`);
  return Number.isNaN(ms) ? null : ms;
}

/** Index in `steps` of a journal step code (-1 when it belongs to none). */
function entryStepIndex(run: RunLike, steps: readonly RunStepKey[], step: string | null | undefined): number {
  if (run.verify_only || run.repair) return shortStepIndex(steps, step);
  const index = stepIndex(step, steps);
  return index === null ? -1 : index;
}

/**
 * How long each step took (seconds), from the journal: a step starts with
 * its first line and ends when a later step starts (the active one runs
 * until now, the last one until the run's end). null = not run / unknown.
 */
export function stepTimings(run: RunLike, entries: readonly JournalEntry[], steps: readonly RunStepKey[], states: readonly StepState[], nowMs: number): (number | null)[] {
  const starts: (number | null)[] = steps.map(() => null);
  for (const entry of entries) {
    const index = entryStepIndex(run, steps, entry.step);
    const ms = stampMs(entry.at);
    if (index < 0 || ms === null) continue;
    const known = starts[index];
    if (known === null || ms < known) starts[index] = ms;
  }
  if (starts[0] === null && states[0] !== "skipped") starts[0] = stampMs(run.started_at);
  const runEnd = stampMs(run.finished_at ?? null) ?? nowMs;
  return steps.map((_, index) => {
    const start = starts[index];
    const state = states[index];
    if (start === null || state === "skipped" || state === "not_run" || state === "upcoming") return null;
    let end: number | null = null;
    for (let next = index + 1; next < steps.length && end === null; next += 1) {
      if (starts[next] !== null && states[next] !== "skipped") end = starts[next];
    }
    const until = end ?? (state === "active" ? nowMs : runEnd);
    return Math.max(0, Math.round((until - start) / 1000));
  });
}

/** The step the line under the bar talks about: the active one, the failed one, else the last done. */
export function focusStep(states: readonly StepState[]): number {
  const active = states.indexOf("active");
  if (active >= 0) return active;
  const failed = states.indexOf("failed");
  if (failed >= 0) return failed;
  for (let index = states.length - 1; index >= 0; index -= 1) if (states[index] === "done") return index;
  return 0;
}
