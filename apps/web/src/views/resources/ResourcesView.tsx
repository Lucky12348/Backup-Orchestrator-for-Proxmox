import { Fragment } from "react";
import { ArchiveRestore, Search } from "lucide-react";
import { Link } from "react-router-dom";

import { cn } from "../../components/ui/utils";
import type { Language, TranslationDictionary } from "../../i18n";
import { PageBar } from "../../shell/areas";
import type { ExternalCopy } from "../../types";
import { ActionMenuArea, ActionMenuButton } from "../../ui/ActionMenu";
import { PageTitle } from "../../ui/PageTitle";
import { DOT_COLOR, StatusDot, type DotTone } from "../../ui/StatusDot";
import { formatGib } from "../../units";
import { DiskTag } from "../disks/DiskTag";
import { fill, formatWhen } from "../format";
import { PROTECTIONS, jobsFor, protectionOf, type Protection, type ResourceFilters } from "./resourcesModel";
import { readableJob, useResources, type ResourcesViewProps } from "./useResources";

const PROTECTION_TONE: Record<Protection, DotTone> = { protected: "ok", unprotected: "err", ignored: "off", infrastructure: "off" };

const select = "h-8 rounded-lg border border-solid border-border bg-subtle px-2 text-[13px] text-fg outline-none focus:border-accent";
const ghost = "rounded-lg border border-solid border-border bg-subtle px-3 py-1.5 text-[13px] font-medium text-fg hover:brightness-110 disabled:opacity-50";

export function ProtectionBadge({ protection, t }: { protection: Protection; t: TranslationDictionary }) {
  return (
    <StatusDot tone={PROTECTION_TONE[protection]} data-protection={protection}>
      {t.resourcesV2.protection[protection]}
    </StatusDot>
  );
}

export function ResourcesView(props: ResourcesViewProps) {
  const { vms, jobs, language, t } = props;
  const { now, text, commands, filters, set, selected, setSelected, toggle, shown, counts, nodes, editable, targetJob, setJobId, busy, bulk, allShownSelected, expanded, resourceMenu } = useResources(props);

  return (
    <div className="flex flex-col gap-4">
      <PageBar>
        <PageTitle tip={text.info}>{text.title}</PageTitle>
        <span className="flex-1" />
        {/* Also the machines deleted from Proxmox: they are in no line below. */}
        <button type="button" className={cn(ghost, "flex items-center gap-2")} onClick={() => commands.restore({})} data-restore-any>
          <ArchiveRestore className="h-4 w-4" />
          {t.restore.button}
        </button>
        <span className="flex flex-wrap gap-1.5">
          {PROTECTIONS.map((protection) => (
            <button
              key={protection}
              type="button"
              onClick={() => set({ protection: filters.protection === protection ? "" : protection })}
              aria-pressed={filters.protection === protection}
              className={cn(
                "flex items-center gap-1.5 rounded-md border border-solid px-2.5 py-1 text-[13px]",
                filters.protection === protection ? "border-border-strong bg-hover text-fg" : "border-border bg-transparent text-muted hover:text-fg",
              )}
            >
              <span aria-hidden className={cn("h-[7px] w-[7px] rounded-full", DOT_COLOR[PROTECTION_TONE[protection]])} />
              {t.resourcesV2.protection[protection]} · {counts[protection]}
            </button>
          ))}
        </span>
      </PageBar>

      <div role="group" aria-label={text.filters} className="flex flex-wrap items-center gap-2">
        <label className="flex h-8 min-w-[220px] flex-1 items-center gap-2 rounded-lg border border-solid border-border bg-subtle px-2.5 text-faint sm:max-w-[320px]">
          <Search className="h-3.5 w-3.5" />
          <input
            aria-label={text.search}
            placeholder={text.search}
            value={filters.query}
            onChange={(event) => set({ query: event.target.value })}
            className="min-w-0 flex-1 border-0 bg-transparent text-[13px] text-fg outline-none placeholder:text-faint"
          />
        </label>
        <select aria-label={text.allTypes} className={select} value={filters.type} onChange={(event) => set({ type: event.target.value as ResourceFilters["type"] })}>
          <option value="">{text.allTypes}</option>
          <option value="vm">{text.type.vm}</option>
          <option value="ct">{text.type.ct}</option>
        </select>
        <select aria-label={text.allStates} className={select} value={filters.protection} onChange={(event) => set({ protection: event.target.value as ResourceFilters["protection"] })}>
          <option value="">{text.allStates}</option>
          {PROTECTIONS.map((protection) => (
            <option key={protection} value={protection}>
              {text.protection[protection]}
            </option>
          ))}
        </select>
        {nodes.length > 1 ? (
          <select aria-label={text.allNodes} className={select} value={filters.node} onChange={(event) => set({ node: event.target.value })}>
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
        <div role="region" aria-label={text.bulk} className="flex flex-wrap items-center gap-2 rounded-xl border border-solid border-accent/40 bg-accent/10 px-4 py-2.5" data-bulk={selected.size}>
          <span className="text-[13px] font-medium">{fill(text.selected, { n: selected.size })}</span>
          <span className="flex-1" />
          {editable.length ? (
            <>
              <select aria-label={text.job} className={select} value={targetJob?.job_id ?? ""} onChange={(event) => setJobId(event.target.value)}>
                {editable.map((job) => (
                  <option key={job.job_id} value={job.job_id}>
                    {readableJob(job, t, language)}
                  </option>
                ))}
              </select>
              <button type="button" disabled={busy} className={ghost} onClick={() => void bulk("add")}>
                {text.addToJob}
              </button>
              <button type="button" disabled={busy} className={ghost} onClick={() => void bulk("remove")}>
                {text.removeFromJob}
              </button>
            </>
          ) : null}
          <button type="button" disabled={busy} className={ghost} onClick={() => void bulk("ignore")}>
            {text.ignore}
          </button>
          <button type="button" disabled={busy} className={ghost} onClick={() => void bulk("include")}>
            {text.include}
          </button>
          <button type="button" className="border-0 bg-transparent px-1 text-[13px] text-muted hover:text-fg" onClick={() => setSelected(new Set())}>
            {text.clear}
          </button>
        </div>
      ) : null}

      <section className="relative overflow-x-auto rounded-lg border border-solid border-border bg-surface">
        {shown.length === 0 ? (
          <p className="m-0 px-5 py-8 text-center text-[13px] text-faint">{vms.length ? text.noMatch : text.empty}</p>
        ) : (
          <table className="w-full min-w-[900px] border-collapse text-[13px]">
            <thead>
              <tr className="bg-subtle text-left text-[13px] text-muted">
                <th className="w-10 border-0 border-b border-solid border-border px-4 py-2">
                  <input
                    type="checkbox"
                    aria-label={text.selectAll}
                    checked={allShownSelected}
                    onChange={() => setSelected(allShownSelected ? new Set() : new Set(shown.map((vm) => vm.id)))}
                    className="m-0 h-4 w-4"
                  />
                </th>
                {[text.col.name, text.col.type, text.col.node, text.col.state, text.col.protection, text.col.size, text.col.lastCopy, text.col.onDisks, text.col.job].map((label) => (
                  <th key={label} className="whitespace-nowrap border-0 border-b border-solid border-border px-3 py-2 font-medium">
                    {label}
                  </th>
                ))}
                <th className="w-10 border-0 border-b border-solid border-border px-2 py-2">
                  <span className="sr-only">{t.menu.actions}</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {shown.map((vm) => {
                const protection = protectionOf(vm);
                const jobText = jobsFor(vm, jobs)
                  .map((job) => readableJob(job, t, language))
                  .join(", ");
                const actions = resourceMenu(vm);
                const menuLabel = fill(t.menu.label, { name: vm.name });
                return (
                  <Fragment key={vm.id}>
                  <ActionMenuArea
                    as="tr"
                    actions={actions}
                    label={menuLabel}
                    data-vm={vm.id}
                    className={cn("outline-none hover:bg-subtle focus-visible:bg-subtle", (protection === "ignored" || protection === "infrastructure") && "text-muted")}
                  >
                    <td className="border-0 border-b border-solid border-border px-4 py-2.5">
                      <input type="checkbox" aria-label={fill(text.selectOne, { name: vm.name })} checked={selected.has(vm.id)} onChange={() => toggle(vm.id)} className="m-0 h-4 w-4" />
                    </td>
                    <td className="border-0 border-b border-solid border-border px-3 py-2.5">
                      <span className="flex items-center gap-2">
                        <span className="text-xs text-faint">{vm.external_id ?? "—"}</span>
                        <span className="font-medium text-fg">{vm.name}</span>
                      </span>
                    </td>
                    <td className="border-0 border-b border-solid border-border px-3 py-2.5">
                      <span className="rounded bg-subtle px-1.5 py-0.5 text-[11px] font-semibold uppercase text-muted">{vm.vm_type === "ct" ? text.type.ct : text.type.vm}</span>
                    </td>
                    <td className="border-0 border-b border-solid border-border px-3 py-2.5 text-muted">{vm.node_name ?? "—"}</td>
                    <td className="border-0 border-b border-solid border-border px-3 py-2.5">
                      <span className="flex items-center gap-1.5 text-muted">
                        <span className={cn("h-1.5 w-1.5 rounded-full", vm.runtime_status === "running" ? "bg-success" : "bg-faint")} />
                        {vm.runtime_status === "running" ? text.running : vm.runtime_status ? text.stopped : "—"}
                      </span>
                    </td>
                    <td className="border-0 border-b border-solid border-border px-3 py-2.5">
                      <ProtectionBadge protection={protection} t={t} />
                    </td>
                    <td className="whitespace-nowrap border-0 border-b border-solid border-border px-3 py-2.5 text-xs text-muted">{formatGib(vm.size_gb, language)}</td>
                    <td className="whitespace-nowrap border-0 border-b border-solid border-border px-3 py-2.5 text-muted">
                      {formatWhen(vm.last_external_copy_at ?? null, language, now, t.dashboardV2)}
                    </td>
                    <td className="border-0 border-b border-solid border-border px-3 py-2.5" data-copies={(vm.external_copies ?? []).length}>
                      <DiskCopies copies={vm.external_copies ?? []} language={language} now={now} t={t} />
                    </td>
                    <td className="border-0 border-b border-solid border-border px-3 py-2.5 text-muted">
                      {jobText || <span className="text-faint">{text.noJob}</span>}
                    </td>
                    <td className="border-0 border-b border-solid border-border px-2 py-1.5">
                      <ActionMenuButton actions={actions} label={menuLabel} />
                    </td>
                  </ActionMenuArea>
                  {expanded.has(vm.id) ? (
                    <tr data-copies-of={vm.id}>
                      <td colSpan={11} className="border-0 border-b border-solid border-border bg-subtle/50 px-4 py-3">
                        <AllCopies copies={vm.external_copies ?? []} language={language} now={now} t={t} />
                      </td>
                    </tr>
                  ) : null}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        )}
      </section>
    </div>
  );
}

/** Phase 5f: the rotation disks holding a copy of this VM/CT, newest first. */
export function DiskCopies({ copies, language, now, t }: { copies: ExternalCopy[]; language: Language; now: Date; t: TranslationDictionary }) {
  if (!copies.length) return <span className="text-faint">{t.resourcesV2.noDiskCopy}</span>;
  const shown = copies.slice(0, 3);
  const more = copies.length - shown.length;
  return (
    <div className="flex flex-col gap-1">
      {shown.map((copy) => {
        return (
          <Link
            key={copy.disk_id}
            to={`/disks/${copy.disk_id}`}
            title={fill(copy.source === "runs" ? t.resourcesV2.copyFromRuns : t.resourcesV2.copyAsOf, {
              when: formatWhen(copy.source === "runs" ? copy.newest : copy.cached_at, language, now, t.dashboardV2),
            })}
            data-source={copy.source ?? "contents"}
            className="flex items-center gap-1.5 whitespace-nowrap text-xs text-muted no-underline hover:text-fg"
          >
            <DiskTag id={copy.disk_id} fallback={copy.disk_name} color={copy.color} t={t} nameClassName="font-medium text-fg" />
            {copy.newest ? <span>{formatWhen(copy.newest, language, now, t.dashboardV2)}</span> : null}
            {copy.damaged ? <span className="text-danger-text" data-damaged-versions={copy.damaged}>{fill(t.direct.verify.count, { n: copy.damaged })}</span> : null}
          </Link>
        );
      })}
      {more > 0 ? <span className="text-xs text-faint">{fill(t.resourcesV2.moreDisks, { n: more })}</span> : null}
    </div>
  );
}

/** "See its copies per disk" (context menu): every disk holding a copy. */
function AllCopies({ copies, language, now, t }: { copies: ExternalCopy[]; language: Language; now: Date; t: TranslationDictionary }) {
  return (
    <ul className="m-0 flex list-none flex-col gap-1.5 p-0" aria-label={t.menu.resource.copies}>
      {copies.map((copy) => (
        <li key={copy.disk_id} className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px]">
          <Link to={`/disks/${copy.disk_id}`} className="min-w-0 text-fg no-underline hover:underline">
            <DiskTag id={copy.disk_id} fallback={copy.disk_name} t={t} size="sm" secondary nameClassName="font-medium" />
          </Link>
          {copy.newest ? <span className="text-muted">{fill(t.menu.resource.newest, { when: formatWhen(copy.newest, language, now, t.dashboardV2) })}</span> : null}
          {copy.damaged ? <span className="text-danger-text">{fill(t.direct.verify.count, { n: copy.damaged })}</span> : null}
          {copy.versions != null ? <span className="text-faint">{fill(t.menu.resource.versions, { n: copy.versions })}</span> : null}
        </li>
      ))}
    </ul>
  );
}
