import { Fragment, useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { AlertTriangle, Copy, Download, Loader2, RefreshCw } from "lucide-react";

import { inspectDirectDisk, prepareDirectDisk, replaceRecoveryKey } from "../../api";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../components/ui/dialog";
import { cn } from "../../components/ui/utils";
import type { Language, TranslationDictionary } from "../../i18n";
import { errorText } from "../../notices";
import type { DirectContent, DirectInspection, DirectIssue, DirectOperation, ExternalDisk } from "../../types";
import { CloseButton } from "../../ui/CloseButton";
import { StatusIcon } from "../../ui/StatusIcon";
import { useToast } from "../../ui/toast";
import { formatBytes } from "../../units";
import { DiskAvatar } from "./DiskBits";
import { TechnicalDetail } from "./TechnicalDetail";
import {
  contentName,
  directMessage,
  followedOperation,
  issueOf,
  newRecoveryKey,
  operationSteps,
  recoveryFile,
  recoveryFileName,
  shownOperation,
} from "./directModel";
import { nameConfirmed } from "./diskModel";
import { diskSecondary } from "./diskProfile";

const primary = "flex items-center justify-center gap-2 rounded-lg border-0 bg-accent px-3.5 py-2 text-sm font-medium text-accent-fg hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50";
const danger = "flex items-center justify-center gap-2 rounded-lg border-0 bg-danger px-3.5 py-2 text-sm font-medium text-white hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40";
const secondary = "flex items-center justify-center gap-2 rounded-lg border border-solid border-border bg-subtle px-3.5 py-2 text-sm font-medium text-fg hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-50";

/** Dialogs of the direct mode, opened by `commands.direct`; the disk is the live one. */
export function DirectDialogs({
  request,
  disk,
  onClose,
  onChanged,
  language,
  t,
}: {
  request: "prepare" | "recoveryKey" | null;
  disk: ExternalDisk | undefined;
  onClose: () => void;
  onChanged: () => Promise<void> | void;
  language: Language;
  t: TranslationDictionary;
}) {
  if (!request || !disk) return null;
  const props = { disk, onClose, onChanged, language, t };
  return request === "prepare" ? <PrepareDiskDialog key={disk.id} {...props} /> : <RecoveryKeyDialog key={disk.id} {...props} />;
}

interface DialogProps {
  disk: ExternalDisk;
  onClose: () => void;
  onChanged: () => Promise<void> | void;
  language: Language;
  t: TranslationDictionary;
}

/** Follows the operation just asked, on the live disk (SSE). */
function useFollowed(disk: ExternalDisk) {
  const [asked, setAsked] = useState<DirectOperation | null>(null);
  return { operation: followedOperation(shownOperation(disk), asked), follow: setAsked };
}

function failure(error: unknown, t: TranslationDictionary): DirectIssue {
  return issueOf(error) ?? { code: "", message: errorText(error, t) };
}

/** A request that failed: PBO's own codes, then the common ones (no answer, session). */
function issueText(issue: DirectIssue, t: TranslationDictionary, language: Language): string {
  return directMessage(issue, { ...t.apiErrors, ...t.direct.errors }, language);
}

/**
 * « Prepare the disk » : what it holds → encryption, name typed back when it is
 * not empty → recovery key, shown once → live progress. The server decides
 * everything again: this dialog only shows its answers.
 */
function PrepareDiskDialog({ disk, onClose, onChanged, language, t }: DialogProps) {
  const text = t.direct.prepare;
  const [step, setStep] = useState<"inspect" | "key" | "progress">("inspect");
  const [inspection, setInspection] = useState<DirectInspection | null>(null);
  const [error, setError] = useState<DirectIssue | null>(null);
  const [encrypt, setEncrypt] = useState(true);
  const [typed, setTyped] = useState("");
  // One key for the whole dialog: the one already stored stays right after a retry.
  const [recoveryKey] = useState(() => newRecoveryKey());
  const [kept, setKept] = useState(false);
  const [busy, setBusy] = useState(false);
  const { operation, follow } = useFollowed(disk);

  const inspect = useCallback(async () => {
    setInspection(null);
    setError(null);
    setTyped("");
    try {
      const result = await inspectDirectDisk(disk.id);
      setInspection(result);
      if (result.resume) setEncrypt(result.resume.encrypted);
    } catch (reason) {
      setError(failure(reason, t));
    }
  }, [disk.id, t]);
  useEffect(() => {
    void inspect();
    // The disk is read once when the dialog opens, then on demand.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function start() {
    if (busy || !inspection) return;
    setBusy(true);
    setError(null);
    const erase = !inspection.resume && inspection.content && !inspection.content.empty ? inspection.content.content_id : null;
    try {
      const updated = await prepareDirectDisk(disk.id, {
        encrypt,
        recovery_key: encrypt ? recoveryKey : null,
        erase,
        confirm_name: erase ? typed.trim() : null,
      });
      follow(updated.direct_disk?.operation ?? null);
      setStep("progress");
      void onChanged();
    } catch (reason) {
      const issue = failure(reason, t);
      setError(issue);
      // The disk is not what was confirmed: show what it holds now, ask again.
      const content = issue.params?.content as DirectContent | undefined;
      if (content) setInspection({ ...inspection, content, resume: null });
      setTyped("");
      setStep("inspect");
    } finally {
      setBusy(false);
    }
  }

  function retry() {
    follow(null);
    setStep("inspect");
    void inspect();
  }

  return (
    <DirectDialog disk={disk} title={step === "key" ? t.direct.recovery.title : text.title} description={step === "progress" ? text.started : text.title} onClose={onClose} t={t} name="prepare">
      {step === "inspect" ? (
        <InspectionStep
          disk={disk}
          inspection={inspection}
          error={error}
          encrypt={encrypt}
          onEncrypt={setEncrypt}
          typed={typed}
          onTyped={setTyped}
          onAgain={() => void inspect()}
          onNext={() => (encrypt ? setStep("key") : void start())}
          onClose={onClose}
          busy={busy}
          language={language}
          t={t}
        />
      ) : step === "key" ? (
        <RecoveryKeyStep
          disk={disk}
          recoveryKey={recoveryKey}
          kept={kept}
          onKept={setKept}
          intro={t.direct.recovery.intro}
          submitLabel={inspection?.content?.empty || inspection?.resume ? text.start : text.startErase}
          erases={!inspection?.content?.empty && !inspection?.resume}
          onSubmit={() => void start()}
          secondaryLabel={text.back}
          onSecondary={() => setStep("inspect")}
          busy={busy}
          language={language}
          t={t}
        />
      ) : operation ? (
        <OperationProgress operation={operation} encrypted={encrypt} doneText={text.done} hint={text.inBackground} onRetry={retry} onClose={onClose} language={language} t={t} />
      ) : null}
    </DirectDialog>
  );
}

/** A new recovery key, which replaces the former one. */
function RecoveryKeyDialog({ disk, onClose, onChanged, language, t }: DialogProps) {
  const text = t.direct.recovery;
  const [recoveryKey] = useState(() => newRecoveryKey());
  const [kept, setKept] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<DirectIssue | null>(null);
  const { operation, follow } = useFollowed(disk);

  async function start() {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const updated = await replaceRecoveryKey(disk.id, recoveryKey);
      follow(updated.direct_disk?.operation ?? null);
      void onChanged();
    } catch (reason) {
      setError(failure(reason, t));
    } finally {
      setBusy(false);
    }
  }

  return (
    <DirectDialog disk={disk} title={text.replaceTitle} description={text.replaceTitle} onClose={onClose} t={t} name="recovery-key">
      {operation ? (
        <OperationProgress operation={operation} encrypted doneText={text.done} onRetry={() => follow(null)} onClose={onClose} language={language} t={t} />
      ) : (
        <RecoveryKeyStep
          disk={disk}
          recoveryKey={recoveryKey}
          kept={kept}
          onKept={setKept}
          intro={text.replaceIntro}
          error={error}
          submitLabel={text.replace}
          onSubmit={() => void start()}
          secondaryLabel={t.confirmDialogs.cancel}
          onSecondary={onClose}
          busy={busy}
          language={language}
          t={t}
        />
      )}
    </DirectDialog>
  );
}

function DirectDialog({ disk, title, description, onClose, t, name, children }: { disk: ExternalDisk; title: string; description: string; onClose: () => void; t: TranslationDictionary; name: string; children: ReactNode }) {
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="top-4 max-h-[calc(100vh-32px)] w-[calc(100%-24px)] max-w-[560px] sm:top-12 sm:max-h-[calc(100vh-96px)]"
        aria-describedby="direct-dialog-description"
        // A click beside the dialog must not lose a recovery key being copied.
        onInteractOutside={(event) => event.preventDefault()}
        onOpenAutoFocus={(event) => event.preventDefault()}
        data-direct-dialog={name}
      >
        <div className="flex items-center gap-3 border-0 border-b border-solid border-border px-5 py-4">
          <DiskAvatar disk={disk} t={t} />
          <div className="flex min-w-0 flex-1 flex-col">
            <DialogTitle className="m-0 text-[17px] font-semibold">{title}</DialogTitle>
            <DialogDescription id="direct-dialog-description" className="sr-only">
              {description}
            </DialogDescription>
            <span className="truncate text-[14px] font-medium text-fg">{disk.display_name}</span>
            {diskSecondary(disk) ? <span className="truncate text-xs text-faint">{diskSecondary(disk)}</span> : null}
          </div>
          <CloseButton label={t.shell.close} onClick={onClose} />
        </div>
        {children}
      </DialogContent>
    </Dialog>
  );
}

const body = "flex min-h-0 flex-col gap-3.5 overflow-y-auto px-5 py-4 text-[13px] leading-[1.45]";
const footer = "flex flex-wrap justify-end gap-2 border-0 border-t border-solid border-border px-5 py-3.5";

function IssueBox({ issues, title, t, language }: { issues: DirectIssue[]; title?: string; t: TranslationDictionary; language: Language }) {
  return (
    <div role="alert" className="flex flex-col gap-1.5 rounded-md bg-danger/15 p-3 text-danger-text" data-issues={issues.map((issue) => issue.code).join(",")}>
      {title ? <b>{title}</b> : null}
      {issues.map((issue) => (
        <Fragment key={issue.code}>
          <span>{issueText(issue, t, language)}</span>
          <TechnicalDetail params={issue.params} t={t} />
        </Fragment>
      ))}
    </div>
  );
}

/** What the disk holds, the refusals, encryption, the name typed back. */
export function InspectionStep({
  disk,
  inspection,
  error,
  encrypt,
  onEncrypt,
  typed,
  onTyped,
  onAgain,
  onNext,
  onClose,
  busy,
  language,
  t,
}: {
  disk: ExternalDisk;
  inspection: DirectInspection | null;
  error: DirectIssue | null;
  encrypt: boolean;
  onEncrypt: (value: boolean) => void;
  typed: string;
  onTyped: (value: string) => void;
  onAgain: () => void;
  onNext: () => void;
  onClose: () => void;
  busy: boolean;
  language: Language;
  t: TranslationDictionary;
}) {
  const text = t.direct.prepare;
  const refusals = inspection?.refusals ?? [];
  const content = inspection?.content ?? null;
  const resume = inspection?.resume ?? null;
  const usable = inspection !== null && refusals.length === 0 && content !== null;
  const erases = usable && !resume && !content.empty;
  const noCryptsetup = usable && encrypt && !inspection.cryptsetup;
  const ready = usable && !noCryptsetup && (!erases || nameConfirmed(disk, typed)) && !busy;
  const [nameBefore, nameAfter = ""] = t.disksV2.approval.typeName.split("{name}");

  function submit(event: FormEvent) {
    event.preventDefault();
    if (ready) onNext();
  }

  return (
    <form className="flex min-h-0 flex-col" onSubmit={submit}>
      <div className={body}>
        {error ? <IssueBox issues={[error]} t={t} language={language} /> : null}
        {!inspection && !error ? (
          <span className="flex items-center gap-2 text-muted" role="status">
            <Loader2 className="h-4 w-4 animate-spin" />
            {text.inspecting}
          </span>
        ) : null}
        {refusals.length ? <IssueBox title={text.refused} issues={refusals} t={t} language={language} /> : null}

        {usable && resume ? <p className="m-0 rounded-md bg-accent/10 p-3 text-fg" data-resume>{text.resume}</p> : null}
        {usable && !resume && content.empty ? <p className="m-0 rounded-md bg-subtle p-3 text-muted" data-empty>{text.empty}</p> : null}
        {erases ? (
          <div className="flex gap-2.5 rounded-md bg-warning/15 p-3 text-warning-text" data-content={content.items.map((item) => item.kind).join(",")}>
            <AlertTriangle className="mt-0.5 h-4 w-4 flex-none" />
            <div className="flex min-w-0 flex-col gap-1.5">
              <b>{text.found}</b>
              <ul className="m-0 flex list-none flex-col gap-1 p-0">
                {content.items.map((item, index) => (
                  <li key={index} className="flex flex-wrap gap-x-2">
                    <span className="font-medium">{text.contentKind[item.kind] ?? item.kind}</span>
                    <span className="font-mono text-xs leading-[1.6] [overflow-wrap:anywhere]">{contentName(item)}</span>
                    {item.size_bytes ? <span>{formatBytes(item.size_bytes, language)}</span> : null}
                  </li>
                ))}
              </ul>
              {content.pbs_datastore ? <b>{text.pbsDatastore}</b> : null}
            </div>
          </div>
        ) : null}

        {usable ? (
          <label className="flex items-start gap-2.5 text-fg">
            <input type="checkbox" className="m-0 mt-0.5 h-4 w-4" checked={encrypt} disabled={Boolean(resume)} onChange={(event) => onEncrypt(event.target.checked)} data-encrypt />
            <span className="flex flex-col">
              <span className="font-medium">{text.encrypt}</span>
              <span className="text-xs text-faint">{resume ? text.encryptLocked : text.encryptHelp}</span>
            </span>
          </label>
        ) : null}
        {noCryptsetup ? (
          <div role="alert" className="flex flex-col gap-1.5 rounded-md bg-warning/15 p-3 text-warning-text" data-no-cryptsetup>
            <span>{text.noCryptsetup}</span>
            <code className="font-mono text-xs">{"apt install cryptsetup"}</code>
          </div>
        ) : null}
        {erases ? (
          <label className="flex flex-col gap-1.5 text-muted">
            <span>
              {nameBefore}
              <b className="font-semibold text-fg">{disk.display_name}</b>
              {nameAfter}
            </span>
            <input
              aria-label={t.disksV2.approval.typeNameLabel}
              value={typed}
              onChange={(event) => onTyped(event.target.value)}
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              className="rounded-lg border border-solid border-border-strong bg-bg px-3 py-2 text-sm text-fg outline-none focus:border-accent"
            />
          </label>
        ) : null}
      </div>
      <div className={footer}>
        <button type="button" className={secondary} onClick={onClose}>
          {t.confirmDialogs.cancel}
        </button>
        {error || refusals.length || noCryptsetup || (inspection && !content) ? (
          <button type="button" className={secondary} onClick={onAgain}>
            <RefreshCw className="h-4 w-4" />
            {text.again}
          </button>
        ) : null}
        {usable ? (
          <button type="submit" className={erases && !encrypt ? danger : primary} disabled={!ready}>
            {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
            {encrypt ? text.next : erases ? text.startErase : text.start}
          </button>
        ) : null}
      </div>
    </form>
  );
}

/** The recovery key, shown once: copy, download, "I kept it". */
export function RecoveryKeyStep({
  disk,
  recoveryKey,
  kept,
  onKept,
  intro,
  error,
  submitLabel,
  erases = false,
  onSubmit,
  secondaryLabel,
  onSecondary,
  busy,
  language,
  t,
}: {
  disk: ExternalDisk;
  recoveryKey: string;
  kept: boolean;
  onKept: (value: boolean) => void;
  intro: string;
  error?: DirectIssue | null;
  submitLabel: string;
  erases?: boolean;
  onSubmit: () => void;
  secondaryLabel: string;
  onSecondary: () => void;
  busy: boolean;
  language: Language;
  t: TranslationDictionary;
}) {
  const text = t.direct.recovery;
  const { toast } = useToast();
  async function copy() {
    try {
      await navigator.clipboard.writeText(recoveryKey);
      toast({ tone: "success", title: text.copied });
    } catch {
      toast({ tone: "warning", title: text.copyFailed, inbox: false });
    }
  }
  function download() {
    const content = recoveryFile(text.file, {
      name: disk.display_name,
      serial: disk.serial_number,
      key: recoveryKey,
      date: new Intl.DateTimeFormat(language === "fr" ? "fr-FR" : "en-GB", { dateStyle: "long" }).format(new Date()),
    });
    const url = URL.createObjectURL(new Blob([content], { type: "text/plain;charset=utf-8" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = recoveryFileName(disk.serial_number);
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const groups = recoveryKey.split("-");
  return (
    <form
      className="flex min-h-0 flex-col"
      onSubmit={(event) => {
        event.preventDefault();
        if (kept && !busy) onSubmit();
      }}
    >
      <div className={body}>
        {error ? <IssueBox issues={[error]} t={t} language={language} /> : null}
        <p className="m-0 text-sm text-muted">{intro}</p>
        {/* Two lines of four groups; selecting it gives the whole key, dashes included. */}
        <output aria-label={text.label} className="select-all rounded-md border border-solid border-border-strong bg-bg p-3 text-center font-mono text-[15px] leading-[1.7] text-fg" data-recovery-key>
          {`${groups.slice(0, 4).join("-")}-`}
          <wbr />
          {groups.slice(4).join("-")}
        </output>
        <div className="flex flex-wrap gap-2">
          <button type="button" className={secondary} onClick={() => void copy()}>
            <Copy className="h-4 w-4" />
            {text.copy}
          </button>
          <button type="button" className={secondary} onClick={download}>
            <Download className="h-4 w-4" />
            {text.download}
          </button>
        </div>
        <label className="flex items-center gap-2.5 border-0 border-t border-solid border-border pt-3.5 text-fg">
          <input type="checkbox" className="m-0 h-4 w-4" checked={kept} onChange={(event) => onKept(event.target.checked)} data-kept />
          <span className="font-medium">{text.kept}</span>
        </label>
      </div>
      <div className={footer}>
        <button type="button" className={secondary} onClick={onSecondary} disabled={busy}>
          {secondaryLabel}
        </button>
        <button type="submit" className={erases ? danger : primary} disabled={!kept || busy}>
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null}
          {submitLabel}
        </button>
      </div>
    </form>
  );
}

const STEP_ICON = { done: "success", active: "running", failed: "failed", upcoming: "pending" } as const;

/** The steps of an operation, live. */
export function OperationProgress({
  operation,
  encrypted,
  doneText,
  hint,
  onRetry,
  onClose,
  language,
  t,
}: {
  operation: DirectOperation;
  encrypted: boolean;
  doneText: string;
  hint?: string;
  onRetry: () => void;
  onClose: () => void;
  language: Language;
  t: TranslationDictionary;
}) {
  const text = t.direct;
  const reached = useRef(0);
  const { steps, index } = operationSteps(operation, encrypted, reached.current);
  useEffect(() => {
    reached.current = index;
  }, [index]);
  const labels = text.step as Record<string, string>;
  return (
    <>
      <div className={body} data-operation={operation.status}>
        <ol className="m-0 flex list-none flex-col gap-2.5 p-0">
          {steps.map((step) => (
            <li key={step.key} className={cn("flex items-center gap-2.5 text-sm", step.state === "upcoming" ? "text-faint" : "text-fg")} data-step={step.key} data-state={step.state} aria-current={step.state === "active" ? "step" : undefined}>
              <StatusIcon kind={STEP_ICON[step.state]} label={text.stepState[step.state]} />
              {labels[step.key]}
            </li>
          ))}
        </ol>
        <div aria-live="polite" className="flex flex-col gap-2">
          {operation.status === "failed" ? (
            <>
              <IssueBox
                title={(text.failedTitle as Record<string, string>)[operation.kind]}
                issues={[{ code: operation.code ?? "unexpected", message: operation.message ?? "", params: operation.params }]}
                t={t}
                language={language}
              />
              {operation.kind === "prepare" ? <span className="text-muted">{text.resumeHint}</span> : null}
            </>
          ) : operation.status === "done" ? (
            <p className="m-0 rounded-md bg-success/15 p-3 text-sm text-success-text">{doneText}</p>
          ) : hint ? (
            <span className="text-faint">{hint}</span>
          ) : null}
        </div>
      </div>
      <div className={footer}>
        {operation.status === "failed" ? (
          <button type="button" className={secondary} onClick={onRetry}>
            <RefreshCw className="h-4 w-4" />
            {text.prepare.retry}
          </button>
        ) : null}
        <button type="button" className={operation.status === "done" ? primary : secondary} onClick={onClose}>
          {text.prepare.close}
        </button>
      </div>
    </>
  );
}
