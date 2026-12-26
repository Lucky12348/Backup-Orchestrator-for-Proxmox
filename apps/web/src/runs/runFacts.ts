import type { Language, TranslationDictionary } from "../i18n";
import { formatBytes, formatPercent } from "../units";
import { rowFacts } from "./LiveRunModal";
import { formatRate, type ResourceRow } from "./runModel";
import type { ActiveRun } from "./useActiveRun";

/** What the machine in progress has written and how fast: only what is measured. */
export function liveFacts(active: ActiveRun, language: Language): string {
  const machine = active.rows.find((row) => row.state === "running")?.machine;
  const bytes = active.run.restoration?.written_bytes ?? machine?.written_bytes ?? active.run.downloaded_bytes;
  const speed = active.run.restoration?.speed ?? machine?.speed ?? active.run.current_speed;
  return [bytes ? formatBytes(bytes, language) : null, formatRate(speed, language)].filter(Boolean).join(", ");
}

/** A machine of the task: verified, its size, its percentage, or waiting. */
export function shortFacts(row: ResourceRow, t: TranslationDictionary, language: Language): string {
  if (row.state === "running" && row.machine?.percent != null) return formatPercent(row.machine.percent, language);
  if (row.state === "running") return t.runModal.inProgress;
  if (row.state === "done" && row.machine) return row.machine.verify_result ? t.direct.verify.result[row.machine.verify_result] : formatBytes(row.machine.size_bytes, language);
  return rowFacts(row, t, language, 0);
}
