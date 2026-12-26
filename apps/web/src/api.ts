import type {
  AgentStatus,
  AssetIgnore,
  AutoSyncResult,
  BackupRun,
  DiskPlanningSummary,
  ExternalBackupPreview,
  ExternalBackupRun,
  ExcludedVolume,
  ExternalDisk,
  RestoreCopy,
  RestorePreview,
  ScheduledBackupEvent,
  ScheduledBackupEventPayload,
  ScheduledBackupRun,
  Overview,
  PBSInventoryItem,
  PBSStatus,
  PBSSyncSummary,
  ProxmoxStatus,
  ProxmoxBackupJob,
  ProxmoxBackupJobFormValues,
  ProxmoxSyncSummary,
  PlanningOverview,
  SystemVersion,
  UnplannedAsset,
  VirtualMachine,
  DiskColor,
  DiskRetention,
  DirectInspection,
} from "./types";
import type { UpdatesOverview } from "./views/updates/updateModel";

import { connectionLost, isGatewayError } from "./connection";
import { AUTH_EXPIRED_EVENT } from "./session";
import { ApiError, NETWORK_ERROR, SERVER_ERROR, SESSION_EXPIRED } from "./notices";

const API_BASE_PATH = "/api/v1";

/** The account's UI language: also the language of PBO's notifications (B55). */
export function updateAccountLanguage(language: "en" | "fr") {
  return request<{ username: string; language: string | null }>("/auth/me/preferences", { method: "PUT", body: JSON.stringify({ language }) });
}

function networkError(): ApiError {
  connectionLost();
  return new ApiError("PBO does not answer.", 0, NETWORK_ERROR);
}

function serverError(status: number): ApiError {
  return new ApiError("PBO met an internal error.", status, SERVER_ERROR);
}

/** fetch(), with the two failures every request shares turned into coded errors:
 *  no answer (B60) and session expired (App goes back to the login page). */
async function send(path: string, init: RequestInit): Promise<Response> {
  let response: Response;
  try {
    // The session is an HttpOnly cookie sent automatically on same-origin requests.
    response = await fetch(`${API_BASE_PATH}${path}`, { ...init, credentials: "same-origin" });
  } catch {
    throw networkError();
  }
  // The API's own 502-504 are JSON; a reverse proxy's are not.
  if (isGatewayError(response.status) && !response.headers.get("content-type")?.includes("json")) throw networkError();
  if (response.status === 401) {
    window.dispatchEvent(new CustomEvent(AUTH_EXPIRED_EVENT));
    throw new ApiError("Session expired. Please log in again.", 401, SESSION_EXPIRED);
  }
  return response;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init?.headers as Record<string, string> ?? {}),
  };

  const response = await send(path, { ...init, headers });

  if (!response.ok) {
    const body = await response.text();
    let parsedDetail: string | undefined;
    let code: string | undefined;
    let details: Record<string, unknown> | undefined;
    try {
      const parsed = JSON.parse(body) as {
        detail?: string | { message?: string; code?: string } | { loc?: (string | number)[]; msg?: string }[];
      };
      if (parsed.detail && typeof parsed.detail === "object" && !Array.isArray(parsed.detail)) {
        code = parsed.detail.code;
        details = parsed.detail as Record<string, unknown>;
      }
      if (Array.isArray(parsed.detail)) {
        // FastAPI request-validation errors: render "field.path: message" lines.
        parsedDetail = parsed.detail
          .map((item) => `${(item.loc ?? []).filter((part) => part !== "body").join(".")}: ${item.msg ?? ""}`)
          .join("\n");
      } else {
        parsedDetail = typeof parsed.detail === "string" ? parsed.detail : parsed.detail?.message;
      }
    } catch {
      parsedDetail = undefined;
    }
    if (response.status >= 500 && !parsedDetail && !code) throw serverError(response.status);
    throw new ApiError(parsedDetail || body || `Request failed with status ${response.status}`, response.status, code, details);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export function getOverview() {
  return request<Overview>("/overview");
}

/** PVE_API_URL (not a secret): "Open in Proxmox" builds the web UI link from it. */
export async function getProxmoxApiUrl(): Promise<string | null> {
  const items = await request<{ key: string; value: unknown }[]>("/settings?group=proxmox");
  const value = items.find((item) => item.key === "PVE_API_URL")?.value;
  return typeof value === "string" && value ? value : null;
}

export function getVMs() {
  return request<VirtualMachine[]>("/vms");
}

export function updateAssetIgnore(
  source: string,
  node: string,
  vmid: string,
  payload: { ignored: boolean; reason?: string | null },
) {
  return request<AssetIgnore>(
    `/assets/${encodeURIComponent(source)}/${encodeURIComponent(node || "-")}/${encodeURIComponent(vmid)}/ignore`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function getPreferredDisks() {
  return request<ExternalDisk[]>("/disks/preferred");
}

export function getBackupRuns() {
  return request<BackupRun[]>("/backup-runs");
}

export function getProxmoxStatus() {
  return request<ProxmoxStatus>("/integrations/proxmox/status");
}

export function syncProxmoxInventory() {
  return request<ProxmoxSyncSummary>("/integrations/proxmox/sync", {
    method: "POST",
  });
}

export function getProxmoxInventory() {
  return request<VirtualMachine[]>("/integrations/proxmox/inventory");
}

export function getProxmoxBackupJobs() {
  return request<ProxmoxBackupJob[]>("/proxmox/backup-jobs");
}

export function updateProxmoxBackupJobSelection(jobId: string, selectedVmids: number[]) {
  return request<ProxmoxBackupJob>(`/proxmox/backup-jobs/${encodeURIComponent(jobId)}/selection`, {
    method: "PATCH",
    body: JSON.stringify({ selected_vmids: selectedVmids }),
  });
}

export function createProxmoxBackupJob(payload: ProxmoxBackupJobFormValues) {
  return request<ProxmoxBackupJob>("/proxmox/backup-jobs", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function replaceProxmoxBackupJob(jobId: string, payload: ProxmoxBackupJobFormValues) {
  return request<ProxmoxBackupJob>(`/proxmox/backup-jobs/${encodeURIComponent(jobId)}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

/** "Run now" (Phase 5h.1): vzdump with the job's parameters, like PVE's button. */
export function runProxmoxJobNow(jobId: string) {
  return request<{ job_id: string; node: string; upid: string }>(`/proxmox/backup-jobs/${encodeURIComponent(jobId)}/run`, { method: "POST" });
}

export function getProxmoxTask(node: string, upid: string) {
  return request<{ node: string; upid: string; running: boolean; ok: boolean | null; exitstatus: string | null }>(
    `/proxmox/tasks/${encodeURIComponent(node)}/${encodeURIComponent(upid)}`,
  );
}

export function deleteProxmoxBackupJob(jobId: string) {
  return request<void>(`/proxmox/backup-jobs/${encodeURIComponent(jobId)}`, {
    method: "DELETE",
  });
}

export function getPBSStatus() {
  return request<PBSStatus>("/integrations/pbs/status");
}

export function syncPBSInventory() {
  return request<PBSSyncSummary>("/integrations/pbs/sync", {
    method: "POST",
  });
}

export function getPBSInventory() {
  return request<PBSInventoryItem[]>("/integrations/pbs/inventory");
}

export function getAgentStatus() {
  return request<AgentStatus>("/agent/status");
}

export function getPlanningDisks() {
  return request<DiskPlanningSummary[]>("/planning/disks");
}

export function getPlanningOverview() {
  return request<PlanningOverview>("/planning/overview");
}

export function getScheduledBackupEvents() {
  return request<ScheduledBackupEvent[]>("/planning/events");
}

export function createScheduledBackupEvent(payload: ScheduledBackupEventPayload) {
  return request<ScheduledBackupEvent>("/planning/events", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateScheduledBackupEvent(eventId: number, payload: Partial<ScheduledBackupEventPayload>) {
  return request<ScheduledBackupEvent>(`/planning/events/${eventId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function deleteScheduledBackupEvent(eventId: number) {
  return request<void>(`/planning/events/${eventId}`, { method: "DELETE" });
}

export function getScheduledBackupRuns() {
  return request<ScheduledBackupRun[]>("/planning/runs");
}

export function runScheduledBackupNow(eventId: number) {
  return request<ScheduledBackupRun>(`/planning/events/${eventId}/run-now`, { method: "POST" });
}

/** Cancels ONE occurrence (`skip_occurrence_at`), refused when it is no longer the next one. */
export function skipScheduledOccurrence(eventId: number, scheduledFor: string) {
  return request<ScheduledBackupEvent>(`/planning/events/${eventId}/skip`, { method: "POST", body: JSON.stringify({ scheduled_for: scheduledFor }) });
}

export function confirmScheduledBackupRun(runId: number) {
  return request<ScheduledBackupRun>(`/planning/runs/${runId}/confirm`, { method: "POST" });
}

export function cancelScheduledBackupRun(runId: number) {
  return request<ScheduledBackupRun>(`/planning/runs/${runId}/cancel`, { method: "POST" });
}

export function getUnplannedAssets() {
  return request<UnplannedAsset[]>("/planning/unplanned-assets");
}




export function getExternalBackupPreview(diskId: number) {
  return request<ExternalBackupPreview>(`/external-backups/preview/${diskId}`);
}

export interface BackupLaunchOptions {
  verifyAfterBackup?: boolean;
  /** Back up on a disk SMART reports as failing (explicit confirmation). */
  smartOverride?: boolean;
  /** Only these machines ("vm/100", "ct/101"); none = all of them. */
  vmGroups?: string[];
}

export function runExternalBackup(diskId: number, autoEjectAfterSuccess = false, options: BackupLaunchOptions = {}) {
  return request<ExternalBackupRun>("/external-backups/run", {
    method: "POST",
    body: JSON.stringify({
      disk_id: diskId,
      confirmation: true,
      auto_eject_after_success: autoEjectAfterSuccess,
      verify_after_backup: Boolean(options.verifyAfterBackup),
      smart_override: Boolean(options.smartOverride),
      ...(options.vmGroups ? { vm_groups: options.vmGroups } : {}),
    }),
  });
}

export function getExternalBackupRuns() {
  return request<ExternalBackupRun[]>("/external-backups/runs");
}

export function getExternalBackupRun(runId: number) {
  return request<ExternalBackupRun>(`/external-backups/runs/${runId}`);
}

export interface RunJournalEntry {
  at: string | null;
  step: string | null;
  source: "pbo" | "pbs" | "proxmox";
  level: "info" | "ok" | "warn" | "err";
  code: string | null;
  params: Record<string, string>;
  text: string;
  count: number;
}

export interface RunJournal {
  run_id: number;
  entries: RunJournalEntry[];
  summary: {
    text: string;
    transferred_bytes: number | null;
    rate_bytes_per_second: number | null;
    no_new_data: boolean;
    /** B37: versions copied (PBS "sync snapshot" lines), apart from the bytes transferred. */
    versions_copied?: number | null;
    /** Direct mode: machines copied, out of how many, and how long it took. */
    machines?: number;
    machines_total?: number;
    seconds?: number;
  } | null;
  source_datastore: string | null;
  target_datastore: string | null;
  /** PBO's time zone: every time of the exported journal is written in it. */
  timezone?: string | null;
}

/** Readable journal (progress lines removed, duplicates collapsed, coded PBO messages). */
export function getRunJournal(runId: number) {
  return request<RunJournal>(`/external-backups/runs/${runId}/log`);
}

export function cancelExternalBackupRun(runId: number) {
  return request<{ run_id: number; cancel_requested: boolean }>(`/external-backups/runs/${runId}/cancel`, { method: "POST" });
}

export function cleanupExternalBackupRuns(keepLast = 10) {
  return request<{ deleted: number; keep_last: number }>(
    `/external-backups/runs/cleanup?keep_last=${keepLast}`,
    { method: "DELETE" },
  );
}

export function cleanupBackupRuns(keepLast = 10) {
  return request<{ deleted: number; keep_last: number }>(
    `/backup-runs/cleanup?keep_last=${keepLast}`,
    { method: "DELETE" },
  );
}

export function ejectExternalDisk(diskId: number) {
  return request<ExternalDisk>(`/disks/${diskId}/eject`, { method: "POST" });
}

export function getSystemVersion() {
  return request<SystemVersion>("/system/version");
}

export function triggerAutoSync() {
  return request<AutoSyncResult>("/system/auto-sync", { method: "POST" });
}

// --- Agents (one-line install) ----------------------------------------------------

export interface AgentPairing {
  code: string;
  expires_at: string;
  // Run in order on the Proxmox host: download, then run.
  install_commands: string[];
  app_url: string;
  app_fingerprint: string | null;
}

export interface RegisteredAgent {
  id: number;
  role: "host" | "pbs";
  hostname: string;
  base_url: string;
  fingerprint: string;
  created_at: string;
  last_seen_at: string | null;
  revoked_at: string | null;
  active: boolean;
}

// --- Agent self-update (Phase 5g) ------------------------------------------------

export type AgentUpdateState = "up_to_date" | "outdated" | "updating" | "failed" | "too_old" | "unknown";

export interface AgentUpdateRow {
  id: number;
  agent_id: number | null;
  role: string;
  trigger: "auto" | "manual" | "update_command";
  status: "running" | "success" | "up_to_date" | "rolled_back" | "failed" | "too_old" | "busy";
  code: string | null;
  message: string | null;
  from_build: string | null;
  to_build: string;
  from_version: string | null;
  to_version: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface AgentUpdatesOverview {
  auto_update: boolean;
  shipped: { version: string; build_id: string } | null;
  agents: {
    id: number;
    role: string;
    hostname: string;
    version: string | null;
    build_id: string | null;
    version_seen_at: string | null;
    state: AgentUpdateState;
  }[];
  history: AgentUpdateRow[];
}

export function getAgentUpdates() {
  return request<AgentUpdatesOverview>("/agents/updates");
}

export function updateAgentNow(agentId: number) {
  return request<{ id: number; status: string }>(`/agents/${agentId}/update`, { method: "POST" });
}

/** Settings › Agents and disks: AUTO_UPDATE_AGENTS (agents) and MIN_DISK_SIZE_GIB (general). */


export interface ReadinessReason {
  code: string;
  message: string;
  [key: string]: unknown;
}

export interface SpaceEstimate {
  needed_bytes: number;
  free_bytes: number | null;
  new_snapshots: number;
  new_groups: number;
  known: boolean;
  /** B48: false = the disk's contents were never read (no estimate shown). */
  contents_known?: boolean;
  sufficient: boolean | null;
  /** Direct mode: per machine; `maximum` = never copied, counted for the whole size of its disks. */
  machines?: { group: string; name: string | null; bytes: number; maximum: boolean; excluded: ExcludedVolume[] }[];
}

export interface ExternalBackupReadiness {
  disk_id: number;
  ready: boolean;
  /** null in direct mode. */
  pbs_mode: string | null;
  reasons: ReadinessReason[];
  /** Phase 5f: non-blocking (USB 2.0, SMART to watch, verify recommended). */
  warnings?: ReadinessReason[];
  estimate?: SpaceEstimate | null;
  smart_status?: string | null;
}

export function getExternalBackupReadiness(diskId: number) {
  return request<ExternalBackupReadiness>(`/external-backups/readiness/${diskId}`);
}

export function getRegisteredAgents() {
  return request<RegisteredAgent[]>("/agents");
}

export function revokeRegisteredAgent(agentId: number) {
  return request<RegisteredAgent>(`/agents/${agentId}`, { method: "DELETE" });
}

// --- Disks page (Phase 5b) -------------------------------------------------------

export type DiskDecision = "approve" | "approve_anyway" | "ignore" | "reject" | "hide" | "clear";

export function decideDisk(diskId: number, decision: DiskDecision, confirmName?: string) {
  return request<ExternalDisk>(`/disks/${diskId}/decision`, {
    method: "POST",
    body: JSON.stringify({ decision, confirm_name: confirmName ?? null }),
  });
}

/** B49: an ejected disk brought back without unplugging it (USB re-enumeration by the host agent). */
export function reactivateDisk(diskId: number) {
  return request<ExternalDisk>(`/disks/${diskId}/reactivate`, { method: "POST" });
}

export function rescanDisks() {
  return request<{ status: string }>("/disks/rescan", { method: "POST" });
}

// --- Planning calendar, iCal export, activity (Phase 6) ------------------------------

export interface AgendaResponse {
  items: import("./views/planning/calendarModel").AgendaItem[];
  timezone: string | null;
  proxmox_unsupported: string[];
  proxmox_error: string | null;
}

export function getAgenda(start: Date, end: Date, proxmox: boolean) {
  const params = new URLSearchParams({ start: start.toISOString(), end: end.toISOString(), proxmox: String(proxmox) });
  return request<AgendaResponse>(`/planning/agenda?${params.toString()}`);
}

export interface CalendarFeed {
  enabled: boolean;
  url: string | null;
}

export function getCalendarFeed() {
  return request<CalendarFeed>("/calendar");
}

export function regenerateCalendarFeed() {
  return request<CalendarFeed>("/calendar/token", { method: "POST" });
}

export interface ActivityItem {
  id: string;
  type: "backup" | "eject" | "detection" | "planning" | "update";
  status: string;
  at: string;
  finished_at: string | null;
  duration_seconds: number | null;
  disk_id: number | null;
  disk_label: string | null;
  run_id: number | null;
  planning_run_id?: number | null;
  event_title?: string | null;
  planned: boolean;
  auto_eject: boolean;
  step: string | null;
  progress_percent: number | null;
  transferred_bytes: number | null;
  no_new_data: boolean;
  versions_copied?: number | null;
  /** Updates of PBO. */
  from_version?: string;
  to_version?: string | null;
  message: string | null;
}

export function getActivityFeed(days = 90) {
  return request<ActivityItem[]>(`/activity-events/feed?days=${days}`);
}

// --- Integrations page (Phase 6b) ----------------------------------------------------

export type IntegrationKey = "pve" | "pbs" | "agent";

export interface IntegrationHealth {
  key: IntegrationKey;
  configured: boolean;
  ok: boolean;
  code: "not_configured" | "unreachable" | null;
  url: string | null;
  fingerprint: string | null;
  node: string | null;
  version: string | null;
  latency_ms: number | null;
  last_sync_at: string | null;
  last_sync_error: string | null;
  message: string | null;
}

export function getIntegrationsHealth() {
  return request<IntegrationHealth[]>("/integrations/health");
}

export function testIntegration(key: IntegrationKey) {
  return request<IntegrationHealth>(`/integrations/${key}/test`, { method: "POST" });
}

export function deleteRevokedAgents() {
  return request<{ deleted: number }>("/agents/revoked", { method: "DELETE" });
}

// --- Datastores managed by the app (Phase 6c) --------------------------------------

export interface SourceDatastore {
  name: string;
  total: number | null;
  used: number | null;
  removable: boolean;
}

export function getDatastores() {
  return request<{ items: SourceDatastore[]; current: string; error: string | null }>("/datastores");
}

export interface DiskDatastoreState {
  state: "ok" | "config_missing" | "conflict";
  datastore: string;
  recoverable?: boolean;
  comment?: string | null;
}

export interface DatastoreHealth {
  checked: boolean;
  checked_at?: string;
  error?: string | null;
  datastores: string[];
  source: { name: string; state: "ok" | "missing" | "unknown" } | null;
  disks: Record<string, DiskDatastoreState>;
  blocked_events: number[];
}

export function getDatastoreHealth() {
  return request<DatastoreHealth>("/datastores/health");
}

export function chooseSourceDatastore(name: string) {
  return request<DatastoreHealth>("/datastores/source", { method: "PUT", body: JSON.stringify({ name }) });
}

// --- Phase 5f: disk sheet and guards ------------------------------------------------

export type DiskAlertCode =
  | "usage_critical"
  | "usage_warning"
  | "smart_danger"
  | "smart_warning"
  | "verify_recommended"
  | "usb2_slow"
  | "rotation_stale"
  | "pbs_config_recoverable"
  | "pbs_config_missing"
  | "pbs_conflict"
  | "verify_failed"
  | "verify_required"
  | "damaged_versions";

export interface DiskAlert {
  disk_id: number;
  disk_name: string;
  code: DiskAlertCode;
  level: "warning" | "danger";
  params: Record<string, unknown>;
}

export function getDiskAlerts() {
  return request<DiskAlert[]>("/disks/alerts");
}

export interface DiskContentItem {
  group: string;
  type: "vm" | "ct" | "host";
  id: string;
  name: string | null;
  versions: number;
  oldest: string;
  newest: string;
  size_bytes: number | null;
  /** Direct mode: how many of the versions PBO did not create. */
  foreign?: number;
  /** Direct mode: how many cannot be used. */
  damaged?: number;
}

export interface DiskContents {
  disk_id: number;
  cached_at: string | null;
  items: DiskContentItem[];
  total_versions: number;
}

export function getDiskContents(diskId: number) {
  return request<DiskContents>(`/disks/${diskId}/contents`);
}

export function refreshDiskContents(diskId: number) {
  return request<DiskContents>(`/disks/${diskId}/contents/refresh`, { method: "POST" });
}

export interface RetentionPreview {
  deleted: number;
  groups: { group: string; kept: number; deleted: number }[];
}

/** Direct mode: what the next backup would delete with this setting. */
export function previewDiskRetention(diskId: number, retention: DiskRetention) {
  return request<RetentionPreview>(`/disks/${diskId}/retention/preview`, { method: "POST", body: JSON.stringify({ retention }) });
}

/** Direct mode: one damaged backup, chosen by the operator. */
export function deleteDamagedCopy(diskId: number, copyId: number) {
  return request<ExternalDisk>(`/disks/${diskId}/copies/${copyId}`, { method: "DELETE" });
}

export interface DiskProfilePatch {
  display_name?: string;
  color?: DiskColor | null;
  location_note?: string | null;
  retention?: DiskRetention;
}

export function updateDiskProfile(diskId: number, payload: DiskProfilePatch) {
  return request<ExternalDisk>(`/disks/${diskId}`, { method: "PATCH", body: JSON.stringify(payload) });
}

export function diskPhotoUrl(disk: Pick<ExternalDisk, "id" | "photo_version">): string | null {
  return disk.photo_version ? `${API_BASE_PATH}/disks/${disk.id}/photo?v=${encodeURIComponent(disk.photo_version)}` : null;
}

export async function uploadDiskPhoto(diskId: number, file: File): Promise<ExternalDisk> {
  // multipart: no JSON Content-Type (the browser sets the boundary).
  const body = new FormData();
  body.append("file", file);
  const response = await send(`/disks/${diskId}/photo`, { method: "PUT", body });
  if (!response.ok) {
    let code: string | undefined;
    let message = "";
    try {
      const parsed = (await response.json()) as { detail?: { code?: string; message?: string } | string };
      if (parsed.detail && typeof parsed.detail === "object") {
        code = parsed.detail.code;
        message = parsed.detail.message ?? "";
      } else if (typeof parsed.detail === "string") message = parsed.detail;
    } catch {
      // keep the generic message
    }
    if (response.status >= 500 && !message && !code) throw serverError(response.status);
    throw new ApiError(message || `Request failed with status ${response.status}`, response.status, code);
  }
  return (await response.json()) as ExternalDisk;
}

export function deleteDiskPhoto(diskId: number) {
  return request<ExternalDisk>(`/disks/${diskId}/photo`, { method: "DELETE" });
}

export function startDiskVerify(diskId: number, autoEject = false) {
  return request<{ run_id: number; status: string }>(`/disks/${diskId}/verify`, {
    method: "POST",
    body: JSON.stringify({ confirmation: true, auto_eject_after_success: autoEject }),
  });
}

/** Every backup that can be restored, on every disk, also the unplugged ones. */
export function getRestoreCopies() {
  return request<RestoreCopy[]>("/restores/copies");
}

export interface RestoreChoice {
  /** Null: in the main PBS datastore. */
  disk_id: number | null;
  copy: string;
  replace: boolean;
  vmid: string | null;
  storage: string | null;
}

export function previewRestore(choice: RestoreChoice) {
  return request<RestorePreview>("/restores/preview", { method: "POST", body: JSON.stringify(choice) });
}

export function startRestore(choice: RestoreChoice & { confirm_name: string | null; snapshots: string[]; auto_eject_after_success: boolean }) {
  return request<{ run_id: number; status: string }>("/restores", { method: "POST", body: JSON.stringify({ ...choice, confirmation: true }) });
}

export function repairDisk(diskId: number, confirmLost = false) {
  return request<{ run_id: number; status: string }>(`/disks/${diskId}/repair`, {
    method: "POST",
    body: JSON.stringify({ confirmation: true, confirm_lost: confirmLost }),
  });
}

export function dismissDiskVerify(diskId: number) {
  return request<ExternalDisk>(`/disks/${diskId}/verify/dismiss`, { method: "POST" });
}

export interface SettingItem {
  key: string;
  value: unknown;
}

/** Forgotten-rotation reminder (ROTATION_STALE_DAYS, all disks). */
export async function getRotationStaleDays(): Promise<number> {
  const items = await request<SettingItem[]>("/settings?group=backups");
  const value = items.find((item) => item.key === "ROTATION_STALE_DAYS")?.value;
  return typeof value === "number" ? value : 30;
}

export function setRotationStaleDays(days: number) {
  return request<SettingItem[]>("/settings", { method: "PATCH", body: JSON.stringify({ values: { ROTATION_STALE_DAYS: days } }) });
}

// --- Notifications (Phase 5j: Apprise channels) -------------------------------------------

export type NotificationKind = "ntfy" | "gotify" | "discord" | "telegram" | "email" | "webhook" | "apprise";
export type NotificationLevel = "info" | "warning" | "error";

export interface NotificationChannel {
  id: number;
  name: string;
  kind: NotificationKind;
  enabled: boolean;
  config: Record<string, unknown>;
  /** Names of the secrets stored for this channel; their values are never returned. */
  secrets_set: string[];
  events: string[];
  min_level: NotificationLevel;
  quiet_start: string | null;
  quiet_end: string | null;
  digest: boolean;
  digest_time: string;
}

/** Create / update / test body. `secrets`: a string replaces, null clears, absent keeps. */
export interface NotificationChannelInput {
  channel_id?: number;
  name: string;
  kind: NotificationKind;
  enabled: boolean;
  config: Record<string, unknown>;
  secrets: Record<string, string | null>;
  events: string[];
  min_level: NotificationLevel;
  quiet_start: string | null;
  quiet_end: string | null;
  digest: boolean;
  digest_time: string;
}

export interface NotificationCatalog {
  events: { key: string; group: string; level: NotificationLevel }[];
  groups: string[];
  levels: NotificationLevel[];
  kinds: Record<NotificationKind, { name: string; secret: boolean; required: boolean }[]>;
}

export interface NotificationDelivery {
  id: number;
  channel_id: number | null;
  channel_name: string;
  event: string;
  level: NotificationLevel;
  title: string;
  body: string;
  link: string | null;
  status: "pending" | "digest" | "sent" | "failed" | "cancelled";
  attempts: number;
  duplicates: number;
  next_attempt_at: string | null;
  last_error: string | null;
  created_at: string;
  sent_at: string | null;
}

export interface NotificationTestResult {
  ok: boolean;
  error: string | null;
}

export function getNotificationCatalog() {
  return request<NotificationCatalog>("/notifications/catalog");
}

export function getNotificationChannels() {
  return request<NotificationChannel[]>("/notifications/channels");
}

export function createNotificationChannel(payload: NotificationChannelInput) {
  return request<NotificationChannel>("/notifications/channels", { method: "POST", body: JSON.stringify(payload) });
}

export function updateNotificationChannel(id: number, payload: NotificationChannelInput) {
  return request<NotificationChannel>(`/notifications/channels/${id}`, { method: "PUT", body: JSON.stringify(payload) });
}

export function deleteNotificationChannel(id: number) {
  return request<void>(`/notifications/channels/${id}`, { method: "DELETE" });
}

export function testNotificationChannel(id: number) {
  return request<NotificationTestResult>(`/notifications/channels/${id}/test`, { method: "POST" });
}

/** "Send a test" from the form, before saving (reuses the stored secrets when editing). */
export function testNotificationDraft(payload: NotificationChannelInput) {
  return request<NotificationTestResult>("/notifications/test", { method: "POST", body: JSON.stringify(payload) });
}

export interface DeliveryPage {
  items: NotificationDelivery[];
  total: number;
  offset: number;
  limit: number;
}

/** The send journal: `query` = filters + page (views/notifications/notificationsModel.journalQuery). */
export function getNotificationDeliveries(query = "limit=25") {
  return request<DeliveryPage>(`/notifications/deliveries?${query}`);
}

// --- Inbox (B55) ------------------------------------------------------------------------------

export type InboxFilter = "all" | "unread" | "urgent";

export interface InboxItem {
  id: number;
  source: "event" | "toast";
  event: string;
  group: string;
  level: NotificationLevel;
  title: string;
  body: string;
  link: string | null;
  disk_id: number | null;
  count: number;
  read: boolean;
  created_at: string;
  updated_at: string;
}

export interface InboxCounts {
  unread: number;
  urgent_unread: number;
}

export function getInbox(filter: InboxFilter = "all", before?: number) {
  return request<InboxCounts & { items: InboxItem[]; has_more: boolean }>(`/inbox?filter=${filter}${before ? `&before=${before}` : ""}`);
}

export function getInboxCounts() {
  return request<InboxCounts>("/inbox/counts");
}

/** `ids` absent = mark everything as read. */
export function markInboxRead(ids?: number[]) {
  return request<InboxCounts>("/inbox/read", { method: "POST", body: JSON.stringify(ids ? { ids } : {}) });
}

export function recordInboxToast(toast: { level: "warning" | "error"; title: string; body?: string; link?: string; disk_id?: number }) {
  return request<InboxCounts>("/inbox/toasts", { method: "POST", body: JSON.stringify(toast) });
}

export function retryNotificationDelivery(id: number) {
  return request<NotificationDelivery>(`/notifications/deliveries/${id}/retry`, { method: "POST" });
}

// --- Settings (Phase 5j: sections saved one by one) ----------------------------------------

export function getSettingsGroups(groups: string[]) {
  const query = groups.map((group) => `group=${encodeURIComponent(group)}`).join("&");
  return request<SettingItem[]>(`/settings?${query}`);
}

export function patchSettings(values: Record<string, unknown>) {
  return request<SettingItem[]>("/settings", { method: "PATCH", body: JSON.stringify({ values }) });
}

export interface RetentionPreview {
  runs: number;
  logs: number;
  protected: number;
}

export function previewRetention(policy: { mode: string; days: number; keep_per_disk: number; log_detail_days: number }) {
  return request<RetentionPreview>("/settings/retention/preview", { method: "POST", body: JSON.stringify(policy) });
}

export interface AboutInfo {
  version: string;
  /** Chosen in the setup wizard, then final (not PBS_MODE). */
  backup_mode: "pbs" | "direct";
  latest: { version: string; url: string; published_at: string | null } | null;
  update_available: boolean | null;
  agent_build: { version: string; build_id: string } | null;
  agents: { role: string; hostname: string; version: string | null; build_id: string | null; up_to_date: boolean; last_seen_at: string | null }[];
  links: { repository: string; releases: string; docs: string };
  update_command: string;
}

// --- Updates of PBO (Phase 10) -------------------------------------------------------

export function getUpdates(refresh = false) {
  return request<UpdatesOverview>(`/system/updates${refresh ? "?refresh=true" : ""}`);
}

/** `whenIdle`: as soon as the operation in progress is over. */
export function requestUpdate(whenIdle: boolean) {
  return request<UpdatesOverview>("/system/updates", { method: "POST", body: JSON.stringify({ when_idle: whenIdle }) });
}

export function cancelUpdate() {
  return request<UpdatesOverview>("/system/updates/cancel", { method: "POST" });
}

export function ignoreUpdate(version: string) {
  return request<UpdatesOverview>("/system/updates/ignore", { method: "POST", body: JSON.stringify({ version }) });
}

export function markUpdateSeen() {
  return request<UpdatesOverview>("/system/updates/seen", { method: "POST" });
}

export async function getUpdateLog(): Promise<string> {
  const response = await send("/system/updates/log", {});
  if (!response.ok) throw serverError(response.status);
  return response.text();
}

export function getAbout(refresh = false) {
  return request<AboutInfo>(`/system/about${refresh ? "?refresh=true" : ""}`);
}

// --- BACKUP_MODE=direct (Phase 8.3) ---------------------------------------------
// Each action answers at once; its progress is `direct_disk.operation` of the disk.

export function inspectDirectDisk(diskId: number) {
  return request<DirectInspection>(`/disks/${diskId}/direct`);
}

/** `erase` = the content_id of what the operator agreed to lose. */
export function prepareDirectDisk(
  diskId: number,
  payload: { encrypt: boolean; recovery_key: string | null; erase: string | null; confirm_name: string | null },
) {
  return request<ExternalDisk>(`/disks/${diskId}/direct/prepare`, { method: "POST", body: JSON.stringify(payload) });
}

export function mountDirectDisk(diskId: number) {
  return request<ExternalDisk>(`/disks/${diskId}/direct/mount`, { method: "POST" });
}

export function replaceRecoveryKey(diskId: number, recoveryKey: string) {
  return request<ExternalDisk>(`/disks/${diskId}/direct/recovery-key`, { method: "POST", body: JSON.stringify({ recovery_key: recoveryKey }) });
}
