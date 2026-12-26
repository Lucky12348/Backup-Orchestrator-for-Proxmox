import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, ArchiveRestore, HardDriveDownload, Loader2 } from "lucide-react";

import { getRestoreCopies, mountDirectDisk, previewRestore, startRestore } from "../../api";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../components/ui/dialog";
import { cn } from "../../components/ui/utils";
import { useBackupMode } from "../../backupMode";
import type { Language, TranslationDictionary } from "../../i18n";
import { openRunModal } from "../../runs/openRun";
import type { ExternalDisk, RestoreCopy, RestoreIssue, RestorePreview } from "../../types";
import { CloseButton } from "../../ui/CloseButton";
import { useErrorToast } from "../../ui/toast";
import { formatBytes } from "../../units";
import { directMessage, issueOf, shownOperation } from "../disks/directModel";
import { DiskTag } from "../disks/DiskTag";
import { fill, formatTime } from "../format";
import { canReplace, canStart, copiesFor, copyKey, defaultCopy, isDamagedCopy, isSelectable, issueDetail, machinesOf, storageValues, type RestoreTarget } from "./restoreModel";

const field = "w-full rounded-lg border border-solid border-border-strong bg-bg px-3 py-2 text-sm text-fg outline-none focus:border-accent";
const legend = "m-0 p-0 text-[13px] font-semibold text-fg";
const option = "flex items-start gap-2.5 rounded-md border border-solid p-2.5";

export function Commands({ commands, t }: { commands: readonly string[]; t: TranslationDictionary }) {
  if (!commands.length) return null;
  return (
    <span className="flex flex-col gap-1">
      <span className="text-xs opacity-80">{t.restore.command}</span>
      {commands.map((command) => (
        <code key={command} className="break-all font-mono text-xs">{command}</code>
      ))}
    </span>
  );
}

function Warning({ code, children }: { code: string; children: ReactNode }) {
  return (
    <div className="flex gap-2 rounded-md bg-warning/15 p-3 text-warning-text" data-warning={code}>
      <AlertTriangle className="mt-0.5 h-4 w-4 flex-none" />
      <span className="flex min-w-0 flex-col gap-1 [overflow-wrap:anywhere]">{children}</span>
    </div>
  );
}

/** PBS mode: a copy on an external disk is restored by hand, in Proxmox (docs/RESTORE.md). */
export function ByHand({ copy, t }: { copy: RestoreCopy; t: TranslationDictionary }) {
  const text = t.restorePbs;
  const datastore = copy.datastore ?? "";
  const command = (action: string) => <code className="block break-all font-mono text-xs text-fg">{`proxmox-backup-manager datastore ${action} ${datastore}`}</code>;
  return (
    <details className="text-xs text-muted" data-by-hand>
      <summary className="w-fit cursor-pointer hover:text-fg">{text.byHand}</summary>
      <ol className="m-0 mt-1.5 flex list-decimal flex-col gap-1.5 pl-5">
        <li>{fill(text.steps.plug, { disk: copy.disk_name ?? "" })}</li>
        <li>{text.steps.mount} {command("mount")}</li>
        <li>{fill(text.steps.storage, { datastore })}</li>
        <li className="[overflow-wrap:anywhere]">{fill(text.steps.restore, { copy: copy.copy })}</li>
        <li>{text.steps.after} {command("unmount")}</li>
      </ol>
    </details>
  );
}

/**
 * Restore a machine (Phase 8.5): which backup, a new machine or the existing
 * one, which storage, what will happen. The server examines each choice; the
 * run is then followed in the usual window.
 */
export function RestoreDialog({
  target,
  disks,
  onClose,
  onStarted,
  language,
  t,
}: {
  target: RestoreTarget | null;
  disks: ExternalDisk[];
  onClose: () => void;
  onStarted: () => Promise<void> | void;
  language: Language;
  t: TranslationDictionary;
}) {
  const text = t.restore;
  const direct = useBackupMode() === "direct";
  const reasons: Record<string, string> = direct ? text.reasons : { ...text.reasons, ...t.restorePbs.reasons };
  const toastError = useErrorToast(t);
  const content = useRef<HTMLDivElement | null>(null);
  const [copies, setCopies] = useState<RestoreCopy[] | null>(null);
  const [guest, setGuest] = useState<string | null>(null);
  const [chosen, setChosen] = useState<string | null>(null);
  const [replace, setReplace] = useState(false);
  const [vmid, setVmid] = useState("");
  const [storage, setStorage] = useState("");
  const [name, setName] = useState("");
  const [lose, setLose] = useState(false);
  const [eject, setEject] = useState(false);
  const [preview, setPreview] = useState<RestorePreview | null>(null);
  const [checking, setChecking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [round, setRound] = useState(0);

  // A disk plugged in, mounted or pulled out while the window is open.
  const diskStates = disks.map((disk) => `${disk.id}:${disk.connected}:${disk.handoff_status}:${disk.direct_disk?.state}`).join();

  useEffect(() => {
    if (!target) return;
    setCopies(null);
    setGuest(target.guest ?? null);
    setChosen(null);
    setReplace(Boolean(target.replace));
    setVmid(target.vmid ?? "");
    setStorage("");
    setName("");
    setLose(false);
    setEject(false);
    setPreview(null);
  }, [target]);

  useEffect(() => {
    if (!target) return;
    let cancelled = false;
    getRestoreCopies().then(
      (result) => !cancelled && setCopies(result),
      (error) => {
        if (cancelled) return;
        setCopies([]);
        toastError(error, reasons);
      },
    );
    return () => {
      cancelled = true;
    };
  }, [target, diskStates]); // eslint-disable-line react-hooks/exhaustive-deps

  const offered = useMemo(() => (copies ?? []).filter((copy) => target?.guest || target?.diskId === undefined || copy.disk_id === target.diskId), [copies, target]);
  const machines = useMemo(() => machinesOf(offered), [offered]);
  const own = useMemo(() => copiesFor(offered, guest, target?.diskId), [offered, guest, target]);
  const selected = own.find((copy) => copyKey(copy) === chosen && isSelectable(copy)) ?? defaultCopy(own, target?.copy);
  const key = selected ? copyKey(selected) : null;
  const disk = disks.find((item) => item.id === selected?.disk_id);
  const operation = disk ? shownOperation(disk) : null;

  // Every choice is examined by the server; only the last answer counts.
  useEffect(() => {
    if (!selected) {
      setPreview(null);
      return;
    }
    let cancelled = false;
    setChecking(true);
    const timer = window.setTimeout(
      () =>
        previewRestore({ disk_id: selected.disk_id, copy: selected.copy, replace, vmid: replace || !/^[1-9]\d{2,8}$/.test(vmid) ? null : vmid, storage: storage || null }).then(
          (result) => {
            if (cancelled) return;
            setPreview(result);
            setChecking(false);
          },
          (error) => {
            if (cancelled) return;
            setPreview(null);
            setChecking(false);
            toastError(error, { ...t.readiness, ...reasons });
          },
        ),
      250,
    );
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [key, replace, vmid, storage, round, diskStates]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!target) return null;

  const machine = machines.find((item) => item.guest === guest);
  const label = preview?.name ?? machine?.name ?? guest ?? "";
  const when = (iso: string | null) =>
    iso ? `${new Intl.DateTimeFormat(language === "fr" ? "fr-FR" : "en-GB", { dateStyle: "medium" }).format(new Date(iso))} ${formatTime(iso, language)}` : "?";
  const former = guest?.split("/")[1] ?? "";
  const badNumber = !replace && vmid !== "" && !/^[1-9]\d{2,8}$/.test(vmid);
  const ready = !checking && !busy && !badNumber && canStart(preview, name, lose);
  const mounting = operation?.status === "running" || busy;
  const left = text.left as Record<string, string>;
  const issues: RestoreIssue[] = preview ? (badNumber ? [{ code: "vmid_invalid", message: "" }] : preview.reasons) : [];

  function chooseGuest(next: string) {
    setGuest(next || null);
    setChosen(null);
    setReplace(false);
    setVmid("");
    setStorage("");
    setName("");
    setLose(false);
    setPreview(null);
  }

  async function mount() {
    if (!disk) return;
    setBusy(true);
    try {
      await mountDirectDisk(disk.id);
      await onStarted();
    } catch (error) {
      const issue = issueOf(error);
      const texts = t.direct.errors as Record<string, string>;
      toastError(error, issue && texts[issue.code] ? { [issue.code]: directMessage(issue, texts, language) } : undefined, { diskId: disk.id });
    } finally {
      setBusy(false);
    }
  }

  async function start() {
    if (!selected || !preview) return;
    setBusy(true);
    try {
      const run = await startRestore({
        disk_id: selected.disk_id,
        copy: selected.copy,
        replace,
        vmid: preview.vmid,
        storage: storage || null,
        confirm_name: replace ? name : null,
        snapshots: replace ? preview.snapshots : [],
        auto_eject_after_success: eject,
      });
      onClose();
      openRunModal(run.run_id);
      await onStarted();
    } catch (error) {
      toastError(error, { ...t.readiness, ...reasons }, { diskId: selected.disk_id ?? undefined });
      setRound((current) => current + 1); // what changed meanwhile is shown
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(value) => !value && onClose()}>
      <DialogContent
        ref={content}
        className="max-w-[560px] max-sm:top-3 max-sm:max-h-[calc(100dvh-24px)] max-sm:w-[calc(100%-16px)]"
        aria-describedby="restore-text"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          content.current?.focus({ preventScroll: true });
        }}
        data-restore
      >
        <div className="flex items-center gap-3 border-0 border-b border-solid border-border px-5 py-4">
          <DialogTitle className="m-0 min-w-0 flex-1 truncate text-[17px] font-semibold">{text.title}</DialogTitle>
          <CloseButton label={t.shell.close} onClick={onClose} />
        </div>
        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-5 py-4 text-[13px] leading-[1.45]">
          <DialogDescription id="restore-text" className="m-0 text-[13px] text-muted">{text.intro}</DialogDescription>

          {copies === null ? (
            <span role="status" className="flex items-center gap-2 text-faint">
              <Loader2 className="h-4 w-4 animate-spin" />
              {text.loading}
            </span>
          ) : !machines.length || (target.guest && !own.length) ? (
            <p className="m-0 text-faint" data-restore-none>{text.none}</p>
          ) : target.guest ? (
            <span className="text-[15px] font-medium text-fg" data-restore-guest={guest ?? ""}>
              {label} <span className="font-mono text-xs font-normal text-faint">{guest}</span>
              {machine && !machine.exists ? <span className="text-xs font-normal text-muted"> · {text.gone}</span> : null}
            </span>
          ) : (
            <label className="flex flex-col gap-1.5">
              <span className={legend}>{text.machine}</span>
              <select className={field} value={guest ?? ""} onChange={(event) => chooseGuest(event.target.value)} data-restore-machine>
                <option value="">{text.chooseMachine}</option>
                {machines.map((item) => (
                  <option key={item.guest} value={item.guest}>
                    {`${item.name ?? item.guest} (${item.guest})${item.exists ? "" : ` · ${text.gone}`}`}
                  </option>
                ))}
              </select>
            </label>
          )}

          {own.length ? (
            <fieldset className="m-0 flex min-w-0 flex-col gap-1.5 border-0 p-0">
              <legend className={cn(legend, "mb-1.5")}>{text.copies}</legend>
              <div className="flex max-h-[208px] flex-col gap-1.5 overflow-y-auto">
                {own.map((copy) => {
                  const id = copyKey(copy);
                  const usable = isSelectable(copy);
                  if (!copy.restorable)
                    return (
                      <div key={id} className={cn(option, "flex-col gap-1 border-border text-faint")} data-copy={copy.copy} data-not-restorable>
                        <span className="flex flex-wrap items-center gap-x-2">
                          <span className="font-medium">{when(copy.at)}</span>
                          <DiskTag id={copy.disk_id} fallback={copy.disk_name} t={t} />
                          {isDamagedCopy(copy) ? <span className="text-xs text-danger-text">{text.damaged}</span> : null}
                        </span>
                        {isDamagedCopy(copy) ? null : <ByHand copy={copy} t={t} />}
                      </div>
                    );
                  return (
                    <label key={id} className={cn(option, usable ? "cursor-pointer hover:bg-hover" : "text-faint", id === key ? "border-accent bg-accent/10" : "border-border")} data-copy={copy.copy}>
                      <input type="radio" name="restore-copy" className="m-0 mt-0.5" checked={id === key} disabled={!usable} onChange={() => setChosen(id)} />
                      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                        <span className="flex flex-wrap items-center gap-x-2">
                          <span className={cn("font-medium", usable && "text-fg")}>{when(copy.at)}</span>
                          <span className="text-muted">{formatBytes(copy.size_bytes, language)}</span>
                          {copy.disk_id === null ? <span className="text-muted">{fill(t.restorePbs.inDatastore, { datastore: copy.datastore ?? "" })}</span> : <DiskTag id={copy.disk_id} fallback={copy.disk_name} t={t} />}
                        </span>
                        <span className={cn("text-xs", isDamagedCopy(copy) ? "text-danger-text" : copy.verified === "ok" ? "text-success-text" : "text-muted")}>
                          {[isDamagedCopy(copy) ? text.damaged : copy.verified === "ok" ? text.verified : text.neverVerified, copy.foreign ? text.foreign : null].filter(Boolean).join(" · ")}
                        </span>
                        {copy.connected ? null : <span className="text-xs text-warning-text" data-plug-in>{fill(text.plugIn, { disk: copy.disk_name ?? "" })}</span>}
                      </span>
                    </label>
                  );
                })}
              </div>
            </fieldset>
          ) : null}

          {preview?.needs_mount ? (
            <span className="rounded-md bg-subtle p-3 text-fg" data-needs-mount>{text.mount}</span>
          ) : preview ? (
            <>
              <fieldset className="m-0 flex min-w-0 flex-col gap-1.5 border-0 p-0">
                <legend className={cn(legend, "mb-1.5")}>{text.destination}</legend>
                <label className={cn(option, "cursor-pointer", replace ? "border-border hover:bg-hover" : "border-accent bg-accent/10")}>
                  <input type="radio" name="restore-where" className="m-0 mt-0.5" checked={!replace} onChange={() => setReplace(false)} data-to-new />
                  <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <span className="font-medium text-fg">{text.toNew}</span>
                    <span className="text-xs text-muted">{text.toNewHelp}</span>
                  </span>
                </label>
                {!replace ? (
                  <div className="flex flex-wrap items-center gap-2.5 pl-1">
                    <label className="flex items-center gap-2 text-muted">
                      {text.number}
                      <input
                        className={cn(field, "w-32")}
                        inputMode="numeric"
                        maxLength={9}
                        value={vmid}
                        placeholder={preview.next_vmid ?? ""}
                        aria-invalid={badNumber}
                        onChange={(event) => setVmid(event.target.value.trim())}
                        data-restore-vmid
                      />
                    </label>
                    {!preview.original && former && (vmid || preview.next_vmid) !== former ? (
                      <button type="button" className="border-0 bg-transparent p-0 text-[13px] font-medium text-accent-text hover:underline" onClick={() => setVmid(former)}>
                        {fill(text.former, { vmid: former })}
                      </button>
                    ) : null}
                  </div>
                ) : null}
                {canReplace(preview) || replace ? (
                  <label className={cn(option, "cursor-pointer", replace ? "border-danger/60 bg-danger/10" : "border-border hover:bg-hover")}>
                    <input type="radio" name="restore-where" className="m-0 mt-0.5" checked={replace} onChange={() => setReplace(true)} data-to-replace />
                    <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                      <span className="font-medium text-fg">{fill(text.toReplace, { name: preview.original?.name ?? label, vmid: preview.original?.vmid ?? former })}</span>
                      <span className="text-xs text-muted">{direct ? text.toReplaceHelp : t.restorePbs.toReplaceHelp}</span>
                    </span>
                  </label>
                ) : null}
              </fieldset>

              {preview.storages.length ? (
                <label className="flex flex-col gap-1.5">
                  <span className={legend}>{text.storage}</span>
                  <select className={field} value={storage} onChange={(event) => setStorage(event.target.value)} data-restore-storage>
                    <option value="">{preview.original_available ? fill(text.originalStorage, { storages: preview.original_storages.join(", ") }) : text.chooseStorage}</option>
                    {preview.storages.map((item) => (
                      <option key={item.id} value={item.id}>{item.id}</option>
                    ))}
                  </select>
                  {preview.targets.map((item) => (
                    <span key={item.id} className="text-xs text-muted" data-space={item.id}>
                      {fill(text.space, { storage: item.id, needed: formatBytes(item.needed_bytes, language), free: formatBytes(item.free_bytes, language) })}
                    </span>
                  ))}
                </label>
              ) : null}
            </>
          ) : null}

          {preview && issues.length ? (
            <ul role="alert" className="m-0 flex list-none flex-col gap-2 rounded-md bg-danger/15 p-3 text-danger-text" data-blocking={issues.map((issue) => issue.code).join(",")}>
              {issues.map((issue) => (
                <li key={issue.code} className="flex flex-col gap-1 [overflow-wrap:anywhere]">
                  <span>{reasons[issue.code] ?? issue.message}</span>
                  {issueDetail(issue, language) ? <span className="font-mono text-xs">{issueDetail(issue, language)}</span> : null}
                  {issue.code === "volumes_missing"
                    ? preview.missing.map((item) => (
                        <span key={`${item.volume}${item.path}`} className="text-xs">{fill(left[item.reason] ?? left.added, { volume: item.volume, path: item.path })}</span>
                      ))
                    : null}
                  {storageValues(issue).length ? (
                    <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5 text-xs" data-storage-values>
                      {storageValues(issue).map(({ key: name, value }) => (
                        <Fragment key={name}>
                          <dt>{t.restorePbs.storageFields[name]}</dt>
                          <dd className={cn("m-0 break-all", value !== null && "font-mono")}>{value ?? t.restorePbs.storageNoNamespace}</dd>
                        </Fragment>
                      ))}
                    </dl>
                  ) : null}
                  {issue.code === "pbs_storage_missing" || issue.code === "pbs_storage_off" ? (
                    <button type="button" className="w-fit border-0 bg-transparent p-0 text-[13px] font-medium text-accent-text hover:underline" onClick={() => setRound((current) => current + 1)} data-check-again>
                      {t.restorePbs.again}
                    </button>
                  ) : null}
                  {issue.command ? <Commands commands={[issue.command]} t={t} /> : null}
                </li>
              ))}
            </ul>
          ) : null}

          {preview && !preview.needs_mount && !issues.length ? (
            <section className="flex flex-col gap-2.5" aria-labelledby="restore-summary">
              <h3 id="restore-summary" className={legend}>{text.summary}</h3>
              <span className={cn("rounded-md p-3", replace ? "bg-danger/15 text-danger-text" : "bg-subtle text-fg")} data-summary>
                {fill(replace ? text.summaryReplace : text.summaryNew, { name: replace ? preview.current_name ?? "" : label, vmid: preview.vmid ?? "", date: when(preview.at) })}
                {preview.unique ? ` ${text.newMac}` : ""}
              </span>
              {preview.foreign ? <span className="text-muted">{text.foreignText}</span> : direct && !preview.verified && !replace ? <span className="text-muted">{text.readFirst}</span> : null}
              {preview.warnings.map((item) => (
                <Warning key={item.code} code={item.code}>{(text.warnings as Record<string, string>)[item.code] ?? item.message}</Warning>
              ))}
              {preview.not_restored.length ? (
                <Warning code="not_restored">
                  <b>{text.notRestored}</b>
                  {preview.not_restored.map((item) => (
                    <span key={`${item.volume}${item.path}`}>{fill(left[item.reason] ?? left.added, { volume: item.volume, path: item.path })}</span>
                  ))}
                </Warning>
              ) : null}
              {replace ? (
                <label className="flex flex-col gap-1.5 text-fg">
                  <span className="[overflow-wrap:anywhere]">{fill(text.typeName, { name: preview.current_name ?? "" })}</span>
                  <input className={field} value={name} aria-label={text.nameLabel} autoComplete="off" autoCapitalize="off" spellCheck={false} onChange={(event) => setName(event.target.value)} data-restore-name />
                </label>
              ) : null}
              {replace && preview.snapshots.length ? (
                <label className="flex items-start gap-2.5 text-fg">
                  <input type="checkbox" className="m-0 mt-0.5" checked={lose} onChange={(event) => setLose(event.target.checked)} />
                  <span className="[overflow-wrap:anywhere]">{fill(text.snapshots, { names: preview.snapshots.join(", ") })}</span>
                </label>
              ) : null}
              {direct ? (
                <label className="flex items-center gap-2.5 text-fg">
                  <input type="checkbox" className="m-0" checked={eject} onChange={(event) => setEject(event.target.checked)} />
                  {text.eject}
                </label>
              ) : null}
            </section>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2 border-0 border-t border-solid border-border px-5 py-3.5">
          {checking ? (
            <span role="status" className="mr-auto flex items-center gap-2 text-[13px] text-faint">
              <Loader2 className="h-4 w-4 animate-spin" />
              {text.checking}
            </span>
          ) : null}
          <button type="button" onClick={onClose} className="rounded-lg border border-solid border-border bg-subtle px-3.5 py-2 text-sm font-medium text-fg hover:brightness-110">
            {t.confirmDialogs.cancel}
          </button>
          {preview?.needs_mount && !preview.reasons.length ? (
            <button type="button" disabled={mounting} onClick={() => void mount()} className="flex items-center gap-2 rounded-lg border-0 bg-accent px-3.5 py-2 text-sm font-medium text-accent-fg hover:brightness-110 disabled:opacity-50" data-restore-mount>
              {mounting ? <Loader2 className="h-4 w-4 animate-spin" /> : <HardDriveDownload className="h-4 w-4" />}
              {disk?.direct_disk?.encrypted ? text.unlockAction : text.mountAction}
            </button>
          ) : (
            <button
              type="button"
              disabled={!ready}
              onClick={() => void start()}
              className={cn("flex items-center gap-2 rounded-lg border-0 px-3.5 py-2 text-sm font-medium hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50", replace ? "bg-danger text-white" : "bg-accent text-accent-fg")}
              data-restore-start
            >
              {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArchiveRestore className="h-4 w-4" />}
              {replace ? text.startReplace : text.start}
            </button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
