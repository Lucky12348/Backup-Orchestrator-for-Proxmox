// Interface style "console": what needs attention, the next step, the tree, the
// state of a machine, the words and the colours. No rendering here.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import test, { before } from "node:test";
import { build } from "esbuild";

import { initialMonitorState, monitorReducer, type RunLike as MonitoredRun } from "../src/runs/runModel.ts";
import {
  currentRow,
  isPlanned,
  machineInRun,
  machineState,
  nextStep,
  orderAttention,
  TASKS,
  tasksHeight,
  treeMove,
  treeRows,
  type Attention,
  type EventLike,
  type MachineLike,
} from "../src/styles/console/consoleModel.ts";
import type { DiskLike } from "../src/views/disks/diskModel.ts";
import { DISK_COLORS } from "../src/views/disks/diskProfile.ts";
import { contrast, hex, styleTokens } from "./contrast.ts";

const WEB = join(import.meta.dirname, "..");
const css = readFileSync(join(WEB, "src", "styles", "console", "console.css"), "utf8");
const NOW = new Date("2026-12-26T12:00:00Z");

// --- Machines ---------------------------------------------------------------------------

const copy = (over = {}) => ({ disk_id: 1, disk_name: "Blue", color: "blue", newest: "2026-12-24T04:00:00", versions: 2, damaged: 0, ...over });
const vm = (over: Partial<MachineLike> = {}): MachineLike => ({
  name: "nas",
  vm_type: "ct",
  external_id: "110",
  ignored: false,
  last_backup_at: "2026-12-24T04:00:00",
  last_external_copy_at: "2026-12-24T04:00:00",
  external_copies: [copy()],
  ...over,
});
const none = { last_backup_at: null, last_external_copy_at: null, external_copies: [] };

test("machine: a problem is never shown as a success", () => {
  const state = (over: Partial<MachineLike>, mode: "pbs" | "direct" = "direct") => machineState(vm(over), mode, 30, NOW);
  assert.deepEqual(state({}), { mark: "ok", reason: "ok" });
  assert.deepEqual(state(none), { mark: "err", reason: "never" });
  assert.deepEqual(state({ external_copies: [copy({ versions: 1, damaged: 1 })] }), { mark: "err", reason: "only_damaged" });
  assert.deepEqual(state({ last_backup_at: null, external_copies: [copy({ versions: 1, damaged: 1 })] }), { mark: "err", reason: "only_damaged" });
  assert.deepEqual(state({ external_copies: [copy({ damaged: 1 })] }), { mark: "warn", reason: "damaged" });
  assert.deepEqual(state({ last_backup_at: "2026-11-01T04:00:00" }), { mark: "warn", reason: "stale", days: 55 });
  assert.deepEqual(state({ ...none, ignored: true }), { mark: "off", reason: "excluded" });
});

test("machine, PBS mode: the backup in PBS and the copy on a disk are two things", () => {
  const state = (over: Partial<MachineLike>) => machineState(vm(over), "pbs", 30, NOW);
  assert.deepEqual(state({}), { mark: "ok", reason: "ok" });
  assert.deepEqual(state({ last_external_copy_at: null, external_copies: [] }), { mark: "warn", reason: "no_disk_copy" });
  assert.deepEqual(state({ last_backup_at: null }), { mark: "warn", reason: "not_in_pbs" });
  // Fresh in PBS, old on the disks: still to be watched.
  assert.equal(state({ last_backup_at: "2026-12-26T04:00:00", last_external_copy_at: "2026-10-01T04:00:00" }).reason, "stale");
});

test("machine: what the task in progress does with it; a restore says nothing", () => {
  const run = { status: "running", kind: "backup", current_group: null, machines: [{ group: "ct/110", status: "running" }, { group: "vm/101", status: "waiting" }, { group: "vm/102", status: "success" }] };
  assert.equal(machineInRun(run, "ct/110"), "running");
  assert.equal(machineInRun(run, "vm/101"), "waiting");
  assert.equal(machineInRun(run, "vm/102"), null);
  assert.equal(machineInRun({ ...run, kind: "restore" }, "ct/110"), null);
  assert.equal(machineInRun({ ...run, status: "success" }, "ct/110"), null);
  assert.equal(machineInRun({ status: "running", current_group: "ct/110", machines: null }, "ct/110"), "running");
});

test("machine: planned by an active schedule, by name or because it takes everything", () => {
  assert.equal(isPlanned(vm(), [{ enabled: true, vm_groups: null }]), true);
  assert.equal(isPlanned(vm(), [{ enabled: true, vm_groups: ["ct/110"] }]), true);
  assert.equal(isPlanned(vm(), [{ enabled: true, vm_groups: ["vm/110"] }]), false);
  assert.equal(isPlanned(vm(), [{ enabled: false, vm_groups: null }]), false);
});

// --- What to do --------------------------------------------------------------------------

test("attention: what stops everything, what is lost, what waits for an answer, the rest", () => {
  const line = (kind: Attention["kind"], tone: Attention["tone"], key = "") => ({ kind, tone, key });
  const ordered = orderAttention([
    line("disk_alert", "warn", "first"),
    line("new_disk", "warn"),
    line("disk_alert", "err"),
    line("disk_alert", "warn", "second"),
    line("never", "err"),
    line("no_disk", "warn"),
    line("agent_offline", "err"),
    line("proxmox_down", "err"),
  ]);
  assert.deepEqual(ordered.map((item) => item.kind + item.key), ["proxmox_down", "agent_offline", "no_disk", "never", "disk_alert", "new_disk", "disk_alertfirst", "disk_alertsecond"]);
});

const disk = (id: number, name: string, over: Partial<DiskLike> = {}): DiskLike => ({
  id,
  serial_number: `SN${id}`,
  display_name: name,
  capacity_gb: 4000,
  connected: false,
  trusted: true,
  status: "unplugged",
  direct_disk: { state: "mounted" },
  ...over,
});
const plugged = { connected: true, status: "known" };
const event = (over: Partial<EventLike> = {}): EventLike => ({
  id: 7,
  enabled: true,
  disk_serial: "SN1",
  disk_label_or_model: "Blue",
  rotation_disk_serials: ["SN1", "SN2"],
  next_occurrence_at: "2026-12-27T20:00:00",
  next_disk_serial: "SN2",
  ...over,
});

test("next step: eject the disk that is there, plug the next one in", () => {
  const step = nextStep([event()], [disk(1, "Blue", plugged), disk(2, "Green")], [], "direct", NOW);
  assert.deepEqual(step, { eventId: 7, at: "2026-12-27T20:00:00", disk: { id: 2, name: "Green" }, diskName: "Green", need: "plug", eject: [{ id: 1, name: "Blue" }], unplug: [] });
});

test("next step: nothing to do when the right disk is there, whatever else is plugged in", () => {
  const step = nextStep([event()], [disk(1, "Blue", plugged), disk(2, "Green", plugged)], [], "direct", NOW);
  assert.equal(step?.need, "nothing");
  assert.deepEqual(step?.eject, []);
  const bare = [disk(1, "Blue"), disk(2, "Green", { ...plugged, direct_disk: null })];
  assert.equal(nextStep([event()], bare, [], "direct", NOW)?.need, "prepare");
  assert.equal(nextStep([event()], bare, [], "pbs", NOW)?.need, "nothing");
});

test("next step: an ejected disk is unplugged, or plugged in again when it is the next one", () => {
  const ejected = { connected: true, status: "ejected", handoff_status: "ejected" };
  assert.deepEqual(nextStep([event()], [disk(1, "Blue", ejected), disk(2, "Green")], [], "direct", NOW)?.unplug, [{ id: 1, name: "Blue" }]);
  assert.equal(nextStep([event()], [disk(1, "Blue"), disk(2, "Green", ejected)], [], "direct", NOW)?.need, "replug");
});

test("next step: the soonest active schedule; an unknown disk keeps its name; nothing planned", () => {
  const later = event({ id: 8, next_occurrence_at: "2026-12-30T20:00:00" });
  const past = event({ id: 9, next_occurrence_at: "2026-12-01T20:00:00" });
  assert.equal(nextStep([later, past, event()], [], [], "direct", NOW)?.eventId, 7);
  const unknown = nextStep([event({ next_disk_serial: null })], [], [], "direct", NOW);
  assert.deepEqual([unknown?.disk, unknown?.diskName], [null, "Blue"]);
  assert.equal(nextStep([event({ enabled: false }), past], [], [], "direct", NOW), null);
});

// --- Tree --------------------------------------------------------------------------------

const item = (id: string, label: string, to: string) => ({ id, label, to });
const top = [item("home", "Overview", "/")];
const groups = [
  { key: "machines" as const, label: "Machines", to: "/assets", items: [item("m101", "101 home-assistant", "/machines/101"), item("m10", "10 Évier", "/machines/10")] },
  { key: "disks" as const, label: "Disks", to: "/disks", items: [item("d1", "Blue vault", "/disks/1")] },
  { key: "manage" as const, label: "Manage", items: [item("planning", "Schedule", "/planning")] },
];
const ids = (closed: string[] = [], query = "") => treeRows(top, groups, new Set(closed), query).map((row) => row.id);

test("tree: closed groups hide their rows; a filter looks everywhere, without accents", () => {
  assert.deepEqual(ids(), ["home", "machines", "m101", "m10", "disks", "d1", "manage", "planning"]);
  assert.deepEqual(ids(["machines"]), ["home", "machines", "disks", "d1", "manage", "planning"]);
  assert.deepEqual(ids(["machines"], "EVIER"), ["machines", "m10"]);
  assert.deepEqual(ids([], "zzz"), []);
});

test("tree: the keyboard moves as in any tree", () => {
  const rows = treeRows(top, groups, new Set(["disks"]));
  const move = (id: string | null, key: string) => treeMove(rows, id, key);
  assert.deepEqual(move("home", "ArrowDown"), { focus: "machines" });
  assert.deepEqual(move("home", "ArrowUp"), { focus: "home" });
  assert.deepEqual(move("planning", "ArrowDown"), { focus: "planning" });
  assert.deepEqual(move("machines", "ArrowRight"), { focus: "m101" });
  assert.deepEqual(move("machines", "ArrowLeft"), { toggle: "machines" });
  assert.deepEqual(move("disks", "ArrowRight"), { toggle: "disks" });
  assert.equal(move("disks", "ArrowLeft"), null);
  assert.deepEqual(move("m10", "ArrowLeft"), { focus: "machines" });
  assert.deepEqual(move("m10", "End"), { focus: "planning" });
  assert.equal(move("m10", "x"), null);
  assert.equal(treeMove([], null, "ArrowDown"), null);
});

test("tree: one row is the current page, and /machines/10 is not /machines/101", () => {
  const rows = treeRows(top, groups, new Set());
  assert.equal(currentRow(rows, "/"), "home");
  assert.equal(currentRow(rows, "/machines/101"), "m101");
  assert.equal(currentRow(rows, "/disks"), "disks");
  assert.equal(currentRow(rows, "/disks/9"), "disks");
  assert.equal(currentRow(rows, "/nowhere"), null);
});

test("panel of the tasks: the height kept is always usable", () => {
  assert.equal(tasksHeight("250"), 250);
  for (const value of [null, "", "abc", -5, NaN]) assert.equal(tasksHeight(value), TASKS.initial);
  assert.equal(tasksHeight(9999), TASKS.max);
  assert.equal(tasksHeight(400, 300), 300);
  assert.equal(tasksHeight(400, 10), TASKS.min);
});

test("page of a task: reading an old one, then leaving, goes back to the one under way", () => {
  const run = (id: number, status: string) => ({ id, status }) as MonitoredRun;
  let state = monitorReducer(initialMonitorState, { type: "loaded", run: run(5, "running") });
  state = monitorReducer(state, { type: "loaded", run: run(3, "success") });
  state = monitorReducer(state, { type: "follow", runId: 3 });
  assert.deepEqual([state.activeRunId, state.open], [3, false]);
  assert.equal(monitorReducer(state, { type: "follow", runId: null }).activeRunId, 5);
});

// --- Words ---------------------------------------------------------------------------------

type Texts = { [key: string]: unknown };
let words: { consoleWords: (language: string, mode: string) => Texts; dictionary: (language: string, mode: string) => Texts; languageOf: (t: Texts) => string; CONSOLE_TEXT: Texts };
before(async () => {
  const outfile = join(import.meta.dirname, ".build", "consoleWords.mjs");
  await build({
    stdin: { contents: 'export { consoleWords } from "./src/styles/console/words"; export { dictionary, languageOf } from "./src/i18nDirect"; export { CONSOLE_TEXT } from "./src/styles/console/text";', resolveDir: WEB, loader: "ts" },
    outfile,
    bundle: true,
    format: "esm",
    logLevel: "silent",
  });
  words = await import(`file://${outfile.replaceAll("\\", "/")}`);
});

const flat = (value: unknown, path = ""): [string, string][] =>
  typeof value === "string" ? [[path, value]] : value && typeof value === "object" ? Object.entries(value).flatMap(([key, inner]) => flat(inner, path ? `${path}.${key}` : key)) : [];
const holes = (text: string) => [...new Set(text.match(/\{\w+\}/g) ?? [])].sort();

test("words: same keys as the common texts, no value lost, the language is still known", () => {
  for (const language of ["en", "fr"])
    for (const mode of ["direct", "pbs"]) {
      const own = words.consoleWords(language, mode);
      const common = new Map(flat(words.dictionary(language, mode)));
      assert.equal(words.languageOf(own), language);
      assert.equal(own, words.consoleWords(language, mode), "the same object each time: it is in dependency lists");
      assert.deepEqual(flat(own).map(([key]) => key).sort(), [...common.keys()].sort());
      for (const [key, text] of flat(own)) for (const hole of holes(text)) assert.ok(holes(common.get(key) as string).includes(hole), `${language} ${mode} ${key}: ${hole} is never filled`);
    }
});

test("words: the automatic names of the schedules are saved on the server, they never change", () => {
  for (const language of ["en", "fr"]) {
    const kept = (t: Texts) => flat(t).filter(([key]) => /^planningV2\.form\.(autoTitle|sentence|and)(\.|$)/.test(key));
    assert.ok(kept(words.dictionary(language, "direct")).length > 3);
    assert.deepEqual(kept(words.consoleWords(language, "direct")), kept(words.dictionary(language, "direct")));
  }
});

test("words: French and English say the same things, with the same values", () => {
  const [en, fr] = [new Map(flat(words.CONSOLE_TEXT.en)), new Map(flat(words.CONSOLE_TEXT.fr))];
  assert.deepEqual([...en.keys()].sort(), [...fr.keys()].sort());
  for (const [key, text] of en) assert.deepEqual(holes(text), holes(fr.get(key) as string), key);
});

// --- Colours ---------------------------------------------------------------------------------

/** Tokens of this style only: triplets, and hexadecimal ones. */
function own(theme: "dark" | "light") {
  const read = (which: "dark" | "light") => {
    const start = css.indexOf(which === "dark" ? '.pbo-ui[data-style="console"] {' : '.pbo-ui[data-style="console"][data-theme="light"] {');
    const part = css.slice(start, css.indexOf("\n}", start));
    const found: Record<string, [number, number, number]> = {};
    for (const [, name, r, g, b, comment] of part.matchAll(/--cs-([\w-]+): (\d+) (\d+) (\d+);(?: \/\* (#[0-9A-F]{6}))?/g)) {
      found[name] = [Number(r), Number(g), Number(b)];
      if (comment) assert.deepEqual(hex(comment), found[name], `${which} ${name}: the comment is another colour`);
    }
    for (const [, name, value] of part.matchAll(/--cs-([\w-]+): (#[0-9a-f]{6});/g)) found[name] = hex(value);
    return found;
  };
  return theme === "dark" ? read("dark") : { ...read("dark"), ...read("light") };
}

for (const theme of ["dark", "light"] as const) {
  test(`console, ${theme}: every text pair is AA, every mark can be seen`, () => {
    const t = { ...styleTokens(css, "console", "dark"), ...styleTokens(css, "console", theme) };
    const c = own(theme);
    const surfaces = { bg: t.bg, subtle: t.subtle, hover: t.hover, tree: c.tree, button: c.button, "row-err": c["row-err"], "row-current": c["row-current"] };
    const enough = (a: string, b: string, ratio: number, least: number) => assert.ok(ratio >= least, `${a} on ${b}: ${ratio.toFixed(2)}`);
    for (const [name, surface] of Object.entries(surfaces)) for (const text of ["fg", "muted", "accent-text", "danger-text"]) enough(text, name, contrast(t[text], surface), 4.5);
    for (const name of ["bg", "subtle", "hover"]) for (const text of ["success-text", "warning-text"]) enough(text, name, contrast(t[text], t[name]), 4.5);
    enough("fg", "selected", contrast(t.fg, c.selected), 4.5);
    enough("accent-fg", "accent", contrast(t["accent-fg"], t.accent), 4.5);
    for (const text of ["header-fg", "header-muted"]) enough(text, "header", contrast(c[text], c.header), 4.5);
    for (const line of ["focus", "border-strong"]) enough(line, "bg", contrast(t[line], t.bg), 3);
    for (const mark of ["ok", "warn", "err", "run", "wait"]) for (const name of ["bg", "tree"] as const) enough(mark, name, contrast(c[mark], surfaces[name]), 3);
  });
}

test("console: each disk colour the operator may choose is there", () => {
  for (const color of [...DISK_COLORS, "none"]) assert.match(css, new RegExp(`\\[data-disk-color="${color}"\\] \\{ --disk: #`), color);
});
