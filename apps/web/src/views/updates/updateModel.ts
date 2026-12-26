// Updates of PBO (Phase 10), pure parts (node:test).

export type UpdateStatus = "waiting" | "requested" | "running" | "success" | "failed" | "rolled_back" | "cancelled";

export interface AppUpdate {
  id: number;
  trigger: "manual" | "auto" | "command";
  status: UpdateStatus;
  from_version: string;
  to_version: string | null;
  requested_by: string | null;
  code: string | null;
  message: string | null;
  notes: string | null;
  created_at: string | null;
  finished_at: string | null;
  seen: boolean;
}

export interface UpdateOperation {
  kind: string;
  run_id: number | null;
  disk_id: number | null;
  disk: string | null;
}

export interface UpdatesOverview {
  installed: string;
  available: { version: string; url: string; published_at: string | null; prerelease: boolean; notes: string | null; notes_truncated: boolean } | null;
  update_available: boolean | null;
  major: boolean;
  ignored: boolean;
  /** False: the units of root are missing, `command` has to be run once by hand. */
  can_request: boolean;
  command: string;
  diagnostic_command: string;
  operations: UpdateOperation[];
  current: AppUpdate | null;
  step: string | null;
  last: AppUpdate | null;
  auto: { enabled: boolean; last: { at: string; version: string | null; result: string } | null };
}

export const UPDATE_STEPS = ["check", "download", "install", "restart"] as const;
export type UpdateStepKey = (typeof UPDATE_STEPS)[number];
export type UpdateStepState = "done" | "running" | "pending";

/** Steps of scripts/install/pbo-update.sh → what the screen shows. */
const STEP_OF: Record<string, UpdateStepKey> = {
  check: "check",
  download: "download",
  close: "install",
  stop: "install",
  dump: "install",
  swap: "install",
  python: "install",
  migrate: "install",
  system: "install",
  start: "restart",
};

/** PBO itself is stopped from "install" on: nothing can be read until it is back. */
export function updateSteps(step: string | null, online: boolean): UpdateStepState[] {
  let at = UPDATE_STEPS.indexOf(STEP_OF[step ?? ""] ?? "check");
  if (!online) at = Math.max(at, UPDATE_STEPS.indexOf("install"));
  return UPDATE_STEPS.map((_, index) => (index < at ? "done" : index === at ? "running" : "pending"));
}

/** Root puts the previous version back. */
export function isGoingBack(step: string | null): boolean {
  return step === "undo" || step === "restart";
}

export type UpdateScreen = { kind: "progress"; update: AppUpdate } | { kind: "result"; update: AppUpdate } | null;

/** What takes the whole screen: the update under way, or its result until it is closed. */
export function updateScreen(overview: UpdatesOverview | null): UpdateScreen {
  const current = overview?.current;
  if (current && (current.status === "requested" || current.status === "running")) return { kind: "progress", update: current };
  const last = overview?.last;
  if (!current && last && !last.seen && last.status !== "cancelled") return { kind: "result", update: last };
  return null;
}

/** The files of this page are those of another version. */
export function mustReload(before: UpdatesOverview | null, next: UpdatesOverview): boolean {
  return before !== null && before.installed !== next.installed;
}

/** Without an answer for this long, the screen gives the command to look further. */
export const SILENT_MS = 10 * 60_000;

/** How often to ask while something moves; null = the real-time stream is enough. */
export function pollDelay(overview: UpdatesOverview | null): number | null {
  const status = overview?.current?.status;
  if (status === "requested" || status === "running") return 2000;
  return status === "waiting" ? 10_000 : null;
}

/** The line of the inbox that announces the version still available. */
export function canIgnore(item: { event: string; title: string }, overview: UpdatesOverview | null): boolean {
  const version = overview?.update_available && !overview.ignored ? overview.available?.version : undefined;
  return item.event === "app_update_available" && version !== undefined && item.title.includes(version);
}
