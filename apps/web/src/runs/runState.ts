// How a run that is over (or not) is shown, the same everywhere: dashboard,
// disks, activity, run modal, palette. Pure (node:test).

export type RunTone = "ok" | "err" | "run" | "off";

interface RunOutcome {
  status: string;
  current_step?: string | null;
}

/** B56/B59: ended by the operator's Cancel (failed + step "cancelled"): not a failure. */
export function isCancelledRun(run: RunOutcome): boolean {
  return run.status === "failed" && run.current_step === "cancelled";
}

export function runTone(run: RunOutcome): RunTone {
  if (run.status === "pending" || run.status === "running") return "run";
  if (run.status === "success") return "ok";
  return run.status === "failed" && !isCancelledRun(run) ? "err" : "off";
}
