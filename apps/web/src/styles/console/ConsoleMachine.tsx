import { Link, useParams } from "react-router-dom";

import { formatBytes, formatGib } from "../../units";
import type { RestoreCopy, ScheduledBackupEvent } from "../../types";
import { useConfirm } from "../../ui/confirm";
import { useCommands } from "../../views/commands";
import { findDiskBySerial } from "../../views/dashboard/dashboardModel";
import { diskRows } from "../../views/disks/diskModel";
import { fill } from "../../views/format";
import type { PlanningRequest } from "../../views/planning/PlanningView";
import { copiesFor, copyKey, isDamagedCopy, isSelectable } from "../../views/restore/restoreModel";
import { editableJobs, jobsFor } from "../../views/resources/resourcesModel";
import { useMachineMenu } from "../../views/resources/useMachineMenu";
import { readableJob } from "../../views/resources/useResources";
import { ActionMenuButton } from "../../ui/ActionMenu";
import type { PageProps } from "../types";
import { BackupMachine, PlanMachine } from "./ConsoleDashboard";
import { useConsole, useCopies } from "./ConsoleData";
import { groupOf, isPlanned } from "./consoleModel";
import { DataTable, type Column } from "./DataTable";
import { capital, stamp, whenAt } from "./dates";
import { DiskName, diskPlace, verifiedText } from "./facts";
import { MarkIcon } from "./icons";
import { machineStateText } from "./machineText";
import { Sheet } from "./Sheet";
import { consoleText } from "./text";

/** /machines/:vmid — its versions, where they are, and the next backup. */
export function ConsoleMachine({ language, t }: PageProps) {
  const { vmid } = useParams();
  const text = consoleText(t);
  const say = text.machine;
  const { vms, disks, status, actions, mode, now, stateOf } = useConsole();
  const { copies, failed } = useCopies();
  const commands = useCommands();
  const confirm = useConfirm();
  const menu = useMachineMenu({ targetJob: editableJobs(status.jobs)[0], language, t, ...actions });
  const vm = vms.find((item) => item.external_id === vmid);
  if (!vm) {
    return (
      <div className="cs-page" data-machine-page="">
        <p className="cs-crumb"><Link to="/assets">{text.machines.page}</Link></p>
        <h1>{vmid}</h1>
        <p><b>{say.notFound}</b> {say.notFoundText}</p>
      </div>
    );
  }
  const group = groupOf(vm);
  const pbs = mode === "pbs";
  const state = stateOf(vm);
  const versions = copies ? copiesFor(copies, group) : null;
  const usable = versions?.some(isSelectable) ?? Boolean(vm.last_backup_at);
  const rowsOf = new Map(diskRows(disks, status.runs).map((row) => [row.disk.id, row]));
  const place = (copy: RestoreCopy) => {
    if (copy.disk_id === null) return say.onServer;
    const row = rowsOf.get(copy.disk_id);
    return row ? diskPlace(row.disk, row.status, status.node, text) : copy.connected ? say.plugged : text.disks.away;
  };
  const columns: Column<RestoreCopy>[] = [
    { key: "mark", label: say.state, quiet: true, phone: "icon", cell: (copy) => <MarkIcon mark={isDamagedCopy(copy) ? "err" : "ok"} label={isDamagedCopy(copy) ? text.verified.damaged : text.state.ok} /> },
    { key: "date", label: say.date, phone: "title", cell: (copy) => (copy.at ? stamp(copy.at, language, now, text) : text.unknown) },
    { key: "disk", label: say.disk, phone: "detail", phoneCell: (copy) => (copy.disk_id === null ? say.inPbs : copy.disk_name), cell: (copy) => (copy.disk_id === null ? say.inPbs : <DiskName id={copy.disk_id} name={copy.disk_name ?? ""} disks={disks} />) },
    { key: "where", label: say.where, phone: "detail", cell: place },
    { key: "size", label: say.size, align: "right", cell: (copy) => (copy.size_bytes === null ? <span className="cs-muted">{text.unknown}</span> : formatBytes(copy.size_bytes, language)) },
    { key: "check", label: say.check, wide: true, cell: (copy) => <span data-result={isDamagedCopy(copy) ? "err" : copy.verified === null ? "off" : undefined}>{verifiedText(copy.verified, text)}</span> },
    {
      key: "action",
      label: text.machines.actions,
      quiet: true,
      align: "right",
      phone: "action",
      cell: (copy) => {
        if (isDamagedCopy(copy)) return <span className="cs-muted">{say.unusable}</span>;
        if (!copy.restorable) return <button type="button" className="cs-link" onClick={() => commands.restore({ guest: group })}>{say.byHand}</button>;
        if (copy.disk_id !== null && !copy.connected) return <span className="cs-muted">{fill(say.plug, { disk: copy.disk_name ?? "" })}</span>;
        return <button type="button" className="cs-link" onClick={() => commands.restore({ guest: group, copy: copy.copy, diskId: copy.disk_id ?? undefined })} data-restore-copy={copy.copy}>{text.restore}</button>;
      },
    },
  ];

  const planned = status.events
    .filter((event) => event.enabled && event.next_occurrence_at && isPlanned(vm, [event]))
    .sort((a, b) => (a.next_occurrence_at ?? "").localeCompare(b.next_occurrence_at ?? ""));
  const next: Column<ScheduledBackupEvent>[] = [
    { key: "when", label: say.when, phone: "title", cell: (event) => capital(whenAt(event.next_occurrence_at as string, language, now, text)) },
    {
      key: "disk",
      label: say.disk,
      phone: "detail",
      cell: (event) => {
        const disk = findDiskBySerial(disks, event.next_disk_serial ?? event.disk_serial);
        return disk ? <DiskName id={disk.id} name={disk.display_name} disks={disks} /> : (event.disk_label_or_model ?? event.disk_serial);
      },
    },
    { key: "schedule", label: say.schedule, phone: "detail", cell: (event) => event.title },
    { key: "action", label: text.machines.actions, quiet: true, align: "right", phone: "action", cell: (event) => <Link className="cs-link" to="/planning" state={{ planning: { eventId: event.id } satisfies PlanningRequest }}>{say.edit}</Link> },
  ];

  const onDisks = versions?.filter((copy) => copy.disk_id !== null) ?? [];
  const holding = new Set(onDisks.map((copy) => copy.disk_id));
  const count = !versions
    ? text.unknown
    : pbs
      ? fill(say.copiesPbs, { n: versions.length - onDisks.length, m: onDisks.length })
      : !onDisks.length
        ? text.none
        : holding.size === 1
          ? fill(say.copiesOneDisk, { n: onDisks.length })
          : fill(say.copiesDisks, { n: onDisks.length, disks: holding.size });
  const kept = [...new Set(disks.filter((disk) => holding.has(disk.id)).map((disk) => disk.effective_retention?.keep_last))];
  const jobs = jobsFor(vm, status.jobs);
  const running = vm.runtime_status === "running";

  async function exclude() {
    if (!vm) return;
    if (!vm.ignored && !(await confirm({ title: fill(t.menu.resource.ignoreTitle, { name: vm.name }), description: t.menu.resource.ignoreText, confirmLabel: t.resourcesV2.ignore, cancelLabel: t.confirmDialogs.cancel }))) return;
    await actions.onIgnore(vm, !vm.ignored);
  }

  return (
    <div className="cs-page" data-machine-page={vm.external_id}>
      <p className="cs-crumb"><Link to="/assets">{text.machines.page}</Link></p>
      <h1>
        <MarkIcon mark={state.mark} label={machineStateText(state, text)} />
        <span>{vm.name}</span> <small>{fill(text.kindIn[vm.vm_type === "ct" ? "ct" : "vm"], { id: vm.external_id ?? "" })}</small>
      </h1>
      {state.mark === "ok" ? null : <p data-result={state.mark === "err" ? "err" : undefined}>{machineStateText(state, text)}.</p>}
      <div className="cs-actions cs-page-actions">
        {vm.ignored ? null : <BackupMachine vm={vm} t={t} label={say.backup} className="cs-button cs-primary" />}
        {usable ? <button type="button" className="cs-button" onClick={() => commands.restore({ guest: group })}>{text.restore}</button> : null}
        <button type="button" className="cs-button" onClick={() => void exclude()}>{vm.ignored ? say.include : say.exclude}</button>
        <ActionMenuButton actions={menu(vm)} label={fill(t.menu.label, { name: vm.name })} className="cs-button cs-more">{text.disk.more}</ActionMenuButton>
      </div>
      <div className="cs-columns">
        <div>
          <section>
            <h2>{say.versions}</h2>
            {versions?.length ? (
              <DataTable label={say.versions} columns={columns} rows={versions} rowKey={copyKey} name="copy" tone={(copy) => (isDamagedCopy(copy) ? "err" : undefined)} />
            ) : failed ? (
              <p className="cs-empty">{say.loadFailed}</p>
            ) : versions ? (
              <p className="cs-empty"><b>{say.noVersion}</b> {say.noVersionText}</p>
            ) : (
              <p className="cs-empty" role="status">{text.loading}</p>
            )}
          </section>
          {vm.ignored ? null : (
            <section>
              <h2>{say.next}</h2>
              {planned.length ? <DataTable label={say.next} columns={next} rows={planned} rowKey={(event) => event.id} /> : <p className="cs-empty cs-empty-action"><span>{say.notPlanned}</span> <PlanMachine vm={vm} t={t} /></p>}
            </section>
          )}
        </div>
        <Sheet
          title={say.sheet}
          rows={[
            { key: "state", label: say.state, value: capital(vm.runtime_status ? (running ? say.running : say.stopped) : text.unknown) },
            { key: "size", label: say.disksSize, value: vm.size_gb ? formatGib(vm.size_gb, language) : null },
            { key: "node", label: say.node, value: vm.node_name },
            { key: "copies", label: say.copies, value: capital(count) },
            { key: "kept", label: say.kept, value: kept.length === 1 && kept[0] ? fill(say.keptPerDisk, { n: kept[0] }) : null },
            { key: "job", label: say.job, value: jobs.map((job) => readableJob(job, t, language)).join(", ") },
          ]}
        />
      </div>
    </div>
  );
}
