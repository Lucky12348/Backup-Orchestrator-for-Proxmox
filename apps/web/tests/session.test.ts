// A1 (Phase 8.4.1): only the operator's own input extends the session.
import assert from "node:assert/strict";
import test from "node:test";

const listeners = new Map<string, (event: Event) => void>();
const expired: string[] = [];
Object.assign(globalThis, {
  window: {
    addEventListener: (name: string, run: (event: Event) => void) => listeners.set(name, run),
    removeEventListener: (name: string) => listeners.delete(name),
    dispatchEvent: (event: Event) => expired.push(event.type),
  },
});
const { AUTH_EXPIRED_EVENT, EXTEND_INTERVAL_MS, extensionDone, watchActivity } = await import("../src/session.ts");

const input = (name: string, isTrusted = true) => listeners.get(name)?.({ isTrusted } as Event);

test("input extends the session once a minute; a forgotten tab or a script never does", async (t) => {
  let now = 1000;
  let status = 200;
  const sent = t.mock.method(globalThis, "fetch", async () => new Response("{}", { status }));
  const stop = watchActivity(() => now);

  now += 10 * EXTEND_INTERVAL_MS;
  assert.equal(sent.mock.callCount(), 0, "time alone does nothing");
  input("pointerdown", false);
  assert.equal(sent.mock.callCount(), 0, "a script's click does not count");

  input("pointerdown");
  input("keydown");
  input("wheel");
  assert.equal(sent.mock.callCount(), 1);
  const [url, init] = sent.mock.calls[0].arguments as unknown as [string, RequestInit];
  assert.equal(url, "/api/v1/auth/session/extend");
  assert.equal(init.method, "POST");
  now += EXTEND_INTERVAL_MS;
  input("keydown");
  assert.equal(sent.mock.callCount(), 2);
  await extensionDone();
  assert.deepEqual(expired, []);

  status = 401;
  now += EXTEND_INTERVAL_MS;
  input("touchmove");
  await extensionDone();
  assert.deepEqual(expired, [AUTH_EXPIRED_EVENT]);

  stop();
  assert.equal(listeners.size, 0);
});

test("signing out waits for the extension on its way: its cookie would open the session again", async (t) => {
  let answer: (response: Response) => void = () => undefined;
  t.mock.method(globalThis, "fetch", () => new Promise<Response>((resolve) => (answer = resolve)));
  const stop = watchActivity(() => 0);
  input("pointerdown");
  let done = false;
  const waiting = extensionDone().then(() => (done = true));
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(done, false);
  answer(new Response("{}"));
  await waiting;
  assert.equal(done, true);
  stop();
});
