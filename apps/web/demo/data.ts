// Fictitious data for `npm run demo`: machines, disks and runs that do not exist.
// Every date is counted from today, so that the screens always look current.
import type { ActivityItem, DiskAlert, DiskContents, InboxItem, NotificationDelivery, RunJournalEntry } from "../src/api.ts";
import type { AgendaItem } from "../src/views/planning/calendarModel.ts";
import type { DiskColor, ExternalBackupRun, ExternalDisk, MachineCopy, RestoreCopy, ScheduledBackupEvent, ScheduledBackupRun, VirtualMachine } from "../src/types.ts";

export const SCENARIOS = {
  idle: "Everything normal (the mockups)",
  calm: "Nothing to report",
  run: "A backup in progress",
  verify: "A check in progress",
  restore: "A restore in progress",
  failed: "The last backup failed",
  trouble: "Damaged copies, full disk, failing disk",
  waiting: "A planned backup waits for its disk",
  newdisk: "A new disk was just plugged in",
  many: "60 machines",
  long: "Very long names",
  onedisk: "One disk",
  sixdisks: "Six disks",
  nodisk: "Machines, no disk yet",
  empty: "Nothing at all",
  noagent: "The agent does not answer",
  nopve: "Proxmox does not answer",
  pbs: "With Proxmox Backup Server",
  pbsrun: "With PBS, a backup in progress",
  setup: "First start (setup wizard)",
  login: "Login page",
} as const;
export type Scenario = keyof typeof SCENARIOS;
export type Lang = "en" | "fr";

const GIB = 1024 ** 3;
const MIB = 1024 ** 2;
const MINUTE = 60_000;

export interface Demo {
  scenario: Scenario;
  lang: Lang;
  now: number;
}

/** `days` ago (negative: in the future), at this local time. */
function at(demo: Demo, days: number, hour: number, minute = 0): number {
  const date = new Date(demo.now);
  date.setDate(date.getDate() - days);
  date.setHours(hour, minute, 0, 0);
  return date.getTime();
}
const iso = (time: number) => new Date(time).toISOString();
const say = (demo: Demo, en: string, fr: string) => (demo.lang === "fr" ? fr : en);

// --- machines ----------------------------------------------------------------------

interface Machine {
  vmid: number;
  name: string;
  type: "vm" | "ct";
  size: number;
  copy: number;
}

const MACHINES: Machine[] = [
  { vmid: 101, name: "home-assistant", type: "vm", size: 32, copy: 9 },
  { vmid: 102, name: "windows-11", type: "vm", size: 120, copy: 41 },
  { vmid: 103, name: "docker-host", type: "vm", size: 80, copy: 28 },
  { vmid: 110, name: "nas", type: "ct", size: 400, copy: 212 },
  { vmid: 111, name: "adguard", type: "ct", size: 4, copy: 1.1 },
  { vmid: 112, name: "photos", type: "ct", size: 250, copy: 164 },
  { vmid: 113, name: "reverse-proxy", type: "ct", size: 8, copy: 1.9 },
];
const NEVER: Machine = { vmid: 120, name: "dev-debian", type: "vm", size: 32, copy: 0 };

function machines(demo: Demo): Machine[] {
  if (demo.scenario === "empty") return [];
  if (demo.scenario === "long")
    return MACHINES.map((item, index) =>
      index % 2 ? item : { ...item, name: `${item.name}-production-internal-services-europe-west-replica-0${index + 1}` },
    );
  if (demo.scenario === "many") {
    const roles = ["web", "db", "cache", "mail", "wiki", "ci-runner", "monitoring", "backup-proxy", "git", "media"];
    const more = Array.from({ length: 52 }, (_, index) => ({
      vmid: 200 + index,
      name: `${roles[index % roles.length]}-${String(Math.floor(index / roles.length) + 1).padStart(2, "0")}`,
      type: index % 3 ? ("ct" as const) : ("vm" as const),
      size: 8 + (index % 7) * 16,
      copy: 1 + (index % 9) * 3,
    }));
    return [...MACHINES, ...more];
  }
  return MACHINES;
}
const guest = (item: Machine) => `${item.type}/${item.vmid}`;

// --- disks -------------------------------------------------------------------------

interface Disk {
  id: number;
  serial: string;
  en: string;
  fr: string;
  model: string;
  color: DiskColor;
  total: number;
  used: number;
  connected: boolean;
  place: [string, string] | null;
  /** Days of its backups, newest first, and the machines left out. */
  copies: { days: number; minute: number; without: number[] }[];
}

const DISKS: Disk[] = [
  { id: 1, serial: "WX42D90A1B7C", en: "Blue vault", fr: "Coffre bleu", model: "WD Elements 4 TB", color: "blue", total: 3697, used: 1372, connected: true, place: null, copies: [{ days: 2, minute: 1, without: [] }, { days: 17, minute: 1, without: [] }] },
  { id: 2, serial: "WX42D90A2F31", en: "Green vault", fr: "Coffre vert", model: "WD Elements 4 TB", color: "green", total: 3697, used: 1249, connected: false, place: ["At my parents’", "Chez mes parents"], copies: [{ days: 9, minute: 2, without: [102] }, { days: 23, minute: 2, without: [102] }] },
  { id: 3, serial: "S5T7NX0R310244", en: "Travel SSD", fr: "SSD voyage", model: "Samsung T7 1 TB", color: "amber", total: 901, used: 242, connected: false, place: ["At my parents’", "Chez mes parents"], copies: [{ days: 34, minute: 0, without: [110, 112] }] },
  { id: 4, serial: "NAA8V2K1", en: "Red vault", fr: "Coffre rouge", model: "Seagate Expansion 5 TB", color: "red", total: 4657, used: 3912, connected: false, place: ["Office drawer", "Tiroir du bureau"], copies: [{ days: 12, minute: 4, without: [] }] },
  { id: 5, serial: "NAA8V2K9", en: "Purple vault", fr: "Coffre violet", model: "Seagate Expansion 5 TB", color: "violet", total: 4657, used: 930, connected: false, place: null, copies: [{ days: 20, minute: 3, without: [] }] },
  { id: 6, serial: "0123456789ABCDEF", en: "Small stick", fr: "Petite clé", model: "SanDisk Ultra 256 Go", color: "slate", total: 229, used: 31, connected: true, place: null, copies: [{ days: 6, minute: 0, without: [110, 112, 102] }] },
];

function disks(demo: Demo): Disk[] {
  if (["empty", "nodisk"].includes(demo.scenario)) return [];
  if (demo.scenario === "onedisk") return DISKS.slice(0, 1);
  if (demo.scenario === "sixdisks") return DISKS;
  if (demo.scenario === "waiting") return DISKS.slice(0, 3).map((disk) => ({ ...disk, connected: false }));
  if (demo.scenario === "calm") return DISKS.slice(0, 2).map((disk) => ({ ...disk, connected: false }));
  if (demo.scenario === "long") return DISKS.slice(0, 3).map((disk, index) => (index ? disk : { ...disk, en: "Blue vault kept in the fireproof safe of the basement", fr: "Coffre bleu rangé dans le coffre ignifugé de la cave" }));
  return DISKS.slice(0, 3);
}
const diskName = (demo: Demo, disk: Disk) => say(demo, disk.en, disk.fr);
const isPbs = (demo: Demo) => demo.scenario.startsWith("pbs");
const isRunning = (demo: Demo) => ["run", "verify", "restore", "pbsrun"].includes(demo.scenario);
const isTrouble = (demo: Demo) => demo.scenario === "trouble";
const storeName = (disk: Disk) => `pbo-${disk.serial.toLowerCase().slice(0, 12)}`;

interface Copy {
  disk: Disk;
  machine: Machine;
  at: number;
  size: number;
  damaged: boolean;
}

function copies(demo: Demo): Copy[] {
  const all = disks(demo).flatMap((disk) =>
    disk.copies.flatMap((run, age) =>
      machines(demo)
        .filter((item) => !run.without.includes(item.vmid))
        .map((machine, index) => ({
          disk,
          machine,
          at: at(demo, run.days, 5, run.minute) + index * 9 * MINUTE,
          size: Math.round((machine.copy - age * 0.02 * machine.copy) * GIB),
          damaged: isTrouble(demo) && machine.vmid === 112 && disk.id === 1 && age === 0,
        })),
    ),
  );
  return all.sort((a, b) => b.at - a.at);
}

function fileName(copy: Copy): string {
  const date = new Date(copy.at);
  const two = (value: number) => String(value).padStart(2, "0");
  const stamp = `${date.getFullYear()}_${two(date.getMonth() + 1)}_${two(date.getDate())}-${two(date.getHours())}_${two(date.getMinutes())}_00`;
  return `vzdump-${copy.machine.type === "vm" ? "qemu" : "lxc"}-${copy.machine.vmid}-${stamp}.${copy.machine.type === "vm" ? "vma" : "tar"}.zst`;
}

export function restoreCopies(demo: Demo): RestoreCopy[] {
  const onDisks = copies(demo).map((copy) => ({
    copy: isPbs(demo) ? `${guest(copy.machine)}/${iso(copy.at).slice(0, 19)}Z` : fileName(copy),
    guest: guest(copy.machine),
    name: copy.machine.name,
    at: iso(copy.at),
    size_bytes: copy.size,
    foreign: false,
    verified: copy.damaged ? ("damaged" as const) : ("ok" as const),
    verified_at: iso(copy.at + 150 * MINUTE),
    restorable: !isPbs(demo),
    datastore: isPbs(demo) ? storeName(copy.disk) : null,
    disk_id: copy.disk.id,
    disk_name: diskName(demo, copy.disk),
    connected: copy.disk.connected,
    mounted: copy.disk.connected,
    exists: true,
  }));
  if (!isPbs(demo)) return onDisks;
  const inPbs = [0, 1, 2, 3].flatMap((days) =>
    machines(demo).map((machine) => ({
      copy: `${guest(machine)}/${iso(at(demo, days, 3)).slice(0, 19)}Z`,
      guest: guest(machine),
      name: machine.name,
      at: iso(at(demo, days, 3)),
      size_bytes: Math.round(machine.copy * GIB),
      foreign: false,
      verified: days ? ("ok" as const) : null,
      verified_at: days ? iso(at(demo, days, 6)) : null,
      restorable: true,
      datastore: "main",
      disk_id: null,
      disk_name: null,
      connected: true,
      mounted: true,
      exists: true,
    })),
  );
  return [...inPbs, ...onDisks];
}

export function vms(demo: Demo): VirtualMachine[] {
  const all = copies(demo);
  const list = machines(demo);
  const withNever = list.length && demo.scenario !== "calm" ? [...list, NEVER] : list;
  return withNever.map((item, index) => {
    const mine = all.filter((copy) => copy.machine.vmid === item.vmid);
    const good = mine.filter((copy) => !copy.damaged);
    const newest = good[0] ? iso(good[0].at) : null;
    return {
      id: index + 1,
      name: item.name,
      vm_type: item.type,
      critical: false,
      size_gb: item.size,
      enabled: true,
      source: "proxmox",
      external_id: String(item.vmid),
      node_name: "pve",
      runtime_status: item.vmid === 102 ? "stopped" : "running",
      last_seen_at: iso(demo.now - MINUTE),
      last_backup_at: isPbs(demo) ? (item === NEVER ? null : iso(at(demo, 0, 3))) : newest,
      ignored: false,
      ignore_reason: null,
      last_external_copy_at: newest,
      external_copies: disks(demo).flatMap((disk) => {
        const here = mine.filter((copy) => copy.disk.id === disk.id);
        const valid = here.filter((copy) => !copy.damaged);
        return here.length
          ? [{ disk_id: disk.id, disk_name: diskName(demo, disk), color: disk.color, newest: iso((valid[0] ?? here[0]).at), versions: here.length, cached_at: iso(here[0].at + 60 * MINUTE), source: "contents" as const, damaged: here.length - valid.length }]
          : [];
      }).sort((a, b) => b.newest.localeCompare(a.newest)),
    };
  });
}

export function externalDisks(demo: Demo): ExternalDisk[] {
  const list = disks(demo).map((disk): ExternalDisk => {
    const used = isTrouble(demo) && disk.id === 1 ? 3460 : disk.used;
    const failing = isTrouble(demo) && disk.id === 2;
    const last = disk.copies[0];
    return {
      id: disk.id,
      serial_number: disk.serial,
      reported_serial_number: disk.serial,
      reported_display_name: disk.model,
      reported_model_name: disk.model,
      reported_mount_path: null,
      canonical_serial_number: disk.serial,
      serial_aliases: null,
      display_name: diskName(demo, disk),
      capacity_gb: disk.total + 28,
      connected: disk.connected,
      dedicated_backup_disk: true,
      allow_existing_data: false,
      preferred_root_path: null,
      notes: null,
      filesystem_type: "ext4",
      model_name: disk.model,
      mount_path: isPbs(demo) ? null : `/mnt/pbo/pbo-${disk.id}`,
      filesystem_total_gb: disk.total,
      filesystem_used_gb: used,
      filesystem_free_gb: disk.total - used,
      last_seen_at: iso(disk.connected ? demo.now - MINUTE : at(demo, last.days, 9)),
      detection_reason: null,
      candidate_type: "usb",
      trusted: true,
      usable_capacity_gb: disk.total,
      reserved_capacity_gb: 0,
      planning_notes: null,
      source: "agent",
      active: true,
      handoff_status: demo.scenario === "pbsrun" && disk.connected ? "attached_to_pbs" : null,
      proxmox_usb_mapping: null,
      pbs_handoff_slot: null,
      pbs_visible: false,
      pbs_device_path: null,
      pbs_datastore_name: isPbs(demo) ? storeName(disk) : null,
      pbs_mount_path: null,
      pbs_filesystem_type: null,
      prepared_as_pbs_datastore: isPbs(demo),
      status: disk.connected ? "known" : "unplugged",
      operator_decision: null,
      partitions: [],
      usb_location: { port_id: "2-3" },
      color: disk.color,
      location_note: disk.place ? say(demo, ...disk.place) : null,
      photo_version: null,
      kind: disk.id === 3 ? "ssd" : disk.id === 6 ? "usb_stick" : "hdd_portable",
      rotational: disk.id !== 3 && disk.id !== 6,
      transport: "usb",
      usb_speed_mbps: disk.id === 6 ? 480 : 5000,
      smart_status: failing ? "danger" : disk.id === 6 ? "unknown" : "ok",
      smart_details: failing ? { reasons: ["pending"], reallocated: 24, pending: 8, uncorrectable: 0, temperature_c: 41, power_on_hours: 19_320 } : { reallocated: 0, pending: 0, uncorrectable: 0, temperature_c: 34, power_on_hours: 6_210 },
      smart_checked_at: iso(at(demo, last.days, 5)),
      effective_retention: { keep_last: 4, keep_weekly: null, keep_monthly: null },
      usage_history: [60, 45, 30, 17, 2].map((days, index) => ({ at: iso(at(demo, days, 6)), used_gb: Math.round(used * (0.72 + index * 0.07)), total_gb: disk.total })),
      verify_recommended: false,
      verify_required: false,
      damaged_snapshots: isTrouble(demo) && disk.id === 1 ? [{ group: "ct/112", time: iso(at(demo, 2, 5, 46)), copy_id: 9, file: "vzdump-lxc-112.tar.zst", kind: "damaged" }] : [],
      unsafe_removal_at: null,
      contents_cached_at: iso(at(demo, last.days, 7, 24)),
      direct_disk: isPbs(demo)
        ? null
        : { state: disk.connected ? "mounted" : "ready", encrypted: disk.id !== 6, recovery_set: disk.id !== 6, volume_missing: false, resumable: false, storage_id: `pbo-${disk.id}`, storage_enabled: disk.connected, storage_error: null, operation: null },
    };
  });
  if (demo.scenario === "newdisk") {
    list.unshift({
      ...list[0],
      id: 9,
      serial_number: "DEMO0009",
      canonical_serial_number: "DEMO0009",
      reported_serial_number: "DEMO0009",
      serial_aliases: [],
      display_name: "Toshiba Canvio 2 TB",
      model_name: "Toshiba Canvio 2 TB",
      color: null,
      trusted: false,
      status: "new",
      capacity_gb: 1863,
      filesystem_total_gb: null,
      filesystem_used_gb: null,
      filesystem_free_gb: null,
      usage_history: [],
      prepared_as_pbs_datastore: false,
      dedicated_backup_disk: false,
      contents_cached_at: null,
      partitions: [{ name: "sdc1", filesystem_type: "ntfs", size_gb: 1863, label: "Photos 2019" }],
      direct_disk: { state: "unprepared", encrypted: false, recovery_set: false, volume_missing: false, resumable: false, storage_id: null, storage_enabled: false, storage_error: null, operation: null },
    });
  }
  return list;
}

export function diskContents(demo: Demo, id: number): DiskContents {
  const here = copies(demo).filter((copy) => copy.disk.id === id);
  const items = machines(demo).flatMap((machine) => {
    const mine = here.filter((copy) => copy.machine.vmid === machine.vmid);
    return mine.length
      ? [{ group: guest(machine), type: machine.type, id: String(machine.vmid), name: machine.name, versions: mine.length, oldest: iso(mine[mine.length - 1].at), newest: iso(mine[0].at), size_bytes: mine.reduce((sum, copy) => sum + copy.size, 0), foreign: 0, damaged: mine.filter((copy) => copy.damaged).length }]
      : [];
  });
  return { disk_id: id, cached_at: here[0] ? iso(here[0].at + 60 * MINUTE) : null, items, total_versions: here.length };
}

export function diskAlerts(demo: Demo): DiskAlert[] {
  const name = (id: number) => { const disk = disks(demo).find((item) => item.id === id); return disk ? diskName(demo, disk) : ""; };
  const alerts: DiskAlert[] = [];
  if (isTrouble(demo)) {
    alerts.push({ disk_id: 1, disk_name: name(1), code: "damaged_versions", level: "danger", params: { count: 1, versions: 1 } });
    alerts.push({ disk_id: 2, disk_name: name(2), code: "smart_danger", level: "danger", params: { reasons: ["pending"], reallocated: 24, pending: 8 } });
    alerts.push({ disk_id: 1, disk_name: name(1), code: "usage_critical", level: "danger", params: { percent: 94 } });
  }
  if (disks(demo).some((disk) => disk.id === 6)) alerts.push({ disk_id: 6, disk_name: name(6), code: "usb2_slow", level: "warning", params: { speed: 480 } });
  if (disks(demo).some((disk) => disk.id === 3)) alerts.push({ disk_id: 3, disk_name: name(3), code: "rotation_stale", level: "warning", params: { days: 34 } });
  return alerts;
}

// --- runs --------------------------------------------------------------------------

const RUN_NOW = 42;

function machineCopy(demo: Demo, machine: Machine, status: MachineCopy["status"], start: number | null, verified: MachineCopy["verify_result"]): MachineCopy {
  const size = Math.round(machine.copy * GIB);
  const over = status === "done";
  return {
    group: guest(machine), name: machine.name, status,
    started_at: start === null ? null : iso(start),
    finished_at: over && start !== null ? iso(start + 9 * MINUTE) : null,
    size_bytes: over ? size : null,
    written_bytes: status === "running" ? Math.round(size * 0.6) : null,
    percent: status === "running" && machine.type === "vm" ? 60 : null,
    speed: status === "running" ? "168 MiB/s" : null,
    code: null, reason: null, verify_result: verified, verify_code: null,
    verified_at: verified && start !== null ? iso(start + 150 * MINUTE) : null, excluded: [],
  };
}

function baseRun(demo: Demo, id: number, disk: Disk | null, start: number, minutes: number | null): ExternalBackupRun {
  const pbs = isPbs(demo);
  return {
    id, disk_id: disk?.id ?? null, disk_name: disk ? diskName(demo, disk) : null,
    status: minutes === null ? "running" : "success",
    started_at: iso(start), finished_at: minutes === null ? null : iso(start + minutes * MINUTE),
    target_path: disk && !pbs ? `/mnt/pbo/pbo-${disk.id}` : disk ? `/mnt/datastore/${storeName(disk)}` : "",
    datastore_name: disk ? storeName(disk) : "main",
    message: null, stdout_log: null, stderr_log: null, command_summary: null, execution_cwd: null, return_code: minutes === null ? null : 0,
    current_step: minutes === null ? "copy" : "success", progress_message: null, last_log_at: iso(demo.now - 4000),
    progress_percent: null, total_groups: null, completed_groups: null, current_group: null, current_snapshot: null, current_archive: null,
    downloaded_bytes: null, current_speed: null, last_progress_at: iso(demo.now - 4000), warning_messages: null, failed_groups: null,
    pbs_sync_job_id: null, pbs_remote_id: null, pbs_task_upid: null,
    elapsed_seconds: Math.round((minutes === null ? demo.now - start : minutes * MINUTE) / 1000),
    auto_eject_after_success: false, kind: "backup", verify_after_backup: true, verify_only: false, repair: false,
    source_datastore: pbs ? "main" : null, target_datastore: pbs && disk ? storeName(disk) : null,
    cancellable: minutes === null, cancel_requested: false, machines: null, restoration: null, mode: "dedicated", created_at: iso(start),
  };
}

export function runs(demo: Demo): ExternalBackupRun[] {
  const list = machines(demo);
  const [blue, green, ssd] = disks(demo);
  if (!blue) return [];
  const past = (id: number, disk: Disk | undefined, days: number, minute: number, minutes: number, without: number[]): ExternalBackupRun[] => {
    if (!disk) return [];
    const start = at(demo, days, 5, minute);
    const done = list.filter((item) => !without.includes(item.vmid));
    return [{
      ...baseRun(demo, id, disk, start, minutes),
      total_groups: done.length, completed_groups: done.length,
      machines: isPbs(demo) ? null : done.map((item, index) => machineCopy(demo, item, "done", start + index * 9 * MINUTE, "ok")),
    }];
  };
  const cut = (id: number, days: number): ExternalBackupRun[] => {
    const start = at(demo, days, 5);
    return [{
      ...baseRun(demo, id, blue, start, 37), status: "failed", current_step: "disk_pulled", return_code: 1,
      message: "The disk was unplugged during the copy.", total_groups: list.length, completed_groups: 3,
      machines: isPbs(demo) ? null : list.map((item, index) => machineCopy(demo, item, index < 3 ? "done" : index === 3 ? "interrupted" : "skipped", index < 4 ? start + index * 9 * MINUTE : null, null)),
    }];
  };
  const finished = [
    ...(demo.scenario === "failed" ? cut(43, 0) : []),
    ...past(41, blue, 2, 1, 143, []),
    ...past(40, green, 9, 2, 151, [102]),
    ...cut(39, 16),
    ...past(38, blue, 17, 1, 139, []),
    ...past(37, green, 23, 2, 148, [102]),
    ...past(36, ssd, 34, 0, 31, [110, 112]),
  ];
  if (!isRunning(demo)) return finished;
  return [currentRun(demo, blue), ...finished];
}

function currentRun(demo: Demo, disk: Disk): ExternalBackupRun {
  const list = machines(demo);
  const start = demo.now - 48 * MINUTE;
  const run = baseRun(demo, RUN_NOW, disk, start, null);
  if (demo.scenario === "pbsrun")
    return { ...run, current_step: "run_export", auto_eject_after_success: true, total_groups: list.length, completed_groups: 3, current_group: "ct/110", progress_percent: 43, downloaded_bytes: 128 * GIB, current_speed: "168 MiB/s" };
  if (demo.scenario === "restore") {
    const nas = MACHINES[3];
    return {
      ...run, kind: "restore", current_step: "restore", started_at: iso(demo.now - 12 * MINUTE), elapsed_seconds: 720,
      restoration: { copy_name: fileName({ disk, machine: nas, at: at(demo, 2, 5, 28), size: 0, damaged: false }), guest: "ct/110", target: "ct/130", name: "nas", replace: false, unique: true, status: "running", percent: 38, speed: "171 MiB/s", written_bytes: 81 * GIB, size_bytes: 212 * GIB, outcome: null, commands: [], clean_pending: false, code: null, reason: null, url: null },
    };
  }
  if (demo.scenario === "verify")
    return {
      ...run, kind: "verify", verify_only: true, current_step: "verify", current_group: guest(list[4] ?? list[0]), total_groups: list.length, completed_groups: 4,
      machines: list.map((item, index) => ({
        ...machineCopy(demo, item, index < 5 ? "done" : "waiting", index < 5 ? start + index * 9 * MINUTE : null, index < 4 ? "ok" : null),
        size_bytes: Math.round(item.copy * GIB),
        percent: index === 4 ? 35 : null,
      })),
    };
  return {
    ...run, current_step: "copy", auto_eject_after_success: true, total_groups: list.length, completed_groups: 3, current_group: guest(list[3]), progress_percent: 41,
    machines: list.map((item, index) => machineCopy(demo, item, index < 3 ? "done" : index === 3 ? "running" : "waiting", index < 4 ? start + index * 14 * MINUTE : null, null)),
  };
}

export function journal(demo: Demo, run: ExternalBackupRun): RunJournalEntry[] {
  const start = Date.parse(run.started_at);
  const line = (seconds: number, code: string, params: Record<string, string>, level: RunJournalEntry["level"] = "info", step = "copy"): RunJournalEntry =>
    ({ at: iso(start + seconds * 1000), step, source: "pbo", level, code, params, text: code, count: 1 });
  const proxmox = (seconds: number, text: string): RunJournalEntry =>
    ({ at: iso(start + seconds * 1000), step: "copy", source: isPbs(demo) ? "pbs" : "proxmox", level: "info", code: null, params: {}, text, count: 1 });
  const entries = [line(0, "run_created", {}, "info", "starting")];
  if (run.kind === "restore")
    return [
      line(0, "run_created_restore", {}, "info", "starting"),
      line(3, "restore_already_verified", {}, "ok", "verify"),
      line(5, "restore_to_new", { guest: "ct/110 (nas)", vmid: "130", file: run.restoration?.copy_name ?? "" }, "info", "restore"),
      proxmox(6, "extracting archive '/mnt/pbo/pbo-1/dump/…tar.zst'"),
    ];
  if (isPbs(demo)) {
    machines(demo).slice(0, run.status === "running" ? 4 : undefined).forEach((item, index) => {
      entries.push(proxmox(60 + index * 540, `[${guest(item)}]: sync group`));
      entries.push(proxmox(64 + index * 540, `[${guest(item)}]: sync snapshot ${iso(at(demo, 0, 3)).slice(0, 19)}Z`));
    });
    return entries;
  }
  entries.push(line(2, "direct_mounting", {}, "info", "direct_mount"), line(4, "direct_ready", { storage: `pbo-${run.disk_id}` }, "ok", "direct_mount"));
  const shown = (run.machines ?? []).filter((item) => item.started_at);
  shown.forEach((item, index) => {
    const from = Math.round((Date.parse(item.started_at ?? run.started_at) - start) / 1000) + 5;
    const label = `${item.group} (${item.name})`;
    if (run.kind === "verify") {
      entries.push(line(from, "read_back_start", { guest: label, n: String(index + 1), total: String(run.machines?.length), file: "vzdump.zst" }, "info", "verify"));
      if (item.status === "done") entries.push(line(from + 500, "read_back_ok", { guest: label, size_bytes: String(item.size_bytes), seconds: "498" }, "ok", "verify"));
      return;
    }
    entries.push(line(from, "copy_start", { guest: label, n: String(index + 1), total: String(run.machines?.length) }));
    entries.push(proxmox(from + 1, `INFO: starting new backup job: vzdump ${item.group.split("/")[1]} --mode snapshot --compress zstd --storage pbo-${run.disk_id}`));
    if (item.status === "done") entries.push(line(from + 520, "copy_done", { guest: label, size_bytes: String(item.size_bytes), seconds: "519" }, "ok"));
  });
  if (run.current_step === "disk_pulled") entries.push(line(2220, "disk_pulled_during_copy", {}, "err"));
  return entries;
}

// --- planning ----------------------------------------------------------------------

function nextSunday(demo: Demo): number {
  const date = new Date(demo.now);
  date.setHours(21, 0, 0, 0);
  while (date.getDay() !== 0 || date.getTime() <= demo.now) date.setDate(date.getDate() + 1);
  return date.getTime();
}

export function planningRuns(demo: Demo): ScheduledBackupRun[] {
  if (demo.scenario !== "waiting") return [];
  const start = demo.now - 25 * MINUTE;
  return [{ id: 7, event_id: 1, event_title: planningTitle(demo), disk_serial: DISKS[1].serial, scheduled_for: iso(start), window_starts_at: iso(start), window_ends_at: iso(start + 12 * 60 * MINUTE), status: "waiting_for_disk", disk_seen_at: null, reminder_sent_at: iso(start), backup_run_id: null, started_at: null, finished_at: null, error: null, created_at: iso(start), updated_at: iso(start) }];
}
const planningTitle = (demo: Demo) => say(demo, "Weekly rotation", "Rotation de la semaine");

export function planningEvents(demo: Demo): ScheduledBackupEvent[] {
  const list = disks(demo);
  if (!list.length) return [];
  const rotation = (list.length > 1 ? [list[1], list[0]] : [list[0]]).map((disk) => disk.serial);
  const next = nextSunday(demo);
  const week = 7 * 24 * 60 * MINUTE;
  return [{
    id: 1, title: planningTitle(demo), enabled: true, disk_serial: rotation[0], disk_label_or_model: null, datastore: isPbs(demo) ? "main" : "",
    recurrence_type: "weekly", recurrence_config: { interval: 1, weekdays: [6] }, timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    window_starts_at: iso(next - 8 * week), window_duration_minutes: 720, notify_before_minutes: 60, start_mode: "auto_on_disk_detected",
    auto_eject_after_success: true, rotation_disk_serials: rotation, vm_groups: demo.scenario === "calm" ? null : machines(demo).map(guest), verify_after_backup: true,
    last_status: "success", last_triggered_at: iso(at(demo, 2, 5, 1)), last_completed_at: iso(at(demo, 2, 7, 24)),
    next_occurrence_at: iso(next), next_disk_serial: rotation[0],
    upcoming_disks: rotation.map((disk_serial, index) => ({ disk_serial, scheduled_for: iso(next + index * week) })),
    skip_occurrence_at: iso(next), last_backup_run_id: 41, active_run: planningRuns(demo)[0] ?? null, created_at: iso(at(demo, 90, 10)), updated_at: iso(at(demo, 20, 10)),
  }];
}

export function agenda(demo: Demo, start: number, end: number): AgendaItem[] {
  const items: AgendaItem[] = runs(demo).filter((run) => run.kind === "backup").map((run) => ({
    id: `run-${run.id}`, kind: "external", title: planningTitle(demo), starts_at: run.started_at, ends_at: run.finished_at ?? iso(demo.now),
    scheduled_for: null, window_ends_at: null, status: run.status === "running" ? "running" : run.status === "failed" ? "failed" : "success",
    event_id: 1, planning_run_id: null, backup_run_id: run.id, disk_serial: DISKS.find((disk) => disk.id === run.disk_id)?.serial ?? null,
    disk_label: run.disk_name, progress_percent: run.progress_percent, message: null, read_only: false,
  }));
  const [event] = planningEvents(demo);
  const rotation = event?.rotation_disk_serials ?? [];
  if (event) for (let index = 0; index < 60; index += 1) {
    const time = nextSunday(demo) + index * 7 * 24 * 60 * MINUTE;
    const disk = DISKS.find((item) => item.serial === rotation[index % rotation.length]);
    items.push({
      id: `event-1-${index}`, kind: "external", title: event.title, starts_at: iso(time), ends_at: iso(time + 150 * MINUTE), scheduled_for: iso(time), window_ends_at: iso(time + 720 * MINUTE),
      status: "planned", event_id: 1, planning_run_id: null, backup_run_id: null, disk_serial: disk?.serial ?? null, disk_label: disk ? diskName(demo, disk) : null, progress_percent: null, message: null, read_only: false,
    });
  }
  return items.filter((item) => Date.parse(item.ends_at) >= start && Date.parse(item.starts_at) <= end);
}

// --- history, inbox, notifications ---------------------------------------------------

export function activity(demo: Demo): ActivityItem[] {
  const base = { planning_run_id: null, event_title: null, planned: false, auto_eject: false, no_new_data: false, versions_copied: null, message: null };
  const fromRuns = runs(demo).map((run): ActivityItem => ({
    ...base, id: `run-${run.id}`, type: "backup", status: run.status, at: run.started_at, finished_at: run.finished_at, duration_seconds: run.elapsed_seconds,
    disk_id: run.disk_id, disk_label: run.disk_name, run_id: run.id, planned: true, event_title: planningTitle(demo), step: run.current_step, progress_percent: run.progress_percent,
    transferred_bytes: run.status === "success" ? (run.machines ?? []).reduce((sum, item) => sum + (item.size_bytes ?? 0), 0) || 458 * GIB : null, message: run.message,
  }));
  const seen = disks(demo).map((disk): ActivityItem => ({
    ...base, id: `seen-${disk.id}`, type: "detection", status: "added", at: iso(at(demo, disk.copies[0].days, 4, 55)), finished_at: null, duration_seconds: null,
    disk_id: disk.id, disk_label: diskName(demo, disk), run_id: null, step: null, progress_percent: null, transferred_bytes: null,
  }));
  return [...fromRuns, ...seen].sort((a, b) => b.at.localeCompare(a.at));
}

export function inbox(demo: Demo): InboxItem[] {
  if (!disks(demo).length) return [];
  const item = (id: number, days: number, level: InboxItem["level"], group: string, title: string, body: string, read: boolean, link: string | null): InboxItem =>
    ({ id, source: "event", event: "demo", group, level, title, body, link, disk_id: null, count: 1, read, created_at: iso(at(demo, days, 7, 24)), updated_at: iso(at(demo, days, 7, 24)) });
  return [
    item(3, 2, "info", "runs", say(demo, "Backup done", "Sauvegarde terminée"), say(demo, "Blue vault: copy finished in 2 h 23.", "Coffre bleu : copie terminée en 2 h 23."), true, "/disks/1"),
    item(2, 4, "warning", "disks", say(demo, "No backup for 30 days", "Aucune sauvegarde depuis 30 jours"), say(demo, "Travel SSD: last backup 30 days ago.", "SSD voyage : dernière sauvegarde il y a 30 jours."), false, "/disks/3"),
    item(1, 16, "error", "runs", say(demo, "Backup interrupted", "Sauvegarde interrompue"), say(demo, "Blue vault: unplugged during the copy.", "Coffre bleu : débranché pendant la copie."), true, "/disks/1"),
  ];
}

export function deliveries(demo: Demo): NotificationDelivery[] {
  return inbox(demo).map((item) => ({ id: item.id, channel_id: 1, channel_name: say(demo, "My phone", "Mon téléphone"), event: item.level === "error" ? "run_interrupted" : item.level === "warning" ? "backup_stale" : "run_success", level: item.level, title: item.title, body: item.body, link: null, status: "sent", attempts: 1, duplicates: 0, next_attempt_at: null, last_error: null, created_at: item.created_at, sent_at: item.created_at }));
}

export { DISKS, GIB, MACHINES, MIB, RUN_NOW, iso, isPbs, machines, say };
