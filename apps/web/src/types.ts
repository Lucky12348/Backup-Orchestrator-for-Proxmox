export type VmType = "vm" | "ct";
export type BackupRunStatus = "pending" | "running" | "success" | "failed";
export type VmSource = "seed" | "proxmox";
export type ExternalBackupMode = "dedicated" | "coexistence";

export interface VirtualMachine {
  id: number;
  name: string;
  vm_type: VmType;
  critical: boolean;
  size_gb: number;
  enabled: boolean;
  source: VmSource;
  external_id: string | null;
  node_name: string | null;
  runtime_status: string | null;
  last_seen_at: string | null;
  last_backup_at: string | null;
  ignored: boolean;
  ignore_reason: string | null;
  /** Last successful external copy (Phase 6b). */
  last_external_copy_at?: string | null;
  /** Rotation disks holding a copy (cached disk contents, Phase 5f), newest first. */
  external_copies?: ExternalCopy[];
}

export interface ExternalCopy {
  disk_id: number;
  disk_name: string;
  color: DiskColor | null;
  newest: string | null;
  versions: number | null;
  cached_at: string | null;
  /** "contents" = read in PBS; "runs" = what its successful backups copied (Phase 5f.1). */
  source?: "contents" | "runs";
  /** Direct mode: versions that cannot be used. */
  damaged?: number;
}

export type DiskColor = "slate" | "blue" | "green" | "amber" | "red" | "violet";
export type DiskKind = "hdd_portable" | "hdd_desktop" | "ssd" | "usb_stick" | "nvme_enclosure" | "unknown";
export type SmartStatus = "ok" | "warning" | "danger" | "unknown";

export interface DiskRetention {
  keep_last: number | null;
  keep_weekly: number | null;
  keep_monthly: number | null;
}

export interface UsageSample {
  at: string;
  used_gb: number;
  total_gb: number;
}

export interface AssetIgnore {
  id: number;
  source: string;
  node: string;
  vmid: string;
  ignored: boolean;
  reason: string | null;
  updated_at: string;
}

export interface ExternalDisk {
  id: number;
  serial_number: string;
  reported_serial_number: string | null;
  reported_display_name: string | null;
  reported_model_name: string | null;
  reported_mount_path: string | null;
  canonical_serial_number: string | null;
  serial_aliases: string[] | null;
  display_name: string;
  capacity_gb: number;
  connected: boolean;
  dedicated_backup_disk: boolean;
  allow_existing_data: boolean;
  preferred_root_path: string | null;
  notes: string | null;
  filesystem_type: string | null;
  model_name: string | null;
  mount_path: string | null;
  filesystem_total_gb: number | null;
  filesystem_used_gb: number | null;
  filesystem_free_gb: number | null;
  last_seen_at: string | null;
  detection_reason: string | null;
  candidate_type: string | null;
  trusted: boolean;
  usable_capacity_gb: number | null;
  reserved_capacity_gb: number;
  planning_notes: string | null;
  source: "seed" | "agent";
  active: boolean;
  handoff_status: string | null;
  proxmox_usb_mapping: string | null;
  pbs_handoff_slot: string | null;
  pbs_visible: boolean;
  pbs_device_path: string | null;
  pbs_datastore_name: string | null;
  pbs_mount_path: string | null;
  pbs_filesystem_type: string | null;
  prepared_as_pbs_datastore: boolean;
  /** Server-side status (services/disk_events.py), Phase 5b. */
  status?: DiskServerStatus;
  reject_reason?: "zero_size" | "too_small" | "operator" | null;
  /** MIN_DISK_SIZE_GIB setting, shown next to a too-small disk's size. */
  min_size_gb?: number | null;
  operator_decision?: "ignored" | "rejected" | null;
  /** Partitions seen by the host agent (null: agent too old to report them). */
  partitions?: DiskPartition[] | null;
  /** Physical USB port reported by the host agent ({ port_id: "2-3", … }). */
  usb_location?: { port_id?: string } & Record<string, unknown> | null;
  // --- Phase 5f: profile, hardware, guards ---
  color?: DiskColor | null;
  location_note?: string | null;
  /** Changes with each upload (photo URL cache buster); null = no photo. */
  photo_version?: string | null;
  kind?: DiskKind;
  rotational?: boolean | null;
  transport?: string | null;
  usb_speed_mbps?: number | null;
  smart_status?: SmartStatus | null;
  smart_details?: SmartDetails | null;
  smart_checked_at?: string | null;
  effective_retention?: DiskRetention | null;
  usage_history?: UsageSample[] | null;
  verify_recommended?: boolean | null;
  /** B46: pulled out before its datastore was unmounted: verify before trusting it. */
  verify_required?: boolean | null;
  /** B47: versions a verify could not check. */
  damaged_snapshots?: DamagedSnapshot[] | null;
  unsafe_removal_at?: string | null;
  contents_cached_at?: string | null;
  /** BACKUP_MODE=direct (Phase 8.3): the disk on the Proxmox host; null until PBO wrote on it. */
  direct_disk?: DirectDiskInfo | null;
}

export interface DirectIssue {
  code: string;
  message: string;
  params?: Record<string, unknown>;
}

export interface DirectOperation {
  kind: "prepare" | "mount" | "recovery_key" | "clean" | "eject";
  status: "running" | "done" | "failed";
  step: string;
  started_at: string;
  finished_at?: string;
  code?: string;
  message?: string;
  params?: Record<string, unknown>;
  run_id?: number;
}

export interface DirectDiskInfo {
  state: "unprepared" | "ready" | "locked" | "mounted";
  encrypted: boolean;
  recovery_set: boolean;
  volume_missing: boolean;
  resumable: boolean;
  storage_id: string | null;
  storage_enabled: boolean;
  storage_error: string | null;
  operation: DirectOperation | null;
}

export interface DirectContentItem {
  kind: "partition" | "pbo_disk" | "pbs_datastore" | "encrypted" | "partition_table" | "filesystem" | "unknown";
  part: number | null;
  type: string | null;
  label: string | null;
  size_bytes: number;
}

export interface DirectContent {
  empty: boolean;
  items: DirectContentItem[];
  pbs_datastore: boolean;
  /** Exactly this content: what a request to erase must carry. */
  content_id: string;
}

export interface DirectInspection {
  present: boolean;
  device: string | null;
  size_bytes: number | null;
  refusals: DirectIssue[];
  content: DirectContent | null;
  cryptsetup: boolean;
  resume: { encrypted: boolean } | null;
}

export interface DamagedSnapshot {
  key?: string;
  group: string;
  time: string;
  reason?: string | null;
  /** Still in the source datastore (null: unknown). */
  in_source?: boolean | null;
  /** Direct mode: the file, and whether the disk could not read it. */
  copy_id?: number;
  file?: string;
  kind?: "damaged" | "read_error";
}

export interface SmartDetails {
  reasons?: string[];
  reallocated?: number | null;
  pending?: number | null;
  uncorrectable?: number | null;
  media_errors?: number | null;
  temperature_c?: number | null;
  power_on_hours?: number | null;
  message?: string | null;
}

export type DiskServerStatus = "new" | "known" | "ignored" | "ejected" | "pulled" | "unplugged" | "rejected";

export interface DiskPartition {
  name: string;
  filesystem_type: string | null;
  size_gb: number;
  label: string | null;
  mount_path?: string | null;
}

export interface BackupRun {
  id: number;
  status: BackupRunStatus;
  started_at: string;
  finished_at: string | null;
  triggered_by: string;
  summary: string | null;
}

export interface Overview {
  total_vms: number;
  protected_vms: number;
  ignored_vms: number;
  /** PBS VM / PBO container ignored as infrastructure (Phase 5b). */
  infrastructure_ignored?: number;
  coverage_percent: number;
  connected_disks: number;
  latest_backup_status: BackupRunStatus | null;
  recent_backup_runs: BackupRun[];
}

export interface ProxmoxStatus {
  connected: boolean;
  node_name: string;
  verify_ssl: boolean;
  message: string;
  last_sync_at: string | null;
  sync_running: boolean;
  last_sync_error: string | null;
}

export interface ProxmoxSyncSummary {
  synced_vms_count: number;
  synced_cts_count: number;
  total_seen: number;
  already_running: boolean;
}

export interface ProxmoxBackupJobAsset {
  vmid: number;
  name: string;
  vm_type: string;
  node: string | null;
  included: boolean;
  ignored: boolean;
}

export interface ProxmoxBackupJob {
  job_id: string;
  enabled: boolean;
  node: string | null;
  schedule: string | null;
  storage: string | null;
  retention: string | null;
  selection_mode: string;
  selected_vmids: number[];
  comment: string | null;
  next_run: string | null;
  supported: boolean;
  unsupported_reason: string | null;
  included_assets: ProxmoxBackupJobAsset[];
  available_assets: ProxmoxBackupJobAsset[];
}

// Mirrors the backend's ProxmoxBackupJobUpsert — the "MVP" fields an operator
// sets day-to-day (node, storage, schedule, VM selection, simple retention).
// Not full parity with Proxmox's own editor (no notifications/note
// template/advanced tabs) — use the Proxmox UI directly for those.
export interface ProxmoxBackupJobFormValues {
  storage: string;
  schedule: string;
  node: string | null;
  selected_vmids: number[];
  mode: string;
  enabled: boolean;
  comment: string | null;
  keep_last: number | null;
  keep_daily: number | null;
  keep_weekly: number | null;
  keep_monthly: number | null;
  keep_yearly: number | null;
}

export interface PBSStatus {
  connected: boolean;
  datastore: string;
  verify_ssl: boolean;
  message: string;
  last_sync_at: string | null;
  sync_running: boolean;
  last_sync_error: string | null;
}

export interface PBSSyncSummary {
  matched_vms: number;
  matched_cts: number;
  total_snapshots_seen: number;
  already_running: boolean;
}

export interface PBSInventoryItem {
  vm_id: number;
  name: string;
  vm_type: VmType;
  last_backup_at: string | null;
  protected: boolean;
}

export interface AgentStatus {
  connected: boolean;
  hostname: string | null;
  last_heartbeat_at: string | null;
  last_report_at: string | null;
  status: "connected" | "degraded" | "disconnected";
  stale_after_minutes: number;
  last_seen_age_seconds: number | null;
}

export interface DiskPlanningSummary {
  disk_id: number;
  serial_number: string;
  display_name: string;
  trusted: boolean;
  available_capacity_gb: number;
  total_planned_gb: number;
  planned_vm_count: number;
  unplanned_vm_count: number;
  fits_all: boolean;
}

export interface UnplannedAsset {
  vm_id: number;
  name: string;
  vm_type: VmType;
  size_gb: number;
  critical: boolean;
}

export interface PlanningOverview {
  trusted_disk_count: number;
  plannable_vm_count: number;
  planned_vm_count: number;
  planning_coverage_percent: number;
}

export interface ExternalBackupPreview {
  target_path: string;
  /** API mode: the disk's own removable datastore (B48). */
  target_datastore?: string | null;
  mode: ExternalBackupMode;
  preserves_existing_data: boolean;
  loop_image_size_gb: number | null;
  loop_image_size_warning: boolean;
}

/** What Proxmox does not save of a machine: "Backup" option off, folder or device of the host. */
export interface ExcludedVolume {
  volume: string;
  path: string;
  reason: "no_backup" | "bind_mount" | "device";
}

/** Direct mode (Phase 8.4): the copy of one machine by vzdump, in a run. */
export interface MachineCopy {
  group: string;
  name: string | null;
  status: "waiting" | "running" | "done" | "failed" | "cancelled" | "interrupted" | "skipped";
  started_at: string | null;
  finished_at: string | null;
  size_bytes: number | null;
  written_bytes: number | null;
  /** VM only: vzdump gives no percentage for a container. */
  percent: number | null;
  speed: string | null;
  /** Why it was not copied (t.direct.machine). */
  code: string | null;
  reason: string | null;
  /** Read back from the disk (t.direct.verify). Null: never. */
  verify_result: "ok" | "damaged" | "read_error" | "unverified" | null;
  verify_code: string | null;
  verified_at: string | null;
  excluded: ExcludedVolume[];
}

/** A backup that can be restored (GET /restores/copies). */
export interface RestoreCopy {
  copy: string;
  guest: string;
  name: string | null;
  at: string | null;
  /** Null for a copy on an external disk, in PBS mode. */
  size_bytes: number | null;
  /** Made in Proxmox, not by PBO. */
  foreign: boolean;
  verified: "ok" | "damaged" | "read_error" | null;
  verified_at: string | null;
  /** False in PBS mode for a copy on an external disk: shown, restored by hand. */
  restorable: boolean;
  /** PBS mode: the datastore that holds it. */
  datastore?: string | null;
  /** Null: in the main PBS datastore, no disk. */
  disk_id: number | null;
  disk_name: string | null;
  connected: boolean;
  mounted: boolean;
  /** The machine is still in Proxmox. */
  exists: boolean;
}

export interface RestoreIssue {
  code: string;
  message: string;
  command?: string;
  storage?: string;
  storages?: string;
  needed_bytes?: number;
  free_bytes?: number;
  privileges?: string;
  devices?: string;
  /** pbs_storage_missing: what to type in Proxmox. */
  server?: string;
  port?: number;
  datastore?: string;
  fingerprint?: string;
}

/** What a restore would do (POST /restores/preview, restore_plan.examine). */
export interface RestorePreview {
  copy: string;
  guest: string | null;
  name: string | null;
  at: string | null;
  size_bytes: number | null;
  foreign: boolean;
  verified: RestoreCopy["verified"];
  /** The configuration is inside the backup: the disk must be mounted first. */
  needs_mount: boolean;
  replace: boolean;
  vmid: string | null;
  next_vmid: string | null;
  original: { vmid: string; name: string | null; running: boolean; same_type: boolean; here: boolean } | null;
  unique: boolean;
  storage: string | null;
  original_storages: string[];
  original_available: boolean;
  storages: { id: string; type: string | null; free_bytes: number; total_bytes: number }[];
  targets: { id: string; needed_bytes: number; free_bytes: number }[];
  not_restored: { volume: string; path: string; reason: string }[];
  current_name: string | null;
  snapshots: string[];
  missing: { volume: string; path: string; reason: string }[];
  reasons: RestoreIssue[];
  warnings: RestoreIssue[];
}

/** The restore of a run (direct_restore.public). */
export interface Restoration {
  copy_name: string;
  guest: string;
  target: string;
  name: string | null;
  replace: boolean;
  unique: boolean;
  status: string;
  percent: number | null;
  speed: string | null;
  written_bytes: number | null;
  size_bytes: number | null;
  /** What is left after a failure (t.restore.outcome). */
  outcome: string | null;
  commands: string[];
  clean_pending: boolean;
  code: string | null;
  reason: string | null;
  url: string | null;
}

export interface ExternalBackupRun {
  id: number;
  /** Null: a restore from the PBS datastore. */
  disk_id: number | null;
  disk_name: string | null;
  status: BackupRunStatus;
  started_at: string;
  finished_at: string | null;
  target_path: string;
  datastore_name: string;
  message: string | null;
  stdout_log: string | null;
  stderr_log: string | null;
  command_summary: string | null;
  execution_cwd: string | null;
  return_code: number | null;
  current_step: string | null;
  progress_message: string | null;
  last_log_at: string | null;
  progress_percent: number | null;
  total_groups: number | null;
  completed_groups: number | null;
  current_group: string | null;
  current_snapshot: string | null;
  current_archive: string | null;
  downloaded_bytes: number | null;
  current_speed: string | null;
  last_progress_at: string | null;
  warning_messages: string[] | null;
  failed_groups: Array<{ group: string; reason: string }> | null;
  pbs_sync_job_id: string | null;
  pbs_remote_id: string | null;
  pbs_task_upid: string | null;
  elapsed_seconds: number | null;
  auto_eject_after_success: boolean;
  /** "backup" | "eject" | "verify" (API run_log.run_kind). */
  kind?: "backup" | "eject" | "verify" | "repair" | "restore";
  /** Phase 5f: PBS verify after the sync; verify-only run. */
  verify_after_backup?: boolean | null;
  verify_only?: boolean | null;
  repair?: boolean | null;
  /** "main → pbo-pbotesta" (eject runs only know the target). */
  source_datastore?: string | null;
  target_datastore?: string | null;
  /** The running PBS task can be stopped (API mode). */
  cancellable?: boolean;
  cancel_requested?: boolean;
  /** Direct mode, single run only. */
  machines?: MachineCopy[] | null;
  restoration?: Restoration | null;
  mode: ExternalBackupMode;
  created_at: string;
}

export interface ComponentVersion {
  ok?: boolean;
  component?: string;
  agent_version?: string;
  package_version?: string;
  git_sha?: string | null;
  started_at?: string | null;
  installed_path?: string | null;
  python_executable?: string | null;
  protocol_version?: string | null;
  capabilities?: string[];
  routes?: string[];
  message?: string;
}

export interface SystemVersion {
  /** "api": PBS through its REST API (no PBS agent), "agent": legacy PBS agent. */
  pbs_mode?: "api" | "agent";
  backup_mode?: "pbs" | "direct";
  api: ComponentVersion;
  web: ComponentVersion;
  proxmox_agent: ComponentVersion;
  pbs_agent: ComponentVersion;
}

export interface AutoSyncResult {
  enabled: boolean;
  proxmox_triggered: boolean;
  pbs_triggered: boolean;
}





export type ScheduledBackupRecurrenceType = "once" | "daily" | "weekly" | "monthly";
export type ScheduledBackupStartMode = "auto_on_disk_detected" | "manual_confirmation";
export type ScheduledBackupRunStatus =
  | "pending"
  | "waiting_for_disk"
  | "waiting_for_confirmation"
  | "waiting_for_external_backup"
  | "running"
  | "success"
  | "failure"
  | "missed"
  | "cancelled";

export interface ScheduledBackupRun {
  id: number;
  event_id: number;
  event_title: string | null;
  disk_serial: string | null;
  scheduled_for: string;
  window_starts_at: string;
  window_ends_at: string;
  status: ScheduledBackupRunStatus;
  disk_seen_at: string | null;
  reminder_sent_at: string | null;
  backup_run_id: number | null;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
}

export interface ScheduledBackupEvent {
  id: number;
  title: string;
  enabled: boolean;
  disk_serial: string;
  disk_label_or_model: string | null;
  datastore: string;
  recurrence_type: ScheduledBackupRecurrenceType;
  recurrence_config: Record<string, unknown> | null;
  timezone: string;
  window_starts_at: string;
  window_duration_minutes: number;
  notify_before_minutes: number;
  start_mode: ScheduledBackupStartMode;
  auto_eject_after_success: boolean;
  /** Rotation (Phase 6): disks used in turn, first = disk_serial. */
  rotation_disk_serials?: string[] | null;
  /** VM/CT copied ("vm/100"); empty = the whole datastore. */
  vm_groups?: string[] | null;
  /** Phase 5f: PBS verify of the copied snapshots after the sync. */
  verify_after_backup?: boolean | null;
  last_status: string | null;
  last_triggered_at: string | null;
  last_completed_at: string | null;
  next_occurrence_at: string | null;
  /** The disk expected at `next_occurrence_at` (rotation, skipped dates included). */
  next_disk_serial: string | null;
  /** The next date of each disk of the planning, the soonest first. */
  upcoming_disks: { disk_serial: string; scheduled_for: string }[];
  /** What "Skip the next occurrence" cancels: the one waiting now, else the next. */
  skip_occurrence_at?: string | null;
  last_backup_run_id?: number | null;
  active_run: ScheduledBackupRun | null;
  created_at: string;
  updated_at: string;
}

export type ScheduledBackupEventPayload = Omit<
  ScheduledBackupEvent,
  | "id"
  | "last_status"
  | "last_triggered_at"
  | "last_completed_at"
  | "next_occurrence_at"
  | "next_disk_serial"
  | "upcoming_disks"
  | "skip_occurrence_at"
  | "last_backup_run_id"
  | "active_run"
  | "created_at"
  | "updated_at"
>;
