import { useState } from "react";
import { HardDriveDownload, KeyRound, Loader2, LockOpen, Wrench } from "lucide-react";

import { mountDirectDisk } from "../../api";
import type { Language, TranslationDictionary } from "../../i18n";
import { languageOf } from "../../i18nDirect";
import type { ExternalDisk } from "../../types";
import { useErrorToast } from "../../ui/toast";
import { useBackupMode } from "../../backupMode";
import { useCommands } from "../commands";
import { fill } from "../format";
import { TechnicalDetail } from "./TechnicalDetail";
import { DIRECT_TONE, directActions, directMessage, directView, issueOf, shownOperation, type DirectAction } from "./directModel";
import { STATUS_TONE, type DiskUiStatus, type Tone } from "./diskModel";

const primary = "flex items-center justify-center gap-2 rounded-lg border-0 bg-accent px-3.5 py-2.5 text-sm font-medium text-accent-fg hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50";
const secondary = "flex items-center justify-center gap-2 rounded-lg border border-solid border-border bg-subtle px-3 py-2 text-[13px] font-medium text-fg hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50";

/** The state of a disk as the pages show it: the common status, or in the
 *  direct mode what the disk is on the Proxmox host. */
export function useDiskState(t: TranslationDictionary): (disk: ExternalDisk, status: DiskUiStatus) => { label: string; summary: string; tone: Tone; busy: boolean } {
  const mode = useBackupMode();
  return (disk, status) => {
    const common = { label: t.disksV2.status[status], summary: t.disksV2.summary[status] as string, tone: STATUS_TONE[status], busy: status === "running" };
    if (mode === "pbs") return common;
    const text = t.direct;
    const view = directView(disk, status);
    if (view === "busy") {
      const labels = text.busy as Record<string, string>;
      return { label: labels[shownOperation(disk)?.kind ?? ""] ?? common.label, summary: text.summary.busy, tone: "run", busy: true };
    }
    if (view) return { label: text.state[view], summary: text.summary[view], tone: DIRECT_TONE[view], busy: false };
    return status === "new" || status === "pulled" ? { ...common, summary: text.summary[status] } : common;
  };
}

/** Prepare, mount, new recovery key: the same for the buttons and the ⋯ menu.
 *  Mounting asks nothing; the others open their dialog. */
export function useDirectAction(disk: ExternalDisk | undefined, t: TranslationDictionary) {
  const commands = useCommands();
  const toastError = useErrorToast(t);
  return async (action: DirectAction) => {
    if (!disk) return;
    if (action !== "mount") {
      commands.direct(action === "recoveryKey" ? "recoveryKey" : "prepare", disk);
      return;
    }
    try {
      await mountDirectDisk(disk.id);
      await commands.refresh();
    } catch (error) {
      const issue = issueOf(error);
      const texts = t.direct.errors as Record<string, string>;
      toastError(error, issue && texts[issue.code] ? { [issue.code]: directMessage(issue, texts, languageOf(t)) } : undefined, { diskId: disk.id });
    }
  };
}

export function directActionLabel(action: DirectAction, disk: ExternalDisk, t: TranslationDictionary): string {
  const text = t.direct.action;
  if (action === "prepare") return disk.direct_disk?.resumable ? text.resume : text.prepare;
  if (action === "mount") return disk.direct_disk?.encrypted ? text.unlockMount : text.mount;
  return text[action];
}

/** Direct mode: the operation in progress or its failure, then what to do next. */
export function DirectPanel({ disk, status, language, t, className }: { disk: ExternalDisk; status: DiskUiStatus; language: Language; t: TranslationDictionary; className?: string }) {
  const text = t.direct;
  const act = useDirectAction(disk, t);
  const [mounting, setMounting] = useState(false);
  const info = disk.direct_disk ?? null;
  const operation = shownOperation(disk);
  const view = directView(disk, status);
  const MountIcon = info?.encrypted ? LockOpen : HardDriveDownload;
  const actions = view === "busy" ? [] : directActions(disk, status);
  const main = actions.find((action) => action === "prepare" || action === "mount");
  const errors = text.errors as Record<string, string>;
  const failed = operation?.status === "failed" && disk.connected ? operation : null;
  const recoveryMissing = view !== null && view !== "busy" && view !== "unprepared" && info?.encrypted && !info.recovery_set;

  async function mount() {
    setMounting(true);
    await act("mount");
    setMounting(false);
  }

  const problem = view === "mounted" && Boolean(info?.storage_error) && !failed;
  // Mounted and healthy: nothing to say nor to do here, the backup button is below.
  if (!failed && !recoveryMissing && !problem && !main && view !== "busy") return null;
  return (
    <div className={className ?? "flex flex-col gap-2.5 border-0 border-b border-solid border-border p-4 text-[13px] leading-[1.45]"} data-direct={view ?? status}>
      {view === "busy" && operation ? (
        <span role="status" className="flex items-center gap-2 text-sm text-fg" data-step={operation.step}>
          <Loader2 className="h-4 w-4 animate-spin text-accent-text" />
          {(text.step as Record<string, string>)[operation.step] ?? (text.busy as Record<string, string>)[operation.kind]}
        </span>
      ) : null}
      {failed ? (
        <div role="alert" className="flex flex-col gap-1 rounded-md bg-danger/15 p-3 text-danger-text" data-failed={failed.code}>
          <b>{(text.failedTitle as Record<string, string>)[failed.kind]}</b>
          <span>{directMessage({ code: failed.code ?? "unexpected", message: failed.message ?? "", params: failed.params }, errors, language)}</span>
          <TechnicalDetail params={failed.params} t={t} />
          {failed.kind === "prepare" && info?.resumable ? <span>{text.resumeHint}</span> : null}
        </div>
      ) : null}
      {view === "unprepared" && info?.volume_missing ? <span className="text-warning-text">{text.volumeMissing}</span> : null}
      {recoveryMissing ? (
        <div className="flex flex-col items-start gap-2 rounded-md bg-warning/15 p-3 text-warning-text" data-recovery-missing>
          <span>{text.recoveryMissing}</span>
          <button type="button" className={secondary} onClick={() => void act("recoveryKey")}>
            <KeyRound className="h-4 w-4" />
            {text.action.recoveryKey}
          </button>
        </div>
      ) : null}
      {problem && info?.storage_error ? (
        <span className="text-warning-text" data-storage-error={info.storage_error}>
          {fill(text.storageProblem, { reason: directMessage({ code: info.storage_error, message: info.storage_error, params: { storage: info.storage_id } }, errors, language) })}
        </span>
      ) : null}
      {main === "prepare" ? (
        <button type="button" className={primary} onClick={() => void act("prepare")} data-action="prepare">
          <Wrench className="h-4 w-4" />
          {directActionLabel("prepare", disk, t)}
        </button>
      ) : main === "mount" ? (
        <button type="button" className={primary} disabled={mounting} onClick={() => void mount()} data-action="mount">
          {mounting ? <Loader2 className="h-4 w-4 animate-spin" /> : <MountIcon className="h-4 w-4" />}
          {directActionLabel("mount", disk, t)}
        </button>
      ) : null}
    </div>
  );
}
