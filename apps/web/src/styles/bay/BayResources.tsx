import { useEffect, useMemo, useState, type CSSProperties, type KeyboardEvent, type MouseEvent } from "react";
import { ArchiveRestore, Search } from "lucide-react";
import { Link } from "react-router-dom";

import { getRestoreCopies } from "../../api";
import { cn } from "../../components/ui/utils";
import type { Language, TranslationDictionary } from "../../i18n";
import { DetailsPanel, PageBar, useShellAreas } from "../../shell/areas";
import type { ExternalCopy, ProxmoxBackupJob, RestoreCopy, VirtualMachine } from "../../types";
import { ActionMenuArea, ActionMenuButton, type MenuAction } from "../../ui/ActionMenu";
import { formatBytes, formatGib } from "../../units";
import { useCommands } from "../../views/commands";
import { useDiskDirectory } from "../../views/disks/DiskTag";
import { diskRows } from "../../views/disks/diskModel";
import { diskColor } from "../../views/disks/diskProfile";
import { fill, formatWhen, serverDate } from "../../views/format";
import { jobsFor, PROTECTIONS, protectionOf, type ResourceFilters } from "../../views/resources/resourcesModel";
import { readableJob, useResources, type ResourcesViewProps } from "../../views/resources/useResources";
import { copiesFor, copyKey, defaultCopy, isDamagedCopy, isSelectable } from "../../views/restore/restoreModel";
import { BackupButton, RestoreButton } from "./BayActions";
import { daysSince, isUsable, matrixColumns, type Column } from "./bayModel";
import { bayText, counted } from "./text";

const guestOf = (vm: VirtualMachine) => `${vm.vm_type === "ct" ? "ct" : "vm"}/${vm.external_id}`;

/** Resources of "bay": one row per machine, one column per disk. */
export function BayResources(props: ResourcesViewProps) {
  const { vms, jobs, language, t } = props;
  const { now, text: common, filters, set, selected, setSelected, toggle, shown, counts, nodes, editable, targetJob, setJobId, busy, bulk, allShownSelected, resourceMenu } = useResources(props);
  const text = bayText(t);
  const areas = useShellAreas();
  const disks = useDiskDirectory();
  const columns = matrixColumns(diskRows([...disks], []), vms);
  const [chosen, setChosen] = useState<number | null>(null);
  const machine = vms.find((vm) => vm.id === chosen) ?? shown[0];
  const pick = (vm: VirtualMachine) => {
    setChosen(vm.id);
    areas?.showPanel();
  };

  return (
    <div className="bay-resources">
      <PageBar>
        <BackupButton runs={[]} t={t} />
        <RestoreButton t={t} />
        <select aria-label={common.allTypes} className="bay-button" value={filters.type} onChange={(event) => set({ type: event.target.value as ResourceFilters["type"] })}>
          <option value="">{common.allTypes}</option>
          <option value="vm">{common.type.vm}</option>
          <option value="ct">{common.type.ct}</option>
        </select>
        <select aria-label={common.allStates} className="bay-button" value={filters.protection} onChange={(event) => set({ protection: event.target.value as ResourceFilters["protection"] })}>
          <option value="">{common.allStates}</option>
          {PROTECTIONS.map((protection) => (
            <option key={protection} value={protection}>
              {`${common.protection[protection]} (${counts[protection]})`}
            </option>
          ))}
        </select>
        {nodes.length > 1 ? (
          <select aria-label={common.allNodes} className="bay-button" value={filters.node} onChange={(event) => set({ node: event.target.value })}>
            <option value="">{common.allNodes}</option>
            {nodes.map((node) => (
              <option key={node} value={node}>
                {node}
              </option>
            ))}
          </select>
        ) : null}
      </PageBar>

      <div className="bay-title-line">
        <h1>{common.title}</h1>
        <label className="bay-filter">
          <Search aria-hidden />
          <input aria-label={common.search} placeholder={common.search} value={filters.query} onChange={(event) => set({ query: event.target.value })} />
        </label>
      </div>

      {selected.size ? (
        <div role="region" aria-label={common.bulk} className="bay-bulk" data-bulk={selected.size}>
          <b>{fill(common.selected, { n: selected.size })}</b>
          {editable.length ? (
            <>
              <select aria-label={common.job} className="bay-button" value={targetJob?.job_id ?? ""} onChange={(event) => setJobId(event.target.value)}>
                {editable.map((job) => (
                  <option key={job.job_id} value={job.job_id}>
                    {readableJob(job, t, language)}
                  </option>
                ))}
              </select>
              <button type="button" disabled={busy} className="bay-button" onClick={() => void bulk("add")}>
                {common.addToJob}
              </button>
              <button type="button" disabled={busy} className="bay-button" onClick={() => void bulk("remove")}>
                {common.removeFromJob}
              </button>
            </>
          ) : null}
          <button type="button" disabled={busy} className="bay-button" onClick={() => void bulk("ignore")}>
            {common.ignore}
          </button>
          <button type="button" disabled={busy} className="bay-button" onClick={() => void bulk("include")}>
            {common.include}
          </button>
          <button type="button" className="bay-link" onClick={() => setSelected(new Set())}>
            {common.clear}
          </button>
        </div>
      ) : null}

      {shown.length === 0 ? (
        <p className="bay-note">{vms.length ? common.noMatch : common.empty}</p>
      ) : (
        <div className="bay-matrix-scroll">
          <table className={cn("bay-matrix", columns.length > 4 && "bay-matrix-wide")} style={{ "--columns": columns.length } as CSSProperties}>
            <thead>
              <tr>
                <th scope="col" className="bay-matrix-name">
                  <span>
                    <input type="checkbox" aria-label={common.selectAll} checked={allShownSelected} onChange={() => setSelected(allShownSelected ? new Set() : new Set(shown.map((vm) => vm.id)))} />
                    {text.machineCol}
                  </span>
                </th>
                <th scope="col">{common.col.state}</th>
                <th scope="col" className="bay-number">{common.col.size}</th>
                {columns.map((column) => (
                  <th key={column.id} scope="col" className="bay-matrix-disk" title={column.name}>
                    <Link to={`/disks/${column.id}`}>{column.name}</Link>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {shown.map((vm) => (
                <MachineRow
                  key={vm.id}
                  vm={vm}
                  columns={columns}
                  actions={resourceMenu(vm).filter((action) => action.key !== "copies")}
                  current={machine?.id === vm.id}
                  checked={selected.has(vm.id)}
                  onToggle={() => toggle(vm.id)}
                  onPick={() => pick(vm)}
                  now={now}
                  language={language}
                  t={t}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}

      <DetailsPanel label={text.details}>
        {machine ? <MachinePanel key={machine.id} vm={machine} vms={vms} jobs={jobs} actions={resourceMenu(machine).filter((action) => action.key !== "copies")} now={now} language={language} t={t} /> : <p className="bay-note bay-panel-empty">{text.pickMachine}</p>}
      </DetailsPanel>
    </div>
  );
}

function MachineRow({
  vm,
  columns,
  actions,
  current,
  checked,
  onToggle,
  onPick,
  now,
  language,
  t,
}: {
  vm: VirtualMachine;
  columns: Column[];
  actions: MenuAction[];
  current: boolean;
  checked: boolean;
  onToggle: () => void;
  onPick: () => void;
  now: Date;
  language: Language;
  t: TranslationDictionary;
}) {
  const common = t.resourcesV2;
  const text = bayText(t);
  // The whole row selects, except its own controls.
  const onClick = (event: MouseEvent) => {
    if (!(event.target as HTMLElement).closest("input, a, [data-menu-button], [role=menu]")) onPick();
  };
  return (
    <ActionMenuArea as="tr" actions={actions} label={fill(t.menu.label, { name: vm.name })} data-vm={vm.id} data-current={current ? "" : undefined} data-off={vm.ignored ? "" : undefined} tabIndex={-1} onClick={onClick}>
      <th scope="row" className="bay-matrix-name">
        <span>
          <input type="checkbox" aria-label={fill(common.selectOne, { name: vm.name })} checked={checked} onChange={onToggle} />
          <button type="button" aria-pressed={current} title={vm.name}>
            <span>{vm.external_id ?? ""}</span> {vm.name}
          </button>
          <ActionMenuButton actions={actions} label={fill(t.menu.label, { name: vm.name })} />
        </span>
      </th>
      <td>{vm.ignored ? common.protection[protectionOf(vm)] : runtimeLabel(vm, t)}</td>
      <td className="bay-number">{formatGib(vm.size_gb, language)}</td>
      {columns.map((column) => (
        <td key={column.id} className="bay-matrix-cell">
          <CopyCell copy={(vm.external_copies ?? []).find((copy) => copy.disk_id === column.id)} color={column.color} now={now} language={language} t={t} none={text.none} />
        </td>
      ))}
    </ActionMenuArea>
  );
}

function runtimeLabel(vm: VirtualMachine, t: TranslationDictionary): string {
  return vm.runtime_status === "running" ? t.resourcesV2.running : vm.runtime_status ? t.resourcesV2.stopped : "—";
}

function age(iso: string, now: Date, t: TranslationDictionary): string {
  const text = bayText(t);
  const days = daysSince(serverDate(iso), now);
  return days === 0 ? text.today : days === 1 ? text.yesterday : fill(text.days, { n: days });
}

function CopyCell({ copy, color, now, language, t, none }: { copy?: ExternalCopy; color: string | null; now: Date; language: Language; t: TranslationDictionary; none: string }) {
  const text = bayText(t);
  if (!copy || (!copy.newest && !copy.versions)) return <span className="bay-cell" data-empty>{none}</span>;
  const count = copy.versions === null ? null : copy.versions === 1 ? text.version : fill(text.versions, { n: copy.versions });
  const damaged = copy.damaged ? counted(text.damaged, copy.damaged) : null;
  const read = fill(copy.source === "runs" ? t.resourcesV2.copyFromRuns : t.resourcesV2.copyAsOf, { when: formatWhen(copy.source === "runs" ? copy.newest : copy.cached_at, language, now, t.dashboardV2) });
  return (
    <span className="bay-cell" data-disk-color={diskColor(color) ?? "none"} data-unusable={isUsable(copy) ? undefined : ""} data-source={copy.source ?? "contents"} title={[copy.newest ? formatWhen(copy.newest, language, now, t.dashboardV2) : null, count, damaged, read].filter(Boolean).join(", ")}>
      <b>{copy.newest ? age(copy.newest, now, t) : ""}</b>
      {damaged ? <span className="bay-cell-damaged">{damaged}</span> : null}
      {!damaged && count ? <span>{count}</span> : null}
    </span>
  );
}

/** The selected machine: what is known of it, its versions, and the restore window on the chosen one. */
function MachinePanel({ vm, vms, jobs, actions, now, language, t }: { vm: VirtualMachine; vms: VirtualMachine[]; jobs: ProxmoxBackupJob[]; actions: MenuAction[]; now: Date; language: Language; t: TranslationDictionary }) {
  const common = t.resourcesV2;
  const text = bayText(t);
  const commands = useCommands();
  const [copies, setCopies] = useState<RestoreCopy[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [chosen, setChosen] = useState<string | null>(null);
  // `vms` changes when a backup ends: its new version is then there too.
  useEffect(() => {
    let cancelled = false;
    getRestoreCopies().then(
      (result) => {
        if (cancelled) return;
        setCopies(result);
        setFailed(false);
      },
      () => !cancelled && setFailed(true),
    );
    return () => {
      cancelled = true;
    };
  }, [vms]);
  const own = useMemo(() => [...copiesFor(copies ?? [], guestOf(vm))].sort((a, b) => (b.at ?? "").localeCompare(a.at ?? "")), [copies, vm]);
  const picked = own.find((copy) => copyKey(copy) === chosen && isSelectable(copy)) ?? defaultCopy(own);
  const size = own.find((copy) => copy.size_bytes)?.size_bytes;
  const kind = fill(vm.vm_type === "ct" ? text.kind.ct : text.kind.vm, { id: vm.external_id ?? "" });
  const protection = protectionOf(vm);
  const jobText = jobsFor(vm, jobs)
    .map((job) => readableJob(job, t, language))
    .join(", ");
  const why = (copy: RestoreCopy) => (isDamagedCopy(copy) ? t.direct.verify.result[copy.verified as "damaged" | "read_error"] : !copy.restorable ? text.byHand : !copy.connected ? text.unplugged : copy.verified === "ok" ? t.restore.verified : t.restore.neverVerified);
  const onKey = (event: KeyboardEvent) => {
    if (event.key === "Enter" && picked) commands.restore({ guest: guestOf(vm), diskId: picked.disk_id ?? undefined, copy: picked.copy });
  };

  return (
    <div className="bay-details" data-machine-details={vm.id}>
      <div className="bay-details-scroll">
        <header className="bay-details-head">
          <h2>{vm.name}</h2>
          <ActionMenuButton actions={actions} label={fill(t.menu.label, { name: vm.name })} />
        </header>
        <p className="bay-note">{size ? fill(text.lastSize, { machine: kind, size: formatBytes(size, language) }) : kind}</p>
        <dl className="bay-facts">
          <div>
            <dt>{common.col.protection}</dt>
            <dd data-tone={protection === "unprotected" ? "err" : undefined}>{common.protection[protection]}</dd>
          </div>
          <div>
            <dt>{common.col.state}</dt>
            <dd>{runtimeLabel(vm, t)}</dd>
          </div>
          <div>
            <dt>{common.col.size}</dt>
            <dd>{formatGib(vm.size_gb, language)}</dd>
          </div>
          <div>
            <dt>{common.col.node}</dt>
            <dd>{vm.node_name ?? "—"}</dd>
          </div>
          <div>
            <dt>{common.col.job}</dt>
            <dd>{jobText || common.noJob}</dd>
          </div>
        </dl>
        <h3 id="bay-versions">{text.chooseVersion}</h3>
        {failed ? (
          <p className="bay-note" data-tone="err">{text.versionsFailed}</p>
        ) : copies === null ? (
          <p className="bay-note">{t.restore.loading}</p>
        ) : own.length === 0 ? (
          <p className="bay-note">{text.noVersion}</p>
        ) : (
          <>
            <div role="radiogroup" aria-labelledby="bay-versions" className="bay-versions" onKeyDown={onKey}>
              {own.map((copy) => {
                const key = copyKey(copy);
                const usable = isSelectable(copy);
                return (
                  <label key={key} data-usable={usable ? "" : undefined} data-copy={copy.copy}>
                    <input type="radio" name="bay-version" checked={Boolean(picked) && copyKey(picked!) === key} disabled={!usable} onChange={() => setChosen(key)} />
                    <span data-disk-color={diskColor(vm.external_copies?.find((item) => item.disk_id === copy.disk_id)?.color) ?? "none"} data-disk-swatch="sm" title={copy.disk_name ?? t.restorePbs.place} />
                    <span className="bay-version-at">
                      {formatWhen(copy.at, language, now, t.dashboardV2)}
                      <span className="sr-only">{`, ${copy.disk_name ?? t.restorePbs.place}`}</span>
                    </span>
                    <span data-tone={isDamagedCopy(copy) ? "err" : undefined}>{why(copy)}</span>
                  </label>
                );
              })}
            </div>
            <p className="bay-note">{picked ? text.restoreHint : null}</p>
          </>
        )}
      </div>
      <footer className="bay-details-foot">
        <button type="button" className="bay-button bay-primary" disabled={!picked} onClick={() => picked && commands.restore({ guest: guestOf(vm), diskId: picked.disk_id ?? undefined, copy: picked.copy })} data-restore-version>
          <ArchiveRestore aria-hidden />
          {text.restoreVersion}
        </button>
      </footer>
    </div>
  );
}
