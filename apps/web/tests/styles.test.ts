// Interface styles: the list, the tokens of each (contrast), what "bay" shows where.
import assert from "node:assert/strict";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { diskHeight, isUsable, matrixColumns, offsite, panelWidth, placeDisks, sharedPlace, daysSince, PANEL } from "../src/styles/bay/bayModel.ts";
import { FALLBACK_STYLE, readStyle, UI_STYLES } from "../src/styles/styleModel.ts";
import { DISK_COLORS } from "../src/views/disks/diskProfile.ts";

const WEB = join(import.meta.dirname, "..");
const read = (...path: string[]) => readFileSync(join(WEB, ...path), "utf8");
const css = read("src", "styles", "bay", "bay.css");

test("the styles are those the server accepts; an unknown one is the classic look", () => {
  const spec = read("..", "api", "app", "services", "settings_service.py").match(/_spec\("UI_STYLE",[^)]*choices=\(([^)]*)\)/);
  assert.ok(spec);
  assert.deepEqual([...spec[1].matchAll(/"(\w+)"/g)].map((match) => match[1]).sort(), [...UI_STYLES].sort());
  assert.equal(readStyle("bay"), "bay");
  for (const value of ["matrix", "", null, undefined, 3]) assert.equal(readStyle(value), "classic");
  assert.equal(FALLBACK_STYLE, "classic");
});

test("a style never imports another one, and nothing shared imports a style's code", () => {
  for (const style of UI_STYLES) {
    const dir = join(WEB, "src", "styles", style);
    for (const file of readdirSync(dir)) {
      const source = readFileSync(join(dir, file), "utf8");
      for (const other of UI_STYLES) if (other !== style) assert.ok(!new RegExp(`from "\\.\\./${other}[/"]`).test(source), `${style}/${file} imports ${other}`);
    }
  }
  const registry = read("src", "styles", "registry.ts");
  for (const [, path] of registry.matchAll(/^import \{[^}]*\} from "\.\/(\w+\/[^"]+)"/gm)) assert.ok(path.endsWith("/Preview"), path);
});

test("each font is shipped with its licence", () => {
  const fonts = ["src/styles/bay/bay.css", "src/styles/classic/classic.css"].flatMap((file) => [...read(file).matchAll(/@fontsource-variable\/([a-z]+)/g)].map((match) => match[1]));
  assert.ok(fonts.includes("archivo") && fonts.includes("geist"));
  for (const font of new Set(fonts)) {
    const file = join(WEB, "public", "fonts", `${font[0].toUpperCase()}${font.slice(1)}-LICENSE.txt`);
    assert.ok(existsSync(file) && readFileSync(file, "utf8").includes("SIL Open Font License"), font);
  }
});

// --- Contrast (WCAG): read in the CSS, so that a changed colour is checked ----------

type Rgb = [number, number, number];
const hex = (value: string): Rgb => [1, 3, 5].map((index) => parseInt(value.slice(index, index + 2), 16)) as Rgb;
function contrast(a: Rgb, b: Rgb): number {
  const light = (color: Rgb) => {
    const [r, g, blue] = color.map((part) => (part / 255 <= 0.04045 ? part / 255 / 12.92 : ((part / 255 + 0.055) / 1.055) ** 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * blue;
  };
  const [high, low] = [light(a), light(b)].sort((x, y) => y - x);
  return (high + 0.05) / (low + 0.05);
}
function tokens(theme: "dark" | "light"): Record<string, Rgb> {
  const start = theme === "dark" ? '.pbo-ui[data-style="bay"] {' : '.pbo-ui[data-style="bay"][data-theme="light"] {';
  const block = css.slice(css.indexOf(start), css.indexOf("}", css.indexOf(start)));
  const found: Record<string, Rgb> = {};
  for (const [, name, r, g, b, comment] of block.matchAll(/--(?:pbo|bay)-([\w-]+): (\d+) (\d+) (\d+);(?: \/\* (#[0-9A-F]{6}))?/g)) {
    found[name] = [Number(r), Number(g), Number(b)];
    if (comment) assert.deepEqual(hex(comment), found[name], `${theme} ${name}: the comment is another colour`);
  }
  return found;
}

for (const theme of ["dark", "light"] as const) {
  test(`bay, ${theme}: every text pair is AA`, () => {
    const t = tokens(theme);
    const pairs: [string, string][] = [];
    for (const surface of ["bg", "surface", "subtle", "hover", "control", "frame"]) for (const text of ["fg", "muted", "success-text", "warning-text", "danger-text"]) pairs.push([text, surface]);
    for (const surface of ["bg", "surface", "subtle", "control", "frame"]) pairs.push(["faint", surface]);
    pairs.push(["accent-fg", "accent"], ["nav-on-fg", "nav-on"], ["console-fg", "console"]);
    for (const [text, surface] of pairs) {
      const ratio = contrast(t[text], t[surface]);
      assert.ok(ratio >= 4.5, `${text} on ${surface}: ${ratio.toFixed(2)}`);
    }
    for (const surface of ["bg", "surface", "control"]) for (const line of ["focus", "border-strong"]) assert.ok(contrast(t[line], t[surface]) >= 3, `${line} on ${surface}`);
  });
}

test("bay: every disk colour the operator may choose is there, with readable text on both parts", () => {
  for (const color of [...DISK_COLORS, "none"]) {
    const rule = css.match(new RegExp(`\\[data-disk-color="${color}"\\] \\{ --disk: (#\\w{6}); --disk-used: (#\\w{6}); --disk-fg: (#\\w{6}); \\}`));
    assert.ok(rule, color);
    for (const part of [rule[1], rule[2]]) {
      const ratio = contrast(hex(rule[3]), hex(part));
      assert.ok(ratio >= 4.5, `${color} ${part}: ${ratio.toFixed(2)}`);
    }
  }
});

// --- bayModel ----------------------------------------------------------------------------

const row = (id: number, status: string, over: Record<string, unknown> = {}) =>
  ({ status, disk: { id, display_name: `Disk ${id}`, trusted: status !== "new" && status !== "rejected", connected: status !== "unplugged", serial_number: `S${id}`, color: null, ...over } }) as never;
const ids = (rows: { disk: { id: number } }[]) => rows.map((item) => item.disk.id);

test("bay: the height of a disk follows its capacity, within limits", () => {
  assert.equal(diskHeight(931), 230);
  assert.ok(diskHeight(1863) > diskHeight(931) && diskHeight(3726) > diskHeight(1863));
  assert.equal(diskHeight(29), diskHeight(null));
  assert.equal(diskHeight(18_000), diskHeight(100_000));
});

test("bay: plugged-in disks in the bay, the usable one first; the others on the shelf", () => {
  const { bay, shelf } = placeDisks([row(1, "new"), row(2, "unplugged"), row(3, "approved"), row(4, "running"), row(5, "rejected", { connected: true })]);
  assert.deepEqual(ids(bay), [4, 3, 1, 5]);
  assert.deepEqual(ids(shelf), [2]);
  assert.deepEqual(placeDisks([]), { bay: [], shelf: [] });
  // A hidden disk is in neither.
  const hidden = placeDisks([row(6, "hidden", { connected: false })]);
  assert.equal(hidden.bay.length + hidden.shelf.length, 0);
});

test("bay: the place is written once when it is the same for all", () => {
  assert.equal(sharedPlace(["Safe", "Safe"]), "Safe");
  assert.equal(sharedPlace(["Safe", "Office"]), null);
  assert.equal(sharedPlace(["Safe", null]), null);
  assert.equal(sharedPlace([]), null);
});

test("bay: one column per disk, also for a disk PBO no longer lists", () => {
  const copy = { disk_id: 9, disk_name: "Old", color: "red", newest: null, versions: 1 };
  const columns = matrixColumns([row(2, "unplugged"), row(1, "approved"), row(3, "new")], [{ ignored: false, external_copies: [copy] }, { ignored: false, external_copies: [copy] }]);
  assert.deepEqual(columns.map((column) => [column.id, column.plugged]), [[1, true], [2, false], [9, false]]);
});

test("bay: only a copy that can be used counts as a copy off the server", () => {
  const copy = (versions: number | null, damaged?: number) => ({ disk_id: 1, disk_name: "A", color: null, newest: null, versions, damaged });
  assert.ok(isUsable(copy(2, 1)) && isUsable(copy(1)) && !isUsable(copy(2, 2)));
  const result = offsite([
    { ignored: false, external_copies: [copy(2)] },
    { ignored: false, external_copies: [copy(1, 1)] },
    { ignored: false },
    { ignored: true },
  ]);
  assert.deepEqual([result.covered, result.total, result.without.length], [1, 3, 2]);
});

test("bay: days of the calendar, and the width of the panel", () => {
  assert.equal(daysSince(new Date(2026, 2, 25, 23, 50), new Date(2026, 2, 26, 0, 10)), 1);
  assert.equal(daysSince(new Date(2026, 2, 28), new Date(2026, 2, 30)), 2); // the clocks change on the 29th
  assert.deepEqual([panelWidth("9999"), panelWidth("12"), panelWidth(null), panelWidth("x"), panelWidth("401")], [PANEL.max, PANEL.min, PANEL.initial, PANEL.initial, 401]);
});

// --- Rendered ------------------------------------------------------------------------------

// eslint-disable-next-line @typescript-eslint/no-explicit-any
let ui: Record<string, any>;
before(async () => {
  const OUT = join(import.meta.dirname, ".build", "styles.mjs");
  await build({
    stdin: {
      contents: [
        'export { BayDashboard } from "./src/styles/bay/BayDashboard";',
        'export { BayResources } from "./src/styles/bay/BayResources";',
        'export { BayShell } from "./src/styles/bay/BayShell";',
        'export { BAY_TEXT, counted } from "./src/styles/bay/text";',
        'export { dictionary } from "./src/i18nDirect";',
        'export { AuthProvider } from "./src/AuthContext";',
        'export { RunMonitorProvider } from "./src/runs/RunMonitor";',
        'export { ToastProvider } from "./src/ui/toast";',
        'export { ConfirmProvider } from "./src/ui/confirm";',
        'export { DiskDirectoryProvider } from "./src/views/disks/DiskTag";',
        'export { MemoryRouter } from "react-router-dom";',
      ].join("\n"),
      resolveDir: WEB,
      loader: "tsx",
    },
    bundle: true,
    format: "esm",
    platform: "node",
    packages: "external",
    jsx: "automatic",
    outfile: OUT,
    logLevel: "silent",
  });
  ui = await import(pathToFileURL(OUT).href);
});

function flat(value: unknown, path = ""): [string, string][] {
  return typeof value === "string" ? [[path, value]] : Object.entries(value as object).flatMap(([key, item]) => flat(item, `${path}.${key}`));
}

test("bay: English and French say the same things, with the same parameters", () => {
  const [en, fr] = [new Map(flat(ui.BAY_TEXT.en)), new Map(flat(ui.BAY_TEXT.fr))];
  assert.deepEqual([...en.keys()], [...fr.keys()]);
  const names = (text: string) => [...new Set(text.match(/\{\w+\}/g) ?? [])].sort();
  for (const [key, text] of en) assert.deepEqual(names(text), names(fr.get(key)!), key);
  // The name of the connection is only used when there is a PBS.
  for (const [key, text] of [...en, ...fr]) if (key !== ".names.pbs") assert.ok(!/\bPBS\b|datastore|\bsync/i.test(text), key);
  const { offsite: forms } = ui.BAY_TEXT.fr;
  assert.equal(ui.counted(forms, 0, { total: 3 }), "Aucune machine n’a de copie hors du serveur");
  assert.equal(ui.counted(forms, 1, { total: 3 }), "1 machine sur 3 a une copie hors du serveur");
  assert.equal(ui.counted(forms, 2, { total: 3 }), "2 machines sur 3 ont une copie hors du serveur");
});

const NOW = new Date("2026-11-16T12:00:00Z");
const disk = (id: number, name: string, over: Record<string, unknown> = {}) => ({
  id,
  display_name: name,
  model_name: "WD Elements",
  serial_number: `SER${id}`,
  aliases: [],
  capacity_gb: 1863,
  connected: true,
  trusted: true,
  status: "approved",
  color: "blue",
  filesystem_total_gb: 1800,
  filesystem_used_gb: 450,
  filesystem_free_gb: 1350,
  smart_status: "ok",
  ...over,
});
const machine = (id: number, name: string, copies: unknown[] = []) => ({ id, name, vm_type: "vm", external_id: String(100 + id), node_name: "pve", runtime_status: "running", size_gb: 32, last_backup_at: null, ignored: false, external_copies: copies });
const inApp = (disks: unknown[], child: unknown, path = "/") =>
  renderToStaticMarkup(
    createElement(ui.MemoryRouter, { initialEntries: [path] }, createElement(ui.AuthProvider, null, createElement(ui.ToastProvider, { t: ui.dictionary("fr") }, createElement(ui.ConfirmProvider, { t: ui.dictionary("fr") }, createElement(ui.RunMonitorProvider, { t: ui.dictionary("fr"), language: "fr", disks }, createElement(ui.DiskDirectoryProvider, { disks }, child as never)))))) as never,
  );
const dashboard = (disks: unknown[], vms: unknown[], over: Record<string, unknown> = {}) =>
  inApp(
    disks,
    createElement(ui.BayDashboard, {
      overview: { total_vms: vms.length, protected_vms: 0, ignored_vms: 0, coverage_percent: 0, connected_disks: 0, latest_backup_status: null, recent_backup_runs: [] },
      disks,
      runs: [],
      vms,
      events: [],
      scheduledRuns: [],
      agentStatus: { status: "connected" },
      agentConfigured: true,
      pveConnected: true,
      pbsConnected: true,
      language: "fr",
      t: ui.dictionary("fr"),
      now: NOW,
      ...over,
    }),
  );

test("bay dashboard: disks in place, the title counts real copies, the panel shows the first disk", () => {
  const copy = { disk_id: 1, disk_name: "Coffre bleu", color: "blue", newest: "2026-11-15T10:00:00Z", versions: 2 };
  const markup = dashboard([disk(1, "Coffre bleu"), disk(2, "Ambre", { connected: false, status: "unplugged", color: "amber", location_note: "Bureau" })], [machine(1, "web", [copy]), machine(2, "nas")]);
  assert.ok(markup.includes("1 machine sur 2 a une copie hors du serveur"));
  assert.match(markup, /aria-label="Disques branchés"[\s\S]*Coffre bleu[\s\S]*aria-label="Disques rangés ailleurs"[\s\S]*Ambre/);
  assert.ok(markup.includes('data-disk-color="amber"') && markup.includes("--used:25%"));
  assert.ok(markup.includes("nas n’a aucune copie") && markup.includes('data-disk-details="1"'));
});

test("bay dashboard: no disk, no machine", () => {
  const markup = dashboard([], []);
  assert.ok(markup.includes("Aucun disque branché") && markup.includes("Aucune machine à sauvegarder"));
  assert.ok(!markup.includes("data-disk-details"));
});

test("bay resources: a column per disk; age, versions, damaged copies; no copy is said", () => {
  const disks = [disk(1, "Coffre bleu")];
  const vms = [
    machine(1, "web", [{ disk_id: 1, disk_name: "Coffre bleu", color: "blue", newest: "2026-11-14T10:00:00Z", versions: 3 }]),
    machine(2, "nas", [{ disk_id: 1, disk_name: "Coffre bleu", color: "blue", newest: "2026-11-14T10:00:00Z", versions: 1, damaged: 1 }]),
    machine(3, "git"),
  ];
  const markup = inApp(disks, createElement(ui.BayResources, { vms, jobs: [], language: "fr", t: ui.dictionary("fr"), onIgnore: () => undefined, onJobSelection: () => undefined, now: NOW }), "/assets");
  assert.equal((markup.match(/class="bay-matrix-disk"/g) ?? []).length, 1);
  assert.ok(markup.includes("2 jours") && markup.includes("3 versions"));
  assert.ok(markup.includes("1 abîmée") && markup.includes("data-unusable"));
  assert.ok(markup.includes(">aucune<") && markup.includes("Restaurer cette version"));
});

test("bay shell: the menu keeps its entries and their order; each area has its place", () => {
  const markup = inApp(
    [],
    createElement(ui.BayShell, {
      t: ui.dictionary("fr"),
      language: "fr",
      onLanguageChange: () => undefined,
      themePreference: "system",
      onThemeCycle: () => undefined,
      onThemeChange: () => undefined,
      newDisks: 0,
      disks: [],
      status: { proxmoxConnected: true, agentConnected: false, events: [], runs: [] },
      children: "page",
    }),
  );
  const menu = markup.slice(markup.indexOf("bay-nav-list"), markup.indexOf("</nav>"));
  assert.deepEqual([...menu.matchAll(/class="bay-nav-item[^"]*"[^>]*href="([^"]+)"|href="([^"]+)"[^>]*class="bay-nav-item/g)].map((match) => match[1] ?? match[2]), ["/", "/assets", "/disks", "/planning", "/activity", "/integrations", "/notifications", "/settings"]);
  for (const part of ["bay-toolbar", "bay-content", "bay-panel", "bay-status", 'role="separator"']) assert.ok(markup.includes(part), part);
  assert.ok(markup.includes("agent : pas de connexion"));
});
