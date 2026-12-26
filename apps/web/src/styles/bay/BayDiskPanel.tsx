import type { CSSProperties } from "react";
import { FolderOpen, RefreshCw } from "lucide-react";
import { Link } from "react-router-dom";

import type { DiskAlert } from "../../api";
import { useBackupMode } from "../../backupMode";
import { cn } from "../../components/ui/utils";
import type { Language, TranslationDictionary } from "../../i18n";
import { rowFacts } from "../../runs/LiveRunModal";
import { useRunMonitor } from "../../runs/RunMonitor";
import type { ResourceRow } from "../../runs/runModel";
import type { ExternalBackupRun, ExternalDisk } from "../../types";
import { ActionMenuButton } from "../../ui/ActionMenu";
import { useNow } from "../../ui/useNow";
import { formatBytes, formatGib, formatPercent } from "../../units";
import { DirectPanel, useDiskState } from "../../views/disks/DirectPanel";
import { alertDetail } from "../../views/disks/DisksView";
import { useDiskMenu } from "../../views/disks/diskMenu";
import type { DiskRow } from "../../views/disks/diskModel";
import { alertsFor, diskColor } from "../../views/disks/diskProfile";
import { useDiskContents } from "../../views/disks/useDiskContents";
import { fill, formatWhen } from "../../views/format";
import { liveFacts } from "./BayDisk";
import { bayText, counted } from "./text";
import type { ActiveRun } from "./useActiveRun";

/** A machine of the task: verified, its size, its percentage, or waiting. */
export function shortFacts(row: ResourceRow, t: TranslationDictionary, language: Language): string {
  if (row.state === "running" && row.machine?.percent != null) return formatPercent(row.machine.percent, language);
  if (row.state === "running") return t.runModal.inProgress;
  if (row.state === "done" && row.machine) return row.machine.verify_result ? t.direct.verify.result[row.machine.verify_result] : formatBytes(row.machine.size_bytes, language);
  return rowFacts(row, t, language, 0);
}

export function RunMachines({ active, language, t }: { active: ActiveRun; language: Language; t: TranslationDictionary }) {
  return (
    <ul className="bay-list" aria-live="off">
      {active.rows.length === 0 && active.machine ? (
        // A restore: one machine, whose progress is that of the run.
        <li data-resource="running" style={{ "--done": `${active.percent}%` } as CSSProperties}>
          <span className="bay-list-name">{active.machine}</span>
          <span>{formatPercent(active.percent, language)}</span>
        </li>
      ) : null}
      {active.rows.map((row) => (
        <li
          key={row.machine ? `${row.group}@${row.machine.started_at}` : row.group}
          data-resource={row.state}
          style={row.state === "running" ? ({ "--done": `${Math.floor(row.machine?.percent ?? 0)}%` } as CSSProperties) : undefined}
        >
          <span className="bay-list-name">{active.machineOf(row)}</span>
          <span>{shortFacts(row, t, language)}</span>
        </li>
      ))}
      {active.pending ? (
        <li data-resource="pending">
          <span className="bay-list-name">{fill(t.runModal.pendingMore, { n: active.pending })}</span>
        </li>
      ) : null}
    </ul>
  );
}

/** A task without a disk (restore from PBS). */
export function BayRunPanel({ active, language, t }: { active: ActiveRun; language: Language; t: TranslationDictionary }) {
  const text = bayText(t);
  const monitor = useRunMonitor();
  return (
    <div className="bay-details" data-run-details={active.run.id}>
      <div className="bay-details-scroll">
        <header className="bay-details-head">
          <h2>{text.running[active.kind]}</h2>
        </header>
        <p className="bay-note">{liveFacts(active, language) || active.disk}</p>
        <RunMachines active={active} language={language} t={t} />
      </div>
      <footer className="bay-details-foot">
        <button type="button" className="bay-button" onClick={() => monitor.openRun(active.run.id)}>
          {text.log}
        </button>
      </footer>
    </div>
  );
}

/** Details of the selected disk: state, room, health, retention, then what it holds or what is running. */
export function BayDiskPanel({ row, active, alerts, runs, language, t }: { row: DiskRow<ExternalDisk>; active: ActiveRun | null; alerts?: DiskAlert[]; runs: ExternalBackupRun[]; language: Language; t: TranslationDictionary }) {
  const text = bayText(t);
  const { disk, status } = row;
  const now = useNow();
  const direct = useBackupMode() === "direct";
  const state = useDiskState(t)(disk, status);
  const actions = useDiskMenu(disk, t, runs);
  const { contents, busy, refresh, refreshable } = useDiskContents(disk, t);
  const running = active?.run.disk_id === disk.id ? active : null;
  const keep = disk.effective_retention;
  const items = contents?.items ?? [];
  const facts: [string, string, string?][] = [
    [text.state, running ? text.running[running.kind] : state.label, state.tone],
    [text.free, formatGib(disk.filesystem_free_gb ?? (disk.filesystem_total_gb != null && disk.filesystem_used_gb != null ? disk.filesystem_total_gb - disk.filesystem_used_gb : null), language)],
    [
      text.health,
      disk.smart_status === "ok" ? text.healthOk : t.diskSheet.smart[disk.smart_status ?? "none"],
      disk.smart_status === "danger" ? "err" : disk.smart_status === "warning" ? "warn" : undefined,
    ],
  ];
  if (keep && status !== "new" && status !== "rejected") {
    const kept = [
      keep.keep_last ? fill(text.keepLast, { n: keep.keep_last }) : null,
      keep.keep_weekly ? fill(text.keepWeekly, { n: keep.keep_weekly }) : null,
      keep.keep_monthly ? fill(text.keepMonthly, { n: keep.keep_monthly }) : null,
    ].filter(Boolean);
    if (kept.length) facts.push([text.kept, kept.join(", ")]);
  }
  if (direct && disk.direct_disk && disk.direct_disk.state !== "unprepared") facts.push([text.encryption, disk.direct_disk.encrypted ? text.encrypted : text.notEncrypted]);
  if (disk.location_note) facts.push([text.place, disk.location_note]);

  return (
    <div className="bay-details" data-disk-details={disk.id}>
      <div className="bay-details-scroll">
        <header className="bay-details-head">
          <span data-disk-color={diskColor(disk.color) ?? "none"} data-disk-swatch="" />
          <h2>{disk.display_name}</h2>
          <ActionMenuButton actions={actions} label={fill(t.menu.label, { name: disk.display_name })} />
        </header>
        <dl className="bay-facts">
          {facts.map(([label, value, tone]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd data-tone={tone === "err" || tone === "warn" ? tone : undefined}>{value}</dd>
            </div>
          ))}
        </dl>
        {["new", "ejected", "pulled", "rejected", "ignored"].includes(status) ? <p className="bay-note">{state.summary}</p> : null}
        {alertsFor(alerts, disk.id).map((alert) => (
          <p key={alert.code} className="bay-note" data-tone={alert.level === "danger" ? "err" : "warn"} data-alert={alert.code}>
            {alertDetail(alert, disk.display_name, t)}
          </p>
        ))}
        {direct && !running ? <DirectPanel disk={disk} status={status} language={language} t={t} className="bay-direct" /> : null}

        {running ? (
          <>
            <h3>{text.runMachines}</h3>
            {running.rows.length || running.machine ? <RunMachines active={running} language={language} t={t} /> : <p className="bay-note">{running.kind === "eject" ? text.running.eject : t.runModal.noResources}</p>}
          </>
        ) : status === "new" || status === "rejected" ? null : (
          <>
            <h3>{contents?.cached_at ? fill(text.contentsAt, { when: formatWhen(contents.cached_at, language, now, t.dashboardV2) }) : text.contents}</h3>
            {items.length ? (
              <ul className="bay-list" data-contents={items.length}>
                {items.map((item) => (
                  <li key={item.group}>
                    <span className="bay-list-name" title={item.name ? item.group : undefined}>{item.name ?? item.group}</span>
                    {item.damaged ? <span data-tone="err">{counted(text.damaged, item.damaged)}</span> : null}
                    <span>{formatBytes(item.size_bytes, language)}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="bay-note">{contents?.cached_at ? t.diskSheet.contentsEmpty : t.diskSheet.contentsNever}</p>
            )}
          </>
        )}
      </div>
      <footer className="bay-details-foot">
        <Link to={status === "new" || status === "rejected" ? `/disks?disk=${disk.id}` : `/disks/${disk.id}`} className="bay-button">
          <FolderOpen aria-hidden />
          {status === "new" || status === "rejected" ? text.review : text.openSheet}
        </Link>
        {refreshable && !running ? (
          <button type="button" className="bay-button" disabled={busy} onClick={() => void refresh()}>
            <RefreshCw aria-hidden className={cn(busy && "animate-spin")} />
            {text.readAgain}
          </button>
        ) : null}
      </footer>
    </div>
  );
}
