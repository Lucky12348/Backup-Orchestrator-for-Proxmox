import { useState } from "react";
import { ExternalLink, Loader2 } from "lucide-react";

import { cancelUpdate, requestUpdate } from "../../api";
import type { Language, TranslationDictionary } from "../../i18n";
import { ApiError } from "../../notices";
import { useConfirm } from "../../ui/confirm";
import { StatusDot } from "../../ui/StatusDot";
import { useErrorToast } from "../../ui/toast";
import { useNow } from "../../ui/useNow";
import { fill, formatWhen } from "../format";
import { ReleaseNotes, UpdateJournal, reasonText } from "./UpdateScreen";
import type { UpdateOperation, UpdatesOverview } from "./updateModel";
import { useUpdates } from "./UpdateProvider";

const primary =
  "flex w-fit items-center justify-center gap-1.5 rounded-md border-0 bg-accent px-3 py-1.5 text-[13px] font-medium text-accent-fg hover:bg-accent/90 disabled:cursor-not-allowed disabled:opacity-50";
const secondary =
  "flex w-fit items-center justify-center gap-1.5 rounded-md border border-solid border-border bg-transparent px-3 py-1.5 text-[13px] font-medium text-fg hover:bg-hover disabled:cursor-not-allowed disabled:opacity-50";

/** "Backup (Rotation A), Restore": what an update has to wait for. */
export function operationsText(operations: UpdateOperation[], text: TranslationDictionary["updates"]): string {
  return operations
    .map((item) => {
      const kind = (text.operations as Record<string, string>)[item.kind] ?? text.operations.other;
      return item.disk ? `${kind} (${item.disk})` : kind;
    })
    .join(", ");
}

/** Settings › About: the version available, what it brings, and the button. */
export function UpdateField({ overview, language, t }: { overview: UpdatesOverview; language: Language; t: TranslationDictionary }) {
  const text = t.updates;
  const { refresh, set } = useUpdates();
  const confirm = useConfirm();
  const toastError = useErrorToast(t);
  const now = useNow();
  const [busy, setBusy] = useState(false);
  const { available, current, last } = overview;
  const when = (value: string | null) => formatWhen(value, language, now, t.dashboardV2);

  async function ask(state: UpdatesOverview): Promise<void> {
    const version = state.available?.version;
    if (!version) return;
    const waiting = state.operations.length > 0;
    const accepted = await confirm({
      title: fill(text.confirmTitle, { version }),
      description: [waiting ? fill(text.confirmBusy, { list: operationsText(state.operations, text) }) : text.confirmText, state.major ? text.major : ""].filter(Boolean).join(" "),
      confirmLabel: waiting ? text.whenIdle : text.update,
      tone: "info",
    });
    if (!accepted) return;
    try {
      set(await requestUpdate(waiting));
    } catch (error) {
      // Started since the page was read: the question is another one.
      if (error instanceof ApiError && error.code === "update_busy") return ask({ ...state, operations: (error.details?.operations as UpdateOperation[]) ?? [] });
      toastError(error, text.errors);
      void refresh();
    }
  }

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    try {
      await action();
    } catch (error) {
      toastError(error, text.errors);
    } finally {
      setBusy(false);
    }
  }

  const auto = overview.auto.last && overview.auto.last.result !== "started" && overview.auto.last.result !== "update_nothing" ? overview.auto.last : null;
  return (
    <div className="flex min-w-0 flex-col gap-3" data-update-field>
      {current?.status === "waiting" ? (
        <div className="flex flex-col gap-2 text-[13px]" data-update-waiting>
          <StatusDot tone="warn">{fill(text.waiting, { version: current.to_version ?? "" })}</StatusDot>
          <span className="text-muted">{overview.operations.length ? fill(text.waitingFor, { list: operationsText(overview.operations, text) }) : text.waitingClosed}</span>
          <button type="button" className={secondary} disabled={busy} onClick={() => void run(async () => set(await cancelUpdate()))}>
            {text.cancel}
          </button>
        </div>
      ) : overview.update_available && available ? (
        <>
          <p className="m-0 text-[13px] text-muted">
            {available.published_at ? fill(text.published, { version: available.version, when: when(available.published_at) }) : available.version}
            {available.prerelease ? ` · ${text.preview}` : ""}
            {overview.ignored ? ` · ${text.ignored}` : ""}
          </p>
          {available.notes ? <ReleaseNotes title={text.news} notes={available.notes} /> : null}
          <a href={available.url} target="_blank" rel="noreferrer" className="flex w-fit items-center gap-1 text-[13px] text-accent-text no-underline hover:underline">
            {available.notes_truncated ? text.notesMore : text.notesLink}
            <ExternalLink className="h-3.5 w-3.5" aria-hidden />
          </a>
          {overview.can_request ? (
            <button type="button" className={primary} disabled={busy || current !== null} onClick={() => void run(async () => ask((await refresh()) ?? overview))} data-update-start>
              {busy ? <Loader2 className="h-4 w-4 animate-spin" aria-hidden /> : null}
              {text.update}
            </button>
          ) : (
            <p className="m-0 text-[13px] text-muted" data-update-command>
              {text.byHand} <code className="font-mono text-fg">{overview.command}</code>
            </p>
          )}
        </>
      ) : null}
      {auto && overview.auto.enabled ? (
        <p className="m-0 text-xs text-faint">{fill(text.autoSkipped, { when: when(auto.at), reason: (text.autoReasons as Record<string, string>)[auto.result] ?? auto.result })}</p>
      ) : null}
      {last && last.status !== "cancelled" ? (
        <div className="flex flex-col gap-1.5 text-[13px] text-muted" data-update-last={last.status}>
          <span>{fill(text.last[last.status as "success" | "failed" | "rolled_back"], { from: last.from_version, to: last.to_version ?? "", when: when(last.finished_at) })}</span>
          {last.status === "success" ? null : <span>{reasonText(last, text)}</span>}
          <UpdateJournal t={t} />
        </div>
      ) : null}
    </div>
  );
}
