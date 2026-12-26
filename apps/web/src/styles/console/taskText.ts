import type { Language, TranslationDictionary } from "../../i18n";
import { formatDuration, runPercent, type RunLike } from "../../runs/runModel";
import { isCancelledRun, runTone } from "../../runs/runState";
import type { ExternalBackupRun } from "../../types";
import { formatPercent } from "../../units";
import { fill, serverDate } from "../../views/format";
import { runKind } from "../../views/disks/diskModel";
import type { Mark } from "./consoleModel";
import type { ConsoleText } from "./text";

const MARK: Record<ReturnType<typeof runTone>, Mark> = { ok: "ok", err: "err", run: "run", off: "off" };

export const taskMark = (run: ExternalBackupRun): Mark => MARK[runTone(run)];

export function taskName(run: ExternalBackupRun, text: ConsoleText): string {
  const kind = runKind(run);
  const machines = run.total_groups ?? 0;
  if (kind !== "backup" || !machines) return text.tasks.kind[kind];
  return machines === 1 ? text.tasks.backupOne : fill(text.tasks.backupMany, { n: machines });
}

export function taskDuration(run: ExternalBackupRun, language: Language, now: Date): string {
  const end = run.finished_at ? serverDate(run.finished_at) : now;
  return formatDuration(Math.max(0, Math.round((end.getTime() - serverDate(run.started_at).getTime()) / 1000)), language) ?? "";
}

/** How a task ended, in a few words; the reason only when PBO has one that says something. */
export function taskResult(run: ExternalBackupRun, text: ConsoleText, language: Language): string {
  if (run.status === "success") return text.tasks.ok;
  if (runTone(run) === "run") return fill(text.tasks.runningPct, { pct: formatPercent(Math.floor(runPercent(run as unknown as RunLike)), language) });
  if (isCancelledRun(run)) return text.tasks.cancelled;
  const why = (text.tasks.why as Record<string, string>)[run.current_step ?? ""];
  return why ? fill(text.tasks.failedWhy, { why }) : text.tasks.failed;
}

export function taskDisk(run: ExternalBackupRun, names: (id: number) => string | undefined, t: TranslationDictionary): string {
  return run.disk_id === null ? t.restorePbs.place : (names(run.disk_id) ?? run.disk_name ?? `#${run.disk_id}`);
}
