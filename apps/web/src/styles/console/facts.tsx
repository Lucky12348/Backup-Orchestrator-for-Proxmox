import { Link } from "react-router-dom";

import type { Language, TranslationDictionary } from "../../i18n";
import type { ExternalBackupRun, ExternalDisk, RestoreCopy, VirtualMachine } from "../../types";
import { formatPercent, formatUsage } from "../../units";
import { fill } from "../../views/format";
import { runKind, usagePercent, type DiskUiStatus } from "../../views/disks/diskModel";
import { usageLevel } from "../../views/disks/diskProfile";
import { copiesFor, isDamagedCopy } from "../../views/restore/restoreModel";
import { groupOf } from "./consoleModel";
import { DiskIcon } from "./icons";
import { consoleText, type ConsoleText } from "./text";

/** What the tables say of a machine: from the list of backups when it is read, else from the inventory. */
export interface MachineFacts {
  /** The newest usable copy on a disk. */
  onDisk: { at: string | null; diskId: number; diskName: string; verified: RestoreCopy["verified"] | "unknown" } | null;
  /** Versions on the disks (damaged ones too). Null: not known. */
  versions: number | null;
}

export function machineFacts(vm: VirtualMachine, copies: readonly RestoreCopy[] | null): MachineFacts {
  const own = copies ? copiesFor(copies, groupOf(vm)).filter((copy) => copy.disk_id !== null) : [];
  if (own.length) {
    const newest = own.find((copy) => !isDamagedCopy(copy)) ?? own[0];
    return { onDisk: { at: newest.at, diskId: newest.disk_id as number, diskName: newest.disk_name ?? "", verified: newest.verified }, versions: own.length };
  }
  const listed = vm.external_copies ?? [];
  if (!listed.length) return { onDisk: null, versions: 0 };
  return {
    onDisk: { at: listed[0].newest, diskId: listed[0].disk_id, diskName: listed[0].disk_name, verified: "unknown" },
    versions: listed.some((copy) => copy.versions === null) ? null : listed.reduce((sum, copy) => sum + (copy.versions ?? 0), 0),
  };
}

export function verifiedText(verified: RestoreCopy["verified"] | "unknown", text: ConsoleText): string {
  if (verified === "unknown") return text.unknown;
  if (verified === "ok") return text.verified.ok;
  return verified === null ? text.verified.never : text.verified.damaged;
}

export const isPluggedStatus = (status: DiskUiStatus): boolean => status === "approved" || status === "running" || status === "new" || status === "ignored" || status === "ejected";

/** "Plugged into pve", the place written down, or "Unplugged". */
export function diskPlace(disk: ExternalDisk, status: DiskUiStatus, node: string | null, text: ConsoleText): string {
  if (status === "running") return text.disks.busy;
  if (status === "ejected") return text.disks.ejected;
  if (status === "pulled") return text.disks.pulled;
  if (disk.connected) return node ? fill(text.disks.plugged, { node }) : text.disks.pluggedNoNode;
  return disk.location_note || text.disks.away;
}

export function DiskName({ id, name, disks, link = true }: { id: number; name: string; disks: readonly ExternalDisk[]; link?: boolean }) {
  const disk = disks.find((item) => item.id === id);
  const shown = disk?.display_name ?? name;
  return (
    <span className="cs-disk-name" title={shown}>
      <DiskIcon disk={disk} />
      {disk && link ? <Link to={`/disks/${id}`}>{shown}</Link> : <span>{shown}</span>}
    </span>
  );
}

/** Used space: a bar and the numbers. */
export function SpaceBar({ disk, language, t }: { disk: ExternalDisk; language: Language; t: TranslationDictionary }) {
  const text = consoleText(t);
  const percent = usagePercent(disk);
  if (percent === null || disk.filesystem_used_gb == null) return <span className="cs-muted">{text.disks.spaceUnknown}</span>;
  const [used, total] = formatUsage(disk.filesystem_used_gb, disk.filesystem_total_gb, language).split(" / ");
  return (
    <span className="cs-space-bar">
      <Bar percent={percent} level={usageLevel(percent)} label={fill(text.disks.full, { pct: formatPercent(percent, language) })} />
      <span>{fill(text.disks.of, { used, total })}</span>
    </span>
  );
}

export function Bar({ percent, level = "ok", label }: { percent: number; level?: "ok" | "warning" | "danger" | "run"; label: string }) {
  return (
    <span className="cs-bar" role="img" aria-label={label} data-level={level}>
      <span style={{ width: `${Math.max(percent > 0 ? 1 : 0, Math.min(100, percent))}%` }} />
    </span>
  );
}

export function lastBackupOn(diskId: number, runs: readonly ExternalBackupRun[]): ExternalBackupRun | undefined {
  return runs
    .filter((run) => run.disk_id === diskId && run.status === "success" && runKind(run) === "backup")
    .sort((a, b) => (b.finished_at ?? b.started_at).localeCompare(a.finished_at ?? a.started_at))[0];
}
