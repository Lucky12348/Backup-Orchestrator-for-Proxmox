import { useEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";

import { getUpdateLog, markUpdateSeen } from "../../api";
import { Button } from "../../components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../components/ui/dialog";
import { cn } from "../../components/ui/utils";
import type { TranslationDictionary } from "../../i18n";
import { StatusIcon } from "../../ui/StatusIcon";
import { useErrorToast, useToast } from "../../ui/toast";
import { useOnline } from "../../useConnection";
import { fill } from "../format";
import { SILENT_MS, UPDATE_STEPS, isGoingBack, updateScreen, updateSteps, type AppUpdate, type UpdatesOverview } from "./updateModel";
import { useUpdates } from "./UpdateProvider";

const WAITING_TOAST = "update-waiting";

type Texts = TranslationDictionary["updates"];

/** The reason of a failure: its code in the language of the UI, else what root wrote. */
export function reasonText(update: Pick<AppUpdate, "code" | "message">, text: Texts): string {
  const known = update.code ? (text.reasons as Record<string, string>)[update.code] : undefined;
  return known ?? update.message ?? text.reasonUnknown;
}

/** Over every page and every style, from the request to the result. */
export function UpdateScreen({ t }: { t: TranslationDictionary }) {
  const { overview, set } = useUpdates();
  const toastError = useErrorToast(t);
  const online = useOnline();
  const screen = updateScreen(overview);
  const [silent, setSilent] = useState(false);
  const content = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setSilent(false);
    if (online || screen?.kind !== "progress") return undefined;
    const timer = window.setTimeout(() => setSilent(true), SILENT_MS);
    return () => window.clearTimeout(timer);
  }, [online, screen?.kind]);

  // Waiting: the pages stay usable, one line says why nothing new starts.
  const { toast, dismiss } = useToast();
  const waiting = overview?.current?.status === "waiting" ? fill(t.updates.waitingToast, { version: overview.current.to_version ?? "" }) : null;
  useEffect(() => {
    if (!waiting) return undefined;
    toast({ id: WAITING_TOAST, tone: "info", title: waiting, duration: 0, inbox: false, action: { href: "/settings#about" } });
    return () => dismiss(WAITING_TOAST);
  }, [waiting, toast, dismiss]);

  async function close() {
    try {
      set(await markUpdateSeen());
    } catch (error) {
      toastError(error);
    }
  }

  return (
    <Dialog open={screen !== null} onOpenChange={(open) => (!open && screen?.kind === "result" ? void close() : undefined)}>
      <DialogContent
        ref={content}
        className="inset-0 left-0 top-0 h-full max-h-none w-full max-w-none translate-x-0 items-center overflow-y-auto rounded-none border-0 bg-bg px-5 py-12 shadow-none"
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          content.current?.focus();
        }}
        onInteractOutside={(event) => event.preventDefault()}
        data-update-screen={screen?.kind}
      >
        {screen?.kind === "progress" && overview ? <UpdateProgress overview={overview} update={screen.update} online={online} silent={silent} t={t} /> : null}
        {screen?.kind === "result" && overview ? <UpdateResult overview={overview} update={screen.update} onClose={() => void close()} t={t} /> : null}
      </DialogContent>
    </Dialog>
  );
}

const column = "my-auto flex w-full max-w-[560px] flex-col gap-6";

export function UpdateProgress({
  overview,
  update,
  online,
  silent,
  t,
  bare,
}: {
  overview: UpdatesOverview;
  update: AppUpdate;
  online: boolean;
  silent: boolean;
  t: TranslationDictionary;
  /** Without the Radix title (tests render it alone). */
  bare?: boolean;
}) {
  const text = t.updates;
  const states = updateSteps(overview.step, online);
  const back = isGoingBack(overview.step);
  const title = back ? fill(text.goingBack, { version: update.from_version }) : fill(text.progressTitle, { version: update.to_version ?? "" });
  const subtitle = fill(text.fromTo, { from: update.from_version, to: update.to_version ?? "" });
  return (
    <div className={column}>
      <div className="flex flex-col gap-1.5">
        {bare ? <h2>{title}</h2> : <DialogTitle className="m-0 text-xl font-semibold">{title}</DialogTitle>}
        {bare ? <p>{subtitle}</p> : <DialogDescription className="m-0 text-sm text-muted">{subtitle}</DialogDescription>}
      </div>
      {back ? null : (
        <ol className="m-0 flex list-none flex-col gap-4 p-0">
          {UPDATE_STEPS.map((step, index) => (
            <li key={step} className="flex items-start gap-3" data-update-step={step} data-state={states[index]}>
              <span className="mt-0.5">
                <StatusIcon kind={states[index] === "done" ? "success" : states[index]} label={text.states[states[index]]} />
              </span>
              <span className="flex min-w-0 flex-col gap-0.5">
                <span className={cn("text-sm", states[index] === "pending" ? "text-muted" : "font-medium text-fg")}>{text.steps[step].name}</span>
                <span className="text-[13px] text-muted">{text.steps[step].help}</span>
              </span>
            </li>
          ))}
        </ol>
      )}
      <p className="m-0 text-[13px] leading-relaxed text-muted" role="status">
        {online ? text.keepOpen : text.stopped}
      </p>
      {silent ? (
        <div className="flex flex-col gap-2 rounded-md border border-solid border-border bg-subtle px-4 py-3 text-[13px] text-fg" role="alert" data-update-silent>
          <span>{fill(text.silent, { n: SILENT_MS / 60_000 })}</span>
          <code className="overflow-x-auto whitespace-pre-wrap break-words font-mono text-xs">{overview.diagnostic_command}</code>
        </div>
      ) : null}
    </div>
  );
}

export function UpdateResult({ overview, update, onClose, t, bare }: { overview: UpdatesOverview; update: AppUpdate; onClose: () => void; t: TranslationDictionary; bare?: boolean }) {
  const text = t.updates;
  const ok = update.status === "success";
  const title = ok
    ? fill(text.doneTitle, { version: update.to_version ?? overview.installed })
    : update.status === "rolled_back"
      ? fill(text.rolledBackTitle, { version: update.from_version })
      : text.failedTitle;
  const intro = ok ? fill(text.doneText, { from: update.from_version }) : update.status === "rolled_back" ? fill(text.rolledBackText, { to: update.to_version ?? "" }) : text.failedText;
  return (
    <div className={column}>
      <div className="flex items-start gap-3">
        <span className="mt-1">
          <StatusIcon kind={ok ? "success" : "failed"} size={20} />
        </span>
        <div className="flex min-w-0 flex-col gap-1.5">
          {bare ? <h2>{title}</h2> : <DialogTitle className="m-0 text-xl font-semibold">{title}</DialogTitle>}
          {bare ? <p>{intro}</p> : <DialogDescription className="m-0 text-sm text-muted">{intro}</DialogDescription>}
        </div>
      </div>
      {ok ? (
        update.notes ? (
          <ReleaseNotes title={text.news} notes={update.notes} />
        ) : null
      ) : (
        <>
          <p className="m-0 text-sm leading-relaxed text-fg" data-update-reason={update.code ?? ""}>
            <span className="text-muted">{text.reason}</span> {reasonText(update, text)}
          </p>
          <UpdateJournal t={t} />
        </>
      )}
      <Button className="w-fit" onClick={onClose}>
        {text.close}
      </Button>
    </div>
  );
}

/** Text written on GitHub: shown as plain text (React escapes it), never as HTML. */
export function ReleaseNotes({ title, notes }: { title: string; notes: string }) {
  return (
    <section className="flex min-w-0 flex-col gap-1.5">
      <h3 className="m-0 text-[13px] font-medium text-muted">{title}</h3>
      <p className="m-0 max-h-[320px] overflow-y-auto whitespace-pre-line break-words text-[13px] leading-relaxed text-fg" data-release-notes>
        {notes}
      </p>
    </section>
  );
}

/** What root wrote during the last update, read on demand. */
export function UpdateJournal({ t }: { t: TranslationDictionary }) {
  const text = t.updates;
  const toastError = useErrorToast(t);
  const [log, setLog] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function toggle() {
    if (log !== null) return setLog(null);
    setBusy(true);
    try {
      setLog(await getUpdateLog());
    } catch (error) {
      toastError(error);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-w-0 flex-col gap-2">
      <button type="button" onClick={() => void toggle()} aria-expanded={log !== null} className="flex w-fit items-center gap-1.5 border-0 bg-transparent p-0 text-[13px] text-accent-text hover:underline">
        {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : null}
        {log === null ? text.showJournal : text.hideJournal}
      </button>
      {log !== null ? (
        <pre className="m-0 max-h-[320px] overflow-auto whitespace-pre-wrap break-words rounded-md bg-subtle px-3 py-2 font-mono text-xs text-fg" tabIndex={0}>
          {log || text.emptyJournal}
        </pre>
      ) : null}
    </div>
  );
}
