import type { RunJournal } from "../api";
import type { TranslationDictionary } from "../i18n";
import { languageOf } from "../i18nDirect";
import { currentStep, isEjectRun, isRunning, journalText, runSteps, stepStates, type JournalEntry, type RunLike } from "./runModel";
import { isCancelledRun } from "./runState";

/** What a run is doing, or how it ended, in one sentence. */
export function runTitle(run: RunLike, entries: JournalEntry[], t: TranslationDictionary): string {
  const text = t.runModal;
  const running = isRunning(run);
  const cancelled = isCancelledRun(run);
  const eject = isEjectRun(run, entries);
  const phase = currentStep(run);
  const states = stepStates(run, entries);
  const steps = runSteps(run);
  return run.kind === "restore"
    ? running
      ? phase === "verify"
        ? run.disk_id === null ? t.restorePbs.verifying : text.title.restoreVerify
        : text.title.restore
      : run.status === "success"
        ? text.title.restoreOk
        : cancelled
          ? text.title.cancelled
          : run.current_step === "disk_pulled"
            ? text.title.interrupted
            : text.title.restoreFailed
    : eject
    ? run.status === "failed"
      ? text.title.ejectFailed
      : running
        ? text.title.ejectRunning
        : text.title.ejectSuccess
    : run.status === "failed"
      ? cancelled
        ? text.title.cancelled
        : run.current_step === "disk_pulled"
        ? text.title.interrupted
        : run.repair
          ? text.title.repairFailed
          : run.verify_only
            ? run.current_step === "copy_damaged"
              ? t.direct.run.verifyDamaged
              : text.title.verifyFailed
            : run.current_step === "copy_partial"
              ? t.direct.run.partial
              : run.current_step === "copy_damaged"
                ? t.direct.run.damaged
                : text.title.failed
      : run.repair
        ? run.status === "success"
          ? text.title.repairOk
          : text.title.repair
        : run.verify_only
        ? run.status === "success"
          ? text.title.verifyOk
          : text.title.verify
        : run.status === "success"
          ? states[steps.indexOf("eject")] === "done"
            ? text.title.success
            : text.title.successKeep
          : phase === "eject"
            ? text.title.ejecting
            : phase === "verify"
              ? text.title.verify
              : phase === "cleanup"
                ? text.title.cleanup
                : phase === "contents"
                  ? text.title.contents
                  : text.title.running;
}

export function downloadJournal(run: RunLike, journal: RunJournal | null, t: TranslationDictionary): void {
  const entries = (journal?.entries ?? []) as JournalEntry[];
  const blob = new Blob([journalText(entries, t.runLog as Record<string, string>, journal?.timezone, languageOf(t))], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `pbo-run-${run.id}.log`;
  link.click();
  URL.revokeObjectURL(url);
}
