// Restore of a VM or a container (Phase 8.5): which backups, what may start.
// Every refusal comes from the server (restore_plan.py). Pure (node:test).

import { formatBytes, type Lang } from "../../units.ts";
import type { RestoreCopy, RestoreIssue, RestorePreview } from "../../types.ts";

/** What opens the window: a machine, a disk, a backup, or nothing chosen yet. */
export interface RestoreTarget {
  guest?: string;
  diskId?: number;
  copy?: string;
  replace?: boolean;
  vmid?: string;
}

export interface RestoreMachine {
  guest: string;
  name: string | null;
  exists: boolean;
}

/** The machines that have a backup, also those deleted from Proxmox (last). */
export function machinesOf(copies: readonly RestoreCopy[]): RestoreMachine[] {
  const found = new Map<string, RestoreMachine>();
  for (const copy of copies) if (!found.has(copy.guest)) found.set(copy.guest, { guest: copy.guest, name: copy.name, exists: copy.exists });
  const number = (guest: string) => Number(guest.split("/")[1]);
  return [...found.values()].sort((a, b) => Number(b.exists) - Number(a.exists) || number(a.guest) - number(b.guest));
}

export function isDamagedCopy(copy: Pick<RestoreCopy, "verified">): boolean {
  return copy.verified === "damaged" || copy.verified === "read_error";
}

export function isSelectable(copy: RestoreCopy): boolean {
  return copy.restorable && copy.connected && !isDamagedCopy(copy);
}

/** The Proxmox storage to add, field by field (pbs_storage_missing). */
export function storageValues(issue: RestoreIssue): { key: "server" | "port" | "datastore" | "namespace" | "fingerprint"; value: string | null }[] {
  if (issue.code !== "pbs_storage_missing") return [];
  return [
    { key: "server", value: issue.server ?? "" },
    ...(issue.port ? [{ key: "port" as const, value: String(issue.port) }] : []),
    { key: "datastore", value: issue.datastore ?? "" },
    { key: "namespace", value: null },
    ...(issue.fingerprint ? [{ key: "fingerprint" as const, value: issue.fingerprint }] : []),
  ];
}

export const copyKey = (copy: Pick<RestoreCopy, "disk_id" | "copy">): string => `${copy.disk_id}:${copy.copy}`;

/** The backups of a machine, those of the disk asked first when there is one. */
export function copiesFor(copies: readonly RestoreCopy[], guest: string | null, diskId?: number): RestoreCopy[] {
  const own = copies.filter((copy) => copy.guest === guest);
  return diskId === undefined ? own : [...own.filter((copy) => copy.disk_id === diskId), ...own.filter((copy) => copy.disk_id !== diskId)];
}

/** The one asked if it can be used, else the newest usable one (a verified one first). */
export function defaultCopy(copies: readonly RestoreCopy[], wanted?: string): RestoreCopy | null {
  const usable = copies.filter(isSelectable);
  return usable.find((copy) => copy.copy === wanted) ?? usable.find((copy) => copy.verified === "ok") ?? usable[0] ?? null;
}

/** Replacing is only offered for the machine of the backup itself. */
export function canReplace(preview: RestorePreview | null): boolean {
  return Boolean(preview && !preview.foreign && preview.original?.same_type && preview.original.here);
}

export function canStart(preview: RestorePreview | null, typedName: string, snapshotsAccepted: boolean): boolean {
  if (!preview || preview.needs_mount || preview.reasons.length) return false;
  if (!preview.replace) return true;
  return typedName === preview.current_name && (snapshotsAccepted || !preview.snapshots.length);
}

/** The values behind a refusal, on their own line: the sentence holds none. */
export function issueDetail(issue: RestoreIssue, lang: Lang): string | null {
  if (issue.needed_bytes !== undefined) return `${issue.storage ?? ""} : ${formatBytes(issue.needed_bytes, lang)} / ${formatBytes(issue.free_bytes ?? 0, lang)}`;
  return issue.privileges ?? issue.devices ?? issue.storages ?? (issue.code === "pbs_storage_off" || issue.code.startsWith("copy_") ? issue.storage : null) ?? null;
}
