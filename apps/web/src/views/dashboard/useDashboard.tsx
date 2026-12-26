import { useState } from "react";

import { cancelScheduledBackupRun, confirmScheduledBackupRun, type DiskAlert } from "../../api";
import { useBackupMode } from "../../backupMode";
import type { Language, TranslationDictionary } from "../../i18n";
import { isCancelledRun, runTone } from "../../runs/runState";
import type { AgentStatus, ExternalBackupRun, ExternalDisk, Overview, ProxmoxBackupJob, ScheduledBackupEvent, ScheduledBackupRun, VirtualMachine } from "../../types";
import { useErrorToast, useToast } from "../../ui/toast";
import { useNow } from "../../ui/useNow";
import { useDiskState } from "../disks/DirectPanel";
import { runKind, type DiskUiStatus } from "../disks/diskModel";
import { alertValues } from "../disks/diskProfile";
import { fill, formatWhen } from "../format";
import {
  currentOrLastRun,
  dashboardState,
  integrations,
  lastSuccessAt,
  nextRotation,
  protectionSummary,
  recentRuns,
  rotationDisks,
  todoItems,
  type TodoItem,
} from "./dashboardModel";

export interface DashboardViewProps {
  overview: Overview;
  disks: ExternalDisk[];
  vms?: VirtualMachine[];
  runs: ExternalBackupRun[];
  events: ScheduledBackupEvent[];
  scheduledRuns: ScheduledBackupRun[];
  agentStatus: AgentStatus;
  pveConnected: boolean;
  pbsConnected: boolean;
  agentConfigured: boolean;
  language: Language;
  t: TranslationDictionary;
  now?: Date;
  /** Reload the app data after confirming / cancelling a planned run. */
  onChanged?: () => Promise<void> | void;
  /** Source datastore deleted on PBS (Phase 6c): "Choose another datastore". */
  missingDatastore?: string | null;
  /** Phase 5f: disk guards (GET /disks/alerts). */
  alerts?: DiskAlert[];
  /** For a style whose dashboard lists the machines: the same menu as in Resources. */
  machineActions?: { jobs: ProxmoxBackupJob[]; onIgnore: (vm: VirtualMachine, ignored: boolean) => Promise<void> | void; onJobSelection: (jobId: string, vmids: number[]) => Promise<void> | void };
}

/** One line of "To do": what it says and what its action does. */
export interface TodoLine {
  key: string;
  /** data-todo, for the tests and the bench. */
  name: string;
  act: "datastore" | "repair" | "confirm" | "link";
  item: TodoItem;
  label: string;
  /** Text of the link; the other actions have their own button. */
  action: string;
  diskId?: number;
  /** repair: the damaged versions the source no longer holds. */
  lost: string[];
}

/** Everything the dashboard says, whatever the style that arranges it. */
export function useDashboard(props: DashboardViewProps) {
  const { overview, disks, runs, language, t } = props;
  const text = t.dashboardV2;
  const now = useNow(props.now);
  const when = (iso: string | null) => formatWhen(iso, language, now, text);
  const mode = useBackupMode();
  const stateOf = useDiskState(t);
  const protection = protectionSummary(overview);
  const agentConnected = props.agentStatus.status === "connected";
  const todo = todoItems({
    disks,
    runs,
    scheduledRuns: props.scheduledRuns,
    agentConnected,
    agentConfigured: props.agentConfigured,
    now,
    missingDatastore: props.missingDatastore,
    alerts: props.alerts,
  });
  // B42: "Attention required" (orange) as long as something waits in "To do".
  const state = dashboardState(protection, todo.length);

  const todoLine = (item: TodoItem, index: number): TodoLine => {
    const base = { item, lost: [], action: "" };
    if (item.kind === "datastore_missing") {
      return { ...base, key: "datastore", name: item.kind, act: "datastore", label: fill(text.todoItem.datastore_missing, { name: item.label }), action: t.datastoresV2.chooseAction };
    }
    if (item.kind === "to_confirm" && item.runId) {
      return { ...base, key: `${item.kind}-${item.runId}`, name: item.kind, act: "confirm", label: fill(text.todoItem.to_confirm, { name: item.label }) };
    }
    if (item.kind === "disk_alert" && item.alert) {
      const { code, disk_id: diskId } = item.alert;
      const label = fill((t.guards.alert as Record<string, string>)[code] ?? code, alertValues(item.alert, (iso) => when(iso)));
      const line = { ...base, key: `alert-${diskId}-${code}`, name: `alert:${code}`, label, diskId };
      if (code !== "damaged_versions" || mode !== "pbs") return { ...line, act: "link", action: (t.guards.action as Record<string, string>)[code] ?? text.open };
      const damaged = disks.find((disk) => disk.id === diskId)?.damaged_snapshots ?? [];
      return { ...line, act: "repair", lost: damaged.filter((version) => version.in_source === false).map((version) => `${version.group} ${version.time}`) };
    }
    return {
      ...base,
      key: `${item.kind}-${index}`,
      name: item.kind,
      act: "link",
      label: fill((text.todoItem as Record<string, string>)[item.kind] ?? "", { name: item.label }),
      action: (text.todoAction as Record<string, string>)[item.kind],
    };
  };

  return {
    text,
    now,
    when,
    mode,
    stateOf,
    protection,
    current: currentOrLastRun(runs),
    lastSuccess: lastSuccessAt(runs),
    links: integrations({ pve: props.pveConnected, pbs: mode === "direct" ? undefined : props.pbsConnected, agent: agentConnected }),
    rotation: nextRotation(props.events, disks, now),
    todo: todo.map(todoLine),
    state,
    headline: { protected: text.protected, attention: text.attention, at_risk: text.atRisk, empty: text.empty }[state],
    sentence:
      state === "protected"
        ? fill(text.protectedText, { n: protection.total })
        : state === "attention"
          ? fill(todo.length === 1 ? text.attentionOne : text.attentionText, { n: todo.length, total: protection.total })
          : state === "at_risk"
            ? fill(text.atRiskText, { n: protection.atRisk, total: protection.total })
            : text.emptyText,
    stateLabel: (id: number, status: DiskUiStatus) => {
      const disk = disks.find((item) => item.id === id);
      return disk ? stateOf(disk, status).label : t.disksV2.status[status];
    },
    rotationList: rotationDisks(disks, runs),
    lastRuns: recentRuns(runs),
    infrastructure: overview.infrastructure_ignored ?? 0,
    /** Sentence of a run in progress, with "{disk}" (DiskTag.withDisk). */
    runningText: (run: ExternalBackupRun) => ({ backup: text.running, restore: text.restoring, eject: text.ejecting, verify: text.verifying, repair: text.repairing })[runKind(run)],
    lastRunText: (run: ExternalBackupRun) => (runTone(run) === "ok" ? text.lastRunOk : isCancelledRun(run) ? text.lastRunCancelled : text.lastRunFailed),
    runText: (run: ExternalBackupRun) => ({ backup: text.runBackup, restore: text.runRestore, eject: text.runEject, verify: text.runVerify, repair: text.runRepair })[runKind(run)],
  };
}

/** Confirm or cancel a planned run (manual confirmation). */
export function usePlannedRun(runId: number, t: TranslationDictionary, onChanged?: () => Promise<void> | void) {
  const { toast } = useToast();
  const toastError = useErrorToast(t);
  const [busy, setBusy] = useState(false);
  async function act(confirmIt: boolean) {
    setBusy(true);
    try {
      if (confirmIt) await confirmScheduledBackupRun(runId);
      else await cancelScheduledBackupRun(runId);
      toast({ tone: confirmIt ? "success" : "info", title: confirmIt ? t.planningV2.confirmDone : t.planningV2.cancelDone });
      await onChanged?.();
    } catch (error) {
      toastError(error, t.planningV2.errors);
    } finally {
      setBusy(false);
    }
  }
  return { busy, act };
}
