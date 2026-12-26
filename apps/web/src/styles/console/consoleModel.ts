// Rules of the "console" style: the state of a machine, the order of what needs
// attention, the next step, the tree. Pure (node:test).

import { diskUiStatus, type DiskLike, type RunLike } from "../../views/disks/diskModel.ts";
import { findDiskBySerial } from "../../views/dashboard/dashboardModel.ts";
import { daysSince, isUsable, type CopyLike } from "../../views/resources/matrixModel.ts";
import { serverDate } from "../../views/format.ts";

export type Mark = "ok" | "run" | "warn" | "err" | "off" | "wait";

// --- machines -----------------------------------------------------------------------

export interface MachineLike {
  name: string;
  vm_type: string;
  external_id: string | null;
  ignored: boolean;
  ignore_reason?: string | null;
  last_backup_at: string | null;
  last_external_copy_at?: string | null;
  external_copies?: CopyLike[];
}

export type MachineReason = "ok" | "never" | "only_damaged" | "damaged" | "stale" | "no_disk_copy" | "not_in_pbs" | "excluded";

export interface MachineState {
  mark: Mark;
  reason: MachineReason;
  /** stale: days since the last backup on a disk. */
  days?: number;
}

/** What the backup in progress does with a machine; null: nothing, or already done. */
export function machineInRun(run: { status: string; kind?: string | null; current_group?: string | null; machines?: readonly { group: string; status: string }[] | null }, group: string): "running" | "waiting" | null {
  if (run.status !== "running" || (run.kind ?? "backup") !== "backup") return null;
  const status = run.machines?.find((item) => item.group === group)?.status ?? (run.current_group === group ? "running" : null);
  return status === "running" || status === "waiting" ? status : null;
}

/** One rule for the tree, the overview and the page of the machine. */
export function machineState(vm: MachineLike, mode: "pbs" | "direct", staleDays: number, now: Date): MachineState {
  if (vm.ignored) return { mark: "off", reason: "excluded" };
  const copies = vm.external_copies ?? [];
  const usable = copies.some(isUsable);
  if (!vm.last_backup_at && !usable) return { mark: "err", reason: copies.length ? "only_damaged" : "never" };
  if (!vm.last_backup_at && mode === "pbs") return { mark: "warn", reason: "not_in_pbs" };
  const onDisk = (mode === "direct" ? vm.last_backup_at : null) ?? vm.last_external_copy_at ?? null;
  if (!onDisk) return mode === "pbs" ? { mark: "warn", reason: "no_disk_copy" } : { mark: "err", reason: "never" };
  if (copies.length && !usable) return { mark: "err", reason: "only_damaged" };
  if (copies.some((copy) => copy.damaged)) return { mark: "warn", reason: "damaged" };
  const days = daysSince(serverDate(onDisk), now);
  return days > staleDays ? { mark: "warn", reason: "stale", days } : { mark: "ok", reason: "ok" };
}

export function groupOf(vm: Pick<MachineLike, "vm_type" | "external_id">): string {
  return `${vm.vm_type === "ct" ? "ct" : "vm"}/${vm.external_id}`;
}

interface PlanningLike {
  enabled: boolean;
  vm_groups?: string[] | null;
}

/** A planning in use copies this machine (no list of machines = all of them). */
export function isPlanned(vm: Pick<MachineLike, "vm_type" | "external_id">, events: readonly PlanningLike[]): boolean {
  return events.some((event) => event.enabled && (!event.vm_groups?.length || event.vm_groups.includes(groupOf(vm))));
}

// --- what needs attention -------------------------------------------------------------

/** Above this number, the machines without a backup share one line. */
export const NEVER_LINES = 3;

export type AttentionKind =
  | "proxmox_down"
  | "agent_missing"
  | "agent_offline"
  | "datastore_missing"
  | "no_machine"
  | "no_disk"
  | "never"
  | "recent_failure"
  | "missed_rotation"
  | "to_confirm"
  | "new_disk"
  | "disk_alert";

export interface Attention {
  kind: AttentionKind;
  tone: "warn" | "err";
}

/** PBO cannot work without these: they come before any alert. */
const BLOCKING: readonly AttentionKind[] = ["proxmox_down", "agent_missing", "agent_offline", "datastore_missing", "no_machine", "no_disk"];
/** A decision someone is waiting for, before the other warnings. */
const WAITING: readonly AttentionKind[] = ["to_confirm", "new_disk"];

export function attentionRank({ kind, tone }: Attention): number {
  const blocking = BLOCKING.indexOf(kind);
  if (blocking >= 0) return blocking;
  if (tone === "err") return kind === "never" ? 10 : 11;
  return WAITING.includes(kind) ? 20 : 21;
}

/** What stops everything, what is lost, what waits for an answer, what to watch. The order given is kept inside a rank. */
export function orderAttention<T extends Attention>(lines: readonly T[]): T[] {
  return [...lines].sort((a, b) => attentionRank(a) - attentionRank(b));
}

// --- the next backup ----------------------------------------------------------------------

export interface EventLike extends PlanningLike {
  id: number;
  disk_serial: string;
  disk_label_or_model: string | null;
  rotation_disk_serials?: string[] | null;
  next_occurrence_at: string | null;
  next_disk_serial: string | null;
}

export interface StepDisk {
  id: number;
  name: string;
}

export interface NextStep {
  eventId: number;
  at: string;
  /** Null: PBO no longer knows this disk. */
  disk: StepDisk | null;
  diskName: string;
  /** What to do with the next disk: nothing, plug it in, plug it in again (ejected, still there), prepare it. */
  need: "nothing" | "plug" | "replug" | "prepare";
  /** Disks of the same planning to eject before (never the next one). */
  eject: StepDisk[];
  /** Already ejected, only to unplug. */
  unplug: StepDisk[];
}

/** The next planned backup and what to do until then. Null: nothing is planned. */
export function nextStep<D extends DiskLike>(events: readonly EventLike[], disks: readonly D[], runs: readonly RunLike[], mode: "pbs" | "direct", now: Date): NextStep | null {
  const event = events
    .filter((item) => item.enabled && item.next_occurrence_at && serverDate(item.next_occurrence_at) >= now)
    .sort((a, b) => serverDate(a.next_occurrence_at as string).getTime() - serverDate(b.next_occurrence_at as string).getTime())[0];
  if (!event) return null;
  const serial = event.next_disk_serial ?? event.disk_serial;
  const next = findDiskBySerial(disks, serial);
  const status = next ? diskUiStatus(next, runs) : null;
  const ready = status === "approved" || status === "running";
  const need = ready ? (mode === "direct" && status === "approved" && (next?.direct_disk?.state ?? "unprepared") === "unprepared" ? "prepare" : "nothing") : status === "ejected" ? "replug" : "plug";
  const others = (event.rotation_disk_serials ?? [])
    .map((item) => findDiskBySerial(disks, item))
    .filter((disk): disk is D => Boolean(disk) && disk !== next);
  const named = (wanted: (status: string) => boolean) => others.filter((disk, index) => others.indexOf(disk) === index && wanted(diskUiStatus(disk, runs))).map((disk) => ({ id: disk.id, name: disk.display_name }));
  return {
    eventId: event.id,
    at: event.next_occurrence_at as string,
    disk: next ? { id: next.id, name: next.display_name } : null,
    diskName: next?.display_name ?? event.disk_label_or_model ?? serial,
    need,
    // Both may stay plugged in: nothing to eject when the next one is already there.
    eject: need === "nothing" || need === "prepare" ? [] : named((state) => state === "approved" || state === "running"),
    unplug: need === "nothing" || need === "prepare" ? [] : named((state) => state === "ejected"),
  };
}

// --- the tree -------------------------------------------------------------------------------

export type TreeGroupKey = "machines" | "disks" | "manage";

export interface TreeItem {
  id: string;
  label: string;
  to: string;
}

export interface TreeGroup<T extends TreeItem> {
  key: TreeGroupKey;
  label: string;
  to?: string;
  items: T[];
}

export type TreeRow<T extends TreeItem> =
  | { kind: "item"; id: string; level: 1 | 2; item: T; group: TreeGroupKey | null }
  | { kind: "group"; id: string; level: 1; group: TreeGroup<T>; open: boolean };

/** From this number of machines, a field filters the tree. */
export const FILTER_FROM = 16;

const compact = (value: string) => value.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").trim();

/** The rows on screen, in order. A filter only keeps the machines and disks that match, and opens their groups. */
export function treeRows<T extends TreeItem>(top: readonly T[], groups: readonly TreeGroup<T>[], closed: ReadonlySet<string>, query = ""): TreeRow<T>[] {
  const needle = compact(query);
  const rows: TreeRow<T>[] = needle ? [] : top.map((item) => ({ kind: "item", id: item.id, level: 1, item, group: null }));
  for (const group of groups) {
    if (needle && group.key === "manage") continue;
    const items = needle ? group.items.filter((item) => compact(item.label).includes(needle)) : group.items;
    if (needle && !items.length) continue;
    const open = Boolean(needle) || !closed.has(group.key);
    rows.push({ kind: "group", id: group.key, level: 1, group, open });
    if (open) for (const item of items) rows.push({ kind: "item", id: item.id, level: 2, item, group: group.key });
  }
  return rows;
}

export type TreeMove = { focus: string } | { toggle: string } | null;

/** Arrow keys, Home and End as in any tree: right opens then enters, left closes then goes up. */
export function treeMove<T extends TreeItem>(rows: readonly TreeRow<T>[], id: string | null, key: string): TreeMove {
  if (!rows.length) return null;
  const index = rows.findIndex((row) => row.id === id);
  const row = rows[index];
  const at = (position: number): TreeMove => ({ focus: rows[Math.max(0, Math.min(rows.length - 1, position))].id });
  switch (key) {
    case "ArrowDown":
      return at(index + 1);
    case "ArrowUp":
      return at(index < 0 ? 0 : index - 1);
    case "Home":
      return at(0);
    case "End":
      return at(rows.length - 1);
    case "ArrowRight":
      if (row?.kind !== "group") return null;
      return row.open ? (rows[index + 1]?.level === 2 ? at(index + 1) : null) : { toggle: row.id };
    case "ArrowLeft":
      if (row?.kind === "group") return row.open ? { toggle: row.id } : null;
      return row?.group ? { focus: row.group } : null;
    default:
      return null;
  }
}

/** The row of the page on screen: the longest address that starts it. */
export function currentRow<T extends TreeItem>(rows: readonly TreeRow<T>[], pathname: string): string | null {
  let best: { id: string; length: number } | null = null;
  for (const row of rows) {
    const to = row.kind === "group" ? row.group.to : row.item.to;
    if (!to) continue;
    const path = to.split(/[?#]/)[0];
    const matches = path === "/" ? pathname === "/" : pathname === path || pathname.startsWith(`${path}/`);
    if (matches && (!best || path.length > best.length)) best = { id: row.id, length: path.length };
  }
  return best?.id ?? null;
}

// --- the panel at the bottom -----------------------------------------------------------------

export const TASKS = { min: 90, max: 520, initial: 172 };

export function tasksHeight(value: unknown, available = Number.POSITIVE_INFINITY): number {
  const height = Number(value);
  const wanted = Number.isFinite(height) && height > 0 ? Math.round(height) : TASKS.initial;
  return Math.max(TASKS.min, Math.min(wanted, TASKS.max, Math.round(available)));
}
