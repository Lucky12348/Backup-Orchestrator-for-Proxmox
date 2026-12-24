import { Play, Trash2 } from "lucide-react";
import { useState } from "react";

import { deleteDamagedCopy, runExternalBackup } from "../../api";
import type { Language, TranslationDictionary } from "../../i18n";
import { openRunModal } from "../../runs/openRun";
import type { DamagedSnapshot, ExternalDisk } from "../../types";
import { useConfirm } from "../../ui/confirm";
import { useErrorToast, useToast } from "../../ui/toast";
import { fill, formatDay, formatTime } from "../format";

const button =
  "flex items-center gap-1.5 rounded-md border border-solid border-border bg-surface px-2.5 py-1 text-xs font-medium text-fg hover:bg-hover disabled:cursor-not-allowed disabled:opacity-50";

/** Direct mode: the backups that cannot be used. There is no second copy to
 *  repair them from: back the machine up again, then delete the damaged file. */
export function DamagedCopies({ disk, busy, language, t, onChanged }: { disk: ExternalDisk; busy: boolean; language: Language; t: TranslationDictionary; onChanged: () => Promise<void> | void }) {
  const text = t.direct.verify;
  const confirm = useConfirm();
  const { toast } = useToast();
  const toastError = useErrorToast(t);
  const [working, setWorking] = useState(false);
  const items = disk.damaged_snapshots ?? [];
  if (!items.length) return null;
  const mounted = disk.connected && disk.direct_disk?.state === "mounted";

  async function run(task: () => Promise<unknown>) {
    setWorking(true);
    try {
      await task();
      await onChanged();
    } catch (error) {
      toastError(error, { ...t.readiness, ...t.direct.errors }, { diskId: disk.id });
    } finally {
      setWorking(false);
    }
  }
  const backupAgain = (guest: string) =>
    run(async () => openRunModal((await runExternalBackup(disk.id, false, { verifyAfterBackup: true, vmGroups: [guest] })).id));
  async function remove(item: DamagedSnapshot) {
    const id = item.copy_id;
    if (id === undefined || !(await confirm({ title: text.deleteTitle, description: fill(text.deleteText, { file: item.file ?? "" }), confirmLabel: text.delete, tone: "danger" }))) return;
    await run(async () => {
      await deleteDamagedCopy(disk.id, id);
      toast({ tone: "success", title: text.deleted, diskId: disk.id });
    });
  }

  return (
    <div role="alert" className="flex flex-col gap-2.5 rounded-lg bg-danger/15 p-4 text-[13px] leading-[1.45] text-danger-text" data-damaged={items.length}>
      <b>{fill(text.damagedTitle, { n: items.length })}</b>
      <span>{text.damagedText}</span>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {items.map((item) => (
          <li key={item.copy_id} className="flex flex-wrap items-center gap-2">
            <span className="font-mono">{item.group}</span>
            {item.time ? <span>{`${formatDay(item.time, language)} ${formatTime(item.time, language)}`}</span> : null}
            <span className="flex-1 font-medium">{item.kind ? text.kind[item.kind] : null}</span>
            <button type="button" className={button} disabled={working || busy || !disk.connected} onClick={() => void backupAgain(item.group)}>
              <Play className="h-3.5 w-3.5" />
              {fill(text.backupAgain, { guest: item.group })}
            </button>
            <button type="button" className={button} disabled={working || busy || !mounted} title={mounted ? undefined : text.needsMount} onClick={() => void remove(item)} data-delete-copy={item.copy_id}>
              <Trash2 className="h-3.5 w-3.5" />
              {text.delete}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
