import { ArchiveRestore } from "lucide-react";
import type { KeyboardEvent } from "react";

import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../components/ui/dialog";
import type { Language, TranslationDictionary } from "../../i18n";
import type { VirtualMachine } from "../../types";
import { CloseButton } from "../../ui/CloseButton";
import { useNow } from "../../ui/useNow";
import { formatBytes } from "../../units";
import { DiskTag } from "../disks/DiskTag";
import { fill, formatWhen } from "../format";
import { copyKey, isDamagedCopy, isSelectable } from "./restoreModel";
import { copyNote, useMachineCopies } from "./useMachineCopies";

/** What the dialog is about: a machine, on one disk or everywhere. */
export interface CopiesTarget {
  vm: VirtualMachine;
  disk?: { id: number; name: string };
}

/** The backups of a machine: choose one, then the restore window. */
export function MachineCopiesDialog({ target, ...rest }: { target: CopiesTarget | null; vms: readonly VirtualMachine[]; onClose: () => void; language: Language; t: TranslationDictionary }) {
  return (
    <Dialog open={target !== null} onOpenChange={(open) => (open ? undefined : rest.onClose())}>
      {target ? <Content key={`${target.vm.id}:${target.disk?.id}`} target={target} {...rest} /> : null}
    </Dialog>
  );
}

function Content({ target: { vm, disk }, vms, onClose, language, t }: { target: CopiesTarget; vms: readonly VirtualMachine[]; onClose: () => void; language: Language; t: TranslationDictionary }) {
  const text = t.restore.machineCopies;
  const now = useNow();
  const { loaded, failed, own, picked, choose, restore } = useMachineCopies(vm, vms, disk?.id);
  const start = () => {
    if (!picked) return;
    onClose();
    restore();
  };
  const onKey = (event: KeyboardEvent) => {
    if (event.key === "Enter") start();
  };
  return (
    <DialogContent className="max-w-[560px]" data-machine-copies={vm.id}>
      <header className="flex items-start gap-3 border-b border-solid border-border px-5 py-4">
        <div className="min-w-0 flex-1">
          <DialogTitle className="m-0 text-lg font-semibold [overflow-wrap:anywhere]">{vm.name}</DialogTitle>
          <DialogDescription className="m-0 text-[13px] text-muted">{disk ? fill(text.onDisk, { disk: disk.name }) : text.everywhere}</DialogDescription>
        </div>
        <CloseButton label={t.shell.close} onClick={onClose} />
      </header>
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-2">
        {failed ? (
          <p className="py-3 text-danger-text">{text.failed}</p>
        ) : !loaded ? (
          <p className="py-3 text-muted">{t.restore.loading}</p>
        ) : own.length === 0 ? (
          <p className="py-3 text-muted">{text.none}</p>
        ) : (
          <div role="radiogroup" aria-label={text.choose} onKeyDown={onKey}>
            {own.map((copy) => {
              const usable = isSelectable(copy);
              return (
                <label key={copyKey(copy)} className="flex min-h-[44px] flex-wrap items-center gap-x-3 gap-y-0.5 border-0 border-b border-solid border-border py-2" data-copy={copy.copy}>
                  <input type="radio" name="machine-copy" className="m-0 h-4 w-4 accent-accent" checked={picked !== null && copyKey(picked) === copyKey(copy)} disabled={!usable} onChange={() => choose(copy)} />
                  <span className={usable ? "font-medium" : "text-muted"}>{formatWhen(copy.at, language, now, t.dashboardV2)}</span>
                  {disk ? null : copy.disk_id === null ? <span className="text-muted">{t.restorePbs.place}</span> : <DiskTag id={copy.disk_id} fallback={copy.disk_name} t={t} />}
                  <span className="ml-auto text-muted">{copy.size_bytes ? formatBytes(copy.size_bytes, language) : ""}</span>
                  <span className={isDamagedCopy(copy) ? "font-semibold text-danger-text" : "text-muted"}>{copyNote(copy, t, text)}</span>
                </label>
              );
            })}
          </div>
        )}
      </div>
      <footer className="flex flex-wrap items-center gap-3 border-0 border-t border-solid border-border px-5 py-4">
        <span className="min-w-0 flex-[1_1_220px] text-[13px] text-muted">{picked ? text.hint : null}</span>
        <button type="button" disabled={!picked} onClick={start} className="inline-flex items-center gap-2 rounded-md border-0 bg-accent px-4 py-2 font-medium text-accent-fg hover:brightness-110 disabled:opacity-60" data-restore-copy>
          <ArchiveRestore className="h-4 w-4" aria-hidden />
          {text.restore}
        </button>
      </footer>
    </DialogContent>
  );
}
