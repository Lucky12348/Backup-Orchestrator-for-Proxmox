// B60 (follow-up): the real-time stream breaks while nobody clicks. events.ts
// and connection.ts together, with a fake EventSource, window and fetch.
import assert from "node:assert/strict";
import test, { type TestContext } from "node:test";

class FakeSource {
  static CLOSED = 2;
  static all: FakeSource[] = [];
  readyState = 0;
  onopen?: () => void;
  onerror?: () => void;
  constructor() {
    FakeSource.all.push(this);
  }
  addEventListener() {}
  close() {
    this.readyState = 2;
  }
  opened() {
    this.readyState = 1;
    this.onopen?.();
  }
  /** `closed`: the browser gives up (HTTP error); otherwise it retries by itself. */
  broken(closed = false) {
    this.readyState = closed ? 2 : 0;
    this.onerror?.();
  }
}

const page = new EventTarget();
Object.assign(globalThis, {
  EventSource: FakeSource,
  // Looked up at each call: the mocked timers are used.
  window: Object.assign(page, {
    setTimeout: (run: () => void, delay: number) => setTimeout(run, delay),
    clearTimeout: (timer: ReturnType<typeof setTimeout>) => clearTimeout(timer),
  }),
});
const { PROBE_INTERVAL_MS, checkConnection, isOnline, onConnectionChange } = await import("../src/connection.ts");
const { isConnected, retainEvents } = await import("../src/events.ts");

type Answer = number | Error | Promise<Response>;
const settle = () => new Promise((resolve) => setImmediate(resolve));

function setup(t: TestContext) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  FakeSource.all = [];
  const state: { answer: Answer } = { answer: 200 };
  const probe = t.mock.method(globalThis, "fetch", async () => {
    const { answer } = state;
    if (answer instanceof Error) throw answer;
    return typeof answer === "number" ? new Response("", { status: answer }) : answer;
  });
  const seen: boolean[] = [];
  const stop = onConnectionChange(() => seen.push(isOnline()));
  const release = retainEvents();
  FakeSource.all[0].opened();
  t.after(() => {
    release();
    stop();
  });
  return { state, probe, seen, last: () => FakeSource.all[FakeSource.all.length - 1] };
}

for (const [name, answer] of [
  ["network error", new TypeError("Failed to fetch")],
  ["timeout", new DOMException("timed out", "TimeoutError")],
  ["gateway error of a proxy", 502],
] as [string, Answer][])
  test(`stream broken, ${name}: announced at once, reopened as soon as PBO is back`, async (t) => {
    const { state, probe, seen, last } = setup(t);
    state.answer = answer;
    last().broken();
    assert.equal(probe.mock.callCount(), 1, "asked at once");
    await settle();
    assert.deepEqual(seen, [false]);
    last().broken(true); // the browser's own retry fails too: nothing new to say
    await settle();
    assert.deepEqual(seen, [false]);
    assert.equal(probe.mock.callCount(), 1);

    state.answer = 200;
    const before = FakeSource.all.length;
    t.mock.timers.tick(PROBE_INTERVAL_MS);
    await settle();
    assert.deepEqual(seen, [false, true]);
    assert.ok(FakeSource.all.length > before, "a new stream, without waiting");
    last().opened();
    assert.ok(isConnected());
    const open = FakeSource.all.length;
    t.mock.timers.tick(60_000);
    assert.equal(FakeSource.all.length, open, "no second stream later");
  });

test("a stream waiting for its long retry delay is reopened when PBO is back", async (t) => {
  const { state, seen, last } = setup(t);
  // The stream alone is refused for a while: the delay grows (2, 4, 8, 16 s).
  for (const delay of [2000, 4000, 8000, 16_000]) {
    last().broken(true);
    await settle();
    t.mock.timers.tick(delay);
  }
  assert.deepEqual(seen, []);
  state.answer = 503;
  last().broken(true); // next retry in 30 s
  await settle();
  state.answer = 200;
  const before = FakeSource.all.length;
  t.mock.timers.tick(PROBE_INTERVAL_MS);
  await settle();
  assert.equal(FakeSource.all.length, before + 1);
  assert.deepEqual(seen, [false, true]);
});

test("end of the stream (one hour), expired session: nothing is announced", async (t) => {
  const { state, seen, last } = setup(t);
  last().broken(); // the browser reconnects by itself
  await settle();
  last().opened();
  last().broken(true); // 401: the stream is refused, the public route answers
  await settle();
  state.answer = 401;
  last().broken(true);
  await settle();
  assert.deepEqual(seen, []);
  assert.ok(isOnline());
});

// A1 (8.4.1): the page of an expired session stayed frozen, without a word.
test("stream refused while PBO answers: the session is checked, an expired one is said", async (t) => {
  const { seen, last } = setup(t);
  let expired = 0;
  const listener = () => (expired += 1);
  page.addEventListener("pbo:auth-expired", listener);
  t.after(() => page.removeEventListener("pbo:auth-expired", listener));
  const asked: string[] = [];
  let session = 200;
  t.mock.method(globalThis, "fetch", async (url: string) => {
    asked.push(url);
    return new Response("", { status: url.endsWith("/auth/me") ? session : 200 });
  });

  last().broken(); // the browser reconnects by itself: nothing to check yet
  await settle();
  assert.deepEqual(asked, ["/api/v1/setup/status"]);
  last().broken(true); // refused for another reason
  await settle();
  await settle();
  assert.equal(expired, 0);
  session = 401;
  last().broken(true);
  await settle();
  await settle();
  assert.equal(expired, 1);
  assert.deepEqual(seen, [], "PBO answers: not a lost connection");
});

test("one check at a time", async (t) => {
  const { state, probe, seen } = setup(t);
  let fail: (error: Error) => void = () => undefined;
  state.answer = new Promise<Response>((_, reject) => (fail = reject));
  const checks = [checkConnection(), checkConnection(), checkConnection()];
  assert.equal(probe.mock.callCount(), 1);
  fail(new TypeError("Failed to fetch"));
  await Promise.all(checks);
  assert.deepEqual(seen, [false]);
  state.answer = 200;
  t.mock.timers.tick(PROBE_INTERVAL_MS);
  await settle();
  assert.ok(isOnline());
});

test("leaving the page announces nothing; a download does not silence it for long", async (t) => {
  const { state, seen, last } = setup(t);
  state.answer = new TypeError("aborted");
  page.dispatchEvent(new Event("beforeunload"));
  last().broken();
  await settle();
  assert.deepEqual(seen, []);
  t.mock.timers.tick(5000); // still here: it was a download
  last().broken();
  await settle();
  assert.deepEqual(seen, [false]);
  state.answer = 200;
  t.mock.timers.tick(PROBE_INTERVAL_MS);
  await settle();
  assert.deepEqual(seen, [false, true]);
});
