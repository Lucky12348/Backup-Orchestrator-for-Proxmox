// A1 (Phase 8.4.1): the session as the page sees it. The token stays in an
// HttpOnly cookie: this module only asks the API whether the session is still
// valid, and extends it while the operator really uses the page.
// Pure module (node:test).

/** The session is over: AuthContext shows the login page over the same address. */
export const AUTH_EXPIRED_EVENT = "pbo:auth-expired";
/** One extension per minute of activity at most. */
export const EXTEND_INTERVAL_MS = 60_000;
/** What a person does. Not `scroll` (a refresh moves the page too), not `mousemove`. */
const ACTIVITY_EVENTS = ["pointerdown", "keydown", "wheel", "touchmove"];

let extension: Promise<void> = Promise.resolve();

async function ask(path: string, method: "GET" | "POST"): Promise<void> {
  try {
    const response = await fetch(`/api/v1/auth/${path}`, { method, credentials: "same-origin", cache: "no-store" });
    if (response.status === 401) window.dispatchEvent(new CustomEvent(AUTH_EXPIRED_EVENT));
  } catch {
    /* PBO does not answer: connection.ts says it */
  }
}

export function checkSession(): Promise<void> {
  return ask("me", "GET");
}

/** Resolved when no extension is on its way. */
export function extensionDone(): Promise<void> {
  return extension;
}

/** Extends the session on real input (`isTrusted`: not a script's event).
 * A forgotten tab sends nothing, whatever it refreshes. */
export function watchActivity(now: () => number = Date.now): () => void {
  let last = Number.NEGATIVE_INFINITY;
  const active = (event: Event) => {
    if (!event.isTrusted || now() - last < EXTEND_INTERVAL_MS) return;
    last = now();
    extension = ask("session/extend", "POST");
  };
  ACTIVITY_EVENTS.forEach((name) => window.addEventListener(name, active, { capture: true, passive: true }));
  return () => ACTIVITY_EVENTS.forEach((name) => window.removeEventListener(name, active, { capture: true }));
}
