import { Link } from "react-router-dom";

import type { Language, TranslationDictionary } from "../../i18n";
import type { ExternalDisk } from "../../types";
import { useCommands } from "../../views/commands";
import { formatSize, serverDate, fill } from "../../views/format";
import { diskRows, type DiskRow } from "../../views/disks/diskModel";
import { directActions } from "../../views/disks/directModel";
import { useDiskMenu } from "../../views/disks/diskMenu";
import { useDiskState } from "../../views/disks/DirectPanel";
import { useConsole } from "./ConsoleData";
import type { Mark } from "./consoleModel";
import { capital, dayOf, shortDay } from "./dates";
import { DataTable, type Column } from "./DataTable";
import { diskPlace, isPluggedStatus, lastBackupOn, SpaceBar } from "./facts";
import { DiskIcon, MarkIcon } from "./icons";
import { consoleText } from "./text";

type Row = DiskRow<ExternalDisk>;
const SMART: Record<string, Mark> = { ok: "ok", warning: "warn", danger: "err" };

/** The backup disks: where they are, what they received last, how full they are. */
export function DiskTable({ disks, t, language }: { disks: readonly ExternalDisk[]; t: TranslationDictionary; language: Language }) {
  const text = consoleText(t);
  const { status, mode, now } = useConsole();
  const commands = useCommands();
  const last = (row: Row) => {
    const run = lastBackupOn(row.disk.id, status.runs);
    if (!run) return null;
    const machines = run.completed_groups ?? run.total_groups ?? 0;
    const at = serverDate(run.finished_at ?? run.started_at).toISOString();
    const date = shortDay(at, language, now);
    return machines ? fill(machines === 1 ? text.disks.machinesOne : text.disks.machinesMany, { date, n: machines }) : capital(dayOf(at, language, now));
  };
  const columns: Column<Row>[] = [
    { key: "mark", label: text.disks.name, quiet: true, phone: "icon", cell: (row) => <DiskIcon disk={row.disk} plugged={isPluggedStatus(row.status)} /> },
    { key: "name", label: text.disks.name, phone: "title", cell: (row) => <Link className="cs-name" to={`/disks/${row.disk.id}`}>{row.disk.display_name}</Link> },
    { key: "place", label: text.disks.place, phone: "detail", cell: (row) => diskPlace(row.disk, row.status, status.node, text) },
    { key: "last", label: text.disks.last, phone: "detail", cell: (row) => last(row) ?? (<span className="cs-muted">{text.state.never}</span>), phoneCell: last },
    { key: "space", label: text.disks.space, cell: (row) => <SpaceBar disk={row.disk} language={language} t={t} /> },
    { key: "health", label: text.disks.health, wide: true, cell: (row) => <Health disk={row.disk} t={t} /> },
    {
      key: "action",
      label: text.machines.actions,
      quiet: true,
      align: "right",
      phone: "action",
      cell: (row) =>
        mode === "direct" && directActions(row.disk, row.status).includes("prepare") ? (
          <button type="button" className="cs-link" onClick={() => commands.direct("prepare", row.disk)}>{t.direct.action.prepare}</button>
        ) : row.status === "approved" ? (
          <button type="button" className="cs-link" onClick={() => commands.eject(row.disk)} data-eject={row.disk.id}>{text.disks.eject}</button>
        ) : (
          <Link className="cs-link" to={`/disks/${row.disk.id}`}>{text.disks.open}</Link>
        ),
    },
  ];
  return (
    <DataTable
      label={text.disks.title}
      columns={columns}
      rows={diskRows(disks, status.runs)}
      rowKey={(row) => row.disk.id}
      name="disk"
      useMenu={(row) => ({ actions: useDiskMenu(row.disk, t, status.runs), label: fill(t.menu.label, { name: row.disk.display_name }) })}
    />
  );
}

export function Health({ disk, t }: { disk: ExternalDisk; t: TranslationDictionary }) {
  const text = t.diskSheet;
  const smart = disk.smart_status ?? null;
  const label = smart ? text.smart[smart] : text.smart.none;
  return smart && SMART[smart] && smart !== "ok" ? <span className="cs-health"><MarkIcon mark={SMART[smart]} /> {label}</span> : <span className={smart === "ok" ? undefined : "cs-muted"}>{label}</span>;
}

/** Disks that are not (yet) used for backups: what they are and why they are here. */
export function OtherDiskTable({ rows, label, t, language }: { rows: readonly Row[]; label: string; t: TranslationDictionary; language: Language }) {
  const text = consoleText(t);
  const { status } = useConsole();
  const stateOf = useDiskState(t);
  const columns: Column<Row>[] = [
    { key: "mark", label: text.disks.name, quiet: true, phone: "icon", cell: (row) => <DiskIcon disk={row.disk} plugged={isPluggedStatus(row.status)} /> },
    { key: "name", label: text.disks.name, phone: "title", cell: (row) => <Link className="cs-name" to={`/disks/${row.disk.id}`}>{row.disk.display_name}</Link> },
    { key: "state", label: text.disks.state, phone: "detail", cell: (row) => stateOf(row.disk, row.status).label },
    { key: "size", label: text.disks.size, phone: "detail", cell: (row) => formatSize(row.disk.capacity_gb, language) },
    { key: "model", label: t.disksV2.field.model, wide: true, cell: (row) => row.disk.model_name },
    { key: "action", label: text.machines.actions, quiet: true, align: "right", phone: "action", cell: (row) => <Link className="cs-link" to={`/disks/${row.disk.id}`}>{row.status === "new" ? text.attention.review : text.disks.open}</Link> },
  ];
  return <DataTable label={label} columns={columns} rows={rows} rowKey={(row) => row.disk.id} name="disk" useMenu={(row) => ({ actions: useDiskMenu(row.disk, t, status.runs), label: fill(t.menu.label, { name: row.disk.display_name }) })} />;
}
