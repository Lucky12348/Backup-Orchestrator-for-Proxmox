// Interface styles "matrix" and "phrase": colours, pure models, sentences, rendered screens.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { consequence, freshLimit, freshness, PAST_DAYS, timeline } from "../src/styles/matrix/model.ts";
import { phrase, type PhraseData } from "../src/styles/phrase/phraseModel.ts";
import { shownKinds } from "../src/views/planning/calendarModel.ts";
import { DISK_COLORS } from "../src/views/disks/diskProfile.ts";
import { contrast, diskColors, styleTokens } from "./contrast.ts";

const WEB = join(import.meta.dirname, "..");
const read = (...path: string[]) => readFileSync(join(WEB, ...path), "utf8");
const css = { matrix: read("src", "styles", "matrix", "matrix.css"), phrase: read("src", "styles", "phrase", "phrase.css") };

// --- Colours -------------------------------------------------------------------------

const OWN: Record<keyof typeof css, [string, string][]> = {
  matrix: ["nav-on", "fresh", "middle", "old"].map((name) => [`${name}-fg`, name]),
  phrase: [...["run", "ok", "warn", "fail", "idle"].map((name): [string, string] => [`${name}-fg`, name]), ["run-soft", "run"]],
};

for (const style of ["matrix", "phrase"] as const) {
  for (const theme of ["dark", "light"] as const) {
    test(`${style}, ${theme}: every text pair is AA, every mark can be seen`, () => {
      const t = styleTokens(css[style], style, theme);
      const pairs: [string, string][] = [["accent-fg", "accent"], ["console-fg", "console"], ...OWN[style]];
      for (const surface of ["bg", "surface", "subtle", "hover"]) for (const text of ["fg", "muted", "accent-text", "success-text", "warning-text", "danger-text"]) pairs.push([text, surface]);
      for (const surface of ["bg", "surface", "subtle"]) pairs.push(["faint", surface]);
      for (const [text, surface] of pairs) {
        assert.ok(t[text] && t[surface], `${text} / ${surface}`);
        const ratio = contrast(t[text], t[surface]);
        assert.ok(ratio >= 4.5, `${text} on ${surface}: ${ratio.toFixed(2)}`);
      }
      for (const surface of ["bg", "surface"]) for (const line of ["focus", "border-strong"]) assert.ok(contrast(t[line], t[surface]) >= 3, `${line} on ${surface}`);
      const disks = diskColors(css[style], style, theme);
      for (const color of [...DISK_COLORS, "none"]) {
        assert.ok(disks[color], color);
        for (const surface of ["bg", "surface"]) assert.ok(contrast(disks[color], t[surface]) >= 3, `disk ${color} on ${surface}: ${contrast(disks[color], t[surface]).toFixed(2)}`);
      }
    });
  }
  test(`${style}: reduced motion is respected`, () => {
    // Every animation goes through ui.css, which stops them all under .pbo-ui.
    assert.match(read("src", "ui", "ui.css"), /prefers-reduced-motion/);
    assert.ok(!/(animation|transition)[^;]*!important/.test(css[style]));
  });
}

// --- Calendar: colours of "bay", filter of the direct mode ------------------------------

test("calendar: the monthly filter goes away in direct mode only when nothing is monthly", () => {
  assert.deepEqual(shownKinds(false, [], []), ["external", "monthly", "manual", "proxmox"]);
  assert.deepEqual(shownKinds(true, [{ recurrence_type: "weekly" }], [{ kind: "external" }]), ["external", "manual", "proxmox"]);
  assert.ok(shownKinds(true, [{ recurrence_type: "monthly" }], []).includes("monthly"));
  assert.ok(shownKinds(true, [], [{ kind: "monthly" }]).includes("monthly"));
});

test("calendar of bay: the edge of an event is its disk, a failure stays red, the filters have no disk colour", () => {
  const bay = read("src", "styles", "bay", "bay.css");
  assert.match(bay, /\[data-item\]\[data-tone\] \{[^}]*--kind: var\(--disk/);
  assert.match(bay, /\[data-tone="failed"\] \{[^}]*danger/);
  assert.match(bay, /\[data-kind-swatch\] \{ display: none; \}/);
  // classic has no rule for these hooks.
  const classic = read("src", "styles", "classic", "classic.css") + read("src", "ui", "ui.css");
  assert.ok(!/data-kind-swatch|data-disk-color/.test(classic));
});

// --- matrix: model ------------------------------------------------------------------------

const NOW = new Date("2026-11-16T12:00:00Z");
const ago = (days: number) => new Date(NOW.getTime() - days * 86_400_000).toISOString();
const copy = (days: number | null, over: Record<string, unknown> = {}) => ({ disk_id: 1, disk_name: "Coffre bleu", color: "blue", newest: days === null ? null : ago(days), versions: 1, ...over });
const vm = (name: string, copies: ReturnType<typeof copy>[] = [], ignored = false) => ({ name, ignored, external_copies: copies });

test("matrix: the colour of a copy is its age, from the reminder of the disks", () => {
  assert.deepEqual([1, 2, 7, 30, 90].map(freshLimit), [1, 1, 1, 7, 22]);
  const at = (days: number | null, over = {}) => freshness(copy(days, over), NOW, 30);
  assert.deepEqual([0, 7, 8, 29, 30, 200].map((days) => at(days)), ["fresh", "fresh", "middle", "middle", "old", "old"]);
  assert.equal(freshness(undefined, NOW, 30), "none");
  assert.equal(at(null, { versions: 0 }), "none");
  assert.equal(at(2, { damaged: 1 }), "unusable");
  assert.equal(at(2, { versions: 2, damaged: 1 }), "fresh");
  // One day: old wins over recent.
  assert.equal(freshness(copy(1), NOW, 1), "old");
});

test("matrix: what is left when the server fails counts usable copies of watched machines", () => {
  const result = consequence([vm("web", [copy(2), copy(40)]), vm("nas", [copy(9)]), vm("git", [copy(1, { damaged: 1 })]), vm("old", [], true)]);
  assert.equal(result.total, 3);
  assert.deepEqual(result.without, ["git"]);
  assert.deepEqual([result.from?.toISOString(), result.to?.toISOString()], [ago(9), ago(2)]);
});

test("matrix: marks never cover each other nor the present; the next rotation is dashed and dated", () => {
  const item = (id: string, days: number, status: string) => ({ id, starts_at: ago(days), status });
  const { marks, now } = timeline([item("a", 3, "success"), item("b", 3, "failed"), item("c", 0.01, "success"), item("old", PAST_DAYS + 1, "success"), item("next", -3, "planned"), item("later", -3.2, "planned")], NOW);
  assert.deepEqual(marks.map((mark) => mark.item.id).sort(), ["a", "b", "c", "later", "next"]);
  const kinds = Object.fromEntries(marks.map((mark) => [mark.item.id, mark.kind]));
  assert.deepEqual(kinds, { a: "past", b: "failed", c: "past", next: "next", later: "later" });
  const places = marks.map((mark) => mark.at).sort((a, b) => a - b);
  for (let index = 1; index < places.length; index += 1) assert.ok(places[index] - places[index - 1] >= 1.39, String(places));
  for (const mark of marks) assert.ok(["next", "later"].includes(mark.kind) ? mark.at > now : mark.at < now, mark.item.id);
  assert.ok(marks.find((mark) => mark.item.id === "next")?.label);
  const labels = marks.filter((mark) => mark.label).map((mark) => mark.at);
  assert.ok(labels.every((a, i) => labels.every((b, j) => i === j || Math.abs(a - b) >= 7)));
});

test("matrix: many backups stay on the line", () => {
  const { marks } = timeline(Array.from({ length: 200 }, (_, index) => ({ id: String(index), starts_at: ago(index / 10), status: "success" })), NOW);
  assert.ok(marks.every((mark) => mark.at >= 0 && mark.at <= 100));
});

// --- phrase: the sentence --------------------------------------------------------------------

const run = { kind: "backup" as const, disk: "Coffre bleu", diskless: false, machine: "nas", done: 3, total: 7, stopping: false, cancellable: true };
const good: PhraseData = {
  now: NOW,
  staleDays: 30,
  active: null,
  links: { pve: true, agent: true },
  machines: [vm("web", [copy(2)]), vm("nas", [copy(2)]), vm("git", [copy(2)])],
  trustedDisks: 1,
  newDisk: null,
  ready: { id: 1, name: "Coffre bleu" },
  alerts: [],
  todo: [],
  lastFailed: null,
  lastSuccess: { id: 9, disk: "Coffre bleu", at: ago(2), machines: 3, verified: false },
};
const say = (over: Partial<PhraseData> = {}, language: "fr" | "en" = "fr") => phrase({ ...good, ...over }, language);
const failure = { id: 8, disk: "Ambre", at: ago(1) };
const late = { disk_id: 2, disk_name: "Ambre", code: "rotation_stale", params: { days: 33 } };

test("phrase: all well, and \"read back\" only when it was", () => {
  const result = say();
  assert.deepEqual([result.tone, result.title], ["ok", "Tout est à l’abri."]);
  assert.ok(result.detail.startsWith("Trois machines ont été copiées sur Coffre bleu"));
  assert.ok(!/relue/.test(result.detail));
  assert.ok(/relues sans erreur/.test(say({ lastSuccess: { ...good.lastSuccess!, verified: true } }).detail));
  assert.deepEqual([say({}, "en").title, say({ lastSuccess: { ...good.lastSuccess!, machines: 1 } }, "en").detail], ["All is safe.", "One machine was copied to Coffre bleu on Saturday."]);
});

test("phrase: the order of the states", () => {
  // Everything at once; each step removes the first one.
  const all: Partial<PhraseData> = { active: run, links: { pve: false, agent: true }, lastFailed: failure, machines: [vm("web", [copy(2)]), vm("nas")], alerts: [late] };
  assert.equal(say(all).tone, "run");
  assert.equal(say({ ...all, active: null }).tone, "unknown");
  assert.equal(say({ ...all, active: null, links: good.links }).tone, "fail");
  assert.equal(say({ ...all, active: null, links: good.links, lastFailed: null }).tone, "warn");
  assert.equal(say({ alerts: [late] }).tone, "warn");
  assert.equal(say({ machines: [vm("web", [copy(2, { damaged: 1 })]), vm("nas", [copy(2)])] }).tone, "fail");
  assert.equal(say({ alerts: [{ ...late, code: "verify_failed" }] }).tone, "fail");
  assert.equal(say({ machines: [vm("web"), vm("nas")] }).tone, "idle");
  assert.equal(say({ machines: [] }).tone, "idle");
  assert.equal(say({ machines: [vm("web", [], true)] }).tone, "idle");
  assert.equal(say({ links: { pve: true, agent: undefined } }).tone, "idle");
  assert.equal(say({ todo: [{ label: "Un nouveau disque", href: "/disks" }] }).tone, "warn");
});

test("phrase: never \"safe\" when PBO cannot know, or when nothing is copied", () => {
  for (const links of [{ pve: false, agent: true }, { pve: true, agent: false }, { pve: false, agent: false }, { pve: true, pbs: false, agent: true }]) {
    const [fr, en] = [say({ links }), say({ links }, "en")];
    assert.equal(fr.tone, "unknown");
    assert.ok(!/abri/.test(fr.title) && !/safe/.test(en.title));
    assert.ok(fr.detail.includes("ne peut pas savoir") && en.detail.includes("cannot know"));
  }
  for (const over of [{ lastFailed: failure }, { machines: [vm("web")] }, { machines: [vm("web", [copy(40)])] }]) assert.ok(!/abri/.test(say(over).title), JSON.stringify(over));
});

test("phrase: one name, two names, then a number; a long name does not break it", () => {
  const others = ["a", "b", "c", "d", "e", "f"].map((name) => vm(name, [copy(2)]));
  const title = (names: string[], language: "fr" | "en" = "fr") => say({ machines: [...others, ...names.map((name) => vm(name))] }, language).title;
  assert.equal(title(["photos"]), "Tout est à l’abri, sauf photos.");
  assert.equal(title(["photos", "mail"]), "Tout est à l’abri, sauf photos et mail.");
  assert.equal(title(["x", "y", "z"]), "Tout est à l’abri, sauf trois machines.");
  assert.equal(title(["photos"], "en"), "All is safe, except photos.");
  assert.equal(title(["x", "y", "z"], "en"), "All is safe, except three machines.");
  const long = "base-de-donnees-comptabilite-et-archives-2019";
  assert.equal(title([long]), "Tout est à l’abri, sauf une machine.");
  assert.ok(say({ machines: [...others, vm(long)] }).detail.includes(long));
  // More than half without a copy is not "all safe, except".
  assert.equal(say({ machines: [vm("a", [copy(2)]), vm("x"), vm("y")] }).title, "Deux machines sur trois n’ont aucune copie.");
  // Neither is a mix of old copies and missing ones.
  assert.equal(say({ machines: [vm("a", [copy(40)]), vm("b", [copy(2)]), vm("x")] }).title, "x n’a aucune copie.");
});

test("phrase: old copies and late disks, singular and plural", () => {
  assert.equal(say({ machines: [vm("web", [copy(40)]), vm("nas", [copy(2)])] }).title, "La copie de web est ancienne.");
  assert.equal(say({ machines: [vm("web", [copy(40)]), vm("nas", [copy(40)])] }).title, "Toutes les copies sont anciennes.");
  assert.equal(say({ alerts: [late] }).title, "Tout est à l’abri, mais Ambre est en retard.");
  assert.ok(say({ alerts: [late] }).detail.startsWith("Ambre n’a rien reçu depuis 33 jours."));
  assert.equal(say({ alerts: [late, late] }).title, "Tout est à l’abri, mais deux disques sont en retard.");
  assert.equal(say({ alerts: [late, late] }, "en").title, "All is safe, but two disks are late.");
});

test("phrase: a task in progress says what to do with the disk, and promises no end time", () => {
  const result = say({ active: run });
  assert.equal(result.title, "Sauvegarde en cours, laissez Coffre bleu branché.");
  assert.equal(result.detail, "Trois machines sur sept sont copiées.");
  assert.deepEqual(result.actions.map((action) => action.key), ["log", "cancel"]);
  assert.deepEqual(say({ active: { ...run, cancellable: false } }).actions.map((action) => action.key), ["log"]);
  assert.equal(say({ active: { ...run, kind: "eject" } }).title, "Éjection en cours, ne débranchez pas encore.");
  assert.equal(say({ active: { ...run, kind: "restore", diskless: true, disk: "PBS" } }).title, "Restauration de nas en cours.");
  assert.equal(say({ active: { ...run, done: 1, total: 2 } }, "en").detail, "One of two machines is copied.");
  assert.equal(say({ active: { ...run, disk: "Un disque au nom vraiment très long" } }).title, "Sauvegarde en cours, laissez le disque branché.");
});

test("phrase: two actions at most; a backup only when a disk is ready", () => {
  const states: Partial<PhraseData>[] = [{}, { active: run }, { links: { pve: false } }, { lastFailed: failure }, { machines: [vm("web", [copy(2)]), vm("nas")] }, { alerts: [late] }, { machines: [vm("web")] }, { machines: [vm("web")], trustedDisks: 0 }, { machines: [vm("web")], trustedDisks: 0, newDisk: { id: 3, name: "WD" } }];
  for (const over of states)
    for (const ready of [good.ready, null])
      for (const language of ["fr", "en"] as const) {
        const { title, detail, actions } = say({ ...over, ready }, language);
        assert.ok(actions.length >= 1 && actions.length <= 2, title);
        assert.equal(new Set(actions.map((action) => action.label)).size, actions.length);
        if (!ready) assert.ok(!actions.some((action) => action.key === "backup"), title);
        assert.ok(!/undefined|null|NaN|\{|\}/.test(title + detail) && title.length <= 80 && /[.]$/.test(title), title);
      }
});

// --- Rendered --------------------------------------------------------------------------------

// eslint-disable-next-line @typescript-eslint/no-explicit-any
let ui: Record<string, any>;
before(async () => {
  const OUT = join(import.meta.dirname, ".build", "newStyles.mjs");
  await build({
    stdin: {
      contents: [
        'export { MatrixDashboard, sentence } from "./src/styles/matrix/MatrixDashboard";',
        'export { MatrixResources } from "./src/styles/matrix/MatrixResources";',
        'export { MatrixShell } from "./src/styles/matrix/MatrixShell";',
        'export { MATRIX_TEXT } from "./src/styles/matrix/text";',
        'export { PhraseDashboard } from "./src/styles/phrase/PhraseDashboard";',
        'export { PhraseShell } from "./src/styles/phrase/PhraseShell";',
        'export { PHRASE_TEXT } from "./src/styles/phrase/text";',
        'export { STYLES } from "./src/styles/registry";',
        'export { EventChip } from "./src/views/planning/PlanningView";',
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

test("both styles: English and French say the same things; PBS is only a connection", () => {
  for (const words of [ui.MATRIX_TEXT, ui.PHRASE_TEXT]) {
    const [en, fr] = [new Map(flat(words.en)), new Map(flat(words.fr))];
    assert.deepEqual([...en.keys()], [...fr.keys()]);
    const names = (text: string) => [...new Set(text.match(/\{\w+\}/g) ?? [])].sort();
    for (const [key, text] of en) assert.deepEqual(names(text), names(fr.get(key)!), key);
    for (const [key, text] of [...en, ...fr]) if (key !== ".names.pbs") assert.ok(!/\bPBS\b|datastore|\bsync/i.test(text), key);
  }
});

test("matrix: the sentence says what is left if the server fails", () => {
  const says = (machines: unknown[], language = "fr") => ui.sentence(machines, NOW, language, ui.MATRIX_TEXT[language]);
  assert.equal(says([vm("web", [copy(2)]), vm("bac")]), "Si le serveur tombe maintenant, vous repartez des copies du 14 novembre. bac n’a aucune copie.");
  assert.equal(says([vm("web", [copy(0)])]), "Si le serveur tombe maintenant, vous repartez des copies d’aujourd’hui.");
  assert.equal(says([vm("web", [copy(9)]), vm("nas", [copy(1)])]), "Si le serveur tombe maintenant, vous repartez de copies faites entre le 7 novembre et hier.");
  assert.equal(says([vm("web")]), "Si le serveur tombe maintenant, aucune machine n’a de copie sur un disque.");
  assert.equal(says([vm("web", [copy(2)]), vm("a"), vm("b"), vm("c")], "en"), "If the server fails now, you start again from the copies of 14 November. 3 machines have no copy.");
});

const disk = (id: number, name: string, over: Record<string, unknown> = {}) => ({ id, display_name: name, model_name: "WD Elements", serial_number: `SER${id}`, aliases: [], capacity_gb: 1863, connected: true, trusted: true, status: "approved", color: "blue", filesystem_total_gb: 1800, filesystem_used_gb: 450, filesystem_free_gb: 1350, smart_status: "ok", ...over });
const machine = (id: number, name: string, copies: unknown[] = []) => ({ id, name, vm_type: "vm", external_id: String(100 + id), node_name: "pve", runtime_status: "running", size_gb: 32, last_backup_at: null, ignored: false, external_copies: copies });
const inApp = (disks: unknown[], child: unknown, path = "/") =>
  renderToStaticMarkup(
    createElement(ui.MemoryRouter, { initialEntries: [path] }, createElement(ui.AuthProvider, null, createElement(ui.ToastProvider, { t: ui.dictionary("fr") }, createElement(ui.ConfirmProvider, { t: ui.dictionary("fr") }, createElement(ui.RunMonitorProvider, { t: ui.dictionary("fr"), language: "fr", disks }, createElement(ui.DiskDirectoryProvider, { disks }, child as never)))))) as never,
  );
const dashboard = (Component: unknown, disks: unknown[], vms: unknown[], over: Record<string, unknown> = {}) =>
  inApp(
    disks,
    createElement(Component as never, {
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
    } as never),
  );

test("matrix dashboard: one column per disk, one row per machine, cells by age, a legend", () => {
  const disks = [disk(1, "Coffre bleu"), disk(2, "Ambre", { connected: false, status: "unplugged", color: "amber" })];
  const vms = [machine(1, "web", [copy(2, { versions: 3 }), copy(33, { disk_id: 2, disk_name: "Ambre", color: "amber" })]), machine(2, "nas", [copy(2, { damaged: 1 })]), machine(3, "bac")];
  const markup = dashboard(ui.MatrixDashboard, disks, vms);
  assert.equal((markup.match(/data-column="/g) ?? []).length, 2);
  assert.deepEqual([...markup.matchAll(/class="mx-cell" data-fresh="(\w+)"/g)].map((match) => match[1]), ["fresh", "old", "unusable", "none", "none", "none"]);
  assert.ok(markup.includes('aria-label="web, Coffre bleu : il y a 2 j, 3 copies"') && markup.includes("1 abîmée"));
  assert.match(markup, /data-disk-color="amber" data-disk-swatch="sm"/);
  assert.ok(markup.includes("7 jours ou moins") && markup.includes("30 jours ou plus") && markup.includes('href="/settings#backups"'));
  assert.ok(markup.includes("nas et bac n’ont aucune copie."));
});

test("matrix dashboard: nothing yet; Proxmox away is said", () => {
  assert.ok(dashboard(ui.MatrixDashboard, [], []).includes("Aucune machine à sauvegarder"));
  assert.ok(dashboard(ui.MatrixDashboard, [], [machine(1, "web")], { pveConnected: false }).includes("voici ce que PBO a lu en dernier"));
});

test("matrix resources: the same table, with a choice of machines and filters", () => {
  const markup = inApp([disk(1, "Coffre bleu")], createElement(ui.MatrixResources, { vms: [machine(1, "web", [copy(2)])], jobs: [], language: "fr", t: ui.dictionary("fr"), onIgnore: () => undefined, onJobSelection: () => undefined, now: NOW } as never), "/assets");
  assert.ok(markup.includes('class="mx-matrix"') && markup.includes('type="checkbox"') && markup.includes("<select"));
});

test("phrase dashboard: the sentence, its colour, what comes next and what happened", () => {
  const markup = dashboard(ui.PhraseDashboard, [disk(1, "Coffre bleu")], [machine(1, "web", [copy(2)]), machine(2, "bac"), machine(3, "nas", [copy(2)])]);
  assert.match(markup, /class="ph-home" data-flat="warn"/);
  assert.match(markup, /<h1[^>]*>Tout est à l’abri, sauf bac\.<\/h1>/);
  assert.ok(markup.includes("La suite") && markup.includes("Ce qui s’est passé"));
  assert.match(dashboard(ui.PhraseDashboard, [], [machine(1, "web")], { pveConnected: false }), /data-flat="unknown"/);
});

for (const [name, component, content] of [["matrix", "MatrixShell", "mx-content"], ["phrase", "PhraseShell", "ph-content"]]) {
  test(`${name} shell: the menu keeps its entries and their order; search, inbox and account are there`, () => {
    const markup = inApp(
      [],
      createElement(ui[component], { t: ui.dictionary("fr"), language: "fr", onLanguageChange: () => undefined, themePreference: "system", onThemeCycle: () => undefined, onThemeChange: () => undefined, newDisks: 2, disks: [], status: { proxmoxConnected: true, agentConnected: false, events: [], runs: [] }, children: "page" } as never),
      "/disks",
    );
    const menu = markup.slice(markup.indexOf("<nav"), markup.indexOf("</nav>"));
    assert.deepEqual([...menu.matchAll(/<a[^>]*href="([^"]+)"/g)].map((match) => match[1]), ["/", "/assets", "/disks", "/planning", "/activity", "/integrations", "/notifications", "/settings"]);
    assert.ok(menu.includes('aria-current="page"') && menu.includes("2 nouveau"));
    for (const part of [content, 'data-links="down"', "Rechercher", "Boîte", 'aria-haspopup="menu"', "aria-expanded"]) assert.ok(markup.includes(part), part);
  });
}

test("previews of the settings: no image, in both languages", () => {
  for (const language of ["fr", "en"])
    for (const style of ["matrix", "phrase"]) {
      const markup = renderToStaticMarkup(createElement(ui.STYLES[style].Preview, { t: ui.dictionary(language) }));
      assert.ok(markup.length > 100 && !/<img|url\(/.test(markup), style);
    }
});
