// Phase 8.1: actions of a planning, "My plannings", planning added from a day.
import assert from "node:assert/strict";
import test from "node:test";

import { translations } from "../src/i18n.ts";
import { momentLabel, rotationFromNext, rotationOf, sortPlannings } from "../src/views/planning/calendarModel.ts";
import { firstOccurrence, newPlanForm } from "../src/views/planning/planningForm.ts";

const PARIS = "Europe/Paris";
// Monday 16 Nov 2026, 12:00 Paris.
const NOW = new Date("2026-11-16T11:00:00Z");

test("a date is written in the planning zone", () => {
  assert.equal(momentLabel("2026-12-24T08:00:00Z", PARIS, "fr"), "jeu. 24 déc. · 09:00");
  assert.equal(momentLabel("2026-12-24T23:30:00Z", PARIS, "en"), "Fri 25 Dec · 00:30");
});

test("plannings: active by next date, without a date, then inactive by name", () => {
  const planning = (title: string, enabled: boolean, next_occurrence_at: string | null) => ({ title, enabled, next_occurrence_at });
  const sorted = sortPlannings([
    planning("Disk 10", false, "2026-11-17T08:00:00Z"),
    planning("Once", true, null),
    planning("Later", true, "2026-12-01T08:00:00Z"),
    planning("Disk 2", false, null),
    planning("Soon", true, "2026-11-20T08:00:00Z"),
  ]);
  assert.deepEqual(sorted.map((item) => item.title), ["Soon", "Later", "Once", "Disk 2", "Disk 10"]);
  assert.deepEqual(rotationOf({ disk_serial: "a", rotation_disk_serials: ["a", "b"] }), ["a", "b"]);
  assert.deepEqual(rotationOf({ disk_serial: "a", rotation_disk_serials: null }), ["a"]);
  const from = (next_disk_serial: string | null, ...serials: string[]) => rotationFromNext({ disk_serial: "a", rotation_disk_serials: serials, next_disk_serial }).join("");
  assert.deepEqual([from("a", "a", "b"), from("b", "a", "b"), from("b", "a", "b", "c"), from("c", "a", "b", "c"), from(null, "a", "b")], ["ab", "ba", "bca", "cab", "ab"]);
});

test("added from a day of the calendar: that day and hour come first, nothing before", () => {
  // Thursday 14 Jan 2027, two months ahead.
  const form = newPlanForm("main", { day: { y: 2027, m: 1, d: 14 }, hour: 14, from: true });
  assert.deepEqual([form.weekdays, form.monthDay, form.hour, form.preset], [[3], 14, 14, "weekly"]);
  for (const preset of ["weekly", "biweekly", "monthly"] as const)
    assert.equal(firstOccurrence({ ...form, preset }, NOW, PARIS).toISOString(), "2027-01-14T13:00:00.000Z", preset);
  assert.equal(firstOccurrence({ ...form, preset: "custom", unit: "daily" }, NOW, PARIS).toISOString(), "2027-01-14T13:00:00.000Z");
  // Another weekday or day of the month: the first one after the chosen day.
  assert.equal(firstOccurrence({ ...form, weekdays: [0] }, NOW, PARIS).toISOString(), "2027-01-18T13:00:00.000Z");
  assert.equal(firstOccurrence({ ...form, preset: "monthly", monthDay: 3 }, NOW, PARIS).toISOString(), "2027-02-03T13:00:00.000Z");
  // A past day: the next one from now. "New planning" (no day chosen): as soon as possible.
  assert.equal(firstOccurrence(newPlanForm("main", { day: { y: 2026, m: 11, d: 5 }, hour: 9, from: true }), NOW, PARIS).toISOString(), "2026-11-19T08:00:00.000Z");
  assert.equal(firstOccurrence(newPlanForm("main", { day: { y: 2027, m: 1, d: 14 }, hour: 14 }), NOW, PARIS).toISOString(), "2026-11-19T13:00:00.000Z");
});

test("the server's refusals to skip are translated", () => {
  for (const lang of ["fr", "en"] as const)
    for (const code of ["planning_nothing_to_skip", "planning_occurrence_changed"] as const) assert.ok(translations[lang].planningV2.errors[code]);
});
