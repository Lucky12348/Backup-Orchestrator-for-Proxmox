import type { CSSProperties } from "react";
import { Link } from "react-router-dom";

import type { DiskAlert } from "../../api";
import type { Language, TranslationDictionary } from "../../i18n";
import { formatRate } from "../../runs/runModel";
import type { ExternalBackupRun, ExternalDisk } from "../../types";
import { ActionMenuArea, ActionMenuButton } from "../../ui/ActionMenu";
import { formatBytes, formatGib, formatPercent } from "../../units";
import { useDiskState } from "../../views/disks/DirectPanel";
import { cardLine } from "../../views/disks/DisksView";
import { useDiskMenu } from "../../views/disks/diskMenu";
import { usagePercent, type DiskRow } from "../../views/disks/diskModel";
import { alertsFor, diskColor } from "../../views/disks/diskProfile";
import { fill } from "../../views/format";
import { diskHeight } from "./bayModel";
import { bayText } from "./text";
import type { ActiveRun } from "./useActiveRun";

/** What the machine in progress has written and how fast: only what is measured. */
export function liveFacts(active: ActiveRun, language: Language): string {
  const machine = active.rows.find((row) => row.state === "running")?.machine;
  const bytes = active.run.restoration?.written_bytes ?? machine?.written_bytes ?? active.run.downloaded_bytes;
  const speed = active.run.restoration?.speed ?? machine?.speed ?? active.run.current_speed;
  return [bytes ? formatBytes(bytes, language) : null, formatRate(speed, language)].filter(Boolean).join(", ");
}

/** The block itself: colour of the disk, darker part = room used, white band = a task writes on it. */
export function DiskBlock({ disk, active, note, language, t, height }: { disk: ExternalDisk; active?: ActiveRun | null; note?: { text: string; danger: boolean } | null; language: Language; t: TranslationDictionary; height?: number }) {
  const text = bayText(t);
  const usage = usagePercent(disk);
  const facts = active ? liveFacts(active, language) : "";
  return (
    <span className="bay-disk" data-disk-color={diskColor(disk.color) ?? "none"} style={{ "--used": `${usage ?? 0}%`, minHeight: height ?? diskHeight(disk.capacity_gb) } as CSSProperties} data-running={active ? "" : undefined}>
      <span className="bay-disk-used" />
      <span className="bay-disk-name">{disk.display_name}</span>
      <span className="bay-disk-model">
        {disk.model_name ? `${disk.model_name}, ` : null}
        <span className="bay-nowrap">{formatGib(disk.capacity_gb, language)}</span>
      </span>
      {active ? <span className="bay-disk-percent" data-run-percent>{formatPercent(active.percent, language)}</span> : usage !== null ? <span className="bay-disk-percent">{formatPercent(usage, language)}</span> : null}
      {note ? <span className="bay-disk-note" data-danger={note.danger ? "" : undefined}>{note.text}</span> : null}
      <span className="bay-disk-foot">
        {active ? (
          <>
            {active.machine ? <span>{active.machine}</span> : null}
            {facts ? <span>{facts}</span> : null}
          </>
        ) : (
          <span>{usage === null ? text.usageUnknown : fill(text.used, { used: formatGib(disk.filesystem_used_gb, language), total: formatGib(disk.filesystem_total_gb, language) })}</span>
        )}
      </span>
    </span>
  );
}

/** A disk in the bay or on the shelf: selects it; right click, ⋯, long press for its menu. */
export function BayDisk({
  row,
  place,
  active,
  alerts,
  runs,
  selected,
  onSelect,
  location,
  language,
  t,
}: {
  row: DiskRow<ExternalDisk>;
  place: "bay" | "shelf";
  active: ActiveRun | null;
  alerts?: DiskAlert[];
  runs: ExternalBackupRun[];
  selected: boolean;
  onSelect: () => void;
  /** Shelf: where this disk is kept, when they are not all in the same place. */
  location?: string | null;
  language: Language;
  t: TranslationDictionary;
}) {
  const text = bayText(t);
  const { disk, status } = row;
  const state = useDiskState(t)(disk, status);
  const actions = useDiskMenu(disk, t, runs);
  const label = fill(t.menu.label, { name: disk.display_name });
  const running = active?.run.disk_id === disk.id ? active : null;
  const alert = cardLine(alertsFor(alerts, disk.id), t);
  // An ordinary disk says nothing more: a sticker is for what is not.
  const ordinary = status === "running" || status === "unplugged" || (state.tone === "ok" && !state.busy);
  const note = !ordinary ? { text: state.label, danger: state.tone === "err" } : alert && !running ? alert : null;
  // The one thing to do with a plugged disk; the menu has the others.
  const main = ["reactivate", "prepare", "mount", "eject"].map((key) => actions.find((action) => action.key === key && !action.disabled)).find(Boolean);
  const Icon = main?.icon;
  return (
    <ActionMenuArea as="li" actions={actions} label={label} className="bay-slot" tabIndex={-1} data-disk={disk.id} data-status={status}>
      <button type="button" className="bay-disk-button" aria-pressed={selected} aria-label={fill(text.selectDisk, { disk: disk.display_name, state: [state.label, note?.text !== state.label ? note?.text : null].filter(Boolean).join(", ") })} onClick={onSelect}>
        <DiskBlock disk={disk} active={running} note={note} language={language} t={t} />
      </button>
      {place === "bay" ? (
        <span className="bay-slot-foot">
          <span className="bay-slot-state">{running ? text.keepPlugged : status === "ejected" ? state.label : text.plugged}</span>
          {running ? null : status === "new" || status === "rejected" ? (
            <Link to={`/disks?disk=${disk.id}`} className="bay-button bay-on-dark">
              {text.review}
            </Link>
          ) : main ? (
            <button type="button" className="bay-button bay-on-dark" onClick={() => void main.onSelect()} data-bay-action={main.key}>
              {Icon ? <Icon aria-hidden /> : null}
              {main.key === "eject" ? t.disksV2.action.eject : main.label}
            </button>
          ) : null}
          <ActionMenuButton actions={actions} label={label} />
        </span>
      ) : (
        <span className="bay-slot-foot">
          <span className="bay-slot-place">{location ?? ""}</span>
          <ActionMenuButton actions={actions} label={label} />
        </span>
      )}
    </ActionMenuArea>
  );
}
