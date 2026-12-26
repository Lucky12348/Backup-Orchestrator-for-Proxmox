import type { ResourcesViewProps } from "../../views/resources/useResources";
import { readableJob, useResources } from "../../views/resources/useResources";
import { fill } from "../../views/format";
import { PROTECTIONS } from "../../views/resources/resourcesModel";
import type { VirtualMachine } from "../../types";
import { useCopies } from "./ConsoleData";
import type { Column } from "./DataTable";
import { MachineTable } from "./MachineTable";
import { consoleText } from "./text";

/** /assets: every machine, with the filters and what can be done to several at once. */
export function ConsoleMachines(props: ResourcesViewProps) {
  const { t, language, vms, jobs } = props;
  const text = consoleText(t);
  const { copies } = useCopies();
  const list = useResources(props);
  const common = list.text;
  const extra: Column<VirtualMachine>[] = [
    {
      key: "select",
      label: text.machines.selectAll,
      quiet: true,
      cell: (vm) => <input type="checkbox" checked={list.selected.has(vm.id)} aria-label={fill(text.machines.select, { name: vm.name })} onChange={() => list.toggle(vm.id)} />,
    },
  ];
  return (
    <div className="cs-page" data-machines-page>
      <h1>{text.machines.page}</h1>
      <div className="cs-tools">
        <input type="search" value={list.filters.query} placeholder={text.machines.filter} aria-label={text.machines.filter} onChange={(event) => list.set({ query: event.target.value })} />
        <select aria-label={common.col.protection} value={list.filters.protection} onChange={(event) => list.set({ protection: event.target.value as never })}>
          <option value="">{common.allStates}</option>
          {PROTECTIONS.filter((key) => list.counts[key] || list.filters.protection === key).map((key) => <option key={key} value={key}>{`${common.protection[key]} (${list.counts[key]})`}</option>)}
        </select>
        <select aria-label={text.machines.type} value={list.filters.type} onChange={(event) => list.set({ type: event.target.value as never })}>
          <option value="">{common.allTypes}</option>
          <option value="vm">{text.kind.vm}</option>
          <option value="ct">{text.kind.ct}</option>
        </select>
        {list.nodes.length > 1 ? (
          <select aria-label={common.col.node} value={list.filters.node} onChange={(event) => list.set({ node: event.target.value })}>
            <option value="">{common.allNodes}</option>
            {list.nodes.map((node) => <option key={node} value={node}>{node}</option>)}
          </select>
        ) : null}
        <label className="cs-check">
          <input type="checkbox" checked={list.allShownSelected} onChange={() => list.setSelected(list.allShownSelected ? new Set() : new Set(list.shown.map((vm) => vm.id)))} />
          {text.machines.selectAll}
        </label>
        <span className="cs-space" />
        <span className="cs-muted" role="status">{fill(text.machines.shown, { n: list.shown.length, total: vms.length })}</span>
      </div>

      {list.selected.size ? (
        <div className="cs-tools cs-bulk" role="group" aria-label={fill(common.selected, { n: list.selected.size })}>
          <b>{fill(common.selected, { n: list.selected.size })}</b>
          {list.editable.length ? (
            <>
              <select aria-label={common.job} value={list.targetJob?.job_id ?? ""} onChange={(event) => list.setJobId(event.target.value)}>
                {list.editable.map((job) => <option key={job.job_id} value={job.job_id}>{readableJob(job, t, language)}</option>)}
              </select>
              <button type="button" className="cs-button" disabled={list.busy} onClick={() => void list.bulk("add")}>{common.addToJob}</button>
              <button type="button" className="cs-button" disabled={list.busy} onClick={() => void list.bulk("remove")}>{common.removeFromJob}</button>
            </>
          ) : null}
          <button type="button" className="cs-button" disabled={list.busy} onClick={() => void list.bulk("ignore")}>{common.ignore}</button>
          <button type="button" className="cs-button" disabled={list.busy} onClick={() => void list.bulk("include")}>{common.include}</button>
        </div>
      ) : null}

      {list.shown.length ? <MachineTable vms={list.shown} copies={copies} t={t} language={language} extra={extra} /> : <p className="cs-empty">{vms.length ? common.noMatch : common.empty}</p>}
    </div>
  );
}
