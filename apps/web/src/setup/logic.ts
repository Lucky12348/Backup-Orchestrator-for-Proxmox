// Pure helpers of the first-run wizard (no React, no imports: run by node:test).

export const SETUP_PATH = "/setup";

// Every step the wizard knows, in order. "notifications" (optional: a first
// channel + test, or "Later") is on since Phase 5j.
export const ALL_WIZARD_STEPS = ["admin", "mode", "agent", "pve", "pbs", "notifications", "checks", "done"] as const;
export type WizardStep = (typeof ALL_WIZARD_STEPS)[number];
export const NOTIFICATIONS_STEP_ENABLED = true;

/**
 * `direct`: no PBS to connect (or not chosen yet). `modeStep`: the installation
 * chooses its backup mode in the wizard (Phase 8.6); an existing one never does.
 */
export function visibleSteps(notificationsEnabled: boolean = NOTIFICATIONS_STEP_ENABLED, direct = false, modeStep = false): WizardStep[] {
  return ALL_WIZARD_STEPS.filter(
    (step) => (step !== "notifications" || notificationsEnabled) && (step !== "pbs" || !direct) && (step !== "mode" || modeStep),
  );
}

/** Steps shown in the indicator. */
export const WIZARD_STEPS: readonly WizardStep[] = visibleSteps();

export type WizardLanguage = "fr" | "en";
export type ThemePreference = "system" | "light" | "dark";

/**
 * Where the router must go, or null to stay. While the setup is not finished
 * every page leads to /setup; once finished, /setup leads to the dashboard.
 */
export function setupRedirect(pathname: string, setupCompleted: boolean | null): string | null {
  if (setupCompleted === null) return null; // status still loading
  const onSetup = pathname === SETUP_PATH || pathname.startsWith(`${SETUP_PATH}/`);
  if (!setupCompleted && !onSetup) return SETUP_PATH;
  if (setupCompleted && onSetup && !reconfigureStep(pathname)) return "/";
  return null;
}

/** Integrations "Reconfigure": /setup/reconfigure/<agent|pve|pbs> opens that step only. */
export const RECONFIGURE_PATH = `${SETUP_PATH}/reconfigure`;
export const RECONFIGURABLE_STEPS = ["agent", "pve", "pbs"] as const;
export type ReconfigurableStep = (typeof RECONFIGURABLE_STEPS)[number];

export function reconfigureStep(pathname: string): ReconfigurableStep | null {
  const value = pathname.startsWith(`${RECONFIGURE_PATH}/`) ? pathname.slice(RECONFIGURE_PATH.length + 1).replace(/\/$/, "") : "";
  return (RECONFIGURABLE_STEPS as readonly string[]).includes(value) ? (value as ReconfigurableStep) : null;
}

export function normalizeStep(
  value: string | null | undefined,
  notificationsEnabled: boolean = NOTIFICATIONS_STEP_ENABLED,
  direct = false,
  modeStep = false,
): WizardStep {
  const steps = visibleSteps(notificationsEnabled, direct, modeStep) as string[];
  if (steps.includes(value ?? "")) return value as WizardStep;
  if (direct && value === "pbs") return nextStep("pve", notificationsEnabled, true) ?? "done";
  // A hidden step stored server-side (feature switched off) resumes on Done's side.
  return value === "notifications" ? "pbs" : "agent";
}

/** Step after `step` among the visible ones (null after Done). */
export function nextStep(step: WizardStep, notificationsEnabled: boolean = NOTIFICATIONS_STEP_ENABLED, direct = false): WizardStep | null {
  const steps = visibleSteps(notificationsEnabled, direct);
  const index = steps.indexOf(step);
  return index >= 0 && index < steps.length - 1 ? steps[index + 1] : null;
}

/** Back target, or null when going back makes no sense (account created, setup done). */
export function previousStep(step: WizardStep, notificationsEnabled: boolean = NOTIFICATIONS_STEP_ENABLED, direct = false, modeStep = false): WizardStep | null {
  if (step === "admin" || step === "done") return null;
  const steps = visibleSteps(notificationsEnabled, direct, modeStep);
  const previous = steps[steps.indexOf(step) - 1];
  return previous && previous !== "admin" ? previous : null;
}

interface CheckState {
  status: string;
  code: string | null;
  params: Record<string, string | number>;
}

/** The setup can be finished: everything was read, and nothing fails. */
export function checkReady(checks: readonly CheckState[] | null): boolean {
  return Boolean(checks?.length) && checks!.every((check) => check.status === "ok");
}

/** The sentence of a check that is not green, with its values. */
export function checkProblem(check: CheckState, problems: Record<string, string>): string {
  const template = problems[check.code ?? ""] ?? check.code ?? "";
  return template.replace(/\{(\w+)\}/g, (_, name: string) => String(check.params[name] ?? "?"));
}

export function resolveTheme(preference: ThemePreference, systemPrefersDark: boolean): "light" | "dark" {
  if (preference === "system") return systemPrefersDark ? "dark" : "light";
  return preference;
}

export function nextThemePreference(preference: ThemePreference): ThemePreference {
  return preference === "system" ? "light" : preference === "light" ? "dark" : "system";
}

export interface ApiErrorDetail {
  code: string;
  message: string;
}

/**
 * FastAPI error bodies → one readable message: {"detail": {code, message}},
 * {"detail": "text"}, or validation errors [{loc, msg}]. Never raw JSON.
 */
export function parseApiError(status: number, body: string): ApiErrorDetail {
  let detail: unknown;
  try {
    detail = (JSON.parse(body) as { detail?: unknown }).detail;
  } catch {
    detail = undefined;
  }
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const value = detail as { code?: unknown; message?: unknown };
    if (typeof value.message === "string") {
      return { code: typeof value.code === "string" ? value.code : `http_${status}`, message: value.message };
    }
  }
  if (typeof detail === "string") return { code: `http_${status}`, message: detail };
  if (Array.isArray(detail)) {
    const lines = detail
      .map((item) => {
        const entry = item as { loc?: unknown[]; msg?: string };
        const field = (entry.loc ?? []).filter((part) => part !== "body").join(".");
        return field ? `${field}: ${entry.msg ?? ""}` : entry.msg ?? "";
      })
      .filter(Boolean);
    if (lines.length) return { code: "validation", message: lines.join("\n") };
  }
  if (status === 429) return { code: "too_many_attempts", message: "" };
  // An answer PBO did not write: a reverse proxy while it is stopped, or its own crash.
  if (status >= 502 && status <= 504) return { code: "network", message: "" };
  if (status >= 500) return { code: "server_error", message: "" };
  return { code: `http_${status}`, message: "" };
}

/** Seconds left before an ISO date, never negative. */
export function secondsUntil(iso: string, now: number): number {
  const target = Date.parse(iso);
  return Number.isNaN(target) ? 0 : Math.max(0, Math.round((target - now) / 1000));
}

export function formatCountdown(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}
