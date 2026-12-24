// B59 (cancelled is not failed) and B60 (PBO does not answer): pure parts.
import assert from "node:assert/strict";
import test, { type TestContext } from "node:test";

import { PROBE_INTERVAL_MS, connectionLost, isGatewayError, isOnline, onConnectionChange } from "../src/connection.ts";
import { translations } from "../src/i18n.ts";
import { ApiError, NETWORK_ERROR, SESSION_EXPIRED, errorText, isNetworkError } from "../src/notices.ts";
import { isCancelledRun, runTone } from "../src/runs/runState.ts";

test("a lost connection is announced once, asked again until PBO answers, then announced once more", async (t: TestContext) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const answers = [new Error("refused"), new Response("", { status: 502 }), new Response("{}", { status: 200 })];
  const probe = t.mock.method(globalThis, "fetch", async () => {
    const answer = answers.shift();
    if (answer instanceof Response) return answer;
    throw answer;
  });
  const seen: boolean[] = [];
  const stop = onConnectionChange(() => seen.push(isOnline()));
  connectionLost();
  connectionLost(); // every failed request of the page says so
  assert.deepEqual(seen, [false]);
  for (let count = 1; count <= 3; count += 1) {
    t.mock.timers.tick(PROBE_INTERVAL_MS);
    await new Promise((resolve) => setImmediate(resolve));
    assert.equal(probe.mock.callCount(), count);
  }
  assert.deepEqual(seen, [false, true]);
  t.mock.timers.tick(PROBE_INTERVAL_MS * 3);
  assert.equal(probe.mock.callCount(), 3, "no probe once PBO answers");
  stop();
});

test("a gateway error of a reverse proxy is PBO not answering", () => {
  assert.deepEqual([500, 502, 503, 504, 409].map(isGatewayError), [false, true, true, true, false]);
});

test("coded errors are translated, the API text is the fallback", () => {
  const network = new ApiError("", 0, NETWORK_ERROR);
  assert.ok(isNetworkError(network));
  assert.equal(errorText(network, translations.fr), "PBO ne répond pas. Nouvelle tentative…");
  assert.equal(errorText(new ApiError("Session expired", 401, SESSION_EXPIRED), translations.fr), "Session expirée. Reconnectez-vous.");
  assert.equal(errorText(new ApiError("x", 409, "planning_run_active"), translations.en, translations.en.planningV2.errors), translations.en.planningV2.errors.planning_run_active);
  assert.equal(errorText(new Error("free text"), translations.en), "free text");
});

test("a cancelled run is neutral, a failed one is not", () => {
  const cancelled = { status: "failed", current_step: "cancelled" };
  assert.ok(isCancelledRun(cancelled));
  assert.equal(runTone(cancelled), "off");
  assert.equal(runTone({ status: "failed", current_step: "sync" }), "err");
  assert.equal(runTone({ status: "success" }), "ok");
  assert.equal(runTone({ status: "running" }), "run");
});
