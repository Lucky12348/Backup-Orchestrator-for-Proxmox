import { Search } from "lucide-react";

import { PageBar } from "../../shell/areas";
import type { VirtualMachine } from "../../types";
import { useDiskDirectory } from "../../views/disks/DiskTag";
import { fill } from "../../views/format";
import { jobsFor, PROTECTIONS, protectionOf, type ResourceFilters } from "../../views/resources/resourcesModel";
import { readableJob, useResources, type ResourcesViewProps } from "../../views/resources/useResources";
import { BackupButton, RestoreButton } from "./actions";
import { MachineMatrix, type ExtraColumn } from "./MachineMatrix";

/** Resources of "matrix": the table of the dashboard, with filters, selection and what Proxmox knows. */
export function MatrixResources(props: ResourcesViewProps) {
  const { vms, jobs, language, t } = props;
  const { now, text, filters, set, selected, setSelected, toggle, shown, counts, nodes, editable, targetJob, setJobId, busy, bulk, allShownSelected, resourceMenu } = useResources(props);
  const disks = useDiskDirectory();
  const extra: ExtraColumn[] = [
    { key: "protection", label: text.col.protection, cell: (vm) => <span data-tone={protectionOf(vm) === "unprotected" ? "err" : undefined}>{text.protection[protectionOf(vm)]}</span> },
    { key: "state", label: text.col.state, cell: (vm) => (vm.runtime_status === "running" ? text.running : vm.runtime_status ? text.stopped : "—") },
    ...(nodes.length > 1 ? [{ key: "node", label: text.col.node, cell: (vm: VirtualMachine) => vm.node_name ?? "—" }] : []),
    { key: "job", label: text.col.job, cell: (vm) => jobsFor(vm, jobs).map((job) => readableJob(job, t, language)).join(", ") || text.noJob },
  ];

  return (
    <div className="mx-page">
      <PageBar className="mx-head">
        <h1>{text.title}</h1>
        <span className="mx-actions">
          <RestoreButton t={t} />
          <BackupButton runs={[]} t={t} />
        </span>
      </PageBar>

      <div className="mx-filters">
        <label className="mx-search">
          <Search aria-hidden />
          <input aria-label={text.search} placeholder={text.search} value={filters.query} onChange={(event) => set({ query: event.target.value })} />
        </label>
        <select aria-label={text.allTypes} className="mx-select" value={filters.type} onChange={(event) => set({ type: event.target.value as ResourceFilters["type"] })}>
          <option value="">{text.allTypes}</option>
          <option value="vm">{text.type.vm}</option>
          <option value="ct">{text.type.ct}</option>
        </select>
        <select aria-label={text.allStates} className="mx-select" value={filters.protection} onChange={(event) => set({ protection: event.target.value as ResourceFilters["protection"] })}>
          <option value="">{text.allStates}</option>
          {PROTECTIONS.map((protection) => (
            <option key={protection} value={protection}>
              {`${text.protection[protection]} (${counts[protection]})`}
            </option>
          ))}
        </select>
        {nodes.length > 1 ? (
          <select aria-label={text.allNodes} className="mx-select" value={filters.node} onChange={(event) => set({ node: event.target.value })}>
            <option value="">{text.allNodes}</option>
            {nodes.map((node) => (
              <option key={node} value={node}>
                {node}
              </option>
            ))}
          </select>
        ) : null}
      </div>

      {selected.size ? (
        <div role="region" aria-label={text.bulk} className="mx-filters mx-bulk" data-bulk={selected.size}>
          <b>{fill(text.selected, { n: selected.size })}</b>
          {editable.length ? (
            <>
              <select aria-label={text.job} className="mx-select" value={targetJob?.job_id ?? ""} onChange={(event) => setJobId(event.target.value)}>
                {editable.map((job) => (
                  <option key={job.job_id} value={job.job_id}>
                    {readableJob(job, t, language)}
                  </option>
                ))}
              </select>
              <button type="button" disabled={busy} className="mx-button mx-small" onClick={() => void bulk("add")}>
                {text.addToJob}
              </button>
              <button type="button" disabled={busy} className="mx-button mx-small" onClick={() => void bulk("remove")}>
                {text.removeFromJob}
              </button>
            </>
          ) : null}
          <button type="button" disabled={busy} className="mx-button mx-small" onClick={() => void bulk("ignore")}>
            {text.ignore}
          </button>
          <button type="button" disabled={busy} className="mx-button mx-small" onClick={() => void bulk("include")}>
            {text.include}
          </button>
          <button type="button" className="mx-link" onClick={() => setSelected(new Set())}>
            {text.clear}
          </button>
        </div>
      ) : null}

      {shown.length ? (
        <MachineMatrix
          machines={shown}
          vms={vms}
          disks={disks}
          runs={[]}
          menu={(vm) => resourceMenu(vm).filter((action) => action.key !== "copies")}
          selection={{ selected, toggle, all: allShownSelected, toggleAll: () => setSelected(allShownSelected ? new Set() : new Set(shown.map((vm) => vm.id))) }}
          extra={extra}
          now={now}
          language={language}
          t={t}
        />
      ) : (
        <p className="mx-note">{vms.length ? text.noMatch : text.empty}</p>
      )}
    </div>
  );
}
