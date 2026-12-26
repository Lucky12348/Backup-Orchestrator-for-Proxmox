import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";

import { reactivateDisk, rescanDisks, startDiskVerify, type DiskContentItem } from "../../api";
import { openRunModal } from "../../runs/openRun";
import type { ExternalDisk } from "../../types";
import { ActionMenuButton } from "../../ui/ActionMenu";
import { useErrorToast, useToast } from "../../ui/toast";
import { formatBytes, formatUsage, wholePercent } from "../../units";
import { useCommands } from "../../views/commands";
import { DamagedCopies } from "../../views/disks/DamagedCopies";
import { DirectPanel, useDiskState } from "../../views/disks/DirectPanel";
import { alertDetail, DiskDetail, type DisksViewProps } from "../../views/disks/DisksView";
import { CONFIG_ALERT_NOTE, DamagedVersions, PbsConfigNotice } from "../../views/disks/DiskBits";
import { useDiskMenu } from "../../views/disks/diskMenu";
import { diskActions, diskRows, usagePercent } from "../../views/disks/diskModel";
import { alertsFor, nextRotationFor, usageLevel } from "../../views/disks/diskProfile";
import { HealthCard, IdentityPanel, ReminderCard, RetentionCard, VerifyBanner, wantsIdentityPanel, type DiskSheetViewProps } from "../../views/disks/DiskSheetView";
import { CapacityCard } from "../../views/disks/DiskSheetParts";
import { useDiskContents } from "../../views/disks/useDiskContents";
import { fill, formatReadAt } from "../../views/format";
import { useConsole } from "./ConsoleData";
import { ConsoleDialog } from "./ConsoleDialog";
import { groupOf } from "./consoleModel";
import { TaskTable } from "./ConsoleTasks";
import { DataTable, type Column } from "./DataTable";
import { capital, counted, shortDay, whenAt } from "./dates";
import { Health } from "./DiskTable";
import { Bar, diskPlace, isPluggedStatus } from "./facts";
import { DiskIcon, MarkIcon } from "./icons";
import { Sheet } from "./Sheet";
import { consoleText } from "./text";

const TASKS = 10;
/** Told by their own block, or by the sheet next to the page. */
const SAID_ELSEWHERE = ["verify_recommended", "verify_failed"];

/** /disks/:id */
export function ConsoleDisk(props: DiskSheetViewProps & DisksViewProps) {
  const { id } = useParams();
  const { t, disks, runs } = props;
  const text = consoleText(t);
  const disk = disks.find((item) => String(item.id) === id);
  if (!disk) {
    return (
      <div className="cs-page" data-disk-page="">
        <p className="cs-crumb"><Link to="/disks">{text.disks.title}</Link></p>
        <p className="cs-empty">{text.disk.notFound}</p>
      </div>
    );
  }
  const row = diskRows([disk], runs)[0];
  const decided = disk.trusted && !["new", "rejected", "ignored", "hidden"].includes(row.status);
  return decided ? <BackupDisk key={disk.id} disk={disk} {...props} /> : <OtherDisk key={disk.id} disk={disk} {...props} />;
}

function Heading({ disk, t, plugged }: { disk: ExternalDisk; t: DisksViewProps["t"]; plugged: boolean }) {
  return (
    <>
      <p className="cs-crumb"><Link to="/disks">{consoleText(t).disks.title}</Link></p>
      <h1>
        <DiskIcon disk={disk} plugged={plugged} />
        <span>{disk.display_name}</span> {disk.model_name && disk.model_name !== disk.display_name ? <small>{disk.model_name}</small> : null}
      </h1>
    </>
  );
}

/** A disk without a decision, or set aside: the questions PBO asks, in the page. */
function OtherDisk({ disk, runs, language, t, onBackup, onEject, isStarting, isEjecting, onChanged, datastoreHealth, alerts }: DisksViewProps & { disk: ExternalDisk }) {
  const toastError = useErrorToast(t);
  const [searching, setSearching] = useState(false);
  const row = diskRows([disk], runs)[0];
  async function rescan() {
    setSearching(true);
    try {
      await rescanDisks();
    } catch (error) {
      toastError(error, t.disksV2.errors);
    } finally {
      setSearching(false);
    }
  }
  return (
    <div className="cs-page" data-disk-page={disk.id}>
      <Heading disk={disk} t={t} plugged={isPluggedStatus(row.status)} />
      <div className="cs-disk-detail">
        <DiskDetail
          row={row}
          runs={runs}
          language={language}
          t={t}
          onBackup={onBackup}
          onEject={onEject}
          starting={isStarting(disk.id)}
          ejecting={isEjecting(disk.id)}
          onRescan={() => void rescan()}
          rescanning={searching}
          onChanged={onChanged}
          configState={datastoreHealth?.disks[String(disk.id)] ?? null}
          alerts={alertsFor(alerts, disk.id)}
        />
      </div>
    </div>
  );
}

function BackupDisk({ disk, runs, alerts, events = [], language, t, onChanged }: DiskSheetViewProps & { disk: ExternalDisk }) {
  const text = consoleText(t);
  const say = text.disk;
  const { status, mode, now, staleDays, vms } = useConsole();
  const commands = useCommands();
  const { toast } = useToast();
  const toastError = useErrorToast(t);
  const location = useLocation();
  const navigate = useNavigate();
  const [editing, setEditing] = useState(false);
  const [dialog, setDialog] = useState<"retention" | "reminder" | "health" | "capacity" | null>(null);
  useEffect(() => {
    if (!wantsIdentityPanel(location.state, location.hash)) return;
    setEditing(true);
    navigate({ pathname: location.pathname, search: location.search }, { replace: true, state: null });
  }, [location.key]); // eslint-disable-line react-hooks/exhaustive-deps

  const row = diskRows([disk], runs)[0];
  const direct = mode === "direct";
  const state = useDiskState(t)(disk, row.status);
  const menu = useDiskMenu(disk, t, runs);
  const panel = diskActions(disk, row.status, mode);
  const own = alertsFor(alerts, disk.id);
  const { contents, busy, refresh, refreshable } = useDiskContents(disk, t);
  const items = contents?.items ?? [];
  const plugged = isPluggedStatus(row.status);
  const ready = row.status === "approved" && !state.busy;
  const canBackup = ready && (!direct || panel.includes("backup"));
  const canVerify = direct ? canBackup : ready && Boolean(disk.prepared_as_pbs_datastore && disk.pbs_datastore_name);
  const vmOf = (group: string) => vms.find((vm) => groupOf(vm) === group);
  const percent = usagePercent(disk);
  const next = nextRotationFor(disk, events);
  const retention = disk.effective_retention;
  const tasks = runs.filter((run) => run.disk_id === disk.id).sort((a, b) => b.started_at.localeCompare(a.started_at));
  const moreTasks = tasks.length > TASKS;
  const [, total] = percent === null ? [] : formatUsage(disk.filesystem_used_gb, disk.filesystem_total_gb, language).split(" / ");
  const [free] = percent === null ? [] : formatUsage((disk.filesystem_total_gb ?? 0) - (disk.filesystem_used_gb ?? 0), disk.filesystem_total_gb, language).split(" / ");

  async function run(task: () => Promise<unknown>) {
    try {
      await task();
      await onChanged();
    } catch (error) {
      toastError(error, { ...t.readiness, ...t.diskSheet.errors }, { diskId: disk.id });
    }
  }
  const verify = () => run(async () => openRunModal((await startDiskVerify(disk.id, false)).run_id));
  const reactivate = () =>
    run(async () => {
      await reactivateDisk(disk.id);
      toast({ tone: "success", title: fill(t.disksV2.action.reactivated, { name: disk.display_name }), diskId: disk.id });
    });

  const columns: Column<DiskContentItem>[] = [
    { key: "mark", label: say.versions, quiet: true, phone: "icon", cell: (item) => <MarkIcon mark={item.damaged ? "warn" : "ok"} label={item.damaged ? text.state.damaged : text.state.ok} /> },
    { key: "id", label: text.machines.id, cell: (item) => item.group.split("/")[1] },
    {
      key: "machine",
      label: say.machine,
      phone: "title",
      cell: (item) => {
        const vm = vmOf(item.group);
        const name = vm?.name ?? item.name ?? item.group;
        return vm ? <Link className="cs-name" to={`/machines/${vm.external_id}`}>{name}</Link> : <>{name} <span className="cs-muted">({say.gone})</span></>;
      },
    },
    {
      key: "versions",
      label: say.versions,
      phone: "detail",
      phoneCell: (item) => `${say.versions}: ${item.versions}`,
      cell: (item) => (
        <>
          {item.versions}
          {item.damaged ? <span data-result="err">, {counted(say.damaged, item.damaged)}</span> : null}
          {item.foreign ? <span className="cs-muted">, {counted(say.foreign, item.foreign)}</span> : null}
        </>
      ),
    },
    { key: "newest", label: say.newest, phone: "detail", cell: (item) => shortDay(item.newest, language, now) },
    { key: "oldest", label: say.oldest, wide: true, cell: (item) => shortDay(item.oldest, language, now) },
    { key: "size", label: say.size, align: "right", cell: (item) => formatBytes(item.size_bytes, language) },
    { key: "action", label: text.machines.actions, quiet: true, align: "right", phone: "action", cell: (item) => <button type="button" className="cs-link" onClick={() => commands.restore({ guest: item.group, ...(direct ? { diskId: disk.id } : {}) })} data-restore-group={item.group}>{direct ? text.restore : text.machine.byHand}</button> },
  ];

  const change = (open: () => void, label = say.change) => <button type="button" className="cs-link" onClick={open}>{label}</button>;
  const speed = disk.usb_speed_mbps;
  return (
    <div className="cs-page" data-disk-page={disk.id}>
      <Heading disk={disk} t={t} plugged={plugged} />
      <div className="cs-actions cs-page-actions">
        {canBackup ? <button type="button" className="cs-button cs-primary" onClick={() => commands.backup(disk)} data-sheet-backup>{say.backup}</button> : null}
        {canVerify ? <button type="button" className="cs-button" onClick={() => void verify()}>{say.verify}</button> : null}
        {panel.includes("reactivate") ? (
          <button type="button" className="cs-button" onClick={() => void reactivate()}>{t.disksV2.action.reactivate}</button>
        ) : panel.includes("eject") ? (
          <button type="button" className="cs-button" disabled={state.busy || row.status === "running"} onClick={() => commands.eject(disk)} data-eject={disk.id}>{say.eject}</button>
        ) : null}
        <ActionMenuButton actions={menu} label={fill(t.menu.label, { name: disk.display_name })} className="cs-button cs-more">{say.more}</ActionMenuButton>
        <p>
          {row.status === "running" || state.busy ? (
            <b>{say.inUse}</b>
          ) : row.status === "ejected" ? (
            say.canUnplug
          ) : row.status === "approved" ? (
            <>
              {status.node ? fill(say.plugged, { node: status.node }) : say.pluggedNoNode} <b>{say.ejectFirst}</b>
            </>
          ) : (
            diskPlace(disk, row.status, status.node, text)
          )}
        </p>
      </div>

      <div className="cs-notices">
        {direct ? <DirectPanel disk={disk} status={row.status} language={language} t={t} className="cs-direct" /> : null}
        {own
          .filter((alert) => alert.code in CONFIG_ALERT_NOTE)
          .map((alert) => (
            <PbsConfigNotice key={alert.code} note={CONFIG_ALERT_NOTE[alert.code as keyof typeof CONFIG_ALERT_NOTE]} datastore={String(alert.params.datastore ?? disk.pbs_datastore_name ?? "")} serial={disk.serial_number} t={t} />
          ))}
        {direct ? <DamagedCopies disk={disk} busy={row.status === "running"} language={language} t={t} onChanged={onChanged} /> : <DamagedVersions disk={disk} t={t} onChanged={onChanged} />}
        {(disk.verify_recommended || disk.verify_required) && !disk.damaged_snapshots?.length ? <VerifyBanner disk={disk} t={t} language={language} onChanged={onChanged} failed={own.some((alert) => alert.code === "verify_failed")} /> : null}
        {own
          .filter((alert) => !(alert.code in CONFIG_ALERT_NOTE) && !SAID_ELSEWHERE.includes(alert.code))
          .map((alert) => (
            <p key={alert.code} className="cs-alert" data-alert={alert.code}>
              <MarkIcon mark={alert.level === "danger" ? "err" : "warn"} /> {alertDetail(alert, disk.display_name, t)}
            </p>
          ))}
      </div>

      <div className="cs-columns">
        <div>
          <section>
            <h2>
              {say.contents}
              {contents?.cached_at ? <small>{formatReadAt(contents.cached_at, language, now, t.diskSheet)}</small> : null}
              {refreshable ? <button type="button" className="cs-link" disabled={busy} onClick={() => void refresh()}>{say.readAgain}</button> : null}
            </h2>
            {items.length ? (
              <DataTable label={say.contents} columns={columns} rows={items} rowKey={(item) => item.group} name="contents" />
            ) : contents?.cached_at ? (
              <p className="cs-empty"><b>{say.empty}</b> {say.emptyText}</p>
            ) : (
              <p className="cs-empty"><b>{say.unread}</b> {say.unreadText}</p>
            )}
          </section>
          {tasks.length ? (
            <section>
              <h2>{say.history}</h2>
              <TaskTable runs={tasks.slice(0, TASKS)} t={t} language={language} disk={false} />
              {moreTasks ? <p className="cs-note"><Link className="cs-link" to={`/activity?disk=${disk.id}`}>{text.tasks.all}</Link></p> : null}
            </section>
          ) : null}
        </div>
        <Sheet
          title={say.sheet}
          rows={[
            {
              key: "space",
              label: say.space,
              value:
                percent === null ? (
                  text.disks.spaceUnknown
                ) : (
                  <span className="cs-sheet-space">
                    <Bar percent={percent} level={usageLevel(percent)} label={fill(text.disks.full, { pct: wholePercent(Math.round(percent), language) })} />
                    <span>{fill(text.disks.free, { free: free ?? "", total: total ?? "" })}</span>
                    {change(() => setDialog("capacity"), say.capacity)}
                  </span>
                ),
            },
            { key: "health", label: say.health, value: <><Health disk={disk} t={t} /> {change(() => setDialog("health"), say.healthMore)}</> },
            { key: "encryption", label: say.encryption, value: direct && disk.direct_disk && disk.direct_disk.state !== "unprepared" ? (disk.direct_disk.encrypted ? say.encrypted : say.notEncrypted) : null },
            { key: "link", label: say.link, value: speed ? (speed > 480 ? "USB 3" : say.usb2) : null },
            { key: "place", label: say.place, value: <>{disk.location_note || <span className="cs-muted">{say.noPlace}</span>} {change(() => setEditing(true))}</> },
            { key: "next", label: say.next, value: next ? capital(whenAt(next, language, now, text)) : <span className="cs-muted">{say.notPlanned}</span> },
            { key: "kept", label: say.kept, value: <>{retention?.keep_last ? fill(retention.keep_weekly || retention.keep_monthly ? say.keptPlus : say.keptLast, { n: retention.keep_last }) : null} {change(() => setDialog("retention"))}</> },
            { key: "reminder", label: say.reminder, value: <>{fill(say.reminderAfter, { n: staleDays })} {change(() => setDialog("reminder"))}</> },
            { key: "datastore", label: say.datastore, value: direct ? null : disk.pbs_datastore_name },
            { key: "serial", label: say.serial, value: disk.serial_number },
          ]}
        />
      </div>
      <IdentityPanel open={editing} disk={disk} t={t} onClose={() => setEditing(false)} onChanged={onChanged} />
      {dialog ? (
        <ConsoleDialog title={{ retention: say.kept, reminder: say.reminder, health: say.health, capacity: say.space }[dialog]} onClose={() => setDialog(null)} t={t}>
          {dialog === "retention" ? <RetentionCard disk={disk} t={t} onChanged={onChanged} /> : dialog === "reminder" ? <ReminderCard t={t} /> : dialog === "health" ? <HealthCard disk={disk} t={t} language={language} /> : <CapacityCard disk={disk} runs={runs} language={language} t={t} />}
        </ConsoleDialog>
      ) : null}
    </div>
  );
}
