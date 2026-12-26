import { useEffect, useMemo, useState } from "react";

import { getRestoreCopies } from "../../api";
import type { TranslationDictionary } from "../../i18n";
import type { RestoreCopy, VirtualMachine } from "../../types";
import { useCommands } from "../commands";
import { copiesFor, copyKey, defaultCopy, isDamagedCopy, isSelectable } from "./restoreModel";

const guestOf = (vm: VirtualMachine) => `${vm.vm_type === "ct" ? "ct" : "vm"}/${vm.external_id}`;

/** The backups of a machine (on one disk, or everywhere), newest first, and the restore window on the chosen one. */
export function useMachineCopies(vm: VirtualMachine, vms: readonly VirtualMachine[], diskId?: number) {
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
  const own = useMemo(() => copiesFor(copies ?? [], guestOf(vm)).filter((copy) => diskId === undefined || copy.disk_id === diskId).sort((a, b) => (b.at ?? "").localeCompare(a.at ?? "")), [copies, vm, diskId]);
  const picked = own.find((copy) => copyKey(copy) === chosen && isSelectable(copy)) ?? defaultCopy(own);
  return {
    loaded: copies !== null,
    failed,
    own,
    picked,
    choose: (copy: RestoreCopy) => setChosen(copyKey(copy)),
    restore: () => {
      if (picked) commands.restore({ guest: guestOf(vm), diskId: picked.disk_id ?? undefined, copy: picked.copy });
    },
  };
}

/** What is known of a backup: damaged, only by hand, on an unplugged disk, read back or not. */
export function copyNote(copy: RestoreCopy, t: TranslationDictionary, words: { byHand: string; unplugged: string }): string {
  if (isDamagedCopy(copy)) return t.direct.verify.result[copy.verified as "damaged" | "read_error"];
  if (!copy.restorable) return words.byHand;
  if (!copy.connected) return words.unplugged;
  return copy.verified === "ok" ? t.restore.verified : t.restore.neverVerified;
}
