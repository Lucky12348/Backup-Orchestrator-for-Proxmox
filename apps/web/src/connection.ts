// B60: is PBO answering? api.ts reports a request that got no answer; from
// there a public route is asked every few seconds until it answers. The shell
// shows ONE toast meanwhile (ConnectionToast), then the data is reloaded.
// Requests are never sent again by themselves: an action may have been done.
// Pure module (node:test).

// Under /api (the dev server proxies it) and it reads the database.
const PROBE_URL = "/api/v1/setup/status";
export const PROBE_INTERVAL_MS = 3000;
const PROBE_TIMEOUT_MS = 5000;

let online = true;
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
  if (!online) return;
  set(false);
  scheduleProbe();
}

function scheduleProbe() {
  setTimeout(() => void probe(), PROBE_INTERVAL_MS);
}

async function probe() {
  try {
    const response = await fetch(PROBE_URL, { credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(PROBE_TIMEOUT_MS) });
    if (response.ok) return set(true);
  } catch {
    // Still down.
  }
  scheduleProbe();
}

/** A reverse proxy answering in PBO's place while it is stopped. */
export function isGatewayError(status: number): boolean {
  return status >= 502 && status <= 504;
}
