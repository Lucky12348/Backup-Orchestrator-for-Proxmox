import { useEffect, useMemo, useState } from "react";
import { HardDrive } from "lucide-react";
import { useLocation } from "react-router-dom";

import { useBackupMode } from "../../backupMode";
import type { Language, TranslationDictionary } from "../../i18n";
import type { ProxmoxBackupJob, VirtualMachine } from "../../types";
import type { MenuAction } from "../../ui/ActionMenu";
import { useErrorToast, useToast } from "../../ui/toast";
import { useNow } from "../../ui/useNow";
import { useCommands } from "../commands";
import { fill } from "../format";
import { jobLabel } from "./jobsModel";
import { editableJobs, filterResources, nextSelection, nodesOf, protectionCounts, vmid, type ResourceFilters } from "./resourcesModel";
import { useMachineMenu } from "./useMachineMenu";

export interface ResourcesViewProps {
  vms: VirtualMachine[];
  jobs: ProxmoxBackupJob[];
  language: Language;
  t: TranslationDictionary;
  onIgnore: (vm: VirtualMachine, ignored: boolean) => Promise<void> | void;
  onJobSelection: (jobId: string, vmids: number[]) => Promise<void> | void;
  now?: Date;
}

/** « Sauvegarde Proxmox → pbs-test · dim. 03:00 » (the raw id only in the job details). */
export function readableJob(job: ProxmoxBackupJob, t: TranslationDictionary, language: Language): string {
  return jobLabel(job, t.jobsV2.name, language);
}

/** Filters, selection, bulk actions and menu of the machines, whatever the style that arranges them. */
export function useResources({ vms, jobs, language, t, onIgnore, onJobSelection, now: fixedNow }: ResourcesViewProps) {
  // "today / yesterday" follow the clock even when the page stays open overnight.
  const now = useNow(fixedNow);
  const text = t.resourcesV2;
  const direct = useBackupMode() === "direct";
  const commands = useCommands();
  const { toast } = useToast();
  const toastError = useErrorToast(t);
  const location = useLocation();
  const [filters, setFilters] = useState<ResourceFilters>({ query: new URLSearchParams(location.search).get("q") ?? "", type: "", protection: "", node: "" });
  // B55: the ⌘K palette opens a VM/CT as /assets?q=<name>.
  useEffect(() => {
    const query = new URLSearchParams(location.search).get("q");
    if (query !== null) setFilters((current) => ({ ...current, query }));
  }, [location.search]);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [jobId, setJobId] = useState("");
  const [busy, setBusy] = useState(false);
  const shown = filterResources(vms, filters);
  const counts = protectionCounts(vms);
  const nodes = nodesOf(vms);
  const editable = editableJobs(jobs);
  const targetJob = editable.find((job) => job.job_id === jobId) ?? editable[0];
  const machineMenu = useMachineMenu({ targetJob, language, t, onIgnore, onJobSelection });
  const chosen = useMemo(() => vms.filter((vm) => selected.has(vm.id)), [vms, selected]);
  const set = (patch: Partial<ResourceFilters>) => setFilters((current) => ({ ...current, ...patch }));
  const allShownSelected = shown.length > 0 && shown.every((vm) => selected.has(vm.id));
  const [expanded, setExpanded] = useState<Set<number>>(new Set());

  /** Phase 5h: right click / ⋯ / long press / Shift+F10 on a row. */
  function resourceMenu(vm: VirtualMachine): MenuAction[] {
    const menu = t.menu.resource;
    return [
      {
        key: "copies",
        label: expanded.has(vm.id) ? menu.hideCopies : menu.copies,
        icon: HardDrive,
        disabled: !(vm.external_copies ?? []).length,
        onSelect: () => setExpanded((current) => {
          const next = new Set(current);
          if (next.has(vm.id)) next.delete(vm.id);
          else next.add(vm.id);
          return next;
        }),
      },
      ...machineMenu(vm),
    ];
  }

  function toggle(id: number) {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function bulk(action: "add" | "remove" | "ignore" | "include") {
    setBusy(true);
    try {
      if (action === "ignore" || action === "include") {
        for (const vm of chosen) if (vm.ignored !== (action === "ignore")) await onIgnore(vm, action === "ignore");
      } else if (targetJob) {
        const ids = chosen.map(vmid).filter((id): id is number => id !== null);
        await onJobSelection(targetJob.job_id, nextSelection(targetJob, ids, action));
      }
      toast({ tone: "success", title: fill(text.done, { n: chosen.length }) });
      setSelected(new Set());
    } catch (error) {
      toastError(error);
    } finally {
      setBusy(false);
    }
  }

  return { now, text, direct, commands, filters, set, selected, setSelected, toggle, shown, counts, nodes, editable, targetJob, setJobId, busy, bulk, allShownSelected, expanded, resourceMenu };
}
