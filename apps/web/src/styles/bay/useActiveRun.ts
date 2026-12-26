import type { TranslationDictionary } from "../../i18n";
import { useRunMonitor } from "../../runs/RunMonitor";
import { currentMachine, isRunning, resourceRows, runPercent, type JournalEntry, type ResourceRow, type RunLike } from "../../runs/runModel";
import { runKind } from "../../views/disks/diskModel";

export interface ActiveRun {
  run: RunLike;
  kind: "backup" | "eject" | "verify" | "repair" | "restore";
  /** The disk's name, or where the backup is (PBS). */
  disk: string;
  percent: number;
  rows: ResourceRow[];
  /** Machines not in `rows` yet (PBS lists them one by one). */
  pending: number;
  done: number;
  total: number;
  /** The machine being copied or read, by name. */
  machine: string | null;
  machineOf: (row: ResourceRow) => string;
}

/** The task in progress as every part of the style shows it (bay, panel, status bar). */
export function useActiveRun(t: TranslationDictionary): ActiveRun | null {
  const monitor = useRunMonitor();
  const run = monitor.activeRun;
  if (!run || !isRunning(run)) return null;
  const entries = (monitor.journal?.run_id === run.id ? monitor.journal.entries : []) as JournalEntry[];
  const kind = runKind(run as never);
  const listed = resourceRows(run, entries);
  const rows = listed.rows;
  // A restore is about one machine: nothing else waits.
  const pending = kind === "restore" ? 0 : listed.pending;
  const machineOf = (row: ResourceRow) => monitor.groupName(row.group) ?? row.machine?.name ?? row.group;
  const current = currentMachine(run);
  const active = rows.find((row) => row.state === "running");
  return {
    run,
    kind,
    disk: run.disk_id === null ? t.restorePbs.place : monitor.diskName(run.disk_id) ?? run.disk_name ?? `#${run.disk_id}`,
    percent: Math.floor(runPercent(run, entries)),
    rows,
    pending,
    done: rows.filter((row) => row.state === "done").length,
    total: rows.length + pending,
    machine: run.restoration?.name ?? (active ? machineOf(active) : current ? current.machine.name : null),
    machineOf,
  };
}
