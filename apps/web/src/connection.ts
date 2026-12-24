// B60: is PBO answering? api.ts reports a request that got no answer, and
// events.ts asks for a check when the real-time stream breaks; from there a
// public route is asked every few seconds until it answers. The shell
// shows ONE toast meanwhile (ConnectionToast), then the data is reloaded.
// Requests are never sent again by themselves: an action may have been done.
// Pure module (node:test).

// Under /api (the dev server proxies it) and it reads the database.
const PROBE_URL = "/api/v1/setup/status";
export const PROBE_INTERVAL_MS = 3000;
const PROBE_TIMEOUT_MS = 5000;

let online = true;
let leaving = false;
let pending: Promise<boolean> | null = null;
const listeners = new Set<() => void>();

function set(value: boolean) {
  online = value;
  listeners.forEach((listener) => listener());
}

export function isOnline(): boolean {
  return online;
}

export function onConnectionChange(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function connectionLost(): void {
  // Leaving the page aborts its requests and its stream: PBO is not the cause.
  if (!online || leaving) return;
  set(false);
  scheduleProbe();
}

function scheduleProbe() {
  setTimeout(() => void probe(), PROBE_INTERVAL_MS);
}

async function probe() {
  if (await answers()) return set(true);
  scheduleProbe();
}

/** The real-time stream broke: says so only when PBO does not answer. The end
 * of a stream (one hour) or an expired session is not a lost connection.
 * True when this check found PBO answering. */
export async function checkConnection(): Promise<boolean> {
  if (!online || pending) return false; // already being checked
  if (await answers()) return true;
  connectionLost();
  return false;
}

/** One request at a time, whoever asks. Any answer of PBO counts, even an error. */
function answers(): Promise<boolean> {
  pending ??= fetch(PROBE_URL, { credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(PROBE_TIMEOUT_MS) })
    .then(
      (response) => !isGatewayError(response.status),
      () => false,
    )
    .finally(() => {
      pending = null;
    });
  return pending;
}

/** `beforeunload` also fires for a download, where the page stays: a few seconds only. */
function watchPageChanges() {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const leave = () => {
    leaving = true;
    clearTimeout(timer);
    timer = setTimeout(() => (leaving = false), PROBE_TIMEOUT_MS);
  };
  window.addEventListener("beforeunload", leave);
  window.addEventListener("pagehide", leave);
  window.addEventListener("pageshow", () => (leaving = false)); // back from the browser's page cache
}
if (typeof window !== "undefined") watchPageChanges();

/** A reverse proxy answering in PBO's place while it is stopped. */
export function isGatewayError(status: number): boolean {
  return status >= 502 && status <= 504;
}
