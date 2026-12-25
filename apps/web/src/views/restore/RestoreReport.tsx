import { ArchiveRestore, ExternalLink } from "lucide-react";

import type { Language, TranslationDictionary } from "../../i18n";
import type { Restoration } from "../../types";
import { formatBytes } from "../../units";
import { useCommands } from "../commands";
import { fill } from "../format";
import { Commands } from "./RestoreDialog";

const button = "flex w-fit items-center gap-2 rounded-lg border border-solid border-border bg-subtle px-3 py-2 text-[13px] font-medium text-fg no-underline hover:brightness-110";

/** Run window of a restore: which machine, how far, and what is left after a failure. */
export function RestoreReport({ item, diskId, running, onAgain, language, t }: { item: Restoration; diskId: number | null; running: boolean; onAgain: () => void; language: Language; t: TranslationDictionary }) {
  const text = t.restore;
  const commands = useCommands();
  const vmid = item.target.split("/")[1];
  // The number is free again only when nothing is left under it.
  const again = () => {
    onAgain();
    commands.restore({ guest: item.guest, diskId: diskId ?? undefined, copy: item.copy_name, replace: item.replace, vmid: item.outcome === "removed" ? vmid : undefined });
  };
  const outcome = item.clean_pending ? (item.outcome ? text.outcome.cleaning : text.outcome.pending) : item.outcome ? (text.outcome as Record<string, string>)[item.outcome] : null;
  const reasons: Record<string, string> = diskId === null ? { ...text.reasons, ...t.restorePbs.reasons } : text.reasons;
  const reason = item.code ? reasons[item.code] : undefined;
  return (
    <div className="flex min-w-0 flex-[1_1_320px] flex-col gap-3 p-4 text-[13px] leading-[1.45]" data-restoration={item.status}>
      <span className="text-sm font-medium text-fg [overflow-wrap:anywhere]">{fill(item.replace ? text.run.replaced : text.run.newMachine, { name: item.name ?? item.guest, vmid })}</span>
      <span className="flex flex-col gap-0.5 text-xs text-faint">
        {text.run.backup}
        <span className="break-all font-mono text-muted">{item.copy_name}</span>
      </span>
      {running && item.written_bytes ? <span className="text-muted">{fill(text.run.written, { size: formatBytes(item.written_bytes, language) })}</span> : null}
      {item.status === "done" ? (
        <div className="flex flex-col gap-2.5 rounded-md bg-success/15 p-3 text-success-text" data-not-started>
          {text.run.done}
          {item.url ? (
            <a href={item.url} target="_blank" rel="noopener noreferrer" className={button} data-open-pve>
              <ExternalLink className="h-4 w-4" />
              {text.run.open}
            </a>
          ) : null}
        </div>
      ) : null}
      {!running && item.status !== "done" ? (
        <>
          {reason ? (
            <div className="flex flex-col gap-1 rounded-md bg-danger/15 p-3 text-danger-text [overflow-wrap:anywhere]" data-refused={item.code}>
              {reason}
              {item.reason ? <span className="font-mono text-xs">{item.reason}</span> : null}
            </div>
          ) : null}
          {outcome ? (
            <div className={`flex flex-col gap-2 rounded-md p-3 ${item.outcome === "lost" ? "bg-danger/15 text-danger-text" : item.outcome === "removed" || item.outcome === "intact" ? "bg-subtle text-fg" : "bg-warning/15 text-warning-text"}`} data-outcome={item.outcome ?? "pending"}>
              {outcome}
              <Commands commands={item.commands} t={t} />
            </div>
          ) : null}
          <button type="button" className={button} onClick={again} data-restore-again>
            <ArchiveRestore className="h-4 w-4" />
            {text.run.again}
          </button>
        </>
      ) : null}
    </div>
  );
}
