import { Link } from "react-router-dom";

import type { Language, TranslationDictionary } from "../../i18n";
import type { RestoreCopy, VirtualMachine } from "../../types";
import { useCommands } from "../../views/commands";
import { fill } from "../../views/format";
import { editableJobs } from "../../views/resources/resourcesModel";
import { useMachineMenu } from "../../views/resources/useMachineMenu";
import { BackupMachine } from "./ConsoleDashboard";
import { useConsole } from "./ConsoleData";
import { groupOf } from "./consoleModel";
import { DataTable, type Column } from "./DataTable";
import { capital, shortDay, whenAgo } from "./dates";
import { DiskName, machineFacts, verifiedText } from "./facts";
import { MarkIcon } from "./icons";
import { machineStateText } from "./machineText";
import { consoleText } from "./text";

/** The machines: state, last backup, where it is. In PBS mode, PBS and the disks are two columns. */
export function MachineTable({
  vms,
  copies,
  t,
  language,
  extra = [],
}: {
  vms: readonly VirtualMachine[];
  copies: readonly RestoreCopy[] | null;
  t: TranslationDictionary;
  language: Language;
  /** Columns of the page "Machines" only, at the start. */
  extra?: Column<VirtualMachine>[];
}) {
  const text = consoleText(t);
  const { disks, status, actions, mode, now, stateOf } = useConsole();
  const commands = useCommands();
  const menu = useMachineMenu({ targetJob: editableJobs(status.jobs)[0], language, t, ...actions });
  const facts = new Map(vms.map((vm) => [vm.id, machineFacts(vm, copies)]));
  const of = (vm: VirtualMachine): ReturnType<typeof machineFacts> => facts.get(vm.id)!;
  const pbs = mode === "pbs";
  const when = (iso: string | null | undefined) => (iso ? capital(whenAgo(iso, language, now, text)) : null);
  const missing = (value: string) => <span className="cs-muted">{value}</span>;
  const last = (vm: VirtualMachine) => {
    const state = stateOf(vm);
    if (state.reason === "never" || state.reason === "only_damaged") return <b data-result="err">{machineStateText(state, text)}</b>;
    return when(pbs ? vm.last_backup_at : (of(vm).onDisk?.at ?? vm.last_backup_at)) ?? missing(state.reason === "not_in_pbs" ? text.never : text.state.never);
  };
  const columns: Column<VirtualMachine>[] = [
    ...extra,
    { key: "mark", label: text.machine.state, quiet: true, phone: "icon", cell: (vm) => <MarkIcon mark={stateOf(vm).mark} label={machineStateText(stateOf(vm), text)} /> },
    { key: "id", label: text.machines.id, cell: (vm) => vm.external_id },
    { key: "name", label: text.machines.name, phone: "title", cell: (vm) => <Link className="cs-name" to={`/machines/${vm.external_id}`}>{vm.name}</Link> },
    { key: "type", label: text.machines.type, wide: true, cell: (vm) => text.kind[vm.vm_type === "ct" ? "ct" : "vm"] },
    { key: "last", label: pbs ? text.machines.lastPbs : text.machines.last, phone: "detail", phoneCell: (vm) => { const at = pbs ? vm.last_backup_at : (of(vm).onDisk?.at ?? vm.last_backup_at); return at && stateOf(vm).mark !== "err" ? `${pbs ? "PBS " : ""}${shortDay(at, language, now)}` : last(vm); }, cell: last },
    ...(pbs ? [{ key: "last-disk", label: text.machines.lastDisk, cell: (vm: VirtualMachine) => when(vm.last_external_copy_at) ?? missing(text.never) }] : []),
    {
      key: "disk",
      label: text.machines.disk,
      phone: "detail",
      // With PBS the first date is the one in PBS: the disk gives its own.
      phoneCell: (vm) => { const copy = of(vm).onDisk; return copy ? (pbs && copy.at ? `${copy.diskName} ${shortDay(copy.at, language, now)}` : copy.diskName) : null; },
      cell: (vm) => {
        const copy = of(vm).onDisk;
        return copy ? <DiskName id={copy.diskId} name={copy.diskName} disks={disks} /> : missing(text.none);
      },
    },
    {
      key: "check",
      label: text.machines.check,
      wide: true,
      cell: (vm) => {
        const copy = of(vm).onDisk;
        return copy ? <span data-result={copy.verified === "ok" ? undefined : copy.verified === "unknown" || copy.verified === null ? "off" : "err"}>{verifiedText(copy.verified, text)}</span> : null;
      },
    },
    { key: "versions", label: pbs ? text.machines.versionsDisk : text.machines.versions, align: "right", wide: true, cell: (vm) => (of(vm).versions === null ? missing(text.unknown) : of(vm).versions || null) },
    {
      key: "action",
      label: text.machines.actions,
      quiet: true,
      align: "right",
      phone: "action",
      cell: (vm) =>
        (pbs ? vm.last_backup_at : of(vm).versions !== 0) ? (
          <button type="button" className="cs-link" onClick={() => commands.restore({ guest: groupOf(vm) })} data-restore-machine={vm.external_id}>{text.restore}</button>
        ) : (!vm.ignored && (
          <BackupMachine vm={vm} t={t} label={text.attention.backup} className="cs-link" />
        )),
    },
  ];
  return (
    <DataTable
      label={text.machines.page}
      columns={columns}
      rows={vms}
      rowKey={(vm) => vm.external_id ?? vm.id}
      name="machine"
      tone={(vm) => (stateOf(vm).mark === "err" ? "err" : undefined)}
      useMenu={(vm) => ({ actions: menu(vm), label: fill(t.menu.label, { name: vm.name }) })}
    />
  );
}
