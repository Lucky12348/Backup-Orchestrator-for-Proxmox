import { useEffect, useState } from "react";
import { ArchiveRestore, ExternalLink, EyeOff, Shield } from "lucide-react";

import { getProxmoxApiUrl } from "../../api";
import { useBackupMode } from "../../backupMode";
import type { Language, TranslationDictionary } from "../../i18n";
import type { ProxmoxBackupJob, VirtualMachine } from "../../types";
import type { MenuAction } from "../../ui/ActionMenu";
import { useErrorToast, useToast } from "../../ui/toast";
import { useCommands } from "../commands";
import { fill } from "../format";
import { jobLabel } from "./jobsModel";
import { nextSelection, pveGuestUrl, vmid } from "./resourcesModel";

/** What the menu of a machine offers, wherever the machine is shown. */
export function useMachineMenu({
  targetJob,
  language,
  t,
  onIgnore,
  onJobSelection,
}: {
  targetJob: ProxmoxBackupJob | undefined;
  language: Language;
  t: TranslationDictionary;
  onIgnore: (vm: VirtualMachine, ignored: boolean) => Promise<void> | void;
  onJobSelection: (jobId: string, vmids: number[]) => Promise<void> | void;
}): (vm: VirtualMachine) => MenuAction[] {
  const text = t.resourcesV2;
  const direct = useBackupMode() === "direct";
  const commands = useCommands();
  const { toast } = useToast();
  const toastError = useErrorToast(t);
  const [pveUrl, setPveUrl] = useState<string | null>(null);
  useEffect(() => {
    getProxmoxApiUrl().then(setPveUrl, () => setPveUrl(null));
  }, []);
  const guard = async (task: () => Promise<void> | void) => {
    try {
      await task();
    } catch (error) {
      toastError(error);
    }
  };
  return (vm) => {
    const menu = t.menu.resource;
    const id = vmid(vm);
    const inJob = Boolean(targetJob && id !== null && targetJob.selected_vmids.includes(id));
    const link = pveGuestUrl(pveUrl, vm);
    const readableJob = (job: ProxmoxBackupJob) => jobLabel(job, t.jobsV2.name, language);
    return [
      // PBS mode: the backups are in PBS, with or without an external copy.
      { key: "restore", label: t.restore.action, icon: ArchiveRestore, disabled: id === null || (direct && !(vm.external_copies ?? []).length), onSelect: () => commands.restore({ guest: `${vm.vm_type === "ct" ? "ct" : "vm"}/${id}` }) },
      { key: "pve", label: menu.openPve, icon: ExternalLink, disabled: !link, onSelect: () => void window.open(link ?? "", "_blank", "noopener,noreferrer") },
      {
        key: "protect",
        label: targetJob ? fill(inJob ? menu.unprotect : menu.protect, { job: readableJob(targetJob) }) : menu.noJob,
        icon: Shield,
        disabled: !targetJob || id === null || vm.ignored,
        confirm: inJob ? { title: fill(menu.unprotect, { job: targetJob ? readableJob(targetJob) : "" }), description: menu.unprotectText, confirmLabel: menu.confirm } : undefined,
        onSelect: () =>
          guard(async () => {
            if (!targetJob || id === null) return;
            await onJobSelection(targetJob.job_id, nextSelection(targetJob, [id], inJob ? "remove" : "add"));
            toast({ tone: "success", title: fill(text.done, { n: 1 }) });
          }),
      },
      {
        key: "ignore",
        label: vm.ignored ? text.include : text.ignore,
        icon: EyeOff,
        danger: !vm.ignored,
        confirm: vm.ignored ? undefined : { title: fill(menu.ignoreTitle, { name: vm.name }), description: menu.ignoreText, confirmLabel: text.ignore },
        onSelect: () =>
          guard(async () => {
            await onIgnore(vm, !vm.ignored);
            toast({ tone: "success", title: fill(text.done, { n: 1 }) });
          }),
      },
    ];
  };
}
