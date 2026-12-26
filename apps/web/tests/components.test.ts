// Component rendering tests: esbuild compiles the TSX components (node cannot
// strip JSX), react-dom/server renders them to static HTML.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
import test, { before } from "node:test";

import { build } from "esbuild";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";

import { translations } from "../src/i18n.ts";

const WEB = join(import.meta.dirname, "..");
const OUT = join(import.meta.dirname, ".build", "components.mjs");
const FIXTURES = join(WEB, "..", "..", "docs", "design", "fixtures");

// eslint-disable-next-line @typescript-eslint/no-explicit-any
let ui: Record<string, any>;

before(async () => {
  await build({
    stdin: {
      contents: [
        'export { StepBar, LogLines, RunView } from "./src/runs/LiveRunModal";',
        'export { RunMonitorProvider } from "./src/runs/RunMonitor";',
        'export { StatusIcon } from "./src/ui/StatusIcon";',
        'export { StatusDot } from "./src/ui/StatusDot";',
        'export { Logo } from "./src/ui/Logo";',
        'export { ChannelForm } from "./src/views/notifications/ChannelForm";',
        'export { SettingsView } from "./src/views/settings/SettingsView";',
        'export { AuthProvider } from "./src/AuthContext";',
        'export { NotificationsView } from "./src/views/notifications/NotificationsView";',
        'export { PageTitle } from "./src/ui/PageTitle";',
        'export { wantsIdentityPanel } from "./src/views/disks/DiskSheetView";',
        'export { ConfirmModal } from "./src/components/ConfirmModal";',
        'export { DiskCard, DiskDetail, ApprovalFlow, StatusPill } from "./src/views/disks/DisksView";',
        'export { diskMenuKeys } from "./src/views/disks/diskMenu";',
        'export { CapacityCard, DiskHistoryList } from "./src/views/disks/DiskSheetParts";',
        'export { DashboardView } from "./src/views/dashboard/DashboardView";',
        'export { ToastProvider } from "./src/ui/toast";',
        'export { ConfirmProvider } from "./src/ui/confirm";',
        'export { MemoryRouter } from "react-router-dom";',
        'export { PlanningView, DetailCard, EventChip } from "./src/views/planning/PlanningView";',
        'export { ActivityRow, ActivityGroupRow } from "./src/views/activity/ActivityView";',
        'export { ResourcesView } from "./src/views/resources/ResourcesView";',
        'export { IntegrationCard } from "./src/views/integrations/IntegrationsView";',
        'export { ProxmoxJobsSection, DayPills } from "./src/views/resources/ProxmoxJobsSection";',
        'export { ChooseDatastoreDialog } from "./src/views/datastores/ChooseDatastoreDialog";',
        'export { PlanningDialog } from "./src/views/planning/PlanningDialog";',
        'export { UserMenu } from "./src/shell/UserMenu";',
        'export { ChannelWizard } from "./src/views/notifications/ChannelWizard";',
        'export { ServiceGrid, EventsPicker, WhenFields } from "./src/views/notifications/ChannelForm";',
        'export { ChannelLogo } from "./src/views/notifications/ChannelLogo";',
        'export { InboxButton } from "./src/shell/Inbox";',
        'export { PaletteButton } from "./src/shell/CommandPalette";',
        'export { CancelRunButton } from "./src/runs/CancelRun";',
        'export { DiskAvatar, AlertBadges, PbsConfigNotice, DamagedVersions } from "./src/views/disks/DiskBits";',
        'export { ContentsCard } from "./src/views/disks/DiskSheetView";',
        'export { UsageChart } from "./src/views/disks/UsageChart";',
        'export { DiskCopies } from "./src/views/resources/ResourcesView";',
        'export { DiskSheetView } from "./src/views/disks/DiskSheetView";',
        'export { DiskTag, DiskDirectoryProvider } from "./src/views/disks/DiskTag";',
        'export { ActionMenuArea, ActionMenuButton, useContextMenu } from "./src/ui/ActionMenu";',
        'export { PlanningList } from "./src/views/planning/PlanningList";',
        'export { planningMenu } from "./src/views/planning/planningMenu";',
        'export { deleteScheduledBackupEvent, getOverview } from "./src/api";',
        'export { Routes, Route } from "react-router-dom";',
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

const html = (element: unknown) => renderToStaticMarkup(element as never);

test("StepBar (5i): one segment per step — filled, animated, hatched, red — name and duration on hover", () => {
  const markup = html(
    createElement(ui.StepBar, {
      run: { status: "running", progress_percent: 40 },
      states: ["done", "done", "done", "done", "active", "skipped", "upcoming"],
      timings: [3, 12, 5, 610, 42, null, null],
      t: translations.fr,
      lang: "fr",
    }),
  );
  for (const label of ["Détection", "Passthrough", "Montage", "Synchronisation", "Nettoyage", "Vérification", "Éjection sûre"]) {
    assert.ok(markup.includes(label), label);
  }
  assert.equal((markup.match(/<li /g) ?? []).length, 7);
  assert.equal((markup.match(/data-state="done"/g) ?? []).length, 4);
  assert.ok(markup.includes("Nettoyage · 42 s") && markup.includes("Synchronisation · 10 min"));
  assert.ok(markup.includes("pbo-indeterminate"), "the active step (no own %) is animated");
  assert.ok(markup.includes("pbo-hatch"), "the skipped step is hatched");
  assert.ok(markup.includes('aria-label="Étapes"'));
  const failed = html(createElement(ui.StepBar, { states: ["done", "failed", "not_run", "not_run", "not_run", "not_run", "not_run"], t: translations.en }));
  assert.ok(failed.includes("bg-danger") && failed.includes("Passthrough · failed"));
  const copying = html(createElement(ui.StepBar, { run: { status: "running", progress_percent: 40 }, states: ["done", "done", "done", "active", "upcoming", "upcoming", "upcoming"], t: translations.en }));
  assert.ok(copying.includes("width:40%"), "the copy step fills with its own percentage");
});

test("StatusIcon (5i): ring that fills, disc + check, disc + cross, dotted, empty", () => {
  const ring = html(createElement(ui.StatusIcon, { kind: "running", progress: 50 }));
  assert.ok(ring.includes('data-status-icon="running"') && /stroke-dasharray="19\.63 39\.27"/.test(ring), ring);
  assert.ok(html(createElement(ui.StatusIcon, { kind: "running" })).includes("animate-spin"), "unknown progress: the glyph turns");
  assert.ok(!html(createElement(ui.StatusIcon, { kind: "running" })).includes("origin-center"), "never rotate the arc alone (it would leave the box)");
  const ok = html(createElement(ui.StatusIcon, { kind: "success", label: "Réussie" }));
  assert.ok(ok.includes('role="img"') && ok.includes('aria-label="Réussie"') && ok.includes("text-success") && ok.includes("<path"));
  assert.ok(html(createElement(ui.StatusIcon, { kind: "failed" })).includes("text-danger"));
  assert.ok(html(createElement(ui.StatusIcon, { kind: "skipped" })).includes("stroke-dasharray"));
  assert.ok(html(createElement(ui.StatusIcon, { kind: "pending" })).includes('aria-hidden="true"'));
});

test("design (5i): « ● text » states, logo without a tile, title tooltip without an 'i'", () => {
  const dot = html(createElement(ui.StatusDot, { tone: "ok" }, "Approuvé"));
  assert.ok(dot.includes("bg-success") && dot.includes("Approuvé") && !dot.includes("rounded-full py-"));
  const logo = html(createElement(ui.Logo));
  assert.ok(logo.includes("data-logo") && logo.includes(">PBO<") && !logo.includes("bg-accent"));
  const title = html(createElement(ui.PageTitle, { tip: "Aide de la page" }, "Disques"));
  assert.ok(title.includes("<h1") && title.includes('role="tooltip"') && title.includes("Aide de la page") && !title.includes(">i<"));
  assert.ok(title.includes('tabindex="0"'), "the tooltip opens on keyboard focus too");
});

test("disk sheet (5i, E): the identity panel opens from page state, a legacy #identity is consumed", () => {
  assert.equal(ui.wantsIdentityPanel({ editIdentity: true }, ""), true);
  assert.equal(ui.wantsIdentityPanel(null, "#identity"), true);
  assert.equal(ui.wantsIdentityPanel(null, ""), false, "F5 after the state was cleared: closed");
  assert.equal(ui.wantsIdentityPanel({ editIdentity: false }, ""), false);
});

test("LogLines: real journal, translated PBO lines, PBS lines tagged, no progress lines", () => {
  const { entries } = JSON.parse(readFileSync(join(FIXTURES, "backup-reuse.journal.json"), "utf8"));
  const markup = html(createElement(ui.LogLines, { entries, templates: translations.fr.runLog, empty: "—" }));
  assert.ok(markup.includes("Datastore existant réutilisé, sans formatage."));
  assert.ok(markup.includes('data-source="pbs"'));
  assert.ok(markup.includes("[ct/101]: re-sync snapshot"));
  assert.ok(!markup.includes("percentage done"));
  assert.equal((markup.match(/TASK OK/g) ?? []).length, 1);
});

test("ConfirmModal (shadcn AlertDialog) renders nothing while closed", () => {
  const markup = html(
    createElement(ui.ConfirmModal, {
      open: false,
      title: "Éjecter ?",
      description: "",
      confirmLabel: "Éjecter",
      cancelLabel: "Annuler",
      onConfirm: () => undefined,
      onCancel: () => undefined,
    }),
  );
  assert.equal(markup, "");
});

// --- Phase 5b: redesigned Disks page and Dashboard -------------------------------------

/** Router + toasts + dialogs, as inside AppShellV2. */
function inApp(child: unknown) {
  return createElement(
    ui.MemoryRouter,
    null,
    createElement(ui.ToastProvider, { closeLabel: "x", viewLabel: "Voir" }, createElement(ui.ConfirmProvider, { defaultCancelLabel: "Annuler" }, child)),
  );
}

const baseDisk = {
  id: 1,
  serial_number: "WXD2DA1L1E7C",
  reported_serial_number: "WD-WXD2DA1L1E7C",
  display_name: "WD 4 To",
  model_name: "WDC WD40NMZW",
  capacity_gb: 4000,
  connected: true,
  trusted: true,
  dedicated_backup_disk: true,
  prepared_as_pbs_datastore: true,
  filesystem_total_gb: 3660,
  filesystem_used_gb: 727,
  handoff_status: null,
  pbs_datastore_name: "pbo-wxd2da1l1e7c",
  status: "known",
  reject_reason: null,
  operator_decision: null,
  partitions: [],
  usb_location: { port_id: "2-3" },
  last_seen_at: null,
};

test("DiskCard: name, status pill, capacity", () => {
  const markup = html(
    inApp(createElement(ui.DiskCard, { row: { disk: baseDisk, status: "approved" }, selected: true, onSelect: () => undefined, language: "fr", t: translations.fr })),
  );
  assert.ok(markup.includes("WD 4 To"));
  // Phase 5h: the same actions on a right click and on the visible ⋯ button.
  assert.ok(markup.includes("data-context-menu") && markup.includes("data-menu-button") && markup.includes('aria-label="Actions — WD 4 To"'));
  assert.ok(markup.includes('data-status="approved"') && markup.includes("Approuvé"));
  // Phase 5f: used and total in one unit.
  // Phase 5h.1: the shared formatter (units.usageParts).
  assert.ok(markup.includes("0,71 / 3,57 Tio utilisés · 20\u202f%"));
  assert.ok(markup.includes('aria-pressed="true"'));
});

function detail(disk: Record<string, unknown>, status: string, extra: Record<string, unknown> = {}) {
  return html(
    inApp(
      createElement(ui.DiskDetail, {
        row: { disk, status, ...extra },
        runs: [],
        language: "fr",
        t: translations.fr,
        onBackup: () => undefined,
        onEject: () => undefined,
        starting: false,
        ejecting: false,
        onRescan: () => undefined,
        rescanning: false,
        onChanged: () => undefined,
      }),
    ),
  );
}

test("B25 / 5h.1: an ejected disk: Reactivate first, 'unplug then replug' as a hint, detection discreet", () => {
  const markup = detail({ ...baseDisk, connected: false, status: "ejected", handoff_status: "ejected" }, "ejected");
  assert.ok(markup.includes("Réactiver"));
  assert.ok(markup.includes("data-replug-hint") && markup.includes("Ou débranchez puis rebranchez le disque."));
  assert.doesNotMatch(markup, /<button[^>]*>[^<]*Débranchez/);
  assert.ok(!markup.includes("Lancer une sauvegarde"));
  assert.match(markup, /<button[^>]*data-rescan[^>]*>/);
  assert.ok(markup.indexOf("Réactiver") < markup.indexOf("Relancer la détection"));
});

test("approved disk: backup button disabled until readiness answers; technical ids folded", () => {
  const markup = detail(baseDisk, "approved");
  assert.ok(markup.includes("Lancer une sauvegarde"));
  assert.match(markup, /<button[^>]*disabled=""[^>]*>.*?Lancer une sauvegarde/s);
  assert.ok(markup.includes("<details") && markup.includes("Identifiants techniques") && markup.includes("2-3"));
});

test("running disk: follow the backup with its percentage, eject only after it", () => {
  const markup = detail(baseDisk, "running", { run: { id: 9, disk_id: 1, status: "running", progress_percent: 42 } });
  // Phase 5h.1: the modal's weighted percentage (runModel.runPercent), not the copy's 42 %.
  assert.match(markup, /Suivre la sauvegarde · \d+ %/);
  assert.match(markup, /<button[^>]*disabled=""[^>]*title="Disponible à la fin[^"]*"[^>]*>.*?Éjecter \(après la sauvegarde\)/s);
});

test("new disk: approval flow with the data warning and a disabled approve button", () => {
  const disk = {
    ...baseDisk,
    display_name: "SanDisk",
    trusted: false,
    status: "new",
    filesystem_used_gb: 412,
    partitions: [{ name: "sdb1", filesystem_type: "exfat", size_gb: 931, label: "Photos-2024" }],
  };
  const markup = detail(disk, "new");
  assert.ok(markup.includes("Ce disque contient des données"));
  assert.ok(markup.includes("sdb1 · exfat"));
  assert.ok(markup.includes("Photos-2024"));
  assert.ok(markup.includes("Tapez") && markup.includes("SanDisk"));
  assert.match(markup, /<button[^>]*disabled=""[^>]*>Formater et approuver<\/button>/);
  assert.ok(markup.includes("Ignorer ce disque") && markup.includes("Toujours rejeter"));
});

test("DashboardView: protected block, next rotation, to do, rotation disks, last runs", () => {
  const markup = html(
    inApp(
      createElement(ui.DashboardView, {
        overview: { total_vms: 11, protected_vms: 11, ignored_vms: 2, infrastructure_ignored: 2, coverage_percent: 100, connected_disks: 1, latest_backup_status: "success", recent_backup_runs: [] },
        disks: [baseDisk, { ...baseDisk, id: 3, display_name: "SanDisk", trusted: false, status: "new" }],
        runs: [
          { id: 5, disk_id: 1, disk_name: "WD 4 To", status: "success", started_at: "2026-11-16T09:00:00Z", finished_at: "2026-11-16T10:00:00Z", current_step: "success", progress_percent: 100 },
        ],
        events: [{ id: 1, title: "Rotation hebdo", enabled: true, disk_serial: "WXD2DA1L1E7C", disk_label_or_model: null, next_occurrence_at: "2026-11-22T08:00:00Z", next_disk_serial: "WXD2DA1L1E7C" }],
        scheduledRuns: [],
        agentStatus: { status: "connected" },
        agentConfigured: true,
        pveConnected: true,
        pbsConnected: true,
        language: "fr",
        t: translations.fr,
        now: new Date("2026-11-16T12:00:00Z"),
      }),
    ),
  );
  // B42: everything is protected, but a new disk waits in "To do": attention, never green.
  assert.ok(markup.includes('data-protection="protected"') && markup.includes('data-state="attention"') && markup.includes("Attention requise"));
  assert.ok(!markup.includes("Tout est protégé") && markup.includes("1 point demande votre attention"));
  assert.ok(markup.includes("2 ressources ignorées") && markup.includes("dont 2 d&#x27;infrastructure"));
  assert.ok(markup.includes("Prochaine rotation") && markup.includes("Rotation hebdo") && markup.includes("Branché, prêt"));
  assert.ok(markup.includes('data-todo="new_disk"') && markup.includes("Nouveau disque : SanDisk"));
  assert.ok(markup.includes("Disques de rotation") && markup.includes("Dernières exécutions"));
  assert.ok(markup.includes("Tout est connecté"));
});

test("DashboardView: at risk", () => {
  const markup = html(
    inApp(
      createElement(ui.DashboardView, {
        overview: { total_vms: 10, protected_vms: 7, ignored_vms: 0, coverage_percent: 70, connected_disks: 0, latest_backup_status: null, recent_backup_runs: [] },
        disks: [],
        runs: [],
        events: [],
        scheduledRuns: [],
        agentStatus: { status: "disconnected" },
        agentConfigured: true,
        pveConnected: true,
        pbsConnected: false,
        language: "en",
        t: translations.en,
      }),
    ),
  );
  assert.ok(markup.includes('data-protection="at_risk"') && markup.includes("At risk"));
  assert.ok(markup.includes("3 of your 10 VMs"));
  assert.ok(markup.includes('data-todo="agent_offline"'));
  assert.ok(markup.includes("No rotation planned") && markup.includes("Check the integrations"));
});

test("B59: the dashboard says a cancelled last run is cancelled, not failed", () => {
  const dashboard = (current_step: string) =>
    html(
      inApp(
        createElement(ui.DashboardView, {
          overview: { total_vms: 1, protected_vms: 1, ignored_vms: 0, coverage_percent: 100, connected_disks: 1, latest_backup_status: null, recent_backup_runs: [] },
          disks: [baseDisk],
          runs: [{ id: 5, disk_id: 1, disk_name: "WD 4 To", status: "failed", started_at: "2026-11-16T09:00:00Z", finished_at: "2026-11-16T10:00:00Z", current_step, progress_percent: 40 }],
          events: [],
          scheduledRuns: [],
          agentStatus: { status: "connected" },
          agentConfigured: true,
          pveConnected: true,
          pbsConnected: true,
          language: "fr",
          t: translations.fr,
          now: new Date("2026-11-16T12:00:00Z"),
        }),
      ),
    );
  const cancelled = dashboard("cancelled");
  assert.ok(cancelled.includes("Dernière exécution annulée") && !cancelled.includes("Dernière exécution en échec"));
  assert.ok(!cancelled.includes('data-todo="recent_failure"'));
  const failed = dashboard("sync");
  assert.ok(failed.includes("Dernière exécution en échec") && failed.includes('data-todo="recent_failure"'));
});

test("B58/B60: api errors carry a code; a 409 keeps the run to follow", async (context) => {
  const answers = [
    new Response(JSON.stringify({ detail: { code: "planning_run_active", message: "running", run_id: 12 } }), { status: 409 }),
    new TypeError("NetworkError when attempting to fetch resource."),
  ];
  context.mock.timers.enable({ apis: ["setTimeout"] }); // no real probe left behind
  context.mock.method(globalThis, "fetch", async () => {
    const answer = answers.shift();
    if (answer instanceof Response) return answer;
    throw answer;
  });
  await assert.rejects(ui.deleteScheduledBackupEvent(1), (error: { code?: string; details?: { run_id?: number } }) => error.code === "planning_run_active" && error.details?.run_id === 12);
  await assert.rejects(ui.getOverview(), (error: { code?: string; message: string }) => error.code === "network" && !error.message.includes("NetworkError"));
});

// --- Phase 6: planning calendar, activity list, user menu ------------------------------

const agendaItem = {
  id: "plan-1",
  kind: "external",
  title: "Rotation hebdo",
  starts_at: "2026-11-15T08:00:00Z",
  ends_at: "2026-11-15T09:00:00Z",
  scheduled_for: "2026-11-15T08:00:00Z",
  window_ends_at: null,
  status: "running",
  event_id: 1,
  planning_run_id: 3,
  backup_run_id: 7,
  disk_serial: "WD-A",
  disk_label: "WD 4 To",
  progress_percent: 42,
  message: null,
  read_only: false,
};

test("PlanningView: toolbar, views, calendars and the export button (FR)", () => {
  const markup = html(
    inApp(
      createElement(ui.PlanningView, {
        events: [],
        disks: [],
        vms: [],
        defaultDatastore: "main",
        language: "fr",
        t: translations.fr,
        refreshKey: "",
        onChanged: () => undefined,
        fetchAgenda: () => new Promise(() => undefined),
        now: new Date("2026-11-16T12:00:00Z"),
      }),
    ),
  );
  for (const label of ["Nouvelle planification", "Aujourd&#x27;hui", "Jour", "Semaine", "Mois", "Année", "Exporter"]) {
    assert.ok(markup.includes(label), label);
  }
  for (const label of ["Backup externe", "Sync mensuelle", "Sauvegardes manuelles", "Jobs Proxmox (lecture seule)"]) {
    assert.ok(markup.includes(label), label);
  }
  assert.ok(markup.includes('data-period="week"'));
  assert.ok(markup.includes("Chargement du calendrier"));
});

// --- Phase 8.1: actions of a planning, "My plannings" ------------------------------------

const planning = {
  id: 1, title: "Rotation A", enabled: true, disk_serial: "WD-A", disk_label_or_model: null, rotation_disk_serials: ["WD-A", "TOSH-B"],
  next_occurrence_at: "2026-12-24T08:00:00Z", next_disk_serial: null, upcoming_disks: [], skip_occurrence_at: "2026-12-24T08:00:00Z", last_backup_run_id: 7, active_run: null,
};
const planningDisks = [
  { id: 1, serial_number: "WD-A", display_name: "WD 4 To", connected: true },
  { id: 2, serial_number: "TOSH-B", display_name: "Toshiba", connected: false },
];

function planningActions(overrides = {}, disks: unknown[] = planningDisks, calls: unknown[] = []) {
  const record = (name: string) => (...args: unknown[]) => calls.push([name, ...args.map((arg) => (typeof arg === "object" ? "event" : arg))]);
  const commands = Object.fromEntries(["runNow", "edit", "duplicate", "skip", "openRun", "toggle", "remove"].map((name) => [name, record(name)]));
  return ui.planningMenu({ ...planning, ...overrides }, { disks, tz: "Europe/Paris", lang: "fr", t: translations.fr, commands });
}
type Action = { key: string; label: string; hint?: string; disabled?: boolean; onSelect: () => void; confirm?: { title: string; description?: string } };
const refused = (actions: Action[]) => Object.fromEntries(actions.filter((action) => action.disabled).map((action) => [action.key, action.hint]));

test("planning menu: seven actions, each calls its command", () => {
  const calls: unknown[] = [];
  const actions: Action[] = planningActions({}, planningDisks, calls);
  assert.deepEqual(actions.map((action) => action.label), [
    "Lancer maintenant", "Modifier…", "Dupliquer…", "Sauter la prochaine occurrence", "Voir la dernière exécution", "Désactiver", "Supprimer",
  ]);
  assert.deepEqual(refused(actions), {});
  const skip = actions[3];
  assert.equal(skip.hint, "jeu. 24 déc. · 09:00");
  assert.ok(skip.confirm?.description?.includes("jeu. 24 déc. · 09:00"));
  assert.ok(actions[6].confirm);
  for (const action of actions) action.onSelect();
  assert.deepEqual(calls, [
    ["runNow", "event"], ["edit", "event"], ["duplicate", "event"], ["skip", "event", "2026-12-24T08:00:00Z"], ["openRun", 7], ["toggle", "event"], ["remove", "event"],
  ]);
});

test("planning menu: what is impossible is disabled, with the reason", () => {
  assert.deepEqual(refused(planningActions({ enabled: false, skip_occurrence_at: null })), {
    run_now: "La planification est inactive", skip: "La planification est inactive",
  });
  assert.deepEqual(refused(planningActions({ active_run: { status: "running" } })), { run_now: "Sa sauvegarde est en cours", delete: "Sa sauvegarde est en cours" });
  assert.deepEqual(refused(planningActions({ active_run: { status: "waiting_for_disk" } }, [])), { run_now: "Branchez d’abord WD-A ou TOSH-B" });
  assert.deepEqual(refused(planningActions({ skip_occurrence_at: null, last_backup_run_id: null })), {
    skip: "Aucune occurrence à venir", last_run: "Aucune exécution pour l’instant",
  });
  assert.equal(planningActions({ enabled: false })[5].label, "Activer");
});

test("My plannings: name, date, disks, state and a visible menu button; useful when empty", () => {
  const render = (events: unknown[], lang: "fr" | "en") =>
    html(
      inApp(
        createElement(ui.PlanningList, {
          events, tz: "Europe/Paris", lang, t: translations[lang], menuFor: () => planningActions(), onEdit: () => undefined, onCreate: () => undefined,
        }),
      ),
    );
  const markup = render([planning, { ...planning, id: 2, title: "Ancienne", enabled: false }], "fr");
  for (const part of ["Mes planifications", "Rotation A", "jeu. 24 déc. · 09:00", "WD-A", "TOSH-B", "Active", "Inactive"]) assert.ok(markup.includes(part), part);
  assert.equal(markup.match(/data-menu-button/g)?.length, 2);
  assert.ok(markup.indexOf("Rotation A") < markup.indexOf("Ancienne"));
  // The disk after the date is the one expected then, not the first of the rotation.
  const next = render([{ ...planning, title: "Rotation", next_disk_serial: "TOSH-B" }], "fr");
  assert.ok(next.indexOf("TOSH-B") < next.indexOf("puis") && next.indexOf("puis") < next.indexOf("WD-A"));
  assert.ok(render([], "fr").includes("Créer une première planification"));
  assert.ok(render([], "en").includes("Create a first planning"));
});

test("DetailCard: state, schedule, disk and actions (running → follow live)", () => {
  const markup = html(
    createElement(ui.DetailCard, { item: agendaItem, tz: "Europe/Paris", lang: "fr", t: translations.fr, onAction: () => undefined }),
  );
  assert.ok(markup.includes("En cours · 42 %"));
  assert.ok(markup.includes("dimanche 15 novembre · 09:00 – 10:00")); // planning zone, not UTC
  assert.ok(markup.includes("WD 4 To"));
  assert.ok(markup.includes("Suivre en direct") && markup.includes("Modifier"));
});

test("EventChip: colour by state, running is striped", () => {
  const running = html(createElement(ui.EventChip, { item: agendaItem, tz: "Europe/Paris", t: translations.fr, selected: false, onSelect: () => undefined, compact: true }));
  assert.ok(running.includes('data-tone="running"') && running.includes("pbo-stripes"));
  const failed = html(
    createElement(ui.EventChip, { item: { ...agendaItem, status: "failed" }, tz: "Europe/Paris", t: translations.fr, selected: false, onSelect: () => undefined, compact: true }),
  );
  assert.ok(failed.includes('data-tone="failed"') && failed.includes("✕"));
  const confirm = html(
    createElement(ui.EventChip, { item: { ...agendaItem, status: "to_confirm" }, tz: "Europe/Paris", t: translations.en, selected: false, onSelect: () => undefined, compact: true }),
  );
  assert.ok(confirm.includes('data-tone="confirm"'));
});

test("DetailCard: a run waiting for confirmation offers Confirm / Cancel", () => {
  const markup = html(
    createElement(ui.DetailCard, {
      item: { ...agendaItem, status: "to_confirm", backup_run_id: null },
      tz: "Europe/Paris",
      lang: "en",
      t: translations.en,
      onAction: () => undefined,
    }),
  );
  assert.ok(markup.includes("To confirm") && markup.includes(">Confirm<") && markup.includes(">Cancel<"));
});

test("ActivityRow: icon state, type, disk, summary, duration; a run opens the modal", () => {
  const markup = html(
    inApp(
      createElement(ui.ActivityRow, {
        item: {
          id: "run-1", type: "backup", status: "failed", at: "2026-11-16T09:00:00Z", finished_at: null, duration_seconds: 125,
          disk_id: 1, disk_label: "WD 4 To", run_id: 1, planned: true, auto_eject: false, step: "disk_not_plugged",
          progress_percent: null, transferred_bytes: null, no_new_data: false, message: "x",
        },
        summary: "Échec de la sauvegarde : Disque débranché",
        language: "fr",
        t: translations.fr,
        now: new Date("2026-11-16T12:00:00Z"),
      }),
    ),
  );
  assert.ok(markup.includes('data-state="failed"') && markup.includes("Sauvegarde") && markup.includes("WD 4 To"));
  assert.ok(markup.includes("planifiée") && markup.includes("2 min"));
  assert.ok(markup.includes("<button") && markup.includes("Ouvrir"));
});

test("UserMenu: avatar, name and role in one button (the menu opens on click)", () => {
  const markup = html(
    createElement(ui.UserMenu, {
      t: translations.fr,
      username: "admin",
      language: "fr",
      onLanguageChange: () => undefined,
      themePreference: "system",
      onThemeChange: () => undefined,
      onLogout: () => undefined,
    }),
  );
  assert.ok(markup.includes('aria-haspopup="menu"') && markup.includes('aria-expanded="false"'));
  assert.ok(markup.includes("admin") && markup.includes("Administrateur"));
  assert.ok(!markup.includes("<select")); // no more stacked selector on the same line
});

// --- Phase 6b: Resources, Integrations, grouped activity -------------------------------

test("ResourcesView: table, protection badges (infrastructure), filters, last external copy", () => {
  const markup = html(
    inApp(
      createElement(ui.ResourcesView, {
        vms: [
          { id: 1, name: "web", vm_type: "vm", external_id: "100", node_name: "pve", runtime_status: "running", size_gb: 32, last_backup_at: "2026-11-15T03:00:00Z", last_external_copy_at: "2026-11-15T10:00:00Z", ignored: false, ignore_reason: null },
          { id: 2, name: "pbs", vm_type: "vm", external_id: "110", node_name: "pve", runtime_status: "running", size_gb: 64, last_backup_at: null, ignored: true, ignore_reason: "infrastructure" },
        ],
        jobs: [{ job_id: "backup-1", enabled: true, storage: "pbs", selection_mode: "include_selected_vms", selected_vmids: [100], supported: true }],
        language: "fr",
        t: translations.fr,
        onIgnore: () => undefined,
        onJobSelection: () => undefined,
        now: new Date("2026-11-16T12:00:00Z"),
      }),
    ),
  );
  assert.ok(markup.includes("<h1") && markup.includes("Ressources"));
  assert.ok(markup.includes('data-protection="protected"') && markup.includes('data-protection="infrastructure"'));
  assert.ok(markup.includes("Infrastructure") && markup.includes("Sauvegarde Proxmox → pbs"));
  assert.ok(!markup.includes(">backup-1<")); // the raw job id only in the job details
  assert.ok(markup.includes("Dernière copie externe") && markup.includes("32 Gio"));
  assert.ok(markup.includes("Nom ou VMID"));
});

test("IntegrationCard: state, version, latency, fingerprint, Test / Sync / Reconfigure", () => {
  const markup = html(
    inApp(
      createElement(ui.IntegrationCard, {
        integration: "pve",
        health: {
          key: "pve", configured: true, ok: true, code: null, url: "https://pve:8006/api2/json", fingerprint: "AA:BB:CC", node: "pve",
          version: "9.0.3", latency_ms: 42, last_sync_at: null, last_sync_error: null, message: null,
        },
        checking: false,
        syncing: false,
        language: "fr",
        t: translations.fr,
        now: new Date("2026-11-16T12:00:00Z"),
        onTest: () => undefined,
        onSync: () => undefined,
      }),
    ),
  );
  assert.ok(markup.includes('data-state="ok"') && markup.includes("Connecté"));
  assert.ok(markup.includes("9.0.3") && markup.includes("42 ms") && markup.includes('value="AA:BB:CC"'));
  assert.ok(markup.includes("Tester") && markup.includes("Synchroniser") && markup.includes("Reconfigurer"));
});

test("ActivityGroupRow: identical failures in one line ×N (folded)", () => {
  const failure = (id: string) => ({
    id, type: "backup", status: "failed", at: "2026-11-15T09:00:00Z", finished_at: null, duration_seconds: 30, disk_id: 1, disk_label: "WD",
    run_id: 1, planned: false, auto_eject: false, step: "disk_not_plugged", progress_percent: null, transferred_bytes: null, no_new_data: false, message: null,
  });
  const members = ["a", "b", "c", "d"].map(failure);
  const markup = html(
    inApp(
      createElement(ui.ActivityGroupRow, {
        group: { item: members[0], count: 4, members },
        summary: () => "Échec de la sauvegarde : Disque débranché",
        language: "fr",
        t: translations.fr,
        now: new Date("2026-11-16T12:00:00Z"),
      }),
    ),
  );
  assert.ok(markup.includes('data-group="4"') && markup.includes("×4") && markup.includes('aria-expanded="false"'));
  assert.equal((markup.match(/data-activity=/g) ?? []).length, 1); // folded: one visible line
});

// --- Phase 6c: Proxmox jobs section, day pills, PBS configuration notes ----------------

test("ProxmoxJobsSection: readable names, the raw id only in the folded details", () => {
  const markup = html(
    inApp(
      createElement(ui.ProxmoxJobsSection, {
        jobs: [
          {
            job_id: "backup-7f3a2c", enabled: true, node: null, schedule: "sun 03:00", storage: "pbs-test", retention: "keep-daily=7",
            selection_mode: "include_selected_vms", selected_vmids: [100], comment: null, next_run: null, supported: true,
            unsupported_reason: null, included_assets: [], available_assets: [],
          },
        ],
        vms: [{ id: 1, name: "web", vm_type: "vm", external_id: "100" }],
        language: "fr",
        t: translations.fr,
        onChanged: () => undefined,
      }),
    ),
  );
  assert.ok(markup.includes("Jobs de sauvegarde Proxmox") && markup.includes("Sauvegarde Proxmox → pbs-test · dim. 03:00"));
  assert.ok(markup.includes("Gérer la sélection") && markup.includes("Modifier") && markup.includes("Supprimer") && markup.includes("Nouveau job"));
  // Visible text: the raw id only inside the folded details (data-job is an attribute).
  assert.ok(markup.includes("<details") && markup.indexOf("backup-7f3a2c · ") > markup.indexOf("<details"));
  assert.equal((markup.match(/>backup-7f3a2c</g) ?? []).length, 0);
  assert.ok(markup.includes("web"));
});

test("DayPills: L M M J V S D, pressed state", () => {
  const markup = html(createElement(ui.DayPills, { days: ["sun"], onToggle: () => undefined, lang: "fr" }));
  assert.equal((markup.match(/aria-pressed="true"/g) ?? []).length, 1);
  assert.ok(markup.includes('aria-label="dimanche"') && markup.includes(">D<"));
});

test("DiskCard: 'PBS configuration missing' note", () => {
  const markup = html(
    inApp(
      createElement(ui.DiskCard, {
        row: { disk: baseDisk, status: "approved" },
        selected: false,
        onSelect: () => undefined,
        language: "fr",
        t: translations.fr,
        configNote: "missing_recoverable",
      }),
    ),
  );
  assert.ok(markup.includes('data-config="missing_recoverable"') && markup.includes("Configuration PBS supprimée · sera recréée"));
});

test("Planning and datastore dialogs render nothing while closed", () => {
  const datastore = html(inApp(createElement(ui.ChooseDatastoreDialog, { open: false, missing: "main", onClose: () => undefined, onChanged: () => undefined, language: "fr", t: translations.fr })));
  assert.ok(!datastore.includes("Choisir un autre datastore"));
  const planning = html(inApp(createElement(ui.PlanningDialog, { state: null, onClose: () => undefined, onSaved: () => undefined, disks: [], vms: [], defaultDatastore: "main", tz: "UTC", language: "fr", t: translations.fr })));
  assert.ok(!planning.includes("Quand ?"));
});

// --- Phase 5f: disk sheet, guards ----------------------------------------------------------------

test("DiskAvatar: kind icon in its colour, or the photo", () => {
  const icon = html(createElement(ui.DiskAvatar, { disk: { ...baseDisk, kind: "hdd_desktop", color: "violet" }, t: translations.fr }));
  assert.ok(icon.includes('data-kind="hdd_desktop"') && icon.includes("bg-violet-500/15") && icon.includes("Disque dur de bureau 3,5"));
  const photo = html(createElement(ui.DiskAvatar, { disk: { ...baseDisk, photo_version: "disk-1-ab.webp" }, t: translations.fr }));
  assert.ok(photo.includes('src="/api/v1/disks/1/photo?v=disk-1-ab.webp"') && photo.includes('alt="Photo de WD 4 To"'));
});

test("DiskCard: one line for its alerts (B42) and usage bar colour", () => {
  const alerts = [
    { disk_id: 1, disk_name: "WD 4 To", code: "usage_critical", level: "danger", params: { percent: 93.4 } },
    { disk_id: 1, disk_name: "WD 4 To", code: "usb2_slow", level: "warning", params: { speed_mbps: 480 } },
  ];
  const disk = { ...baseDisk, filesystem_used_gb: 3420 };
  const markup = html(
    inApp(createElement(ui.DiskCard, { row: { disk, status: "approved" }, alerts, selected: false, onSelect: () => undefined, language: "fr", t: translations.fr })),
  );
  // B42: the most important alert in one line, the others counted; the detail is in the panel.
  assert.ok(markup.includes('data-alert-line="usage_critical"') && markup.includes("Plein à 93 % · +1 autre(s)"));
  assert.ok(!markup.includes("data-alerts="));
  assert.ok(markup.includes("bg-danger"));
});

test("ContentsCard: VM/CT on the disk, as of the cached date", () => {
  const contents = {
    disk_id: 1,
    cached_at: "2026-11-10T08:00:00Z",
    total_versions: 5,
    items: [
      { group: "vm/100", type: "vm", id: "100", name: "web", versions: 4, oldest: "2026-10-20T01:00:00Z", newest: "2026-11-09T01:00:00Z", size_bytes: 32 * 1024 ** 3 },
      { group: "ct/101", type: "ct", id: "101", name: null, versions: 1, oldest: "2026-11-09T01:00:00Z", newest: "2026-11-09T01:00:00Z", size_bytes: null },
    ],
  };
  const markup = html(inApp(createElement(ui.ContentsCard, { disk: baseDisk, t: translations.fr, language: "fr", initial: contents })));
  assert.ok(markup.includes("Contenu") && markup.includes('data-contents="2"'));
  assert.ok(markup.includes("web") && markup.includes("vm/100") && markup.includes("32 Gio"));
  assert.ok(markup.includes("Plus ancienne") && markup.includes("Relire"));
});

test("UsageChart: one series with 80/90 % lines and a table view", () => {
  const points = [
    { at: "2026-10-01T00:00:00Z", time: Date.parse("2026-10-01T00:00:00Z"), percent: 40, usedGb: 1464, totalGb: 3660 },
    { at: "2026-11-01T00:00:00Z", time: Date.parse("2026-11-01T00:00:00Z"), percent: 85, usedGb: 3111, totalGb: 3660 },
  ];
  const markup = html(createElement(ui.UsageChart, { points, name: "WD 4 To", language: "fr", t: translations.fr }));
  assert.ok(markup.includes('role="img"') && markup.includes('aria-label="Espace utilisé de WD 4 To dans le temps, en Gio"'));
  // Phase 5h.1: the 80/90 % marks only when inside the data's scale (1 464 → 3 111 Gio, top ≈ 3 276: 80 % = 2 928 is, 90 % = 3 294 is not).
  assert.ok(markup.includes('data-threshold="80"') && !markup.includes('data-threshold="90"'));
  assert.ok(markup.includes("Afficher en tableau") && markup.includes("3,04 / 3,57 Tio"));
  // Y axis in GiB, not 0–100 %.
  assert.ok(markup.includes("data-tick") && !/data-tick[^>]*>\d+ %/.test(markup));
  const low = [
    { at: "2026-10-01T00:00:00Z", time: Date.parse("2026-10-01T00:00:00Z"), percent: 0.03, usedGb: 0.15, totalGb: 491 },
    { at: "2026-10-03T00:00:00Z", time: Date.parse("2026-10-03T00:00:00Z"), percent: 0.04, usedGb: 0.18, totalGb: 491 },
  ];
  assert.ok(!html(createElement(ui.UsageChart, { points: low, name: "x", language: "fr", t: translations.fr })).includes("data-threshold"));
  const empty = html(createElement(ui.UsageChart, { points: [], name: "x", language: "en", t: translations.en }));
  assert.ok(empty.includes("No usage measured yet"));
});

test("DiskCopies: the disks holding a copy of a VM, newest first", () => {
  const copies = [
    { disk_id: 1, disk_name: "WD 4 To", color: "blue", newest: "2026-11-09T01:00:00Z", versions: 4, cached_at: null },
    { disk_id: 2, disk_name: "Toshiba", color: null, newest: "2026-10-01T01:00:00Z", versions: 2, cached_at: null },
  ];
  const markup = html(inApp(createElement(ui.DiskCopies, { copies, language: "fr", now: new Date("2026-11-16T12:00:00Z"), t: translations.fr })));
  assert.ok(markup.includes('href="/disks/1"') && markup.includes("WD 4 To") && markup.includes("bg-sky-500"));
  assert.ok(html(inApp(createElement(ui.DiskCopies, { copies: [], language: "fr", now: new Date(), t: translations.fr }))).includes("sur aucun disque"));
  // Phase 5f.1: a disk whose contents were never read still shows what its backups copied.
  const fromRuns = html(
    inApp(
      createElement(ui.DiskCopies, {
        copies: [{ disk_id: 3, disk_name: "PBOTESTA", color: null, newest: "2026-11-15T18:00:00Z", versions: null, cached_at: "2026-11-15T18:00:00Z", source: "runs" }],
        language: "fr",
        now: new Date("2026-11-16T12:00:00Z"),
        t: translations.fr,
      }),
    ),
  );
  assert.ok(fromRuns.includes("PBOTESTA") && fromRuns.includes('data-source="runs"') && fromRuns.includes("D’après ses sauvegardes réussies"));
});

test("PbsConfigNotice: what happened, data safe, what to do (manual command when PBO cannot)", () => {
  const recoverable = html(createElement(ui.PbsConfigNotice, { note: "missing_recoverable", datastore: "pbo-pbotesta", serial: "PBOTESTA", t: translations.fr }));
  assert.ok(recoverable.includes("Configuration PBS supprimée · sera recréée") && recoverable.includes("toujours sur le disque"));
  assert.ok(!recoverable.includes("proxmox-backup-manager datastore create"));
  const missing = html(createElement(ui.PbsConfigNotice, { note: "missing", datastore: "pbo-pbotesta", serial: "PBOTESTA", t: translations.fr }));
  assert.ok(missing.includes("action requise") && missing.includes("--reuse-datastore true --comment pbo:serial=PBOTESTA"));
});

test("DamagedVersions: which versions, whether the source still has them, a Repair button", () => {
  const disk = {
    ...baseDisk,
    damaged_snapshots: [
      { key: "ct/101/1", group: "ct/101", time: "2026-11-17T04:05:47Z", in_source: true },
      { key: "ct/102/2", group: "ct/102", time: "2026-11-17T04:01:29Z", in_source: false },
    ],
  };
  const markup = html(inApp(createElement(ui.DamagedVersions, { disk, t: translations.fr })));
  assert.ok(markup.includes('data-damaged="2"') && markup.includes("2 version(s) abîmée(s) sur ce disque"));
  assert.ok(markup.includes("encore dans la source") && markup.includes("n’existe plus qu’abîmée ici"));
  assert.ok(markup.includes("data-repair=") && markup.includes("Réparer"));
});

// --- Phase 5h: identity everywhere, context menus, chart, journal --------------------------------

test("DiskTag: avatar, the operator's name, model and serial as a secondary line", () => {
  const disk = { ...baseDisk, display_name: "Rotation A", model_name: "QEMU HARDDISK", serial_number: "QM00005", color: "green" };
  const markup = html(createElement(ui.DiskDirectoryProvider, { disks: [disk] }, createElement(ui.DiskTag, { id: 1, t: translations.fr, secondary: true })));
  assert.ok(markup.includes('data-disk-tag="1"') && markup.includes("Rotation A") && markup.includes("QEMU HARDDISK · QM00005"));
  assert.ok(markup.indexOf("Rotation A") < markup.indexOf("QEMU HARDDISK"));
  const unknown = html(createElement(ui.DiskTag, { id: 9, fallback: "Ancien disque", color: "blue", t: translations.fr }));
  assert.ok(unknown.includes("Ancien disque") && unknown.includes("bg-sky-500"));
});

test("ActionMenuArea / ActionMenuButton: same actions, focusable for Shift+F10, labelled button", () => {
  const actions = [{ key: "open", label: "Ouvrir", onSelect: () => undefined }];
  const markup = html(
    inApp(createElement(ui.ActionMenuArea, { actions, label: "Actions — x" }, createElement(ui.ActionMenuButton, { actions, label: "Actions — x" }))),
  );
  assert.ok(markup.includes('tabindex="0"') && markup.includes('aria-haspopup="menu"') && markup.includes("data-context-menu"));
  assert.ok(markup.includes('aria-label="Actions — x"') && markup.includes("data-menu-button"));
  assert.equal(html(createElement(ui.ActionMenuButton, { actions: [], label: "x" })), ""); // nothing to offer: no button
});

test("DiskSheetView (5h.1): compact header, 4 indicators, actions, 2/3 – 1/3 grid; capacity before the chart", () => {
  const disk = {
    ...baseDisk,
    usage_history: [
      { at: "2026-11-01T00:00:00Z", used_gb: 700, total_gb: 3660 },
      { at: "2026-11-05T00:00:00Z", used_gb: 800, total_gb: 3660 },
      { at: "2026-11-10T00:00:00Z", used_gb: 900, total_gb: 3660 },
    ],
  };
  const markup = html(
    createElement(
      ui.MemoryRouter,
      { initialEntries: ["/disks/1"] },
      createElement(ui.ToastProvider, { closeLabel: "x", viewLabel: "Voir" },
        createElement(ui.ConfirmProvider, { defaultCancelLabel: "Annuler" },
          createElement(ui.Routes, null, createElement(ui.Route, {
            path: "/disks/:id",
            element: createElement(ui.DiskSheetView, { disks: [disk], runs: [], alerts: [], language: "fr", t: translations.fr, onChanged: () => undefined }),
          })))),
    ),
  );
  assert.ok(markup.includes("data-identity") && markup.includes("data-edit-identity") && markup.includes("data-menu-button"));
  // The identity is no permanent form any more: the side panel is closed.
  assert.ok(!markup.includes("data-preview-name") && !markup.includes("data-identity-panel"));
  for (const key of ["used", "last", "health", "next"]) assert.ok(markup.includes(`data-indicator="${key}"`), key);
  assert.ok(markup.includes("Espace utilisé") && markup.includes("Dernière sauvegarde") && markup.includes("Prochaine rotation") && markup.includes("Non planifiée"));
  const actions = markup.slice(markup.indexOf("data-sheet-actions"));
  assert.ok(actions.indexOf("Sauvegarder") >= 0 && actions.indexOf("Vérifier") >= 0 && actions.indexOf("Éjecter") >= 0);
  assert.ok(markup.includes("lg:grid-cols-3") && markup.includes("lg:col-span-2"));
  // Left: Contents, Capacity, History; right: Health, Retention, Reminder.
  const order = ["data-capacity", "data-history", "Rétention", "Rappel"].map((needle) => markup.indexOf(needle));
  assert.ok(order.every((index, i) => index > 0 && (i === 0 || index > order[i - 1])), String(order));
  assert.ok(markup.indexOf("data-capacity") < markup.indexOf("data-usage-chart"));
  // B38: no SVG <text> (it scaled with the width); labels are HTML, in Gio.
  const chart = markup.slice(markup.indexOf("data-usage-chart"));
  assert.ok(!chart.includes("<text") && chart.includes("Gio"));
});

test("LogLines: follows the end while running; no resume button at the bottom", () => {
  const entries = [{ at: "2026-11-18T01:00:00Z", step: "sync_job", source: "pbo", level: "info", code: null, params: {}, text: "line", count: 1 }];
  const running = html(createElement(ui.LogLines, { entries, templates: {}, empty: "-", follow: true, resumeLabel: "Reprendre le suivi" }));
  assert.ok(running.includes("data-following") && !running.includes("data-resume"));
  const ended = html(createElement(ui.LogLines, { entries, templates: {}, empty: "-", follow: false, resumeLabel: "Reprendre le suivi" }));
  assert.ok(!ended.includes("data-following"));
});

// --- Phase 5h.1 ----------------------------------------------------------------------------------

test("eject everywhere: offered for any plugged disk, disabled during a run, absent once ejected", () => {
  const base = { ...baseDisk, connected: true };
  assert.deepEqual(ui.diskMenuKeys(base).find((item: { key: string }) => item.key === "eject"), { key: "eject", disabled: false });
  const busy = ui.diskMenuKeys(base, [{ id: 2, disk_id: base.id, status: "running", started_at: "2026-11-18T01:00:00Z" }]);
  assert.deepEqual(busy.find((item: { key: string }) => item.key === "eject"), { key: "eject", disabled: true });
  const ejected = ui.diskMenuKeys({ ...base, connected: false, handoff_status: "ejected", status: "ejected" });
  assert.ok(!ejected.some((item: { key: string }) => item.key === "eject") && ejected.some((item: { key: string }) => item.key === "reactivate"));
  for (const lang of ["fr", "en"] as const) {
    const t = translations[lang];
    assert.ok(t.menu.disk.ejectRunningHint && t.disksV2.action.replugHint && t.menu.job.runNowTitle && t.diskSheet.indicator.nextRotation);
  }
});

test("DiskHistoryList: rows open the run (buttons), 'Show more', 'See all in Activity' filtered on the disk", () => {
  const runs = Array.from({ length: 7 }, (_, index) => ({
    id: 100 + index,
    disk_id: baseDisk.id,
    status: "success",
    started_at: `2026-11-1${index}T01:00:00Z`,
    finished_at: `2026-11-1${index}T02:00:00Z`,
    verify_only: index === 2,
  }));
  const panel = html(inApp(createElement(ui.DiskHistoryList, { disk: baseDisk, runs, language: "fr", t: translations.fr, pageSize: 5 })));
  assert.equal((panel.match(/<button[^>]*data-history-run=/g) ?? []).length, 5);
  assert.ok(panel.includes("Afficher plus") && panel.includes(`href="/activity?disk=${baseDisk.id}"`) && panel.includes("Tout voir dans Activité"));
  assert.ok(!panel.includes('aria-pressed="true"'), "no type filter in the panel");
  const sheet = html(inApp(createElement(ui.DiskHistoryList, { disk: baseDisk, runs, language: "fr", t: translations.fr, pageSize: 10, filterable: true })));
  assert.equal((sheet.match(/data-history-run=/g) ?? []).length, 7);
  assert.ok(!sheet.includes("Afficher plus") && sheet.includes("Filtrer par type") && sheet.includes("Vérification"));
});

test("CapacityCard: real values, '< 1 %', no chart below 3 measures over 2 days", () => {
  const disk = { ...baseDisk, filesystem_used_gb: 0.18, filesystem_total_gb: 491, usage_history: [{ at: "2026-11-01T00:00:00Z", used_gb: 0.18, total_gb: 491 }] };
  const markup = html(inApp(createElement(ui.CapacityCard, { disk, runs: [], language: "fr", t: translations.fr })));
  assert.ok(markup.includes("Capacité") && markup.includes("184 Mio utilisés sur 491 Gio") && markup.includes("&lt; 1\u202f%"));
  assert.ok(markup.includes("Pas encore estimable") && !markup.includes("data-capacity-chart"));
});

// --- Phase 5j --------------------------------------------------------------------------------

const CATALOG = {
  events: [
    { key: "run_failed", group: "runs", level: "error" },
    { key: "disk_new", group: "disks", level: "info" },
  ],
  groups: ["runs", "disks", "agents", "integrations"],
  levels: ["info", "warning", "error"],
  kinds: {},
};

function channelDraft(kind: string, extra: Record<string, unknown> = {}) {
  return {
    id: null, name: "Phone", kind, enabled: true, values: {}, storedSecrets: [], clearSecrets: [], headers: [],
    events: ["run_failed"], minLevel: "info", quiet: false, quietStart: "22:00", quietEnd: "07:00", digest: false, digestTime: "08:00", ...extra,
  };
}

test("ChannelForm: dedicated fields per kind, Telegram help, secret 'set' never shows a value", () => {
  const telegram = html(createElement(ui.ChannelForm, { draft: channelDraft("telegram"), onChange: () => undefined, catalog: CATALOG, t: translations.fr }));
  assert.ok(telegram.includes('data-channel-form="telegram"') && telegram.includes("Jeton du bot") && telegram.includes("Identifiant du chat"));
  assert.ok(telegram.includes("@BotFather") && telegram.includes("getUpdates"), "how to get the token and chat id");
  assert.ok(telegram.includes("Envoyer un test") && telegram.includes("Sauvegarde en échec") && telegram.includes("Heures calmes") && telegram.includes("Résumé quotidien"));
  const stored = html(createElement(ui.ChannelForm, { draft: channelDraft("ntfy", { id: 2, values: { topic: "pbo" }, storedSecrets: ["token"] }), onChange: () => undefined, catalog: CATALOG, t: translations.en, kindLocked: true }));
  assert.ok(stored.includes('data-secret="set"') && stored.includes("Set — leave empty to keep it") && stored.includes("Remove the stored value"));
  assert.match(stored, /<select[^>]*disabled=""/, "the kind of an existing channel is locked");
  const webhook = html(createElement(ui.ChannelForm, { draft: channelDraft("webhook", { headers: [{ name: "Authorization", value: "", stored: true }] }), onChange: () => undefined, catalog: CATALOG, t: translations.en }));
  assert.ok(webhook.includes("data-headers") && webhook.includes('value="Authorization"') && webhook.includes("docs/NOTIFICATIONS.md"));
  const wizard = html(createElement(ui.ChannelForm, { draft: channelDraft("discord"), onChange: () => undefined, catalog: CATALOG, t: translations.en, compact: true }));
  assert.ok(!wizard.includes("data-events"), "the wizard keeps the short form");
});

test("Settings and Notifications pages render their loading state (data comes from the API)", () => {
  const settings = html(inApp(createElement(ui.AuthProvider, null, createElement(ui.SettingsView, { language: "fr", t: translations.fr }))));
  assert.ok(settings.includes("Réglages") && settings.includes("Chargement des réglages"));
  const notifications = html(inApp(createElement(ui.NotificationsView, { language: "en", t: translations.en })));
  assert.ok(notifications.includes("Notifications") && notifications.includes("Add a channel") && notifications.includes("Sending journal"));
});


// --- B55 / B56 / B57 -------------------------------------------------------------------------

test("channel assistant: service grid with monochrome logos, presets, levels", () => {
  const grid = html(createElement(ui.ServiceGrid, { value: "ntfy", onChoose: () => undefined, t: translations.fr }));
  for (const kind of ["ntfy", "gotify", "discord", "telegram", "email", "webhook", "apprise"]) assert.ok(grid.includes(`data-service="${kind}"`), kind);
  assert.match(grid, /data-logo="discord"[^>]*>|<svg[^>]*data-logo="discord"/);
  assert.ok(grid.includes("fill-current"), "Simple Icons follow the theme (currentColor)");
  assert.ok(grid.includes('aria-checked="true"') && grid.includes("Un bot vous écrit"));
  const events = html(createElement(ui.EventsPicker, { draft: channelDraft("ntfy", { events: ["run_failed"] }), onChange: () => undefined, catalog: CATALOG, t: translations.fr }));
  assert.ok(events.includes('data-preset="essential"') && events.includes("Essentiel") && events.includes("Personnalisé") && events.includes("<details"));
  assert.ok(events.includes("1/1"), "chosen / total per group");
  const when = html(createElement(ui.WhenFields, { draft: channelDraft("ntfy"), onChange: () => undefined, t: translations.en }));
  assert.ok(when.includes("Errors only.") && when.includes("Quiet hours") && when.includes("Daily summary"));
  // Radix renders the open dialog in a portal (client only): the server render must just not throw.
  html(inApp(createElement(ui.ChannelWizard, { open: true, catalog: CATALOG, channel: null, initialStep: "service", onClose: () => undefined, onSaved: () => undefined, t: translations.fr })));
});

test("inbox button and palette button render; cancel button only for a run that can stop", () => {
  const inbox = html(inApp(createElement(ui.InboxButton, { t: translations.fr, language: "fr" })));
  assert.ok(inbox.includes("Boîte de réception") && !inbox.includes("data-inbox-badge"), "no badge at 0");
  const palette = html(inApp(createElement(ui.PaletteButton, { t: translations.en })));
  assert.ok(palette.includes("data-palette-open") && palette.includes("Search or run a command") && /⌘K|Ctrl K/.test(palette));
  const run = { id: 4, disk_id: 1, status: "running", cancellable: true, cancel_requested: false };
  const button = html(inApp(createElement(ui.CancelRunButton, { run, t: translations.fr })));
  assert.ok(button.includes('data-run-cancel="4"') && button.includes("Annuler la sauvegarde"));
  const verify = html(inApp(createElement(ui.CancelRunButton, { run: { ...run, verify_only: true }, t: translations.en })));
  assert.ok(verify.includes("Cancel the verification"));
  const stopping = html(inApp(createElement(ui.CancelRunButton, { run: { ...run, cancel_requested: true }, t: translations.fr })));
  assert.ok(stopping.includes("Arrêt en cours") && !stopping.includes("data-run-cancel"));
  assert.ok(!html(inApp(createElement(ui.CancelRunButton, { run: { ...run, cancellable: false }, t: translations.fr }))).includes("data-run-cancel"));
});

test("settings page: centred at a readable width, also while loading (B57)", () => {
  const settings = html(inApp(createElement(ui.AuthProvider, null, createElement(ui.SettingsView, { language: "fr", t: translations.fr }))));
  assert.ok(settings.includes("data-settings-layout") && settings.includes("mx-auto") && settings.includes("max-w-[1120px]"));
});

test("long press (8.1): its end is not turned into a click that would close the menu", async () => {
  let props: any;
  const Probe = () => {
    props = ui.useContextMenu([{ key: "edit", label: "Edit", onSelect: () => undefined }], "menu").props;
    return null;
  };
  html(createElement(Probe));
  const element = { closest: () => null };
  const release = () => {
    let prevented = false;
    props.onTouchEnd({ cancelable: true, preventDefault: () => (prevented = true) });
    return prevented;
  };
  const touch = () => props.onTouchStart({ target: element, currentTarget: element, touches: [{ clientX: 5, clientY: 5 }] });
  const g = globalThis as any;
  const before = g.window;
  g.window = { setTimeout, clearTimeout };
  try {
    touch();
    assert.equal(release(), false, "a tap stays a click");
    touch();
    await new Promise((resolve) => setTimeout(resolve, 620));
    assert.equal(release(), true, "after a long press the browser must not click");
    touch();
    assert.equal(release(), false, "the next tap works again");
  } finally {
    g.window = before;
  }
});
