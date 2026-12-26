// Interface style "bay": what goes where, and how tall. Pure (node:test), no React.

import { inTab, type DiskLike, type DiskRow } from "../../views/disks/diskModel.ts";

// --- Disks: in the bay (plugged in) or on the shelf --------------------------------

const MIN_HEIGHT = 200;
const MAX_HEIGHT = 330;

/** Height of a disk from its capacity: 230 px for 1 TB, 35 px more each time it
 *  doubles, within limits (a 64 GB stick stays readable, 20 TB stays on screen). */
export function diskHeight(capacityGb: number | null | undefined): number {
  if (!capacityGb || capacityGb <= 0) return MIN_HEIGHT;
  return Math.round(Math.min(MAX_HEIGHT, Math.max(MIN_HEIGHT, 230 + 35 * Math.log2(capacityGb / 931))));
}

/** The running disk, then those ready for a backup, then the others. */
function bayRank(row: DiskRow<DiskLike>): number {
  if (row.status === "running") return 0;
  return row.disk.trusted && row.status === "approved" ? 1 : 2;
}

/** The bay: everything physically plugged in, also new, ejected or refused disks.
 *  The shelf: the backup disks kept elsewhere. Hidden disks are in neither. */
export function placeDisks<D extends DiskLike>(rows: readonly DiskRow<D>[]): { bay: DiskRow<D>[]; shelf: DiskRow<D>[] } {
  const bay = rows.filter((row) => inTab(row.status, row.disk, "plugged")).sort((a, b) => bayRank(a) - bayRank(b));
  const shelf = rows.filter((row) => !bay.includes(row) && row.disk.trusted && row.status !== "hidden" && row.status !== "rejected");
  return { bay, shelf };
}

/** The place written once when every disk of the shelf is kept there. */
export function sharedPlace(places: readonly (string | null | undefined)[]): string | null {
  const [first] = places;
  return first && places.every((place) => place === first) ? first : null;
}

// --- Resources: one column per disk -------------------------------------------------

export interface CopyLike {
  disk_id: number;
  disk_name: string;
  color: string | null;
  newest: string | null;
  versions: number | null;
  damaged?: number;
}

export interface MachineLike {
  ignored: boolean;
  external_copies?: CopyLike[];
}

export interface Column {
  id: number;
  name: string;
  color: string | null;
  plugged: boolean;
}

/** One column per backup disk, the plugged ones first; then the disks PBO no
 *  longer lists but that a machine still has a copy on. */
export function matrixColumns(rows: readonly DiskRow<DiskLike & { color?: string | null }>[], machines: readonly MachineLike[]): Column[] {
  const { bay, shelf } = placeDisks(rows);
  const known = [...bay.filter((row) => row.disk.trusted && row.status !== "rejected"), ...shelf];
  const columns = known.map(({ disk }) => ({ id: disk.id, name: disk.display_name, color: disk.color ?? null, plugged: bay.some((row) => row.disk.id === disk.id) }));
  for (const copy of machines.flatMap((machine) => machine.external_copies ?? [])) {
    if (!columns.some((column) => column.id === copy.disk_id)) columns.push({ id: copy.disk_id, name: copy.disk_name, color: copy.color, plugged: false });
  }
  return columns;
}

/** A copy that can be used: at least one version is not damaged. */
export function isUsable(copy: Pick<CopyLike, "versions" | "damaged">): boolean {
  return !copy.damaged || copy.versions === null || copy.versions > copy.damaged;
}

/** Machines with a usable copy on a disk, out of those PBO watches. */
export function offsite<M extends MachineLike>(machines: readonly M[]): { covered: number; total: number; without: M[] } {
  const watched = machines.filter((machine) => !machine.ignored);
  const without = watched.filter((machine) => !(machine.external_copies ?? []).some(isUsable));
  return { covered: watched.length - without.length, total: watched.length, without };
}

/** Whole days between two dates of the local calendar (0 = today). */
export function daysSince(date: Date, now: Date): number {
  const day = (value: Date) => Date.UTC(value.getFullYear(), value.getMonth(), value.getDate());
  return Math.max(0, Math.round((day(now) - day(date)) / 86_400_000));
}

// --- Details panel ---------------------------------------------------------------------

export const PANEL = { min: 260, max: 560, initial: 320 } as const;

export function panelWidth(value: unknown): number {
  const width = Number(value);
  return Number.isFinite(width) && width > 0 ? Math.round(Math.min(PANEL.max, Math.max(PANEL.min, width))) : PANEL.initial;
}
