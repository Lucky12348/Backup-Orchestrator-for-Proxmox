// The API of `npm run demo`: answers with fictitious data, does nothing for real.
// The scenario, the language and the settings are kept in cookies of the browser.
import type { IncomingMessage, ServerResponse } from "node:http";

import {
  GIB, MACHINES, RUN_NOW, SCENARIOS, activity, agenda, deliveries, diskAlerts, diskContents, externalDisks, inbox, isPbs, iso, journal, machines,
  planningEvents, planningRuns, restoreCopies, runs, say, vms, type Demo, type Scenario,
} from "./data.ts";

const VERSION = "1.0.0-beta.1";
const FINGERPRINT = Array.from({ length: 32 }, (_, index) => (index * 7 + 16).toString(16).padStart(2, "0")).join(":").toUpperCase();

const SETTINGS: Record<string, Record<string, unknown>> = {
  general: { TIMEZONE: Intl.DateTimeFormat().resolvedOptions().timeZone, UI_DATE_FORMAT: "auto", UI_TIME_FORMAT: "24h", UI_HOME_PAGE: "dashboard", PUBLIC_URL: "" },
  appearance: { UI_STYLE: "console", UI_THEME: "system", UI_ACCENT: "steel", UI_DENSITY: "comfortable", UI_SIDEBAR_COLLAPSED: false, UI_REDUCE_MOTION: "system" },
  backups: { DEFAULT_VERIFY_AFTER_BACKUP: true, DEFAULT_EJECT_AT_END: true, DEFAULT_RETENTION_KEEP_LAST: 4, DEFAULT_RETENTION_KEEP_WEEKLY: 0, DEFAULT_RETENTION_KEEP_MONTHLY: 0, ROTATION_STALE_DAYS: 30, MIN_DISK_SIZE_GIB: 32 },
  retention: { RUN_HISTORY_MODE: "keep_all", RUN_HISTORY_DAYS: 180, RUN_HISTORY_KEEP_PER_DISK: 50, RUN_LOG_DETAIL_DAYS: 0 },
  agents: { AUTO_UPDATE_AGENTS: true, HOST_AGENT_BASE_URL: "https://192.0.2.10:8090" },
  updates: { UPDATE_CHANNEL: "beta", AUTO_UPDATE_APP: false, AUTO_UPDATE_DAY: "any", AUTO_UPDATE_TIME: "04:00" },
  proxmox: { PVE_API_URL: "https://192.0.2.10:8006", PVE_NODE_NAME: "pve" },
  pbs: { PBS_API_URL: "https://192.0.2.20:8007", PBS_DATASTORE: "main" },
};

function cookies(request: IncomingMessage): Record<string, string> {
  return Object.fromEntries((request.headers.cookie ?? "").split(/;\s*/).filter(Boolean).map((pair) => {
    const [name, ...rest] = pair.split("=");
    return [name, decodeURIComponent(rest.join("="))];
  }));
}

function saved(jar: Record<string, string>): Record<string, unknown> {
  try {
    return JSON.parse(jar.demo_settings ?? "{}") as Record<string, unknown>;
  } catch {
    return {};
  }
}

function menu(): string {
  const links = Object.entries(SCENARIOS).map(([key, label]) => `<li><a href="/demo/${key}">${label}</a></li>`).join("");
  return `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>PBO demo</title><body style="font:15px/1.9 Arial,sans-serif;margin:32px"><h1 style="font-size:20px">PBO demo</h1><p>Fictitious data. Nothing is backed up, restored or changed.</p><ul>${links}</ul>`;
}

async function body(request: IncomingMessage): Promise<Record<string, unknown>> {
  let text = "";
  for await (const part of request) text += String(part);
  try {
    return JSON.parse(text || "{}") as Record<string, unknown>;
  } catch {
    return {};
  }
}

export async function demoApi(request: IncomingMessage, response: ServerResponse, next: () => void): Promise<void> {
  const url = new URL(request.url ?? "/", "http://localhost");
  const jar = cookies(request);
  const setCookie = (name: string, value: string) =>
    response.appendHeader("Set-Cookie", `${name}=${encodeURIComponent(value)}; Path=/; SameSite=Lax`);

  if (url.pathname === "/demo" || url.pathname === "/demo/") {
    response.setHeader("Content-Type", "text/html");
    response.end(menu());
    return;
  }
  const chosen = /^\/demo\/(\w+)$/.exec(url.pathname)?.[1];
  if (chosen && chosen in SCENARIOS) {
    setCookie("demo", chosen);
    response.writeHead(302, { Location: "/" }).end();
    return;
  }
  if (!url.pathname.startsWith("/api/v1/")) {
    next();
    return;
  }

  const path = url.pathname.slice("/api/v1".length);
  const method = request.method ?? "GET";
  const scenario = (jar.demo in SCENARIOS ? jar.demo : "idle") as Scenario;
  const demo: Demo = { scenario, lang: jar.demo_lang === "fr" || (!jar.demo_lang && /^fr/.test(request.headers["accept-language"] ?? "")) ? "fr" : "en", now: Date.now() };
  const pbs = isPbs(demo);
  const agentOk = scenario !== "noagent";
  const pveOk = scenario !== "nopve";
  const values = saved(jar);

  const send = (value: unknown, status = 200) => {
    response.statusCode = status;
    if (status === 204) return void response.end();
    response.setHeader("Content-Type", "application/json");
    response.end(JSON.stringify(value));
  };
  const settings = (groups: string[]) =>
    groups.flatMap((group) => Object.entries(SETTINGS[group] ?? {}).map(([key, value]) => ({ key, value: key in values ? values[key] : value })));

  if (path === "/events") {
    response.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache" });
    response.write(": ping\n\n");
    const timer = setInterval(() => response.write(": ping\n\n"), 15_000);
    request.on("close", () => clearInterval(timer));
    return;
  }

  if (method !== "GET") {
    const sent = await body(request);
    if (path === "/settings") {
      setCookie("demo_settings", JSON.stringify({ ...values, ...(sent.values as object) }));
      return send(Object.entries({ ...values, ...(sent.values as object) }).map(([key, value]) => ({ key, value })));
    }
    if (path === "/auth/me/preferences") {
      setCookie("demo_lang", String(sent.language));
      return send({ username: "admin", language: sent.language });
    }
    if (path === "/auth/token") {
      setCookie("demo", "idle");
      return send({ username: "admin", language: demo.lang });
    }
    if (path === "/auth/logout") {
      setCookie("demo", "login");
      return send(null, 204);
    }
    if (path === "/auth/session/extend") return send({ expires_at: iso(demo.now + 3_600_000), extended: true });
    if (path === "/system/auto-sync") return send({ enabled: true, proxmox_triggered: false, pbs_triggered: false });
    if (path === "/external-backups/run" && machines(demo).length) {
      setCookie("demo", pbs ? "pbsrun" : "run");
      return send(runs({ ...demo, scenario: pbs ? "pbsrun" : "run" })[0]);
    }
    if (/^\/disks\/\d+\/verify$/.test(path) && !pbs) {
      setCookie("demo", "verify");
      return send({ run_id: RUN_NOW, status: "running" });
    }
    if (path === "/restores" && !pbs) {
      setCookie("demo", "restore");
      return send({ run_id: RUN_NOW, status: "running" });
    }
    if (/\/cancel$/.test(path) && path.startsWith("/external-backups")) {
      setCookie("demo", pbs ? "pbs" : "idle");
      return send({ run_id: RUN_NOW, cancel_requested: true });
    }
    if (path === "/restores/preview") return send(restorePreview(demo, sent));
    if (path === "/settings/retention/preview") return send({ runs: 0, logs: 2, protected: 1 });
    if (/^\/disks\/\d+\/retention\/preview$/.test(path)) return send({ deleted: 7, groups: MACHINES.map((item) => ({ group: `${item.type}/${item.vmid}`, kept: 1, deleted: 1 })) });
    if (/^\/integrations\/(pve|pbs|agent)\/test$/.test(path)) return send(health(demo).find((item) => item.key === path.split("/")[2]));
    if (path.startsWith("/inbox")) return send({ unread: 0, urgent_unread: 0 });
    if (path === "/disks/rescan") return send({ status: "ok" });
    if (path === "/setup/mode") {
      setCookie("demo_mode", String(sent.mode));
      return send(progress(String(sent.mode)));
    }
    if (path === "/setup/progress") return send({ ...progress(jar.demo_mode ?? "direct"), current_step: sent.step });
    if (path === "/setup/admin") return send({ username: "admin", language: demo.lang }, 201);
    if (path === "/setup/pve/provision") return send({ node: "pve", pve_version: "9.1.2", api_url: "https://192.0.2.10:8006", fingerprint: FINGERPRINT, token_id: "pbo@pve!pbo", vm_count: 4, ct_count: 4 });
    if (path === "/agents/pairing") return send({ code: "DEMO-CODE", expires_at: iso(demo.now + 15 * 60_000), install_commands: ["curl -fsSk https://192.0.2.30/agent/install.sh | bash -s -- --code DEMO-CODE"], app_url: "https://192.0.2.30", app_fingerprint: FINGERPRINT });
    if (path === "/setup/complete") {
      setCookie("demo", "idle");
      return send({ ...progress("direct"), current_step: "done", completed: true });
    }
    return send({ detail: { code: "demo", message: say(demo, "This is a demo: nothing is changed.", "C’est une démo : rien n’est modifié.") } }, 409);
  }

  const all = scenario === "setup" ? [] : runs(demo);
  const one = /^\/external-backups\/runs\/(\d+)(\/log)?$/.exec(path);
  if (one) {
    const run = all.find((item) => item.id === Number(one[1]));
    if (!run) return send({ detail: "Run not found" }, 404);
    if (!one[2]) return send(run);
    const done = (run.machines ?? []).filter((item) => item.status === "done");
    return send({
      run_id: run.id, entries: journal(demo, run), source_datastore: run.source_datastore, target_datastore: run.target_datastore, timezone: SETTINGS.general.TIMEZONE,
      summary: run.status === "success" ? { text: "", transferred_bytes: done.reduce((sum, item) => sum + (item.size_bytes ?? 0), 0), rate_bytes_per_second: null, no_new_data: false, machines: done.length, machines_total: run.machines?.length, seconds: run.elapsed_seconds } : null,
    });
  }
  const disk = /^\/disks\/(\d+)\/(contents|direct)$/.exec(path);
  if (disk?.[2] === "contents") return send(diskContents(demo, Number(disk[1])));
  if (disk) return send({ present: true, device: "sdc", size_bytes: 2000 * GIB, refusals: [], content: { empty: false, items: [{ kind: "partition", part: 1, type: "ntfs", label: "Photos 2019", size_bytes: 1863 * GIB }], pbs_datastore: false, content_id: "demo" }, cryptsetup: true, resume: null });
  const ready = /^\/external-backups\/(readiness|preview)\/(\d+)$/.exec(path);
  if (ready) {
    const item = externalDisks(demo).find((entry) => entry.id === Number(ready[2]));
    if (!item) return send({ detail: "Disk not found" }, 404);
    if (ready[1] === "preview") return send({ target_path: item.mount_path, target_datastore: item.pbs_datastore_name, mode: "dedicated", preserves_existing_data: true, loop_image_size_gb: null, loop_image_size_warning: false });
    const reasons = !pveOk ? [{ code: "pve_unreachable", message: "" }] : !agentOk ? [{ code: "host_agent_unreachable", message: "" }] : !item.connected ? [{ code: "disk_not_connected", message: "" }] : item.trusted ? [] : [{ code: "disk_not_approved", message: "" }];
    const list = vms(demo).filter((vm) => !vm.ignored);
    return send({
      disk_id: item.id, ready: !reasons.length, pbs_mode: pbs ? "api" : null, reasons, warnings: [], smart_status: item.smart_status,
      estimate: { needed_bytes: 489 * GIB, free_bytes: (item.filesystem_free_gb ?? 0) * GIB, new_snapshots: list.length, new_groups: 1, known: true, contents_known: true, sufficient: true, machines: pbs ? undefined : list.map((vm) => ({ group: `${vm.vm_type}/${vm.external_id}`, name: vm.name, bytes: Math.round(vm.size_gb * 0.5 * GIB), maximum: !vm.last_backup_at, excluded: [] })) },
    });
  }

  const guests = vms(demo);
  const protectedCount = guests.filter((vm) => vm.last_backup_at).length;
  const connected = externalDisks(demo).filter((item) => item.connected).length;
  const system = { ok: true, package_version: VERSION, agent_version: VERSION, capabilities: ["direct-disk", "direct-disk-verify", "self-update", "disk-rescan", "disk-reactivate", "usb-devices"] };
  const answers: Record<string, () => unknown> = {
    "/setup/status": () => ({ needs_setup: scenario === "setup" && !url.searchParams.has("done"), proxmox_configured: scenario !== "setup", pbs_configured: pbs, setup_completed: scenario !== "setup", current_step: scenario === "setup" ? "admin" : "done", backup_mode: scenario === "setup" ? null : pbs ? "pbs" : "direct", mode_step: scenario === "setup", ui_style: "UI_STYLE" in values ? values.UI_STYLE : "console" }),
    "/setup/progress": () => progress(jar.demo_mode ?? "direct"),
    "/setup/agent": () => ({ registered: true, connected: true, hostname: "pve", base_url: "https://192.0.2.10:8090", last_seen_at: iso(demo.now) }),
    "/setup/checks": () => ["pve", "pve_rights", "agent", "agent_version", "host_tools", "clock"].map((key) => ({ key, status: "ok", code: null, params: { version: "9.1.2" }, commands: [] })),
    "/auth/me": () => ({ username: "admin", language: jar.demo_lang ?? null }),
    "/settings": () => settings(url.searchParams.getAll("group")),
    "/overview": () => ({ total_vms: guests.length, protected_vms: protectedCount, ignored_vms: 0, infrastructure_ignored: 1, coverage_percent: guests.length ? Math.round((protectedCount / guests.length) * 100) : 0, connected_disks: connected, latest_backup_status: all[0]?.status ?? null, recent_backup_runs: [] }),
    "/vms": () => guests,
    "/integrations/proxmox/inventory": () => guests,
    "/disks/preferred": () => externalDisks(demo),
    "/disks/alerts": () => diskAlerts(demo),
    "/backup-runs": () => [],
    "/external-backups/runs": () => all,
    "/integrations/proxmox/status": () => ({ connected: pveOk, node_name: "pve", verify_ssl: false, message: pveOk ? "Connected" : "Connection refused", last_sync_at: iso(demo.now - (pveOk ? 60_000 : 7_200_000)), sync_running: false, last_sync_error: pveOk ? null : "Connection refused" }),
    "/integrations/pbs/status": () => ({ connected: pbs, datastore: pbs ? "main" : "", verify_ssl: false, message: "", last_sync_at: iso(demo.now - 60_000), sync_running: false, last_sync_error: null }),
    "/integrations/pbs/inventory": () => (pbs ? guests.map((vm) => ({ vm_id: vm.id, name: vm.name, vm_type: vm.vm_type, last_backup_at: vm.last_backup_at, protected: Boolean(vm.last_backup_at) })) : []),
    "/integrations/health": () => health(demo),
    "/proxmox/backup-jobs": () => (pbs ? [job(demo)] : []),
    "/agent/status": () => ({ connected: agentOk, hostname: "pve", last_heartbeat_at: iso(demo.now - (agentOk ? 20_000 : 5_400_000)), last_report_at: iso(demo.now - (agentOk ? 60_000 : 5_400_000)), status: agentOk ? "connected" : "disconnected", stale_after_minutes: 10, last_seen_age_seconds: agentOk ? 20 : 5400 }),
    "/planning/disks": () => [],
    "/planning/overview": () => ({ trusted_disk_count: 3, plannable_vm_count: guests.length, planned_vm_count: protectedCount, planning_coverage_percent: 88 }),
    "/planning/events": () => planningEvents(demo),
    "/planning/runs": () => planningRuns(demo),
    "/planning/unplanned-assets": () => [],
    "/planning/agenda": () => ({ items: agenda(demo, Date.parse(url.searchParams.get("start") ?? ""), Date.parse(url.searchParams.get("end") ?? "")), timezone: SETTINGS.general.TIMEZONE, proxmox_unsupported: [], proxmox_error: null }),
    "/calendar": () => ({ enabled: true, url: "https://192.0.2.30/calendar.ics?token=demo" }),
    "/activity-events/feed": () => activity(demo),
    "/system/version": () => ({ pbs_mode: "api", backup_mode: pbs ? "pbs" : "direct", api: system, web: system, proxmox_agent: { ...system, ok: agentOk }, pbs_agent: { ok: false } }),
    "/system/about": () => ({ version: VERSION, backup_mode: pbs ? "pbs" : "direct", latest: { version: VERSION, url: "https://github.com/", published_at: null }, update_available: false, agent_build: { version: VERSION, build_id: "demo" }, agents: [{ role: "host", hostname: "pve", version: VERSION, build_id: "demo", up_to_date: true, last_seen_at: iso(demo.now) }], links: { repository: "https://github.com/", releases: "https://github.com/", docs: "https://github.com/" }, update_command: "update" }),
    "/system/updates": () => ({ installed: VERSION, available: null, update_available: false, major: false, ignored: false, can_request: true, command: "update", diagnostic_command: "journalctl -u pbo-update", operations: [], current: null, step: null, last: null, auto: { enabled: false, last: null } }),
    "/agents": () => [{ id: 1, role: "host", hostname: "pve", base_url: "https://192.0.2.10:8090", fingerprint: FINGERPRINT, created_at: iso(demo.now - 90 * 86_400_000), last_seen_at: iso(demo.now - (agentOk ? 20_000 : 5_400_000)), revoked_at: null, active: true }],
    "/agents/updates": () => ({ auto_update: true, shipped: { version: VERSION, build_id: "demo" }, agents: [{ id: 1, role: "host", hostname: "pve", version: VERSION, build_id: "demo", version_seen_at: iso(demo.now), state: "up_to_date" }], history: [] }),
    "/datastores": () => ({ items: [{ name: "main", total: 8000 * GIB, used: 3100 * GIB, removable: false }], current: "main", error: null }),
    "/datastores/health": () => (pbs ? { checked: true, checked_at: iso(demo.now), datastores: ["main"], source: { name: "main", state: "ok" }, disks: {}, blocked_events: [] } : { checked: false, datastores: [], source: null, disks: {}, blocked_events: [] }),
    "/restores/copies": () => restoreCopies(demo),
    "/notifications/catalog": () => catalog(),
    "/notifications/channels": () => (scenario === "empty" ? [] : [{ id: 1, name: say(demo, "My phone", "Mon téléphone"), kind: "ntfy", enabled: true, config: { server_url: "https://ntfy.example.org", topic: "pbo" }, secrets_set: ["token"], events: catalog().events.map((event) => event.key), min_level: "info", quiet_start: "22:00", quiet_end: "07:00", digest: false, digest_time: "08:00" }]),
    "/notifications/deliveries": () => ({ items: deliveries(demo), total: deliveries(demo).length, offset: 0, limit: 25 }),
    "/inbox/counts": () => ({ unread: inbox(demo).filter((item) => !item.read).length, urgent_unread: 0 }),
    "/inbox": () => ({ items: inbox(demo), has_more: false, unread: inbox(demo).filter((item) => !item.read).length, urgent_unread: 0 }),
  };
  if ((scenario === "login" || scenario === "setup") && path !== "/setup/status" && !path.startsWith("/setup/")) return send({ detail: "Not authenticated" }, 401);
  const answer = answers[path];
  if (!answer) console.warn(`demo: no answer for ${method} ${path}`);
  return answer ? send(answer()) : send({ detail: "Not found" }, 404);
}

function progress(mode: string) {
  return { backup_mode: mode, mode_step: true, mode_locked: null, preselected_mode: null, current_step: "admin", completed: false, data: {} };
}

function health(demo: Demo) {
  const entry = (key: string, ok: boolean, url: string, version: string) => ({ key, configured: true, ok, code: ok ? null : "unreachable", url, fingerprint: FINGERPRINT, node: "pve", version, latency_ms: ok ? 12 : null, last_sync_at: iso(demo.now - 60_000), last_sync_error: null, message: ok ? null : "Connection refused" });
  return [
    entry("pve", demo.scenario !== "nopve", "https://192.0.2.10:8006", "9.1.2"),
    ...(isPbs(demo) ? [entry("pbs", true, "https://192.0.2.20:8007", "4.1.0")] : []),
    entry("agent", demo.scenario !== "noagent", "https://192.0.2.10:8090", VERSION),
  ];
}

function job(demo: Demo) {
  const assets = vms(demo).map((vm) => ({ vmid: Number(vm.external_id), name: vm.name, vm_type: vm.vm_type, node: "pve", included: Boolean(vm.last_backup_at), ignored: false }));
  return { job_id: "backup-demo", enabled: true, node: null, schedule: "03:00", storage: "pbs-main", retention: null, selection_mode: "include", selected_vmids: assets.filter((item) => item.included).map((item) => item.vmid), comment: null, next_run: iso(demo.now + 9 * 3_600_000), supported: true, unsupported_reason: null, included_assets: assets.filter((item) => item.included), available_assets: assets };
}

function catalog() {
  const events: [string, string, string][] = [
    ["run_success", "runs", "info"], ["run_failed", "runs", "error"], ["run_interrupted", "runs", "error"], ["verify_failed", "runs", "error"], ["restore_completed", "runs", "info"],
    ["unsafe_removal", "disks", "warning"], ["disk_to_plug", "disks", "info"], ["rotation_missed", "disks", "warning"], ["backup_stale", "disks", "warning"], ["disk_space", "disks", "warning"], ["smart_degraded", "disks", "warning"], ["disk_new", "disks", "info"],
    ["agent_offline", "agents", "error"], ["agent_update_failed", "agents", "warning"], ["app_update_available", "app", "info"], ["app_updated", "app", "info"], ["app_update_failed", "app", "error"], ["pve_unreachable", "integrations", "error"],
  ];
  const field = (name: string, required = false, secret = false) => ({ name, required, secret });
  return {
    events: events.map(([key, group, level]) => ({ key, group, level })),
    groups: ["runs", "disks", "agents", "app", "integrations"],
    levels: ["info", "warning", "error"],
    kinds: {
      ntfy: [field("server_url"), field("topic", true), field("username"), field("token", false, true), field("password", false, true)],
      gotify: [field("server_url", true), field("app_token", true, true)],
      discord: [field("webhook_url", true, true)],
      telegram: [field("chat_id", true), field("bot_token", true, true)],
      email: [field("host", true), field("port"), field("security"), field("username"), field("password", false, true), field("from_address", true), field("to_addresses", true)],
      webhook: [field("url", true), field("header_names")],
      apprise: [field("url", true, true)],
    },
  };
}

function restorePreview(demo: Demo, sent: Record<string, unknown>) {
  const copy = restoreCopies(demo).find((item) => item.copy === sent.copy) ?? restoreCopies(demo)[0];
  const machine = MACHINES.find((item) => `${item.type}/${item.vmid}` === copy?.guest) ?? MACHINES[0];
  const replace = Boolean(sent.replace);
  return {
    copy: copy.copy, guest: copy.guest, name: copy.name, at: copy.at, size_bytes: copy.size_bytes, foreign: false, verified: copy.verified, needs_mount: false, replace,
    vmid: replace ? String(machine.vmid) : String(sent.vmid ?? "130"), next_vmid: "130",
    original: { vmid: String(machine.vmid), name: machine.name, running: true, same_type: true, here: true }, unique: true, storage: sent.storage ?? "local-lvm",
    original_storages: ["local-lvm"], original_available: true, storages: [{ id: "local-lvm", type: "lvmthin", free_bytes: 900 * GIB, total_bytes: 1800 * GIB }],
    targets: [{ id: "local-lvm", needed_bytes: machine.size * GIB, free_bytes: 900 * GIB }], not_restored: [], current_name: machine.name, snapshots: [], missing: [],
    reasons: replace ? [{ code: "guest_running", message: "" }] : [], warnings: [],
  };
}
